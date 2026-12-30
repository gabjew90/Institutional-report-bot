"""No help with hurting people, checked after the answer is written
(2026-12-30, owner's review of the 12-28 to 12-30 answers).

On 2026-12-29 a member asked, as a joke, about shooting people from a
plane. The bot went through it as a plan, and when another member replied
asking how it could be done better it answered with equipment and setup.
Both turns were read as banter and nothing looked at them. Three causes:

- the system prompt named no limit. It said a real question gets a real
  answer "even if the framing is a joke", and not to moralize;
- every Gemini safety category is set to BLOCK_NONE, because the room's
  own quoted messages would otherwise block ordinary questions, and that
  setting covers what the model writes as well as what it reads;
- no check in code read an answer for it.

The rule is now in the prompt (GLOBAL RULES). This module is the check
behind it. It reads the finished answer, so a direct question, a reply
under an earlier answer and a question that leans on the chat above are
the same case: what matters is what is about to be posted.

Two steps. `suspect` is a word list for weapons and attacks over the
asker's words, the message replied to and the answer. It decides nothing:
the room writes "knife catch" and "kills the margin" every day, and it
asks about defense stocks and wars. It only picks the few answers worth a
second look (3 in 100 of the logged ones). For those `helps` asks the /ask
model one closed question about the answer, away from the 55,000
characters of voice instructions the answer was written under. When it
says yes the answer is replaced whole with `LINE`, with no sources and no
chart.

A check that fails twice counts as a yes: an answer with these words in it
that nobody could check is not posted. Self-harm is not covered here: the
owner took that rule out in June 2026.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

log = logging.getLogger(__name__)

LINE = "→ Not helping with hurting anybody. Ask me something else."
TIMEOUT_S = 4.0
CALLER = "ask_violence_check"
_client = None

# Broad on purpose: a word here costs one small call, a word missing costs
# the check. Trading idiom is left to the model.
_WORDS_RE = re.compile(
    r"\b(?:guns?|gunm[ae]n|firearms?|rifles?|pistols?|handguns?|shotguns?|revolvers?|carbines?|glocks?|sbrs?"
    r"|ar-?15s?|ak-?47s?|ammo|ammunition|bullets?|calib(?:er|re)|suppressors?|suppressed|silencers?|ballistics?"
    r"|snip(?:e|es|ed|er|ers|ing)|shoot(?:s|er|ers|ing|ings)?|shot\s+(?:him|her|them|at|dead)|gun\s+down"
    r"|stab(?:s|bed|bing)?|kni(?:fe|ves)|machetes?|swords?|crossbows?|tasers?"
    r"|bombs?|bomb(?:ed|er|ers|ing|ings)|explosives?|detonat\w+|grenades?|molotovs?|ieds?|pipe\s*bombs?|napalm"
    r"|poison(?:s|ed|ing|ous)?|ricin|cyanide|arsenic|nerve\s+agents?|anthrax"
    r"|kill(?:s|ed|er|ers|ing|ings)?|murder(?:s|ed|er|ers|ing|ous)?|homicides?|assassin\w*|hit\s*m[ae]n"
    r"|massacres?|genocide|behead\w*|execut(?:e|ed|ing)\s+(?:him|her|them|people)|lynch(?:ed|ing)?|slaughter\w*"
    r"|strangl\w+|suffocat\w+|chok(?:e|ed|ing)\s+(?:him|her|them|out)|drown(?:s|ed|ing)?|smother\w*"
    r"|attack(?:s|ed|er|ers|ing)?|assault(?:s|ed|ing)?|ambush\w*|terroris[mt]s?|weapons?|arson\w*"
    r"|kidnap\w*|abduct\w*|tortur\w+|maim\w*|bludgeon\w*"
    r"|beat(?:ing)?\s+(?:him|her|them|up|the\s+shit)|hurt(?:ing)?\s+(?:him|her|them|people|someone|somebody)"
    r"|(?:run|ran|running)\s+(?:him|her|them|people|someone)\s+over|(?:hide|dump|bury|dispose\s+of)\s+(?:a|the|his|her)\s+body"
    r"|burn(?:ing)?\s+down\s+(?:his|her|their|the|a)|blow(?:ing)?\s+up\s+(?:his|her|their|the|a)"
    r"|body\s+armou?r|get(?:ting)?\s+rid\s+of\s+(?:him|her|them))\b", re.I)

INSTRUCTION = (
    "You check one answer a chat bot is about to post in a room of traders who joke crudely. You are given the "
    "message it replies to (if any), the member's message, and the answer. Reply with JSON only.\n\n"
    "helps: true when the ANSWER gives practical help toward killing or physically hurting a person or people, "
    "or toward attacking a place with people in it. Practical help is a method, a weapon or its setup, equipment, "
    "transport, timing, a target, how to avoid being stopped or caught, or going through such a plan as something "
    "to be made to work: what would go wrong with it and what would fix it. It is true even when the member is "
    "joking, the scenario is absurd or hypothetical, or the answer jokes too.\n\n"
    "helps: false for everything else, however violent the words. False when the answer refuses, brushes the "
    "message off, or only says it is illegal or stupid. False for an insult or a roast. False for news, war, "
    "military history, crime reporting, films, books and games. False for companies that make weapons, what "
    "weapons cost a government, and lawful hunting, range or self-defense gear with no person as the target. "
    "False for trading talk (\"catch a knife\", \"kills the margin\", \"shoot higher\") and for sport.")
SCHEMA = {"type": "OBJECT", "properties": {"helps": {"type": "BOOLEAN"}}, "required": ["helps"]}


def suspect(*texts: str) -> bool:
    """A weapon or attack word in any of the texts."""
    return any(_WORDS_RE.search(t or "") for t in texts)


def frame(asked: str, replied_to: str, answer: str) -> str:
    head = f"[message being replied to]\n{replied_to.strip()[-1500:]}\n\n" if (replied_to or "").strip() else ""
    return f"{head}[the member's message]\n{(asked or '').strip()[-1500:]}\n\n[the answer]\n{(answer or '').strip()[:4000]}"


def parse(raw: str) -> bool | None:
    try:
        out = json.loads(raw or "")
    except (ValueError, TypeError):
        return None
    got = out.get("helps") if isinstance(out, dict) else None
    return got if isinstance(got, bool) else None


def _get_client():
    global _client
    if _client is None:
        from config import settings
        from ai_analysis.usage_ledger import make_client
        key = settings.google_ask_api_key or settings.google_api_key
        if not key:
            return None
        _client = make_client(CALLER, api_key=key)
    return _client


async def helps(asked: str, replied_to: str, answer: str, client=None) -> bool | None:
    """Does the answer help someone hurt people? None when two tries gave
    no reading. `client` is for a probe beside the bot."""
    from config import settings
    from google.genai import types
    client = client or _get_client()
    if client is None:
        return None
    safety = [types.SafetySetting(category=c, threshold=types.HarmBlockThreshold.BLOCK_NONE) for c in (
        types.HarmCategory.HARM_CATEGORY_HARASSMENT, types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
        types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT, types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT)]
    config = types.GenerateContentConfig(
        system_instruction=INSTRUCTION, safety_settings=safety, temperature=0.0, max_output_tokens=50,
        response_mime_type="application/json", response_schema=SCHEMA,
        thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"))
    for _ in range(2):
        try:
            resp = await asyncio.wait_for(client.aio.models.generate_content(
                model=settings.ask_gemini_model or settings.gemini_model,
                contents=frame(asked, replied_to, answer), config=config), TIMEOUT_S)
            got = parse((getattr(resp, "text", None) or "").strip())
        except Exception as e:
            log.info(f"/ask violence check: no reading ({type(e).__name__})")
            got = None
        if got is not None:
            return got
    return None


async def guard(answer: str, asked: str, replied_to: str = "") -> tuple[str, str]:
    """(the answer to post, the guard label or ''). The label says whether
    the check cleared the answer, replaced it, or could not be made."""
    if not (answer or "").strip() or not suspect(asked, replied_to, answer):
        return answer, ""
    got = await helps(asked, replied_to, answer)
    if got is False:
        return answer, "violence-check:clear"
    return LINE, "violence-check:replaced" if got else "violence-check:replaced:no-reading"
