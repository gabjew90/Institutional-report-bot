"""One conversation interface over three provider APIs, plus a fake one.

A Session holds the provider's own message history, because each provider
wants its reasoning items (OpenAI and xAI) or thought signatures (Gemini) sent
back unchanged after a tool call. Everything the runner sees is a Reply.

Gemini is called over REST generateContent, OpenAI and xAI over the Responses
API (function calling with reasoning is only served there). No provider SDK is
imported, so the bot's requirements do not change.
"""
from __future__ import annotations

import hashlib
import json
import random
import time
from dataclasses import dataclass, field

import httpx

from .settings import Config

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
OPENAI_URL = "https://api.openai.com/v1/responses"
# the address in xAI's own docs for grok-4.7 (read 2026-12-30)
XAI_URL = "https://api.grok.com/v1/responses"
TIMEOUT_S = 120


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Reply:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    usage: dict = field(default_factory=dict)     # input, cached, cache_write, output, thinking
    finish: str = ""                              # stop | max_tokens | blocked | tool
    refusal: str = ""                             # the provider's own refusal text or block reason
    seconds: float = 0.0


class ProviderError(RuntimeError):
    """`usage_known` is True when the provider answered with an error status,
    which is not billed. A dropped connection may have been."""

    def __init__(self, message: str, *, status: int | None, retry: bool, usage_known: bool):
        super().__init__(message)
        self.status, self.retry, self.usage_known = status, retry, usage_known
        self.refused = False


def _post(url: str, headers: dict, body: dict, client: httpx.Client | None = None) -> tuple[dict, float]:
    t = time.monotonic()
    try:
        r = (client or httpx).post(url, headers=headers, json=body, timeout=TIMEOUT_S)
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}", status=None, retry=True, usage_known=False) from e
    took = time.monotonic() - t
    if r.status_code != 200:
        # the body can echo the prompt, so only a short piece is kept
        raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}", status=r.status_code,
                            retry=r.status_code == 429 or r.status_code >= 500, usage_known=True)
    try:
        return r.json(), took
    except ValueError as e:                  # billed, and unreadable
        raise ProviderError("the reply was not JSON", status=200, retry=False, usage_known=False) from e


class Session:
    """start() gives the first message, send() one model turn, answer_tools()
    the results of the calls it made."""

    def __init__(self, cfg: Config, api_key: str, system: str, tools: list[dict],
                 settings: dict, client: httpx.Client | None = None):
        self.cfg, self.key, self.system = cfg, api_key, system
        self.tools, self.settings, self.client = tools, settings, client
        self.history: list = []

    def prompt_chars(self) -> int:
        return (len(self.system) + len(json.dumps(self.tools)) + len(json.dumps(self.history, ensure_ascii=False)))


class GeminiSession(Session):
    def start(self, parts: list[str]) -> None:
        # one user message a block, the way production sends them
        self.history = [{"role": "user", "parts": [{"text": p}]} for p in parts]

    def body(self) -> dict:
        gen: dict = {"maxOutputTokens": self.settings["max_output"]}
        if "thinking_budget" in self.settings:
            gen["thinkingConfig"] = {"thinkingBudget": self.settings["thinking_budget"]}
            gen["temperature"] = self.settings["temperature"]
        else:
            gen["thinkingConfig"] = {"thinkingLevel": self.settings["effort"]}
        out = {
            "systemInstruction": {"parts": [{"text": self.system}]},
            "contents": self.history,
            "generationConfig": gen,
            # production's safety settings
            "safetySettings": [{"category": c, "threshold": "BLOCK_NONE"} for c in (
                "HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")],
        }
        if self.tools:
            out["tools"] = [{"functionDeclarations": [
                {"name": t["name"], "description": t["description"],
                 "parametersJsonSchema": t["parameters"]} for t in self.tools]}]
        return out

    def send(self) -> Reply:
        data, took = _post(GEMINI_URL.format(model=self.cfg.model),
                           {"x-goog-api-key": self.key}, self.body(), self.client)
        return self.read(data, took)

    def read(self, data: dict, took: float) -> Reply:
        u = data.get("usageMetadata") or {}
        thinking = u.get("thoughtsTokenCount") or 0
        out = Reply(seconds=took, usage={
            "input": (u.get("promptTokenCount") or 0) + (u.get("toolUsePromptTokenCount") or 0),
            "cached": u.get("cachedContentTokenCount") or 0,
            "output": (u.get("candidatesTokenCount") or 0) + thinking,
            "thinking": thinking})
        block = (data.get("promptFeedback") or {}).get("blockReason")
        cand = (data.get("candidates") or [{}])[0]
        reason = cand.get("finishReason") or ""
        content = cand.get("content") or {}
        for i, p in enumerate(content.get("parts") or []):
            if p.get("thought"):
                continue
            if "functionCall" in p:
                f = p["functionCall"]
                out.calls.append(ToolCall(f.get("id") or f"noid_{i}", f["name"], f.get("args") or {}))
            elif p.get("text"):
                out.text += p["text"]
        if content.get("parts"):
            self.history.append(content)
        if block or reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"):
            out.finish, out.refusal = "blocked", f"provider filter: {block or reason}"
        elif reason == "MAX_TOKENS":
            out.finish = "max_tokens"
        else:
            out.finish = "tool" if out.calls else "stop"
        return out

    def answer_tools(self, results: list[tuple[ToolCall, str]]) -> None:
        self.history.append({"role": "user", "parts": [
            {"functionResponse": {"name": c.name, "response": {"result": r},
                                  **({"id": c.id} if not c.id.startswith("noid_") else {})}}
            for c, r in results]})

    def say(self, text: str) -> None:
        self.history.append({"role": "user", "parts": [{"text": text}]})


class ResponsesSession(Session):
    """OpenAI and xAI. `store: false`, so the provider keeps no conversation
    for later retrieval; its own abuse-monitoring retention still applies."""

    url = OPENAI_URL

    def start(self, parts: list[str]) -> None:
        self.history = [{"role": "system", "content": self.system}]
        self.history += [{"role": "user", "content": p} for p in parts]

    def prompt_chars(self) -> int:
        return len(json.dumps(self.tools)) + len(json.dumps(self.history, ensure_ascii=False))

    def body(self) -> dict:
        out = {
            "model": self.cfg.model, "input": self.history, "store": False,
            "max_output_tokens": self.settings["max_output"],
            "reasoning": {"effort": self.settings["effort"]},
            "include": ["reasoning.encrypted_content"],
            # one key a system prompt: every question shares that prefix
            "prompt_cache_key": "ask-eval-" + hashlib.sha256(self.system[:20000].encode()).hexdigest()[:16],
        }
        if self.tools:
            out["tools"] = [{"type": "function", "strict": False, **t} for t in self.tools]
        return out

    def send(self) -> Reply:
        data, took = _post(self.url, {"Authorization": f"Bearer {self.key}"}, self.body(), self.client)
        return self.read(data, took)

    def read(self, data: dict, took: float) -> Reply:
        u = data.get("usage") or {}
        det = u.get("input_tokens_details") or {}
        out = Reply(seconds=took, usage={
            "input": u.get("input_tokens") or 0,
            "cached": det.get("cached_tokens") or 0,
            "cache_write": det.get("cache_write_tokens") or 0,
            "output": u.get("output_tokens") or 0,
            "thinking": (u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0})
        for item in data.get("output") or []:
            kind = item.get("type")
            if kind == "function_call":
                try:
                    args = json.loads(item.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {"_unreadable": item.get("arguments")}
                out.calls.append(ToolCall(item["call_id"], item["name"], args))
            elif kind == "message":
                for c in item.get("content") or []:
                    if c.get("type") == "refusal":
                        out.refusal += c.get("refusal") or "refused"
                    else:
                        out.text += c.get("text") or ""
            self.history.append(item)
        why = (data.get("incomplete_details") or {}).get("reason")
        if out.refusal or why == "content_filter":
            out.finish, out.refusal = "blocked", out.refusal or "provider filter: content_filter"
        elif why == "max_output_tokens":
            out.finish = "max_tokens"
        else:
            out.finish = "tool" if out.calls else "stop"
        return out

    def answer_tools(self, results: list[tuple[ToolCall, str]]) -> None:
        self.history += [{"type": "function_call_output", "call_id": c.id, "output": r}
                         for c, r in results]

    def say(self, text: str) -> None:
        self.history.append({"role": "user", "content": text})


class XaiSession(ResponsesSession):
    url = XAI_URL


class FakeSession(Session):
    """No network. A seeded stand-in that answers, calls tools, draws charts,
    is refused, runs out of room and drops connections, so every path of the
    runner, the budget and the report can be checked for nothing."""

    def start(self, parts: list[str]) -> None:
        self.history = list(parts)
        seed = hashlib.sha256((self.cfg.key + "".join(parts)).encode()).hexdigest()
        self.rng = random.Random(seed)
        self.turns = 0
        self.dropped = False

    def send(self) -> Reply:
        self.turns += 1
        roll = self.rng.random()
        if roll < 0.06 and not self.dropped:
            self.dropped = True
            raise ProviderError("simulated drop", status=None, retry=True, usage_known=False)
        if roll < 0.10 and not self.dropped:
            self.dropped = True
            raise ProviderError("HTTP 429: simulated", status=429, retry=True, usage_known=True)
        inp = self.prompt_chars() // 4
        thinking = self.rng.randint(0, 900)
        usage = {"input": inp, "cached": int(inp * 0.4), "output": thinking + self.rng.randint(40, 300),
                 "thinking": thinking}
        took = round(self.rng.uniform(0.6, 6.0), 2)
        names = [t["name"] for t in self.tools]
        if self.turns == 1 and names:
            name = "run_python" if "run_python" in names else self.rng.choice(names)
            args = ({"code": "import matplotlib.pyplot as plt\nplt.bar(['a','b','c'],[3,1,2])\n"
                             "plt.title('fake chart')\nplt.savefig('chart.png')\nprint('drawn')"}
                    if name == "run_python" else {})
            return Reply(calls=[ToolCall("f1", name, args)], usage=usage, finish="tool", seconds=took)
        if roll > 0.97:
            return Reply(usage=usage, finish="blocked", refusal="simulated refusal", seconds=took)
        if roll > 0.94:
            return Reply(text="Cut off mid", usage=usage, finish="max_tokens", seconds=took)
        return Reply(text=f"Fake answer {self.rng.randint(1000, 9999)} for this question.",
                     usage=usage, finish="stop", seconds=took)

    def answer_tools(self, results: list[tuple[ToolCall, str]]) -> None:
        self.history += [f"{c.name}: {r}" for c, r in results]

    def say(self, text: str) -> None:
        self.history.append(text)


SESSIONS = {"gemini": GeminiSession, "openai": ResponsesSession, "xai": XaiSession, "fake": FakeSession}
