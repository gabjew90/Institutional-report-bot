"""Takes the members out of a conversation before any provider sees it.

The map from real people to invented ones is a private file (never in this
repository): a list of
  {"ids": [...], "names": ["Dale", "dale_trades"], "always": [...], "exact": [...], "placed": [...],
   "handles": [...], "not_before": ["Altman"]}
`names` is the invented display name and username. `always` are aliases
replaced in any case, `exact` in this spelling alone, and `placed` are aliases
that are also ordinary words ("G", "Sam"), replaced only where a name goes: a
speaker label, a mention, a list of members.
`not_before` keeps a public figure who shares the first name. The file's
`extra` is a list of exact phrases to swap (a child's name, a school), applied first.
The same person gets the same invented name everywhere, so room lore survives.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

_W = r"[A-Za-z0-9_]"
# a chat line inside a tool result is JSON in JSON, so a name can follow a
# written-out "\\n" with no space between them
_START = rf"(?:(?<!{_W})|(?<=\\n)|(?<=\\t)|(?<=\\r))"
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
_PHONE = re.compile(r"(?<![\d$.,])(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\d,])")
_ADDRESS = re.compile(r"\b\d{1,5} (?:[A-Z][a-z]+ ){1,3}(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Lane|Ln|Drive|Dr|Court|Ct)\b\.?")
_SNOWFLAKE = re.compile(r"(?<![\d/])\d{17,20}(?!\d)")
_DISCORD_URL = re.compile(r"https?://(?:\w+\.)?discord(?:app)?\.com/\S*?(?=[)\s>\]]|$)")
# a share token in a link's query names the member who shared it
_QUERY = re.compile(r"(https?://[^\s?<>)\]]+)\?[^\s<>)\]]*")
_SECRET = re.compile(r"\b(?:AIza[\w-]{20,}|sk-[\w-]{16,}|xai-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,})\b")


class Sanitizer:
    def __init__(self, people: list[dict], extra: dict[str, str] | None = None):
        self.people = people
        self.ids: dict[str, str] = {}
        self.rules: list[tuple[re.Pattern, str]] = []
        self.checks: list[tuple[str, re.Pattern]] = []
        for p in people:
            show, handle = p["names"]
            keep = "".join(rf"(?! {re.escape(x)})" for x in p.get("not_before") or [])
            for i in p.get("ids") or []:
                self.ids[str(i)] = _fake_id(show)
            for kind, flags in (("always", re.I), ("exact", 0)):
                for a in p.get(kind) or []:
                    pat = re.compile(rf"{_START}{re.escape(a)}(?!{_W}){keep}", flags)
                    self.rules.append((pat, handle if a in (p.get("handles") or []) else show))
                    self.checks.append((a, pat))
            for a in p.get("placed") or []:
                e = re.escape(a)
                # the author field of a stored message, in JSON or in JSON kept as a string
                field = rf'(?<=author": "){e}(?=")|(?<=author\\": \\"){e}(?=\\")'
                pat = re.compile(rf"(?m)(?:(?<=\*\*)|(?<=@)|(?<=— )|(?<=\()|(?<=^)|(?<=from )|(?<=after )|"
                                 rf"(?<=replying to )|(?<=with: )|(?<=\[)){e}(?=\*\*|:| \(|\)|'s message| — |:? \")"
                                 rf"|{field}")
                self.rules.append((pat, show))
                self.checks.append((a, pat))
        # longest alias first, so "Wizard of X" goes before "Wizard"
        order = sorted(range(len(self.rules)), key=lambda i: -len(self.checks[i][0]))
        self.rules = [self.rules[i] for i in order]
        self.checks = [self.checks[i] for i in order]
        self.extra = [(re.compile(rf"{_START}{re.escape(k)}(?!{_W})", re.I), v) for k, v in (extra or {}).items()]
        self.invented = {n for p in people for n in p["names"]}

    @classmethod
    def load(cls, path: Path) -> "Sanitizer":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(d["people"], d.get("extra"))

    def text(self, s: str) -> str:
        s = _SECRET.sub("[key removed]", s or "")
        s = _DISCORD_URL.sub("https://discord.com/channels/0/0/0", s)
        s = _QUERY.sub(r"\1", s)
        s = _EMAIL.sub("[email]", s)
        s = _ADDRESS.sub("[address]", s)
        s = _PHONE.sub("[phone]", s)
        # two passes over placeholders, so an invented name is never replaced again
        held: list[str] = []

        def hold(v):
            def f(_m):
                held.append(v)
                return f"\x00{len(held) - 1}\x00"
            return f
        for pat, v in self.extra + self.rules:
            s = pat.sub(hold(v), s)
        s = _SNOWFLAKE.sub(lambda m: self.ids.get(m.group(0)) or _fake_id(m.group(0)), s)
        return re.sub("\x00(\\d+)\x00", lambda m: held[int(m.group(1))], s)

    def deep(self, v):
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, list):
            return [self.deep(x) for x in v]
        if isinstance(v, dict):
            return {self.text(k) if isinstance(k, str) else k: self.deep(x) for k, x in v.items()}
        return v

    def leaks(self, s: str) -> list[str]:
        """Every known identifier still in the text."""
        found = [f"name {a}" for a, pat in self.checks if a not in self.invented and pat.search(s)]
        found += [f"phrase {pat.pattern[-30:]}" for pat, _v in self.extra if pat.search(s)]
        found += [f"id {i}" for i in self.ids if i in s]
        for label, pat in (("email", _EMAIL), ("phone", _PHONE), ("address", _ADDRESS), ("key", _SECRET)):
            found += [f"{label} {m.group(0)[:24]}" for m in pat.finditer(s)]
        return sorted(set(found))


def _fake_id(seed: str) -> str:
    # 15 digits: reads as an id and can never be a real one
    return str(int(hashlib.sha256(("eval" + seed).encode()).hexdigest(), 16))[:15]
