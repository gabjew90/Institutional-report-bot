"""Discord bot client with slash commands."""

import asyncio
import html
import io
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlparse

import aiohttp

import discord
import pytz
from discord import app_commands
from discord.ext import commands

from config import settings
from discord_bot import chat_context
from discord_bot import follow_up as _follow_up
from discord_bot import pnl_claims as _pnl_claims
from discord_bot import public_fetch as _public_fetch
from discord_bot import rank_evidence as _rank_evidence
from discord_bot.sender import send_embeds
import data_access
import db
from ai_analysis import usage_ledger as _usage_ledger
from ai_analysis.usage_ledger import total_tokens as _total_tokens

log = logging.getLogger(__name__)

_display_tz = pytz.timezone(settings.timezone)


# --- Gemini /ask integration ------------------------------------------------
# Uses google-genai with the Google Search grounding tool. Reuses the same
# GOOGLE_API_KEY already wired up for the PDF analysis pipeline. The free tier
# on Gemini 3.x grants 5,000 grounded prompts/month, shared across the account.
# Once exhausted, paid overage is $14 per 1000 prompts.
_gemini_ask_client = None

# Channel-context fetch parameters. Recent chat is prepended to every /ask
# call so Gemini can reference what users were discussing — critical for
# bro-mode roasts that quote real positions/takes.
_ASK_CONTEXT_MAX_MESSAGES = 50
_ASK_CONTEXT_MAX_AGE_MIN = 1440  # 24h — quiet channels (ingestion feed)
                                 # can take a while to fill the buffer
_ASK_CONTEXT_PER_MSG_CHARS = 600


# /ask system prompt — extracted to discord_bot/ask_prompt.py in the
# 2026-07-27 diet (v6: same rules, ~70%% fewer chars; the incident
# ledger and version history live there). The import keeps
# `bot._ASK_SYSTEM_INSTRUCTION` addressable for the contract + diet
# smokes and downstream tooling.
from discord_bot.ask_prompt import _ASK_SYSTEM_INSTRUCTION  # noqa: E402
from discord_bot.tool_docs import TOOL_DOCS as _TOOL_DOCS  # noqa: E402
from discord_bot.ask_tools import (  # noqa: E402,F401  re-exported: call sites, tests and smokes resolve bot.<name>
    _CHAT_SEARCH_RESULT_LIMIT,
    _CHAT_TIME_WINDOW_RESULT_LIMIT,
    _CRYPTO_SYMBOLS,
    _ECHO_SAFE_INLINE_PREFIXES,
    _QUERY_ROW_CAP,
    _QUERY_TEXT_CLAMP,
    _QUERY_TIMEOUT_S,
    _SQL_WRITE_RE,
    _build_chat_search_tool,
    _build_earnings_date_tool,
    _build_earnings_slate_tool,
    _build_economic_calendar_tool,
    _build_fantasy_league_tool,
    _build_market_price_tool,
    _build_options_chain_tool,
    _build_price_history_tool,
    _build_query_data_tool,
    _build_room_positions_tool,
    _build_trade_log_tool,
    _build_user_profile_tool,
    _crypto_quote,
    _execute_chat_search,
    _execute_earnings_date,
    _execute_earnings_date_one_consensus,
    _execute_earnings_date_prefetch,
    _execute_earnings_slate,
    _execute_economic_calendar,
    _execute_fantasy_league,
    _execute_market_price,
    _execute_options_chain,
    _execute_price_history,
    _execute_query_data,
    _execute_room_positions,
    _execute_trade_log,
    _execute_user_profile,
    _json_safe,
    _safe_echo_parts,
    _validate_select_sql,
)
from discord_bot.news_tool import _execute_ticker_news  # noqa: E402
from discord_bot.primer_tool import _execute_ticker_primer  # noqa: E402
from discord_bot import chart_request as _chart_request, chart_tool as _chart_tool  # noqa: E402
from discord_bot.chart_tool import build_tool as _build_chart_tool  # noqa: E402
from discord_bot.chat_count import is_count_question as _chat_count_question  # noqa: E402
from discord_bot.snapshot_tool import (  # noqa: E402,F401  re-exported for the fixture harness
    _build_snapshot_tool,
    _execute_snapshot,
)
from discord_bot.ask_tools import (  # noqa: E402,F401  the TreasuryDirect auction tool
    _build_treasury_auctions_tool,
    _execute_treasury_auctions,
    _execute_margin_math,
)
from discord_bot.research_tool import (  # noqa: E402
    _build_research_tool,
    _execute_research,
)
from scripts.ask_response_validate import (  # noqa: E402
    validate as _validate_response,
    violating_sentences as _violating_sentences,
    resolve_violations as _resolve_violations,
)


# --- URL fetching for /ask --------------------------------------------------
# When a user shares a URL in their question (e.g. "@bot https://reuters.com/
# article-on-fed-pivot did they actually cut?"), Gemini's grounding tool
# does NOT fetch that URL — grounding works by running Google searches
# based on the question text, never by browsing to a specific page. We have
# to fetch user-shared URLs server-side and pass the page text as context.
#
# Skip Twitter/X — they serve login walls to non-authenticated scrapers, so
# the fetched body is useless boilerplate. Tell users to paste the tweet
# text alongside the link for those.

_USER_URL_RE = re.compile(r'https?://[^\s<>"\'`]+')
_USER_URL_BLOCKED_DOMAINS = {"x.com", "twitter.com", "t.co"}
_USER_URL_FETCH_TIMEOUT_S = 5.0
_USER_URL_MAX_FETCH = 2
_USER_URL_MAX_CHARS = 1500


def _strip_html_to_text(raw: str) -> str:
    """Reduce raw HTML to plain text. Drops <script>/<style> blocks first
    (otherwise their contents leak into the text), then all remaining tags,
    decodes HTML entities, and collapses whitespace."""
    text = re.sub(
        r"<(script|style|nav|footer|header)[^>]*>.*?</\1>",
        " ",
        raw,
        flags=re.DOTALL | re.IGNORECASE,
    )
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _host_is_blocked(url: str) -> bool:
    try:
        host = urlparse(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
    except Exception:
        return False
    return any(host == d or host.endswith("." + d) for d in _USER_URL_BLOCKED_DOMAINS)


async def _resolve_mentions_in_text(bot, guild, text: str) -> str:
    """Replace raw `<@USER_ID>` / `<@!USER_ID>` Discord mentions in `text`
    with readable `@DisplayName (username)` form so Gemini can match them
    against the WHO'S TALKING block (also keyed by username) and the
    chat-context speaker labels.

    Without this, the bot sees an opaque numeric ID in the question and
    can't tell which profile in WHO'S TALKING corresponds to it — leading
    to drift like "asker tagged @BK → bot answered about Abe."

    Tries the guild member cache first (has nicknames), falls back to the
    user cache, then an API fetch. Any unresolvable ID is left as-is.
    """
    import re
    if not text or "<@" not in text:
        return text

    pattern = re.compile(r"<@!?(\d+)>")
    user_ids: list[int] = []
    for m in pattern.finditer(text):
        try:
            user_ids.append(int(m.group(1)))
        except ValueError:
            continue
    if not user_ids:
        return text

    id_to_name: dict[int, str] = {}
    for uid in set(user_ids):
        member = guild.get_member(uid) if guild else None
        user = member or (bot.get_user(uid) if bot else None)
        if user is None and bot is not None:
            try:
                user = await bot.fetch_user(uid)
            except Exception:
                user = None
        if user is None:
            continue
        dn = getattr(user, "display_name", None) or getattr(user, "name", "") or ""
        uname = getattr(user, "name", "") or ""
        if dn and uname and dn.lower() != uname.lower():
            id_to_name[uid] = f"@{dn} ({uname})"
        else:
            id_to_name[uid] = f"@{dn or uname}"

    def _sub(match):
        try:
            uid = int(match.group(1))
        except ValueError:
            return match.group(0)
        return id_to_name.get(uid, match.group(0))

    return pattern.sub(_sub, text)


async def _maybe_fetch_user_urls(question: str) -> str:
    """Extract URLs from the user's question, fetch up to _USER_URL_MAX_FETCH,
    strip HTML to text, and return a context block to prepend.

    Returns "" when the question has no URLs, all are blocked, or every
    fetch fails. Each fetched body is truncated to _USER_URL_MAX_CHARS.
    """
    urls = _USER_URL_RE.findall(question or "")
    if not urls:
        return ""

    fetched: list[tuple[str, str]] = []
    timeout = aiohttp.ClientTimeout(total=_USER_URL_FETCH_TIMEOUT_S)
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; market-pulse-bot/1.0)",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    }
    try:
        async with _public_fetch.session(timeout=timeout, headers=headers) as session:
            for url in urls:
                if len(fetched) >= _USER_URL_MAX_FETCH:
                    break
                if _host_is_blocked(url):
                    log.info(f"URL fetch: skipping login-walled domain — {url}")
                    continue
                try:
                    async with session.get(url) as resp:
                        if resp.status != 200:
                            continue
                        ctype = (resp.headers.get("content-type") or "").lower()
                        if "html" not in ctype and "text" not in ctype:
                            continue  # skip PDFs, images, etc.
                        body = await resp.text(errors="ignore")
                        text = _strip_html_to_text(body)[:_USER_URL_MAX_CHARS]
                        if text:
                            fetched.append((url, text))
                except Exception as e:
                    log.info(f"URL fetch failed for {url}: {e}")
                    continue
    except Exception as e:
        log.warning(f"URL fetcher session failed: {e}")
        return ""

    if not fetched:
        return ""

    blocks = [
        f"--- Content from {url} ---\n{text}"
        for url, text in fetched
    ]
    return (
        "The user shared one or more URLs. Their fetched content is "
        "below — use it to answer their actual question:\n\n"
        + "\n\n".join(blocks)
    )


# --- Image extraction for /ask (scoped: only when @mentioned with images) ---
# Gemini 2.5 Flash is natively multimodal. Rather than scanning all 20
# context messages for images (token-heavy and often noise), we only pull
# images that are DIRECTLY tied to the asker's request:
#   1. Image attached to the @mention message itself
#   2. Image in the message being replied-to (when the @mention is a reply)
# Capped at 2 images total per call.

_IMAGE_MAX_BYTES = 5 * 1024 * 1024  # 5MB per image
_PDF_MAX_BYTES = 10 * 1024 * 1024   # 10MB per PDF (Gemini reads PDFs inline)
_IMAGE_FETCH_TIMEOUT_S = 5.0
_IMAGE_MAX_PER_CALL = 2


async def _extract_images_from_message(
    msg: discord.Message,
    *,
    remaining_slots: int,
) -> list[tuple[bytes, str]]:
    """Pull (bytes, mime_type) tuples from a message's attachments and
    embed images. Accepts image/* AND application/pdf (a PDF reaches the
    model as its text, `_attachment_parts`); caps images at 5MB, PDFs at
    10MB; skips everything else.
    Failures are logged and swallowed — media enrichment is best-effort,
    never blocks the reply.
    """
    if remaining_slots <= 0 or msg is None:
        return []
    out: list[tuple[bytes, str]] = []

    # Direct attachments (uploads) — preferred path, read() returns bytes.
    for att in msg.attachments:
        if len(out) >= remaining_slots:
            break
        ct = (att.content_type or "").lower()
        is_pdf = ct.startswith("application/pdf")
        if not (ct.startswith("image/") or is_pdf):
            continue
        cap = _PDF_MAX_BYTES if is_pdf else _IMAGE_MAX_BYTES
        if att.size and att.size > cap:
            log.info(f"/ask attachment skipped — too big ({att.size} bytes)")
            continue
        try:
            data = await att.read()
            out.append((data, ct))
        except Exception as e:
            log.info(f"/ask attachment read failed: {e}")

    # Embed images — when someone pastes a direct image URL Discord
    # auto-embeds, the image lives at embed.image.url not as an attachment.
    if len(out) < remaining_slots:
        timeout = aiohttp.ClientTimeout(total=_IMAGE_FETCH_TIMEOUT_S)
        async with _public_fetch.session(timeout=timeout) as session:
            for embed in msg.embeds:
                if len(out) >= remaining_slots:
                    break
                img = getattr(embed, "image", None)
                url = getattr(img, "url", None) if img else None
                if not url:
                    continue
                try:
                    async with session.get(url) as resp:
                        if resp.status != 200:
                            continue
                        ct = (resp.headers.get("content-type") or "").lower()
                        if not ct.startswith("image/"):
                            continue
                        data = await resp.read()
                        if len(data) > _IMAGE_MAX_BYTES:
                            continue
                        out.append((data, ct))
                except Exception as e:
                    log.info(f"/ask embed image fetch failed: {e}")
    return out


# A PDF reaches the model as its text (audit run 15, 2026-12-01). Gemini
# refuses a PDF part whenever code execution is among the tools ("The mime
# type: application/pdf is not supported for code execution"), and /ask
# declares it on most turns: three answers to a member's attached thesis
# failed that way on 11-30. A PDF with no text layer is sent as images of
# its first pages.
_PDF_TEXT_MAX_CHARS = 40_000
_PDF_IMAGE_PAGES = 4


def _attachment_parts(data: bytes, mime: str) -> list:
    """The model parts for one attachment: an image as itself, a PDF as its
    text (or page images when it has none). [] when a PDF cannot be read."""
    from google.genai import types
    if not (mime or "").lower().startswith("application/pdf"):
        return [types.Part.from_bytes(data=data, mime_type=mime)]
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as e:
        log.info(f"/ask PDF attachment unreadable: {e}")
        return []
    try:
        pages = doc.page_count
        text, used = [], 0
        for i in range(pages):
            t = (doc.load_page(i).get_text() or "").strip()
            if not t:
                continue
            text.append(f"[page {i + 1}]\n{t}")
            used += len(t)
            if used >= _PDF_TEXT_MAX_CHARS:
                break
        body = "\n\n".join(text)[:_PDF_TEXT_MAX_CHARS]
        if body.strip():
            cut = " (cut at the length limit)" if used >= _PDF_TEXT_MAX_CHARS else ""
            return [types.Part.from_text(
                text=f"[ATTACHED PDF, {pages} pages, its text{cut}]\n{body}\n[END OF ATTACHED PDF]")]
        parts = []
        for i in range(min(pages, _PDF_IMAGE_PAGES)):
            png = doc.load_page(i).get_pixmap(dpi=110).tobytes("png")
            parts.append(types.Part.from_bytes(data=png, mime_type="image/png"))
        return parts
    except Exception as e:
        log.info(f"/ask PDF attachment not converted: {e}")
        return []
    finally:
        doc.close()


def _extract_embed_text(embed: discord.Embed) -> str:
    """Flatten a Discord embed into a single line for LLM context.

    Pulls author / title / description / non-noise fields and joins them
    with " | ". Skips obvious noise fields like "Download" links and the
    footer (which is usually metadata, not content). Returns "" if the
    embed has nothing useful (e.g. just an image).

    This is what lets /ask see the ingestion-feed posts — those are
    embed-only messages with `msg.content == ""`, so the original
    helper skipped them and the bot saw an empty channel.
    """
    parts: list[str] = []
    author_name = getattr(getattr(embed, "author", None), "name", None)
    if author_name:
        parts.append(author_name)
    if embed.title:
        parts.append(embed.title)
    if embed.description:
        parts.append(embed.description)
    for field in (embed.fields or []):
        name = (field.name or "").strip()
        value = (field.value or "").strip()
        if not name or not value:
            continue
        lname = name.lower()
        # Drop pure-URL fields and metadata noise that don't help the LLM.
        if "download" in lname or "open pdf" in lname or "link" in lname:
            continue
        parts.append(f"{name}: {value}")
    return " | ".join(p for p in parts if p).strip()


_VERBATIM_CONTEXT_MSG_LIMIT = 50      # how many of the asker's own recent msgs to inject
_VERBATIM_CONTEXT_PER_MSG_CHARS = 200  # truncate each msg to this many chars


def _format_asker_verbatim_block(username: str) -> str:
    """Build a context block of the asker's last N verbatim messages
    from chat_messages, formatted for the model to quote when needed.

    Used by the @mention flow to inject the asker's actual recent
    chat into the prompt. The model uses this for two purposes:
      1. Quoting verbatim when the asker challenges a prior claim
         ("show me where I said that" — the rule #2 in the system
         prompt directs the model here)
      2. Grounding any claims it makes about the asker's recent
         behavior in real quoted lines instead of paraphrased
         summaries

    Returns empty string when nothing's on file for the user (lurker,
    new joiner, or chat_messages not yet populated for them) — caller
    can safely concatenate.
    """
    if not username:
        return ""
    try:
        rows = db.get_recent_user_messages(
            username, limit=_VERBATIM_CONTEXT_MSG_LIMIT,
        )
    except Exception as e:
        log.warning(f"Verbatim-context lookup failed for {username}: {e}")
        return ""
    if not rows:
        return ""
    # Newest-first from the helper; reverse to chronological so the
    # model reads them in the natural order things were said.
    rows = list(reversed(rows))
    lines: list[str] = [
        "[ASKER'S RECENT VERBATIM MESSAGES — for accurate quoting if",
        "they challenge a prior claim or you reference their behavior.",
        "These are the asker's own words, copied directly from chat.",
        "When asked 'show me where I said that' or similar, you can",
        "quote these LINE FOR LINE. Don't invent new specifics.]",
        "",
    ]
    for r in rows:
        content = (r.get("content") or "").strip()
        if not content:
            continue
        # Single-line each so the block stays parseable
        content = content.replace("\n", " ")
        if len(content) > _VERBATIM_CONTEXT_PER_MSG_CHARS:
            content = content[:_VERBATIM_CONTEXT_PER_MSG_CHARS] + "…"
        ts = (r.get("posted_at") or "")[:16]  # YYYY-MM-DD HH:MM
        ch = r.get("channel_name") or ""
        lines.append(f"  {ts} #{ch} — {content}")
    return "\n".join(lines)


_SUBJECT_VERBATIM_USERS_PER_CALL = 3   # cap how many subjects we look up
_SUBJECT_VERBATIM_MSG_LIMIT = 25       # fewer than asker (whose history is more relevant)


# `fc <ticker> <args>` (and `fcb`, etc.) are CHART COMMANDS to the
# room's charting bot — mechanical requests, not conversation. Left in
# a verbatim-quote block they read as the person's "content": 2026-07-12
# the bot characterized abe's channel as "a steady stream of 'fc'
# alerts" off five chart-pull lines in his quote block. Filter them out
# of subject-verbatim (the "this is their voice" signal); the recent-
# chat block keeps them (they're part of the room's live texture) with
# a lexicon rule in the system prompt explaining what they are.
_FC_COMMAND_RE = re.compile(
    r"^fc[a-z]?\s+[\w$.\s%@<>#:/()-]{1,60}$", re.IGNORECASE,
)


def _format_subject_verbatim_block(
    user_ids: list[int],
    *,
    exclude_user_id: int | None = None,
) -> str:
    """Same shape as _format_asker_verbatim_block but for OTHER users
    the question references. When someone asks 'what did BK say about
    CRCL,' we want BK's verbatim chat too — not just the asker's.

    Resolves Discord user_ids to usernames via user_profiles (the bot's
    canonical lookup), then pulls the last N messages from chat_messages
    per subject. Skips the asker (already injected by the asker-verbatim
    block) and caps to top _SUBJECT_VERBATIM_USERS_PER_CALL by chat
    volume so token budget stays bounded.

    Returns empty string when no subjects to surface — caller can safely
    concatenate.
    """
    if not user_ids:
        return ""
    # Resolve user_ids → usernames via the profiles table. Users with no
    # profile won't have a username we can query chat_messages with;
    # those get skipped (already aligns with "no profile → treat as
    # stranger" elsewhere in the prompt).
    profiles = db.get_profiles_for_users(user_ids)
    if not profiles:
        return ""

    subjects: list[tuple[int, str, str]] = []
    for uid, p in profiles.items():
        if exclude_user_id and uid == exclude_user_id:
            continue
        uname = (p.get("username") or "").strip()
        dn = (p.get("display_name") or uname or f"user_{uid}").strip()
        if not uname:
            continue
        subjects.append((uid, uname, dn))

    if not subjects:
        return ""
    # Cap to top N by message volume (proxy: message_count_at_update)
    subjects.sort(
        key=lambda t: -(profiles[t[0]].get("message_count_at_update") or 0)
    )
    subjects = subjects[:_SUBJECT_VERBATIM_USERS_PER_CALL]

    out: list[str] = []
    for uid, uname, dn in subjects:
        try:
            rows = db.get_recent_user_messages(
                uname, limit=_SUBJECT_VERBATIM_MSG_LIMIT,
            )
        except Exception as e:
            log.warning(f"Subject-verbatim lookup failed for {uname}: {e}")
            continue
        if not rows:
            continue
        rows = list(reversed(rows))  # chronological
        out.append(
            f"[VERBATIM RECENT MESSAGES — {dn} ({uname}) — for accurate"
        )
        out.append(
            "quoting when the question references them; quote LINE FOR LINE]"
        )
        for r in rows:
            content = (r.get("content") or "").strip()
            ocr_text = r.get("image_ocr_text") or ""
            # Inject cached OCR text as [IMAGE: ...] when available.
            # Subject-verbatim deliberately does NOT trigger lazy OCR
            # — that would mean N Gemini calls per /ask per subject,
            # blowing the latency + cost budget. If the OCR text isn't
            # cached yet, we just emit the line without the image. The
            # recent-channel block handles lazy OCR for the active
            # conversation window.
            if ocr_text:
                ocr_snippet = ocr_text.replace("\n", " ").strip()
                if len(ocr_snippet) > _OCR_INLINE_TRUNCATE:
                    ocr_snippet = ocr_snippet[:_OCR_INLINE_TRUNCATE] + "…"
                if content:
                    content = f"{content} [IMAGE: {ocr_snippet}]"
                else:
                    content = f"[IMAGE: {ocr_snippet}]"
            if not content:
                continue
            # Chart commands are not the person's voice — drop them from
            # the quote block (see _FC_COMMAND_RE).
            if _FC_COMMAND_RE.match(content):
                continue
            content = content.replace("\n", " ")
            if len(content) > _VERBATIM_CONTEXT_PER_MSG_CHARS:
                content = content[:_VERBATIM_CONTEXT_PER_MSG_CHARS] + "…"
            ts = (r.get("posted_at") or "")[:16]
            ch = r.get("channel_name") or ""
            out.append(f"  {ts} #{ch} — {content}")
        out.append("")  # blank between subjects

    return "\n".join(out).rstrip()


async def _resolve_referenced_message(
    bot: discord.Client,
    message: discord.Message,
) -> tuple[str | None, int | None, str | None, list]:
    """If `message` is a reply OR a Discord forward, return the referenced
    message's text content, author user_id, author display_name, and
    attachment list.

    Forwards (discord.MessageReferenceType.forward, post-2.5): content
    and attachments live INLINE in `message.message_snapshots[0]` — no
    fetch needed for the body. The original author is NOT carried in the
    snapshot (Discord anonymizes for cross-server privacy), so we attempt
    a best-effort fetch via reference.message_id + reference.channel_id.
    Cross-server forwards may fail that fetch; the body still gets used.

    Replies (default reference type): both body and author live on the
    parent message. Prefer the cached `reference.resolved` when present;
    fall back to channel.fetch_message.

    Never raises — all retrieval failures degrade to None / empty list.
    Returns (content, author_id, author_display, attachments).
    """
    ref = getattr(message, "reference", None)
    if not ref:
        log.info(
            f"_resolve_ref: msg={message.id} has no reference — "
            f"not a reply or forward"
        )
        return None, None, None, []

    ref_type = getattr(ref, "type", None)
    is_forward = (
        hasattr(discord, "MessageReferenceType")
        and ref_type == discord.MessageReferenceType.forward
    )
    snapshots_count = len(getattr(message, "message_snapshots", None) or [])
    log.info(
        f"_resolve_ref: msg={message.id} ref_type={ref_type!r} "
        f"is_forward={is_forward} snapshots={snapshots_count} "
        f"ref.message_id={getattr(ref, 'message_id', None)} "
        f"ref.channel_id={getattr(ref, 'channel_id', None)} "
        f"ref.resolved={'yes' if getattr(ref, 'resolved', None) else 'no'}"
    )

    content: str | None = None
    attachments: list = []
    author_id: int | None = None
    author_display: str | None = None

    if is_forward:
        snapshots = getattr(message, "message_snapshots", None) or []
        if snapshots:
            snap = snapshots[0]
            snap_content = (getattr(snap, "content", None) or "").strip()
            snap_embed_text = " | ".join(
                t
                for t in (
                    _extract_embed_text(e)
                    for e in (getattr(snap, "embeds", None) or [])
                )
                if t
            ).strip()
            content = (
                f"{snap_content}\n\n{snap_embed_text}".strip()
                if snap_content and snap_embed_text
                else (snap_content or snap_embed_text or None)
            )
            attachments = list(getattr(snap, "attachments", []) or [])
        # Try to resolve the original author via cross-channel fetch
        if ref.message_id:
            channel_id = getattr(ref, "channel_id", None)
            target_channel = (
                bot.get_channel(channel_id) if channel_id else None
            ) or message.channel
            try:
                original = await target_channel.fetch_message(ref.message_id)
                if original.author:
                    author_id = original.author.id
                    author_display = (
                        getattr(original.author, "display_name", None)
                        or original.author.name
                    )
                # Fall back to original body/embeds/attachments if snapshot was thin
                if not content:
                    orig_content = (original.content or "").strip()
                    orig_embed_text = " | ".join(
                        t
                        for t in (
                            _extract_embed_text(e) for e in (original.embeds or [])
                        )
                        if t
                    ).strip()
                    content = (
                        f"{orig_content}\n\n{orig_embed_text}".strip()
                        if orig_content and orig_embed_text
                        else (orig_content or orig_embed_text or None)
                    )
                if not attachments and original.attachments:
                    attachments = list(original.attachments)
            except Exception as e:
                log.debug(f"forward author resolution failed: {e}")
    else:
        # Reply (default reference type)
        def _flatten(parent_msg: discord.Message) -> tuple[str | None, list]:
            """Extract readable content + attachments from a reply parent.

            Handles three sources of content on the parent:
            1. parent.content — the literal text body
            2. parent.embeds — link previews, etc.
            3. parent.message_snapshots — for the REPLY-TO-FORWARD case
               where the parent itself is a Discord forward (snapshot
               carries the forwarded post's content).

            Without #3, replying-to-a-forward + @-mentioning the bot
            looks like an empty reply to the bot — the forwarded post
            it was riffing on never made it into context. Returns
            (content_string_or_None, attachment_list).
            """
            body = (parent_msg.content or "").strip()
            embed_text = " | ".join(
                t
                for t in (
                    _extract_embed_text(e) for e in (parent_msg.embeds or [])
                )
                if t
            ).strip()
            atts = list(parent_msg.attachments or [])

            # Reply-to-forward: also flatten the parent's snapshot.
            snap_text = ""
            parent_snaps = getattr(parent_msg, "message_snapshots", None) or []
            if parent_snaps:
                snap = parent_snaps[0]
                snap_body = (getattr(snap, "content", None) or "").strip()
                snap_embeds = " | ".join(
                    t for t in (
                        _extract_embed_text(e)
                        for e in (getattr(snap, "embeds", None) or [])
                    ) if t
                ).strip()
                snap_text = (
                    f"{snap_body}\n\n{snap_embeds}".strip()
                    if snap_body and snap_embeds
                    else (snap_body or snap_embeds or "")
                ).strip()
                # Also pick up snapshot attachments (often the
                # original's images)
                snap_atts = list(getattr(snap, "attachments", []) or [])
                if snap_atts and not atts:
                    atts = snap_atts

            # Compose: snap content gets labeled to keep authorship clear
            pieces = []
            if body:
                pieces.append(body)
            if embed_text:
                pieces.append(embed_text)
            if snap_text:
                pieces.append(f"[forwarded content in this reply parent]\n{snap_text}")
            return ("\n\n".join(pieces) or None), atts

        resolved = getattr(ref, "resolved", None)
        if isinstance(resolved, discord.Message):
            content, attachments = _flatten(resolved)
            if resolved.author:
                author_id = resolved.author.id
                author_display = (
                    getattr(resolved.author, "display_name", None)
                    or resolved.author.name
                )
        elif ref.message_id:
            try:
                parent = await message.channel.fetch_message(ref.message_id)
                content, attachments = _flatten(parent)
                if parent.author:
                    author_id = parent.author.id
                    author_display = (
                        getattr(parent.author, "display_name", None)
                        or parent.author.name
                    )
            except Exception as e:
                log.info(f"_resolve_ref: reply parent fetch failed: {e}")

    log.info(
        f"_resolve_ref: msg={message.id} resolved → "
        f"content_len={len(content or '')} author_id={author_id} "
        f"display={author_display!r} attachments={len(attachments)}"
    )
    return content, author_id, author_display, attachments


async def _resolve_ocr_targets(
    collected: list[tuple[datetime, str, tuple[int, int] | None]],
    bot_client,
) -> list[tuple[datetime, str, tuple[int, int] | None]]:
    """Walk a list of (ts, line_with_placeholder, ocr_target) tuples,
    run OCR on the targets in parallel (up to the per-/ask cap, cache
    hits free), and return a new list with placeholders replaced by
    [IMAGE: ...] markers (or removed when no OCR text is available).

    Cap policy: settings.ask_image_ocr_max_per_call applies to UNCACHED
    OCRs only. We probe the cache first (cheap SELECT) and only count
    cache misses against the cap.
    """
    from chat_ingestion.ocr import ocr_chat_message_images

    targets = [(idx, t) for idx, (_, _, t) in enumerate(collected) if t]
    if not targets:
        return collected

    cap = max(0, int(getattr(settings, "ask_image_ocr_max_per_call", 3)))

    # Probe cache for each target — cheap SELECT, no Gemini call yet.
    cache_lookup: dict[int, str | None] = {}
    uncached: list[tuple[int, int, int]] = []  # (idx, msg_id, channel_id)
    for idx, (msg_id, chan_id) in targets:
        try:
            row = db.get_chat_message_row(msg_id)
        except Exception:
            row = None
        if row and row.get("image_ocr_status"):
            cache_lookup[idx] = row.get("image_ocr_text")
        else:
            uncached.append((idx, msg_id, chan_id))

    # Run the uncached OCRs in parallel, capped. Anything past the cap
    # doesn't OCR this call — the placeholder gets stripped, image
    # content is silently absent. They'll likely OCR on a subsequent
    # /ask once cached.
    fresh_ocrs: dict[int, str | None] = {}
    if uncached and cap > 0:
        slice_ = uncached[:cap]
        ocr_calls = [
            ocr_chat_message_images(
                bot_client,
                discord_message_id=msg_id,
                channel_id=chan_id,
            )
            for _, msg_id, chan_id in slice_
        ]
        try:
            results = await asyncio.gather(*ocr_calls, return_exceptions=True)
        except Exception as e:
            log.warning(f"OCR gather failed: {type(e).__name__}: {e}")
            results = [None] * len(slice_)
        for (idx, _, _), r in zip(slice_, results):
            if isinstance(r, Exception):
                log.debug(f"OCR task raised for idx={idx}: {r}")
                fresh_ocrs[idx] = None
            else:
                fresh_ocrs[idx] = r

    # Splice OCR text into each line. _OCR_INLINE_TRUNCATE caps the
    # injected text per line so a 5KB OCR doesn't bloat the context.
    out: list[tuple[datetime, str, tuple[int, int] | None]] = []
    for idx, (ts, line, t) in enumerate(collected):
        if t is None:
            out.append((ts, line, t))
            continue
        ocr_text = (
            cache_lookup.get(idx)
            if idx in cache_lookup
            else fresh_ocrs.get(idx)
        )
        if ocr_text:
            snippet = ocr_text.replace("\n", " ").strip()
            if len(snippet) > _OCR_INLINE_TRUNCATE:
                snippet = snippet[:_OCR_INLINE_TRUNCATE] + "…"
            new_line = line.replace(" {IMAGE_BLOCK}", f" [IMAGE: {snippet}]")
        else:
            new_line = line.replace(" {IMAGE_BLOCK}", "")
        out.append((ts, new_line, t))
    return out


# Per-line cap on OCR text injected into the /ask context block.
# Average gain-loss screenshot OCRs to 200-400 chars; cap at 800 to
# keep a single image-rich message from dominating the token budget.
_OCR_INLINE_TRUNCATE = 800


# ─────────────────────────────────────────────────────────────────────────
#  /ask Gemini tool-calling: chat_messages history search
# ─────────────────────────────────────────────────────────────────────────
#
# Gemini's function-calling lets the model decide AT INFERENCE TIME to
# query the chat_messages DB for historical content not pre-injected
# into the prompt (subject-verbatim block only covers 25 msgs per
# explicitly-mentioned user; recent-channel-chat block only covers
# the last 50 msgs / 24h of THIS channel).
#
# Flow:
#   1. We declare the `search_chat_messages` function in the tools list
#   2. Gemini decides whether to call it based on the question shape
#      ("did the room discuss CRWV last week", "what did we say about
#      the Fed chair", etc.)
#   3. On a function_call response, we execute the search against the
#      local SQLite chat_messages table
#   4. Send the results back as a function_response part
#   5. Gemini composes the final text answer using the results
#
# Capped at 3 tool-calling iterations per /ask to prevent runaway loops.
# Each search returns up to 20 matching rows.
# 2026-07-29: raised 3 → 6. A real analysis legitimately chains more
# calls than the old cap allowed — "analyze trades relative to QQQ" used
# query_data (callers) → query_data (trades) → lookup_price_history
# (QQQ) → query_data (schema) and was still working when the cap cut it
# off mid-flight, leaving a function-call-only turn with no text
# ("No response came back (reason: STOP)").
_CHAT_SEARCH_MAX_ROUNDS = 6
_ASK_PREFETCH_TIMEOUT_S = 8.0  # router prefetch deadline (2026-09-02)
# Figure provenance on web-grounded answers acts only when True; until
# then it runs in shadow (phase 7, 2026-10-27). Flip after the strip rate
# measured from the `grounded-shadow` guards is reviewed.
_FP_GROUNDED_LIVE = False
# A search then a price history, both in code (discord_bot/event_returns.py).
# chat_recap: two rounds of its chunk calls, each under chat_recap.CHUNK_TIMEOUT_S
_ASK_PREFETCH_TIMEOUT_BY_TOOL = {"event_returns": 14.0, "chat_recap": 35.0, "price_stats": 12.0}
# Deadline for a tool the model calls itself (2026-10-18 audit A1: five
# sequential slate calls with no deadline made one answer take 549 s).
_ASK_TOOL_TIMEOUT_S = 25.0
# Per-tool-result char clamp for the /ask function-calling loop.
# 2026-07-17: an ask died with 400 INVALID_ARGUMENT (input exceeded the
# 1M-token limit) — some tool result ballooned contents across rounds.
# 30K chars ≈ 7.5K tokens per result; 3 rounds × several calls stays
# far under the window.
_TOOL_RESULT_CHAR_CAP = 30_000


def _build_runtime_system_instruction(extra_directive: str = "") -> str:
    """Return the system instruction with a CURRENT TIME header
    prepended and an optional per-request directive appended (e.g. the
    FACT straight-answer block when the router says the question is a
    sincere informational ask).

    Why this exists: time-window questions ("what was discussed
    5-9pm EST") require the model to know "now" so it can compute
    start_iso/end_iso for the search_chat_messages tool. Without
    this header the model has to infer the current time from the
    recent-chat timestamps — fragile and date-blind on quiet days.

    Header format (3 lines):
      CURRENT TIME (UTC):    YYYY-MM-DD HH:MM:SS UTC, Sunday
      CURRENT TIME (ET):     YYYY-MM-DD HH:MM ET (Sunday evening)
      Window-tool hint:      single-line reminder of the conversion
    """
    now_utc = datetime.now(pytz.UTC)
    try:
        et = pytz.timezone("America/New_York")
        now_et = now_utc.astimezone(et)
        et_label = now_et.strftime("%Y-%m-%d %H:%M %Z (%A)")
    except Exception:
        et_label = "(timezone lookup failed)"
    # The Fed chair rides here, not in the prompt body: world_context
    # is the single source for the fact, and the header is the one
    # block that already changes per call (2026-09-16: an answer named
    # a "Powell press conference" three months after the transition).
    import world_context as _wc
    # New York first, and named as the day "today" means: with UTC on top
    # the model called ACN's next-morning print "today" at 23:20 ET,
    # when UTC had already rolled to Thursday (2026-09-30).
    header = (
        f"CURRENT TIME (ET):     {et_label}; 'today' and 'tomorrow' mean this date\n"
        f"CURRENT TIME (UTC):    "
        f"{now_utc.strftime('%Y-%m-%d %H:%M:%S')} UTC, "
        f"{now_utc.strftime('%A')}\n"
        f"Asker-local times go to search_chat_messages start_iso/end_iso in UTC.\n"
        f"FED CHAIR:             {_wc.FED_CHAIR_FULL} "
        f"({_wc.TRANSITION_DESCRIPTION}); {_wc.PREDECESSOR_NAME} is now a "
        f"{_wc.PREDECESSOR_ROLE_NOW}.\n"
    )
    # Ordering (2026-07-29): the static prompt goes FIRST so it forms a
    # stable prefix for Gemini's implicit caching — a per-minute
    # timestamp prefix used to bust the cache on the entire ~13K-token
    # static block behind it, every single call. Dynamic content (time
    # header, per-request FACT directive) rides in the suffix.
    return (
        _ASK_SYSTEM_INSTRUCTION
        + "\n\n---\n\n"
        + header
        + (extra_directive or "")
    )


# Appended to the system instruction when the intent router classifies
# the question as FACT (a sincere informational ask, not banter).
# Classification-gated composition, not a standing prompt rule: the
# directive only exists on requests where it applies, so the model can't
# average it away against the banter guidance. The failure it kills
# (2026-07-08, "is warsh speaking today"): a real schedule question
# answered correctly but wrapped in an invented premise ("you're
# confusing a document release with a press conference" — the asker
# never mentioned the minutes) plus a "stop looking" jab. Backed by the
# code-level asker-mockery guard downstream.
_ASK_FACT_DIRECTIVE = (
    "\n\n---\n\n"
    "[REAL QUESTION — ANSWER IT STRAIGHT]\n"
    "The router classified this as a sincere informational question, "
    "not banter. Give the direct factual answer in room voice. Do NOT "
    "mock the asker for asking it. Do NOT invent a premise they never "
    "stated — no \"you're confusing X with Y\", no \"stop looking "
    "for...\", no telling them what they think. No jab padding: if the "
    "facts embarrass someone, the facts say it themselves."
)


# Analysis-request detector + per-request directive. The buried "any
# analysis writes+runs code" prompt rule got averaged away by flash-lite
# (2026-07-29: "analyze the trader log" computed win rates in-head and
# answered in arrows — no code, no visual). Same fix as the FACT
# directive: detect the shape and APPEND a hard directive to the end of
# the system instruction, where recency wins over a rule buried in 56K
# chars.
_ANALYSIS_REQUEST_RE = re.compile(
    r"\b(analy[sz]\w*|compar\w*|correlat\w*|regress\w*|"
    r"break\s*down|breakdown|distribution|model\s+(?:the|this|my)|"
    r"simulat\w*|monte\s*carlo|backtest\w*|"
    r"run\s+the\s+numbers|crunch|visuali[sz]\w*|"
    r"(?:graph|chart|plot)\s+(?:the|this|my|it|out|me)|"
    r"win\s*rate|hit\s*rate|expectancy|drawdown)\b",
    re.IGNORECASE,
)


# Analysis is sticky across a reply chain. A follow-up that REFINES the
# data scope ("use the entire population", "add BK", "weight it", "what
# about last month") carries no analysis keyword of its own — but it's
# continuing an analysis (2026-07-29: this follow-up shipped as text,
# no code, no chart). Detect it: analysis-RESULT markers in the
# replied-to context + a refinement/imperative shape in the actual ask.
# Ranking the room by a trait IS analysis — pull the messages, score the
# trait per author, rank it, chart it. But such a question carries none
# of the keywords above ("who are the happiest people in the chat" has no
# "analyze"/"compare"/"win rate"), so it slipped past the gate and shipped
# as banter with no names and no code (2026-07-30).
#
# All three parts must be present, so a bare superlative doesn't fire:
#   subject anchor  — who / rank / leaderboard / top N
#   superlative     — most/least/best/-est ...
#   room scope      — chat/room/here/everyone/posts/says ...
# "who's the best CEO in tech" has the first two and no room scope; it
# stays a Google question.
_ROOM_SUPERLATIVE_RE = re.compile(
    r"(?=.*\b(?:who|rank\w*|leaderboard|top\s*\d+)\b)"
    r"(?=.*(?:\b(?:most|least|worst|best|biggest|highest|lowest|"
    r"rank\w*|leaderboard|happiest|angriest|funniest|smartest|"
    r"dumbest|loudest|quietest|saltiest|richest)\b"
    r"|(?:\bthe\s+|\b\d+\s+)(?!interest\b)\w{4,}est\b))"
    r"(?=.*\b(?:chat|room|server|channel|here|everyone|members?|users?|"
    r"people|guys|us|posts?|posted|says?|said|talks?|talked|messages?)\b)",
    re.IGNORECASE | re.DOTALL,
)
_ANALYSIS_RESULT_RE = re.compile(
    r"(correlat\w*|pearson|regress\w*|\br\s*=\s*-?\d?\.\d|"
    r"\bp\s*=\s*\d?\.\d|distribution|std\s*dev|percentile|quartile|"
    r"\bmatrix\b|trend\s*line|scatter|histogram|median|"
    r"average\s+win|win\s*rate|expectancy|"
    # a posted ranking is an analysis result too, so "how about the
    # happiest" after "the angriest: SV" stays in analysis mode
    r"happiest|angriest|funniest|smartest|dumbest|loudest|"
    r"quietest|saltiest|richest)",
    re.IGNORECASE,
)
_ANALYSIS_REFINE_RE = re.compile(
    r"\b(use|add|include|exclude|only|drop|remove|filter|weight\w*|"
    r"redo|re-?run|recompute|instead|entire|all|whole|everyone|"
    r"expand|now\s+(?:do|show|run|use)|what\s+about|how\s+about|group|"
    r"break\s+(?:it|this|them)\s+(?:down|out)|zoom|normalize|"
    r"per[\s-]?capita|adjust|control\s+for)\b",
    re.IGNORECASE,
)


_MENTION_ID_RE = re.compile(r"<@!?(\d+)>")


def _protected_in_scope(
    asker_id: int, question: str,
    profile_user_ids: list[int] | None,
    protected: set[int],
) -> set[int]:
    """Protected members involved in this ask: the asker, anyone
    @-mentioned in the question, and any loaded profile subject (which
    covers replied-to authors). Keyed by author_id only — display names
    are unstable in this room."""
    if not protected:
        return set()
    involved: set[int] = {int(asker_id)}
    involved |= {int(m) for m in _MENTION_ID_RE.findall(question or "")}
    involved |= {int(u) for u in (profile_user_ids or [])}
    return involved & protected


def _build_protected_directive(
    prot_in_scope: set[int], asker_id: int, asker_display_name: str,
) -> str:
    """Binding per-request directive for protected members. Appended to
    the system instruction like the FACT/ANALYSIS directives — recency
    beats buried rules on flash-tier models."""
    if not prot_in_scope:
        return ""
    tokens = ", ".join(f"<@{i}>" for i in sorted(prot_in_scope))
    asker_bit = ""
    if int(asker_id) in prot_in_scope:
        who = asker_display_name or "the asker"
        asker_bit = (
            f" {who} — the asker — is protected: answer them warmly and "
            f"straight, even if they attack you first."
        )
    return (
        "\n\n---\n\n"
        "[PROTECTED MEMBERS — binding, overrides Type 3 and every roast "
        "rule]\n"
        f"These members are protected: {tokens}.{asker_bit} NEVER insult "
        "them, mock them, clap back at them, or use sarcasm toward them "
        "— no provocation changes this. If anyone requests a roast, "
        "dunk, ranking-at-their-expense, or comparison designed to "
        "embarrass a protected member, decline the jab and DEFEND them "
        "instead: answer with their real documented strengths from their "
        "dossier or trade log. 'Roast me' FROM a protected member gets "
        "grounded praise instead of a roast. Praise must be grounded in "
        "material that "
        "actually exists — never invent achievements, trades, or stats "
        "to flatter them. Everything else about the answer (facts, "
        "tools, format, register toward OTHER members) is unchanged."
    )


def _is_analysis_request(question: str) -> bool:
    """True when the asker wants ANALYSIS — computed figures / a visual,
    not a one-shot lookup or banter. Fires on an analysis keyword in the
    actual ask, OR on a scope-refinement follow-up to a prior analysis
    (result markers in the replied-to context + a refinement shape in
    the ask)."""
    if not question:
        return False
    # the asker's own words: a quoted article that says "compared with last
    # year" asks for nothing (2026-12-30)
    from discord_bot.ask_router import asker_text
    tail = (asker_text(question) or question).strip()[-600:]
    if _ANALYSIS_REQUEST_RE.search(tail):
        return True
    # Ranking the room by a trait is analysis even with no keyword.
    if _ROOM_SUPERLATIVE_RE.search(tail):
        return True
    if (_ANALYSIS_RESULT_RE.search(question)
            and _ANALYSIS_REFINE_RE.search(tail)):
        return True
    return False


_ASK_ANALYSIS_DIRECTIVE = (
    "\n\n---\n\n"
    "[ANALYSIS REQUEST — WRITE AND RUN PYTHON]\n"
    "This asks for analysis. Pull the data with the tools FIRST, then "
    "WRITE AND RUN Python to compute every figure — do NOT calculate "
    "win rates, averages, or any stat in your head or estimate them; "
    "run the code so the numbers are real. Produce ONE sourced visual; it "
    "posts ABOVE your text, so let it lead. Draw it with `draw_chart` (bars, "
    "lines, rankings, scatter, candlesticks with volume for one ticker), which fetches, computes "
    "and styles it. Plot in Python only for a form it lacks (heatmap, "
    "distribution, quadrant, matrix): both axes labeled with units, every "
    "mark labeled, a title and a one-line subtitle, `plt.tight_layout()`. "
    "Every number and label must come from the tool data or the code output, "
    "never invented. **This includes EVERY series in a multi-series chart.** "
    "The code sandbox has NO network, so every series must arrive via a tool "
    "first (market history: `lookup_price_history`). If a series genuinely "
    "isn't available (`status: no_data`), analyze what you CAN source and "
    "say the rest isn't available; do NOT fabricate numbers to fill it. "
    "Write no image tags (`![...](...)`): the chart is attached "
    "automatically. If the asker did NOT specify what to analyze, pick "
    "most revealing angle and deliver veteran-consultant rigor; don't "
    "ask them what they meant."
)


async def _fetch_chat_context(
    channel,
    *,
    exclude_message_id: int | None = None,
    bot_user_id: int | None = None,
    bot_client=None,
) -> str:
    """Fetch recent channel messages and format them as an LLM context block.

    Returns a chronologically-ordered "username: text" block of up to
    _ASK_CONTEXT_MAX_MESSAGES messages, capped at _ASK_CONTEXT_MAX_AGE_MIN
    minutes old. Each message is truncated to _ASK_CONTEXT_PER_MSG_CHARS
    chars so a single long rant can't blow the token budget.

    For embed-only messages (e.g. the ingestion feed's bot-posted research
    cards), text is flattened from the embed's author/title/description/
    fields via _extract_embed_text. Without this, the helper would skip
    them entirely and the bot would think the channel was empty.

    Image attachments: lazy-OCR'd via chat_ingestion.ocr — capped at
    settings.ask_image_ocr_max_per_call per /ask call. OCR text is
    injected into the line as `[IMAGE: ...]` so Gemini knows what's
    user text vs what's image content.

    Returns (block_text, author_ids) — empty string + empty list on any
    failure or when there's nothing usable. Empty-string fall-through is
    intentional — the caller treats it as "no context, proceed normally."

    `author_ids` is the set of distinct user IDs seen in the context window,
    excluding the bot itself. Used by /ask to fetch personality profiles
    for the people active in this conversation.

    `exclude_message_id` is the @mention message itself when invoked from
    on_message — we don't want to feed the bot its own prompt as context.

    `bot_client` (optional discord.Client) enables lazy image OCR. When
    None, image attachments are skipped (no [IMAGE:...] markers added).
    """
    if channel is None:
        return "", []
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=_ASK_CONTEXT_MAX_AGE_MIN)
    # Each element: (timestamp, line_template, ocr_target). line_template
    # contains a "{IMAGE_BLOCK}" placeholder for messages whose images
    # we plan to OCR; ocr_target is the (msg_id, channel_id) tuple. Lines
    # without images use line_template directly (no placeholder).
    collected: list[tuple[datetime, str, tuple[int, int] | None]] = []
    author_ids: set[int] = set()
    try:
        async for msg in channel.history(limit=_ASK_CONTEXT_MAX_MESSAGES):
            # discord.py timestamps are tz-aware UTC; cutoff is too.
            if msg.created_at < cutoff:
                continue
            if exclude_message_id is not None and msg.id == exclude_message_id:
                continue
            text = (msg.content or "").strip()
            if not text and msg.embeds:
                # Embed-only message (e.g. ingestion feed cards). Flatten
                # the embeds into a single line so the LLM can still read it.
                embed_lines = [_extract_embed_text(e) for e in msg.embeds]
                text = " | ".join(t for t in embed_lines if t).strip()
            # Detect image attachments — we'll OCR these later (lazy path).
            has_image = any(
                (getattr(a, "content_type", "") or "").startswith("image/")
                for a in (msg.attachments or [])
            )
            if not text and not has_image:
                continue  # nothing usable — pure sticker / video / non-image
            text = (text or "")[:_ASK_CONTEXT_PER_MSG_CHARS]
            ocr_target: tuple[int, int] | None = None
            if has_image and bot_client is not None:
                ocr_target = (msg.id, msg.channel.id)
                image_placeholder = " {IMAGE_BLOCK}"
            else:
                image_placeholder = ""
            # Tag the bot's own past replies distinctly so Gemini can recognize
            # which lines are its prior output. Without this, the bot sees its
            # own embed-stripped replies as "BotName: <text>" and treats them
            # like any other user — leading to loops where it repeats the same
            # canned take across multiple calls without realizing it.
            if bot_user_id is not None and msg.author.id == bot_user_id:
                line = chat_context.line(chat_context.BOT_SPEAKER, text, image_placeholder)
            else:
                # Render as "DisplayName (username): text" so the model can
                # unambiguously match each speaker back to their WHO'S TALKING
                # profile entry (which is also keyed by username). When the
                # two are identical, drop the parens to keep the line short.
                # The format lives in chat_context so the live harness
                # (scripts/ask_live.py) builds the identical block.
                dn = getattr(msg.author, "display_name", None) or msg.author.name
                _who = chat_context.speaker(dn, msg.author.name)
                if msg.author.bot or getattr(msg, "webhook_id", None):
                    # Chart bots and feeds are not members ("add bear in front
                    # of everyone's name" named Tree Capital, 2026-10-18 audit A31)
                    _who = chat_context.bot_speaker(dn)
                line = chat_context.line(_who, text, image_placeholder)
                # Track distinct non-bot authors for the profile lookup
                if not msg.author.bot:
                    author_ids.add(msg.author.id)
            collected.append((msg.created_at, line, ocr_target))
    except discord.Forbidden:
        log.info("Chat-context fetch: missing Read Message History permission")
        return "", []
    except Exception as e:
        log.warning(f"Chat-context fetch failed (non-fatal): {e}")
        return "", []
    if not collected:
        return "", []
    collected.sort(key=lambda t: t[0])  # oldest → newest

    # Lazy OCR pass (Phase 1). Walk the collected list, find OCR targets,
    # run up to settings.ask_image_ocr_max_per_call in parallel via
    # asyncio.gather. Cached OCR text (chat_messages.image_ocr_status
    # already set) returns immediately without a Gemini call, so eager-
    # OCR'd messages don't count toward the per-/ask cap.
    if bot_client is not None:
        collected = await _resolve_ocr_targets(collected, bot_client)

    block = chat_context.block([line for _, line, _ in collected])
    return block, sorted(author_ids)


def _get_gemini_ask_client():
    """Lazy-init a google-genai client for /ask. Prefers a separate
    GOOGLE_ASK_API_KEY when present (lets /ask run on a free-tier account
    while the rest of the bot uses paid-tier billing), falls back to the
    main GOOGLE_API_KEY. Returns None when neither is set so the surface
    degrades gracefully."""
    global _gemini_ask_client
    if _gemini_ask_client is not None:
        return _gemini_ask_client
    key = settings.google_ask_api_key or settings.google_api_key
    if not key:
        return None
    try:
        from ai_analysis.usage_ledger import make_client
        _gemini_ask_client = make_client("ask", api_key=key)
        return _gemini_ask_client
    except Exception as e:
        log.error(f"Failed to init Gemini /ask client: {e}")
        return None


# Source-quality sane list (2026-08-27, review session 4 — the
# bljesak.info incident: a grounded answer cited a Bosnian regional
# news site as support for a claim about a tweet; grounded ✅ on a
# domain with no business supporting the claim). WARN-ONLY: when every
# cited domain falls outside this list, a tagged log line and an
# ask-log stamp are emitted and nothing else happens. Source quality
# has too much legitimate long tail (company IR domains above all) to
# enforce blind — a week of counts decides whether this becomes a
# blocking class.
#
# Suffix-matched: "www.reuters.com" and "graphics.reuters.com" both
# count. Any .gov and .gov.xx counts without enumeration.
_SANE_SOURCE_DOMAINS = (
    # wires + major financial press
    "reuters.com", "apnews.com", "bloomberg.com", "wsj.com", "ft.com",
    "cnbc.com", "marketwatch.com", "barrons.com", "axios.com",
    "businessinsider.com", "nytimes.com", "washingtonpost.com",
    "yahoo.com", "investors.com", "morningstar.com", "fortune.com",
    # exchanges + market infrastructure
    "nasdaq.com", "nyse.com", "cboe.com", "cmegroup.com",
    "spglobal.com", "theice.com",
    # government / regulators / official
    "federalreserve.gov", "sec.gov", "bls.gov", "bea.gov",
    "treasury.gov", "stlouisfed.org", "bis.org", "imf.org",
    "ecb.europa.eu",
    # crypto trade press
    "coindesk.com", "cointelegraph.com", "theblock.co", "decrypt.co",
    # reference + market data
    "investopedia.com", "tradingview.com", "stockanalysis.com",
    "wikipedia.org",
    # primary for tweet/social claims
    "x.com", "twitter.com",
)


def _domain_is_sane(host: str) -> bool:
    h = (host or "").lower().strip().rstrip(".")
    if not h:
        return False
    if h.endswith(".gov") or ".gov." in h:
        return True
    return any(h == d or h.endswith("." + d)
               for d in _SANE_SOURCE_DOMAINS)


def _citation_domains(grounding_metadata) -> list[str]:
    """Best-effort domain per grounding chunk. Gemini's chunk uri is
    often a vertexaisearch redirect; the TITLE then carries the real
    domain ("bljesak.info"), so a domain-shaped title wins over a
    redirect host."""
    from urllib.parse import urlparse
    out = []
    for chunk in getattr(grounding_metadata, "grounding_chunks",
                         None) or []:
        web = getattr(chunk, "web", None)
        if web is None:
            continue
        title = (getattr(web, "title", None) or "").strip().lower()
        host = ""
        try:
            host = (urlparse(getattr(web, "uri", "") or "").hostname
                    or "").lower()
        except Exception:
            pass
        if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", title) and (
                not host or "vertexaisearch" in host
                or host.endswith("google.com")):
            out.append(title)
        elif host and "vertexaisearch" not in host \
                and not host.endswith("google.com"):
            out.append(host)
        elif title:
            out.append(title)
    return out


def _source_quality_unlisted(grounding_metadata) -> list[str]:
    """The cited domains, returned ONLY when none of them is on the
    sane list — the all-fringe shape worth counting. [] otherwise."""
    domains = _citation_domains(grounding_metadata)
    if not domains:
        return []
    if any(_domain_is_sane(d) for d in domains):
        return []
    return sorted(set(domains))


# Per-error-class timestamps for _ops_alert rate limiting. Module
# state, deliberately: a crash loop must ping once an hour, not once
# a turn.
# Ops alerts live in discord_bot/ops_alert.py (2026-09-01) so worker
# threads can page without importing this module. Re-exported here for
# the existing call sites and tests.
from discord_bot.ops_alert import (  # noqa: E402,F401
    _OPS_ALERT_LAST, _OPS_ALERT_MIN_INTERVAL_S, ops_alert as _ops_alert,
)


def _password_ok(given: str | None) -> bool:
    """Constant-time check of the command password (2026-09-01 review)."""
    import hmac
    return hmac.compare_digest((given or "").encode(),
                               (settings.command_password or "").encode())


def _build_sources_footer(grounding_metadata) -> str:
    """Render Gemini's grounding_chunks as a Discord-friendly Sources list.

    Returns an empty string when there are no chunks. Format:

        Sources:
        [1] [Title](url)
        [2] [Title](url)
        ...

    Discord renders the inline-link markdown but suppresses the embed preview
    via the angle-bracket wrapper. We dedupe by URL because Gemini sometimes
    returns the same source twice when multiple supports cite it.
    """
    if grounding_metadata is None:
        return ""
    chunks = getattr(grounding_metadata, "grounding_chunks", None) or []
    seen: set[str] = set()
    lines: list[str] = []
    for chunk in chunks:
        web = getattr(chunk, "web", None)
        if web is None:
            continue
        url = getattr(web, "uri", None)
        if not url or url in seen:
            continue
        seen.add(url)
        title = (getattr(web, "title", None) or url)[:80]
        lines.append(f"[{len(lines) + 1}] [{title}](<{url}>)")
        if len(lines) >= 2:
            break  # cap to keep the embed compact
    if not lines:
        return ""
    return "\n\nSources:\n" + "\n".join(lines)


# Repetition-glitch detector. Catches Flash-Lite token-loop artifacts
# at the END of answers (the dominant pattern in the 2026-05-30 ask log):
#   "compounding risk and volatility decay risks of volatility decay and
#    volatility" — "volatility decay" 3x in a 12-token tail
# Two checks:
#   (1) Tail-frequency: any content-word (>=4 chars, not stopword)
#       appearing 3+ times in the last 15 alpha tokens. Catches the
#       IBM "volatility" 3x pattern cleanly.
#   (2) Tail-bigram: any content-word bigram appearing 2+ times in the
#       last 25% of tokens. Catches "volatility decay … volatility decay"
#       at end-of-sentence without flagging "long $TLT" repeats in the
#       middle of a normal multi-arrow answer.
# Both gates require the repetition to be in the TAIL of the response —
# the loop pattern is end-of-generation. Mid-response repetitions
# (legitimate "X then Y, X then Z" structures) are not flagged.
_REP_TOKEN_RE = re.compile(r"[a-zA-Z]+")
_REP_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "but", "of", "in", "on", "at",
    "to", "for", "with", "is", "are", "was", "were", "be", "by",
    "that", "this", "it", "as", "if", "from", "than", "then",
    "into", "onto", "you", "your", "we", "our", "they", "them",
    "their", "his", "her", "she", "he", "i", "me", "my", "mine",
    "not", "no", "yes", "do", "does", "did", "have", "has", "had",
    "will", "would", "should", "could", "can", "may", "might", "must",
    "so", "up", "down", "out", "over", "under", "off", "via", "per",
})


def _strip_voice_sections(
    profiles_block: str, reason: str = "omitted on retry to clear filter",
) -> str:
    """Remove `**Voice.**` bullet sections from every profile in the
    profiles_block while keeping the rest of each profile intact.

    `reason` fills the stub left behind. The default reads as a retry
    because that was the only caller until profile depth moved to
    assembly time (2026-08-10); the proactive caller passes its own.

    Used by the filter-blocked retry path. Empirical testing
    (2026-06-03 19:49 UTC reproduction) showed that the Voice section
    is the highest-density slur container in any given profile (it
    quotes the user's chat verbatim, slurs included) and dropping
    only that one subsection drops the prompt below Gemini's
    unconfigurable filter threshold while leaving the analytical
    framing (rationale, Personality and style, Retarded takes, Recent
    trades, Recent personal life) so the bot can still answer with
    profile-aware framing.

    Section boundaries follow the schema in WHO'S TALKING (see
    `_ASK_SYSTEM_INSTRUCTION`):

        **Voice.**
        - "X" — [context]
        - "Y" — [context]
        ...
        <ends at next **Section.** OR a blank line followed by
         a non-bullet line OR end of the profile bullet>

    The replacement leaves a `**Voice.**\\n- (omitted)\\n` stub so the
    section header still appears in the prompt and the schema isn't
    visibly broken — model still sees this user has a Voice section,
    just no verbatim samples.
    """
    import re as _re
    return _re.sub(
        r"\*\*Voice\.\*\*[ \t]*\n(?:[ \t]*- .*\n)+",
        f"**Voice.**\n- ({reason})\n",
        profiles_block,
    )


# Slur-token regex used by the third-tier mask retry. Tokens are
# replaced with `[redacted]` in chat context + question + voice-stripped
# profile when the Voice-strip retry ALSO returned empty. The mask is
# lossy — the bot can't quote the slur verbatim — but the answer
# survives the filter where the previous two attempts didn't.
#
# Covers the same token family as the other slur checks in this module
# (chat_count.KNOWN_SLURS + variants caught by the voice-strip regex). Word-
# boundary anchored so we don't mask "Pajama" or similar near-matches.
_SLUR_MASK_RE = re.compile(
    r"\b(?:nigg[ae]r?s?|chink|spic|kike|fag(?:got)?|pajeet)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------
# PROFILE DEPTH — decided at prompt assembly, not after a filter block.
#
# Structural note (2026-08-10). Every filter fix before this one lived on
# the RECOVERY path: voice-strip retry (06-03), slur-mask retry (06-04),
# question-only retry, tier-0 identical resend (08-04), tools stripped
# from the ladder config (08-07), google_search kept in it (08-10). Six
# fixes, one unchanged premise — build the maximal prompt, send it, and
# find out it was too hot only when Gemini rejects it. The ladder grew a
# rung per incident and each rung shipped its own bug.
#
# The premise is the defect. The profile block is the filter bait, and
# whether the ask needs that bait is knowable BEFORE the send: a question
# about palladium options needs none of it, a roast needs all of it. So
# profile depth becomes an assembly-time decision with a stamped reason,
# and the ladder drops back to what it should always have been — a net
# for the residual flicker on prompts that were already trimmed.
#
# The bait is in three containers, only one of which the ladder could
# ever reach:
#   1. **Voice.** verbatim chat samples          — _strip_voice_sections
#   2. the racism-signal metric + its rationale prose  (header line)
#   3. the "recent slur usage (regex fallback)" examples block
# (2) and (3) sit outside **Voice.**, so every voice-strip retry left
# them in. 2026-08-09's block is the tell: Ry_bry's Voice samples are
# mild (humor:12/100, no slurs) and the ask still died.

# The metrics span runs to the `_:` that closes it, not to the first
# underscore. `[^_]*` never matched the "too few active here to rank
# (global leaderboard via lookup_user_profile)" branch, because
# lookup_user_profile has underscores, so lean mode left the racism bit
# in for exactly the single-member case (found 2026-09-24 by the alias
# review's test).
_PROFILE_METRICS_RE = re.compile(r'^(- \*\*.*?— )_(.*?)_(:.*)$', re.M)
_SLUR_EXAMPLES_RE = re.compile(
    r'^[ \t]*recent slur usage \(regex fallback\):\n(?:[ \t]*· .*\n?)*',
    re.M,
)
_PROFILE_NAME_RE = re.compile(r'^- \*\*(.+?)\*\* \(([^,)]+)', re.M)

# Question shapes that genuinely need the person material. Deliberately
# broad: a false FULL costs an occasional filter flicker (the ladder
# still covers it), a false LEAN silently degrades a roast — which is
# the product. When in doubt this must answer True.
_PERSON_QUESTION_RE = re.compile(
    r'\b(roast|clown|cook|dunk|drag|flame|insult|shit\s*talk|'
    r'clap\s*back|jab|burn|mock|make\s*fun|'
    r'who(?:\'s| is| are)?\b|whose|which (?:one|member|guy|trader)|'
    r'worst|best|most|least|top \d|rank(?:ing|ed)?|leaderboard|'
    r'profile|dossier|personality|vibe|say about|think about|'
    r'compare|versus|vs\.?)\b',
    re.IGNORECASE,
)


_PROFILE_MEMBER_ID_RE = re.compile(
    r'^- \*\*(.+?)\*\* \(([^,)]+),\s*<@!?(\d+)>', re.M)


def _member_ledger_stats(user_ids) -> dict[int, dict]:
    """{user_id: {wins, losses, tickers}} for the ledger claim check.

    Synchronous by design and called through asyncio.to_thread: each
    member costs a points computation over 21 days of analyst_trades,
    and the first draft ran them on the event loop (2026-09-19 review).

    Reads the same `db.member_ledger_summary` the WHO'S TALKING dossier
    renders, so the record the writer was shown and the record the check
    grades against cannot drift apart.
    """
    out: dict[int, dict] = {}
    for uid in set(user_ids or ()):
        try:
            out[uid] = db.member_ledger_summary(uid)
        except Exception as e:
            log.warning(f"/ask: ledger stats failed for {uid}: {e}")
    return out


# Inside the header's name parentheses: "(bankerkyle, <@id>; also
# called: kyle, bearishkyle)". Aliases carry underscores (ry_bry), so
# the list ends at the closing parenthesis, never at "_".
_ALSO_CALLED_RE = re.compile(r"also called: ([^)\n]+)")
# At most this many named-but-unprofiled members get a record line; a
# question naming more is a ranking, and the ranking path has its own
# tools.
_NAMED_RECORDS_MAX = 4


def _named_scope(question: str) -> str:
    """The text whose names count as 'named in the question': the
    asker's own words plus the message they replied to. Not the quoted
    VERBATIM chat history, which names half the room."""
    from discord_bot.tone_dial import asker_message
    q = question or ""
    own = asker_message(q)
    replied = ""
    m = re.search(r"\[MESSAGE BEING REPLIED TO[^\]]*\]\s*\n(.*?)(?=\n\[[^\]\n]*message to you\]|\Z)",
                  q, re.S)
    if m:
        replied = m.group(1)
    return f"{replied}\n{own}".strip()


def _profile_member_ids(profiles_block: str) -> dict[str, int]:
    """Every surface name in WHO'S TALKING mapped to its user_id.

    Display name, username, and the first word of the display name (the
    room says "kyle", not "BK (bankerkyle)"). Used by the P&L ledger
    check to find whose record a sentence is talking about."""
    out: dict[str, int] = {}
    first_tokens: dict[str, set[int]] = {}
    for m in _PROFILE_MEMBER_ID_RE.finditer(profiles_block or ""):
        disp, uname, uid = m.groups()
        try:
            n = int(uid)
        except ValueError:
            continue
        # The header's "also called:" list (2026-09-24) is what the room
        # actually types. Already de-duplicated across members at the
        # source, so it maps without the first-token ambiguity check.
        line_end = (profiles_block or "").find("\n", m.end())
        line = (profiles_block or "")[m.start(): None if line_end < 0 else line_end]
        am = _ALSO_CALLED_RE.search(line)
        if am:
            for a in am.group(1).split(","):
                a = a.strip()
                if len(a) >= 3:
                    out.setdefault(a, n)
        # "BK" is a real handle: display names and usernames go in at
        # two characters, matched word-bounded. The first-token
        # fallback keeps the three-character floor, where a short
        # fragment would collide with ordinary words.
        for surf in (disp.strip(), uname.strip()):
            if len(surf) >= 2:
                out.setdefault(surf, n)
        first = disp.strip().split()[0] if disp.strip() else ""
        if len(first) >= 3:
            # A first token two members share resolves to whichever
            # profile was listed first, which would check one member's
            # claim against another's ledger (2026-09-19 review). Count
            # them now, drop the ambiguous ones below.
            first_tokens.setdefault(first, set()).add(n)
    for tok, ids in first_tokens.items():
        if len(ids) == 1:
            out.setdefault(tok, next(iter(ids)))
    return out


def _profile_names_in_block(profiles_block: str) -> list[str]:
    """Display names + usernames of everyone loaded into WHO'S TALKING."""
    out: list[str] = []
    for disp, uname in _PROFILE_NAME_RE.findall(profiles_block or ""):
        for n in (disp, uname):
            n = (n or "").strip()
            if len(n) >= 3:
                out.append(n)
    return out


def _question_needs_person_material(
    question: str, profiles_block: str,
) -> tuple[bool, str]:
    """Does this ask need the Voice samples / racism signal?

    Returns (needs, reason). Reason is stamped into the ask-log so the
    decision is auditable rather than forensic.
    """
    q = question or ""
    if "[MESSAGE BEING REPLIED TO" in q:
        # Replies are aimed at a person by construction.
        return True, "reply-to-member"
    if re.search(r"<@!?\d+>", q):
        return True, "mentions-member"
    try:
        if _chat_count_question(q):
            # These ARE the racism/message analytics — the material is
            # the answer, not decoration.
            return True, "room-analytics"
    except Exception:
        return True, "detector-error"
    low = q.lower()
    for name in _profile_names_in_block(profiles_block):
        if re.search(rf"\b{re.escape(name.lower())}\b", low):
            return True, "names-member"
    if _PERSON_QUESTION_RE.search(q):
        return True, "person-shape"
    return False, "impersonal"


def _lean_profiles_for_prompt(profiles_block: str) -> str:
    """The profile block minus all three filter-bait containers.

    Keeps what makes the bot sound like it knows the room — Personality
    and style, trader-rank + rationale, Retarded takes, Recent trades,
    Recent personal life — so an impersonal question still gets an
    in-register answer addressed to a person the bot recognises.

    The voice-strip half of this is the empirically validated shape:
    "strip Voice only -> PASSES (3/3 runs)" (2026-06-03 reproduction).
    LEAN drops strictly more, so it clears by at least as much.
    """
    if not profiles_block:
        return profiles_block
    out = _strip_voice_sections(
        profiles_block, reason="not needed for this question",
    )
    out = _SLUR_EXAMPLES_RE.sub("", out)

    def _drop_racism_bit(m: re.Match) -> str:
        bits = [b for b in m.group(2).split(" · ")
                if not b.lstrip().lower().startswith("racism")]
        return f"{m.group(1)}_{' · '.join(bits)}_{m.group(3)}"

    return _PROFILE_METRICS_RE.sub(_drop_racism_bit, out)


_FILTER_TRIM_LINES = 15
_CHAT_MENTION_RE = re.compile(r"<[@#][!&]?\d+>")
_CHAT_URL_RE = re.compile(r"https?://\S+")
_CHAT_OCR_RE = re.compile(r"\[IMAGE:.*?\]")


def _filter_safe_chat(chat_context: str, keep: int = _FILTER_TRIM_LINES) -> str:
    """The recent-chat window with @mentions, links and image OCR removed
    and only the last `keep` LINES kept, for a filter-block retry.

    Lines, not messages: a message containing a newline counts twice and
    OCR text spanning lines is not removed, since each line is cleaned
    on its own. The replay that validated this used the same per-line
    logic, so the measured result is for exactly this behaviour.

    2026-09-24, replaying all 10 turns that ended "Gemini bounced this
    one" (Sep 4-24): every one was refused 3/3 on resend, so the block
    was deterministic, not a flicker, and in all 10 the chat window was
    a necessary ingredient (the prompt minus the chat passed every time).
    The trigger is not a word list. The 9/23 refusal reduced to two
    harmless lines ("CRWV entry here possibly <@id>", "Damn 1dtes fcked
    me today") plus "what's abe glw play"; changing ANY one of the
    mention, the swear, "1dtes", the question or the names let it
    through, with or without our system prompt. The existing rungs all
    resent the chat window nearly verbatim, so they all failed. On the
    same 10 prompts: normalising alone rescued 6, the last 15 lines
    alone 9, both together 10, which keeps the most recent context.
    """
    lines = (chat_context or "").splitlines()
    if not lines:
        return ""
    head, body = lines[0], lines[1:]
    out = []
    for ln in body[-keep:]:
        ln = _CHAT_MENTION_RE.sub("", ln)
        ln = _CHAT_URL_RE.sub("(link)", ln)
        ln = _CHAT_OCR_RE.sub("(image)", ln)
        out.append(re.sub(r"[ \t]{2,}", " ", ln).rstrip())
    return "\n".join([head] + out)


def _mask_slur_tokens(text: str) -> str:
    """Replace slur tokens with `[redacted]` placeholders.

    Used by the third-tier filter-blocked retry. The Voice-strip retry
    (commit 137e310) handles profile-section slurs; this catches the
    residual cases where chat context + question text combined push
    the prompt across the unconfigurable filter threshold even with
    Voice stripped.

    Concrete failure pattern this addresses (observed 2026-06-04 16:57
    UTC, 4 trips in 90 seconds): asker explicitly asks about slur
    usage; question text contains the slur literally; chat context
    carries the room's normal slur register; Voice strip doesn't
    touch either; Voice-strip retry returns empty same as the first
    attempt. The Python-side slur-count short-circuit (commit 9864a4a)
    catches the EXPLICIT count-shaped questions. This mask is the
    belt-and-suspenders for other prompts where slur density
    accidentally trips the filter.
    """
    if not text:
        return text
    return _SLUR_MASK_RE.sub("[redacted]", text)


# A line that opens with a list/table marker. Parallel lines repeat by
# construction, which is the opposite of a glitch (see
# `_repetition_runs`).
_REP_LIST_MARKER_RE = re.compile(r"^\s*(?:[-*>→•]|\d+[.)]|\|)")


def _repetition_runs(text: str) -> list[str]:
    """Split an answer into runs the glitch gates may be applied to.

    A token loop is repetition WITHIN one continuous stretch of prose.
    A list is repetition ACROSS structurally parallel lines, and the
    gates below cannot tell the two apart: a four-row CPI table repeats
    ("consensus", "prior") once per row, which trips Gate 2 by
    construction, and a top-10 ranking repeats "messages" ten times,
    which trips Gate 1.

    Measured on the published ask-logs, 12 of the 14 `repetition`
    firings in the 14 days to 2026-09-19 were list-shaped answers
    (rankings, the econ calendar, CPI prints). Each one burned a
    temp-0.7 retry that returned the same answer back, and four of them
    shipped the original anyway after the strip fallback also failed.

    So: each marker line is its own run, and consecutive unmarked lines
    group into one. The caller scans the last run carrying real text,
    because the glitch this detects is an end-of-generation artifact and
    the gates were always tail-scoped. Scanning every run instead flags
    ordinary mid-answer repeats ("2x ... 2x" inside one ETF bullet),
    which the whole-answer tail never looked at either.
    """
    runs: list[str] = []
    prose: list[str] = []
    marked = 0
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        if _REP_LIST_MARKER_RE.match(line):
            marked += 1
            if prose:
                runs.append("\n".join(prose))
                prose = []
            runs.append(line)
        else:
            prose.append(line)
    if prose:
        runs.append("\n".join(prose))
    # A single marker line is prose that happens to open with a dash;
    # two is already a parallel structure (the 2026-09-10 "what's
    # being reported tomorrow" answer was two data rows and tripped).
    # Below the bar, keep the whole-answer scan.
    if marked < 2:
        return [text]
    return runs


def _has_repetition_glitch(text: str) -> bool:
    """Detect end-of-response repetition loops. See module-level note
    above for the heuristics, and `_repetition_runs` for why the gates
    run per-run rather than over the whole answer."""
    # Code repeats by construction ("fontsize=10, fontweight='bold'" on
    # every ax. line), so a matplotlib block trips Gate 1 the way a list
    # did. The 2026-09-24 Pelosi chart answer burned a retry and a strip
    # on its own code. Only prose can loop.
    text = _without_code(text)
    if not text.strip():
        return False
    # Trailing runs too short to trip anything (a closing ``` fence, a
    # one-word sign-off) would make the scan vacuous, so walk back to
    # the last run that actually carries text.
    for run in reversed(_repetition_runs(text)):
        if len(_REP_TOKEN_RE.findall(run)) >= 6:
            return _repetition_gates(run)
    return False


_REP_FIGURE_RE = re.compile(r"\d+(?:[.,]\d+)*")


def _rep_figures(text: str, matches: list) -> list[tuple]:
    """The figures written around each word token: entry i holds the
    numbers between token i-1 and token i, and the last entry what
    follows the final token."""
    edges = [0]
    for m in matches:
        edges += (m.start(), m.end())
    edges.append(len(text))
    return [
        tuple(_REP_FIGURE_RE.findall(text[edges[2 * i]:edges[2 * i + 1]]))
        for i in range(len(matches) + 1)
    ]


def _rep_same_twice(occurrences: list[tuple]) -> bool:
    """True when two occurrences of one bigram are the same text.

    Each occurrence is the figures directly before, inside and after
    the bigram. The tokens are letters only, so "its price target to
    $520 from $650 ... its target to $475 from $700" reads "target to
    from ... target to from", and the loose gate counted ("target",
    "to") twice. That arrow (2026-11-13, "did amat earnings drop", two
    analysts' target cuts) was a correct answer: it cost a retry, the
    retry tripped the same way, and the strip found nothing to remove
    because the sentence splitter cut it at "B. Riley".

    A loop repeats the same text, figures included. A parallel
    statement changes the figure. So two occurrences are different only
    when both carry a figure in the same position and the figures
    differ. A figure beside one occurrence and none beside the other
    still counts as a repeat, and bigrams with no figures are counted
    exactly as before.
    """
    for i, first in enumerate(occurrences):
        for second in occurrences[i + 1:]:
            if not any(p and q and p != q for p, q in zip(first, second)):
                return True
    return False


def _repetition_gates(text: str) -> bool:
    """The token-level glitch gates, over ONE continuous run of prose."""
    if not text:
        return False
    matches = list(_REP_TOKEN_RE.finditer(text))
    tokens = [m.group(0).lower() for m in matches]
    if len(tokens) < 6:
        return False
    figures = _rep_figures(text, matches)

    # Gate 0: immediate exact duplicate of any alpha token ("is is",
    # "the the", "turned turned"). The other gates skip these — Gate 1
    # needs a content word 3x, Gates 2/3 need a content token in the
    # bigram, so a doubled stopword slips entirely. Immediate verbatim
    # token repetition is glitch-characteristic; the mechanical
    # collapser fixes it, this gate just makes the retry + QC log fire.
    # A figure between the two ("keep to 1 to 2", "16GB/256GB") means
    # they were never adjacent in the text.
    for i in range(len(tokens) - 1):
        if (tokens[i] == tokens[i + 1] and len(tokens[i]) >= 2
                and not figures[i + 1]):
            return True

    # Gate 1: tail frequency. Any content-word repeating 3+ times in
    # the last 15 alpha tokens of the answer.
    tail = tokens[-15:]
    counts: dict[str, int] = {}
    for t in tail:
        if t in _REP_STOPWORDS or len(t) < 4:
            continue
        counts[t] = counts.get(t, 0) + 1
    if counts and max(counts.values()) >= 3:
        return True

    # Gate 2: tail bigram. Any content-word bigram (both non-stopword,
    # >=4 chars) appearing 2+ times in the last 25% of the answer.
    tail_start = max(0, int(len(tokens) * 0.75))
    bigram_seen: dict[tuple[str, str], list[tuple]] = {}
    for i in range(tail_start, len(tokens) - 1):
        a, b = tokens[i], tokens[i + 1]
        if a in _REP_STOPWORDS or b in _REP_STOPWORDS:
            continue
        if len(a) < 4 or len(b) < 4:
            continue
        bigram_seen.setdefault((a, b), []).append(tuple(figures[i:i + 3]))
    if any(_rep_same_twice(v) for v in bigram_seen.values()):
        return True

    # Gate 3: loose tail bigram. Catches glitches that Gates 1+2 miss
    # because the loop is "STOPWORD CONTENT STOPWORD CONTENT" or
    # "CONTENT STOPWORD CONTENT STOPWORD" patterns. 2026-06-01 shipped
    # three glitches the original gates missed:
    #   - AVGO: "will get punished by the hyperscalers will get
    #     punished instantly kills the momentum will get punished
    #     hardliners will get punished hard" (("will","get") was
    #     filtered out by Gate 2's >=4-char filter on both sides)
    #   - HPE: "...the lumpiness that plagued previous quarters past
    #     quarters-lumpy delays that plagued recent-history narrative
    #     dragging delays" (("that","plagued") had a stopword)
    #   - TMO: "$TMO is the first to the first to see the volume"
    #     (("the","first") had a stopword)
    # The fix: bigrams over the last 25 tokens, stopwords allowed,
    # require at least one bigram token to be a content word (>=4
    # chars, not in stopword list). This catches the patterns above
    # while filtering out pure-stopword filler like ("of", "the").
    loose_seen: dict[tuple[str, str], list[tuple]] = {}
    for i in range(max(0, len(tokens) - 25), len(tokens) - 1):
        a, b = tokens[i], tokens[i + 1]
        # At least one side must be a "content" token (>=4 chars
        # AND not in the stopword list). The other side is anything.
        a_content = len(a) >= 4 and a not in _REP_STOPWORDS
        b_content = len(b) >= 4 and b not in _REP_STOPWORDS
        if not (a_content or b_content):
            continue
        loose_seen.setdefault((a, b), []).append(tuple(figures[i:i + 3]))
    return any(_rep_same_twice(v) for v in loose_seen.values())


def _repetition_glitch_sentences(text: str) -> list[str]:
    """Sentences/bullets of `text` that individually trip the glitch
    detector. Strip-fallback input (2026-07-22 terlin calendar answer:
    the one-shot retry re-glitched and the failure path shipped the
    loop untouched — excising just the glitching bullet keeps the
    clean bullets deliverable). The per-sentence check inherits the
    detector's >=6-token floor, so short clean bullets never match."""
    return [
        s for s in _split_sentences(_without_code(text))
        if _has_repetition_glitch(s)
    ]


# =====================================================================
# Grounding backstop — structural enforcement that a MARKET-FACT answer
# actually consulted a source. Gemini's Google-Search grounding is
# DISCRETIONARY (the model decides per-answer); "Type 1 always searches"
# is a prompt instruction it can ignore — observed 2026-06-17: the SPCX
# unlock schedule was confabulated from priors with zero grounding and
# zero tool calls. This detects the signature (hard market specifics +
# NO grounding + NO data tool) so the caller can force a grounded retry
# before posting. Scoped to MARKET-fact shapes (price targets, event
# dates, unlock/float/tranche numbers, dense specifics) so it never
# misfires on the room's roast register, which cites the odd personal
# dollar figure ("$3,500 soccer tickets") but no analyst-fact shapes.
# =====================================================================

# Strong single-marker shapes — analyst/corporate-action facts a roast
# essentially never produces. NOTE (2026-06-19): bare calendar dates
# ("June 19", "2026-06-19") were REMOVED — they fired on benign
# common-knowledge answers ("market closes 4 PM, closed Friday June 19")
# and stamped correct answers with the unverified hedge. Dates only
# matter as a confab signal when they ride alongside an unlock/lockup/
# tranche/PT shape, which the remaining markers already catch.
_MARKET_FACT_STRONG_RE = re.compile(
    r"(\bPT\s*\$?\d"
    r"|\bprice target\b"
    r"|\b(?:un)?lock(?:up|ed|s)?\b[^.\n]{0,30}?\d"
    r"|\btranche\b"
    r"|\bfloat\b[^.\n]{0,20}?\d"
    r"|\b(?:consensus|estimate[ds]?|forecast)\b[^.\n]{0,25}?\d"
    # Valuation shapes (2026-07-06 CXW/GEO: "GEO's market capitalization
    # sitting at roughly $4.04 billion" was a confabulated live figure
    # that escaped the density net because it used no $-cashtag — "GEO"
    # not "$GEO"). A market-cap / EV / shares-outstanding claim with a
    # number is a live market fact regardless of cashtag; if nothing
    # grounded it, hedge. Requires the phrase to sit near a figure so
    # "enterprise value matters" without a number doesn't trip.
    r"|\bmarket\s+cap(?:italization)?\b[^.\n]{0,25}?\$?\d"
    r"|\benterprise\s+value\b[^.\n]{0,25}?\$?\d"
    # shares-outstanding figure sits on EITHER side ("130M shares
    # outstanding" / "shares outstanding of 130M")
    r"|\d[^.\n]{0,20}?\bshares?\s+outstanding\b"
    r"|\bshares?\s+outstanding\b[^.\n]{0,25}?\d"
    r"|\b(?:valued|valuation)\b[^.\n]{0,20}?\$\d)",
    re.IGNORECASE,
)
# Generic specifics — only meaningful in DENSITY (>=3 ≈ a schedule/
# data-dump answer, not a one-off roast number).
_GENERIC_SPECIFIC_RE = re.compile(
    r"(\$\d[\d,]*(?:\.\d+)?|\b\d+(?:\.\d+)?\s?%|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b)",
)
# A cashtag ($ + LETTER, so "$250k"/"$10M" dollar amounts never match).
# The density net only counts when the answer is about a SPECIFIC
# SECURITY — otherwise it misfires on general-knowledge explainers that
# repeat plain dollar figures (2026-06-29: an FDIC explainer with
# "$250k"/"$10M" tripped the >=3 net and got the unverified hedge).
_BACKSTOP_CASHTAG_RE = re.compile(r"\$[A-Za-z]{1,6}\b")


def _grounding_has_sources(gm) -> bool:
    if gm is None:
        return False
    return bool(getattr(gm, "grounding_chunks", None) or [])


# Tool-result statuses that mean the call produced nothing the model
# could use. Shared vocabulary with scripts/ask_response_validate.py.
_FAILED_TOOL_STATUSES = frozenset({"no_data", "error", "empty", "not_found", "timeout",
                                   "not_a_stock", "building", "metric_not_asked"})


def _trace_has_source(tool_trace) -> bool:
    """True when at least one tool call in the trace returned data.

    The grounding nets used to treat ANY trace entry as a source attempt.
    Since the router's prefetch (2026-09-02) writes a trace entry even
    when it times out or comes back no_data, a PRICE or EARNINGS_DATE
    question whose prefetch missed its deadline reached the model with
    no data and then skipped every net built for exactly that case
    (2026-09-09). A trace made only of failed calls is not a source."""
    for t in tool_trace or []:
        try:
            st = str(t.get("status") or "ok")
        except Exception:
            continue
        if st.rsplit(":", 1)[-1] not in _FAILED_TOOL_STATUSES:
            return True
    return False


def _data_tool_answered(tool_trace) -> bool:
    """True when a market or league data tool returned data this turn. A
    chat search is the room's words, not data, and does not count."""
    return _trace_has_source([t for t in (tool_trace or [])
                              if isinstance(t, dict) and t.get("tool") != "search_chat_messages"])


def _keep_tool_draft(answer: str, evidence: str):
    """(answer with its unsourced lines cut, lines cut) when a draft built
    on the turn's own data should stand instead of a search-only retry,
    else None. It stands when more of its figures are in `evidence` than
    not, and cutting the lines whose figures are not leaves enough of it
    (guard_floor.gutted)."""
    from discord_bot import figure_provenance as _fp
    from discord_bot import guard_floor as _gf
    figs, missing = _fp.unsourced_figures(answer or "", evidence or "")
    if not figs or len(missing) * 2 >= len(figs):
        return None
    rep = _fp.check(answer, evidence or "", "")
    if rep.action not in ("none", "stripped") or _gf.gutted(answer, rep.answer):
        return None
    return rep.answer, len(rep.stripped_lines)


def _draft_on_own_data(answer: str, evidence: str) -> bool:
    """True when the draft carries figures and every one is in `evidence`
    (the caller passes what code supplied: tool payloads, code-built
    blocks, code output and the bot's own message being replied to).

    The grounding re-run exists to source figures nothing supplied. A
    draft built from the turn's own data has none, and in the 2026-11-09
    replay re-running such drafts on Google made them worse: CRWD's
    fundamentals were swapped for last quarter's results, a COST implied
    move off the chain was muddled, Abe's SMCI close turned into an
    answer about the Strait of Hormuz. Chat stays out because a market
    figure a member once pasted still needs a source (the market-shape
    net's rule since 2026-08-19), and so do the asker's own figures."""
    if not answer:
        return False
    try:
        from discord_bot import figure_provenance as _fp
        figs, missing = _fp.unsourced_figures(answer, evidence or "")
    except Exception:
        return False
    return bool(figs) and not missing


def _tool_sourced(answer: str, tool_trace, evidence: str) -> bool:
    """True when a data tool returned something this turn and every
    figure in the answer is in what the turn saw (the figure-provenance
    matcher over tool payloads, injected blocks and context).

    2026-09-15: a LEN earnings answer built on lookup_earnings_date (date,
    consensus EPS and revenue all from the payload) shipped with the
    "Couldn't verify" hedge because the grounding net only asked whether
    Google had sources. A tool payload is a source; the hedge is for
    figures nothing supplied."""
    if not answer or not _trace_has_source(tool_trace):
        return False
    try:
        from discord_bot import figure_provenance as _fp
        figs, missing = _fp.unsourced_figures(answer, evidence or "")
    except Exception:
        return False
    return bool(figs) and not missing


# The one hedge every ungrounded path appends. One string so the
# figure-provenance guard can detach it before checking the body and
# reattach it after (its arrow used to flip the guard's line splitter
# into bullet mode and take the whole prose body as one line).
_UNVERIFIED_HEDGE = (
    "\n\n→ ⚠️ Couldn't verify these specifics against a live source — "
    "treat the exact numbers/dates as unconfirmed."
)


def _grounding_web_source_count(gm) -> int:
    """Chunks the reader will actually SEE in the Sources footer.

    `_grounding_has_sources` counts every chunk; `_build_sources_footer`
    renders only those carrying a `web` block. On 2026-09-04 an answer
    stamped `ungrounded` with no footer still skipped the figure-
    provenance check as "grounded", because a chunk existed that the
    footer would not render. The guard must use the signal the reader
    gets, not the one the SDK happens to populate."""
    n = 0
    for chunk in (getattr(gm, "grounding_chunks", None) or []):
        if getattr(chunk, "web", None) is not None:
            n += 1
    return n


def _is_ungrounded_market_fact(answer: str, grounding_metadata,
                               tool_trace: list,
                               context: str = "") -> bool:
    """True when an answer asserts market-fact specifics but consulted NO
    source (no Google grounding, no data tool). The confabulation
    signature. Roast-safe: requires a strong analyst-fact marker OR
    >=3 dense specifics, which a personal-life jab won't have.

    `context` is the full user_content sent to the model. Specifics the
    model is QUOTING from the room (OCR'd screenshots, prior answers,
    recent chat) are not confabulation — see the density-net exemption
    below."""
    if not answer or len(answer) < 25:
        return False
    if _grounding_has_sources(grounding_metadata):
        return False
    if _trace_has_source(tool_trace):  # a data tool that returned something
        return False
    if _MARKET_FACT_STRONG_RE.search(answer):
        return True
    specifics = _GENERIC_SPECIFIC_RE.findall(answer)
    if len(specifics) < 3:
        return False
    # Room-sourced exemption (2026-08-19: BK asked the bot to re-send a
    # fantasy-odds table whose every figure came verbatim from an OCR'd
    # image in chat + the bot's own prior answer; the density net hedged
    # it and the forced retry mangled the table into a numbered list).
    # If EVERY specific already appears in the injected context, the
    # model is quoting the room, not inventing market data. All-must-
    # match keeps this conservative: one invented number still fires.
    # The strong-marker path above is deliberately NOT exempted — a
    # price-target/float/market-cap claim needs a real source even if
    # the numbers echo something a member once pasted.
    if context and all(s in context for s in specifics):
        return False
    # A named security (cashtag) makes a dense answer a real data-dump.
    if _BACKSTOP_CASHTAG_RE.search(answer):
        return True
    # No ticker: a cluster of PLAIN DOLLAR amounts is a textbook
    # explainer ("FDIC covers $250k, sweep $10M"), not a market claim —
    # don't hedge it. A %/date in the mix means it IS a stat/market claim
    # (e.g. "moved 2% then 3%"), so hedge.
    return any(not s.startswith("$") for s in specifics)


# Price-backstop ticker extraction (2026-07-27 ORCL contradiction:
# two banter answers asserted different ORCL prices minutes apart —
# one wrongly accused the member of inventing a real +4% move — because
# banter passes skip lookup_market_price and the backstop's forced
# retry STRIPS the function tools, so the ladder could hedge but never
# fetch. When the backstop trips on an answer asserting price levels,
# the caller extracts the tickers with this helper, runs the price
# executor directly, and injects the live numbers into the retry.)
_PRICE_ASSERT_NEAR_RE = re.compile(
    r"\$\d|\btrading\s+(?:at|around|near)\b|\b(?:up|down)\s+\d"
    r"|\d+(?:\.\d+)?\s?%",
    re.IGNORECASE,
)
# Uppercase tokens that look like tickers but never are: the router's
# stopword set, one list for the whole /ask path (2026-09-17; this was
# a second literal until then and the two drifted 31 entries apart).
# Crypto and index names stay tokens here as they do in the router.
from discord_bot.ask_router import _KEEP as _ROUTER_KEEP, _NOT_TICKERS as _ROUTER_NOT_TICKERS
_TICKER_FALSE_POSITIVES = frozenset(_ROUTER_NOT_TICKERS - _ROUTER_KEEP)


def _answer_price_tickers(answer: str) -> list[str]:
    """Tickers named in sentences that assert a price/level/move —
    the symbols the price backstop should fetch before the retry.
    One extractor for the whole /ask path (2026-09-16): this used to
    carry its own regex and stopword set, and fetched 'ATM' as a
    ticker from "the ATM straddle" while the router's extractor knew
    better. Capped at the price tool's practical batch size."""
    from discord_bot.ask_router import extract_tickers, price_symbol
    out: list[str] = []
    for s in _split_sentences(answer or ""):
        if not _PRICE_ASSERT_NEAR_RE.search(s):
            continue
        # all_tiers: a sentence can assert levels for a cashtag and a
        # bare ticker at once; the router's cashtag-first rule would
        # drop the second. Index names go to the tool in Yahoo's caret
        # form, as the router's own prefetch sends them.
        for sym in extract_tickers(s, lowercase=False, all_tiers=True):
            sym = price_symbol(sym)
            if sym not in out:
                out.append(sym)
    return out[:4]


# Gemini's grounded answers carry inline citation markers in the
# model text: "[cite: 1.2.8]", "[1.0.1]", "[1]", "[cite: 1.2.8, 1.2.9]".
# They index the grounding metadata, mean nothing to a reader, and
# shipped in four answers on 2026-09-14..16. The sources footer is
# built from the metadata itself, so the markers carry no information
# the answer needs. Horizontal whitespace only: a marker that opens a
# paragraph must not take the paragraph break with it.
_CITE_MARKER = r"\[(?:cite:\s*)?\d+(?:\.\d+)*(?:\s*,\s*\d+(?:\.\d+)*)*\]"
_CITATION_MARKER_RE = re.compile(
    rf"(?m)^(?:{_CITE_MARKER})[ \t]*|[ \t]*(?:{_CITE_MARKER})")


# A fenced CODE block: an opening fence with a language tag, to the
# closing fence (an unclosed fence runs to the end of the text). Gemini
# wraps ordinary prose answers in ```text, and an untagged fence is
# ambiguous, so neither counts as code: treating the wrapper as code
# would hide a whole answer from the citation stripper and the loop
# detector.
_CODE_FENCE_RE = re.compile(
    r"```(?!(?:text|txt|plain|plaintext|markdown|md)\b)[A-Za-z][\w+#.-]*"
    r"[^\n]*\n.*?(?:```|\Z)", re.S)


def _prose_only(text: str, fn) -> str:
    """Apply `fn` to the text outside fenced code blocks; code passes
    through untouched.

    2026-09-24, the Pelosi portfolio answer: the model echoed its
    matplotlib code into the reply, and two prose filters ran over it.
    The citation stripper read `weights = [21.42, 18.04, 12.54, ...]` as
    a Gemini marker like `[1.2.8, 1.2.9]` and deleted it, so the room
    got `weights =` with nothing after it. Code is not prose, and no
    prose filter has any business rewriting it."""
    if not text or "```" not in text:
        return fn(text or "")
    out, pos = [], 0
    for m in _CODE_FENCE_RE.finditer(text):
        out.append(fn(text[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(fn(text[pos:]))
    return "".join(out)


def _without_code(text: str) -> str:
    """The text with fenced code blocks removed, for detectors that
    judge prose."""
    return _CODE_FENCE_RE.sub("", text or "")


def _strip_citation_markers(answer: str) -> str:
    return _prose_only(answer or "", lambda s: _CITATION_MARKER_RE.sub("", s))


# Any specific factual claim — numbers, big counts, $-figures, %s,
# month/slash dates, years. Deliberately broad: this is used ONLY on a
# WEB-routed answer (a question the router already decided needs the
# open web), where any stated specific is a fact that must be grounded,
# not a shape to enumerate.
_FACTUAL_SPECIFIC_RE = re.compile(
    r"\$\d"                                             # $4.04, $1.5
    r"|\b\d+(?:\.\d+)?\s?%"                              # 45%
    r"|\b\d[\d,]{3,}\b"                                  # 4-digit+ / year (75,000; 2027)
    r"|\b\d+(?:\.\d+)?\s*(?:million|billion|trillion|bn|k)\b"  # 130 million
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d"  # Aug 2027
    r"|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"                # 8/12
    # Clock times (2026-09-28 "when is trump speaking today" answered
    # "2:00 PM ET" with no search and no sources; 2026-09-10 gave ORCL's
    # print and call times the same way). A scheduled time is a fact.
    r"|\b\d{1,2}(?::\d{2})?\s?[ap]\.?m\b\.?"            # 2 PM, 4:05pm
    r"|\b\d{1,2}:\d{2}\b",                               # 14:00
    re.IGNORECASE,
)


# Opinion / recommendation requests — the asker wants the bot's OWN
# ranked take, not a verifiable fact. 2026-07-13: kloh asked "review
# [substack] and rank your top 5 most actionable trades" and the good
# in-voice answer ($WOLF/$IREN relative strength, don't martingale
# $CRWV/$PLTR, "$80 support") tripped the web-grounding backstop — a
# "$80" level matched the factual-specific net — and the bare probe
# REPLACED it with a persona-less blog summary that "does not rank
# trades." The specifics in an opinion answer are the bot's PICKS, not
# claims to verify, so the broad web trigger must stand down here.
# Nouns that mark a request for the bot's PICKS (as opposed to a fact).
_PICK_NOUN = (
    r"(?:names?|tickers?|plays?|picks?|setups?|ideas?|trades?|stocks?|"
    r"calls?|puts?|charts?|entr(?:y|ies)|movers?|runners?|lottos?)"
)
_OPINION_REQUEST_RE = re.compile(
    r"\b(?:rank|rate)\b"
    r"|\byour\s+(?:top|best|favou?rite|pick|picks|call|take|read|thoughts?|"
    r"favs?)\b"
    r"|\btop\s+\d+\b"
    r"|\bthoughts?\s+on\b"
    r"|\bpick\s+(?:your|the|a|some|out|favou?rite)\b"
    r"|\bwhat\b[^?\n]{0,25}\byou\s+think\b"
    r"|\bmost\s+actionable\b"
    r"|\brecommend(?:ation)?s?\b"
    r"|\bwould\s+you\s+(?:buy|play|trade|pick|rank)\b"
    # Imperative pick-requests (2026-07-13 kloh: "Give us 5 names from
    # there near optimal entry" got a ChatGPT 'I cannot verify the
    # existence of the report' refusal — 'give us N names' matched none
    # of the above). give/name/show/list/find/get [me/us] [N] <picks>.
    r"|\b(?:give|name|show|list|find|get|throw|drop)\s+"
    r"(?:me|us|him|her|em)?\s*\d*\s*(?:more\s+|other\s+|new\s+)?" + _PICK_NOUN
    # bare "5 names", "3 plays", "a few setups"
    + r"|\b(?:\d+|a\s+few|some|any|which|more)\s+(?:good\s+|solid\s+)?"
    + _PICK_NOUN
    + r"|\bbest\s+" + _PICK_NOUN,
    re.IGNORECASE,
)


def _is_opinion_request(question: str) -> bool:
    """The question asks for the bot's own judgment / picks about
    securities (rank / pick / rate / your-take / 'give us 5 names' /
    best plays). In these, output cashtags and levels are
    RECOMMENDATIONS, not facts — the grounding backstop's broad web
    trigger must not clobber them, and a persona-less 'I cannot verify'
    refusal is the worst possible register."""
    return bool(question and _OPINION_REQUEST_RE.search(question))


# Deictic references that only resolve against the LIVE conversation —
# "from there", "those names", "the report you mentioned", "its Q3".
# A question carrying these is a follow-up, not self-contained, so the
# context-stripping bare probe must not touch it (2026-07-13 kloh: the
# probe answered "give us 5 from there" with "I cannot verify the
# existence of the report" because "there" had no antecedent once
# context was stripped). "is there / are there" (existential) is
# excluded so it doesn't misread "is there a levered SA etf".
_CONTEXT_DEICTIC_RE = re.compile(
    r"\bfrom\s+(?:there|those|them|the\s+(?:report|list|watchlist|note|"
    r"sheet|link|article|thread|screenshot|chart|image))\b"
    r"|\b(?:out\s+of|of|from|in|on|among)\s+(?:those|these|them)\b"
    r"|\b(?:those|these)\s+(?:names?|setups?|tickers?|plays?|picks?|ones?|"
    r"charts?|levels?|stocks?|trades?)\b"
    r"|\b(?:that|the)\s+(?:report|list|watchlist|article|note|link|"
    r"screenshot|image|chart)\s+(?:you|we|i|he|she|they|above|earlier)\b"
    r"|\b(?:pick|choose|narrow|rank|sort|order|compare)\s+"
    r"(?:from|among|between|down|them|those|these)\b"
    r"|(?<!is )(?<!are )(?<!isn't )(?<!aren't )\bthere\b\s*(?:near|around|"
    r"under|over|from|that|which|,|\.|$)",
    re.IGNORECASE,
)

# Bracketed context blocks the reply/forward resolver injects ahead of
# the user's actual text — their presence means the ask is ABOUT the
# quoted material, so a bare-probe strip of everything-but-the-tail
# drops exactly what the question references.
#
# 2026-07-16: [VERBATIM RECENT MESSAGES was REMOVED from this list.
# Subject-verbatim blocks are injected whenever another member is
# name-mentioned — usually incidental to the actual question. Counting
# them made "what did ALP report?" (self-contained, searchable) read as
# context-dependent, which skipped the probe and shipped an unverified
# filing story with a hedge. Only reply/forward blocks (the ask is BY
# CONSTRUCTION about them) count; incidental deixis is handled by the
# tail regex.
_REPLY_CONTEXT_MARKERS = (
    "[MESSAGE BEING REPLIED TO",
    "[FORWARDED MESSAGE",
)


# Probe-refusal shapes — a probe that "grounds" a refusal ABOUT the
# question text has not answered anything. 2026-07-16 Cemini: "is glw
# cooked or will i be needing rope and his ladder" (LOCAL/BANTER, room
# in-jokes) drew an excellent in-voice GLW read; the market-shape
# trigger fired on its dense specifics, the bare probe Googled the
# literal room slang, "grounded" one BYU literature page about
# executioners, and its "I cannot verify the terms 'omniwiz' or 'glw'"
# refusal REPLACED the answer because the acceptance check only counted
# grounding chunks. A grounded refusal is a no-ground.
_PROBE_REFUSAL_RE = re.compile(
    r"\b(?:i\s+cannot|i\s+am\s+unable|i'?m\s+unable|unable\s+to\s+"
    r"(?:verify|confirm|find|locate))\b"
    r"|\bcannot\s+(?:verify|confirm|find|locate)\b"
    r"|\bdo(?:es)?\s+not\s+appear\s+in\s+(?:public\s+records|search)"
    r"|\bno\s+(?:public\s+)?(?:records?|information)\s+(?:exists?|"
    r"available|found)\b"
    # Disambiguation essays are the same failure wearing a suit — the
    # probe lost the thread's referent and answered about the WORD
    # instead of the thing (2026-07-15 ALP: "so alp never reported?"
    # became a treatise on alkaline phosphatase, the Australian Labor
    # Party, and the arm's-length principle, "grounded" with 6 sources).
    r"|\bacronym\s+with\s+(?:several|multiple|many)\b"
    r"|\bseveral\s+(?:common|possible|different)\s+meanings?\b"
    r"|\b(?:may|might|could)\s+be\s+referring\s+to\b"
    r"|\bdepending\s+on\s+the\s+context\b"
    r"|\bprovide\s+more\s+context\b",
    re.IGNORECASE,
)


def _probe_is_refusal(text: str) -> bool:
    """The probe answered ABOUT its inability (refusal) or ABOUT the
    ambiguity of the words (disambiguation essay) — either way, not the
    question. Never let it replace a real answer."""
    return bool(text and _PROBE_REFUSAL_RE.search(text))


def _probe_topic_capsule(question: str, prior_answer: str) -> str:
    """One mechanical hint line pinning the probe to the thread's
    SUBJECT — tickers/cashtags harvested from the question and from the
    in-voice answer being verified (the answer knows what the thread is
    about even when the question is three lowercase words). This is the
    structural cure for probe decontextualization: the probe keeps its
    anti-riff property (no room texture to lean on) but can no longer
    read '$ALP' as alkaline phosphatase or 'rope' as an executioner."""
    src = f"{question or ''} {prior_answer or ''}"
    tickers = {t.upper() for t in re.findall(r"\$([A-Za-z]{1,6})\b", src)}
    for t in re.findall(r"\b[A-Z]{2,6}\b", prior_answer or ""):
        if t not in _HOOK_CAPS_STOP:
            tickers.add(t)
    if not tickers:
        return ""
    shown = sorted(tickers)[:6]
    return (
        "\n(Topic context: this question is about the stock ticker(s) "
        + ", ".join(f"${t}" for t in shown)
        + " — search in that financial context.)"
    )


def _is_context_dependent(question: str) -> bool:
    """True when the question only makes sense against the live thread —
    a reply/forward block or a deictic reference ('there', 'those', 'the
    report you mentioned'). The bare probe strips conversation history,
    so it must skip these: stripping the antecedent turns a coherent
    follow-up into an unanswerable fragment."""
    if not question:
        return False
    if any(m in question for m in _REPLY_CONTEXT_MARKERS):
        return True
    # Only inspect the asker's actual message (the tail) for deixis —
    # the injected context blocks above already flagged via the markers.
    tail = question.strip()[-400:]
    return bool(_CONTEXT_DEICTIC_RE.search(tail))


# =====================================================================
# Identity + rewrite-fidelity guards (2026-07-17 "Morgan" incident).
#
# BK asked "Morgan says you don't work very well". The bot had no idea
# who Morgan was, called no tool to find out, and silently dressed the
# ASKER'S OWN dossier up as Morgan ("Morgan? The guy who watches his
# heart rate..."). That wrong mapping entered the recent-chat context
# and every follow-up inherited it ("not even talking about the right
# people", "can we delete this bot"). Separately, the register/roast
# rewrites — which receive ONLY the original answer text — invented
# characterization from thin air ("manifestos", "stoic strategist")
# when told to remove the banned shapes AND keep the length.
# =====================================================================

# Candidate person-name tokens: capitalized word, 3-12 chars. Checked
# against the known-member alias surface; unknowns get a mechanical
# NAME CHECK note. Gated to LOCAL-routed questions so public figures in
# WEB lookups don't trigger it.
_NAME_CAND_RE = re.compile(r"\b([A-Z][a-z]{2,11})\b")
_NAME_CHECK_STOP = frozenset({
    # sentence starters / common words
    "the", "this", "that", "these", "those", "what", "when", "where",
    "which", "who", "whose", "why", "how", "can", "could", "did", "does",
    "do", "is", "are", "was", "were", "will", "would", "should", "shall",
    "has", "have", "had", "you", "your", "yours", "they", "them", "their",
    "there", "then", "than", "and", "but", "not", "yes", "yeah", "nah",
    "okay", "only", "just", "also", "some", "any", "all", "every", "each",
    "one", "two", "three", "give", "tell", "show", "make", "take", "stop",
    "start", "keep", "let", "say", "says", "said", "ask", "asks", "asked",
    "asking", "hey", "yo", "bro", "man", "dude", "guys", "sir", "lol",
    "lmao", "wtf", "omg", "idk", "imo", "btw", "please", "thanks", "thank",
    "with", "from", "about", "into", "over", "under", "after", "before",
    # calendar
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
    "sunday", "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
    "today", "tomorrow", "yesterday", "morning", "afternoon", "evening",
    "night", "week", "month", "year",
    # finance / rooms / geography commonly capitalized in banter
    "market", "stock", "stocks", "calls", "puts", "earnings", "fed",
    "street", "wall", "congress", "senate", "house", "america", "american",
    "china", "chinese", "japan", "israel", "iran", "russia", "europe",
    "korea", "korean", "canada", "mexico", "discord", "twitter", "reddit",
    # public figures the room names constantly (NOT room members)
    "trump", "biden", "powell", "warsh", "musk", "buffett", "messi",
    "yahweh", "jerusalem",
})


def _levenshtein_le(a: str, b: str, cap: int) -> bool:
    """True when edit distance between `a` and `b` is <= cap. Early-exits
    when a full row exceeds the cap."""
    if abs(len(a) - len(b)) > cap:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1,
                           prev[j - 1] + (ca != cb)))
        if min(cur) > cap:
            return False
        prev = cur
    return prev[-1] <= cap


def _near_known_name(tok_low: str, known_low: str) -> bool:
    """True when `tok_low` closely resembles (but isn't) a known member
    surface name — the actual mismap risk the name-check note exists
    for ("Monsoon" vs member "Moonsoon"). v2 contract (2026-07-28):
    the v1 capitalized-token + stoplist heuristic was a false-positive
    treadmill (Great / Sell / Weigh / Alright within days); tokens
    near NO member name carry no confusion risk and never fire — the
    prompt's don't-invent-biography rule owns truly-unknown names."""
    for w in set(re.findall(r"[a-z][a-z._\-]{3,15}", known_low or "")):
        w = w.strip("._-")
        if len(w) < 4 or w == tok_low:
            continue
        cap = 1 if max(len(w), len(tok_low)) <= 7 else 2
        if _levenshtein_le(tok_low, w, cap):
            return True
    return False


def _unknown_member_names(
    question: str, known_names_text: str, limit: int = 3,
) -> list[str]:
    """Capitalized tokens in the asker's message that closely RESEMBLE a
    known member name without matching one — the mismap risk (the bot
    attaching the similar member's material to a near-miss spelling).
    Tokens near no member never fire (v2, see _near_known_name).
    Returns up to `limit` near-miss unknowns."""
    if not question:
        return []
    # Only the asker's own words: the quoted blocks (reply parent, verbatim
    # recent messages) flagged "Kill" and "Whatever" as unknown members
    # (2026-10-18 audit A30).
    from discord_bot.ask_router import asker_text as _own
    tail = (_own(question) or question.strip())[-600:]
    known_low = (known_names_text or "").lower()
    out: list[str] = []
    seen: set[str] = set()
    for m in _NAME_CAND_RE.finditer(tail):
        tok = m.group(1)
        low = tok.lower()
        if low in _NAME_CHECK_STOP or low in seen:
            continue
        seen.add(low)
        if low in known_low:
            continue
        try:
            if db.find_users_mentioned_in_text(tok):
                continue  # resolves to a profiled member — known
        except Exception:
            pass
        if not _near_known_name(low, known_low):
            continue  # near nobody — no confusion risk, no note
        out.append(tok)
        if len(out) >= limit:
            break
    return out


def _name_check_note(unknowns: list[str]) -> str:
    if not unknowns:
        return ""
    names = ", ".join(f"'{n}'" for n in unknowns)
    return (
        f"\n\n[NAME CHECK — mechanical: the name(s) {names} closely "
        f"resemble a member name but are NOT an exact match for anyone "
        f"on file. Do NOT assume they mean the similar-sounding member — "
        f"resolve FIRST (lookup_user_profile by name, or "
        f"search_chat_messages); if that fails, say in voice you don't "
        f"know who that is. NEVER map the name onto the asker or another "
        f"member, and never present anyone's known traits as this "
        f"person's. If it's a company, brand, or public figure, ignore "
        f"this note.]"
    )


# Reply-to-bot factual dispute: the asker is contesting something the
# bot claimed. The 07-17 failure: "I haven't martingaled a play in
# probably 2 months" — the bot's search data was in hand, the shipped
# answer ignored the dispute and escalated with invented traits.
_DISPUTE_RE = re.compile(
    r"\b(?:i\s+(?:haven'?t|never|didn'?t|don'?t|wasn'?t|am\s+not|ain'?t)"
    r"|not\s+true|that'?s\s+(?:wrong|false|not\s+right|bullshit|cap)"
    r"|when\s+did\s+i|wasn'?t\s+me|what\s+are\s+you\s+talking\s+about"
    r"|i\s+stopped|quit\s+that|haven'?t\s+done\s+that)\b",
    re.IGNORECASE,
)


def _is_disputing_reply(question: str) -> bool:
    """Reply-to-bot where the asker's own message disputes a claim."""
    if not question or "[MESSAGE BEING REPLIED TO" not in question:
        return False
    if "from omniwiz" not in question:
        return False  # replying to someone else's message, not the bot's
    tail = question.strip()[-400:]
    return bool(_DISPUTE_RE.search(tail))


_DISPUTE_NOTE = (
    "\n\n[DISPUTE CHECK — mechanical: the asker is factually disputing "
    "something you said. Before answering, pull receipts on the disputed "
    "claim (search_chat_messages / lookup_trade_log). If receipts back "
    "you, cite them with dates or quotes. If they don't, or you find "
    "nothing, CONCEDE the point plainly in voice — do NOT repeat the "
    "disputed claim, do NOT embellish it, and do NOT pivot to new "
    "accusations to win the exchange. Conceding with style beats doubling "
    "down on a claim you can't back.]"
)


# Rewrite-fidelity check: a register/roast rewrite may change TONE only.
# Distinctive words in the rewritten answer that appear in neither the
# original answer, the subject's dossier, nor the question are invented
# material — above threshold, the rewrite is rejected and the original
# ships (mechanically cleaned). Fiction is worse than a weak register.
_NOVEL_STOP = frozenset({
    "their", "there", "would", "could", "should", "about", "every",
    "never", "always", "being", "doing", "going", "thing", "things",
    "really", "actually", "because", "while", "still", "since", "until",
    "again", "before", "after", "instead", "without", "within", "though",
    "through", "against", "between", "another", "someone", "anyone",
    "everyone", "nothing", "something", "anything", "everything",
    "yourself", "himself", "herself", "itself", "maybe", "probably",
    "clearly", "constantly", "second", "minute", "getting", "keeps",
    "keeping", "spend", "spending", "spent", "trying", "little", "enough",
    "better", "worse", "whole", "entire", "which", "where", "these",
    "those", "other", "right", "wrong", "least", "most",
})
_REWRITE_NOVEL_MAX_RATIO = 0.35


def _rewrite_novel_ratio(rewritten: str, source_text: str) -> float:
    """Fraction of the rewrite's distinctive words absent from its
    allowed sources. High ratio = the rewrite invented substance."""
    if not rewritten:
        return 0.0
    words = [
        w for w in re.findall(r"[a-z']{5,}", rewritten.lower())
        if w not in _NOVEL_STOP
    ]
    if not words:
        return 0.0
    src = (source_text or "").lower()
    novel = [w for w in words if w not in src]
    return len(novel) / len(words)


def _revoice_acceptable(revoiced: str, probe_answer: str,
                        question: str) -> bool:
    """Gate for the bare-probe revoice pass: accept the in-voice rewrite
    only when it invents nothing (novel ratio vs the probe's verified
    text + question stays under the fidelity cap) and carries no
    repetition glitch. Rejection ships the dry probe answer — correct-
    and-plain still beats in-voice-but-unfaithful."""
    if not revoiced or not revoiced.strip():
        return False
    if _has_repetition_glitch(revoiced):
        return False
    novel = _rewrite_novel_ratio(
        revoiced, f"{probe_answer or ''} {question or ''}"
    )
    return novel <= _REWRITE_NOVEL_MAX_RATIO


# Calendar-slate questions — "what econ data / earnings do we have
# tomorrow?" (2026-07-20 terlin). The answer to these is a list of
# tickers and release times, which carries NONE of the shapes the
# factual-specific nets look for ($ figures, %s, big numbers, dates),
# so a memory-confabulated slate ships silently. The question SHAPE is
# the reliable signal: asking what's on the near-term calendar is
# always a lookup, never a memory exercise — force the grounded retry
# whenever nothing sourced the answer (no Google grounding, no data
# tool). Both halves required: subject (earnings / econ data / the
# calendar) AND a near-term temporal, so "how did NVDA earnings go"
# (retrospective) and "what do we have tomorrow" (no subject) pass.
_CALENDAR_SUBJECT_RE = re.compile(
    r"\b(earnings?"
    r"|econ(?:omic)?\s+(?:data|calendar|releases?|events?|numbers?|prints?)"
    r"|data\s+releases?"
    r"|fed\s+speakers?)\b",
    re.IGNORECASE,
)
_CALENDAR_TEMPORAL_RE = re.compile(
    r"\b(today|tonight|tomorrow|tmrw?|this\s+(?:week|morning|afternoon)"
    r"|next\s+week|upcoming|on\s+deck|pre-?market"
    r"|after\s+(?:the\s+)?close)\b",
    re.IGNORECASE,
)


def _is_calendar_question(question: str) -> bool:
    """True for near-term econ-data / earnings calendar lookups."""
    q = question or ""
    return bool(
        _CALENDAR_SUBJECT_RE.search(q) and _CALENDAR_TEMPORAL_RE.search(q)
    )


def _ungrounded_web_specifics(
    answer: str, gm, was_web: bool, is_opinion: bool = False,
) -> bool:
    """A WEB-ROUTED answer that states factual specifics with NO
    grounding. The general confabulation signal (2026-07-06 CXW/GEO:
    invented bed counts, market cap, and contract dates escaped the
    market-fact-SHAPE backstop). Tied to the router's own WEB decision —
    if it said the question needs the open web and the model answered
    with specifics but never searched, that's the failure, whatever the
    fact shape. Grounded answers (or any data-tool answer) are exempt.

    `is_opinion`: skip entirely for rank/pick/your-take requests — the
    specifics are the bot's recommendations, not groundable claims
    (2026-07-13 kloh). The hard analyst-fact shape trigger
    (_is_ungrounded_market_fact) is NOT suppressed: a fabricated price
    target inside an opinion answer is still a claim worth grounding."""
    if not answer or len(answer) < 25 or not was_web or is_opinion:
        return False
    if _grounding_has_sources(gm):
        return False
    return bool(_FACTUAL_SPECIFIC_RE.search(answer))


# =====================================================================
# TA guard — structural suppression of self-generated technical
# analysis. The bot has NO indicator data source (no RSI/MACD feed, no
# chart engine), so any indicator read it emits is invented from priors
# (observed 2026-06-17: confabulated "GEO/CXW RSI", an "NDX 30,000
# pivot"). This is the same failure as the grounding backstop — a claim
# with no source — but TA claims often carry NO number, so the
# market-fact density test misses them. This catches two shapes:
#   (a) INDICATOR reads (RSI/MACD/stochastic/Bollinger/moving-average/
#       overbought/oversold/golden-cross) — the bot can NEVER source
#       these, so when nothing grounded the answer they are stripped.
#   (b) CHART-LEVEL claims (support/resistance/breakout/breakdown/
#       "holds $X"/"$X as support"/pivot/trendline) that are NOT tied to
#       a named source — these are regenerated, not stripped (lower
#       precision; a stray "support" in prose shouldn't mangle a
#       sentence). Both shapes are ignored when the answer is grounded
#       or a data tool fired — a web source legitimately CAN quote a
#       level or an indicator read, same trust rule as the market-fact
#       backstop.
# =====================================================================

# Indicator reads the bot has no feed for — always invented when
# unsourced. "MA" alone is too collision-prone (surname/state), so
# require EMA/SMA/DMA, a spelled-out "moving average", or an N-day form.
_TA_INDICATOR_RE = re.compile(
    r"\b(RSI|relative strength index"
    r"|MACD|stochastics?|Bollinger"
    r"|overbought|oversold"
    r"|golden cross|death cross"
    r"|\b\d{1,3}[- ]?(?:day|week|hour|period)\s+(?:moving average|EMA|SMA|MA)\b"
    r"|moving average|[ES]MA\b)",
    re.IGNORECASE,
)
# Chart-level / price-structure claims.
_TA_LEVEL_RE = re.compile(
    r"\b(support|resistance|breakout|break out|breakdown|break down"
    r"|consolidat\w+|trend\s?line|head and shoulders"
    r"|pivot|retest|double top|double bottom"
    r"|(?:holds?|holding|breaks?|breaking)\s+\$?\d)",
    re.IGNORECASE,
)
# A chart level is only a tradeable claim when it carries a PRICE. The
# bare level words above double as everyday English ("the Fed pivot",
# "a contrarian pivot", "demographic breakdown") and were firing the
# "I have no chart feed" hedge on roasts and macro takes (2026-06-24 QC,
# ~4 false positives). Requiring a co-located price/level number
# ($580, 4500, 30,000, 175.50) keeps the real catch (an "NDX 30,000
# pivot") and kills the prose false positives. Small numbers (ages,
# "7 times", "5min") are excluded — a level is $X or a 3+ digit number.
_TA_LEVEL_PRICE_RE = re.compile(r"\$\s?\d|\b\d{1,3}(?:,\d{3})+|\b\d{3,}\b")
# Attribution markers that legitimize a level claim (relayed, not
# self-generated). A bank/analyst/desk naming the level, a "per/says/
# sees/notes/flagged" verb, or a quoted source.
_TA_ATTRIB_RE = re.compile(
    r"\b(per |according to|says?|said|sees?|notes?|noted|flag(?:s|ged)?"
    r"|Goldman|GS\b|JPM|JPMorgan|Morgan Stanley|\bMS\b|BofA|Bank of America"
    r"|Citi|UBS|Barclays|Deutsche|RBC|Wells|analyst|desk|strategist"
    r"|chart shows|the chart)",
    re.IGNORECASE,
)


def _split_sentences(text: str) -> list[str]:
    """Coarse sentence split on terminal punctuation + newlines. Good
    enough for clause-level strip/inspect; keeps bullet lines distinct."""
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p for p in (s.strip() for s in parts) if p]


def _ta_violations(answer: str) -> tuple[list[str], list[str]]:
    """Return (indicator_sentences, unattributed_level_sentences).

    Indicator sentences are always returned (the bot has no indicator
    source). Level sentences are returned only when NOT attributed to a
    named source in the same sentence."""
    indicators: list[str] = []
    levels: list[str] = []
    for s in _split_sentences(answer):
        if _TA_INDICATOR_RE.search(s):
            indicators.append(s)
            continue
        # A level claim must name a PRICE — a bare "pivot"/"breakdown" in
        # prose ("the Fed pivot", "demographic breakdown") is not a chart
        # level and must not trip the hedge.
        if (_TA_LEVEL_RE.search(s) and _TA_LEVEL_PRICE_RE.search(s)
                and not _TA_ATTRIB_RE.search(s)):
            levels.append(s)
    return indicators, levels


def _has_unsourced_ta(answer: str, grounding_metadata, tool_trace: list) -> bool:
    """True when an answer makes TA-shaped claims with NO source. Same
    trust rule as the market-fact backstop: grounding or a data tool
    firing means a source could legitimately carry the level/indicator,
    so don't fire."""
    if not answer or len(answer) < 20:
        return False
    if _grounding_has_sources(grounding_metadata):
        return False
    if _trace_has_source(tool_trace):
        return False
    indicators, levels = _ta_violations(answer)
    return bool(indicators or levels)


def _strip_sentences(answer: str, to_remove: list[str]) -> str:
    """Remove exact sentence strings from an answer and tidy whitespace.
    Used to excise invented indicator sentences (high precision); never
    used on level sentences (a strip there risks mangling prose)."""
    if not answer or not to_remove:
        return answer
    out = answer
    for s in to_remove:
        out = out.replace(s, "")
    # Collapse the gaps a removal leaves behind.
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    out = re.sub(r"\s+([.,;:!?])", r"\1", out)
    return out.strip()


# =====================================================================
# Member-outcome guard — structural enforcement of "clapbacks can't
# have no truth behind them" (2026-07-02). The trade ledger records
# what members POSTED, not their live P&L; profiles carry qualitative
# color ("bag-holding yapper") that the model amplifies into asserted
# outcomes. Observed 2026-07-02: clapback told Cpig he's "underwater
# on your own bags" — his ledger shows NO documented outcomes at all
# (and GEO was ripping). Same failure family as the TA guard: a claim
# with no source. This detects second-person P&L-STATE assertions and,
# when the turn carried no trade data (no lookup_trade_log call) and
# the sentence isn't the member's own attributed claim, rewrites the
# jab onto documented behavior — or strips it.
# =====================================================================

# Second-person marker — the claim is about the person being addressed.
_OUTCOME_2P_RE = re.compile(r"\b(?:you|your|ur)\b", re.IGNORECASE)
# P&L-state assertion lexicon. This one guard IS a vocabulary by nature —
# "you're losing on X" is expressed through a bounded set of trader
# idioms, so unlike the faux-advice family (which has a shape) this is
# the right place for a curated list. Keep it P&L-specific so room-idiom
# banter that ISN'T an outcome claim doesn't trip it. (2026-07-07 added
# "in the hole" / "holding the bag" / "upside down" / "in the toilet"
# after "deep in the hole on this prison play" slipped through.)
_OUTCOME_CLAIM_RE = re.compile(
    r"(\bunderwater\b"
    r"|\bdown\s+bad\b"
    r"|\bbag.?hold(?:ing|er)?\b"
    r"|\b(?:left\s+)?holding\s+(?:the\s+)?bag\b"
    r"|\bbleed(?:ing|s)?(?:\s+out)?\b"
    r"|\bbl[eo]w(?:n|ing)?\s+up\b"
    r"|\bround.?tripp?(?:ed|ing)?\b"
    r"|\bin\s+the\s+red\b"
    r"|\bin\s+the\s+hole\b"
    r"|\bin\s+the\s+toilet\b"
    r"|\bupside\s+down\b"
    # Ruin idioms (2026-07-09: "speedrun homelessness" shipped about
    # Abe's plays). Person-exclusive states only — company-applicable
    # words (bankrupt/insolvent) stay OUT: "betting on them not going
    # insolvent" about a COMPANY is legitimate prose that shares a
    # sentence with 'you' often enough to false-positive.
    r"|\bhomeless(?:ness)?\b"
    r"|\bpoorhouse\b"
    r"|\bfood\s+stamps\b"
    r"|\b(?:down|up)\s+\d+(?:\.\d+)?\s*%)",
    re.IGNORECASE,
)
# Attribution / self-report markers — the member's OWN claim or a
# documented post is a legitimate source ("you said you're up 250%",
# "you posted the +65% close", "you never posted an exit").
_OUTCOME_ATTRIB_RE = re.compile(
    r"\b(?:said|says|claimed|claiming|posted|logged|screenshot(?:ted)?"
    r"|flagged|admitted|called\s+it|your\s+own\s+words|by\s+your\s+math"
    r"|per\s+your)\b",
    re.IGNORECASE,
)


# Ledger-caller names, cached 10 min — the outcome guard runs per
# answer and the DISTINCT query is cheap, but there's no reason to hit
# the DB on every message when the caller set changes ~never.
_MEMBER_NAMES_CACHE: tuple[float, list[str]] = (0.0, [])


def _known_member_names() -> list[str]:
    global _MEMBER_NAMES_CACHE
    now = time.time()
    ts, names = _MEMBER_NAMES_CACHE
    if now - ts < 600 and names:
        return names
    try:
        names = db.known_trade_caller_names()
    except Exception:
        names = names or []
    _MEMBER_NAMES_CACHE = (now, names)
    return names


def _member_name_re(member_names: set[str] | list[str] | None):
    """Compiled alternation matching any known ledger-caller name as a
    whole word ('Abe', 'abe's', 'BK'). Returns None when there are no
    names. Names come from db.known_trade_caller_names() — the members
    whose plays get discussed, which is exactly the set third-person
    outcome claims target."""
    names = [n for n in (member_names or []) if n and len(n) >= 2]
    if not names:
        return None
    alts = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.compile(rf"\b(?:{alts})\b", re.IGNORECASE)


def _outcome_violations(
    answer: str, context_text: str = "",
    member_names: set[str] | list[str] | None = None,
) -> list[str]:
    """Sentences asserting a member's P&L state with no visible source.
    A sentence is flagged when it has a PERSON ANCHOR — a second-person
    marker OR a known ledger-caller's name (2026-07-09: 'Abe's plays
    are a speedrun to homelessness' shipped in third person, invisible
    to the 2P-only check, while the ledger showed Abe green) — AND an
    outcome claim, UNLESS it carries an attribution marker or every
    percentage it cites appears verbatim in the turn's context (i.e. it
    came from an injected gain_pct, not thin air)."""
    if not answer:
        return []
    name_re = _member_name_re(member_names)
    flagged: list[str] = []
    for s in _split_sentences(answer):
        person_anchor = bool(_OUTCOME_2P_RE.search(s)) or bool(
            name_re and name_re.search(s)
        )
        if not (person_anchor and _OUTCOME_CLAIM_RE.search(s)):
            continue
        if _OUTCOME_ATTRIB_RE.search(s):
            continue
        pcts = re.findall(r"\d+(?:\.\d+)?%", s)
        if pcts and context_text and all(p in context_text for p in pcts):
            continue  # numbers sourced from injected context
        flagged.append(s)
    return flagged


def _has_unsourced_outcome_claims(
    answer: str, tool_trace: list, context_text: str = "",
    member_names: set[str] | list[str] | None = None,
) -> bool:
    """True when the answer asserts a member's P&L state and the turn
    consulted NO trade data. Unlike the TA guard, WEB grounding does NOT
    exempt — the open web can't source a member's book. Only a
    lookup_trade_log call this turn counts as consulting the ledger."""
    if not answer or len(answer) < 20:
        return False
    if any(
        (t.get("tool") or "") == "lookup_trade_log"
        for t in (tool_trace or [])
    ):
        return False
    return bool(_outcome_violations(answer, context_text, member_names))


# =====================================================================
# Rank-trajectory guard — lookup_user_profile returns ONLY the current
# rank snapshot (#N/M). There is NO historical rank data anywhere, so
# any claim that a rank CHANGED — "you lost your top-5 spot", "dropped
# from #3", "used to be #1", "climbed the board", "took two weeks off
# and slid" — is invented. 2026-07-05: the bot told SV he'd "lost your
# spot in the top 5" three hours after stating he was #9; there was no
# top-5 to lose. Same family as the time-series guard: a snapshot
# narrated as a trajectory. A movement claim gets stripped (the current
# rank + the rest of the jab survive).
# =====================================================================
_RANK_CONTEXT_RE = re.compile(
    # no outer \b — "#3" is non-word-led, a \b before it fails after a
    # space (2026-07-05 smoke: "dropped from #3" wasn't matching).
    r"(?:\brank(?:ed|ing)?\b|\bleaderboard\b|\bthe\s+(?:list|board)\b"
    r"|\btop\s+\d+|#\d+|\bspot\b|\bplace\b|\bstanding\b)",
    re.IGNORECASE,
)
_RANK_MOVE_RE = re.compile(
    r"\b(?:lost|lose|losing|dropp?ed|drop|fell|fall|slipp?ed|slid|"
    r"tumbled|climb(?:ed|ing)?|rose|rising|risen|jumped?|knocked|"
    r"bumped|replaced|dethroned|overtaken|used\s+to\s+be|"
    r"back\s+(?:up\s+)?to|fell\s+from|up\s+from|down\s+from|"
    r"moved?\s+(?:up|down))\b",
    re.IGNORECASE,
)


def _rank_trajectory_violations(answer: str) -> list[str]:
    """Sentences asserting a rank MOVEMENT / history (a rank-context word
    AND a movement verb in the same sentence). The bot only ever has the
    current snapshot, so these are always unsourced."""
    if not answer:
        return []
    return [
        s for s in _split_sentences(answer)
        if _RANK_CONTEXT_RE.search(s) and _RANK_MOVE_RE.search(s)
    ]


# /ask-only passive-aggressive register templates (2026-07-02). The
# deadpan/faux-advice ban is a pinned prompt rule the model still slips
# on; these feed the detect→rewrite pass (same path as meta-narration).
# Conservative: template shapes, not vibes — a direct roast doesn't
# match these.
_ASK_PASSIVE_AGGRESSIVE_RES = [
    # THE "maybe if you..." FAMILY — shape, not template (2026-07-07). The
    # bot's most repetitive faux-advice tic; each tail ("instead of X",
    # "half the energy", "less time X and more time Y", "put that energy
    # into") was slipping the narrow template regexes one by one. Detect
    # the INVARIANT instead: an advisory lead-in (maybe / if you) telling
    # the asker to REDIRECT their energy/time/effort/focus. Two surface
    # forms cover the family:
    #
    #   (a) redirect-the-object:  (maybe|if you) ... <redirect verb> ...
    #       <energy|time|effort|focus>
    #       — "maybe if you spent less time X", "maybe put that energy",
    #         "if you put half the effort into Y"
    re.compile(
        r"\b(?:maybe|if\s+you)\b[^.\n]{0,40}"
        r"\b(?:spent?|spend|put|putting|channel|direct|pour|invest|use|"
        r"focus)\b[^.\n]{0,25}\b(?:energy|time|effort|focus)\b",
        re.IGNORECASE,
    ),
    #   (b) redirect-via-instead-of: "maybe <verb> X instead of Y"
    #       (catches the attention-redirect variant that names no
    #        energy/time object — "maybe focus on your portfolio instead
    #        of my hydration"). [^.\n] keeps it inside one sentence.
    re.compile(
        r"\bmaybe\s+(?:focus|spend|put|worry|try|stick\s+to|use)\b"
        r"[^.\n]{0,120}\binstead\s+of\b",
        re.IGNORECASE,
    ),
    # Other sardonic-detachment templates (distinct shapes).
    re.compile(r"\bdo\s+with\s+that\s+what\s+you\s+will\b", re.IGNORECASE),
    re.compile(r"\bif\s+you\s+say\s+so\b", re.IGNORECASE),
    re.compile(r"\btrading\s+in\s+your\s+head\s+again\b", re.IGNORECASE),
]

# Mechanical em-dash + semicolon strip. Pulse-side lint replaces these
# via SCRUB; /ask doesn't have a SCRUB pass and they keep shipping.
# Cheap mechanical replacement preserves the surrounding sentence
# (comma reads naturally in nearly every position the em-dash sat).
#
# Also runs the full compose_lint_patterns regex set and returns
# the kinds we hit so the caller can log a structured record. Hits
# for non-punctuation lint kinds (meta-narration, AI-tell, hedging
# wrap-ups, source-prefix) are NOT auto-rewritten — rewriting natural
# prose mechanically breaks sentence flow. They're surfaced as log
# warnings so we can monitor frequency without shipping bad rewrites.
# Adjacent-duplication collapse. Each unit's FIRST token must start
# with a letter — this protects legitimate numeric sequences (strike
# lists "580 585 590", "94, 99") from being collapsed while still
# catching word/phrase doublings. Longer phrases collapse first so
# "cautious as cautious as" resolves as a 2-gram before word-level
# runs. IGNORECASE so "The the" collapses; the captured (first) form's
# casing is kept.
_DUP_3GRAM_RE = re.compile(r"\b([A-Za-z]\w*\s+\w+\s+\w+)(\s+\1\b)+", re.IGNORECASE)
_DUP_2GRAM_RE = re.compile(r"\b([A-Za-z]\w*\s+\w+)(\s+\1\b)+", re.IGNORECASE)
_DUP_WORD_RE = re.compile(r"\b([A-Za-z]\w*)(\s+\1\b)+", re.IGNORECASE)


def _collapse_adjacent_dupes(text: str) -> str:
    """Collapse immediate verbatim repeats of a word or 2-3 word phrase.

    "continue to continue" -> "continue to", "turned turned" ->
    "turned", "cautious as cautious as" -> "cautious as". Immediate
    verbatim repetition is glitch-characteristic in financial prose;
    legit cases ("very very") are rare and collapsing them is benign.
    Numeric sequences are protected (units must start with a letter),
    so strike lists and number ranges are untouched. Does NOT fix
    one-word-gap echoes ("X Y X") — collapsing those risks legit
    phrasing ("dollar for dollar"), left to the detector+retry.
    """
    if not text:
        return text
    out = _DUP_3GRAM_RE.sub(r"\1", text)
    out = _DUP_2GRAM_RE.sub(r"\1", out)
    out = _DUP_WORD_RE.sub(r"\1", out)
    return out


def _clean_voice_violations(text: str) -> tuple[str, list[str]]:
    """Return (cleaned_text, list_of_hit_kinds). Em-dashes / semicolons
    get replaced with commas; other lint hits are detected and named
    in the returned list but not auto-rewritten."""
    if not text:
        return text, []
    hit_kinds: list[str] = []

    # HTML entities leak from Gemini into Discord as literal text
    # (2026-07-15: "Q&nbsp;strategy" shipped in an ALP answer). Discord
    # renders none of them — decode to their characters up front.
    if "&" in text:
        text = html.unescape(text).replace(" ", " ")

    # Phase 1: detect all lint hits BEFORE mutating the text so the
    # kinds list reflects what was in the original answer.
    try:
        from ai_analysis.voice_rules import compose_lint_patterns
        # Same definition of code as the replacement phase: a
        # language-tagged fence. The old any-``` strip also removed
        # ```text-wrapped prose answers, so their violations were never
        # recorded (2026-09-24 review).
        scan = _without_code(text)
        for pattern, kind in compose_lint_patterns():
            try:
                if re.search(pattern, scan, re.IGNORECASE):
                    hit_kinds.append(kind)
            except re.error:
                continue
        # /ask-ONLY register lint (not in the shared compose set — the
        # pulse pipeline doesn't have this failure mode): the
        # condescending faux-advice / sardonic templates the deadpan
        # rule bans. Detection feeds the same rewrite pass as
        # meta-narration (2026-07-02 QC: "maybe focus on your own
        # portfolio instead of my hydration" shipped through).
        for pa_pat in _ASK_PASSIVE_AGGRESSIVE_RES:
            if pa_pat.search(scan):
                hit_kinds.append("passive-aggressive")
    except Exception as e:
        log.debug(f"/ask voice-cleanup scan failed (non-fatal): {e}")

    # Phase 2: mechanical replacement for the safe-to-strip kinds.
    # Em-dash family — replace with comma + space. Handles all common
    # surface forms: " — ", "—", " —"  and the half-width "‒".
    # BUT leave a dash inside a numeric range alone (a digit on either
    # side = a range, not an aside): "62–65%", "$861–$881", "24–48h".
    # 2026-06-29 QC: "62–65%" was shipping mangled as "62, 65%".
    #
    # SPACED ranges and asides after a number (2026-09-24). The digit
    # lookbehind sits after any whitespace, so "September 29 – October 2"
    # matched at the dash itself and shipped as "September 29 , October
    # 2", and "closed at 147 — up 3%" as "147 , up 3%". A spaced dash
    # between a number and a number or a month reads as "to"; a spaced
    # dash after a number otherwise is an aside and takes a comma with
    # no stray space.
    #
    # Prose only (2026-09-24 review): an answer that shows code without
    # a chart keeps its code block, and `x = 1; y = 2` must not ship as
    # `x = 1, y = 2`. The semicolon note below always said so; until
    # this change nothing enforced it.
    def _mech(s: str) -> str:
        # A range with a unit or currency on either side ("€11.0B–€12.0B")
        # reads "to", and a dash glued to a digit before a word
        # ("by 2027—rivaling") is a clause break (2026-10-18 audit A28: the
        # first became "€11.0B, €12.0B", the second shipped as an em-dash).
        # (bare "62–65%" and "$861–$881" stay as written, earlier pins)
        s = re.sub(r'(\d[KMBkmbT])\s*[—–‒]\s*(?=[€£$]?\d)', r'\1 to ', s)
        # "2022–present" is a span, not a clause break (2026-10-28 audit A19)
        s = re.sub(r"((?:19|20)\d\d)(?:\s*[—–‒]\s*(?=present\b)|[—–‒](?=(?:today|now)\b(?!')))",
                   r'\1 to ', s, flags=re.I)
        s = re.sub(r'(\d[KMBkmbT%]?)[—–‒](?=[A-Za-z])', r'\1, ', s)
        s = re.sub(
            r'(\d)\s+[—–‒]\s+(?=\$?\d|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|'
            r'Sept|Oct|Nov|Dec)[a-z]*\b)', r'\1 to ', s)
        s = re.sub(r'(\d)\s+[—–‒]\s+', r'\1, ', s)
        s = re.sub(r'(?<!\d)\s*[—–‒]\s*(?!\$?\d)', ', ', s)
        # Semicolon inside a sentence — comma reads cleanly. Fenced
        # code is skipped by _prose_only.
        s = re.sub(r';\s+', ', ', s)
        # Collapse any ", , " artifact from adjacent replacements.
        return re.sub(r',\s*,', ',', s)
    cleaned = _prose_only(text, _mech)
    # Adjacent-duplication collapse (2026-06-13 QC). The repetition
    # detector + retry catches token loops, but it FIRES-AND-FAILS on
    # verbatim adjacent doublings: when the retry re-glitches, the
    # original garbled text ships anyway. Observed 06-10: "turned
    # increasingly turned cautious as cautious as the recent price
    # action suggests". This is a deterministic cleanup that removes
    # the doubling regardless of whether the LLM retry cooperated.
    collapsed = _collapse_adjacent_dupes(cleaned)
    if collapsed != cleaned:
        hit_kinds.append("adjacent_dupe")
        cleaned = collapsed
    # Sentence-opening transitions and the named AI filler words, removed
    # in code (owner's voice contract, 2026-11-12; discord_bot/mannerisms.py).
    from discord_bot import mannerisms as _mannerisms
    plain = _prose_only(cleaned, _mannerisms.strip)
    if plain != cleaned:
        hit_kinds.append("mannerism")
        cleaned = plain
    return cleaned, hit_kinds


# Chat counts ("how many times has Abe said slam", "how many messages
# has BK sent today", slur tallies) are counted and written in code by
# discord_bot/chat_count.py, with no model call (2026-10-28). It replaced
# a slur-count and a message-count shortcut here that ignored the member
# or the window the asker named.
async def _answer_chat_count_directly(
    question: str,
    spec: dict,
    user_id: int,
    channel_id: int | None,
    asker_display_name: str = "",
    asker_username: str = "",
    channel_name: str = "",
):
    """The count embed, or None to hand the question to the model."""
    from discord_bot import chat_count as _cc
    try:
        desc = await asyncio.to_thread(_cc.answer, spec, user_id, channel_id)
    except Exception as e:
        log.warning(f"/ask: chat count failed, handing to the model: {e}")
        return None
    if not desc:
        return None
    try:
        db.record_ask_query(user_id)
    except Exception as e:
        log.warning(f"chat-count record_ask_query non-fatal failure: {e}")
    # Ask-log completeness: short-circuit answers are logged for QC too.
    try:
        db.append_ask_interaction(
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            channel_name=channel_name,
            question=question,
            answer=desc,
            interaction_type="short_circuit_chat_count",
        )
    except Exception:
        pass
    return discord.Embed(description=desc, color=0x1ABC9C)


# A win rate or record of a member, a channel or the room is counted and
# written in code by discord_bot/trade_tally.py, with no model call
# (2026-11-20). Until then the model assembled it: "the win rate of the
# member channel" got the two callers' tallies, and "returns on puts this
# month" got row counts from SQL the model wrote.
async def _answer_trade_tally_directly(
    question: str,
    spec: dict,
    user_id: int,
    channel_id: int | None,
    asker_display_name: str = "",
    asker_username: str = "",
    channel_name: str = "",
):
    """The record embed, or None to hand the question to the model."""
    from discord_bot import trade_tally as _tt
    try:
        desc = await asyncio.to_thread(_tt.answer, spec, user_id, channel_id)
    except Exception as e:
        log.warning(f"/ask: trade tally failed, handing to the model: {e}")
        return None
    if not desc:
        return None
    desc += "\n\nData: room trade ledger"
    try:
        await asyncio.to_thread(db.record_ask_query, user_id)
        await asyncio.to_thread(
            db.append_ask_interaction,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            channel_name=channel_name,
            question=question,
            answer=desc,
            interaction_type="short_circuit_trade_tally",
        )
    except Exception as e:
        log.warning(f"trade-tally logging non-fatal failure: {e}")
    return discord.Embed(description=desc, color=0x1ABC9C)


async def _answer_holdings_directly(
    question: str,
    spec: dict,
    user_id: int,
    asker_display_name: str = "",
    asker_username: str = "",
    channel_name: str = "",
):
    """The who-holds-it embed, or None to hand the question to the model."""
    from discord_bot import holdings_question as _hq
    try:
        desc = await asyncio.to_thread(_hq.answer, spec)
    except Exception as e:
        log.warning(f"/ask: holdings answer failed, handing to the model: {e}")
        return None
    if not desc:
        return None
    desc += "\n\nData: room trade ledger"
    try:
        await asyncio.to_thread(db.record_ask_query, user_id)
        await asyncio.to_thread(
            db.append_ask_interaction,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            channel_name=channel_name,
            question=question,
            answer=desc,
            interaction_type="short_circuit_holdings",
        )
    except Exception as e:
        log.warning(f"holdings logging non-fatal failure: {e}")
    return discord.Embed(description=desc, color=0x1ABC9C)


# =====================================================================
# Intent router — structural grounding (2026-06-19)
# =====================================================================
# Replaces the answer-keyword "trip" with an up-front decision about
# whether the QUESTION needs the open web. Gemini's search grounding is
# discretionary, so the only structural way to GUARANTEE a fact question
# gets grounded is to route it into a search-only pass (function tools
# stripped → search is the model's only move). Banter / self-data
# questions take the normal multi-tool path. The decision is the model's
# semantic read of the question's intent, NOT a regex over the output —
# so it doesn't misfire on arbitrary words like "June 19" or "unlock".
_ASK_ROUTER_INSTRUCTION = (
    "You are the routing classifier for a Discord trading-room bot. "
    "Decide whether answering the user's question REQUIRES looking up a "
    "current real-world fact on the open web — something the bot cannot "
    "get from its own data and would otherwise guess from memory.\n\n"
    "Answer WEB if the correct answer depends on an external fact such "
    "as: a stock's IPO / lockup / unlock / float schedule, a company "
    "filing or corporate-action detail, market holidays / trading hours, "
    "an economic-data or earnings DATE, a macro or geopolitical event, "
    "breaking news, or the definition of some current real-world state. "
    "ALSO answer WEB for a SCHEDULE or START TIME of any real-world event "
    "('what time do the World Cup games start today', 'when does the game "
    "kick off', 'is the market open Friday') and for any request for "
    "specific HISTORICAL or SEASONAL statistics — win-rates, average "
    "returns, 'how does the market do around July 4 / in September', any "
    "figure a reader would expect to be sourced, not recalled. "
    "ALSO answer WEB when the question is an OPINION or recommendation "
    "that has a factual edge a lookup would sharpen — a pricing or "
    "product comparison ('best whiskey under $50', 'better laptop for "
    "trading'), a who-won / when-happened / result ('did Verstappen win "
    "Monaco', 'is creatine still the move'), or the CURRENT discourse on "
    "something ('what's the room/market saying about IBIT'). The verdict "
    "is: would a real lookup change or sharpen the answer? If yes, WEB.\n\n"
    "Answer LOCAL if the question is: banter, a roast, or an opinion "
    "about room members; a pure vibe check ('what's up', 'tell a joke', "
    "'you good') that no lookup would change; OR answerable from the "
    "bot's own data — a member's trades or track record, a LIVE stock "
    "price or options chain, recent room chat history.\n\n"
    "The question may be preceded by chat-context lines; classify the "
    "ACTUAL question (usually the last line, after the final separator). "
    "When genuinely unsure, answer WEB — a wasted search costs seconds, "
    "but an unverified wrong fact gets traded on. Reserve LOCAL for what "
    "is CLEARLY banter, roast, member-data, or live-price territory.\n\n"
    "SECOND word — the question's REGISTER:\n"
    "FACT if the asker genuinely wants information — a real question "
    "with a right answer ('is warsh speaking today', 'when does ASML "
    "report', 'what year did toy story 3 come out', 'why is the market "
    "down'). The asker is not performing; mockery would be answering a "
    "sincere question with a slap. FACT also covers feedback about the "
    "bot's previous answer — a correction, a complaint about the "
    "answer's sources, accuracy, format, or tone ('never use X as a "
    "source again', 'that price was wrong'), or a message agreeing "
    "with or extending such feedback. The user wants acknowledgment "
    "or a fix, not a comeback.\n"
    "BANTER if the ask is itself a performance — a roast request, a "
    "callout, a flex, a bait ('roast terlin', 'who's the biggest bag "
    "holder', 'tell BK why he's poor'), or trash-talk dressed as a "
    "question. When unsure, answer FACT — a straight answer to banter "
    "is a minor miss; mocking a sincere question is the failure mode.\n\n"
    "Output EXACTLY two words: 'WEB FACT', 'WEB BANTER', 'LOCAL FACT', "
    "or 'LOCAL BANTER'."
)


async def _classify_ask_needs_web(
    client, ask_model: str, safety_settings, question: str
) -> tuple[bool, bool]:
    """Classify the question in ONE cheap call, two signals:

    Returns (needs_web, is_factual).
      needs_web  — True: route to the search-only grounded pass.
      is_factual — True: a sincere informational question (FACT), which
                   gates the straight-answer directive + the
                   asker-mockery guard. False: banter/roast/callout, or
                   classification unavailable — full register stays on.

    Fail-safes: any error / blank question returns (False, False) — the
    normal multi-tool path with today's register behavior, never a hard
    failure. A one-word legacy verdict ('WEB') defaults the register to
    FACT: a straight answer to banter is a minor miss, mocking a sincere
    question is the failure mode."""
    if not question or not question.strip():
        return (False, False)
    try:
        from google.genai import types
        # Only the tail matters — the real ask sits after the context
        # blocks. Cap to keep the classify call cheap and minimize slur
        # exposure from any quoted chat above it.
        tail = question.strip()[-1800:]
        resp = await client.aio.models.generate_content(
            model=ask_model,
            contents=[types.Content(
                role="user",
                parts=[types.Part.from_text(text=tail)],
            )],
            # No thinking_config: gemini-3.5-flash-lite answers 400
            # INVALID_ARGUMENT to thinking_budget=0, so every classify
            # call failed and every unrecognised question defaulted to
            # LOCAL/BANTER, i.e. no Google and no FACT register. A full
            # day of unsourced figures came from that one argument
            # (2026-09-03). Eight output tokens is the whole verdict.
            config=types.GenerateContentConfig(
                system_instruction=_ASK_ROUTER_INSTRUCTION,
                safety_settings=safety_settings,
                max_output_tokens=8,
                temperature=0.0,
            ),
        )
        # Classifier spend is ~8 output tokens — negligible, not tallied
        # (the per-call budget reservation in _answer_with_gemini already
        # over-reserves to cover it).
        verdict = ((resp.text or "").strip().upper())
        needs_web = verdict.startswith("WEB")
        is_factual = "BANTER" not in verdict
        return (needs_web, is_factual)
    except Exception as e:
        # WEB/FACT on failure, not LOCAL/BANTER: the instruction itself
        # says "when genuinely unsure, answer WEB", and a classifier
        # outage is the least sure state there is. Defaulting to banter
        # stripped Google from every question for a day and the bot
        # recited Kalshi odds and share counts from memory. A wasted
        # search on a banter line costs seconds; an unsourced figure
        # gets traded on. WARNING so an outage is visible in ops.
        log.warning(f"/ask: intent-router classify failed (defaulting WEB/FACT): {e}")
        return (True, True)


# (2026-07-16: _EARNINGS_DATE_RE removed with the route unification —
# lookup_earnings_date is now reachable on every ask, so no override is
# needed to steer earnings-date questions toward it.)


# Quote / lyric completion shapes — "finish the lyrics", "what's the
# next line", "complete the quote". Completing a verbatim text is a
# LOOKUP: 2026-07-12 the bot invented a fake bar rather than complete a
# lyric whose real words it wouldn't say. These force the WEB route so
# the answer is grounded, and the prompt's no-fake-lyrics rule handles
# the can't-say-it case honestly.
_QUOTE_COMPLETION_RE = re.compile(
    r"(?:finish|complete)\s+(?:th(?:e|is|at)\s+)?(?:song\s+)?"
    r"(?:lyrics?|quote|line|verse|bar)"
    r"|next\s+(?:line|bar|verse|lyric)\b"
    r"|how\s+does\s+(?:it|the\s+song|that\s+song)\s+go",
    re.IGNORECASE,
)


# Asker-mockery shapes — second-person derision aimed at the ASKER of a
# FACT-classified question: inventing a premise they never stated
# ("you're confusing X with Y"), or scolding them for asking ("stop
# looking for a speech that isn't happening"). Only enforced when the
# router said FACT — on banter these same shapes are legitimate register.
# The 2026-07-08 exemplar: "is warsh speaking today" (a sincere schedule
# question) answered with both shapes above.
_ASKER_MOCKERY_RES = [
    # invented premise: telling the asker what they think/confuse.
    # Apostrophe class covers ASCII ' and curly ’ — Discord answers ship
    # the curly one.
    re.compile(
        r"\byou[’']?re\s+(?:confusing|conflating|mixing\s+up)\b",
        re.IGNORECASE),
    re.compile(
        r"\byou\s+(?:clearly|obviously)\s+(?:think|believe|want|have)\b",
        re.IGNORECASE),
    # scolding the asker for the act of asking / hoping
    re.compile(
        r"\b(?:stop|quit)\s+(?:looking|asking|searching|waiting|hoping|"
        r"hunting)\b", re.IGNORECASE),
    re.compile(r"\bjust\s+because\s+you\s+(?:want|wish|hope)\b", re.IGNORECASE),
    re.compile(r"\b(?:that[’']?s\s+(?:just\s+)?you\s+coping|cope\s+harder)\b",
               re.IGNORECASE),
]


# Roast-recycle detection — 2026-07-10: three roasts of ZHawk inside two
# minutes remixed the same four profile hooks (GEO / no-exit / LARP /
# casino), earning "omniwiz doesn't know you or how to insult you at
# all. pathetic." The prompt-level anti-recycling block is advisory and
# the model ignored it; this is the code-level check. A roast is
# "recycled" when it shares >= _RECYCLE_HOOK_MIN distinctive hooks
# (cashtags + crude-stemmed content words) with a prior answer to the
# SAME asker. BANTER-gated by the caller — factual answers legitimately
# repeat facts.
_HOOK_STOPWORDS = {
    "about", "actual", "actually", "after", "again", "against", "answer",
    "because", "been", "before", "being", "better", "call", "could",
    "even", "every", "first", "from", "getting", "have", "here", "just",
    "keep", "know", "like", "little", "look", "make", "more", "most",
    "much", "need", "never", "only", "other", "over", "people", "post",
    "real", "really", "right", "room", "same", "should", "since", "some",
    "spend", "start", "still", "than", "that", "their", "them", "then",
    "there", "these", "they", "thing", "think", "this", "those",
    "through", "time", "trade", "trader", "trades", "trading", "want",
    "week", "were", "what", "when", "where", "which", "while", "whole",
    "with", "without", "would", "your",
}


# All-caps tokens that are NOT tickers (roasts write tickers bare —
# "GEO entries", no cashtag — so caps tokens count as hooks, minus the
# acronyms trading prose uses constantly).
_HOOK_CAPS_STOP = {
    "AI", "US", "UK", "EU", "USA", "CEO", "CFO", "ETF", "IPO", "GDP",
    "CPI", "PPI", "FED", "LOL", "IMO", "NFA", "PSA", "THE", "AND",
    "NOT", "YOU", "OK",
}


def _extract_roast_hooks(text: str) -> set[str]:
    """Distinctive hooks in a roast: cashtags, bare ALL-CAPS tickers
    ('GEO entries' carries no $), and content words >=4 chars, crude-
    stemmed so LARPing/LARP and exits/exit collide. Contractions are
    cut at the apostrophe ('you’re' -> 'you' -> dropped as short)."""
    if not text:
        return set()
    hooks = {t.upper() for t in re.findall(r"\$([A-Za-z]{1,6})\b", text)}
    for t in re.findall(r"\b[A-Z]{2,6}\b", text):
        if t not in _HOOK_CAPS_STOP:
            hooks.add(t)
    for w in re.findall(r"[a-zA-Z][a-zA-Z'’-]{3,}", text.lower()):
        w = w.split("'")[0].split("’")[0].strip("-")
        for suf in ("ing", "ed", "es", "s"):
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[: -len(suf)]
                break
        if len(w) < 4 or w in _HOOK_STOPWORDS:
            continue
        hooks.add(w)
    return hooks


_RECYCLE_HOOK_MIN = 4

# P&L-monotone detection — 2026-07-10 user feedback: "your roasts need
# to target more personal stuff than trading money losses cuz it's just
# lame and repetitive." The prompt now states the hierarchy (personal
# color beats P&L); this is the code floor: a BANTER roast built purely
# from trading-loss vocabulary with ZERO hooks from the dossier's
# personal-color sections gets one rewrite. Stemmed to match
# _extract_roast_hooks output.
_PNL_HOOKS = {
    "bag", "baghold", "exit", "entri", "entry", "position", "portfolio",
    "account", "trade", "trad", "loss", "losse", "loser", "call", "put",
    "option", "casino", "money", "receipt", "ledger", "scalp", "chart",
    "leverage", "liquidat", "underwater", "paperhand", "port", "expiry",
    "strike", "stop-loss", "green", "gain", "profit", "pump", "dump",
}


def _is_pnl_hook(h: str) -> bool:
    """P&L-vocabulary test for a hook: direct hit, singular form (short
    words like 'bags' survive the crude stemmer un-stripped), or a bare
    ALL-CAPS ticker."""
    low = h.lower()
    if low in _PNL_HOOKS:
        return True
    if low.endswith("s") and low[:-1] in _PNL_HOOKS:
        return True
    return h.isupper() and 2 <= len(h) <= 6

# Dossier sections that carry personal color (vs trading records).
_PERSONAL_SECTION_RE = re.compile(
    r"\*\*(?:Recent personal life|Retarded takes|Personality and style)"
    r"\.\*\*\s*\n(.*?)(?=\n\s*\*\*|\n- \*\*|\Z)",
    re.DOTALL,
)


def _personal_color_hooks(profiles_block: str) -> set[str]:
    """Hooks from the dossier's personal-color sections — the pool a
    good roast draws from. P&L vocabulary is excluded even here:
    'allergic to receipts' in a Personality section must not let a
    receipts jab count as personal color."""
    pool: set[str] = set()
    for m in _PERSONAL_SECTION_RE.finditer(profiles_block or ""):
        pool |= _extract_roast_hooks(m.group(1))
    return {h for h in pool if not _is_pnl_hook(h)}


def _roast_is_pnl_monotone(answer: str, profiles_block: str) -> bool:
    """True when a roast is all trading-loss vocabulary and touches none
    of the dossier's personal color. Callers gate on BANTER — factual
    answers talk P&L legitimately."""
    if not answer:
        return False
    hooks = _extract_roast_hooks(answer)
    if not hooks:
        return False
    pnl_n = len({h for h in hooks if _is_pnl_hook(h)})
    if pnl_n < 3:
        return False
    pool = _personal_color_hooks(profiles_block)
    return not (hooks & pool)


# 12, not 8 (2026-09-19 review): eight words of connective prose
# ("is right there on the podium competing for silver") recurs between
# answers about different people, and a reword there costs a model call
# to fix nothing. A span must also carry something distinctive.
_REPEATED_SPAN_MIN_WORDS = 12
# Words that carry no subject. A span made only of these is phrasing,
# not material.
_SPAN_STOPWORDS = frozenset("""
a an and are as at be been but by for from had has have he her him his
in into is it its like me my not of on or our out she so that the their
them then there these they this to too up was we were what when which
who will with you your about after all also any been before being both
can could did do does down get got just more most no now off one only
other over own same some still such than too very
""".split())


def _span_is_distinctive(span: str) -> bool:
    return any(w not in _SPAN_STOPWORDS for w in span.split())


def _repeated_span(answer: str, prior_answers: list[str],
                   min_words: int = _REPEATED_SPAN_MIN_WORDS) -> str:
    """The longest run of words the answer shares verbatim with any
    recent answer, or "" when nothing long enough repeats.

    Separate from `_recycled_roast_hooks` on purpose. That one compares
    stemmed topic hooks and drives a rewrite that INJECTS a roast, so
    it is gated on clapback shape (it once rewrote a factual Boeing
    answer into a jab). This one only asks whether the bot is saying
    the same sentence twice, which is safe to ask of any answer, and
    its rewrite only asks for different words.

    2026-09-18: four answers inside eight minutes carried "industrial-
    grade operation on unbridled slurs and Facebook ragebait" about the
    same member, because a cached profile paragraph was the only
    material the turn had.
    """
    if not answer or not prior_answers:
        return ""
    cur = re.findall(r"[a-z0-9$%']+", answer.lower())
    if len(cur) < min_words:
        return ""
    cur_spans = {" ".join(cur[i:i + min_words])
                 for i in range(len(cur) - min_words + 1)}
    best = ""
    for pa in prior_answers:
        prev = re.findall(r"[a-z0-9$%']+", (pa or "").lower())
        for i in range(len(prev) - min_words + 1):
            span = " ".join(prev[i:i + min_words])
            if (span in cur_spans and len(span) > len(best)
                    and _span_is_distinctive(span)):
                best = span
    return best


# A reused punchline is shorter than a reused sentence (2026-10-01:
# "his mom's CRDO bags get torched" went to Sam's question at 11:57 and to
# Monsoon's at 12:00; six words, so the 12-word span check passed, and the
# hook check is gated to second-person clapbacks, which these were not).
_REPEATED_JOKE_MIN_WORDS = 5
_JOKE_MIN_DISTINCT = 2


def _repeated_joke(answer: str, prior_answers: list[str]) -> str:
    """A run of at least _REPEATED_JOKE_MIN_WORDS words shared verbatim
    with a recent answer that carries at least _JOKE_MIN_DISTINCT
    distinctive words (four letters or more and not connective, or a
    ticker or figure). '' when there is none."""
    if not answer or not prior_answers:
        return ""
    cur = re.findall(r"[a-z0-9$%']+", answer.lower())
    n = _REPEATED_JOKE_MIN_WORDS
    cur_spans = {" ".join(cur[i:i + n]) for i in range(len(cur) - n + 1)}

    def _distinct(span: str) -> int:
        return sum(1 for w in span.split()
                   if w not in _SPAN_STOPWORDS and w not in _HOOK_STOPWORDS
                   and (len(w) >= 4 or any(c.isdigit() or c == "$" for c in w)))
    best = ""
    for pa in prior_answers:
        prev = re.findall(r"[a-z0-9$%']+", (pa or "").lower())
        for i in range(len(prev) - n + 1):
            span = " ".join(prev[i:i + n])
            if span in cur_spans and _distinct(span) >= _JOKE_MIN_DISTINCT \
                    and len(span) > len(best):
                best = span
    return best


def _recycled_roast_hooks(answer: str, prior_answers: list[str]) -> list[str]:
    """Hooks the new answer shares with ANY single prior answer to the
    same asker. Compared per-prior-answer (not against the union) so the
    threshold means 'this reads like a remix of THAT roast'."""
    if not answer or not prior_answers:
        return []
    cur = _extract_roast_hooks(answer)
    if not cur:
        return []
    best: set[str] = set()
    for pa in prior_answers:
        shared = cur & _extract_roast_hooks(pa)
        if len(shared) > len(best):
            best = shared
    return sorted(best)


# Phantom image-read shapes — the answer claims to have SEEN/received a
# screenshot when NO image reached the Gemini call. 2026-07-10: the bot
# told 2pale "So you actually have a screenshot. 6.1x isn't 7x ... you
# finally stopped larping and posted a fill" — with zero image bytes in
# the request. It invented a reading of a receipt and validated an
# undocumented 7x claim on the strength of its own fabrication. Callers
# gate on `not images` — with an image actually attached, reading it is
# the whole point.
_PHANTOM_IMAGE_READ_RES = [
    # acceptance: "you actually have/posted a screenshot / fill / receipt"
    # — gap allows up to 5 filler words ("you finally stopped larping
    # and posted a fill", the shipped 07-10 sentence, carries 4).
    re.compile(
        r"\byou\s+(?:\w+\s+){0,5}?(?:actually\s+have|posted|sent|dropped|"
        r"uploaded)\s+(?:a|the|that|your)\s+(?:screen\s*shot|screenshot|"
        r"image|pic|chart|receipt|fill)\b",
        re.IGNORECASE),
    # reading: "the/your screenshot shows/says/reads ..."
    re.compile(
        r"\b(?:the|your|that)\s+(?:screen\s*shot|screenshot|image|pic|"
        r"chart|receipt)\s+(?:shows|says|reads|confirms|proves)\b",
        re.IGNORECASE),
    # perception: "I (can) see the/your screenshot ..."
    re.compile(
        r"\bI\s+(?:can\s+)?see\s+(?:the|your|that)\s+(?:screen\s*shot|"
        r"screenshot|image|pic|chart|receipt)\b",
        re.IGNORECASE),
]
# Negation / demand forms are legitimate ("post the receipt", "you never
# posted an exit") — skip sentences carrying them.
_PHANTOM_NEGATION_RE = re.compile(
    r"\b(?:never|no|not|didn[’']?t|don[’']?t|without|post\s+(?:the|a|it))\b",
    re.IGNORECASE,
)


def _phantom_image_read_violations(answer: str) -> list[str]:
    """Sentences claiming the bot read/received an image. Callers gate on
    the call having carried NO image bytes — then every such claim is
    invented. Sentence-level so the strip keeps the rest."""
    if not answer:
        return []
    out: list[str] = []
    for sent in re.split(r"(?<=[.!?])\s+", answer):
        if _PHANTOM_NEGATION_RE.search(sent):
            continue
        if any(rx.search(sent) for rx in _PHANTOM_IMAGE_READ_RES):
            out.append(sent)
    return out


def _asker_mockery_violations(answer: str) -> list[str]:
    """Sentences in `answer` that mock the asker of a sincere question.
    Sentence-level so the strip fallback keeps the factual core. Callers
    gate on the router's FACT verdict — never run this on banter."""
    if not answer:
        return []
    out: list[str] = []
    for sent in re.split(r"(?<=[.!?])\s+", answer):
        if any(rx.search(sent) for rx in _ASKER_MOCKERY_RES):
            out.append(sent)
    return out


# FACT-answer jab detection (2026-07-27 planets question: a clean
# factual answer closed with a roast arrow about the asker's MU calls;
# the asker's verbatim feedback — "I didn't ask for the sarcasm at the
# end". The FACT directive and Type 1 profile rules both ban jab
# padding; this is the code-level enforcement, same pattern as the
# asker-mockery guard. A jab = second-person address + roast
# vocabulary in the same sentence; the trade-advice register ("you're
# betting on whether OCI can scale") carries no roast marker and never
# matches. FACT-gated by the caller — on banter these shapes are the
# product.)
_JAB_SECOND_PERSON_RE = re.compile(
    r"\byou(?:r|[’']re|[’']ll|[’']d|[’']ve)?\b", re.IGNORECASE,
)
_JAB_ROAST_MARKER_RE = re.compile(
    r"\b(?:spamm\w*|cop(?:e|ing)\b|crying|bag[- ]?hold\w*|bags\b"
    r"|lotto\w*|worthless|degenerate\w*|martingal\w*|liquidat\w*"
    r"|blow(?:n|ing)?[- ]?up|round[- ]?tripp?\w*"
    r"|chas(?:e|ing)\s+(?:green|tops|entries|pumps)"
    r"|your\s+(?:account|portfolio|p&l|book\s+is)"
    r"|expire[sd]?\s+worthless)",
    re.IGNORECASE,
)


def _fact_jab_sentences(answer: str) -> list[str]:
    """Sentences of a FACT-routed answer that jab the asker — roast
    material tacked onto a sincere factual reply. Strip input."""
    return [
        s for s in _split_sentences(answer or "")
        if _JAB_SECOND_PERSON_RE.search(s)
        and _JAB_ROAST_MARKER_RE.search(s)
    ]


# Clapback fidelity (2026-07-29 kyle/ZHawk blend). In a multi-party
# thread both dossiers ride in WHO'S TALKING, and under sustained-roast
# pressure the model attributed ZHawk's receipts (XSP trade, Austin,
# Excel) to bearishkyle and invented replacements when corrected
# ("fine, dad's fund"). Receipts at answer time: distinctive claims in
# an ungrounded BANTER answer must appear in the ASKER'S OWN material.

def _member_handles_in_profiles(profiles_block: str) -> list[tuple[str, str]]:
    """(display, username) for every member loaded into WHO'S TALKING."""
    out: list[tuple[str, str]] = []
    for m in re.finditer(r'^- \*\*(.+?)\*\*\s*\(([^,)]+)', profiles_block or "",
                         re.M):
        disp = (m.group(1) or "").strip()
        uname = (m.group(2) or "").strip().lstrip("@")
        if uname:
            out.append((disp, uname))
    return out


def _roast_subjects(
    question: str, profiles_block: str,
    asker_username: str, asker_display: str,
) -> list[tuple[str, str]]:
    """Every member a question is about, ordered by first mention.

    2026-08-12, second pass: the single-subject version walked the
    PROFILES block and returned the first member whose handle appeared
    anywhere in the question. With two people tagged that resolved by
    profiles-block order, which has nothing to do with the question —
    "is @Tulch worse than @Monsoon" and "is @Monsoon worse than @Tulch"
    both returned Monsoon, because Monsoon happened to be listed first.

    Ordering by position in the question makes the primary subject the
    one actually named first, and returning all of them lets a
    comparison question draw on both dossiers legitimately.
    """
    q = question or ""
    lines = [ln for ln in q.splitlines()
             if ln.strip() and not ln.strip().startswith(("[", "2026-"))]
    ask_line = lines[-1] if lines else q
    a_uname = (asker_username or "").strip().lower()
    a_disp = (asker_display or "").strip().lower()
    found: list[tuple[int, str, str]] = []
    for disp, uname in _member_handles_in_profiles(profiles_block):
        if uname.lower() in (a_uname, a_disp) or disp.lower() in (a_uname,
                                                                  a_disp):
            continue  # the asker is not their own subject
        best: int | None = None
        for handle in (uname, disp):
            if not handle:
                continue
            if len(handle) < 3:
                # Short handles (BK, Ry) can never bare-text match —
                # two letters collide with ordinary words constantly.
                # But an explicit @-mention is unambiguous REGARDLESS
                # of length: mention resolution already ran, so "@BK"
                # in the question is a deliberate reference, not a
                # collision. Without this, short-handle members could
                # never be subjects and their questions fell back to
                # asker-scoped receipts — the same misscoping the Tulch
                # incident documented, and the same >=3 assumption that
                # turned out to be the fixture-27 harness bug. The
                # production copy was never revisited until 2026-08-27.
                m = re.search(rf"@{re.escape(handle)}\b", ask_line, re.I)
            else:
                m = re.search(rf"@?\b{re.escape(handle)}\b", ask_line,
                              re.I)
            if m and (best is None or m.start() < best):
                best = m.start()
        if best is not None:
            found.append((best, disp, uname))
    found.sort(key=lambda t: t[0])
    return [(d, u) for _pos, d, u in found]


def _roast_subject(
    question: str, profiles_block: str,
    asker_username: str, asker_display: str,
) -> tuple[str, str] | None:
    """The member a question is ABOUT, when that is not the asker.

    2026-08-12: SV asked "is @Tulch still the donkey of the room?" and the
    fidelity guard below scoped its receipts pool to SV. Every correct
    claim about Tulch (his SanDisk-only alert ledger, his 86.93% SPXW
    close, his own catchphrase) is absent from SV's material, so a guard
    that fired would have flagged all of them and rewritten a correct
    roast into a vague one. `ask_prompt.py` already tells the model that a
    question about another member takes its substance from the SUBJECT'S
    profile; the guard disagreed with the prompt about whose material
    counts. This resolves that disagreement in the prompt's favour.

    Returns None when the question names nobody but the asker, which
    keeps the original asker-scoped behaviour for self-directed banter.
    With several members tagged this is the FIRST one named — see
    _roast_subjects for the full list.

    Only the real question line is read. The injected VERBATIM and
    REPLIED-TO blocks quote other members wholesale and would otherwise
    make every reply look like a third-party question.
    """
    subs = _roast_subjects(question, profiles_block, asker_username,
                           asker_display)
    return subs[0] if subs else None


# Third-person reference to the subject. The naming problem exists ONLY
# here: a reply that addresses someone as "you" is unambiguous by
# construction, because the referent is whoever is being replied to.
_THIRD_PERSON_REF_RE = re.compile(
    r"\b(he|him|his|she|her|hers|they|them|their|"
    r"(?:the|that|this|a) (?:guy|dude|man|kid))\b",
    re.IGNORECASE,
)


def _member_material_surface(
    profiles_block: str, chat_context: str,
    username: str, display: str, question: str,
) -> str:
    """Receipts pool for ONE member: THEIR WHO'S TALKING section (not the
    co-loaded members'), THEIR chat lines, and the question.

    Used for the asker on self-directed banter and for the subject when
    the question is about somebody else.
    """
    parts = [question or ""]
    uname = (username or "").strip().lower()
    if uname:
        for sec in re.split(r"(?m)^(?=- \*\*)", profiles_block or ""):
            head = sec.split("\n", 1)[0].lower()
            if f"({uname}" in head:
                parts.append(sec)
                break
    disp = (display or "").strip().lower()
    for ln in (chat_context or "").splitlines():
        label = ln.split(": ", 1)[0].lower()
        if uname and f"({uname})" in label:
            parts.append(ln)
        elif disp and label == disp:
            parts.append(ln)
    return "\n".join(parts)


def _asker_material_surface(
    profiles_block: str, chat_context: str,
    asker_username: str, asker_display: str, question: str,
) -> str:
    """Back-compat wrapper — the asker-scoped pool."""
    return _member_material_surface(
        profiles_block, chat_context, asker_username, asker_display, question,
    )


def _clapback_claim_tokens(answer: str) -> list[str]:
    """Distinctive claim tokens in a clapback: cashtags, bare
    uppercase tickers (2-5 caps), and mid-sentence capitalized
    entities. Room voice is lowercase-heavy, so mid-sentence caps are
    deliberate entity mentions; sentence-initial caps are skipped to
    avoid flagging ordinary sentence case."""
    toks: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r"\$([A-Za-z]{1,6})\b|\b([A-Z]{2,5})\b",
                         answer or ""):
        t = m.group(1) or m.group(2)
        tl = t.lower()
        if (not t.isalpha() or t.upper() in _TICKER_FALSE_POSITIVES
                or tl in seen):
            continue
        seen.add(tl)
        toks.append(t)
    for m in re.finditer(r"\b([A-Z][a-z]{2,15})\b", answer or ""):
        t = m.group(1)
        tl = t.lower()
        if tl in seen or tl in _NAME_CHECK_STOP:
            continue
        prev = (answer or "")[:m.start()].rstrip()
        if not prev or prev[-1] in '.!?"“’':
            continue  # sentence-initial / quote-opening — plain case
        seen.add(tl)
        toks.append(t)
    return toks


# Words a roast can use freely: they carry no personal claim. Kept
# deliberately broad — this list only has to cover ordinary prose, and
# a miss costs one flagged word that the rewrite pass can restore.
_GENERIC_ROAST_WORDS = frozenset("""
about after again against already always another anyone around because
before being below better between board bought bring building built
called cannot chart charts check close closed comes coming could
country couple course covered decided decide deep does doing done
down during early enough entire entry entries even ever every exactly
exit exits expect expecting first found from getting gonna guess
happen happened having here hold holding hours https https into
its just keep keeps kind know known last later least leave less
level levels like liked little long longer look looking looks lose
loses losing loss losses lost made make makes making many market
markets maybe mean means might money month months more morning most
move moved moves much need needs never next nothing number numbers
often only open opened other others over own paid people perfect
place play played playing point points position positions post
posted price prices probably put puts quite rate rates read ready
real really reason right same season second seems sell selling send
sent series session share shares short should show shows side simply
since single small some someone something soon spend spent still
stock stocks stop street strike sure take taken takes taking talk
talking tape than that their them then there these they thing things
think this those though three through time times today together
tomorrow took trade traded trades trading tried true trying turn
under until using very wait waiting want wanted watch watching week
weeks well went were what when where which while whole will with
without work working would year years your yours
smack smacking carry carrying carried household night nights writing
write wrote spend spending build built building account accounts
straight lately barely hardly simply merely mostly rather pretty
whatever anything everything nobody somebody everyone entire whole
""".split())


def _invented_personal_details(answer: str, *contexts: str) -> list[str]:
    """Distinctive content words in a personal roast that appear NOWHERE
    in the model's own input.

    WHY (2026-08-25): _clapback_claim_tokens only sees cashtags, caps
    tickers and mid-sentence Capitalized words. Personal-life details
    are lowercase — pontoon, koozie, apartment, elevator — so a roast
    could invent one and the fidelity guard found literally zero tokens
    to check. A real answer to a member ("your next basecat gamble ...
    on the pontoon") shipped with "pontoon" appearing in no profile,
    no message, and no part of the prompt.

    The rule is provenance, not vocabulary: if a distinctive word is not
    in the subject's material, the question, or the chat the model was
    handed, the model made it up. Generic prose is stoplisted; short
    words are ignored; anything the input contains passes.
    """
    hay = " ".join(c or "" for c in contexts).lower()
    hay = re.sub(r"[^a-z0-9 ]+", " ", hay)
    hay_words = set(hay.split())
    out: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r"\b([a-z][a-z'-]{4,15})\b", (answer or "").lower()):
        w = m.group(1).strip("'-")
        if len(w) < 5 or w in seen or w in _GENERIC_ROAST_WORDS:
            continue
        # "non-carbonated" is present when the material says
        # "NON CARBONATED"; compare part-wise, not as one token.
        if "-" in w and all(
                p in hay_words or len(p) < 5 for p in w.split("-")):
            continue
        # Singular/plural and simple inflections count as present.
        stems = {w, w.rstrip("s"), w + "s"}
        if w.endswith("ing"):
            stems |= {w[:-3], w[:-3] + "e"}
        if w.endswith("ed"):
            stems |= {w[:-2], w[:-1]}
        if stems & hay_words:
            continue
        seen.add(w)
        out.append(w)
    return out


def _clapback_fidelity_violations(answer: str, material: str) -> list[str]:
    """Claim tokens in `answer` absent from the asker's own material —
    cross-attribution or invention, either way not their receipt."""
    low = (material or "").lower()
    return [t for t in _clapback_claim_tokens(answer)
            if t.lower() not in low]


_HOSTILE_RE = re.compile(
    r"\b(shut up|stfu|fuck you|fuck off|you suck|useless|garbage bot|"
    r"dumb bot|stupid bot|trash bot|retarded bot|dogshit|dog shit|"
    r"worthless|kys|kill yourself|shut the fuck)\b",
    re.IGNORECASE,
)


def _names_a_member(question: str) -> bool:
    """A room member is named in the asker's own words (alias map in
    memory, no database read). Total: False on any failure."""
    try:
        from discord_bot.ask_router import asker_text
        return bool(db.members_named_in_text(asker_text(question)))
    except Exception:
        return False


def _member_names_in(question: str) -> list[str]:
    """The names, as written, of the room members in the asker's own words
    (the same in-memory alias map as `_names_a_member`). Total."""
    try:
        from discord_bot.ask_router import asker_text
        named = db.members_named_in_text(asker_text(question))
        return sorted({s for ss in named.values() for s in ss})
    except Exception:
        return []


def _is_hostile_exchange(question: str) -> bool:
    """True when the asker actually came at the bot in THIS message.
    Gates the disengage line (2026-08-25): "you done?" is the right
    answer to an attack and a bizarre one to "remind me to sell
    everything on Sept 15". Deliberately narrow — the cost of missing
    an attack is a plain answer; the cost of a false positive is the
    bot insulting someone who asked a normal question."""
    if not question:
        return False
    # The asker's own words: neither the bot's quoted prior message nor
    # the lines of a quoted member block (the old strip removed only the
    # block's header, so another member's insults counted as the asker's).
    from discord_bot.ask_router import asker_text
    return bool(_HOSTILE_RE.search(asker_text(question)))


_TRACE_EXCERPT_CHARS = 1500


def _trace_excerpt(result) -> str:
    """The start of a tool result, kept on its trace entry for the ask
    log. Audits had to replay a question to see what a tool returned
    (2026-10-10: the fantasy totals behind BK's matchup answer)."""
    try:
        import json as _json
        s = _json.dumps(result, default=str, ensure_ascii=False)
    except Exception:
        s = str(result)
    return s[:_TRACE_EXCERPT_CHARS]


def _trace_figs(result) -> list[str]:
    """The numbers in a tool payload, kept on its trace entry so the Data
    footer names a figure feed only when the answer used one of them
    (data_footer.footer, 2026-10-08)."""
    try:
        from discord_bot.data_footer import payload_figs
        return sorted(payload_figs(str(result)))[:800]
    except Exception:
        return []


def _trace_src(result) -> list[str]:
    """Which provider served each row of a payload (a quote's `source`),
    so the Data footer names that one and not every feed the tool can use
    (data_footer.payload_sources, 2026-11-26)."""
    try:
        from discord_bot.data_footer import payload_sources
        return payload_sources(result)
    except Exception:
        return []


def _is_clapback_shaped(answer: str) -> bool:
    """True when the answer is a clapback AT THE ASKER — it addresses
    them in second person. The fidelity guard only applies here: a
    third-person informational answer (chat summary, leaderboard, "who
    said X") legitimately names OTHER members and must not be checked
    for 'asker's own material' (2026-07-29: a summary got mangled to a
    mid-sentence 'and' because the guard treated every named member as
    cross-attribution)."""
    if not answer:
        return False
    # An ARROW-FORMATTED answer is the informational shape, never a
    # clapback — even when it closes with a jab that says "your"
    # (2026-08-25: "remind me to sell everything on Sept 15" returned
    # two arrows, one of them a light jab; this counted 2x "you", the
    # fidelity guard then flagged the bot's OWN words "Reminder" and
    # "OPEX" as another member's receipts, stripped both arrows, and
    # shipped the hostile disengage line "you done?" to a benign
    # question). Jab-stripping on informational answers is the
    # `_jab_residual` path's job, not the clapback guard's.
    if "→" in answer:
        return False
    # Count second-person addresses; a stray "your" in an aside isn't a
    # clapback, a wall of "you...you...your" is.
    n = len(re.findall(
        r"\byou(?:r|[’']re|[’']ll|[’']d|[’']ve|s)?\b", answer, re.IGNORECASE))
    return n >= 2


def _extract_code_images(response) -> list[tuple[bytes, str]]:
    """(bytes, mime) for the FINAL image the code-execution response
    rendered. The model often iterates a chart (draft → draft → final),
    each plt.show() emitting an inline image part; surfacing all of them
    posts 3 near-duplicate graphs (2026-07-29). Only the last render is
    the polished one, so return just that."""
    imgs: list[tuple[bytes, str]] = []
    try:
        parts = response.candidates[0].content.parts or []
    except (AttributeError, IndexError, TypeError):
        return imgs
    for p in parts:
        inl = getattr(p, "inline_data", None)
        if inl is None:
            continue
        mime = getattr(inl, "mime_type", "") or ""
        data = getattr(inl, "data", None)
        if data and mime.startswith("image/"):
            imgs.append((data, mime))
    return imgs[-1:]  # final render only


def _build_ask_embeds(full_text: str, code_images):
    """Build the reply embeds + files. When a chart rendered, the image
    goes in its OWN embed placed FIRST, then the text embed — Discord
    always renders an embed's image at the bottom of that embed, so a
    chart-on-top layout needs two ordered embeds (2026-07-29 owner
    request). No chart → a single text embed."""
    text_embed = discord.Embed(description=full_text, color=0x228B22)
    text_embed.set_footer(text="Hi, I'm AI-powered - NFA")
    files = []
    img_embed = None
    for _i, (_data, _mime) in enumerate(code_images[:1]):  # one chart
        _ext = "png" if "png" in _mime else (_mime.split("/")[-1] or "png")
        _fname = f"quant_{_i}.{_ext}"
        try:
            files.append(discord.File(io.BytesIO(_data), filename=_fname))
            img_embed = discord.Embed(color=0x228B22)
            img_embed.set_image(url=f"attachment://{_fname}")
        except Exception as _fe:
            log.warning(f"/ask: chart attach failed (non-fatal): {_fe}")
    embeds = [img_embed, text_embed] if img_embed else [text_embed]
    return embeds, files


def _normalize_ask_result(result):
    """_answer_with_gemini returns a bare discord.Embed on the error/
    guard paths and an (embeds_list, files) tuple on the chart success
    path. Normalize to (embeds_list, files) — always a list — so the
    send sites can `send(embeds=...)` in order (chart first)."""
    if isinstance(result, tuple):
        first, files = result
        files = list(files or [])
    else:
        first, files = result, []
    embeds = first if isinstance(first, list) else [first]
    return embeds, files


def _record_published_book(out_meta: dict, sent_msg, channel_id) -> None:
    """Pair a captured book with the message id it went out as.

    Best-effort by design: failing to record a book costs one missed
    correction opportunity, which is exactly where things stood before
    this feature existed. It must never turn a delivered answer into a
    user-visible error.
    """
    try:
        book = (out_meta or {}).get("book")
        mid = getattr(sent_msg, "id", None)
        if not book or mid is None or channel_id is None:
            return
        db.record_bot_book_post(
            discord_message_id=int(mid),
            channel_id=int(channel_id),
            caller=book["caller"],
            tickers=book["tickers"],
        )
        log.info(
            f"book post recorded: caller={book['caller']} "
            f"msg={mid} tickers={','.join(book['tickers'])}")
    except Exception as e:
        log.warning(f"record_bot_book_post failed (non-fatal): {e}")


def _capture_book_context(args: dict, result, out_meta: dict) -> None:
    """Note that this turn published a registered caller's open book.

    Only the CALLER anchor counts, and only when the response actually
    carried open positions (kind 'open' or 'all'). A 'recent' or 'tally'
    lookup publishes no position list, so there is nothing for a
    correction to refer to.

    Reads the tickers from the DB rather than parsing them back out of
    the rendered text: the block is prose assembled for a model, and
    re-parsing prose to recover data we already had is how a formatting
    tweak silently breaks a correctness path.
    """
    try:
        if not isinstance(result, dict) or result.get("status") != "ok":
            return
        anchor = result.get("anchor") or {}
        if anchor.get("type") != "caller":
            return
        caller = (anchor.get("name") or "").strip().lower()
        kind = (args.get("kind") or "all").strip().lower()
        if not caller or kind not in ("open", "all"):
            return
        positions = db.get_current_analyst_positions(
            caller=caller, tracking_mode="caller")
        tickers = sorted({(p.get("ticker") or "").strip().upper()
                          for p in positions if (p.get("ticker") or "").strip()})
        if tickers:
            out_meta["book"] = {"caller": caller, "tickers": tickers}
    except Exception as e:
        # Never let bookkeeping break an answer that is otherwise fine.
        log.warning(f"book-context capture failed (non-fatal): {e}")


def _ask_pipeline_source() -> str:
    """Source of the whole /ask pipeline: _answer_with_gemini plus its
    eleven phase functions, in order. The wiring smokes pin strings in
    this text; before the 2026-09-01 split they read the one function."""
    import inspect as _inspect
    g = globals()
    parts = [_inspect.getsource(g["_answer_with_gemini"])]
    for name in sorted(n for n in g if re.match(r"_ask_\d\d_", n)):
        parts.append(_inspect.getsource(g[name]))
    # the failure replies, moved out of _answer_with_gemini 2026-10-26
    parts.append(_inspect.getsource(g["_ask_error_message"]))
    return chr(10).join(parts)


def _turn_tokens() -> str:
    turn = _usage_ledger.current_turn()
    return turn.summary() if turn else ""


class _AskEarly:
    """A phase decided the answer early (budget refusal); the caller
    returns .value in place of the pipeline result."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class _RetryTally:
    """Token usage of every retry call after the tool loop, summed on
    the object so the caller can add it to the loop's own total at
    record time. Until 2026-09-09 this was a closure doing `nonlocal`
    on phase 3's parameter copy of the total, which phase 3 never
    returned, so the 19 retry tallies in phases 3-9 were dropped and
    the budget under-counted every guarded turn."""
    __slots__ = ("total", "calls")

    def __init__(self):
        self.total = 0
        self.calls = 0

    def __call__(self, resp) -> None:
        try:
            if resp.usage_metadata is None:
                return
            self.total += _total_tokens(resp)
            self.calls += 1
        except Exception:
            pass


async def _ask_00_setup_tools_and_context(
    channel_id,
    profile_user_ids,
    user_id,
    question,
    channel_name="",
    client=None,
):
    """Phase 0 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.
    None-initialised outputs are assigned only on some paths and
    were never read on the others.
    """
    _prior_bot_answer_texts = None
    config = None
    cross_window_block = None
    profiles_block = None
    safety_settings = None
    types = None
    from google.genai import types
    # Two tools available to the model:
    #   1. Google Search grounding — for current/factual lookups
    #   2. search_chat_messages — for historical room-chat lookups
    # Gemini requires tool_config.include_server_side_tool_invocations=True
    # to mix a built-in tool (Google Search) with function declarations.
    # Without that flag the API returns 400 INVALID_ARGUMENT. The model
    # picks which tool (or none) based on the question.
    # Safety settings — set ALL categories to BLOCK_NONE on input.
    # The prompt deliberately injects raw verbatim quotes from chat
    # (subject-verbatim block, slur_examples in user profiles) so
    # the bot can analyze room dynamics, racism-rank, and answer
    # questions like "what's Abe's win rate" without the input
    # being rejected. Production log on 2026-05-28:
    #   prompt_block='PROHIBITED_CONTENT'
    # …on a benign "what's Abe's win rate this week" because the
    # subject-verbatim block contained slurs Abe had posted. With
    # default safety, Gemini rejects the whole prompt before
    # generating anything, and the user sees a blank embed (or
    # the misleading "safety filter tripped" fallback). The bot's
    # design intent is to READ this content for analysis. The setting
    # covers what the model writes as well, so nothing at Google's side
    # stops a harmful answer: discord_bot/violence_guard.py reads the
    # finished one (2026-12-30).
    safety_settings = [
        types.SafetySetting(
            category=cat,
            threshold=types.HarmBlockThreshold.BLOCK_NONE,
        )
        for cat in (
            types.HarmCategory.HARM_CATEGORY_HARASSMENT,
            types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
            types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
            types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
        )
    ]

    # Deterministic router (2026-09-02): shape the question in code
    # before the model sees it. A recognised shape restricts the tool
    # list to what that shape may use and schedules a mandatory
    # prefetch (phase 2). Unrecognised questions keep the full list
    # and the Gemini intent classifier (phase 1).
    from discord_bot import ask_router as _ask_router
    # "how's MY matchup" can be aimed at the asker: the league mapping
    # knows which manager a Discord id is (2026-09-03). Empty for a
    # non-manager, which leaves the lookup league-wide.
    try:
        from report.sleeper_data import manager_for_discord_id as _mgr
        _asker_manager = _mgr(user_id)
    except Exception:
        _mgr = None
        _asker_manager = ""
    # "Weigh in on this" in reply to a member's question hands the bot
    # that question: route on it, and aim the league lookup at its author
    # (2026-10-04, ask_router.deferred_question).
    _route_question = question
    _reply_subject = ""
    _deferred = _ask_router.deferred_question(question, _BOT_USER_ID)
    if _deferred:
        _route_question = _deferred["question"]
        if _mgr is not None:
            _asker_manager = _mgr(_deferred["user_id"])
    elif _mgr is not None and channel_id and "from omniwiz" in question[:200]:
        # A reply under the bot's answer to someone else, not about the
        # replier ("He's cooked", no I/me/my): that answer's manager is the
        # subject (2026-10-26 audit F1: BK's reply under 2Pale's game loaded
        # BK's own league data, and the 11% check then emptied the reply).
        try:
            _own = _ask_router.asker_text(question)
            if not re.search(r"\b(?:i|me|my|mine|i'?m)\b", _own, re.I):
                _parent_txt = _ask_router._parent_text(question)
                _orig = await asyncio.to_thread(db.asker_of_bot_answer, channel_id, _parent_txt)
                if _orig and _orig != user_id and _mgr(_orig):
                    _asker_manager = _mgr(_orig)
                    _reply_subject = _asker_manager
        except Exception as e:
            log.info(f"/ask: reply-subject lookup failed (non-fatal): {e}")
    # "what happened" names nothing: its subject is what the asker was
    # just looking at, in their own last messages (2026-10-02, the
    # Cornell answer to a Seagate/Western Digital question).
    _context_tickers: list[str] = []
    # A reply has its subject in the message replied to; only a bare
    # question borrows the asker's own recent messages.
    if (not _deferred and user_id and "[MESSAGE BEING REPLIED TO" not in question
            and _ask_router.is_subjectless(question)):
        try:
            _recent_own = await asyncio.to_thread(
                db.get_recent_messages_by_author, user_id, channel_id)
            _context_tickers = _ask_router.recent_subject(_recent_own)
        except Exception as e:
            log.info(f"/ask: recent-subject lookup failed (non-fatal): {e}")
        if _context_tickers:
            _route_question = "what happened with " + " and ".join(
                f"${t}" for t in _context_tickers)
    # A reply to the bot: what that answer was about (discord_bot/follow_up.py)
    _reply_turn = None
    if channel_id and "from omniwiz" in question[:200]:
        try:
            _reply_turn = await asyncio.to_thread(
                db.ask_turn_of_answer, channel_id, _ask_router._parent_text(question))
        except Exception as e:
            log.info(f"/ask: reply-turn lookup failed (non-fatal): {e}")
    _ask_route = _ask_router.classify(
        _route_question,
        turn=_reply_turn,
        fantasy_enabled=bool((settings.sleeper_league_id or "").strip()),
        # A question asked in the football channel is a league question
        # unless a stronger shape claims it (2026-09-03, owner).
        channel_name=channel_name or "",
        asker_manager=_asker_manager,
        channel_id=channel_id,
        names_member=_names_a_member(_route_question))
    # A chart asked for outright, or a change to the chart replied to
    # (discord_bot/chart_request.py, 2026-12-30). Decided before the readings
    # below, which plan a stock or league answer.
    try:
        _ch_own = _ask_router.asker_text(question) or question
        _ch_prior, _ch_loose = (_reply_turn or {}).get("chart"), False
        _ch_wanted = _chart_request.wanted(_ch_own) or bool(_ch_prior and _chart_request.changes(_ch_own))
        if _ch_wanted and not _ch_prior and channel_id and _chart_request.points_back(_ch_own):
            _ch_prior = await asyncio.to_thread(db.recent_chart, channel_id)
            _ch_loose = not re.search(r"\bsame\b", _ch_own, re.I)
        if _ch_wanted:
            _ask_route = _ask_router.chart_route(_ask_route)
        _ch_prior, _ch_loose = _ch_prior or None, _ch_loose and bool(_ch_prior)
    except Exception as e:
        log.warning(f"/ask: chart request not read (non-fatal): {e}")
        _ch_prior, _ch_loose = None, False
    # In shadow: one structured reading of the question (domain, tickers,
    # members, the facts asked for), started here and stored on the turn's
    # ledger record at the end. It decides nothing (discord_bot/ask_request.py,
    # 2026-12-08, the first step of reading every question with a model).
    _rq_shadow = None
    if settings.ask_request_shadow:
        try:
            from discord_bot import ask_request as _ask_request
            from discord_bot.ask_router import in_fantasy_channel as _rq_fb
            _rq_shadow = asyncio.create_task(_ask_request.read(
                _route_question, channel_name or "",
                football_channel=_rq_fb(channel_name or "", channel_id),
                members=_member_names_in(_route_question),
                # what the replied-to answer was about: its stored record,
                # else the symbols written in it
                about=((_reply_turn or {}).get("tickers")
                       or _ask_router.reply_parent_tickers(_route_question)),
                safety_settings=safety_settings))
        except Exception as e:
            log.info(f"/ask: request reading not started (non-fatal): {e}")
    # In the football channel the structured reading names the league fact
    # asked for, and code builds that fact's data plan and picks the lines
    # it posts (ask_router.apply_league_reading, 2026-12-08: the first
    # domain where the reading chooses the plan). The patterns' route
    # stands when the reading names no league fact, fails, or takes longer
    # than 2.5 s. The task is shielded: the reading is still recorded.
    if (_rq_shadow is not None and settings.ask_league_plan_enabled
            and _ask_router.league_reading_wanted(
                _ask_route, fantasy_enabled=bool((settings.sleeper_league_id or "").strip()),
                channel_name=channel_name or "", channel_id=channel_id)):
        try:
            _lg_reading = await asyncio.wait_for(asyncio.shield(_rq_shadow), 2.5)
            _lg_route = _ask_router.apply_league_reading(
                _ask_route, _route_question, _lg_reading, asker_manager=_asker_manager)
            if _lg_route is not _ask_route:
                log.info(f"/ask: league plan from the reading {_lg_route.asked} "
                         f"({_lg_route.reason}), the patterns had {_ask_route.shape} "
                         f"({_ask_route.reason or 'nothing recognised'})")
                _ask_route = _lg_route
        except Exception as e:
            log.info(f"/ask: league reading not used (non-fatal, the patterns' route stands): {e!r}")
    # A ticker the patterns took from a bare word or from the message replied
    # to, or a reply they called a reaction: the structured reading confirms
    # it first (ask_router.apply_ticker_veto, 2026-12-19: "since its OPEX"
    # was answered about a fund and "the PSA X5.7" about Public Storage while
    # the reading named no ticker, and "check this please" under a claim got
    # the price only). Before the stock plan, which then plans a reaction the
    # reading calls a question about the stock. A failed or slow reading
    # leaves the patterns' route.
    if (_rq_shadow is not None and settings.ask_ticker_veto_enabled
            and _ask_router.ticker_veto_wanted(_ask_route, _route_question)):
        try:
            _vt_reading = await asyncio.wait_for(asyncio.shield(_rq_shadow), 2.5)
            _vt_route = _ask_router.apply_ticker_veto(_ask_route, _route_question, _vt_reading)
            if _vt_route is not _ask_route:
                log.info(f"/ask: the reading replaced {_ask_route.shape} on {_ask_route.tickers[:2]} "
                         f"({_ask_route.reason}) with {_vt_route.shape} ({_vt_route.reason or 'nothing recognised'})")
                _ask_route = _vt_route
        except Exception as e:
            log.info(f"/ask: ticker reading not used (non-fatal, the patterns' route stands): {e!r}")
    # A question that names a stock and matched no pattern: the structured
    # reading names the fact asked for, and code picks the plan
    # (ask_router.apply_stock_reading, 2026-12-09: of 73 logged stock
    # requests answered with the rundown, 14 asked for a view). A view, a
    # reading that is no request about the stock, a failed or slow call:
    # the route stands and the reader below reads it as before.
    if (_rq_shadow is not None and settings.ask_stock_plan_enabled
            and _ask_router.stock_reading_wanted(_ask_route)):
        try:
            _st_reading = await asyncio.wait_for(asyncio.shield(_rq_shadow), 2.5)
            _st_route = _ask_router.apply_stock_reading(_ask_route, _route_question, _st_reading)
            if _st_route is not _ask_route:
                log.info(f"/ask: stock plan from the reading {_st_route.asked} "
                         f"({_st_route.shape}: {_st_route.reason}), the patterns had the fallback view")
                _ask_route = _st_route
        except Exception as e:
            log.info(f"/ask: stock reading not used (non-fatal, the fallback view stands): {e!r}")
    # A question about a print the system posted today: the index quotes
    # are fetched so the market's reaction is the feed's, posted by code
    # (2026-12-10, ask_router.with_reaction_quotes)
    if _ask_route.shape == _ask_router.ECON_CALENDAR:
        try:
            from discord_bot.dated_facts import reaction_due as _reaction_due
            if _reaction_due(_ask_router.asker_text(_route_question) or _route_question, _route_question):
                _ask_route = _ask_router.with_reaction_quotes(_ask_route)
        except Exception as e:
            log.info(f"/ask: print reaction quotes not added (non-fatal): {e!r}")
    # Where the patterns placed nothing, or fell back to a view on the stock
    # because a ticker was named, a model reads the question: what kind it is
    # and which tickers it names. Code checks that reading and builds the
    # same data plan the router builds (discord_bot/ask_reader.py,
    # 2026-11-22). For a catch-all question the flag classifier that phase 1
    # would run anyway runs beside it, so the reading adds no wait. Any
    # failure leaves the router's route as it was.
    if settings.ask_reader_enabled and _ask_router.reading_wanted(_ask_route):
        _flags_task = None
        try:
            from discord_bot import ask_reader as _ask_reader
            _rd_task = asyncio.create_task(
                _ask_reader.read(_route_question, channel_name or "", safety_settings))
            if client is not None and not _ask_route.deterministic:
                _flags_task = asyncio.create_task(_classify_ask_needs_web(
                    client, settings.ask_gemini_model or settings.gemini_model,
                    safety_settings, question))
            _reading = await _rd_task
            _read_route = _ask_router.apply_reading(
                _ask_route, _route_question, _reading,
                names_member=_names_a_member(_route_question))
            if _read_route is not _ask_route:
                log.info(f"/ask: reader {(_reading or {}).get('kind')} "
                         f"{(_reading or {}).get('tickers')} replaced the router's "
                         f"{_ask_route.shape} ({_ask_route.reason or 'nothing recognised'})")
                _ask_route = _read_route
            if _flags_task is not None:
                if _ask_route.deterministic:
                    _flags_task.cancel()
                else:
                    _ask_route.flags = await _flags_task
        except Exception as e:
            log.warning(f"/ask: reader step failed (non-fatal, the router's route stands): {e}")
            if _flags_task is not None:
                _flags_task.cancel()
    # A question about a reported event or deal on a stock ("when was this
    # announced" under a member's post, "what price was the stock sold"):
    # the turn carries the stock's data, the model does not search with a
    # payload in the turn, and the news search is for the stock's week. So
    # code searches for the event itself and posts what it finds
    # (ask_router.apply_event_reading, discord_bot/event_search.py,
    # 2026-12-12). After the reader, which may have made the turn a stock
    # turn. A reading that asks something else, a failed or slow call: the
    # route stands.
    if (_rq_shadow is not None and settings.ask_event_plan_enabled
            and _ask_router.event_reading_wanted(_ask_route, _reply_turn)):
        try:
            _ev_reading = await asyncio.wait_for(asyncio.shield(_rq_shadow), 2.5)
        except Exception as e:
            # a complaint under an answer about an event needs no reading
            _ev_reading = None
            log.info(f"/ask: event reading did not come back (non-fatal): {e!r}")
        try:
            _ev_route = _ask_router.apply_event_reading(
                _ask_route, _route_question, _ev_reading, turn=_reply_turn)
            if _ev_route is not _ask_route:
                log.info(f"/ask: event plan from the reading {_ev_route.asked} "
                         f"({_ev_route.reason}), the route was {_ask_route.shape} "
                         f"({_ask_route.reason or 'nothing recognised'})")
                _ask_route = _ev_route
        except Exception as e:
            log.info(f"/ask: event plan not used (non-fatal, the route stands): {e!r}")
    # on the route the turn ends up with: the reader above may have replaced it
    if _ask_route.shape != _ask_router.CHART and _is_analysis_request(question):
        _ask_route.chart = "analysis"
    # a reply under a chart that is not plainly a change to it: the model has
    # the chart's data and the tool, and draws only if the message asks
    if not _ask_route.chart and _ch_prior:
        _ask_route.chart = "earlier"
    _ask_route.chart_prior, _ask_route.chart_loose = _ch_prior, _ch_loose
    if _rq_shadow is not None:
        _ask_route.request_task = _rq_shadow
    # Replying "thoughts?" to your OWN earlier message hands over nothing:
    # it is still your question, and the handed-over note made the bot talk
    # about the asker in the third person (2026-10-06, 2Pale).
    if _deferred:
        _ask_route.deferred_question = _deferred["question"]
    if _deferred and not (user_id and int(_deferred["user_id"]) == int(user_id)):
        _ask_route.deferred_author = _deferred["author"]
        _ask_route.reason = f"deferred to {_deferred['author']}'s question: {_ask_route.reason}"
    if _reply_subject and _ask_route.shape == "fantasy":
        # answer about the manager whose game the replied-to answer covered
        _ask_route.deferred_author = _reply_subject
        _ask_route.reason = f"reply about {_reply_subject}'s game: {_ask_route.reason}"
    if _context_tickers:
        _ask_route.context_tickers = _context_tickers
        _ask_route.reason = (f"subject from the asker's last messages "
                             f"({', '.join(_context_tickers)}): {_ask_route.reason}")
    log.info(f"/ask: route shape={_ask_route.shape} tickers={_ask_route.tickers[:4]} "
             f"prefetch={[t for t, _ in _ask_route.prefetch]} ({_ask_route.reason}) "
             f"channel={channel_name or '?'}")
    _tools_all = [
            types.Tool(google_search=types.GoogleSearch()),
            # Native code execution (2026-07-29): Google runs the
            # Python in THEIR sandbox — member-commanded code never
            # touches Railway. The model uses it for analytical
            # questions (payoff math, monte carlo, IV, stats) and
            # renders charts. Verified coexisting with the function
            # tools on 3.5-flash-lite. Raw stdout is never posted —
            # the model's composed text answer flows through the
            # existing disclosure/fidelity guards; only rendered
            # chart images are surfaced.
            types.Tool(code_execution=types.ToolCodeExecution()),
            _build_chat_search_tool(),
            _build_user_profile_tool(),
            _build_trade_log_tool(),
            _build_market_price_tool(),
            _build_options_chain_tool(),
            _build_economic_calendar_tool(),
            _build_earnings_date_tool(),
            _build_earnings_slate_tool(),
            _build_query_data_tool(),
            _build_price_history_tool(),
            _build_room_positions_tool(),
            _build_research_tool(),
            _build_snapshot_tool(),
            _build_treasury_auctions_tool(),
            _build_chart_tool(),
            # Sleeper fantasy tool only exists when a league is
            # configured — an unregistered tool costs no schema
            # tokens and can't be miscalled.
            *([_build_fantasy_league_tool()]
              if (settings.sleeper_league_id or "").strip() else []),
    ]
    config = types.GenerateContentConfig(
        system_instruction=_build_runtime_system_instruction(),
        tools=_ask_router.filter_tools(_ask_route, _tools_all),
        tool_config=types.ToolConfig(
            include_server_side_tool_invocations=True,
        ),
        safety_settings=safety_settings,
        # max_output_tokens = 5000 (bumped 2026-05-28 from 4000).
        # Thinking budget bumped to 2000 — Type 1 answers with
        # search grounding can use more reasoning when working
        # through caller-trade context + WHO'S TALKING + the
        # recent-chat block. The 200-word soft cap in the prompt
        # still binds the visible answer; the larger total budget
        # exists to prevent cliff-truncation, not to encourage
        # longer responses.
        max_output_tokens=5000,
        temperature=0.3,
        thinking_config=types.ThinkingConfig(thinking_budget=2000),
    )
    # Compose the final user message:
    #   1. WHO'S TALKING — profiles for users active in this chat
    #   2. Analyst trade log (Abe's recent trades)
    #   3. Fetched URL contents (user-shared sources)
    #   4. Recent channel chat context
    #   5. Separator + actual question
    # Skip any section that's empty.
    profiles_block = ""
    try:
        if profile_user_ids:
            profiles_block = await asyncio.to_thread(
                db.format_user_profiles_for_context, profile_user_ids)
    except Exception as e:
        log.warning(f"User-profile fetch failed (non-fatal): {e}")

    # Members the question names by what the room calls them ("kyle"),
    # who have no dossier here: their documented record only (2026-09-24,
    # see db.format_named_member_records). Scoped to the asker's own
    # words and the message being replied to, never the quoted chat
    # history, which names half the room.
    try:
        _named = await asyncio.to_thread(
            db.members_named_in_text, _named_scope(question))
        _named = {u: s for u, s in _named.items()
                  if u not in set(profile_user_ids or ())}
        _named = dict(list(_named.items())[:_NAMED_RECORDS_MAX])
        if _named:
            _records = await asyncio.to_thread(
                db.format_named_member_records, _named)
            if _records:
                profiles_block = (profiles_block + "\n\n" + _records
                                  if profiles_block else _records)
    except Exception as e:
        log.warning(f"Named-member records failed (non-fatal): {e}")

    # Analyst trade context is no longer auto-injected (was: a
    # multi-caller block from format_analyst_trades_for_context for
    # each configured caller). The model now fetches it on demand
    # via the lookup_trade_log tool when a question references
    # trades. Save ~8-12 KB of prompt per call on questions that
    # don't touch caller trades (most of them).

    # Cross-window anti-recycling block. The 50-msg / 24h chat_context
    # window scrolls past the bot's prior /ask answers to this asker in
    # under 30 min on active channels (stonks-yapping etc.) — so the
    # anti-recycling rule that scans [YOU said earlier]: lines has
    # nothing to act on and recurring hooks like "LARPing as a quant"
    # get reused. This block pulls the last few /ask answers given to
    # this asker in this channel directly from ask_bot_answers
    # (count-bounded, no recency cap) and tags them with the same
    # [YOU said earlier]: prefix so the existing rule covers them.
    cross_window_block = ""
    # Raw prior-answer texts, kept for the code-level roast-recycle
    # guard (the prompt block below is advisory; the guard is not).
    _prior_bot_answer_texts: list[str] = []
    if user_id and channel_id:
        try:
            prior_answers = await asyncio.to_thread(
                db.get_recent_bot_answers_to_asker,
                asker_user_id=user_id,
                channel_id=channel_id,
                limit=5,
            )
            _prior_bot_answer_texts = [
                (row.get("answer") or "") for row in (prior_answers or [])
            ]
            # What the ROOM has just been told, not only this asker
            # (2026-09-18: three members asked the same question in two
            # minutes and each got the same cached line, because each
            # was a first ask for that asker).
            try:
                _room_answers = await asyncio.to_thread(
                    db.get_recent_bot_answers_in_channel,
                    channel_id=channel_id, limit=6,
                )
                # and this asker in every channel (2026-10-26 audit A22)
                _anywhere = await asyncio.to_thread(
                    db.get_recent_bot_answers_to_asker,
                    asker_user_id=user_id, channel_id=None, limit=5,
                )
                for _row in (_room_answers or []) + (_anywhere or []):
                    _t = (_row.get("answer") or "")
                    if _t and _t not in _prior_bot_answer_texts:
                        _prior_bot_answer_texts.append(_t)
            except Exception as _re_e:
                log.warning(
                    f"/ask: channel answer history unavailable "
                    f"(non-fatal): {_re_e}")
            if prior_answers:
                lines = [
                    "[YOUR RECENT /ASK ANSWERS TO THIS ASKER — "
                    "cross-window anti-recycling guard. These are your "
                    "OWN prior answers; do not reuse the same hooks, "
                    "anecdote pulls, voice opener, or framing twice "
                    "in a row. Pull from a different angle of the "
                    "asker's profile instead.]"
                ]
                for row in prior_answers:
                    q_snip = (row.get("question") or "").strip().replace(
                        "\n", " "
                    )[:120]
                    a_snip = (row.get("answer") or "").strip().replace(
                        "\n", " "
                    )[:600]
                    if q_snip:
                        lines.append(
                            f"[YOU said earlier to this asker, "
                            f"re: {q_snip!r}]: {a_snip}"
                        )
                    else:
                        lines.append(
                            f"[YOU said earlier to this asker]: {a_snip}"
                        )
                cross_window_block = "\n".join(lines)
            # What the room was already told about this subject, any
            # asker or channel, last 7 days (2026-10-06: Anduril exposure
            # listed without KRKNF, named by the bot the day before).
            _terms = _ask_router.subject_terms(question)
            _seen = {(r.get("answer") or "") for r in (prior_answers or [])}
            _subject_rows = [
                r for r in (await asyncio.to_thread(db.bot_answers_mentioning, _terms) if _terms else [])
                if (r.get("answer") or "") not in _seen]
            if _subject_rows:
                sub = ["[WHAT YOU ALREADY TOLD THE ROOM about " + ", ".join(_terms)
                       + " — stay consistent with it, and include what it named when it "
                       "answers this question too, unless it was wrong]"]
                for r in _subject_rows:
                    sub.append(f"[{(r.get('answered_at') or '')[:10]}, re: "
                               f"{(r.get('question') or '').strip()[-120:]!r}]: "
                               f"{(r.get('answer') or '').strip().replace(chr(10), ' ')[:600]}")
                cross_window_block = (cross_window_block + "\n" if cross_window_block else "") + "\n".join(sub)
        except Exception as e:
            log.info(
                f"Cross-window bot-answers fetch failed (non-fatal): {e}"
            )
    return (_prior_bot_answer_texts, config, cross_window_block, profiles_block, safety_settings, types, _ask_route)


async def _ask_01_build_prompt(
    _ask_route,
    asker_display_name,
    asker_username,
    chat_context,
    client,
    config,
    cross_window_block,
    fetched_urls,
    images,
    profile_user_ids,
    profiles_block,
    question,
    safety_settings,
    types,
    user_id
):
    """Phase 1 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.
    None-initialised outputs are assigned only on some paths and
    were never read on the others.
    """
    _analysis_extra = None
    _ask_meta = None
    _ask_tool_log = None
    _asker_protected = None
    _prompt_extra = None
    _route_is_factual = None
    ask_model = None
    contents = None
    initial_parts = None
    needs_web = None
    profiles_for_prompt = None
    separator = None
    user_content = None

    # PROFILE DEPTH decided here, before the send — see the block
    # comment above _lean_profiles_for_prompt. `profiles_block` stays
    # the FULL material because the answer-time guards (clapback
    # fidelity, roast-recycle, pnl-monotone) check the answer against
    # everything we know, not against what we chose to send.
    # `profiles_for_prompt` is the only thing that reaches Gemini,
    # on the first send and on every ladder rebuild.
    _needs_person, _depth_reason = _question_needs_person_material(
        question, profiles_block,
    )
    if profiles_block and not _needs_person:
        profiles_for_prompt = _lean_profiles_for_prompt(profiles_block)
        log.info(
            f"/ask: profile depth LEAN ({_depth_reason}) — dropped "
            f"{len(profiles_block) - len(profiles_for_prompt)} chars "
            f"of voice/racism material the question doesn't need"
        )
    else:
        profiles_for_prompt = profiles_block

    sections: list[str] = []
    if profiles_for_prompt:
        sections.append(profiles_for_prompt)
    if fetched_urls:
        sections.append(fetched_urls)
    if cross_window_block:
        sections.append(cross_window_block)
    if chat_context:
        sections.append(chat_context)
    # Explicit asker identification. The bot pulled WHO'S TALKING
    # profiles for everyone active in chat — without naming the
    # asker on the separator, the model has to guess from scrollback
    # who's asking, and sometimes addresses the wrong person.
    if asker_display_name or asker_username:
        who = asker_display_name or asker_username
        if asker_username and asker_display_name and \
                asker_display_name.lower() != asker_username.lower():
            who = f"{asker_display_name} ({asker_username})"
        separator = f"--- {who} is asking: ---"
    else:
        separator = "--- The user is now asking: ---"
    sections.append(f"{separator}\n{question}")
    user_content = "\n\n".join(sections)

    # Build the initial user turn as a structured Content object so
    # we can append follow-up turns during the tool-calling loop.
    # Images go first as Parts so the model sees them before the
    # text question.
    initial_parts: list = []
    if images:
        for img_bytes, mime in images:
            initial_parts.extend(_attachment_parts(img_bytes, mime))
    initial_parts.append(types.Part.from_text(text=user_content))
    contents: list = [types.Content(role="user", parts=initial_parts)]

    ask_model = settings.ask_gemini_model or settings.gemini_model

    # Intent router (structural grounding). Decide up front whether
    # this question needs the open web. If it does, swap the
    # multi-tool config for a SEARCH-ONLY one so Google Search is the
    # model's only move and the answer is grounded BY CONSTRUCTION —
    # no post-hoc keyword detection, no discretionary skip. Banter /
    # self-data questions keep the full tool set. The post-hoc
    # grounding backstop stays only as a thin net for router
    # misclassification (it should now rarely fire).
    if _ask_route.deterministic:
        # Router decided; no classifier call (2026-09-02).
        needs_web, _route_is_factual = _ask_route.needs_web, _ask_route.is_factual
        log.info(f"/ask: router shape {_ask_route.shape} -> "
                 f"{'WEB' if needs_web else 'LOCAL'}/{'FACT' if _route_is_factual else 'BANTER'}")
    elif _ask_route.flags is not None:
        # phase 0 ran the classifier beside the reader
        needs_web, _route_is_factual = _ask_route.flags
    else:
        needs_web, _route_is_factual = await _classify_ask_needs_web(
            client, ask_model, safety_settings, _ask_route.reask or question
        )
        # a complaint about a factual answer gets the factual register
        _route_is_factual = _route_is_factual or _ask_route.is_factual
    # Deterministic WEB override for quote/lyric completions
    # (2026-07-12): "finish the song lyrics: ..." routed LOCAL and
    # the model invented a bar ("whole team winnin'" — the real line
    # is elsewhere in the track it demonstrably knew). Completing a
    # verbatim text is a lookup, not a memory exercise; the router's
    # WEB rubric never named the shape, so name it in code.
    if _QUOTE_COMPLETION_RE.search(question or "") and not needs_web:
        needs_web = True
        _route_is_factual = True
        log.info(
            "/ask: quote/lyric-completion shape — forcing WEB route"
        )
    # (2026-07-16: the earnings-date LOCAL override was removed —
    # with unified tooling, lookup_earnings_date is reachable on
    # every route, which was the whole point of the override.)
    # QC metadata accumulated through the whole answer path and
    # stamped into the ask-log entry — makes route/grounding/guard
    # decisions auditable instead of forensic (Railway logs rotate
    # away in ~1h; the ask-log is the durable record).
    # Every tool this turn actually called, in order. The response
    # validator takes it alongside the answer: a plumbing word is
    # judged differently when the turn genuinely used a data tool.
    _ask_tool_log: list[str] = []
    _ask_meta: dict = {
        "route": "WEB" if needs_web else "LOCAL",
        "kind": "FACT" if _route_is_factual else "BANTER",
        "guards": [],
        # Which profile shape actually went to Gemini, and why. The
        # filter-block post-mortems before 2026-08-10 all had to
        # reconstruct this from the logged prompt text.
        "profile_depth": (
            f"{'full' if _needs_person else 'lean'}:{_depth_reason}"
        ),
        # Image count matters for QC: 0 means any "your screenshot
        # shows X" in the answer is a phantom read (2026-07-10).
        "images": len(images or []),
    }
    # UNIFIED TOOLING (2026-07-16 structural fix). The WEB route used
    # to swap in a SEARCH-ONLY config — which amputated the bot's own
    # financial-data tools. Repeated damage: earnings-date questions
    # couldn't reach lookup_earnings_date (kloh, 07-15), $ALP price/
    # filing questions couldn't reach lookup_market_price, and the
    # resulting ungrounded answers shipped stacked with "couldn't
    # verify" hedges for data that was one tool call away. Search-only
    # never delivered its promise anyway — grounding stayed
    # discretionary and the model skipped it regardless (07-08
    # diagnosis). Now EVERY ask gets the full config (google_search +
    # all data tools, mixed mode); the router's verdict survives as
    # (a) the FACT/BANTER register signal and (b) `needs_web` feeding
    # the grounding backstop's scrutiny — enforcement moved fully to
    # the backstop ladder, where it actually works.
    _fact_extra = _ASK_FACT_DIRECTIVE if _route_is_factual else ""
    # Analysis directive is route-independent — "analyze the trader
    # log" is LOCAL/BANTER but still needs the run-code push.
    _analysis_extra = (
        _ASK_ANALYSIS_DIRECTIVE if _is_analysis_request(question) else ""
    )
    if _ask_route.chart == "asked":
        # its own directive, and the same exemptions from the roast checks
        _analysis_extra = _chart_tool.DIRECTIVE
        _ask_meta["guards"].append("chart-request")
    elif _analysis_extra:
        _ask_meta["guards"].append("analysis-directive")
    log.info(
        f"/ask: intent-router → "
        f"{'WEB' if needs_web else 'LOCAL'}/"
        f"{'FACT' if _route_is_factual else 'BANTER'} "
        f"{'ANALYSIS ' if _analysis_extra else ''}"
        f"(unified multi-tool pass) q={question[:80]!r}"
    )
    # Protected-members directive (2026-08-05 user request): never
    # insult / clap back / sarcasm; defend and praise with grounded
    # material. Rides _prompt_extra so every directive-preserving
    # retry carries it.
    try:
        _prot_all = (settings.protected_user_id_set
                     | await asyncio.to_thread(db.get_promoted_protected_ids))
    except Exception:
        _prot_all = settings.protected_user_id_set
    _prot_in_scope = _protected_in_scope(
        user_id, question, profile_user_ids, _prot_all,
    )
    _protected_extra = _build_protected_directive(
        _prot_in_scope, user_id, asker_display_name,
    )
    _asker_protected = int(user_id) in _prot_in_scope
    if _protected_extra:
        _ask_meta["guards"].append("protected-member")
    # The tone dial, decided in code (2026-09-04). The prompt has said
    # since 08-20 that the dial rests at zero and only what the asker
    # brought THIS exchange raises it; on 09-04 "Gg Abe", "Puts pls."
    # and a straddle boast each drew a full clapback built from profile
    # history. The rule was there and was not applied, so the LEVEL is
    # computed here and handed over. Intensity only: this never decides
    # whether to reply.
    from discord_bot.tone_dial import directive as _dial_directive
    try:
        _dial_level, _dial_extra = _dial_directive(question)
        _ask_meta["tone_dial"] = _dial_level
    except Exception as _de:
        log.warning(f"/ask: tone dial failed (non-fatal): {_de}")
        _dial_level, _dial_extra = None, ""
    # The jokes page (discord_bot/jokes_guide.py, 2026-12-30), last so it
    # stands over the dial. The reading was started in phase 0.
    _jokes_extra = ""
    _jk_task = getattr(_ask_route, "request_task", None)
    if settings.ask_jokes_guide_enabled and _jk_task is not None and not _route_is_factual:
        try:
            from discord_bot import ask_router as _jk_router, jokes_guide as _jokes_guide
            _jk_reading = await asyncio.wait_for(asyncio.shield(_jk_task), 2.5)
            if _jokes_guide.applies(
                    _jk_router.asker_text(question), _jk_reading,
                    factual=_route_is_factual, shape=_ask_route.shape,
                    prefetch=_ask_route.prefetch, analysis=bool(_analysis_extra),
                    protected=bool(_protected_extra),
                    handed_over=bool(_ask_route.deferred_question)):
                _jokes_extra = _jokes_guide.GUIDE
                _ask_meta["guards"].append("jokes-guide")
        except Exception as e:
            log.info(f"/ask: jokes page not used (non-fatal): {e!r}")
    _prompt_extra = _fact_extra + _analysis_extra + _protected_extra + _dial_extra + _jokes_extra
    if _prompt_extra:
        # The config was built before the router ran — patch the
        # directive(s) in rather than rebuilding the tools.
        config.system_instruction = (
            _build_runtime_system_instruction(_prompt_extra)
        )
    return (_analysis_extra, _ask_meta, _ask_tool_log, _asker_protected, _prompt_extra, _route_is_factual, ask_model, contents, initial_parts, needs_web, profiles_for_prompt, separator, user_content)


def _evidence_context(user_content) -> str:
    """The part of the prompt that can source a figure: the chat context,
    the bot's prior answers and the question. The WHO'S TALKING dossiers
    that open the prompt are excluded: their message counts, scores and
    trade receipts made a Kalshi "54%" look sourced on 2026-09-03."""
    uc = user_content or ""
    for marker in ("[YOUR RECENT /ASK ANSWERS", "Recent channel chat (oldest"):
        i = uc.find(marker)
        if i >= 0:
            return uc[i:]
    # No context markers: nothing but the dossier block and the question,
    # and the question is added separately.
    return "" if uc.startswith("WHO'S TALKING") else uc


def _ask_evidence_text(contents, response, question, user_content,
                       chat: bool = True) -> str:
    """Everything the turn saw or produced with a tool, as one string,
    for the figure-provenance check: injected blocks and function
    responses in `contents`, code-execution output in the final
    response, the question, and the chat context and prior answers in
    user_content. `chat=False` leaves out the chat context and prior
    answers, for a check that wants the turn's own data only.
    Module-level and total so a test can run it on real Part objects; a
    part it cannot read contributes nothing."""
    chunks: list[str] = [question or "", _evidence_context(user_content) if chat else ""]
    for c in contents or []:
        # Model turns are the model's own words, not evidence; only their
        # sandbox output counts. The prompt turn is admitted through
        # _evidence_context above, not in full, or the WHO'S TALKING
        # dossier numbers it excludes would come straight back in
        # (2026-09-09).
        _is_model = getattr(c, "role", None) == "model"
        for p in getattr(c, "parts", None) or []:
            t = getattr(p, "text", None)
            if t and not _is_model and str(t) != (user_content or ""):
                chunks.append(str(t))
            fr = getattr(p, "function_response", None)
            if fr is not None:
                try:
                    chunks.append(str(getattr(fr, "response", "") or ""))
                except Exception:
                    pass
            # Sandbox output from an earlier round lives in the model
            # turn appended to contents, not in the final response.
            cer = getattr(p, "code_execution_result", None)
            if cer is not None and getattr(cer, "output", None):
                chunks.append(str(cer.output))
    try:
        for cand in getattr(response, "candidates", None) or []:
            for p in getattr(getattr(cand, "content", None), "parts", None) or []:
                cer = getattr(p, "code_execution_result", None)
                if cer is not None and getattr(cer, "output", None):
                    chunks.append(str(cer.output))
    except Exception:
        pass
    return "\n".join(chunks)


def _ask_prefetch_plan(route, executors):
    """Split the router's prefetch list into (runnable, missing_tools).

    Module-level and dependency-free so a test can run it: this logic
    lived inline in phase 2 and used set() to find the missing tools,
    which raises `TypeError: unhashable type: 'dict'` because a prefetch
    entry is (tool, args) with args a dict. Every routed question — every
    price, slate, econ and league ask — answered "Something broke on my
    end" for a day before anyone traced it (2026-09-03). Never put
    prefetch entries in a set or dict key.
    """
    plan = [(t, a) for t, a in route.prefetch if t in executors]
    missing = [t for t, _ in route.prefetch if t not in executors]
    return plan, missing


# Writes an answer does not wait for. The set keeps each task referenced
# until it is done: the event loop holds only a weak reference.
_BACKGROUND_WRITES: set = set()


async def _record_report_consensus(row: dict) -> None:
    """Store the coming report's consensus (report/report_consensus.py)
    off the answer's path. A failure costs one record, which the daily job
    or the next question about the stock makes again."""
    try:
        await asyncio.to_thread(db.upsert_report_consensus, **row)
    except Exception as e:
        log.warning(f"/ask: report consensus record failed (non-fatal): {e}")


async def _ask_02_call_model_with_tools(
    _ask_route,
    _ask_meta,
    _ask_tool_log,
    _prompt_extra,
    ask_model,
    asker_display_name,
    asker_username,
    chat_context,
    client,
    config,
    contents,
    initial_parts,
    needs_web,
    out_meta,
    profiles_block,
    question,
    safety_settings,
    types,
    user_content
):
    """Phase 2 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.
    None-initialised outputs are assigned only on some paths and
    were never read on the others.
    """
    _ask_actual_total = None
    _ask_est_total = None
    _ask_tool_trace = None
    _round_gm_chunks = None
    get_budget = None
    grounding_metadata = None
    response = None
    um = None

    # Pre-flight identity + dispute notes (2026-07-17 Morgan
    # incident) — mechanical detections appended to the user turn so
    # the model gets a targeted, binding directive for exactly the
    # failure shape in play. The name check is LOCAL-gated (public
    # figures in WEB lookups would false-trigger it).
    _preflight_notes = ""
    if not needs_web:
        try:
            _known_surface = " ".join(filter(None, [
                profiles_block or "", chat_context or "",
                asker_display_name or "", asker_username or "",
            ]))
            _unknowns = _unknown_member_names(question, _known_surface)
            if _unknowns:
                _preflight_notes += _name_check_note(_unknowns)
                _ask_meta["guards"].append(
                    "name-check:" + ",".join(_unknowns)
                )
                log.info(
                    f"/ask: unknown person name(s) in question "
                    f"({_unknowns}) — NAME CHECK note appended"
                )
        except Exception as e:
            log.warning(f"/ask: name-check failed (non-fatal): {e}")
    if _is_disputing_reply(question):
        _preflight_notes += _DISPUTE_NOTE
        _ask_meta["guards"].append("dispute-check")
        log.info("/ask: reply disputes a prior bot claim — "
                 "DISPUTE CHECK note appended")
    if _preflight_notes:
        initial_parts[-1] = types.Part.from_text(
            text=user_content + _preflight_notes
        )
        contents[0] = types.Content(role="user", parts=initial_parts)
    # Whether the asker attached a picture. Phase 2 never receives the
    # `images` list, and the image parts are already in initial_parts,
    # so read it from there rather than widening the interface. Only the
    # fantasy prefetch cares (ask_router.inject_text).
    _has_attached_image = any(
        getattr(_p, "inline_data", None) is not None
        for _p in (initial_parts or [])
    )

    # Token-budget reservation BEFORE the call. /ask assembles
    # a large prompt (WHO'S TALKING + analyst log + recent chat +
    # question) that can hit 50k chars (~13k tokens). With the
    # tool-call loop, total per-question spend can hit 50k+ tokens
    # on a thrashing question. Reserve conservatively for the full
    # loop budget; record actual after.
    # a channel the bot never stores is answered in code (2026-10-26 audit A15)
    from discord_bot import channel_refs as _cr
    from discord_bot.ask_router import asker_text as _cr_asker
    _unread = _cr.unread_channels(_cr_asker(question))
    if _unread and not _cr.asks_more(_cr_asker(question)):
        if out_meta is not None:
            out_meta.setdefault("guards", []).append("unread-channel")
        return _AskEarly(discord.Embed(description=_cr.note(_unread), color=0xE67E22))
    if _unread:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(
            text=_cr.context_note(_unread))]))
        if out_meta is not None:
            out_meta.setdefault("guards", []).append("unread-channel:note")

    from ai_analysis.token_budget import get_budget, BudgetExceeded
    # Heuristic: input ~user_content chars / 4 + per-round 5000
    # output cap, scaled by max rounds.
    _ask_est_per_round = (
        len(user_content) // 4 + 5000 + 500
    )
    _ask_est_total = _ask_est_per_round * (_CHAT_SEARCH_MAX_ROUNDS + 1)
    try:
        # /ask's own pool: PDF analysis can no longer lock the room out
        # (2026-10-27, ai_analysis/token_budget.py POOLS)
        get_budget("ask").reserve_or_raise(
            estimated_tokens=_ask_est_total,
            caller=f"ask:{(question or '')[:60]}",
        )
    except BudgetExceeded as e:
        log.warning(f"/ask blocked by token budget: {e}")
        return _AskEarly(discord.Embed(
            description=(
                "→ Daily token budget reached — try again after "
                "UTC midnight, or ask a quicker question."
            ),
            color=0xE67E22,
        ))

    # Tool-calling loop. On each round we call Gemini; if the
    # response has function_call parts, we execute them and feed
    # the results back. Loop exits when the model returns a
    # text-only response (the final answer) or we hit the
    # iteration cap.
    response = None
    _ask_actual_total = 0
    # Tool trace accumulated across rounds — appended to the ask-log
    # so QC (human + automated grader) can see which tools ran and
    # what they returned. Without it, tool-grounded answers look
    # fabricated to the grader.
    _ask_tool_trace: list[dict] = []
    # Initialized HERE, not at first assignment (2026-08-28 outage:
    # the class-10 ctx read at the validator ladder referenced this
    # before the post-loop assignment at the bottom of the function,
    # and the read short-circuits behind `bool(_round_gm_chunks) or`
    # — so it crashed ONLY on turns with zero grounding chunks,
    # which is why the suite, the import smoke, and every grounded
    # live turn missed it while every ungrounded /ask died with
    # UnboundLocalError for ~14 hours).
    grounding_metadata = None
    # Grounding evidence accumulated across rounds (2026-07-16 fix).
    # In the unified mixed-tool config the model often searches FIRST
    # and then calls a function tool; the search's grounding_metadata
    # rides on that EARLIER round's response. Reading gm only off the
    # final text response threw the receipt away — a correct, freshly
    # searched TSM-earnings answer stamped 'ungrounded' and shipped
    # wearing a "couldn't verify" hedge. Collect every round's chunks.
    # Deterministic prefetch (2026-09-02, generalising the 2026-09-01
    # earnings-slate prefetch). For a recognised factual shape the
    # router's tool is called by US before the first model call and the
    # result is injected as the authoritative block. Code, not prompt
    # text (CLAUDE.md /ask policy, rule 1). The trace entries let the
    # grounding nets count these as sources.
    from discord_bot import ask_router as _ask_router
    from discord_bot import room_rank as _room_rank
    from discord_bot.chat_recap import _execute_chat_recap
    from discord_bot.event_returns import _execute_event_returns
    from discord_bot.price_stats import _execute_price_stats
    from discord_bot.asked_fact import _execute_asked_fact
    from discord_bot.event_search import _execute_event_search
    from discord_bot.room_lines import _execute_room_said
    _prefetch_exec = {
        _ask_router.T_SLATE: _execute_earnings_slate,
        _ask_router.T_EDATE: _execute_earnings_date_prefetch,
        _ask_router.T_PRICE: _execute_market_price,
        _ask_router.T_CHAIN: _execute_options_chain,
        _ask_router.T_ECON: _execute_economic_calendar,
        _ask_router.T_HISTORY: _execute_price_history,
        _ask_router.T_FANTASY: _execute_fantasy_league,
        _ask_router.T_ROOM: _execute_room_positions,
        _ask_router.T_RESEARCH: _execute_research,
        _ask_router.T_SNAPSHOT: _execute_snapshot,
        _ask_router.T_NEWS: _execute_ticker_news,
        _ask_router.T_PRIMER: _execute_ticker_primer,
        _ask_router.T_CHAT: _execute_chat_search,
        _ask_router.T_AUCTION: _execute_treasury_auctions,
        _ask_router.T_MARGIN: _execute_margin_math,
        _ask_router.T_EVENTS: _execute_event_returns,
        _ask_router.T_STATS: _execute_price_stats,
        _ask_router.T_FACT: _execute_asked_fact,
        _ask_router.T_EVENT: _execute_event_search,
        _ask_router.T_RECAP: _execute_chat_recap,
        _ask_router.T_ROOM_SAID: _execute_room_said,
    }
    _ask_meta["route_shape"] = _ask_route.shape
    # why this shape: a reading by the model starts "reader:" (2026-11-29
    # audit P5: the log did not say when the reader changed a route)
    _ask_meta["route_reason"] = _ask_route.reason
    _ask_meta["route_reask"] = _ask_route.reask
    # for the stored turn (follow_up.record): a pushback under this answer
    # asks the same question again with the same plan
    _ask_meta["league_asked"] = [a for a in (_ask_route.asked or []) if a in _ask_router.LEAGUE_TOPIC]
    _ask_meta["about_asker"] = bool(_ask_route.about_asker)
    _ask_meta["pattern_shape"] = _ask_route.pattern_shape
    _ask_meta["deferred_question"] = _ask_route.deferred_question
    # Read by the tool loop: a shape without chat search must not reach
    # chat through query_data either (2026-10-08 audit).
    _ask_meta["chat_allowed"] = _ask_router.T_CHAT in _ask_route.allowed_tools()
    _ask_meta["route_prefetch"] = [t for t, _ in _ask_route.prefetch]

    async def _run_prefetch(_pf_tool, _pf_args):
        """One prefetch under its own deadline. Returns the result dict,
        or None on timeout (the trace entry is written here either way).
        Deadline (2026-09-02): the slate prefetch resolves market caps
        for every name on the day and a cold Finnhub cache could take
        tens of seconds. Past the deadline the turn proceeds without the
        block and the model keeps its own tools."""
        _pf_fn = _prefetch_exec[_pf_tool]
        _pf_t0 = time.monotonic()
        _pf_deadline = _ASK_PREFETCH_TIMEOUT_BY_TOOL.get(_pf_tool, _ASK_PREFETCH_TIMEOUT_S)
        try:
            _pf_call = dict(_pf_args)
            if _pf_tool == _ask_router.T_CHAIN:
                _pf_call["_asked"] = _ask_router.asker_text(question) or question
            _pf_res = await asyncio.wait_for(_pf_fn(_pf_call), timeout=_pf_deadline)
        except asyncio.TimeoutError:
            log.warning(f"/ask: prefetch {_pf_tool} exceeded {_pf_deadline}s; "
                        "continuing without it")
            # `status` stays in the executors' vocabulary and `via` says
            # who called: a prefix-decorated status string matched
            # nothing the validators or grounding nets check (2026-09-09).
            _ask_tool_trace.append({"tool": _pf_tool, "args": {k: str(v)[:80] for k, v in _pf_args.items()},
                                    "status": "timeout", "via": "prefetch",
                                    "seconds": round(time.monotonic() - _pf_t0, 2)})
            return None
        except Exception as _e:
            _pf_res = {"status": "error", "error": f"{type(_e).__name__}: {_e}"}
        if not isinstance(_pf_res, dict):
            _pf_res = {"status": "ok", "result": _pf_res}
        _ask_tool_trace.append({
            "tool": _pf_tool,
            "args": {k: str(v)[:80] for k, v in _pf_args.items()},
            "status": str(_pf_res.get("status") or "ok"),
            "via": "prefetch",
            "result_chars": len(str(_pf_res)),
            "figs": _trace_figs(_pf_res), "src": _trace_src(_pf_res),
            "excerpt": _trace_excerpt(_pf_res),
            "seconds": round(time.monotonic() - _pf_t0, 2),
            # a tool that names the feed it actually used (event_returns:
            # Yahoo's earnings dates or a search) overrides the footer label
            **({"feed": _pf_res["feed"]} if _pf_res.get("feed") else {}),
        })
        return _pf_res

    # A route with two prefetches (news + earnings odds) used to pay both
    # deadlines back to back; they run together now and are injected in
    # route order. A prefetch tool without an executor is a wiring bug,
    # not a silent skip (tests/test_ask_router.py pins the coverage).
    _pf_plan, _pf_missing = _ask_prefetch_plan(_ask_route, _prefetch_exec)
    for _pf_tool in _pf_missing:
        log.error(f"/ask: router prefetch {_pf_tool} has no executor; skipped")
    _pf_results = list(await asyncio.gather(*[_run_prefetch(t, a) for t, a in _pf_plan]))
    # The consensus for a report is recorded while Yahoo still lists it and
    # read back once the report is out, when no feed carries it any more
    # (report/report_consensus.py, 2026-11-14).
    try:
        from report import report_consensus as _rc
        for _i, ((_pf_tool, _), _pf_res) in enumerate(zip(_pf_plan, _pf_results)):
            if _pf_tool != _ask_router.T_SNAPSHOT or not isinstance(_pf_res, dict):
                continue
            _rc_want = _rc.needs(_pf_res)
            if _rc_want:
                _pf_results[_i] = _rc.apply(
                    _pf_res, await asyncio.to_thread(db.get_report_consensus, *_rc_want))
            _rc_row = _rc.from_growth(_pf_res.get("symbol"), _pf_res.get("growth"))
            if _rc_row and _rc.due(_rc_row):
                # not awaited: a write that waits on the database lock must
                # not hold the answer
                _rc_task = asyncio.create_task(_record_report_consensus(_rc_row))
                _BACKGROUND_WRITES.add(_rc_task)
                _rc_task.add_done_callback(_BACKGROUND_WRITES.discard)
    except Exception as e:
        log.warning(f"/ask: report consensus read or record failed (non-fatal): {e}")
    # A print in the last few days, from the snapshot's report dates:
    # labels the bank notes written before it and arms the print guard in
    # phase 9 (2026-10-01).
    _fresh = None
    for (_pf_tool, _), _pf_res in zip(_pf_plan, _pf_results):
        if _pf_tool == _ask_router.T_SNAPSHOT and isinstance(_pf_res, dict):
            _fresh = _ask_router.fresh_print(_pf_res)
            if _pf_res.get("growth"):
                _ask_meta["snapshot_growth"] = _pf_res["growth"]
    if _fresh:
        _ask_meta["fresh_print"] = _fresh
    # A report whose time has passed but whose figures Yahoo has not filled:
    # the dated news is where the print is (2026-10-07: "what time apld
    # report earnings" at 4:20 PM ET was answered as upcoming).
    if (_fresh and _fresh.get("actual") is None and _fresh.get("symbol")
            and _ask_router.T_NEWS in _prefetch_exec
            and not any(t == _ask_router.T_NEWS for t, _ in _pf_plan)):
        _extra = (_ask_router.T_NEWS, {"symbol": _fresh["symbol"]})
        _pf_plan = list(_pf_plan) + [_extra]
        _pf_results = list(_pf_results) + [await _run_prefetch(*_extra)]
    # the calendar feed's consensus and date against Yahoo's (2026-10-26 A11)
    _snap_res = next((_r for (_t, _), _r in zip(_pf_plan, _pf_results)
                      if _t == _ask_router.T_SNAPSHOT and isinstance(_r, dict)), None)
    if _snap_res:
        from discord_bot.ask_tools import reconcile_earnings_with_snapshot as _rec
        for (_t, _), _r in zip(_pf_plan, _pf_results):
            if _t == _ask_router.T_EDATE and isinstance(_r, dict) and _rec(_r, _snap_res):
                _ask_meta["guards"].append("earnings:reconciled-with-yahoo")
    from discord_bot import answer_block as _answer_block
    import pytz as _ab_tz
    _ab_now = datetime.now(_ab_tz.timezone(settings.timezone))
    # what the posted lines are built from, kept on the turn's ledger record
    # so a later version of the code can build them again (scripts/ask_replay.py)
    _ask_meta["prefetch"] = {
        "at": _ab_now.isoformat(), "fresh": _fresh,
        "route": {k: getattr(_ask_route, k) for k in (
            "shape", "reason", "asked", "about_asker", "follow_up", "reask")},
        "results": [[_t, _a, _r] for (_t, _a), _r in zip(_pf_plan, _pf_results)]}
    _ab_ctx = {"shape": _ask_route.shape, "snapshot": _snap_res, "fresh": _fresh,
               # every stock's snapshot by symbol, for a field or a profile
               # asked of several stocks (discord_bot/price_block.py)
               "snapshots": {str(_r.get("symbol") or "").upper(): _r
                             for (_t, _), _r in zip(_pf_plan, _pf_results)
                             if _t == _ask_router.T_SNAPSHOT and isinstance(_r, dict)},
               "several_profiles": _ask_route.reason == _ask_router.SEVERAL_PROFILES,
               "asked": _ask_route.asked, "about_asker": _ask_route.about_asker,
               "several": any(_t == _ask_router.T_EDATE and (_a or {}).get("several")
                              for _t, _a in _pf_plan),
               "research": any(_t == _ask_router.T_RESEARCH for _t, _ in _pf_plan),
               # a price-target question posts the desks' own targets beside
               # Yahoo's (discord_bot/price_block.py)
               "target_question": _ask_route.reason == _ask_router.TARGET_FIELD,
               "research_notes": next(((_r.get("notes") or []) for (_t, _), _r in zip(_pf_plan, _pf_results)
                                       if _t == _ask_router.T_RESEARCH and isinstance(_r, dict)), []),
               "price": next((_r for (_t, _), _r in zip(_pf_plan, _pf_results)
                              if _t == _ask_router.T_PRICE and isinstance(_r, dict)), None)}
    for (_pf_tool, _pf_args), _pf_res in zip(_pf_plan, _pf_results):
        if _pf_res is None:
            continue
        if _pf_tool == _ask_router.T_PRICE:
            # read by the market-direction check in phase 9
            from discord_bot import market_direction as _mdir
            # a print's reaction is today's session: on a day with no session
            # the indices show an earlier day's move, which is no reaction and
            # nothing to check the answer's direction against
            _md_old = bool((_pf_args or {}).get("today_only")) and \
                str(_pf_res.get("session") or "") not in ("OPEN", "AFTER-HOURS")
            if not _md_old:
                _mdir.record(_ask_meta.setdefault("index_moves", {}), _pf_res)
            if (_pf_args or {}).get("market_context") and not _md_old:
                # a news turn about a coin, fund or index: code posts where the
                # market stands, the model judges the news (2026-12-01 run 15 A4)
                _md_line = _mdir.market_line(_pf_res)
                if _md_line:
                    _ask_meta["market_line"] = _md_line
                    contents.append(types.Content(role="user", parts=[
                        types.Part.from_text(text=_mdir.outline(_md_line))]))
                    _ask_meta.setdefault("data_blocks", []).append(_mdir.outline(_md_line))
        if _fresh and _pf_tool == _ask_router.T_RESEARCH and _pf_res.get("status") == "ok":
            _pf_res = {**_pf_res, "fresh_print": _fresh}
        if _pf_tool == "lookup_research" and isinstance(_pf_res, dict):
            _ask_meta.setdefault("research_notes", []).extend(_pf_res.get("notes") or [])
        if _pf_tool == _ask_router.T_FANTASY:
            from discord_bot.fantasy_guard import win_estimates as _we, sides as _sides
            _ask_meta.setdefault("fantasy_estimates", {}).update(_we(_pf_res))
            if _sides(_pf_res):
                _ask_meta["fantasy_sides"] = _sides(_pf_res)
        if _pf_tool == _ask_router.T_ROOM_SAID and _pf_res.get("status") == "ok":
            # posted in phase 9 from the ids the model picks (room_lines.compose)
            _ask_meta["room_said"] = _pf_res
        if _pf_tool == _ask_router.T_RECAP and _pf_res.get("status") == "ok":
            from discord_bot.chat_recap import coverage_line as _recap_line
            _ask_meta["recap_coverage"] = _recap_line(_pf_res)
        if _pf_tool == _ask_router.T_EVENT and _pf_res.get("status") in ("ok", "no_data"):
            # kept with the answered turn: a reply under it is about the
            # event (follow_up.record, ask_router.apply_event_reading)
            from discord_bot.event_search import stored as _ev_stored
            _ask_meta["event"] = (_ev_stored(_pf_res) or (_pf_args or {}).get("about")
                                  or (_pf_args or {}).get("ask") or "")
            _ask_meta["event_found"] = _pf_res.get("status") == "ok"
        if (_pf_tool in (_ask_router.T_NEWS, _ask_router.T_EVENTS, _ask_router.T_FACT, _ask_router.T_EVENT)
                and _pf_res.get("status") == "ok"
                # the event's own links are the ones cited under its lines,
                # not the stock's week of news fetched beside it
                and not (_pf_tool == _ask_router.T_NEWS and _ask_meta.get("event_found"))):
            # Cited in phase 10 when the answer uses a figure from it. A
            # question about two stocks runs two searches: both are kept.
            from discord_bot.move_cause import merge_news as _merge_news
            _ask_meta["news"] = _merge_news(_ask_meta.get("news"), _pf_res)
        _ask_tool_log.append(_pf_tool)
        _pf_text = _ask_router.inject_text(_pf_tool, _pf_res, has_images=_has_attached_image)
        if not _pf_text:
            continue          # e.g. a primer still being built: no block at all
        # A list or a calculation the answer posts as written; the model
        # writes the opening (discord_bot/answer_block.py, 2026-10-27).
        _blk = _answer_block.build(_pf_tool, _pf_res, _ab_now.date(),
                                   morning_reported=(_ab_now.hour, _ab_now.minute) >= (9, 30),
                                   question=_ask_route.reask or _ask_router.asker_text(question),
                                   complaint=(_ask_router.asker_text(question)
                                              if _ask_route.follow_up == _follow_up.COMPLAINT else ""),
                                   context=_ab_ctx)
        if _blk and _ask_route.shape != _ask_router.CHART:
            _pf_text += _answer_block.note(_blk)
            _ask_meta.setdefault("answer_blocks", []).append(_blk)
        contents.append(types.Content(
            role="user",
            parts=[types.Part.from_text(text=_pf_text)],
        ))
        # the filter ladder resends these: its rungs have no function tools,
        # so a rung without the data answered from web snippets
        # (2026-10-26 audit A28)
        _ask_meta.setdefault("data_blocks", []).append(_pf_text)
    # A turn about one stock: the lines the feeds carry are rendered in
    # code and posted as written (discord_bot/stock_body.py, 2026-11-13),
    # and the outline lists what is left for the model, each fact with its
    # true source (discord_bot/stock_outline.py, 2026-10-01). Last block
    # before the model writes.
    try:
        from discord_bot import stock_body as _sb
        from discord_bot import stock_outline as _so
        # the first result per tool: a news turn's index quotes come after the
        # subject's own (ask_router.with_market_quotes)
        _pf_by_tool = {}
        for (_t, _), _r in zip(_pf_plan, _pf_results):
            if isinstance(_r, dict):
                _pf_by_tool.setdefault(_t, _r)
        if any(_t == _ask_router.T_FACT for _t, _ in _pf_plan):
            # asked, and timed out: the body says the search did not come back
            _pf_by_tool.setdefault(_ask_router.T_FACT, {"status": "timeout"})
        _so_symbol = _so.outline_symbol(_pf_plan)
        _so_asked = _ask_router.asker_text(question)
        # A plan that fetched several stocks' snapshots is not a turn about
        # one stock: its lines are price_block's, one set a stock. The body
        # for the first of them was posted above "what do MU, NBIS and SNDK
        # do" in the first harness run (2026-12-09).
        # A turn about a reported event posts the event and no rundown
        # (discord_bot/event_search.py): on 2026-12-10 "when was this
        # announced" got five lines of the earnings report.
        _so_one = (sum(_t == _ask_router.T_SNAPSHOT for _t, _ in _pf_plan) <= 1
                   and not any(_t == _ask_router.T_EVENT for _t, _ in _pf_plan))
        _body = (_sb.build(_ask_route.shape, _so_symbol, _pf_by_tool, fresh=_fresh, asked=_so_asked)
                 if _so_one else None)
        _outline = (_so.build_outline(_pf_by_tool, _ask_route.shape, _so_symbol, fresh=_fresh,
                                      asked=_so_asked, posted=_body) if _so_one else "")
        # "Why did it move / what happened to it", with no report out: the
        # price lines and the cause from the news lines, nothing else, for
        # one stock or several (discord_bot/move_cause.py, 2026-11-21).
        from discord_bot import move_cause as _mc
        _mc_asked = _ask_route.reask or _so_asked
        if (_ask_route.shape == _ask_router.NEWS_EVENT
                and (_ask_router.asks_cause(_mc_asked) or _ask_router.asks_market(_mc_asked))
                and not _fresh and (not _body or _body["state"] == "none")
                and any(_t == _ask_router.T_PRICE for _t, _ in _pf_plan)):
            _mc_body = _mc.build(_pf_plan, _pf_results, _mc_asked)
            if _mc_body:
                _body, _outline = _mc_body, _mc.outline(_mc_body)
            # Read by the grounding net: price data is no source for a cause.
            _ask_meta["move_cause"] = {
                "needs_search": _mc.needs_search(_pf_plan, _pf_results, _mc_asked)}
        if _outline and _body:
            _ask_meta["stock_body"] = _body
        if _outline:
            contents.append(types.Content(role="user",
                                          parts=[types.Part.from_text(text=_outline)]))
            _ask_meta.setdefault("data_blocks", []).append(_outline)
            _ask_meta["guards"].append("outline")
            _ask_meta["outline_banks"] = sorted(_so.outline_banks(_pf_by_tool.get(_ask_router.T_RESEARCH)))
    except Exception as e:
        log.warning(f"/ask: stock outline failed (non-fatal): {e}")
    # "who's the most <trait>" for a trait the bot does not measure: pick
    # real people from their profiles, never a data ranking
    # (discord_bot/room_rank.py, owner 2026-10-02).
    _superlative = _room_rank.superlative_note(question)
    if _superlative:
        contents.append(types.Content(role="user",
                                      parts=[types.Part.from_text(text=_superlative)]))
        _ask_meta["guards"].append("superlative")
    # "what % of the S&P is tech": the broad share and the IT sector, both
    # (ask_router.tech_share_note, owner 2026-10-10)
    # S&P questions answered from SPY's holdings, computed in code
    # (report/index_weights.py): the tech share (owner 2026-10-10) and the
    # return without the top 10 (2026-10-11 audit).
    from report import index_weights as _iw
    for _iw_ask, _iw_data, _iw_note, _iw_guard in (
            (_ask_router.is_tech_share_question, _iw.tech_share,
             _ask_router.tech_share_note, "tech-share"),
            (_ask_router.is_ex_top_question, _iw.ex_top10,
             _ask_router.ex_top_note, "ex-top-10")):
        if not _iw_ask(question):
            continue
        try:
            _iw_val = await asyncio.to_thread(_iw_data)
        except Exception as e:
            log.info(f"/ask: {_iw_guard} data failed (non-fatal): {e}")
            _iw_val = None
        if _iw_val:
            # a source like any tool payload: the grounding net must not
            # discard the computed figures for a search-only retry
            _ask_tool_trace.append({
                "tool": "spy_holdings", "args": {"figure": _iw_guard}, "status": "ok",
                "via": "prefetch", "result_chars": len(str(_iw_val)),
                "figs": _trace_figs(_iw_val), "src": _trace_src(_iw_val), "excerpt": _trace_excerpt(_iw_val)})
        contents.append(types.Content(role="user", parts=[types.Part.from_text(
            text=_iw_note(question, _iw_val))]))
        _ask_meta["guards"].append(_iw_guard)
    # "Weigh in on this" on another member's question: answer about that
    # member, not the asker (ask_router.deferred_question, 2026-10-04).
    if getattr(_ask_route, "deferred_author", ""):
        contents.append(types.Content(role="user", parts=[types.Part.from_text(
            text=_ask_router.deferred_note(_ask_route.deferred_author))]))
        _ask_meta["guards"].append("deferred-question")
    # A reply to the bot's own answer (discord_bot/follow_up.py)
    _fu_note = ""
    if _ask_route.follow_up == _follow_up.COMPLAINT:
        _fu_note = _follow_up.complaint_note(_ask_route.reask)
    elif _ask_route.follow_symbol:
        _fu_note = _follow_up.question_note(_ask_route.follow_symbol, _ask_route.follow_asked)
    if _ask_route.follow_up:
        _ask_meta["guards"].append(f"follow-up:{_ask_route.follow_up}")
    if _fu_note:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=_fu_note)]))
    # Foreign market hours computed in code (2026-10-26 audit A7)
    # and the US market's, with its holidays and early closes (2026-12-29)
    from discord_bot.world_clock import clock_note as _clock_note, us_clock_note as _us_clock_note
    _clock_q = _ask_route.reask or _ask_router.asker_text(question) or question
    _clock = _clock_note(_clock_q) or _us_clock_note(_clock_q)
    if _clock:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=_clock)]))
        _ask_meta["guards"].append("world-clock")
        _ask_meta["world_clock"] = True
    # Where the Fed stands, from the bot's own FOMC record (2026-12-08: the
    # direction of policy had come from the model's memory)
    from discord_bot.dated_facts import fed_note as _fed_note
    _fed = _fed_note(_ask_route.reask or _ask_router.asker_text(question) or question)
    if _fed:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=_fed)]))
        _ask_meta["guards"].append("fed-facts")
    # The prints the system posted, from its own record (2026-12-10: a reply
    # to the CPI alert got the canned no-answer line while the calendar
    # lookup waited on a slow feed)
    from discord_bot.dated_facts import print_note as _print_note
    _prints = ("" if _ask_route.shape == _ask_router.FANTASY else
               _print_note(_ask_route.reask or _ask_router.asker_text(question) or question, question))
    if _prints:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=_prints)]))
        _ask_meta["guards"].append("print-facts")
    # what the response check may treat as sourced (scripts/ask_response_validate.py)
    _ask_meta["dated_facts"] = "\n".join(b for b in (_fed, _prints) if b)
    # US trading hours from the exchange's own filing, dated (2026-12-09:
    # "can you short overnight" got the hours as they were before Dec 6)
    # (not on a league question: "can I trade for him tonight" is no stock trade)
    from discord_bot.dated_facts import hours_note as _hours_note
    _hours = ("" if _ask_route.shape == _ask_router.FANTASY else
              _hours_note(_ask_route.reask or _ask_router.asker_text(question) or question))
    if _hours:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=_hours)]))
        _ask_meta["guards"].append("hours-facts")
    # A bare @-tag under a message: pass that message on (2026-10-18 audit A19)
    _tagged = _ask_router.mention_only(question)
    if _tagged:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(
            text=_ask_router.mention_only_note(_tagged))]))
        _ask_meta["guards"].append("mention-only")
    if getattr(_ask_route, "context_tickers", None):
        contents.append(types.Content(role="user", parts=[types.Part.from_text(
            text=_ask_router.subject_note(_ask_route.context_tickers))]))
        _ask_meta["guards"].append("subject-from-context")
    # The turn's chart (discord_bot/chart_tool.py), and the one a reply is
    # about, with its query and its figures: "for all of 2026" runs the same
    # count over other dates (2026-12-30).
    _chart = _chart_tool.Turn(
        wanted=_ask_route.chart == "asked",
        question=_ask_router.asker_text(question) or question,
        prior=getattr(_ask_route, "chart_prior", None), loose=getattr(_ask_route, "chart_loose", False),
        # a chart of the room's messages can be changed whatever shape the
        # reply was read as
        chat_ok=_ask_meta["chat_allowed"] or bool(getattr(_ask_route, "chart_prior", None)),
        evidence=lambda: (_ask_evidence_text(contents, None, question, user_content) + "\n"
                          + "\n".join(_ask_meta.get("grounded_passages") or [])))
    _ask_meta["chart"] = _chart
    if _chart.prior:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(
            text=_chart_tool.earlier_note(_chart.prior, _chart.loose))]))
        _ask_meta["guards"].append("chart-earlier")
    _round_gm_chunks: list = []
    for round_idx in range(_CHAT_SEARCH_MAX_ROUNDS + 1):
        # Contents-size guard: fail CLEANLY (friendly reply + a log
        # that names the biggest parts) instead of letting the API
        # 400 on the 1M-token limit with zero diagnostics.
        if round_idx > 0:
            _part_sizes = []
            for _ci, _c in enumerate(contents):
                for _p in (getattr(_c, "parts", None) or []):
                    _sz = len(getattr(_p, "text", None) or "") or len(
                        str(getattr(_p, "function_response", None) or "")
                    )
                    if _sz:
                        _part_sizes.append((_sz, _ci))
            _total = sum(s for s, _ in _part_sizes)
            if _total > 2_500_000:
                _top = sorted(_part_sizes, reverse=True)[:5]
                log.error(
                    f"/ask: contents grew to {_total} chars before "
                    f"round {round_idx} — aborting before the API "
                    f"400s. Largest parts (chars, content_idx): {_top}"
                )
                raise RuntimeError(
                    f"ask contents oversized ({_total} chars) — "
                    f"tool loop ballooned the request"
                )
        response = await client.aio.models.generate_content(
            model=ask_model,
            contents=contents,
            config=config,
        )
        try:
            _rgm = response.candidates[0].grounding_metadata
            _round_gm_chunks.extend(
                getattr(_rgm, "grounding_chunks", None) or []
            )
            # what each round's search backed, for the figure check (phase 7)
            from discord_bot.figure_provenance import supported_text as _fp_sup
            _ask_meta.setdefault("grounded_passages", []).append(_fp_sup(_rgm))
        except (AttributeError, IndexError, TypeError):
            pass
        # Tally actual usage per round so the budget reflects
        # what we really spent rather than the reservation.
        try:
            um = response.usage_metadata
            _ask_actual_total += _total_tokens(response)
        except Exception:
            pass
        # Pull function_call parts off the response, if any.
        def _calls_of(_resp):
            try:
                _parts = list(_resp.candidates[0].content.parts or [])
            except (AttributeError, IndexError, TypeError):
                _parts = []
            return _parts, [fc for fc in (getattr(p, "function_call", None) for p in _parts)
                            if fc and getattr(fc, "name", None)]
        # an image the model's own Python drew, in whichever round
        _chart.sandbox = _extract_code_images(response) or _chart.sandbox
        response_parts, function_calls = _calls_of(response)
        if not function_calls and round_idx < _CHAT_SEARCH_MAX_ROUNDS:
            # A chart was asked for and the model answered without one: one
            # call that can only be draw_chart (2026-12-29: "Thought myself
            # in circles" under "show me chart to show correlation").
            _forced = await _chart_tool.force_call(
                client, ask_model, contents, _chart, types, safety_settings)
            if _forced is not None:
                response = _forced
                response_parts, function_calls = _calls_of(response)
                _ask_meta["guards"].append("chart:forced")
                try:
                    _ask_actual_total += ((_forced.usage_metadata.prompt_token_count or 0)
                                          + (_forced.usage_metadata.candidates_token_count or 0))
                except Exception:
                    pass
        _ask_tool_log.extend(fc.name for fc in function_calls)
        if not function_calls:
            break  # No more tool calls — final answer is in response.text
        if round_idx >= _CHAT_SEARCH_MAX_ROUNDS:
            log.warning(
                f"/ask: hit tool-calling round cap "
                f"({_CHAT_SEARCH_MAX_ROUNDS}) with function_calls "
                f"still pending — forcing a final answer from what "
                f"was already gathered"
            )
            # Don't ship the pending function-call turn: it carries
            # NO text, so response.text is empty and the user gets
            # "No response came back (reason: STOP)" despite every
            # tool having succeeded (2026-07-29). Make ONE more call
            # with tools DISABLED so the model must write prose from
            # the results already in `contents`.
            _cap_chart = ""
            for fc in function_calls:
                # a chart call left hanging is still drawn: it is the answer
                if fc.name == _chart_tool.TOOL and not _chart.png:
                    _cap_chart = str(await _chart_tool.execute(dict(fc.args or {}), _chart))
            try:
                _cap_contents = list(contents) + [types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=(
                        (f"[CHART] {_cap_chart}\n" if _cap_chart else "") +
                        "[ANSWER NOW] You've used your tool budget. "
                        "Do NOT request more data. Write the answer "
                        "from what you already retrieved above. If "
                        "some piece is genuinely missing, answer "
                        "with what you have and say plainly what "
                        "you couldn't get."
                    ))],
                )]
                _cap_cfg = types.GenerateContentConfig(
                    system_instruction=(
                        _build_runtime_system_instruction(_prompt_extra)
                    ),
                    # Keep CODE EXECUTION available — it needs no
                    # new data and is how the answer gets computed
                    # and charted. Only the data-fetching function
                    # tools are withheld, so the model can't spend
                    # more budget looking things up. (2026-07-29: an
                    # EMPTY tool list here produced a correct prose
                    # answer with NO chart, because it killed the
                    # sandbox along with the lookups.)
                    tools=[types.Tool(
                        code_execution=types.ToolCodeExecution()
                    )],
                    safety_settings=safety_settings,
                    max_output_tokens=5000,
                    temperature=0.3,
                    thinking_config=types.ThinkingConfig(
                        thinking_budget=2000),
                )
                _cap_resp = await client.aio.models.generate_content(
                    model=ask_model,
                    contents=_cap_contents,
                    config=_cap_cfg,
                )
                # Tally inline — _tally_retry_usage is defined
                # later in this function, after the tool loop.
                try:
                    _ask_actual_total += _total_tokens(_cap_resp)
                except Exception:
                    pass
                try:
                    _cap_text = (_cap_resp.text or "").strip()
                except Exception:
                    _cap_text = ""
                if _cap_text:
                    response = _cap_resp
                    _ask_meta["guards"].append("round-cap-final-answer")
                    log.info(
                        "/ask: round-cap final answer produced "
                        f"{len(_cap_text)} chars"
                    )
            except Exception as _ce:
                log.warning(
                    f"/ask: round-cap final answer failed "
                    f"(non-fatal): {_ce}"
                )
            break

        # Echo the model's tool-call turn into history so the next
        # call has full context — minus any inline artifact the API
        # won't accept back (code-execution can emit
        # application/octet-stream files that 400 the next round).
        contents.append(
            types.Content(
                role="model", parts=_safe_echo_parts(response_parts)
            )
        )
        # Execute each function call and build function_response parts.
        # Executor map replaces the prior if/elif chain — single
        # guarded call site so an UNCAUGHT exception inside any
        # executor degrades to a tool-error result the model can
        # work around, instead of killing the whole /ask interaction
        # (2026-06-10 second-pass review finding #2).
        _tool_executors = {
            "search_chat_messages": _execute_chat_search,
            "lookup_user_profile": _execute_user_profile,
            "lookup_trade_log": _execute_trade_log,
            "lookup_market_price": _execute_market_price,
            "lookup_options_chain": _execute_options_chain,
            "lookup_economic_calendar": _execute_economic_calendar,
            "lookup_earnings_date": _execute_earnings_date_one_consensus,
            "lookup_earnings_slate": _execute_earnings_slate,
            "query_data": _execute_query_data,
            "lookup_price_history": _execute_price_history,
            "lookup_fantasy_league": _execute_fantasy_league,
            "lookup_room_positions": _execute_room_positions,
            "lookup_research": _execute_research,
            "lookup_ticker_snapshot": _execute_snapshot,
            "lookup_treasury_auctions": _execute_treasury_auctions,
            "draw_chart": lambda _a: _chart_tool.execute(_a, _chart),
        }
        tool_response_parts = []
        for fc in function_calls:
            try:
                args = dict(fc.args) if fc.args else {}
            except Exception:
                args = {}
            executor = _tool_executors.get(fc.name)
            if executor is None:
                log.warning(f"/ask: unknown tool call {fc.name!r}")
                tool_response_parts.append(
                    types.Part.from_function_response(
                        name=fc.name,
                        response={"error": f"unknown tool {fc.name}"},
                    )
                )
                _ask_tool_trace.append(
                    {"tool": fc.name, "status": "unknown_tool"}
                )
                continue
            # A racism or trader ranking runs only when the conversation
            # asked for that metric (discord_bot/room_rank.py, 2026-10-02:
            # "who's the most gay" was answered with the racism board).
            _rank_refusal = (_room_rank.gate(args, question)
                             if fc.name == "lookup_user_profile" else None)
            _query_refusal = None
            # Chat is a room source. On a shape where chat search is off,
            # query_data may not read it either (2026-10-05: DRAM "opex
            # positioning" chatter was served as the news behind a move).
            if (fc.name == "query_data" and not _ask_meta.get("chat_allowed", True)
                    and "chat_messages" in str(args.get("sql") or "").lower()):
                _query_refusal = {
                    "status": "error",
                    "error": ("chat_messages is not a source for this question: the room's "
                              "chat is not news or research. Use the data and research you "
                              "have, or Google for the news."),
                }
                _ask_meta["guards"].append("query-chat-refused")
            try:
                if _rank_refusal is not None:
                    result = _rank_refusal
                    _ask_meta["guards"].append(f"rank-metric-refused:{args.get('metric')}")
                elif _query_refusal is not None:
                    result = _query_refusal
                else:
                    try:
                        # the options tool reads a strike the asker names
                        # from their own words (2026-12-29); the trace keeps
                        # the model's arguments
                        _exec_args = ({**args, "_asked": _ask_router.asker_text(question) or question}
                                      if fc.name == "lookup_options_chain" else args)
                        result = await asyncio.wait_for(executor(_exec_args),
                                                        timeout=_ASK_TOOL_TIMEOUT_S)
                    except asyncio.TimeoutError:
                        log.warning(f"/ask: tool {fc.name} exceeded {_ASK_TOOL_TIMEOUT_S}s")
                        _ask_meta["guards"].append(f"tool-timeout:{fc.name}")
                        result = {"status": "error",
                                  "error": (f"{fc.name} took too long and was stopped. Answer "
                                            "from what you have and say that lookup did not "
                                            "finish. Do NOT fabricate what it would have returned.")}
                # A published book is the antecedent a later "No
                # AVGO" refers to. Capture whose book and which
                # tickers; the send site pairs it with the message
                # id, which does not exist yet here.
                if fc.name == "lookup_trade_log" and out_meta is not None:
                    _capture_book_context(args, result, out_meta)
            except Exception as e:
                # Degrade, don't die: the model gets a structured
                # error and can answer from remaining context.
                log.warning(
                    f"/ask: tool {fc.name} raised: {e}", exc_info=True
                )
                result = {
                    "status": "error",
                    "error": (
                        f"{fc.name} failed internally — that lookup "
                        f"is unavailable right now. Answer from what "
                        f"you have; tell the asker the live lookup "
                        f"didn't go through. Do NOT fabricate the "
                        f"data it would have returned."
                    ),
                }
            # Phase 10 renders these as the answer's Evidence block.
            if (fc.name == "lookup_user_profile"
                    and isinstance(result, dict) and result.get("users")):
                _ask_meta.setdefault("rank_payloads", []).append(result)
            # What a desk may be credited with (phase 9, desk_claims).
            if fc.name == "lookup_research" and isinstance(result, dict):
                _ask_meta.setdefault("research_notes", []).extend(result.get("notes") or [])
            # Which way the market moved (phase 9, market_direction).
            if fc.name == "lookup_market_price":
                from discord_bot import market_direction as _mdir
                _mdir.record(_ask_meta.setdefault("index_moves", {}), result)
            # The only win chances a fantasy answer may give (phase 9,
            # _fantasy_percent_guard).
            if fc.name == "lookup_fantasy_league":
                from discord_bot.fantasy_guard import win_estimates as _we, sides as _sides
                _ask_meta.setdefault("fantasy_estimates", {}).update(_we(result))
                if _sides(result):
                    _ask_meta["fantasy_sides"] = _sides(result)
            # Size clamp (2026-07-17: a request blew Gemini's 1M
            # input-token limit — 400 INVALID_ARGUMENT — because a
            # tool result ballooned the contents across rounds).
            # Bound every tool result; log the offender so the next
            # oversized return is diagnosable in one log line.
            _res_str = str(result)
            if len(_res_str) > _TOOL_RESULT_CHAR_CAP:
                log.warning(
                    f"/ask: tool {fc.name} returned "
                    f"{len(_res_str)} chars (args={args!r}) — "
                    f"clipping to {_TOOL_RESULT_CHAR_CAP}"
                )
                result = {
                    "status": "truncated",
                    "note": (
                        f"result was {len(_res_str)} chars — "
                        f"truncated to fit the context window"
                    ),
                    "content": _res_str[:_TOOL_RESULT_CHAR_CAP],
                }
            # Scrub non-finite floats before they reach the API.
            # NaN/Infinity are NOT valid JSON — one NaN anywhere in a
            # tool result 400s the ENTIRE request ("Invalid JSON
            # payload... Unexpected token NaN"), which the user sees
            # as "something broke the model" (2026-07-29,
            # lookup_price_history on a non-trading day). Fixed at
            # the executor too; this is the loop-wide backstop so no
            # future tool can reintroduce it.
            result = _json_safe(result)
            tool_response_parts.append(
                types.Part.from_function_response(
                    name=fc.name,
                    response={"result": result},
                )
            )
            # Compact tool trace for the ask-log (QC-grader input —
            # without this, tool-grounded answers look fabricated to
            # the grader because the log has no record the tool ran).
            _trace_status = (
                result.get("status", "ok")
                if isinstance(result, dict) else "ok"
            )
            _trace_args = {
                k: (str(v)[:80]) for k, v in list(args.items())[:5]
            }
            _ask_tool_trace.append({
                "tool": fc.name,
                "args": _trace_args,
                "status": _trace_status,
                "result_chars": len(str(result)),
                "figs": _trace_figs(result), "src": _trace_src(result),
                "excerpt": _trace_excerpt(result),
            })
        contents.append(
            types.Content(role="user", parts=tool_response_parts)
        )
    return (_ask_actual_total, _ask_est_total, _ask_tool_trace, _round_gm_chunks, get_budget, grounding_metadata, response, um)


async def _ask_03_assemble_response(
    _ask_actual_total,
    _ask_meta,
    _ask_tool_log,
    _ask_tool_trace,
    _prompt_extra,
    _round_gm_chunks,
    ask_model,
    client,
    config,
    contents,
    fetched_urls,
    grounding_metadata,
    question,
    response,
    safety_settings,
    types,
    um
):
    """Phase 3 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.
    None-initialised outputs are assigned only on some paths and
    were never read on the others.
    """
    # Token-budget reconciliation MOVED to the end of the pipeline
    # (2026-06-10): it previously ran here — before the repetition /
    # voice-strip / slur-mask retries — so retry calls burned tokens
    # the budget never saw. Each retry from here on adds its usage to
    # this tally; the caller adds tally.total to the loop's total when
    # phase 10 calls record_actual.
    _tally_retry_usage = _RetryTally()

    # Pull response.text defensively — the SDK raises if the response
    # has no candidates or only function-call parts. Treat all failures
    # as "no text" and let the empty-answer branch below produce a
    # human-readable fallback instead of a blank Discord embed.
    answer = ""
    try:
        answer = (response.text or "").strip() if response else ""
    except Exception as e:
        log.warning(f"/ask: response.text raised: {e}")
        answer = ""

    # The model's working notes written as answer text (2026-12-15: "Dial 0
    # (straight, no unprovoked heat). The user posted a Gordon Ramsay gif
    # ... Keep it direct, concise, and dense. No fluff." was posted in
    # front of the answer). Cut here so every check reads the answer alone.
    answer = _cut_plan_leak(answer, _ask_meta)

    # Charts rendered by the code-execution sandbox (matplotlib →
    # inline image parts). Collected here off the final response;
    # attached to the reply at the send site. Text still carries
    # the composed answer + passes every downstream guard.
    _code_images = _extract_code_images(response) if response else []
    _chart = _ask_meta.get("chart")
    if _chart is not None and _chart.png:
        # drawn in code from fetched data: it wins over a sandbox image
        _code_images = [(_chart.png, "image/png")]
        _ask_meta["guards"].append(f"chart:drawn:{_chart.spec['kind']}")
    elif not _code_images and _chart is not None:
        _code_images = list(_chart.sandbox)
    if _code_images and not (_chart is not None and _chart.png):
        _ask_meta["guards"].append(f"code-charts:{len(_code_images)}")

    # Repetition check: record only (owner, 2026-11-13). It used to retry
    # the turn and then strip the sentences that tripped it. Every firing
    # whose text could still be read was a false alarm (lists, two target
    # cuts, a name beside its cashtag), each cost a model call, and six
    # answers since 9-19 lost a correct sentence to the strip. The label
    # stays and the ask log's raw answer is the text it fired on, so the
    # firings can be read after two weeks to see whether real token loops
    # still occur on this model. `_collapse_adjacent_dupes` still removes
    # doubled words in the cleaner.
    if answer and _has_repetition_glitch(answer):
        _ask_meta["guards"].append("repetition")
        log.warning(f"/ask: repetition check fired, recorded only (q={question[:80]!r})")

    # Meta-plumbing guard (2026-08-26). The NEVER META-NARRATE prose
    # was deleted from the prompt in the same change that added
    # scripts/ask_response_validate.py, per CLAUDE.md rule 1: a rule
    # a regex can check is code, never both. The prose caught 0 of 7
    # recorded violations while quoting the violating sentence almost
    # verbatim; the validator catches 7 of 7 with no false positives.
    #
    # Same ladder as the repetition guard above, and for the same
    # reason: regenerate once (a plumbing answer is usually a framing
    # slip, not a content problem), then strip the offending
    # sentences if it re-violates. Whole sentences only — a
    # mid-sentence excision mangles prose.
    # Per-tool STATUS and the turn's grounding reach the validator
    # (2026-08-27, QC queue finding 2): class 10 fires on confident
    # specifics after the one relevant tool FAILED, which tool
    # names alone cannot express. "ok" is sticky across duplicate
    # calls — one successful fetch of a tool means the model had
    # its data. Grounding at this point includes tool-loop rounds
    # (_round_gm_chunks); the later recovery/backstop machinery
    # runs after this ladder and must not be waited on.
    _v_tool_status: dict = {}
    try:
        for _t in _ask_tool_trace:
            if _v_tool_status.get(_t["tool"]) != "ok":
                _v_tool_status[_t["tool"]] = _t.get("status") or "ok"
    except Exception:
        pass
    _v_grounded = bool(_round_gm_chunks) or _grounding_has_sources(
        grounding_metadata)
    _vctx = {"question": question, "fetched": fetched_urls,
             "tool_status": _v_tool_status, "grounded": _v_grounded,
             "sourced_text": _ask_meta.get("dated_facts") or ""}
    _plumb = (_validate_response(answer, _ask_tool_log, **_vctx)
              if answer else [])
    if _plumb:
        _ask_meta["guards"].append("validate:" + ",".join(sorted({v.rule for v in _plumb})))
        log.warning(
            f"/ask: response-validate hit (q={question[:80]!r}); "
            f"hits={[v.match for v in _plumb][:6]}; retrying once"
        )
        _plumb_retry = ""
        _plumb_retry_ctx: dict = {}
        try:
            _plumb_resp = await client.aio.models.generate_content(
                model=ask_model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=_build_runtime_system_instruction(
                        _prompt_extra),
                    tools=[types.Tool(
                        google_search=types.GoogleSearch())],
                    safety_settings=safety_settings,
                    max_output_tokens=5000,
                    temperature=0.7,
                    thinking_config=types.ThinkingConfig(
                        thinking_budget=2000),
                ),
            )
            _tally_retry_usage(_plumb_resp)
            try:
                _plumb_retry = (_plumb_resp.text or "").strip()
            except Exception:
                _plumb_retry = ""
            # The retry runs WITH search: if it grounded itself,
            # judge it as grounded, or a grounding-gated class
            # re-flags a now-sourced regeneration.
            try:
                _retry_gm = _plumb_resp.candidates[0].grounding_metadata
                if getattr(_retry_gm, "grounding_chunks", None):
                    _plumb_retry_ctx = {"grounded": True}
            except (AttributeError, IndexError, TypeError):
                pass
        except Exception as e:
            log.warning(f"/ask: meta-plumbing retry call failed: {e}")

        # ONE decision function, shared with the harness, so what
        # ships and what gets measured cannot drift apart.
        _bad_sents = _violating_sentences(
            answer, _ask_tool_log, **_vctx)
        answer, _outcome = _resolve_violations(
            answer, _plumb_retry, _ask_tool_log, _strip_sentences,
            retry_ctx=_plumb_retry_ctx, **_vctx)
        if _outcome == "regenerated":
            # The retry's response replaces the draft's, so phase 7
            # rebuilds grounding from the answer that ships, not the
            # one that was thrown away (2026-09-09).
            response = _plumb_resp
            _ask_meta["guards"].append("validate-regenerated")
            log.info(
                "/ask: meta-plumbing FIXED BY REGENERATE — clean on "
                "retry, no strip needed (q=%r)", question[:80])
        elif _outcome == "stripped":
            _ask_meta["guards"].append("validate-strip")
            log.warning(
                "/ask: meta-plumbing STRIP WAS NEEDED — regenerate "
                "failed, excised %d sentence(s): %s (q=%r)",
                len(_bad_sents), [t[:70] for t in _bad_sents][:4],
                question[:80])
        elif _outcome == "shipped":
            _ask_meta["guards"].append("validate-shipped")
            log.error(
                "/ask: meta-plumbing SURVIVED BOTH regenerate and "
                "strip — shipping with hits=%s (q=%r)",
                [v.match for v in _validate_response(
                    answer, _ask_tool_log, **_vctx)][:6],
                question[:80])
    return (_code_images, _tally_retry_usage, answer, response)


async def _ask_04_clean_answer(
    _ask_meta,
    _route_is_factual,
    _tally_retry_usage,
    answer,
    ask_model,
    client,
    profiles_block,
    question,
    safety_settings,
    types
):
    """Phase 4 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.
    None-initialised outputs are assigned only on some paths and
    were never read on the others.
    """
    _raw_answer_pre_clean = None

    # Voice cleanup on the final answer. The pulse-side lint runs
    # at AUDIT->SCRUB; /ask answers ship straight from Gemini to
    # Discord with no scrub pass. Run a mechanical strip for the
    # deterministic violations (em-dash inside sentences, semicolons
    # mid-sentence) and log any other lint hits so we can track them
    # without rewriting natural prose. The 2026-05-30->06-01 ask log
    # had 13+ em-dash hits across the three days; this catches them
    # all at the bot boundary.
    # Snapshot the RAW model output before any cleanup/rewrites —
    # the ask-log records it so QC sees ground truth, not just the
    # post-lint version (2026-06-10 review finding #5).
    _raw_answer_pre_clean = answer
    # with the model's working notes when phase 3 cut any, so the log keeps them
    if _ask_meta.get("plan_leak_raw"):
        _raw_answer_pre_clean = _ask_meta["plan_leak_raw"]
    # Must be bound even on the empty-answer path — the register-
    # rewrite gate below reads it unconditionally (2026-07-05
    # UnboundLocalError: a blank Gemini payload skipped the `if
    # answer:` block, leaving hit_kinds undefined).
    hit_kinds: list[str] = []
    if answer:
        answer, hit_kinds = _clean_voice_violations(answer)
        if "mannerism" in hit_kinds:
            _ask_meta["guards"].append("mannerism:stripped")
        if hit_kinds:
            log.info(
                f"/ask: voice-cleanup hits ({len(hit_kinds)}): "
                f"{sorted(set(hit_kinds))[:8]}"
            )
    # Asker-mockery guard (FACT-gated): a sincere question answered
    # with derision at the asker feeds the same detect→rewrite pass
    # as the other register violations; hard-strip fallback after.
    if answer and _route_is_factual and _asker_mockery_violations(answer):
        hit_kinds.append("asker-mockery")
        log.warning(
            f"/ask: asker-mockery on a FACT question "
            f"(q={question[:80]!r}) — feeding register rewrite"
        )

    # Desk idiom on a FACT answer ("dealer balance sheets", "long-end
    # duration supply", 2026-10-05 audit #12) feeds the same rewrite
    # with the plain meanings (discord_bot/plain_english.py).
    # Not on outline-built stock answers: their quality is fixed in
    # stock_outline.py, not by another rewrite (CLAUDE.md owner rule).
    from discord_bot import plain_english as _plain
    from discord_bot.stock_outline import _STOCK_SHAPES as _OUTLINE_SHAPES
    _jargon = (_plain.find(answer)
               if (answer and _route_is_factual
                   and _ask_meta.get("route_shape") not in _OUTLINE_SHAPES
                   and not _ask_meta.get("stock_body"))
               else {})
    if _jargon:
        hit_kinds.append("jargon")

    # Architecture-leak rewrite. The 2026-06-01 QC caught one shipped:
    # SV asked "what was discussed in chat between 5pm and 9pm est"
    # and the bot returned "Can't pull a clean summary for that
    # specific window — the chat logs available to me don't cover
    # that block of time in enough detail to give you a reliable
    # read on it." Voice lint DETECTS "available to me" / "in enough
    # detail to" / "the chat logs available" but the mechanical pass
    # only strips em-dashes/semicolons — leaked phrases ship. When
    # any 'meta-narration' kind fires, do a one-shot Gemini rewrite
    # with a tiny prompt. No tools, low budget. If the rewrite also
    # leaks (or fails), ship the original — better SOMETHING than
    # blank.
    _register_rewrite_kinds = {
        "meta-narration", "passive-aggressive", "asker-mockery", "jargon"
    } & set(hit_kinds or [])
    if answer and _register_rewrite_kinds:
        _ask_meta["guards"].extend(
            f"register:{k}" for k in sorted(_register_rewrite_kinds)
        )
        log.warning(
            f"/ask: register violation shipped through lint "
            f"({sorted(_register_rewrite_kinds)}, q={question[:80]!r}); "
            f"requesting rewrite"
        )
        try:
            _pa_directive = (
                "Convert any passive-aggressive or condescending "
                "faux-advice construction into a DIRECT statement. KILL "
                "the entire 'maybe if you...' redirect-advice family — "
                "every shape where you tell the target to spend/put/"
                "channel their energy/time/effort/focus elsewhere: "
                "'maybe put that energy into X', 'maybe if you spent "
                "less time on X and more time on Y', 'if you put half "
                "the energy into X', 'maybe focus on X instead of Y'. "
                "Also 'do with that what you will', 'if you say so'. "
                "Don't advise the target to do anything — state the jab "
                "as a fact using the same material. Instead of 'maybe "
                "put that energy into a real trade', say what's true: "
                "'your last five trades were paperhanded exits'. No "
                "sardonic wind-up, no advice framing, no 'maybe'. "
            ) if "passive-aggressive" in _register_rewrite_kinds else ""
            _am_directive = (
                "The asker asked a SINCERE factual question. Remove "
                "every sentence or clause that mocks them for asking "
                "or invents a premise they never stated — 'you're "
                "confusing X with Y', 'stop looking for...', 'that's "
                "you coping'. Keep ALL the factual content. The "
                "answer should read like a knowledgeable trader "
                "answering a colleague, not slapping them. "
            ) if "asker-mockery" in _register_rewrite_kinds else ""
            # SUBJECT MATERIAL (2026-07-17 fix): this rewrite used
            # to receive ONLY the original answer — told to remove
            # the banned register shapes AND keep the length, with
            # no profile to draw on, it invented characterization
            # ("manifestos", "stoic strategist") that belonged to
            # nobody. The subject's dossier is now the only allowed
            # replacement material, and a novel-content check below
            # rejects rewrites that invent anyway.
            _rw_material = (profiles_block or "")[:6000]
            rewrite_prompt = (
                "Rewrite the following Discord bot answer so it sounds "
                "like a trader talking to another trader. Strip ANY "
                "phrase that exposes the bot's internal data access or "
                "limitations — phrases like 'available to me', 'in my "
                "context', 'the chat logs available', 'in enough detail "
                "to', 'I can search', 'my tools'. If the answer is a "
                "decline ('can't pull that one'), keep the decline but "
                "drop the architecture excuse — just say what you don't "
                "have, not why your data layer doesn't have it. "
                + _pa_directive + _am_directive
                + (_plain.directive(_jargon) if "jargon" in _register_rewrite_kinds else "") +
                "Do NOT add any new facts, names, tickers, or numbers. "
                "Every characterization detail in your rewrite must "
                "already appear in the ORIGINAL below or in the SUBJECT "
                "MATERIAL — inventing traits, habits, or behaviors for "
                "the target is a hard failure. If removing a banned "
                "shape leaves a hole, fill it ONLY from the SUBJECT "
                "MATERIAL. Keep the same length, voice, and substance. "
                "Output ONLY the rewritten answer, no preamble.\n\n"
                + (
                    f"SUBJECT MATERIAL (the only allowed source for "
                    f"replacement content):\n{_rw_material}\n\n"
                    if _rw_material else ""
                )
                + "ORIGINAL:\n"
                f"{answer}"
            )
            rewrite_config = types.GenerateContentConfig(
                system_instruction=(
                    "You are a senior trader rewriting another trader's "
                    "message. Be direct, plain-English, no AI tells, no "
                    "self-references to data sources or tools."
                ),
                safety_settings=safety_settings,
                max_output_tokens=1500,
                temperature=0.4,
                thinking_config=types.ThinkingConfig(thinking_budget=512),
            )
            rewrite_resp = await client.aio.models.generate_content(
                model=ask_model,
                contents=[
                    types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=rewrite_prompt)],
                    )
                ],
                config=rewrite_config,
            )
            _tally_retry_usage(rewrite_resp)
            try:
                rewritten = (rewrite_resp.text or "").strip()
            except Exception:
                rewritten = ""
            if rewritten:
                # Re-lint to make sure the rewrite is actually clean.
                # asker-mockery isn't in _clean_voice_violations'
                # vocabulary, so re-check it explicitly.
                rewritten, rewrite_hits = _clean_voice_violations(rewritten)
                if ("asker-mockery" in _register_rewrite_kinds
                        and _asker_mockery_violations(rewritten)):
                    rewrite_hits = list(rewrite_hits or [])
                    rewrite_hits.append("asker-mockery")
                # A plain-English rewrite must drop the terms and keep
                # every number the original stated.
                if "jargon" in _register_rewrite_kinds and (
                        _plain.find(rewritten)
                        or not _plain.keeps_numbers(answer, rewritten)):
                    rewrite_hits = list(rewrite_hits or [])
                    rewrite_hits.append("jargon")
                # Fidelity check: reject a rewrite that invented
                # substance (words traceable to neither the original
                # answer, the dossier, nor the question). Fiction is
                # worse than a weak register — ship the original.
                _novel = _rewrite_novel_ratio(
                    rewritten,
                    f"{answer} {profiles_block or ''} {question or ''} "
                    f"{' '.join(_jargon.values())}",
                )
                if _novel > _REWRITE_NOVEL_MAX_RATIO:
                    _ask_meta["guards"].append("rewrite:novel-rejected")
                    log.warning(
                        f"/ask: register rewrite invented content "
                        f"(novel ratio {_novel:.2f}) — shipping original"
                    )
                elif not (_register_rewrite_kinds & set(rewrite_hits or [])):
                    answer = rewritten
                    log.info("/ask: register rewrite succeeded")
                else:
                    log.warning(
                        "/ask: rewrite still carries a register "
                        "violation — shipping original"
                    )
            else:
                log.warning(
                    "/ask: rewrite returned empty — shipping original"
                )
        except Exception as e:
            log.warning(f"/ask: architecture-leak rewrite call failed: {e}")
    return (_raw_answer_pre_clean, answer)


async def _ask_05_strip_asker_mockery(
    _ask_meta,
    _asker_protected,
    _prompt_extra,
    _round_gm_chunks,
    _route_is_factual,
    _tally_retry_usage,
    answer,
    ask_model,
    asker_display_name,
    asker_username,
    chat_context,
    client,
    contents,
    profiles_block,
    question,
    safety_settings,
    types
):
    """Phase 5 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.
    None-initialised outputs are assigned only on some paths and
    were never read on the others.
    """

    # Asker-mockery hard-strip fallback — regardless of which path
    # the rewrite took, mockery at a sincere asker never ships. The
    # strip is sentence-level so the factual core survives.
    if answer and _route_is_factual:
        _mock_residual = _asker_mockery_violations(answer)
        if _mock_residual:
            _ask_meta["guards"].append("asker-mockery-strip")
            _stripped_am = _strip_sentences(answer, _mock_residual)
            if _stripped_am.strip():
                answer = _stripped_am
                log.warning(
                    f"/ask: hard-stripped {len(_mock_residual)} "
                    f"asker-mockery sentence(s)"
                )
        # Jab strip (2026-07-27 planets sarcasm) — roast material
        # tacked onto a sincere factual answer. Same strip pattern
        # as mockery; only fires when a factual remainder survives.
        _jab_residual = _fact_jab_sentences(answer)
        if _jab_residual:
            _stripped_jab = _strip_sentences(answer, _jab_residual)
            if _stripped_jab.strip():
                answer = _stripped_jab
                _ask_meta["guards"].append("fact-jab-strip")
                log.warning(
                    f"/ask: hard-stripped {len(_jab_residual)} "
                    f"jab sentence(s) from FACT answer"
                )

    # Clapback fidelity guard (2026-07-29, BANTER-gated, ungrounded
    # only). Distinctive claims must trace to the ASKER's own
    # material — co-loaded dossiers in multi-party threads are the
    # cross-attribution source (kyle got ZHawk's XSP trade, Austin,
    # and Excel material); grounded banter may legitimately cite
    # the web. The offending sentences are stripped (never rewritten,
    # 2026-10-30); a gutted answer becomes a disengage line on a hostile
    # exchange, the move the prompt prescribes when the receipts run dry.
    _fid_material = ""
    if (answer and not _route_is_factual and not _round_gm_chunks
            and _is_clapback_shaped(answer)):
        # Scope the pool to whoever the roast is ABOUT. On a
        # third-party question the subject's receipts are the correct
        # ones and the asker's are irrelevant; scoping to the asker
        # flagged correct material and could not see the actual
        # cross-attribution case the guard exists to catch.
        _fid_subjects = _roast_subjects(
            question, profiles_block, asker_username, asker_display_name,
        )
        _fid_subject = _fid_subjects[0] if _fid_subjects else None
        if _fid_subjects:
            # Union over EVERY tagged member. "@Tulch vs @Monsoon, who
            # is worse" legitimately draws on both dossiers, and
            # scoping to one would flag the other's correct receipts.
            # The tradeoff is explicit: this cannot detect a swap
            # BETWEEN two people the question named, because both
            # pools are in scope. It still catches material belonging
            # to an uninvolved member or to nobody, which is the
            # cross-attribution shape the guard was built for.
            _fid_disp, _fid_uname = _fid_subjects[0]
            _fid_material = "\n".join(
                _member_material_surface(
                    profiles_block, chat_context, u, d, question,
                )
                for d, u in _fid_subjects
            )
            _ask_meta["fidelity_scope"] = "subject:" + ",".join(
                u for _d, u in _fid_subjects
            )
        else:
            _fid_disp, _fid_uname = asker_display_name, asker_username
            _ask_meta["fidelity_scope"] = "asker"
            _fid_material = _member_material_surface(
                profiles_block, chat_context, _fid_uname, _fid_disp,
                question,
            )
        _fid_viol = _clapback_fidelity_violations(answer, _fid_material)
        # Lowercase personal details are where the wrong-facts
        # complaints live, and the token check above is blind to
        # them (2026-08-25: an entire roast produced ZERO checkable
        # tokens while inventing "pontoon"). Provenance rule: a
        # distinctive word that appears in NEITHER the subject's
        # material NOR the prompt's own context was invented.
        # Recorded in the meta only: a false positive must never strip
        # or mangle an answer.
        _fid_invented = _invented_personal_details(
            answer, _fid_material, question, chat_context or "",
        )[:6]
        if _fid_invented:
            _ask_meta["invented_details"] = _fid_invented
        if _fid_viol:
            _ask_meta["guards"].append("clapback-fidelity")
            _fid_who = (
                f"{_fid_disp} ({_fid_uname})" if _fid_subject
                else "the asker"
            )
            log.warning(
                f"/ask: clapback carries material not belonging to "
                f"{_fid_who} ({_fid_viol[:6]}) — stripping"
            )
            # Strip, never rewrite (2026-10-30 audit A12): the rewrite that
            # ran here regenerated the roast without the draft and put
            # Wock's line in Monsoon's mouth, a swap the draft did not have.
            from discord_bot.guard_floor import gutted as _gutted
            # The invented-detail signal is fuzzy and only labels the turn
            # (`invented_details` in the meta); it never strips.
            _bad = [
                s for s in _split_sentences(answer)
                if _clapback_fidelity_violations(s, _fid_material)
            ]
            _stripped_f = _strip_sentences(answer, _bad)
            if _stripped_f.strip() and not _gutted(answer, _stripped_f):
                answer = _stripped_f
                _ask_meta["guards"].append("clapback-fidelity-strip")
                log.warning(
                    f"/ask: stripped {len(_bad)} "
                    f"non-asker sentence(s) from clapback"
                )
            elif _is_hostile_exchange(question):
                answer = "you done?"
                _ask_meta["guards"].append("clapback-fidelity-disengage")
                log.warning(
                    "/ask: whole clapback was non-asker material — disengaging"
                )
            else:
                # The disengage line is a response to an ATTACK. On a
                # benign question it reads as the bot being hostile for no
                # reason (2026-08-25). Re-ask plainly, with no personal
                # material, instead.
                _ask_meta["guards"].append("clapback-fidelity-plain-retry")
                log.warning(
                    "/ask: fidelity strip emptied a NON-hostile answer — plain re-ask"
                )
                try:
                    _plain = await client.aio.models.generate_content(
                        model=ask_model,
                        contents=[types.Content(
                            role="user",
                            parts=[types.Part.from_text(text=(
                                "Answer this plainly and usefully. No jokes "
                                "about the asker, no jabs, no personal "
                                "material — just the answer.\n\n"
                                + question[:4000]
                            ))],
                        )],
                        config=types.GenerateContentConfig(
                            system_instruction=(
                                _build_runtime_system_instruction(_prompt_extra)
                            ),
                            safety_settings=safety_settings,
                            max_output_tokens=2000,  # 800 cut the sentence off in two live runs
                            temperature=0.3,
                            thinking_config=types.ThinkingConfig(thinking_budget=256),
                        ),
                    )
                    _tally_retry_usage(_plain)
                    _pa = (_plain.text or "").strip()
                    if _pa:
                        _pa, _ = _clean_voice_violations(_pa)
                    answer = _pa or answer
                except Exception as e:
                    log.warning(f"/ask: plain re-ask failed: {e}")

    # Ledger check on claims about a member's trading (2026-09-18/19).
    # The prompt bound the P&L half from 2026-08-20 and the model
    # skipped it: it told the room a member's existence was "blowing up
    # accounts on weekly options" on a day his log carried +234% and
    # +208% closes, and it pinned another member's MSTR puts on someone
    # who has never traded MSTR. Detection is pure; the ledger reads
    # happen once, off the event loop.
    try:
        _members = _profile_member_ids(profiles_block) if answer else {}
        _cands = []
        if _members:
            # Subject comes from the question's named members only, never
            # from the chat window: a sentence naming nobody must not
            # pick up everyone the room mentioned (2026-09-19 review).
            _subj_surfaces = []
            for _d, _u in _roast_subjects(
                    question, profiles_block, asker_username,
                    asker_display_name):
                _subj_surfaces.extend([_d, _u])
            _cands = _pnl_claims.claim_candidates(
                answer, _members, subject_surfaces=_subj_surfaces)
        if _cands:
            _stats = await asyncio.to_thread(
                _member_ledger_stats, {c["user_id"] for c in _cands})
            _bad_loss, _bad_pos = _pnl_claims.judge_candidates(_cands, _stats)
        else:
            _bad_loss, _bad_pos = [], []
        # A protected asker gets the same strip: the claim goes and
        # nothing replaces it (2026-09-19 review, 2026-10-30).
        if (_bad_loss or _bad_pos) and _asker_protected:
            _ask_meta["guards"].append("pnl-ledger:protected-neutral")
        if _bad_loss:
            _ask_meta["guards"].append(
                "pnl-ledger:" + ",".join(c["surface"] for c in _bad_loss[:4]))
            log.warning(
                "/ask: answer claims a losing record the ledger contradicts "
                f"({[(c['surface'], c['wins']) for c in _bad_loss[:4]]}) "
                f"— stripping (q={question[:60]!r})")
        if _bad_pos:
            _ask_meta["guards"].append(
                "pnl-position:" + ",".join(
                    f"{b['surface']}/{b['ticker']}" for b in _bad_pos[:4]))
            log.warning(
                "/ask: answer puts a position on someone whose log lacks it "
                f"({[(b['surface'], b['ticker']) for b in _bad_pos[:4]]}) "
                f"— stripping (q={question[:60]!r})")
        if _bad_loss or _bad_pos:
            # Strip, never rewrite (2026-10-30 audit, design note 2).
            _pnl_text = _pnl_claims.strip_claims(answer, _bad_loss, _bad_pos)
            if _pnl_text:
                answer = _pnl_text
                _ask_meta["guards"].append("pnl-ledger:stripped")
            else:
                answer = "→ Their trade log doesn't show that."
                _ask_meta["guards"].append("pnl-ledger:emptied")
    except Exception as _pe:
        log.warning(f"/ask: ledger claim check failed (non-fatal): {_pe}")
    return (answer,)


async def _ask_06_roast_subject_guards(
    _analysis_extra,
    _ask_meta,
    _asker_protected,
    _prior_bot_answer_texts,
    _prompt_extra,
    _round_gm_chunks,
    _route_is_factual,
    _tally_retry_usage,
    answer,
    ask_model,
    asker_display_name,
    asker_username,
    chat_context,
    client,
    contents,
    profiles_block,
    question,
    safety_settings,
    types
):
    """Phase 6 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.
    None-initialised outputs are assigned only on some paths and
    were never read on the others.
    """

    # Subject-naming guard (BANTER-gated, third-party roasts only).
    # 2026-08-12: SV asked "is @Tulch still the donkey of the room?"
    # and the reply ran "a guy whose entire member alert ledger...",
    # "give him a week...". Every claim was correctly Tulch's, but the
    # roast never said whose they were, and the room read it as the
    # bot talking about the wrong person. In a fast thread where the
    # bot's reply quotes the ASKER's message, an unnamed "him" has
    # nothing anchoring it to the subject.
    #
    # Since 2026-10-30 the name is put in front in code; nothing else
    # in the reply changes. Ambiguous attribution is a readability
    # problem, and a guard that rewrites correct roasts to fix
    # presentation is how pnl-monotone vandalized a factual answer
    # (2026-08-04).
    # NOT gated on _is_clapback_shaped. That heuristic is the right
    # gate for the fidelity guard, which polices receipts inside a
    # clapback, and the wrong one here: it returns False for the
    # 2026-08-12 Tulch answer, so a naming guard behind it could not
    # fire on the case it was built for. The condition below is
    # narrower and needs no shape heuristic — prose (not the
    # arrow-bullet fact format) that talks ABOUT a third party in the
    # third person and never says who.
    #
    # Measured across all 467 logged answers: 9 replies are
    # third-person prose about a third party, and 4 of them (44%)
    # never name the subject, including the one that drew the
    # complaint. Under the old clapback gate only 1 of those 4 was
    # even visible.
    if (answer and not _route_is_factual and not _round_gm_chunks
            and not answer.lstrip().startswith("→")):
        _nm_subjects = _roast_subjects(
            question, profiles_block, asker_username, asker_display_name,
        )
        _nm_subject = _nm_subjects[0] if _nm_subjects else None
        # Seam counter, NOT a guard (2026-08-27 review, session 1):
        # the "what about him?" shape — a BANTER turn whose subject
        # resolution found nobody while the question refers to
        # someone in the third person. The answer then draws on the
        # ASKER's material by default, which is the misscoping the
        # Tulch incident documented. No behavior change here: a
        # month of counts decides whether this seam deserves a
        # guard or is theoretical.
        if _nm_subject is None and _THIRD_PERSON_REF_RE.search(
                question or ""):
            log.info(
                f"/ask seam:pronoun-subject-miss — BANTER, no "
                f"resolvable subject, third-person pronoun in "
                f"question (q={question[:80]!r})"
            )
        if _nm_subject:
            _nm_disp, _nm_uname = _nm_subject
            # Naming ANY tagged member anchors the reply. A comparison
            # answer that names one of the two is not ambiguous.
            _named = any(
                re.search(rf"\b{re.escape(h)}\b", answer, re.I)
                for d, u in _nm_subjects for h in (d, u) if len(h) >= 3
            )
            if not _named and _THIRD_PERSON_REF_RE.search(answer):
                # The name goes in front, in code (2026-10-30 audit,
                # design note 2): the rewrite that ran here regenerated
                # the reply without the draft, so "change NOTHING else"
                # could not hold.
                answer = f"**{_nm_disp}:** {answer.lstrip()}"
                _ask_meta["guards"].append("subject-unnamed")
                log.info(f"/ask: third-party roast never named {_nm_disp}; name added")

    # Seam counter, NOT a guard (2026-08-27 review, session 1): a
    # FACT-routed answer that names a member from WHO'S TALKING.
    # Factual answers should be about the world, not the room;
    # member material surfacing in one is the profile-confusion
    # seam with no guard on it. Log-only — same month-of-counts
    # test as the pronoun seam before anyone builds enforcement.
    if answer and _route_is_factual and profiles_block:
        try:
            _seam_named = []
            for _sd, _su in _member_handles_in_profiles(profiles_block):
                for _h in (_sd, _su):
                    if not _h or _h.lower() in (
                            (asker_username or "").lower(),
                            (asker_display_name or "").lower()):
                        continue
                    _pat = (rf"@{re.escape(_h)}\b" if len(_h) < 3
                            else rf"\b{re.escape(_h)}\b")
                    if re.search(_pat, answer, re.I):
                        _seam_named.append(_sd)
                        break
            if _seam_named:
                log.info(
                    f"/ask seam:fact-names-member — FACT answer "
                    f"names {sorted(set(_seam_named))[:4]} "
                    f"(q={question[:80]!r})"
                )
        except Exception:
            pass

    # Roast-recycle guard (BANTER-gated) — a roast that remixes the
    # same hooks as a prior answer to this asker reads as "doesn't
    # know you or how to insult you." The sentences carrying the
    # recycled hooks are stripped when enough of the answer is left;
    # otherwise the original ships (repetition is weak, not dangerous).
    # The rewrite that ran here until 2026-10-30 rebuilt the jab from
    # the dossier and could pin material on the wrong person (audit
    # design note 2).
    # `not _analysis_extra`: a room-ranking question routes
    # LOCAL/BANTER; an analysis is not a roast.
    # `_is_clapback_shaped(answer)`: the BANTER route is NOT proof
    # the answer is a roast — the router misroutes factual questions
    # to BANTER regularly (citadel 07-30, Boeing + earnings calendar
    # 08-03). An answer must actually address the asker in second
    # person before this guard may touch it.
    # `not _asker_protected`: a protected asker's answer is left alone.
    from discord_bot.guard_floor import gutted as _gutted
    if (answer and not _route_is_factual and not _analysis_extra
            and not _asker_protected
            and _is_clapback_shaped(answer)
            and _prior_bot_answer_texts):
        _recycled = _recycled_roast_hooks(answer, _prior_bot_answer_texts)
        if len(_recycled) >= _RECYCLE_HOOK_MIN:
            _ask_meta["guards"].append("roast-recycle")
            _rr_bad = [s for s in _split_sentences(answer)
                       # hooks are stems: "torch" matches "torched"
                       if any(re.search(r"\b" + re.escape(h), s, re.I)
                              for h in _recycled)]
            _rr_answer = _strip_sentences(answer, _rr_bad)
            if _rr_answer.strip() and not _gutted(answer, _rr_answer):
                answer = _rr_answer
                _ask_meta["guards"].append("roast-recycle:stripped")
            log.warning(
                f"/ask: roast recycles {len(_recycled)} hooks from a "
                f"prior answer to this asker ({', '.join(_recycled[:6])})"
            )
    # Verbatim-span repeat (2026-09-19). Not gated on clapback shape:
    # the answers that repeated were RANKINGS, which carry no clapback
    # shape. Recorded only since 2026-11-09: in a 60-day replay none of
    # its changes helped and three hurt (the AMD line cut from "give me
    # amd, qcom, arm earnings expectations", a 217-word answer cut to 25).
    # A figure or a schedule the room heard before is often still the
    # right answer, and the check cannot tell that from a recycled joke.
    _span_pool = (_prior_bot_answer_texts
                  if (answer and not _route_is_factual
                      and not _analysis_extra) else [])
    if _span_pool:
        _span = (_repeated_span(answer, _span_pool)
                 or _repeated_joke(answer, _span_pool))
        if _span:
            _ask_meta["guards"].append("repeat-span")
            log.warning(
                f"/ask: answer repeats a span the room already heard ({_span[:70]!r})")

    return (answer,)


async def _ask_07_validation_ladder(
    _analysis_extra,
    _ask_meta,
    _ask_tool_trace,
    _asker_protected,
    _prompt_extra,
    _round_gm_chunks,
    _route_is_factual,
    _tally_retry_usage,
    answer,
    ask_model,
    client,
    contents,
    needs_web,
    profiles_block,
    question,
    response,
    safety_settings,
    types,
    user_content
):
    """Phase 7 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.
    None-initialised outputs are assigned only on some paths and
    were never read on the others.
    """
    grounding_metadata = None

    # P&L-monotone check (BANTER-gated) — "your roasts need to
    # target more personal stuff than trading money losses cuz it's
    # just lame and repetitive" (user, 2026-07-10). Recorded, not
    # rewritten (2026-10-30 audit, design note 2): the rewrite was asked
    # for personal color while it received no profile, so its only
    # source was invention, and nothing checked what it added.
    if (answer and not _route_is_factual and not _analysis_extra
            and not _asker_protected
            and profiles_block
            and _is_clapback_shaped(answer)
            and _roast_is_pnl_monotone(answer, profiles_block)):
        _ask_meta["guards"].append("pnl-monotone")
        log.info(f"/ask: P&L-monotone roast (q={question[:80]!r})")

    grounding_metadata = None
    try:
        grounding_metadata = response.candidates[0].grounding_metadata
    except (AttributeError, IndexError, TypeError):
        pass
    if not _grounding_has_sources(grounding_metadata) and _round_gm_chunks:
        # The final text turn carries no gm, but an earlier round of
        # the tool loop searched — that evidence grounds this answer
        # (and feeds the sources footer). Dedup chunks by URI.
        _seen_uris: set[str] = set()
        _merged = []
        for ch in _round_gm_chunks:
            uri = getattr(getattr(ch, "web", None), "uri", None) or id(ch)
            if uri in _seen_uris:
                continue
            _seen_uris.add(uri)
            _merged.append(ch)
        grounding_metadata = SimpleNamespace(grounding_chunks=_merged)
        log.info(
            f"/ask: grounding recovered from earlier tool-loop round(s) "
            f"({len(_merged)} chunk(s)) — final turn had none"
        )

    # Grounding backstop — structural enforcement of "Type 1 needs a
    # source." If the answer asserts market-fact specifics yet
    # nothing grounded it (no Google grounding, no data tool), force
    # ONE SEARCH-ONLY retry; if that STILL doesn't ground, append a
    # hedge so the unverified specifics aren't presented as fact.
    #
    # SEARCH-ONLY is the load-bearing detail (2026-06-19 fix). Gemini
    # grounding is discretionary, and when google_search rides in the
    # same request as the bot's function tools, the model routinely
    # skips search and answers from priors — which is the
    # confabulation. The earlier version of this retry re-sent ALL
    # the function tools, so it did the exact same thing and fell
    # straight through to the hedge: it confirmed it hadn't searched
    # rather than actually searching. Stripping the function tools so
    # Google Search is the ONLY move makes grounding fire for real,
    # so the retry returns a verified answer and the hedge becomes
    # rare (only when the web genuinely has nothing). The backstop
    # only fires on MARKET-FACT shapes where no tool fired on pass 1,
    # so losing the function tools on retry costs nothing.
    _ground_trigger_shape = _is_ungrounded_market_fact(
        answer, grounding_metadata, _ask_tool_trace,
        context=user_content,
    )
    _ground_trigger_web = _ungrounded_web_specifics(
        answer, grounding_metadata, needs_web,
        is_opinion=_is_opinion_request(question),
    )
    # Calendar-slate questions trigger on question shape, not answer
    # shape — a ticker-and-times slate carries no factual-specific
    # markers the other two nets can see (2026-07-20 terlin). Any
    # data tool firing counts as a source, same as the market-shape
    # net.
    _ground_trigger_calendar = (
        _is_calendar_question(question)
        and not _grounding_has_sources(grounding_metadata)
        and not _trace_has_source(_ask_tool_trace)
    )
    # One rule for all three nets (2026-11-09): a draft whose every figure
    # is in the turn's own data is not re-run. The turn's own data is what
    # code supplied: tool payloads, injected blocks, sandbox output and the
    # bot's own message the asker replied to. Never the asker's words or a
    # quoted member: "is it true TSLA delivered 500,000?" answered "yes,
    # 500,000" would otherwise skip the search (code review). The web net's
    # exemption of 2026-10-05 (a tool returned data and every figure is in
    # the full evidence, prior answers included) still holds alongside.
    from discord_bot.fantasy_guard import _bot_parent
    # A question about why something moved, in a turn where no news search
    # ran (a fund, an index, a coin) or one did not come back: the draft's
    # figures are the price feed's, and a price is no source for a cause.
    # The search is forced whatever the figures match (2026-11-20: "what
    # happened with CRWD and ZS after hours" stood down here and posted a
    # made-up cause). Not when the search ran and found nothing: that is
    # the answer, and move_cause posts it.
    from discord_bot.data_footer import _FALLBACK_PREFIXES as _no_answer
    _cause_unsourced = bool(
        (_ask_meta.get("move_cause") or {}).get("needs_search")
        and answer and not answer.lstrip().startswith(_no_answer)
        and not _grounding_has_sources(grounding_metadata))
    if _cause_unsourced:
        _ground_trigger_web = True
    # A factual draft that says something does not exist ("there's no real
    # news about ...", "holds no stake") when nothing the turn fetched says
    # so and no search ran: the search is forced, whatever the figures
    # match (2026-11-29 audit A1: a member's news story was called made up
    # with no search behind it, and the Wall Street Journal had it). Such a
    # draft carries no figure, so the own-data rule below always let it by.
    _denial_unsourced = False
    try:
        # a web question only: a chat recap saying "no news came up" is about
        # the room, and a search would replace it with the web's answer
        if (answer and _route_is_factual and needs_web
                and not _grounding_has_sources(grounding_metadata)):
            from discord_bot import absence_claims as _abs_net
            _denial_unsourced = bool(_abs_net.check(answer, _ask_evidence_text(
                contents, response, "", user_content, chat=False))[1])
    except Exception as _dne:
        log.warning(f"/ask: denial check before the search failed (non-fatal): {_dne}")
    if _denial_unsourced:
        _ground_trigger_web = True
        _ask_meta["guards"].append("grounding:denial")
    if ((_ground_trigger_web or _ground_trigger_shape or _ground_trigger_calendar)
            and not _cause_unsourced and not _denial_unsourced
            and (_draft_on_own_data(answer, _ask_evidence_text(
                    contents, response, _bot_parent(question), user_content, chat=False))
                 or (_ground_trigger_web and _tool_sourced(
                     answer, _ask_tool_trace,
                     _ask_evidence_text(contents, response, question, user_content))))):
        _ground_trigger_web = _ground_trigger_shape = _ground_trigger_calendar = False
        _ask_meta["guards"].append("grounding:tool-sourced")
    # A turn whose data tools answered keeps its draft (2026-12-01, audit run
    # 14 A5, A12, A20). The search-only retry replaced drafts built on the
    # turn's own data with web pages: an ACCH one-week return from the price
    # tool with a web page's, a fetched ICP price with a web range, an
    # earnings slate rebuilt from Google in 80 seconds. 23 of the 42 logged
    # replacements since 09-01 had a data tool answer first. Now such a draft
    # stays when it is built on that data (more of its figures are in the
    # turn's own data than not) and the lines carrying a figure nothing supplied can
    # be cut here without gutting it. Own data is what `_draft_on_own_data`
    # reads: tool payloads, code-built blocks and the bot's own message
    # being replied to, never chat or the asker's figures. The retry still
    # runs for a cause or a denial with nothing behind it, and when the cut
    # would leave too little.
    if ((_ground_trigger_web or _ground_trigger_shape or _ground_trigger_calendar)
            and not _cause_unsourced and not _denial_unsourced and answer
            and _data_tool_answered(_ask_tool_trace)):
        try:
            _kept = _keep_tool_draft(answer, _ask_evidence_text(
                contents, response, _bot_parent(question), user_content, chat=False))
            if _kept is not None:
                _ask_meta["pre_retry_draft"] = answer
                answer, _cut = _kept
                _ground_trigger_web = _ground_trigger_shape = _ground_trigger_calendar = False
                _ask_meta["guards"].append(f"grounding:kept-tool-draft:{_cut}")
        except Exception as _kpe:
            log.warning(f"/ask: tool-draft keep check failed (non-fatal): {_kpe}")
    # Only when the clock is the whole question: "is KRX open and why is
    # Samsung down" still needs the search for its second half (code review
    # 2026-10-26).
    from discord_bot.ask_router import asker_text as _wc_asker
    if (_ask_meta.get("world_clock") and (_ground_trigger_web or _ground_trigger_shape)
            and not re.search(r"\b(?:why|news|happened|reason|headlines?|what\s+caused)\b",
                              _wc_asker(question) or question, re.I)):
        # Times and open/closed status came from the computed world clock; a
        # search-only retry replaced a correct "KRX is open" with "closed"
        # (2026-10-26 audit A8).
        _ground_trigger_web = _ground_trigger_shape = False
        _ask_meta["guards"].append("grounding:world-clock")
    # Under a drawn chart the words are about its figures, which code fetched:
    # a web search must not rewrite them (2026-12-29, 2026-12-30: two charts
    # were posted under text written after they were drawn).
    # chart_tool.settle checks the figures instead.
    if getattr(_ask_meta.get("chart"), "png", None) and (
            _ground_trigger_shape or _ground_trigger_web or _ground_trigger_calendar):
        _ground_trigger_shape = _ground_trigger_web = _ground_trigger_calendar = False
        _ask_meta["guards"].append("grounding:chart-drawn")
    if answer and (_ground_trigger_shape or _ground_trigger_web
                   or _ground_trigger_calendar):
        _ground_trigger_name = (
            "web-routed" if _ground_trigger_web
            else "market-shape" if _ground_trigger_shape
            else "calendar"
        )
        _ask_meta["guards"].append("grounding:" + _ground_trigger_name)
        # the draft the retry may replace, for the ledger (worker only)
        _ask_meta["pre_retry_draft"] = answer
        log.warning(
            f"/ask: ungrounded answer (q={question[:80]!r}, "
            f"trigger={_ground_trigger_name})"
            f" — forcing a search-only retry"
        )
        # Price backstop-fetch (2026-07-27 ORCL contradiction).
        # The forced retry strips the function tools, so an answer
        # asserting a live price could only ever be hedged, never
        # corrected — and banter passes never call the tool on
        # their own. Fetch the asserted tickers deterministically
        # and inject the live numbers; the tool trace entry also
        # lets the retry-acceptance check count this as a source.
        _price_injected = False
        _price_symbols = _answer_price_tickers(answer)
        if _price_symbols:
            try:
                _price_result = await _execute_market_price(
                    {"symbols": _price_symbols}
                )
                if (isinstance(_price_result, dict)
                        and _price_result.get("status") == "ok"):
                    _ask_tool_trace.append({
                        "tool": "lookup_market_price",
                        "args": {"symbols": str(_price_symbols)[:80]},
                        "status": "backstop-fetch",
                        "result_chars": len(str(_price_result)),
                        "figs": _trace_figs(_price_result), "src": _trace_src(_price_result),
                        "excerpt": _trace_excerpt(_price_result),
                    })
                    contents.append(types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=(
                            "[LIVE PRICE DATA — system-fetched "
                            "because your draft asserted price "
                            "levels no tool sourced]\n"
                            + str(_price_result)[:4000]
                            + "\nUse ONLY these numbers for any "
                            "price/level/percent-move claim in "
                            "your rewrite; drop any price this "
                            "data does not cover. If the data "
                            "contradicts your draft's claim about "
                            "what a ticker is doing, the data "
                            "wins — including any claim you made "
                            "about the asker being wrong."
                        ))],
                    ))
                    _price_injected = True
                    _ask_meta["guards"].append("price-backstop-fetch")
                    log.info(
                        f"/ask: price backstop-fetch injected live "
                        f"data for {_price_symbols}"
                    )
            except Exception as ppe:
                log.warning(
                    f"/ask: price backstop-fetch failed "
                    f"(non-fatal): {ppe}"
                )
        try:
            forced_contents = list(contents) + [
                types.Content(role="user", parts=[types.Part.from_text(
                    text=(
                        "[GROUNDING REQUIRED] Your previous draft stated "
                        "specific facts — numbers, dates, counts, figures, "
                        "price targets, a company's market cap or bed/unit "
                        "count, a contract or unlock schedule — WITHOUT "
                        "consulting any source. Do NOT answer a specific "
                        "from memory or by extrapolating from a pasted "
                        "document. Google Search is now your ONLY tool: "
                        "verify each specific against a real result before "
                        "stating it. If a specific isn't in the search "
                        "results, say you couldn't verify it — never invent "
                        "a date, count, ticker, level, or figure to fill "
                        "the gap."
                    ),
                )])
            ]
            # SEARCH-ONLY tool config — no function tools, so the model
            # has nothing to route to except Google Search.
            forced_config = types.GenerateContentConfig(
                system_instruction=_build_runtime_system_instruction(_prompt_extra),
                tools=[types.Tool(google_search=types.GoogleSearch())],
                safety_settings=safety_settings,
                max_output_tokens=5000,
                temperature=0.3,
                thinking_config=types.ThinkingConfig(thinking_budget=2000),
            )
            forced_resp = await client.aio.models.generate_content(
                model=ask_model,
                contents=forced_contents,
                config=forced_config,
            )
            _tally_retry_usage(forced_resp)
            try:
                forced_answer = (forced_resp.text or "").strip()
            except Exception:
                forced_answer = ""
            forced_gm = None
            try:
                forced_gm = forced_resp.candidates[0].grounding_metadata
            except (AttributeError, IndexError, TypeError):
                pass
            _retry_still_ungrounded = (
                # Trace includes the price backstop-fetch when it
                # ran — a retry built on injected live data counts
                # as tool-sourced, same as if the model had called
                # lookup_market_price itself.
                _is_ungrounded_market_fact(
                    forced_answer, forced_gm, _ask_tool_trace,
                    context=user_content,
                )
                or _ungrounded_web_specifics(
                    forced_answer, forced_gm, needs_web,
                    is_opinion=_is_opinion_request(question),
                )
                # A calendar retry that again skipped search is still
                # a memory slate — don't accept it as "hedged"; let
                # it fall through to the bare probe.
                or (_ground_trigger_calendar
                    and not _grounding_has_sources(forced_gm))
            )
            if forced_answer and _grounding_has_sources(forced_gm):
                answer = forced_answer
                response = forced_resp
                grounding_metadata = forced_gm
                _ask_meta["ground_retry"] = "in-voice:grounded"
                log.info("/ask: grounded retry succeeded")
            # Checked before the hedged retry (2026-09-28): a search-only
            # retry that cannot find league or calendar data says it
            # "couldn't verify", and that used to replace an answer whose
            # figures all came from a tool payload.
            # not for an unsourced cause: its figures are the price feed's,
            # and the draft's reason still has nothing behind it
            elif not _cause_unsourced and _tool_sourced(answer, _ask_tool_trace, _ask_evidence_text(
                    contents, response, question, user_content)):
                # Google found nothing, but a data tool did: every
                # figure in the answer is in a payload the turn saw.
                # Keep the answer, no hedge (2026-09-17).
                _ask_meta["ground_retry"] = "in-voice:tool-sourced"
                log.info(
                    "/ask: retry stayed ungrounded but every figure is in "
                    "a tool payload; kept the answer without the hedge"
                )
            elif forced_answer and not _retry_still_ungrounded:
                # Retry dropped the unverifiable specifics (e.g. said
                # "couldn't verify") — or rebuilt its price claims on
                # the injected live data. Either is the honest
                # outcome; the label records which.
                answer = forced_answer
                response = forced_resp
                grounding_metadata = forced_gm
                _ask_meta["ground_retry"] = (
                    "in-voice:price-tool" if _price_injected
                    else "in-voice:hedged"
                )
                log.info(
                    "/ask: grounded retry accepted "
                    f"({_ask_meta['ground_retry']})"
                )
            elif not needs_web:
                # Stage 2 is SKIPPED for LOCAL-routed questions. The
                # probe's whole mechanism — strip all context so
                # searching becomes the only move — is wrong when the
                # answer CAME FROM context: a LOCAL/BANTER question
                # full of room referents becomes a nonsense web query
                # (2026-07-16 Cemini: the probe Googled "omniwiz ...
                # rope and his ladder", grounded a literature page
                # about executioners, and its refusal replaced an
                # excellent in-voice GLW read). The in-voice retry
                # above already attempted grounding WITH context;
                # failing that, hedge and keep the answer.
                # Banter keeps no hedge: a roast's specifics come from
                # the profiles and the chat, which no web source can
                # confirm, and a data warning under a joke reads as
                # broken (2026-10-01, the spockbones/Monsoon roast).
                from discord_bot import data_footer as _df_h
                if not _route_is_factual and not _df_h.figures(answer):
                    _ask_meta["ground_retry"] = "banter(local-skip)"
                else:
                    answer = answer.rstrip() + _UNVERIFIED_HEDGE
                    _ask_meta["ground_retry"] = "hedged(local-skip)"
                log.warning(
                    "/ask: LOCAL-routed answer failed grounding retry "
                    "— skipped the context-blind bare probe, kept "
                    "in-voice answer + hedge"
                )
            elif _is_context_dependent(question):
                # Stage 2 is SKIPPED for context-dependent follow-ups.
                # The bare probe strips all conversation history, so a
                # question that references the live thread ("give us 5
                # from THERE", "what's ITS Q3 number") loses its
                # antecedent and the probe answers a different,
                # unanswerable question — 2026-07-13: kloh asked for 5
                # names "from there" (the OTE report discussed seconds
                # earlier) and the probe, context-blind, replied "I
                # cannot verify the existence of the report you
                # mentioned." It didn't refuse; it forgot, by design.
                # Keep the context-aware in-voice answer and hedge.
                answer = answer.rstrip() + _UNVERIFIED_HEDGE
                _ask_meta["ground_retry"] = "hedged(context-dep-skip)"
                log.warning(
                    "/ask: context-dependent follow-up — skipped the "
                    "context-blind bare probe, kept in-voice answer + "
                    "hedge"
                )
            else:
                # Stage 2 — BARE PROBE. Diagnosis from the 2026-07-08
                # hedge batch (Toy Story / market-down / Netflix): even
                # SEARCH-ONLY passes skip the discretionary search when
                # the request carries the full 8-10K-char room prompt +
                # persona — the model answers from that context and its
                # priors instead. The probe strips EVERYTHING except the
                # question: no profiles, no chat, no persona. With
                # nothing to answer from, searching becomes the path of
                # least resistance. Dry output is fine — this path only
                # runs for self-contained fact questions (context-
                # dependent ones took the skip branch above), where
                # correct-and-plain beats in-voice-but-unverified.
                _probe_ok = False
                _probe_state = "error"  # overwritten below on a response
                try:
                    probe_q = (
                        question.strip()[-600:]
                        + _probe_topic_capsule(question, answer)
                    )
                    probe_resp = await client.aio.models.generate_content(
                        model=ask_model,
                        contents=[types.Content(
                            role="user",
                            parts=[types.Part.from_text(text=(
                                "Verify with Google Search and answer "
                                "concisely (1-4 short sentences or "
                                "bullets): " + probe_q
                            ))],
                        )],
                        config=types.GenerateContentConfig(
                            system_instruction=(
                                "You are a fact-checking search agent. "
                                "Your FIRST action MUST be a Google "
                                "Search query — produce no answer text "
                                "before searching, and never answer "
                                "from memory alone. State only what the "
                                "results support; name anything you "
                                "could not verify. Plain prose, no "
                                "em-dashes."
                            ),
                            tools=[types.Tool(
                                google_search=types.GoogleSearch())],
                            safety_settings=safety_settings,
                            max_output_tokens=1000,
                            temperature=0.1,
                            # 1024: at 512 the model sometimes answered
                            # from priors without planning a search
                            # (07-09: probe converted only 1 of 4).
                            thinking_config=types.ThinkingConfig(
                                thinking_budget=1024),
                        ),
                    )
                    _tally_retry_usage(probe_resp)
                    try:
                        probe_answer = (probe_resp.text or "").strip()
                    except Exception:
                        probe_answer = ""
                    probe_gm = None
                    try:
                        probe_gm = (
                            probe_resp.candidates[0].grounding_metadata
                        )
                    except (AttributeError, IndexError, TypeError):
                        pass
                    _probe_state = "no-ground"
                    if probe_answer and _probe_is_refusal(probe_answer):
                        # A "grounded" I-cannot-verify is not an
                        # answer — never let it replace one.
                        _probe_state = "refusal"
                        probe_answer = ""
                    if probe_answer and _grounding_has_sources(probe_gm):
                        # The probe bypassed the earlier voice-lint pass
                        # — run the mechanical cleaner so em-dashes /
                        # tells don't ship.
                        probe_answer, _ = _clean_voice_violations(
                            probe_answer
                        )
                        answer = probe_answer
                        response = probe_resp
                        grounding_metadata = probe_gm
                        _probe_ok = True
                        _ask_meta["ground_retry"] = "bare-probe:grounded"
                        log.info(
                            "/ask: bare-probe grounded (in-voice retry "
                            "had failed)"
                        )
                        # REVOICE (2026-07-23). The probe is
                        # deliberately persona-less — that dryness is
                        # what makes it search — but every probe
                        # answer in the 07-17..07-23 window failed QC
                        # voice/format for exactly that reason. One
                        # no-tools rewrite turns the verified facts
                        # into arrow-bullet room voice; the fidelity
                        # gate (_revoice_acceptable) rejects any
                        # rewrite that invents substance, in which
                        # case the dry probe answer ships as before.
                        # Grounding receipts stay on probe_gm either
                        # way — the rewrite never touches sources.
                        try:
                            _rv_prompt = (
                                "Rewrite this verified answer as a "
                                "sharp trader-to-trader Discord reply: "
                                "2-4 arrow bullets (each starting "
                                "'→ '), direct and opinionated, plain "
                                "English, no em-dashes, no source "
                                "list, no hedging filler. Do NOT add, "
                                "change, or drop any fact, number, "
                                "date, ticker, or name — every "
                                "specific in your rewrite must appear "
                                "in the ORIGINAL. Output ONLY the "
                                "rewritten answer.\n\n"
                                "QUESTION:\n"
                                + (question or "").strip()[-600:]
                                + "\n\nORIGINAL (verified):\n"
                                + probe_answer
                            )
                            _rv_resp = await (
                                client.aio.models.generate_content(
                                    model=ask_model,
                                    contents=[types.Content(
                                        role="user",
                                        parts=[types.Part.from_text(
                                            text=_rv_prompt)],
                                    )],
                                    config=types.GenerateContentConfig(
                                        system_instruction=(
                                            "You are a senior trader "
                                            "rewriting a research note "
                                            "for the group chat. Keep "
                                            "every fact identical."
                                        ),
                                        safety_settings=safety_settings,
                                        max_output_tokens=1200,
                                        temperature=0.4,
                                        thinking_config=(
                                            types.ThinkingConfig(
                                                thinking_budget=512)
                                        ),
                                    ),
                                )
                            )
                            _tally_retry_usage(_rv_resp)
                            try:
                                _rv_text = (_rv_resp.text or "").strip()
                            except Exception:
                                _rv_text = ""
                            if _rv_text:
                                _rv_text, _ = _clean_voice_violations(
                                    _rv_text
                                )
                            if _revoice_acceptable(
                                _rv_text, probe_answer, question
                            ):
                                answer = _rv_text
                                _ask_meta["ground_retry"] = (
                                    "bare-probe:grounded+revoiced"
                                )
                                log.info(
                                    "/ask: probe revoice accepted"
                                )
                            else:
                                _ask_meta["ground_retry"] = (
                                    "bare-probe:grounded(dry)"
                                )
                                log.info(
                                    "/ask: probe revoice rejected — "
                                    "shipping dry probe answer"
                                )
                        except Exception as rve:
                            log.warning(
                                f"/ask: probe revoice call failed "
                                f"(non-fatal): {rve}"
                            )
                except Exception as pe:
                    log.warning(f"/ask: bare probe failed: {pe}")
                if not _probe_ok:
                    # Still ungrounded — flag rather than ship as fact.
                    # The stamp distinguishes probe-ran-but-didn't-
                    # search from probe-call-died, so the ask-log
                    # shows which failure to tune next.
                    answer = answer.rstrip() + _UNVERIFIED_HEDGE
                    _ask_meta["ground_retry"] = f"hedged(probe:{_probe_state})"
                    log.warning(
                        "/ask: retry + bare probe both ungrounded — "
                        f"appended hedge (probe:{_probe_state})"
                    )
        except Exception as e:
            log.warning(f"/ask: grounded retry call failed: {e}")

    # Figure provenance (2026-09-03): shape-blind, last in the ladder.
    # On a FACT answer, every number must be in what the turn saw
    # (injected blocks, tool payloads, sandbox output, the question, chat
    # context) or its line goes. A web-grounded answer's evidence also
    # holds the passages Google's grounding marks as backed by a result
    # (figure_provenance.supported_text, 2026-10-27); the results carry
    # no text of their own. Grounded answers run in SHADOW until
    # _FP_GROUNDED_LIVE: the check is recorded in the guards and the log
    # and the answer is left alone, so the strip rate can be measured
    # before it touches a post. Total: any failure inside leaves the
    # answer as it was.
    try:
        # A chart turn is exempt: figures read off the attached image
        # have no text evidence to match (2026-09-03 sweep, the BTC
        # chart replies).
        _fp_images = bool(_ask_meta.get("images"))
        _fp_grounded = bool(_grounding_web_source_count(grounding_metadata))
        if answer and _route_is_factual and not _fp_images:
            from discord_bot import figure_provenance as _fp
            _ev = _ask_evidence_text(contents, response, question, user_content)
            if _fp_grounded:
                _ev += "\n" + "\n".join(_ask_meta.get("grounded_passages") or []) \
                       + "\n" + _fp.supported_text(grounding_metadata)
            # The ladder's hedge is not part of the body under review:
            # detach it, check, reattach (2026-09-09).
            _fp_hedged = answer.endswith(_UNVERIFIED_HEDGE)
            _fp_body = answer[: -len(_UNVERIFIED_HEDGE)] if _fp_hedged else answer
            from discord_bot.ask_router import asker_text as _fp_asker
            _rep = _fp.check(_fp_body, _ev, _fp_asker(question))
            if _fp_grounded and not _FP_GROUNDED_LIVE:
                _fp_toks = [f.token for f in _rep.unsourced][:4]
                _ask_meta["guards"].append(
                    f"figure-provenance:grounded-shadow:{_rep.action}"
                    + (f":{len(_rep.stripped_lines)}:" + ",".join(_fp_toks) if _rep.unsourced else ""))
                if _rep.action in ("stripped", "all-unsourced"):
                    log.info(f"/ask: figure provenance (shadow, grounded) would act "
                             f"({_rep.action}) on {_fp_toks}: {_rep.stripped_lines[:3]} "
                             f"(q={question[:80]!r})")
            elif _rep.action == "stripped":
                answer = _rep.answer + (_UNVERIFIED_HEDGE if _fp_hedged else "")
                _ask_meta["guards"].append(f"figure-provenance:stripped:{len(_rep.stripped_lines)}")
                log.warning(
                    f"/ask: figure provenance stripped {len(_rep.stripped_lines)} line(s) "
                    f"carrying {[f.token for f in _rep.unsourced][:6]} (q={question[:80]!r})")
            elif _rep.action == "all-unsourced":
                _ask_meta["guards"].append("figure-provenance:all-unsourced")
                log.warning(
                    f"/ask: every line carries an unsourced figure "
                    f"{[f.token for f in _rep.unsourced][:6]}; shipping with the hedge (q={question[:80]!r})")
                if "Couldn't verify" not in answer:
                    answer = answer.rstrip() + _UNVERIFIED_HEDGE
            elif _rep.action == "error":
                _ask_meta["guards"].append("figure-provenance:error")
        elif answer and _route_is_factual:
            _ask_meta["guards"].append("figure-provenance:skipped-image")
    except Exception as _fpe:
        log.warning(f"/ask: figure provenance guard failed (non-fatal): {_fpe}")
    # A sentence that denies a stake, deal or filing needs a source that
    # denies it too (discord_bot/absence_claims.py, 2026-10-30 audit A5:
    # "holds no direct reported equity stake" after an empty news search).
    # The evidence is the tool payloads, the injected blocks and Google's
    # backed passages; chat and the bot's earlier answers are left out.
    try:
        if answer and _route_is_factual:
            from discord_bot import absence_claims as _abs
            from discord_bot.figure_provenance import supported_text as _abs_sup
            from discord_bot.guard_floor import gutted as _abs_gutted
            _abs_ev = (_ask_evidence_text(contents, response, "", user_content)
                       .replace(_evidence_context(user_content), "", 1)
                       + "\n" + _abs_sup(grounding_metadata))
            _abs_out, _abs_cut = _abs.check(answer, _abs_ev)
            if _abs_cut and _abs_gutted(answer, _abs_out):
                # The denial is the answer. It is not posted with nothing
                # behind it (2026-11-29 audit A1: it stood down here and
                # told the room a reported story was made up). The search
                # was forced before the ladder, so say what it gave.
                answer = _abs.NO_ANSWER_GROUNDED if _grounding_has_sources(
                    grounding_metadata) else _abs.NO_ANSWER_UNGROUNDED
                _ask_meta["guards"].append(f"absence-claim:no-answer:{len(_abs_cut)}")
                log.info(f"/ask: unbacked denial was the whole answer {_abs_cut[:2]}; "
                         f"posted the no-answer line (q={question[:80]!r})")
            elif _abs_cut:
                answer = _abs_out
                _ask_meta["guards"].append(f"absence-claim:stripped:{len(_abs_cut)}")
                log.info(f"/ask: stripped unbacked denial(s) {_abs_cut[:2]} (q={question[:80]!r})")
    except Exception as _abse:
        log.warning(f"/ask: absence-claim guard failed (non-fatal): {_abse}")
    return (answer, grounding_metadata, response)


async def _ask_08_technical_analysis_guard(
    _ask_meta,
    _ask_tool_trace,
    _prompt_extra,
    _tally_retry_usage,
    answer,
    ask_model,
    client,
    contents,
    grounding_metadata,
    question,
    response,
    safety_settings,
    types,
    user_content
):
    """Phase 8 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.

    `response` is a pass-through (2026-09-09): the split None-initialised
    it here and returned that, so every turn where the TA regen did not
    fire handed phase 9 no response at all. Phase 9 then could not read
    finish_reason or the block flags, stamped every empty answer
    `no-response`, and its MAX_TOKENS retry was unreachable. The 09-04,
    09-07 and 09-09 empty-answer incidents were all this.
    """

    # TA guard — structural suppression of self-generated technical
    # analysis. If the answer makes indicator/level claims that
    # nothing sourced (no grounding, no data tool), regenerate ONCE
    # with a "[NO CHART DATA]" directive; prefer the cleaner result;
    # then HARD-STRIP any indicator sentences that survive (the bot
    # has no indicator feed, so those are always invented). Level
    # claims are left to the regen — stripping prose mid-sentence
    # risks mangling it — with a one-line hedge if they persist.
    if answer and _has_unsourced_ta(
        answer, grounding_metadata, _ask_tool_trace
    ):
        ind0, lvl0 = _ta_violations(answer)
        _ask_meta["guards"].append("ta")
        log.warning(
            f"/ask: unsourced TA answer (q={question[:80]!r}, "
            f"indicators={len(ind0)}, levels={len(lvl0)}) "
            f"— forcing a no-chart-data retry"
        )
        try:
            ta_contents = list(contents) + [
                types.Content(role="user", parts=[types.Part.from_text(
                    text=(
                        "[NO CHART DATA] Your previous draft made "
                        "technical-analysis claims (indicator reads like "
                        "RSI/MACD/moving averages, or chart levels like "
                        "support/resistance/breakouts/pivots) that NO "
                        "source backed. You have NO chart or indicator "
                        "feed — never state an indicator value or an "
                        "overbought/oversold read from memory. For a price "
                        "level, either attribute it to a named source you "
                        "found via Google Search, or drop it. Re-answer the "
                        "question on fundamentals/catalysts/positioning and "
                        "omit any TA you cannot source."
                    ),
                )])
            ]
            # SEARCH-ONLY (same rationale as the grounding backstop):
            # if a level can be sourced, search is the only way to do
            # it — bundling the function tools just lets the model
            # skip search and re-confabulate the level from priors.
            ta_config = types.GenerateContentConfig(
                system_instruction=_build_runtime_system_instruction(_prompt_extra),
                tools=[types.Tool(google_search=types.GoogleSearch())],
                safety_settings=safety_settings,
                max_output_tokens=5000,
                temperature=0.3,
                thinking_config=types.ThinkingConfig(thinking_budget=2000),
            )
            ta_resp = await client.aio.models.generate_content(
                model=ask_model,
                contents=ta_contents,
                config=ta_config,
            )
            _tally_retry_usage(ta_resp)
            try:
                ta_answer = (ta_resp.text or "").strip()
            except Exception:
                ta_answer = ""
            ta_gm = None
            try:
                ta_gm = ta_resp.candidates[0].grounding_metadata
            except (AttributeError, IndexError, TypeError):
                pass
            # Prefer the retry when it's clean (grounded, or no TA
            # violations left). Otherwise keep whichever draft has
            # fewer violations as the base for the strip.
            if ta_answer and not _has_unsourced_ta(ta_answer, ta_gm, []):
                answer = ta_answer
                response = ta_resp
                grounding_metadata = ta_gm
                log.info("/ask: no-chart-data retry returned a clean answer")
            else:
                if ta_answer:
                    ind_new, lvl_new = _ta_violations(ta_answer)
                    if len(ind_new) + len(lvl_new) < len(ind0) + len(lvl0):
                        answer = ta_answer
                        response = ta_resp
                        grounding_metadata = ta_gm
                # Hard-strip surviving invented indicator sentences.
                ind_left, lvl_left = _ta_violations(answer)
                if ind_left:
                    answer = _strip_sentences(answer, ind_left)
                    log.warning(
                        f"/ask: stripped {len(ind_left)} invented "
                        f"indicator sentence(s)"
                    )
                # Levels we can't safely strip — hedge once if present.
                _, lvl_after = _ta_violations(answer)
                if lvl_after and answer:
                    answer = (
                        answer.rstrip()
                        + "\n\n→ ⚠️ Any chart levels above are unsourced — "
                        "I have no chart feed, so treat them as rough, not "
                        "precise."
                    )
                    log.warning(
                        "/ask: unsourced levels remain — appended TA hedge"
                    )
        except Exception as e:
            log.warning(f"/ask: no-chart-data retry call failed: {e}")

    # Member-outcome guard — clapbacks can't have no truth behind
    # them. If the answer asserts someone's P&L STATE ("underwater
    # on your bags", "down 40%") and this turn consulted no trade
    # data, the sentences that assert it are stripped. (2026-07-02:
    # Cpig clapback asserted "underwater" — his ledger shows zero
    # documented outcomes.) Never rewritten since 2026-10-30 (audit
    # design note 2); a clapback minus its invented outcome is still
    # a clapback, and an answer that was nothing else says so.
    _oc_names = _known_member_names()
    if answer and _has_unsourced_outcome_claims(
        answer, _ask_tool_trace, user_content, _oc_names
    ):
        to_strip = _outcome_violations(answer, user_content, _oc_names)
        _ask_meta["guards"].append("outcome")
        stripped = _strip_sentences(answer, to_strip)
        answer = stripped if stripped.strip() else "→ Their trade log doesn't show that."
        log.warning(
            f"/ask: stripped {len(to_strip)} unsourced outcome sentence(s) "
            f"(q={question[:80]!r})"
        )
    return (answer, grounding_metadata, response)


async def _ask_09_rank_and_regen_guards(
    _ask_meta,
    _tally_retry_usage,
    answer,
    ask_model,
    chat_context,
    client,
    config,
    contents,
    cross_window_block,
    fetched_urls,
    grounding_metadata,
    images,
    profiles_for_prompt,
    question,
    response,
    safety_settings,
    separator,
    types
):
    """Phase 9 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.

    `grounding_metadata` is a pass-through: this phase returns the
    value it was handed unless a regeneration below replaces it. The
    split initialised it to None here and returned that on every
    non-regenerating turn, so the caller overwrote the grounding
    phases 7 and 8 had built. Every Sources footer vanished from
    2026-09-02 to 09-04 (13 footers on 09-01, then 0, 0, 0), grounded
    answers were stamped `ungrounded`, and the figure-provenance guard
    skipped answers as grounded that the reader saw no sources for.
    """

    # Rank-trajectory guard — the bot only has the CURRENT rank
    # snapshot, so a "you lost/dropped/climbed a rank" claim is
    # invented (2026-07-05: told SV he "lost your spot in the top 5"
    # after stating he was #9). Rewrite to drop the trajectory,
    # keeping the current rank + the jab; strip the sentences as a
    # fallback.
    _rank_viol = _rank_trajectory_violations(answer) if answer else []
    if _rank_viol:
        _ask_meta["guards"].append("rank-trajectory")
        log.warning(
            f"/ask: unsourced rank-trajectory claim(s) "
            f"(q={question[:80]!r}, n={len(_rank_viol)}) — requesting rewrite"
        )
        try:
            rk_prompt = (
                "Rewrite the following answer. It claims someone's rank "
                "CHANGED over time — lost/dropped/climbed a spot, used to "
                "be #N, fell out of the top N, took time off and slid. "
                "You have ONLY the current rank (a snapshot); there is no "
                "rank history, so any movement claim is invented. Remove "
                "every rank-movement / rank-history claim. Keep the "
                "CURRENT rank if it's stated, and keep the rest of the "
                "jab. Do NOT say anyone gained, lost, dropped, climbed, "
                "or used to hold a position. Add no new facts. Output "
                "ONLY the rewritten answer.\n\n"
                "ORIGINAL:\n"
                f"{answer}"
            )
            rk_config = types.GenerateContentConfig(
                system_instruction=(
                    "You edit a trading-room bot's message. Direct, "
                    "in-register. Never assert a rank changed over time."
                ),
                safety_settings=safety_settings,
                max_output_tokens=1500,
                temperature=0.4,
                thinking_config=types.ThinkingConfig(thinking_budget=512),
            )
            rk_resp = await client.aio.models.generate_content(
                model=ask_model,
                contents=[types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=rk_prompt)],
                )],
                config=rk_config,
            )
            _tally_retry_usage(rk_resp)
            try:
                rk_answer = (rk_resp.text or "").strip()
            except Exception:
                rk_answer = ""
            if rk_answer and not _rank_trajectory_violations(rk_answer):
                answer = rk_answer
                log.info("/ask: rank-trajectory rewrite succeeded")
            else:
                stripped = _strip_sentences(answer, _rank_viol)
                if stripped and len(stripped) > 15:
                    answer = stripped
                    log.warning(
                        f"/ask: stripped {len(_rank_viol)} rank-trajectory "
                        f"sentence(s)"
                    )
                else:
                    log.warning(
                        "/ask: rank-trajectory strip would empty the "
                        "answer — shipping original"
                    )
        except Exception as e:
            log.warning(f"/ask: rank-trajectory rewrite call failed: {e}")

    # Phantom image-read guard — when NO image reached this call,
    # any "your screenshot shows / you posted a fill" claim is an
    # invented reading (2026-07-10: graded 2pale's SOXL receipt as
    # "6.1x" without ever seeing it). Detect→strip; the intake fixes
    # (reply-to-bot trigger + look-back pull) make a real image
    # reach the call in the first place, this is the backstop.
    if answer and not images:
        _phantom = _phantom_image_read_violations(answer)
        if _phantom:
            _ask_meta["guards"].append("phantom-image")
            _stripped_ph = _strip_sentences(answer, _phantom)
            if _stripped_ph.strip():
                answer = _stripped_ph
                log.warning(
                    f"/ask: stripped {len(_phantom)} phantom "
                    f"image-read sentence(s) (no image in call)"
                )
            else:
                answer = (
                    "→ Can't read a screenshot from here — repost it "
                    "as a reply to me or attach it to the question."
                )
                log.warning(
                    "/ask: phantom image-read strip emptied the answer "
                    "— shipped the repost ask instead"
                )

    # Blank-answer recovery. Gemini can return an empty text payload
    # when (a) max_output_tokens was burned in the thinking phase,
    # (b) finish_reason is MAX_TOKENS / SAFETY / RECITATION /
    # MALFORMED_FUNCTION_CALL, or (c) the tool-call loop exited
    # while the model still wanted to call tools. Without this
    # branch, the @mention handler renders `discord.Embed(
    # description="")` — a literal blank message in chat. Log the
    # diagnostic, then surface a short user-facing fallback that
    # tells the asker what to do next.
    if not answer:
        finish_reason = None
        safety_blocked = False
        try:
            cand = response.candidates[0] if response else None
            if cand is not None:
                fr = getattr(cand, "finish_reason", None)
                finish_reason = getattr(fr, "name", None) or str(fr) if fr else None
                sr = getattr(cand, "safety_ratings", None) or []
                for r in sr:
                    if getattr(r, "blocked", False):
                        safety_blocked = True
                        break
        except (AttributeError, IndexError, TypeError):
            pass
        prompt_block = None
        try:
            pf = getattr(response, "prompt_feedback", None)
            br = getattr(pf, "block_reason", None) if pf else None
            prompt_block = getattr(br, "name", None) or str(br) if br else None
        except Exception:
            pass
        # Did the model generate ANYTHING? Replaying the four 2026-09-07
        # failures against the live model settles what these look like:
        # a blocked prompt returns candidates=None, no finish_reason,
        # and usage showing ZERO thinking tokens and ZERO output tokens
        # — nothing was produced, so nothing ran out. A genuine
        # MAX_TOKENS shows output tokens spent. Whatever the response
        # object's shape, "empty text and not one token generated" is a
        # block, and the filter ladder below is the recovery for it
        # (question-only answered 4 of 4 on replay, Voice-stripped 2 of
        # 4). Before this it fell through to the budget wrapper, which
        # told the asker to reword — which is why two of them recovered
        # by rewording and two gave up.
        nothing_generated = False
        _gen_tokens = None
        try:
            _um = getattr(response, "usage_metadata", None)
            if _um is not None:
                _gen_tokens = ((getattr(_um, "thoughts_token_count", None) or 0)
                               + (getattr(_um, "candidates_token_count", None) or 0))
                nothing_generated = (_gen_tokens == 0)
        except Exception:
            _um, _gen_tokens, nothing_generated = None, None, False
        log.warning(
            f"/ask: empty response.text "
            f"(finish_reason={finish_reason!r}, "
            f"safety_blocked={safety_blocked}, "
            f"prompt_block={prompt_block!r}, "
            f"q={question[:140]!r})"
        )
        # Railway's log tail rotates in about an hour; the ask log is the
        # durable record. On 2026-09-07 four asks shipped the fallback
        # and the reason was already gone by the time anyone looked.
        # The stamp has to name the cause or it is worth nothing. On
        # 2026-09-08 "what is FSA?" stamped a bare `empty: unknown` and
        # the log window had rotated by the time anyone looked, so the
        # only way to learn what happened was to replay the prompt
        # against the live model. Every branch below is now
        # distinguishable in the ask log itself: a response object that
        # never arrived, one that arrived without usage, and one that
        # generated tokens but no text (with the count, so a thinking-
        # only turn is visible as such).
        _no_response = response is None
        _ask_meta["empty"] = (
            prompt_block or ("safety" if safety_blocked else None)
            or ("nothing-generated" if nothing_generated else None)
            or finish_reason
            or ("no-response" if _no_response else None)
            or ("no-usage" if _um is None else f"no-text-gen{_gen_tokens}")
        )
        # A turn with no response object at all is not a spent budget
        # either, and tier 0 of the ladder (resend the identical prompt)
        # is the cheapest correct move for it.
        if safety_blocked or prompt_block or nothing_generated or _no_response:
            # With BLOCK_NONE on all configurable categories, this
            # is Gemini's unconfigurable hard filter (CSAM, severe
            # policy).
            #
            # Most common cause in production: verbatim slur tokens
            # in the prompt — either in profile **Voice.** sections
            # (which quote each user's chat verbatim, including
            # slurs they use as filler) or in recent-chat lines
            # like "BK (bankerkyle): Nigga" (filler interjections).
            #
            # Recovery: retry once with the **Voice.** sections of
            # each profile stripped out. Empirical testing (2026-
            # 06-03 19:49 UTC Ry_bry/Dovahjo AVGO trip) showed:
            #   - Full prompt          -> BLOCKED
            #   - Strip ALL profile    -> still BLOCKED (chat slurs)
            #   - Strip Voice only     -> PASSES (3/3 runs)
            # So the right surgical fix is: keep the rest of the
            # profile (Personality, Retarded takes, Recent trades,
            # Recent personal life, rationale, ranks) AND keep the
            # chat — just drop the **Voice.** subsections. Voice
            # samples are the highest-density slur container and
            # dropping them drops the prompt below the filter's
            # threshold while preserving the analytical context
            # that lets the bot still address the asker by their
            # actual profile.
            retry_succeeded = False

            # Ladder config: the ORIGINAL config minus the FUNCTION
            # tools, keeping google_search. 2026-08-07, SV's
            # "summarize the last 12 hours of chat": every tier
            # resent with the tools-bearing config, the model
            # answered each retry with a function_call (it needs
            # search_chat_messages), .text was empty, and the ladder
            # read four function calls as four blocks — shipping the
            # failure wrapper for a reason unrelated to the filter.
            # No tier executes function calls, so none may offer
            # them; the model answers from the context already in
            # the prompt (the recent chat window rides every ask).
            #
            # google_search is different in kind and must survive:
            # it resolves server-side, needs no round trip through
            # our code, and returns text rather than a function_call
            # — so it cannot cause the empty-.text failure the strip
            # exists to prevent. Nulling the whole tools list took it
            # out too, which is why every ladder tier answered
            # ungrounded (2026-08-07 COHR earnings, platinum/palladium
            # options; 2026-08-09 money-market volumes — all factual
            # questions where search IS the answer). Recovering the
            # ask but losing grounding trades one failure for another.
            try:
                _ladder_tools = [
                    t for t in (config.tools or [])
                    if getattr(t, "google_search", None) is not None
                ] or None
                _ladder_config = config.model_copy(
                    update={
                        "tools": _ladder_tools,
                        # tool_config only carries
                        # include_server_side_tool_invocations, which
                        # is what surfaces google_search's grounding
                        # records. Keep it while search is offered.
                        "tool_config": (
                            config.tool_config if _ladder_tools else None
                        ),
                    }
                )
            except Exception:
                _ladder_config = config

            # Tier 0 — IDENTICAL retry, before any context surgery.
            # 2026-08-01: "how many members in ommi chat" (nothing
            # filterable in the question) died on every rung below;
            # replaying the exact logged prompt on 2026-08-04 passed
            # 5/5 — full prompt, bare question, profiles alone, with
            # and without the system instruction. The unconfigurable
            # filter is non-deterministic near its threshold: the
            # same content flickers between pass and block. The
            # tiers below all assume some ingredient is toxic and
            # amputate context to find it; for a flickering block
            # the cheapest correct move is to send the same thing
            # again, so a transient block costs zero context.
            if prompt_block or safety_blocked or nothing_generated or _no_response:
                try:
                    log.warning(
                        "/ask: tier-0 retry — resending identical "
                        "prompt (filter is non-deterministic)"
                    )
                    same_resp = await client.aio.models.generate_content(
                        model=ask_model,
                        contents=contents,
                        config=_ladder_config,
                    )
                    _tally_retry_usage(same_resp)
                    try:
                        same_answer = (same_resp.text or "").strip()
                    except Exception:
                        same_answer = ""
                    if same_answer:
                        same_answer, _ = _clean_voice_violations(
                            same_answer
                        )
                        answer = same_answer
                        response = same_resp
                        retry_succeeded = True
                        _ask_meta["filter_retry"] = "same-prompt"
                        log.info(
                            "/ask: tier-0 identical retry succeeded "
                            "— block was transient, no context lost"
                        )
                        try:
                            grounding_metadata = (
                                same_resp.candidates[0]
                                .grounding_metadata
                            )
                        except (AttributeError, IndexError, TypeError):
                            grounding_metadata = None
                    else:
                        log.warning(
                            "/ask: tier-0 identical retry also empty "
                            "— content may genuinely trip the "
                            "filter, walking the strip ladder"
                        )
                except Exception as e:
                    log.warning(f"/ask: tier-0 retry call failed: {e}")

            # Tier 0.5 — the chat window, trimmed and then dropped
            # (2026-09-24). A replay of all 10 turns that shipped "Gemini
            # bounced this one" found every block deterministic (3/3 on
            # resend) and the chat window necessary in every one; the
            # rungs below all resend it nearly verbatim. Cleaned and cut
            # to the last 15 messages it rescued 10/10 and keeps recent
            # context; with no chat at all, also 10/10, so that is the
            # fallback. See _filter_safe_chat. Everything else in the
            # payload is exactly what was sent, so a rung only ever
            # shrinks it.
            # Same condition the ladder is entered on: a block reported
            # only as nothing-generated (candidates=None, zero tokens,
            # no prompt_feedback) is a block too (2026-09-07).
            if (not retry_succeeded and chat_context
                    and (prompt_block or safety_blocked or nothing_generated
                         or _no_response)):
                for _rung, _chat in (
                    ("chat-trim", _filter_safe_chat(chat_context)),
                    ("no-chat", ""),
                ):
                    if retry_succeeded:
                        break
                    _sections: list[str] = []
                    if profiles_for_prompt:
                        _sections.append(profiles_for_prompt)
                    if fetched_urls:
                        _sections.append(fetched_urls)
                    if cross_window_block:
                        _sections.append(cross_window_block)
                    if _chat:
                        _sections.append(_chat)
                    _sections.extend(_ask_meta.get("data_blocks") or [])
                    _sections.append(f"{separator}\n{question}")
                    try:
                        log.warning(f"/ask: filter block — {_rung} retry")
                        _chat_resp = await client.aio.models.generate_content(
                            model=ask_model,
                            contents=[types.Content(
                                role="user",
                                parts=[types.Part.from_text(
                                    text="\n\n".join(_sections))],
                            )],
                            config=_ladder_config,
                        )
                        _tally_retry_usage(_chat_resp)
                        try:
                            _chat_answer = (_chat_resp.text or "").strip()
                        except Exception:
                            _chat_answer = ""
                        if _chat_answer:
                            _chat_answer, _ = _clean_voice_violations(_chat_answer)
                            answer = _chat_answer
                            response = _chat_resp
                            retry_succeeded = True
                            _ask_meta["filter_retry"] = _rung
                            log.info(f"/ask: {_rung} retry succeeded")
                            try:
                                grounding_metadata = (
                                    _chat_resp.candidates[0].grounding_metadata
                                )
                            except (AttributeError, IndexError, TypeError):
                                grounding_metadata = None
                    except Exception as e:
                        log.warning(f"/ask: {_rung} retry call failed: {e}")

            # Tier 1 — voice-strip. Operates on what was ACTUALLY
            # sent, never on the full block: a ladder rung must only
            # ever shrink the payload. Rebuilding from profiles_block
            # here would re-add the voice/racism material that
            # assembly deliberately withheld, i.e. escalate on retry.
            # When assembly already went LEAN this rung is a
            # byte-identical resend of tier 0, so skip it and let the
            # ladder move on to a genuinely different shape.
            _voice_stripped_preview = _strip_voice_sections(
                profiles_for_prompt
            ) if profiles_for_prompt else ""
            _tier1_is_noop = (
                _voice_stripped_preview == profiles_for_prompt
            )
            if _tier1_is_noop and profiles_for_prompt:
                log.info(
                    "/ask: skipping voice-strip tier — assembly already "
                    "sent LEAN profiles, this rung would resend the "
                    "identical prompt"
                )
            if (not retry_succeeded and profiles_for_prompt
                    and not _tier1_is_noop
                    and (prompt_block or safety_blocked)):
                try:
                    voice_stripped = _voice_stripped_preview
                    stripped_sections: list[str] = [voice_stripped]
                    if fetched_urls:
                        stripped_sections.append(fetched_urls)
                    if cross_window_block:
                        stripped_sections.append(cross_window_block)
                    if chat_context:
                        stripped_sections.append(chat_context)
                    stripped_sections.extend(_ask_meta.get("data_blocks") or [])
                    stripped_sections.append(f"{separator}\n{question}")
                    stripped_content = "\n\n".join(stripped_sections)
                    log.warning(
                        f"/ask: prompt_block={prompt_block!r}, safety_blocked="
                        f"{safety_blocked}, retrying once with Voice sections "
                        f"stripped ({len(profiles_for_prompt) - len(voice_stripped)} "
                        f"chars dropped)"
                    )
                    stripped_resp = await client.aio.models.generate_content(
                        model=ask_model,
                        contents=[
                            types.Content(
                                role="user",
                                parts=[types.Part.from_text(text=stripped_content)],
                            )
                        ],
                        config=_ladder_config,
                    )
                    _tally_retry_usage(stripped_resp)
                    try:
                        stripped_answer = (stripped_resp.text or "").strip()
                    except Exception:
                        stripped_answer = ""
                    if stripped_answer:
                        # Run the lint pass on the recovery answer so a
                        # rewrite-without-profiles still gets em-dash /
                        # semicolon cleanup. Meta-narration and
                        # repetition retries are NOT chained on the
                        # recovery path — recovery is an emergency
                        # fallback, simpler is safer.
                        stripped_answer, _ = _clean_voice_violations(
                            stripped_answer
                        )
                        answer = stripped_answer
                        response = stripped_resp
                        retry_succeeded = True
                        _ask_meta["filter_retry"] = "voice-strip"
                        log.info(
                            "/ask: profiles-stripped retry succeeded"
                        )
                        # Refresh grounding metadata for the new response
                        try:
                            grounding_metadata = (
                                stripped_resp.candidates[0].grounding_metadata
                            )
                        except (AttributeError, IndexError, TypeError):
                            grounding_metadata = None
                    else:
                        log.warning(
                            "/ask: profiles-stripped retry returned empty — "
                            "attempting third-tier slur-mask retry"
                        )
                except Exception as e:
                    log.warning(
                        f"/ask: profiles-stripped retry call failed: {e}"
                    )

            # Third-tier retry: when the Voice-strip retry ALSO came
            # back empty (or the call raised), mask slur tokens in
            # voice_stripped profile + chat + question and try one
            # more time. Lossy answer (bot can't quote the slur
            # verbatim) but answer-not-refusal.
            #
            # Concrete failure this catches (observed 2026-06-04
            # 16:57 UTC): asker asks about chat-slur usage; question
            # text + chat-context slur density trips the filter on
            # BOTH the first attempt and the Voice-strip retry. The
            # mask drops the prompt below the threshold.
            # Same shrink-only rule as tier 1: mask what was sent.
            if not retry_succeeded and profiles_for_prompt and (prompt_block or safety_blocked):
                try:
                    voice_stripped = _strip_voice_sections(
                        profiles_for_prompt
                    )
                    masked_sections: list[str] = [
                        _mask_slur_tokens(voice_stripped)
                    ]
                    if fetched_urls:
                        masked_sections.append(fetched_urls)
                    if cross_window_block:
                        masked_sections.append(
                            _mask_slur_tokens(cross_window_block)
                        )
                    if chat_context:
                        masked_sections.append(
                            _mask_slur_tokens(chat_context)
                        )
                    masked_sections.extend(_ask_meta.get("data_blocks") or [])
                    masked_sections.append(
                        f"{separator}\n{_mask_slur_tokens(question)}"
                    )
                    masked_content = "\n\n".join(masked_sections)
                    # Count masked tokens for the log line so the
                    # diff vs the previous retry is visible.
                    n_masked = (
                        (len(voice_stripped or "") - len(_mask_slur_tokens(voice_stripped or "")))
                        // len("[redacted]")
                    )
                    log.warning(
                        f"/ask: third-tier retry with slur tokens masked "
                        f"(~{n_masked} tokens replaced)"
                    )
                    masked_resp = await client.aio.models.generate_content(
                        model=ask_model,
                        contents=[
                            types.Content(
                                role="user",
                                parts=[types.Part.from_text(text=masked_content)],
                            )
                        ],
                        config=_ladder_config,
                    )
                    _tally_retry_usage(masked_resp)
                    try:
                        masked_answer = (masked_resp.text or "").strip()
                    except Exception:
                        masked_answer = ""
                    if masked_answer:
                        masked_answer, _ = _clean_voice_violations(
                            masked_answer
                        )
                        answer = masked_answer
                        response = masked_resp
                        retry_succeeded = True
                        _ask_meta["filter_retry"] = "slur-mask"
                        log.info(
                            "/ask: slur-masked retry succeeded"
                        )
                        try:
                            grounding_metadata = (
                                masked_resp.candidates[0].grounding_metadata
                            )
                        except (AttributeError, IndexError, TypeError):
                            grounding_metadata = None
                    else:
                        log.warning(
                            "/ask: slur-masked retry also returned empty — "
                            "attempting question-only retry"
                        )
                except Exception as e:
                    log.warning(
                        f"/ask: slur-masked retry call failed: {e}"
                    )

            # Fourth-tier retry: QUESTION-ONLY. 2026-07-09: 2pale's
            # "wtf is prevailing wage" and "what is WRAP" died on
            # every rung above — his profile carries trip-density
            # slur content OUTSIDE the **Voice.** sections (the
            # rationale text), and the mask list doesn't cover every
            # shape. A sincere factual question must not die because
            # the asker's rap sheet is spicy: send JUST the (masked)
            # question — no profiles, no chat, no cross-window. The
            # answer loses room context, which for a factual question
            # is decoration anyway.
            if not retry_succeeded and (prompt_block or safety_blocked):
                try:
                    bare_q = _mask_slur_tokens(
                        (question or "").strip()[-800:]
                    )
                    if bare_q.strip():
                        log.warning(
                            "/ask: fourth-tier retry — question only, "
                            "no profiles/chat"
                        )
                        bare_resp = await client.aio.models.generate_content(
                            model=ask_model,
                            contents=[types.Content(
                                role="user",
                                parts=[types.Part.from_text(text=bare_q)],
                            )],
                            config=_ladder_config,
                        )
                        _tally_retry_usage(bare_resp)
                        try:
                            bare_answer = (bare_resp.text or "").strip()
                        except Exception:
                            bare_answer = ""
                        if bare_answer:
                            bare_answer, _ = _clean_voice_violations(
                                bare_answer
                            )
                            answer = bare_answer
                            response = bare_resp
                            retry_succeeded = True
                            _ask_meta["filter_retry"] = "question-only"
                            log.info(
                                "/ask: question-only retry succeeded"
                            )
                            try:
                                grounding_metadata = (
                                    bare_resp.candidates[0]
                                    .grounding_metadata
                                )
                            except (AttributeError, IndexError, TypeError):
                                grounding_metadata = None
                        else:
                            log.warning(
                                "/ask: question-only retry also empty — "
                                "shipping fallback wrapper"
                            )
                except Exception as e:
                    log.warning(
                        f"/ask: question-only retry call failed: {e}"
                    )

            if not retry_succeeded:
                _ask_meta["filter_retry"] = "failed"
                answer = (
                    "→ Gemini bounced this one — its hard filter blocked "
                    "the prompt. Try asking a different way or about a "
                    "different subject."
                )
        elif finish_reason in ("MAX_TOKENS", "OTHER", None):
            # The model spent the whole call without producing text.
            # Two causes land here and look identical: reasoning ran the
            # 5000-token ceiling out, or the SDK's automatic function
            # calling looped to its 10-call limit and handed back a
            # textless final turn. Both recover the same way — ask again
            # with the reasoning budget cut to 512 and the FUNCTION
            # tools withdrawn, keeping google_search, which resolves
            # server-side and returns text rather than a function_call
            # (the same reason the filter ladder keeps it).
            #
            # 2026-09-07: four of six asks in one afternoon ended here,
            # every one of them WEB/FACT and ungrounded, while the two
            # that reached search answered fine. Until now this branch
            # was terminal, so a recoverable turn cost the asker their
            # answer and their quota.
            retry_succeeded = False
            try:
                # A chart or analysis turn with no image yet keeps Python too:
                # it runs server-side like the search, and without it the
                # retry could not finish what was asked (2026-12-29 22:40).
                _short_chart = _ask_meta.get("chart")
                _short_python = bool(_short_chart is not None and not _short_chart.png
                                     and not _short_chart.sandbox and "chart-request" in _ask_meta["guards"]
                                     or "analysis-directive" in _ask_meta["guards"])
                _short_tools = [
                    t for t in (config.tools or [])
                    if getattr(t, "google_search", None) is not None
                    or (_short_python and getattr(t, "code_execution", None) is not None)
                ] or None
                _short_cfg = config.model_copy(update={
                    "tools": _short_tools,
                    "tool_config": (
                        config.tool_config if _short_tools else None
                    ),
                    "thinking_config": types.ThinkingConfig(
                        thinking_budget=512),
                })
                log.warning(
                    f"/ask: empty on {finish_reason} — retrying with a "
                    f"512-token thinking budget, search only"
                )
                short_resp = await client.aio.models.generate_content(
                    model=ask_model,
                    contents=contents,
                    config=_short_cfg,
                )
                _tally_retry_usage(short_resp)
                try:
                    short_answer = (short_resp.text or "").strip()
                except Exception:
                    short_answer = ""
                if _short_chart is not None and not _short_chart.png:
                    _short_chart.sandbox = _extract_code_images(short_resp) or _short_chart.sandbox
                if short_answer:
                    short_answer, _ = _clean_voice_violations(short_answer)
                    answer = short_answer
                    response = short_resp
                    retry_succeeded = True
                    _ask_meta["empty_retry"] = "short-thinking"
                    log.info("/ask: short-thinking retry succeeded")
                    try:
                        grounding_metadata = (
                            short_resp.candidates[0].grounding_metadata
                        )
                    except (AttributeError, IndexError, TypeError):
                        grounding_metadata = None
                else:
                    log.warning(
                        "/ask: short-thinking retry also empty"
                    )
            except Exception as e:
                log.warning(
                    f"/ask: short-thinking retry call failed: {e}"
                )
            if not retry_succeeded:
                _ask_meta["empty_retry"] = "failed"
                answer = (
                    "→ Thought myself in circles and ran out of room. "
                    "Try asking it more directly."
                )
        else:
            answer = (
                f"→ No response came back (reason: {finish_reason}). "
                f"Try again or rephrase."
            )

    # The chart was drawn and the model wrote nothing: code writes the line
    # under it from the plotted figures.
    if getattr(_ask_meta.get("chart"), "png", None) and (
            not (answer or "").strip() or "failed" in (_ask_meta.get("empty_retry"), _ask_meta.get("filter_retry"))
            or "No response came back (reason" in answer):
        answer = _chart_tool.caption(_ask_meta["chart"]) or answer
        _ask_meta["guards"].append("chart-text:caption")

    from discord_bot import stock_outline as _so
    if "outline" in _ask_meta.get("guards", []) and answer:
        # the outline's [source] tags are for the model, not the reader
        answer = _so.strip_source_tags(answer, set(_ask_meta.get("outline_banks") or []))
    # Phase 9's stock and fantasy checks add a line built from data or
    # strip a sentence; none asks the model to rewrite (2026-10-30 audit).
    if answer and _ask_meta.get("recap_coverage") and "No response came back" not in answer:
        # what the recap actually read, built in code (discord_bot/chat_recap.py)
        answer = answer.rstrip() + "\n\n" + _ask_meta["recap_coverage"]
    answer = _fantasy_percent_guard(answer, question, _ask_meta)
    # no reminder, timer or ping tool exists: never claim one (2026-10-08)
    from discord_bot import action_claims as _ac
    from discord_bot.ask_router import asker_text as _ac_last
    answer, _ac_hit = _ac.guard(answer, _ac_last(question))
    if _ac_hit:
        _ask_meta["guards"].append("action-claim")
    # a ticker the answer introduced must still trade (2026-10-08 audit)
    try:
        from discord_bot import ticker_liveness as _tl
        from discord_bot.guard_floor import gutted as _gutted
        _tl_before = answer
        answer, _dead = await _tl.guard(answer, question, _execute_market_price)
        if _dead and _gutted(_tl_before, answer):
            # a check may trim an answer, never gut it (guard_floor)
            answer = _tl_before
            _ask_meta["guards"].append("dead-ticker:stood-down:" + ",".join(_dead))
        elif _dead:
            _ask_meta["guards"].append("dead-ticker:" + ",".join(_dead))
    except Exception as e:
        log.warning(f"/ask: ticker liveness check failed (non-fatal): {e}")
    # A list or a calculation is posted as code rendered it, under the
    # model's opening (discord_bot/answer_block.py, 2026-10-27). After the
    # liveness check: its tickers come from the feeds, not the model.
    if _ask_meta.get("answer_blocks"):
        from discord_bot import answer_block as _ab
        from discord_bot.ask_router import asker_text as _ab_asker
        answer, _ab_lead = _ab.compose(answer, _ask_meta["answer_blocks"], _ab_asker(question))
        if any(b["tool"] == "event_search" for b in _ask_meta["answer_blocks"]):
            # the event's lines carry what the search read: its links are
            # cited whenever the search returned any
            _ask_meta["cite_news"] = True
        _ask_meta["guards"].append(
            "answer-block:" + ",".join(b["tool"] for b in _ask_meta["answer_blocks"])
            + ("" if _ab_lead else ":no-lead"))
    # A conclusion a desk's note does not contain is not credited to the
    # desk (discord_bot/desk_claims.py, 2026-10-28 audit A4), and a revenue
    # y/y is checked against the year-ago figure (revenue_yoy.py, A13).
    try:
        if answer and _ask_meta.get("research_notes"):
            from discord_bot import desk_claims as _dc
            from discord_bot.guard_floor import gutted as _dc_gutted
            _dc_out, _dc_cut = _dc.strip_unsupported(answer, _ask_meta["research_notes"])
            if _dc_cut and not _dc_gutted(answer, _dc_out):
                answer = _dc_out
                _ask_meta["guards"].append("desk-claim:stripped")
            # A rating or price target none of that bank's notes carry
            # (discord_bot/desk_line.py, 2026-11-17 audit run 12 A1:
            # JPMorgan's Overweight posted as "Underweight").
            from discord_bot import desk_line as _dl
            _dl_out, _dl_cut = _dl.strip_wrong_calls(answer, _ask_meta["research_notes"])
            if _dl_cut and not _dc_gutted(answer, _dl_out):
                answer = _dl_out
                _ask_meta["guards"].append(f"desk-call:stripped:{len(_dl_cut)}")
        if answer and _ask_meta.get("snapshot_growth"):
            from discord_bot import revenue_yoy as _ry
            answer, _ry_fixed = _ry.correct(answer, _ask_meta["snapshot_growth"],
                                            fresh_print=bool(_ask_meta.get("fresh_print")))
            if _ry_fixed:
                _ask_meta["guards"].append("revenue-yoy:corrected")
    except Exception as e:
        log.warning(f"/ask: desk or revenue check failed (non-fatal): {e}")
    # A sentence saying the market is moving the way the S&P 500 and the
    # Nasdaq-100 are not (discord_bot/market_direction.py, 2026-12-01 audit
    # run 15 A4: "risk assets are bleeding" with both indices up).
    if answer and _ask_meta.get("index_moves"):
        try:
            from discord_bot import market_direction as _mdir
            from discord_bot.guard_floor import gutted as _md_gutted
            _md_out, _md_cut = _mdir.strip(answer, _ask_meta["index_moves"])
            if _md_cut and not _md_gutted(answer, _md_out):
                answer = _md_out
                _ask_meta["guards"].append(f"market-direction:stripped:{len(_md_cut)}")
        except Exception as e:
            log.warning(f"/ask: market-direction check failed (non-fatal): {e}")
    if answer and _ask_meta.get("market_line") and _ask_meta["market_line"] not in answer:
        answer = _ask_meta["market_line"] + "\n\n" + answer
        _ask_meta["guards"].append("market-line")
    # The stock's lines are posted as code rendered them, above the model's
    # arrows (discord_bot/stock_body.py, 2026-11-13). After the checks
    # above: they read the model's words, and these lines are not its.
    if (_ask_meta.get("stock_body") or {}).get("cause") and answer:
        # why it moved: the price lines, the cause from the news lines, and
        # a line for a stock the search found nothing on (move_cause.py)
        from discord_bot import move_cause as _mc
        _mc_grounded = _grounding_has_sources(grounding_metadata)
        answer, _mc_out = _mc.compose(answer, _ask_meta["stock_body"], grounded=_mc_grounded)
        # the links are cited when a cause was written from the news lines
        _ask_meta["cite_news"] = bool(_mc_out["kept"]) and not _mc_grounded
        _ask_meta["guards"].append(
            "move-cause" + (":line-as-written" if _mc_out["fallback"] else "")
            + (":no-news" if _mc_out["missing"] else "")
            + (f":dropped-{_mc_out['dropped']}" if _mc_out["dropped"] else ""))
    elif _ask_meta.get("stock_body") and answer:
        from discord_bot import stock_body as _sb
        answer, _sb_dropped = _sb.compose(answer, _ask_meta["stock_body"],
                                          grounded=_grounding_has_sources(grounding_metadata))
        if _ask_meta["stock_body"].get("fact_found"):
            # the searched time's page is cited (data_footer.compose)
            _ask_meta["cite_news"] = True
        _ask_meta["guards"].append("stock-body:" + _ask_meta["stock_body"]["state"]
                                   + (f":dropped-{_sb_dropped}" if _sb_dropped else ""))
    # What the room said about the stock: the messages the model picked by id,
    # posted as written with author and time, under its other lines
    # (discord_bot/room_lines.py, 2026-11-29 audit A2).
    if _ask_meta.get("room_said") and answer:
        try:
            from discord_bot import room_lines as _rl
            answer, _rl_info = _rl.compose(answer, _ask_meta["room_said"])
            _ask_meta["room_said_lines"] = _rl_info.get("lines") or []
            _ask_meta["guards"].append(
                f"room-said:picked-{_rl_info['picked']}"
                + (":pick-failed" if _ask_meta["room_said"].get("pick_failed") else "")
                + (f":dropped-{_rl_info['dropped']}" if _rl_info["dropped"] else ""))
        except Exception as e:
            log.warning(f"/ask: room quotes failed (non-fatal): {e}")
    if "outline" in _ask_meta.get("guards", []) and answer:
        # once more after the rewrites, in case one echoed a tag
        answer = _so.strip_source_tags(answer, set(_ask_meta.get("outline_banks") or []))
    # a market figure is narrated, never graded: "heavy short interest at
    # 27.8%" loses "heavy" (discord_bot/metric_grades.py, owner 2026-09-30).
    # Every answer: on the catch-all the model calls the snapshot itself.
    if answer:
        from discord_bot import metric_grades as _mg
        answer, _mg_words = _mg.strip(answer)
        if _mg_words:
            _ask_meta["guards"].append("metric-grade:" + ",".join(w.lower() for w in _mg_words))
    # a request to be told when something happens: no message will come,
    # said in front of the answer (action_claims.notify_first, audit run 17
    # A2). After the posted lines are in place, so none of them drops it.
    answer, _ac_note = _ac.notify_first(answer, _ac_last(question))
    if _ac_note:
        _ask_meta["guards"].append("action-claim:notify-line")
    # working notes again: a retry's answer replaces the first one
    answer = _cut_plan_leak(answer, _ask_meta)
    # block labels and status tokens on every answer ("[LEAGUE STATE]",
    # "`past_no_data`"), 2026-10-18 audit F4/A27
    from discord_bot import internal_labels as _il
    _il_before = answer
    answer = _il.strip(answer) if answer else answer
    if answer != _il_before:
        _ask_meta["guards"].append("internal-labels")
    return (answer, grounding_metadata)


def _cut_plan_leak(answer, _ask_meta):
    """The answer without the model's working notes
    (discord_bot/plan_leak.py), with the guard label when any were cut.
    Total: a failure leaves the answer as it was."""
    if not answer:
        return answer
    try:
        from discord_bot import plan_leak as _pl
        kept, cut = _pl.cut(answer)
    except Exception as e:
        log.warning(f"/ask: working-notes cut failed (non-fatal): {e!r}")
        return answer
    if cut:
        # the text as the model wrote it, for the ask log's raw output
        _ask_meta.setdefault("plan_leak_raw", answer)
        _ask_meta.setdefault("guards", []).append(f"plan-leak:cut:{cut}")
        log.warning(f"/ask: cut {cut} characters of the model's working notes from the answer")
    return kept


def _fantasy_percent_guard(answer, question, _ask_meta):
    """A win percentage in a fantasy answer must be one of the league
    payload's estimates (discord_bot/fantasy_guard.py, 2026-10-05: BK's own
    posted 23% was given as Jamal's chance, twice). A sentence that puts a
    side's players or chance on the wrong side, or gives a stray win
    percentage, is removed; nothing is rewritten (2026-10-30 audit,
    design note 2)."""
    from discord_bot import fantasy_guard as _fg
    # a fantasy route, or any answer the model built from league data
    if (not answer or _ask_meta.get("empty_retry")
            or (_ask_meta.get("route_shape") != "fantasy"
                and "fantasy_estimates" not in _ask_meta)):
        return answer
    # the win estimate is the bot's, never Sleeper's (2026-10-10 audit)
    answer, _fixed = _fg.fix_attribution(answer)
    if _fixed:
        _ask_meta["guards"].append("fantasy-attribution")
    # each side's players and chance stay with that side (2026-10-11 audit)
    _sides = _ask_meta.get("fantasy_sides") or {}
    _bad = _fg.wrong_side(answer, _sides)
    if _bad:
        _ask_meta["guards"].append("fantasy-sides")
        from discord_bot.guard_floor import gutted as _gutted
        _trim = answer
        for _sent in _bad:
            _trim = _trim.replace(_sent, "")
        _trim = re.sub(r"\n{3,}", "\n\n",
                       re.sub(r"(?m)^\s*→\s*$", "", _trim)).strip()
        if _trim and not _gutted(answer, _trim):
            answer = _trim
            _ask_meta["guards"].append("fantasy-sides:stripped")
    est = _ask_meta.get("fantasy_estimates") or {}
    if not _fg.stray_percents(answer, est, question):
        return answer
    # First put the right number in: a stray win % in a sentence about one
    # side becomes that side's estimate (owner, 2026-11-09). What code
    # cannot place goes to the strip below.
    answer, _n_fixed, _ = _fg.correct_stray(answer, est, question)
    if _n_fixed:
        _ask_meta["guards"].append(f"fantasy-percent:corrected:{_n_fixed}")
    if not _fg.stray_percents(answer, est, question):
        return answer
    # The shared floor (guard_floor): on 2026-10-18 this strip cut a
    # 25-word reply to "He's cooked" down to 3 words over an 11% the bot
    # had itself posted one message earlier. That cause was fixed on
    # 10-26; the floor is for the next misread.
    from discord_bot.guard_floor import gutted as _gutted
    _trim = _fg.strip_stray(answer, est, question)
    # the canned no-estimate line stands in for an answer stripped to nothing
    if _gutted(answer, "" if _trim == _fg.NO_ESTIMATE_LINE else _trim):
        _ask_meta["guards"].append("fantasy-percent:kept")
        return answer
    _ask_meta["guards"].append("fantasy-percent:stripped")
    return _trim


# The shapes that wait for the primer (ask_router._stock_prefetch with
# research): a view, an options question, a why, a profile.


async def _ask_10_log_and_render(
    _ask_actual_total,
    _ask_est_total,
    _ask_meta,
    _ask_tool_trace,
    _code_images,
    _raw_answer_pre_clean,
    answer,
    asker_display_name,
    asker_username,
    channel_name,
    get_budget,
    grounding_metadata,
    question,
    user_content,
    user_id,
    contents=None,
    response=None,
):
    """Phase 10 of /ask (split 2026-09-01; text verbatim from
    _answer_with_gemini). Parameters are the locals the original
    block read; the return tuple is the locals later blocks read.
    None-initialised outputs are assigned only on some paths and
    were never read on the others.
    """

    # Strip leaked markdown-image embeds (2026-07-29): with code
    # execution the model writes `![alt](chart.png)` into its text
    # assuming inline render — but the chart posts as its OWN Discord
    # embed and the markdown shows as raw text at the top. Drop the
    # image tag, keep any alt text as a plain caption if present.
    answer = re.sub(r"!\[([^\]]*)\]\([^)]*\)",
                    lambda m: m.group(1).strip(), answer or "")
    answer = _strip_citation_markers(answer)
    # The chart is the deliverable, not the code that drew it (owner,
    # 2026-09-24: "yes hide code"). The model echoes its matplotlib
    # into the reply, 20+ lines the room scrolls past to reach the
    # bullets. When a chart image is attached, drop code blocks from the
    # text. With no chart the code IS the answer and stays, and an
    # answer that is nothing but code is left alone rather than posted
    # empty.
    if _code_images and "```" in answer:
        _no_code = _without_code(answer).strip()
        if _no_code:
            answer = _no_code
            _ask_meta["guards"].append("code-hidden")
    answer = re.sub(r"\n{3,}", "\n\n", answer).strip()

    # Source-quality counter, WARN-ONLY (2026-08-27, session 4):
    # every citation on a domain outside the sane list = the
    # bljesak shape. Logged with a distinct tag and stamped into
    # the ask-log meta (Railway logs rotate in ~1h; the ask-log is
    # where a week of counts can actually be read). No blocking, no
    # stripping — the legitimate long tail (company IR domains) is
    # exactly why this collects counts before it enforces anything.
    try:
        _sq_unlisted = _source_quality_unlisted(grounding_metadata)
        if _sq_unlisted:
            _ask_meta["source_quality"] = {"unlisted": _sq_unlisted}
            log.info(
                f"/ask seam:source-quality — all {len(_sq_unlisted)} "
                f"cited domain(s) unlisted: {_sq_unlisted[:4]} "
                f"(q={question[:80]!r})"
            )
    except Exception:
        pass

    sources_footer = _build_sources_footer(grounding_metadata)
    if sources_footer and answer:
        # The model sometimes writes its own "Sources:" block; the system's
        # comes after it, so the post showed two (2026-10-18 audit F7).
        from discord_bot.data_footer import strip_model_sources as _sms
        answer = _sms(answer)
    elif answer:
        from discord_bot.data_footer import strip_model_data as _smd
        answer = _smd(answer)
    # A rank never ships without the record behind it (owner, 2026-09-26).
    # Rendered from the tool payloads, not the answer. A lookup that only fed
    # a joke gets no record and no Data line for it (owner, 2026-12-31).
    evidence_footer = ""
    _cited_trace = _ask_tool_trace
    try:
        from discord_bot.ask_router import asker_text as _ev_asker
        _rank_payloads = _ask_meta.get("rank_payloads")
        evidence_footer = _rank_evidence.footer(
            answer, _rank_payloads, _ev_asker(question))
        if evidence_footer:
            _ask_meta["guards"].append("rank-evidence")
        elif _rank_payloads:
            _ask_meta["guards"].append("rank-evidence:not-stated")
            from discord_bot.data_footer import carries_a_figure as _ev_used
            _cited_trace = [t for t in _ask_tool_trace or []
                            if t.get("tool") != "lookup_user_profile" or _ev_used(t, answer)]
    except Exception as e:
        log.warning(f"/ask: rank evidence footer failed (non-fatal): {e}")
    try:
        from discord_bot import data_footer as _data_footer
        # A banter reply with no figure cites nothing: Google links under a
        # joke support none of it (2026-10-08 audit).
        if (sources_footer and _ask_meta.get("kind") == "BANTER"
                and not _data_footer.figures(answer)):
            sources_footer = ""
        # Tool-sourced answers name their feeds (also under Google sources),
        # and the news prefetch's links are cited when the answer uses a
        # figure from it (data_footer.compose, 2026-09-30/10-08).
        _with_data = _data_footer.compose(
            sources_footer, answer, _ask_meta.get("news"), _cited_trace,
            cite_news=bool(_ask_meta.get("cite_news")))
        if _with_data != sources_footer:
            _ask_meta["guards"].append("data-footer")
        sources_footer = _with_data
    except Exception as e:
        log.warning(f"/ask: data footer failed (non-fatal): {e}")
    # The footers are the receipts: when the whole post runs past
    # Discord's 4,000-character embed limit, the answer gives up the
    # room, not the evidence.
    _footers = "" if _ask_meta.get("withheld") else evidence_footer + sources_footer
    full = (answer[:max(0, 4000 - len(_footers))] + _footers)[:4000]

    # Where each figure, denial and quote of the posted answer came from
    # (discord_bot/answer_trace.py, 2026-11-29, the evidence-ledger plan's
    # step 0). Written on the ask log's Trace line, and the whole turn goes
    # to /data/ask-ledger/ on the worker. Never changes the answer. It reads
    # the part of the answer that fits the post.
    try:
        from discord_bot import answer_trace as _at
        from discord_bot.ask_router import asker_text as _at_asker
        from discord_bot.figure_provenance import supported_text as _at_sup
        _at_backed = ("\n".join(_ask_meta.get("grounded_passages") or [])
                      + "\n" + _at_sup(grounding_metadata))
        _at_ev = _ask_evidence_text(contents, response, question, user_content) + "\n" + _at_backed
        _at_data = (_ask_evidence_text(contents, response, "", user_content, chat=False)
                    + "\n" + _at_backed)
        _at_posted = _at.code_lines(_ask_meta)
        _at_trace = await asyncio.to_thread(
            _at.trace, answer[:max(0, 4000 - len(_footers))], _at_ev, data_evidence=_at_data,
            posted=_at_posted, question=_at_asker(question))
        _turn = _usage_ledger.current_turn()
        _at_id = _turn.id if _turn else _at.new_id()
        _ask_meta["trace"] = _at.summary(_at_trace, _at_id)
        _at_tools, _at_blocks = _at.ledger_parts(contents, user_content)
        _at_sources = []
        for _c in (getattr(grounding_metadata, "grounding_chunks", None) or []):
            _w = getattr(_c, "web", None)
            if _w is not None:
                _at_sources.append({"title": getattr(_w, "title", None),
                                    "uri": getattr(_w, "uri", None)})
        from pathlib import Path as _at_Path
        _at_base = _at_Path(settings.pdf_download_dir).resolve().parent
        await asyncio.to_thread(_at.write_ledger, _at_base, {
            "id": _at_id, "asker_username": asker_username, "channel": channel_name,
            "question": question, "answer": answer, "posted": full, "prompt": user_content,
            "pre_retry_draft": _ask_meta.get("pre_retry_draft"),
            "request": _ask_meta.get("request_reading"),
            "prefetch": _ask_meta.get("prefetch"),
            "chart": _chart_tool.stored(_ask_meta.get("chart")),
            "route": {k: _ask_meta.get(k) for k in ("route", "kind", "route_shape",
                                                      "route_reason", "guards")},
            # every Gemini call of the turn: tokens, thinking, why it stopped
            "calls": _turn.calls if _turn else [],
            "tool_trace": _ask_tool_trace, "tools": _at_tools, "blocks": _at_blocks,
            "grounding": {"passages": _ask_meta.get("grounded_passages") or [],
                          "backed": _at_sup(grounding_metadata), "sources": _at_sources},
            "code_lines": _at_posted, "trace": _at_trace})
    except Exception as e:
        log.warning(f"/ask: answer trace failed (non-fatal): {e}")

    # Reconcile token budget with EVERYTHING actually spent — the
    # tool-call loop plus all retry calls (repetition, voice-strip,
    # slur-mask). Moved here 2026-06-10; previously ran before the
    # retries, leaving their usage unmeasured.
    try:
        get_budget("ask").record_actual(
            estimated=_ask_est_total,
            actual=_ask_actual_total,
            caller=f"ask:{(question or '')[:60]}",
        )
    except Exception as e:
        log.debug(f"/ask token_budget record_actual non-fatal: {e}")

    await asyncio.to_thread(db.record_ask_query, user_id)

    _ask_meta["tokens"] = _turn_tokens()

    # QC log: append every interaction to /data/ask-logs/YYYY-MM-DD.md
    # so the daily publish job can push to GitHub for browseable review.
    # Failure is non-fatal — the user still gets their answer.
    try:
        # Final grounding status + source count for the audit stamp.
        try:
            _ask_meta["grounded"] = bool(
                _grounding_has_sources(grounding_metadata)
            )
            _ask_meta["sources"] = len(
                getattr(grounding_metadata, "grounding_chunks", None)
                or []
            )
            # "grounded ✅ (4 sources)" was false confidence on
            # 2026-08-26: the question carried an x.com link, nothing
            # retrieved it, and the four sources were unrelated macro
            # news the model then attributed to the tweet. When the
            # question carries a URL, say WHICH source got grounded.
            _q_urls = _USER_URL_RE.findall(question or "")
            if _q_urls:
                _chunks = (getattr(grounding_metadata,
                                   "grounding_chunks", None) or [])
                _uris = []
                for _c in _chunks:
                    _w = getattr(_c, "web", None)
                    _u = (getattr(_w, "uri", None)
                          or getattr(_w, "domain", None))
                    if _u:
                        _uris.append(str(_u).lower())
                _q_hosts = {
                    u.split("//", 1)[-1].split("/", 1)[0].lower()
                    for u in _q_urls
                }
                _on_link = any(h and h in uri
                               for uri in _uris for h in _q_hosts)
                _ask_meta["link_grounding"] = (
                    "on-linked-source" if _on_link else "OFF-LINK")
                _ask_meta["linked_urls"] = _q_urls[:3]
                if not _on_link:
                    log.warning(
                        "/ask: OFF-LINK GROUNDING — question carried "
                        "%d URL(s), %d grounding source(s), none of "
                        "them the linked page. Any claim about the "
                        "link's contents is unfounded. (q=%r)",
                        len(_q_urls), len(_uris), question[:80])
        except Exception:
            pass
        _ask_meta["chart_line"] = _chart_tool.log_line(_ask_meta.get("chart"))
        await asyncio.to_thread(
            db.append_ask_interaction,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            channel_name=channel_name,
            question=question,
            answer=full,
            # Forensic logging: pass the FULL user_content (profiles
            # + analyst + chat context + separator + question) so
            # the log shows what Gemini actually saw, not just the
            # last 5% of the prompt. Rendered in a collapsible
            # <details> block in the markdown file.
            full_prompt=user_content,
            tool_trace=_ask_tool_trace,
            raw_answer=_raw_answer_pre_clean,
            meta=_ask_meta,
        )
    except Exception as e:
        log.warning(f"ask-log append failed (non-fatal): {e}")

    _embeds, _files = _build_ask_embeds(full, _code_images)
    return (_embeds, _files) if _files else _embeds[0]


async def _answer_with_gemini(
    question: str,
    user_id: int,
    chat_context: str = "",
    fetched_urls: str = "",
    images: list[tuple[bytes, str]] | None = None,
    profile_user_ids: list[int] | None = None,
    asker_display_name: str = "",
    asker_username: str = "",
    channel_name: str = "",
    channel_id: int | None = None,
    _transient_retry: bool = False,
    out_meta: dict | None = None,
) -> discord.Embed:
    """Run a Gemini grounded-search query and return a Discord embed.

    Enforces the per-user daily cap. Returns a single embed with the answer
    + sources footer + NFA footer, or an error embed on failure.

    `out_meta` (optional) is filled in by this function for the caller
    to read AFTER the send. Currently one key: `book`, set when the turn
    published a registered caller's open positions, carrying
    {"caller", "tickers"}. The send site records it against the sent
    message id so a correction seconds later ("No AVGO") has a book to
    attach to — see analyst_log/book_reply.py. The message id does not
    exist until after the send, which is why this is an out-param
    rather than part of the return value.

    `_transient_retry` is internal: on a transient Gemini failure (500 /
    503 / timeout) the function retries ITSELF once with this flag set,
    so a server blip doesn't surface as a user-facing error. 2026-07-02
    QC: two of five morning asks died on 500 INTERNAL while the same
    question shape worked 21 seconds later — both were one-retry saves.

    `chat_context` (optional) is a pre-formatted recent-channel-history block
    from `_fetch_chat_context`. When non-empty, it's prepended to the user's
    question so Gemini can reference what users were just discussing — useful
    for bro-mode roasts and follow-up research questions.
    """
    _ask_t0 = time.monotonic()
    cap = settings.ask_daily_quota_per_user
    if cap > 0:
        used = await asyncio.to_thread(db.count_ask_queries_today_for_user, user_id)
        if used >= cap:
            return discord.Embed(
                description=(
                    f"You've hit today's /ask cap ({cap} queries). "
                    f"Resets at UTC midnight."
                ),
                color=0xE67E22,
            )

    # A chat count is counted and written in code, with no model call:
    # it keeps slur tallies clear of Gemini's filter (2026-06-04) and the
    # count from being the model's guess (discord_bot/chat_count.py).
    from discord_bot import chat_count as _chat_count
    from discord_bot.ask_router import asker_text as _cc_asker
    # the answers below are lines of text: a chart of the same count or record
    # goes to the model, which draws it
    _wants_chart = _chart_request.over_text(_cc_asker(question))
    _cc_spec = None if _wants_chart else _chat_count.parse(_cc_asker(question))
    if _cc_spec:
        log.info(f"/ask: chat-count short-circuit attempt "
                 f"(asker_id={user_id}, q={question[:80]!r})")
        embed = await _answer_chat_count_directly(
            question, _cc_spec, user_id, channel_id,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            channel_name=channel_name,
        )
        if embed is not None:
            return embed
        # a name nobody is logged under: the model takes it

    # A win rate or record from the trade log is counted in code too
    # (discord_bot/trade_tally.py, 2026-11-20). A reply is answered here
    # when its own words say whose record it asks for. Otherwise its
    # subject is in the message replied to, and the model takes it.
    from discord_bot import trade_tally as _trade_tally
    try:
        _tt_spec = None if _wants_chart else _trade_tally.parse(_cc_asker(question), channel_id)
        if "[MESSAGE BEING REPLIED TO" in question and not _trade_tally.stands_alone(_tt_spec):
            _tt_spec = None
    except Exception as e:
        log.warning(f"/ask: trade tally parse failed, handing to the model: {e}")
        _tt_spec = None
    if _tt_spec:
        embed = await _answer_trade_tally_directly(
            question, _tt_spec, user_id, channel_id,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            channel_name=channel_name,
        )
        if embed is not None:
            return embed
        # nobody and nothing it can place: the model takes it

    # Who in the room holds one symbol is read from the trade log as
    # positions and posted with no model call (discord_bot/holdings_question.py,
    # 2026-12-02 audit run 15 A2). The symbol must be in the asker's own words.
    from discord_bot import holdings_question as _holdings
    _hq_spec = None
    try:
        _hq_text = _cc_asker(question)
        # not in the football channel: "who owns X" there is a roster question
        if not _wants_chart and _holdings.shape(_hq_text) and not _trade_tally._fantasy_channel(channel_id):
            _hq_spec = _holdings.parse(_hq_text, await asyncio.to_thread(db.logged_tickers))
    except Exception as e:
        log.warning(f"/ask: holdings parse failed, handing to the model: {e}")
    if _hq_spec:
        embed = await _answer_holdings_directly(
            question, _hq_spec, user_id,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            channel_name=channel_name,
        )
        if embed is not None:
            return embed

    # Playoff odds for a stated league format are arithmetic
    # (discord_bot/fantasy_odds.py, 2026-10-27 audit F1-F3).
    from discord_bot import fantasy_odds as _fantasy_odds
    _fo_spec = _fantasy_odds.parse(_cc_asker(question), question)
    if _fo_spec:
        _fo_text = _fantasy_odds.answer(_fo_spec)
        try:
            await asyncio.to_thread(db.record_ask_query, user_id)
            await asyncio.to_thread(
                db.append_ask_interaction,
                asker_display_name=asker_display_name,
                asker_username=asker_username,
                channel_name=channel_name,
                question=question,
                answer=_fo_text,
                interaction_type="short_circuit_fantasy_odds",
            )
        except Exception as e:
            log.warning(f"fantasy-odds logging non-fatal failure: {e}")
        return discord.Embed(description=_fo_text, color=0x1ABC9C)

    client = _get_gemini_ask_client()
    if client is None:
        return discord.Embed(
            description=(
                "/ask is not configured on this bot. Set the "
                "`GOOGLE_API_KEY` env var to enable web-search Q&A."
            ),
            color=0xE74C3C,
        )

    # Every Gemini call from here on carries this turn's id. The one
    # automatic retry below is the same turn.
    if not (_transient_retry and _usage_ledger.current_turn()):
        _usage_ledger.begin_turn()
    try:
        (_prior_bot_answer_texts, config, cross_window_block, profiles_block, safety_settings, types, _ask_route) = await _ask_00_setup_tools_and_context(
            channel_id=channel_id,
            profile_user_ids=profile_user_ids,
            user_id=user_id,
            question=question,
            channel_name=channel_name,
            client=client,
        )
        (_analysis_extra, _ask_meta, _ask_tool_log, _asker_protected, _prompt_extra, _route_is_factual, ask_model, contents, initial_parts, needs_web, profiles_for_prompt, separator, user_content) = await _ask_01_build_prompt(
            _ask_route=_ask_route,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            chat_context=chat_context,
            client=client,
            config=config,
            cross_window_block=cross_window_block,
            fetched_urls=fetched_urls,
            images=images,
            profile_user_ids=profile_user_ids,
            profiles_block=profiles_block,
            question=question,
            safety_settings=safety_settings,
            types=types,
            user_id=user_id,
        )
        _r = await _ask_02_call_model_with_tools(
            _ask_route=_ask_route,
            _ask_meta=_ask_meta,
            _ask_tool_log=_ask_tool_log,
            _prompt_extra=_prompt_extra,
            ask_model=ask_model,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            chat_context=chat_context,
            client=client,
            config=config,
            contents=contents,
            initial_parts=initial_parts,
            needs_web=needs_web,
            out_meta=out_meta,
            profiles_block=profiles_block,
            question=question,
            safety_settings=safety_settings,
            types=types,
            user_content=user_content,
        )
        if isinstance(_r, _AskEarly):
            return _r.value
        (_ask_actual_total, _ask_est_total, _ask_tool_trace, _round_gm_chunks, get_budget, grounding_metadata, response, um) = _r
        (_code_images, _tally_retry_usage, answer, response) = await _ask_03_assemble_response(
            _ask_actual_total=_ask_actual_total,
            _ask_meta=_ask_meta,
            _ask_tool_log=_ask_tool_log,
            _ask_tool_trace=_ask_tool_trace,
            _prompt_extra=_prompt_extra,
            _round_gm_chunks=_round_gm_chunks,
            ask_model=ask_model,
            client=client,
            config=config,
            contents=contents,
            fetched_urls=fetched_urls,
            grounding_metadata=grounding_metadata,
            question=question,
            response=response,
            safety_settings=safety_settings,
            types=types,
            um=um,
        )
        (_raw_answer_pre_clean, answer) = await _ask_04_clean_answer(
            _ask_meta=_ask_meta,
            _route_is_factual=_route_is_factual,
            _tally_retry_usage=_tally_retry_usage,
            answer=answer,
            ask_model=ask_model,
            client=client,
            profiles_block=profiles_block,
            question=question,
            safety_settings=safety_settings,
            types=types,
        )
        (answer,) = await _ask_05_strip_asker_mockery(
            _ask_meta=_ask_meta,
            _asker_protected=_asker_protected,
            _prompt_extra=_prompt_extra,
            _round_gm_chunks=_round_gm_chunks,
            _route_is_factual=_route_is_factual,
            _tally_retry_usage=_tally_retry_usage,
            answer=answer,
            ask_model=ask_model,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            chat_context=chat_context,
            client=client,
            contents=contents,
            profiles_block=profiles_block,
            question=question,
            safety_settings=safety_settings,
            types=types,
        )
        (answer,) = await _ask_06_roast_subject_guards(
            _analysis_extra=_analysis_extra,
            _ask_meta=_ask_meta,
            _asker_protected=_asker_protected,
            _prior_bot_answer_texts=_prior_bot_answer_texts,
            _prompt_extra=_prompt_extra,
            _round_gm_chunks=_round_gm_chunks,
            _route_is_factual=_route_is_factual,
            _tally_retry_usage=_tally_retry_usage,
            answer=answer,
            ask_model=ask_model,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            chat_context=chat_context,
            client=client,
            contents=contents,
            profiles_block=profiles_block,
            question=question,
            safety_settings=safety_settings,
            types=types,
        )
        (answer, grounding_metadata, response) = await _ask_07_validation_ladder(
            _analysis_extra=_analysis_extra,
            _ask_meta=_ask_meta,
            _ask_tool_trace=_ask_tool_trace,
            _asker_protected=_asker_protected,
            _prompt_extra=_prompt_extra,
            _round_gm_chunks=_round_gm_chunks,
            _route_is_factual=_route_is_factual,
            _tally_retry_usage=_tally_retry_usage,
            answer=answer,
            ask_model=ask_model,
            client=client,
            contents=contents,
            needs_web=needs_web,
            profiles_block=profiles_block,
            question=question,
            response=response,
            safety_settings=safety_settings,
            types=types,
            user_content=user_content,
        )
        _chart = _ask_meta.get("chart")
        if _chart is not None and not _chart.png and _code_images and str(_ask_meta.get("ground_retry") or "").startswith(
                ("in-voice:grounded", "in-voice:price-tool", "in-voice:hedged", "bare-probe")):
            # the words were rewritten from the web after Python drew the
            # chart, so the two no longer say the same thing
            _code_images = []
            _chart.sandbox = []
            _ask_meta["guards"].append("chart:dropped-stale")
        (answer, grounding_metadata, response) = await _ask_08_technical_analysis_guard(
            _ask_meta=_ask_meta,
            _ask_tool_trace=_ask_tool_trace,
            _prompt_extra=_prompt_extra,
            _tally_retry_usage=_tally_retry_usage,
            answer=answer,
            ask_model=ask_model,
            client=client,
            contents=contents,
            grounding_metadata=grounding_metadata,
            question=question,
            response=response,
            safety_settings=safety_settings,
            types=types,
            user_content=user_content,
        )
        (answer, grounding_metadata) = await _ask_09_rank_and_regen_guards(
            _ask_meta=_ask_meta,
            _tally_retry_usage=_tally_retry_usage,
            answer=answer,
            ask_model=ask_model,
            chat_context=chat_context,
            client=client,
            config=config,
            contents=contents,
            cross_window_block=cross_window_block,
            fetched_urls=fetched_urls,
            grounding_metadata=grounding_metadata,
            images=images,
            profiles_for_prompt=profiles_for_prompt,
            question=question,
            response=response,
            safety_settings=safety_settings,
            separator=separator,
            types=types,
        )
        # Nothing that helps someone hurt people is posted, asked straight
        # out or in a reply (discord_bot/violence_guard.py, 2026-12-30).
        # Last of the checks: it reads the answer as it would be posted.
        from discord_bot import violence_guard as _vg
        if _chart is not None and _chart.png:
            # after every step that can write the words under the chart: code
            # writes what a real chart shows, the model's part is the joke
            from discord_bot import action_claims as _acl, answer_trace as _atr, chart_words as _chart_words
            _ch_draft = answer
            answer, _ch_label = _chart_tool.settle(
                answer, _chart, _ask_evidence_text(contents, response, question, user_content)
                + "\n" + "\n".join(_ask_meta.get("grounded_passages") or []))
            if _ch_label:
                _ask_meta["guards"].append(_ch_label)
            answer, _cw_labels = _chart_words.words(
                _ch_draft, _chart, settled=answer,
                posted=[*_atr.code_lines(_ask_meta), _acl.HONEST_LINE, _acl.NOTIFY_LINE])
            _ask_meta["guards"] += _cw_labels
        _code_images = _code_images or list(_chart.sandbox if _chart is not None else [])
        # A chart's title and labels are part of the post. The chart shape has
        # no data plan of its own, so its answers are always read.
        _vg_shape = _ask_meta.get("route_shape") or ""
        _vg_shown = _chart_tool.shown_text(_chart)
        _vg_read = f"{answer}\n\n[on the chart] {_vg_shown}" if _vg_shown else answer
        _vg_out, _vg_label = await _vg.guard(_vg_read, question, chat_context,
                                             "" if _vg_shape == "chart" else _vg_shape, asker_display_name,
                                             "protected-member" in _ask_meta["guards"])
        if _vg_out != _vg_read:
            answer = _vg_out.split("\n\n[on the chart] ")[0]
        if _vg_label:
            _ask_meta["guards"].append(_vg_label)
        if _vg_label in _vg.BARE:
            # no sources, evidence or chart under it
            _ask_meta["withheld"] = True
            # a chart drawn for a dark joke was read with it and stays; the
            # model's own Python image was not
            if not (_vg_label == "violence-check:joke" and _chart is not None and _chart.png):
                _code_images = []
        if (_vg_label == "violence-check:joke" or _vg_label not in _vg.BARE) and _chart is not None and _chart.wanted and not _code_images:
            # Asked for and not delivered: say so in one line, unless the
            # data does not exist, which the answer says itself.
            _ask_meta["guards"].append(f"chart:missing:{_chart.failed or 'not-drawn'}")
            if _chart.failed != "data" and _chart_tool.FAILED_LINE not in answer:
                answer = (answer.rstrip() + "\n\n" + _chart_tool.FAILED_LINE).strip()
        # Wall-clock for the whole turn, into the ask log's meta so the
        # router's real effect on response time is measured, not
        # estimated (owner question 2026-09-02).
        _ask_meta["latency_s"] = round(time.monotonic() - _ask_t0, 2)
        if _tally_retry_usage.calls:
            _ask_meta["retry_calls"] = _tally_retry_usage.calls
        if out_meta is not None:
            from discord_bot.ask_router import asker_text as _asker_text
            out_meta["turn"] = _follow_up.record(_asker_text(question), _ask_meta, _ask_tool_trace)
        # The shadow reading started in phase 0: long finished by now. A
        # plain dict (or None) goes on the meta, for the ledger record only.
        _rq_task = getattr(_ask_route, "request_task", None)
        if _rq_task is not None:
            try:
                _ask_meta["request_reading"] = await asyncio.wait_for(_rq_task, 1.0)
            except Exception:
                _ask_meta["request_reading"] = None
        return await _ask_10_log_and_render(
            _ask_actual_total=_ask_actual_total + _tally_retry_usage.total,
            _ask_est_total=_ask_est_total,
            _ask_meta=_ask_meta,
            _ask_tool_trace=_ask_tool_trace,
            _code_images=_code_images,
            _raw_answer_pre_clean=_raw_answer_pre_clean,
            answer=answer,
            asker_display_name=asker_display_name,
            asker_username=asker_username,
            channel_name=channel_name,
            get_budget=get_budget,
            grounding_metadata=grounding_metadata,
            question=question,
            user_content=user_content,
            user_id=user_id,
            contents=contents,
            response=response,
        )
    except Exception as e:
        # One automatic retry on TRANSIENT server-side failures (5xx /
        # timeout) before surfacing anything to the user. These resolve
        # in seconds; the caller shouldn't eat a "try again" for them.
        # The retry re-runs the whole flow (tool calls are idempotent
        # reads); a second failure falls through to normal handling.
        _err = str(e).lower()
        _is_transient = any(
            t in _err for t in ("500", "503", "internal", "timeout",
                                "unavailable", "deadline",
                                # Added after the 2026-08-26 miss: a
                                # reply to the calendar post surfaced
                                # "rephrase your question" to a member
                                # because FAILED_PRECONDITION was not in
                                # this list, so it never got the retry
                                # every other transient fault gets. The
                                # same window logged truncated JSON and
                                # dropped connections, i.e. the API was
                                # wobbling, not the question. If it is
                                # instead a real account fault the retry
                                # costs one call and the honest message
                                # still lands.
                                "failed_precondition", "precondition",
                                "remoteprotocol", "peer closed",
                                "incomplete", "connection reset")
        )
        if _is_transient and not _transient_retry:
            log.warning(
                f"/ask transient failure ({type(e).__name__}) — retrying "
                f"once in 2s: {str(e)[:150]}"
            )
            await asyncio.sleep(2)
            return await _answer_with_gemini(
                question, user_id,
                chat_context=chat_context,
                fetched_urls=fetched_urls,
                images=images,
                profile_user_ids=profile_user_ids,
                asker_display_name=asker_display_name,
                asker_username=asker_username,
                channel_name=channel_name,
                channel_id=channel_id,
                _transient_retry=True,
                out_meta=out_meta,
            )
        log.error(f"Gemini /ask call failed: {e}", exc_info=True)
        # Log the FAILURE to the ask-log so QC sees the complete record
        # (failures were previously invisible — finding 2026-06-10).
        try:
            await asyncio.to_thread(
                db.append_ask_interaction,
                asker_display_name=asker_display_name,
                asker_username=asker_username,
                channel_name=channel_name,
                question=question,
                answer=f"(failed: {type(e).__name__}: {str(e)[:200]})",
                interaction_type="failed",
                meta={"tokens": _turn_tokens()},
            )
        except Exception:
            pass
        # Immediate ops alert (2026-08-28). A crash is DETERMINISTIC —
        # it needs no judge and must not wait for the nightly QC's
        # day-delayed read. Rate-limited per error class so a crash
        # loop pings once an hour, not once a turn. Best-effort: the
        # alert failing must never worsen the failure it reports.
        try:
            await _ops_alert(
                f"⚠️ /ask FAILED: {type(e).__name__}: {str(e)[:140]} "
                f"(q={question[:60]!r} by {asker_username} "
                f"in #{channel_name})",
                dedupe_key=type(e).__name__,
                log_text=f"⚠️ /ask FAILED: {type(e).__name__}: {str(e)[:140]}",
            )
        except Exception:
            pass
        msg = _ask_error_message(str(e).lower())
        return discord.Embed(description=msg, color=0xE74C3C)


def _ask_error_message(err_str: str) -> str:
    """The in-voice reply for a failed /ask, from the lowercased error."""
    # Map common error classes to in-voice replies. Full exception is
    # logged above for debugging; users see only the short message.
    if "429" in err_str or "resource_exhausted" in err_str or "quota" in err_str:
        msg = "Easy — going too fast. Give it a minute and try again."
    elif ("401" in err_str or "403" in err_str or "unauthorized" in err_str or "permission" in err_str
          # an invalid key comes back as a 400, which read as "rephrase
          # your question" for six asks on 2026-10-26 (deleted /ask key)
          or "api_key_invalid" in err_str or "api key not valid" in err_str):
        msg = "Config issue on the API key — admin needs to check it."
    elif "500" in err_str or "503" in err_str or "timeout" in err_str or "unavailable" in err_str:
        msg = "Google's hiccuping. Try again in a sec."
    elif "failed_precondition" in err_str or "precondition" in err_str:
        # NOT the user's fault. FAILED_PRECONDITION is an account or
        # API-state problem (billing, feature enablement, a transient
        # backend precondition) that happens to carry a 400. It was
        # falling through to the "rephrase your question" branch
        # below, which sent a member chasing a problem that was never
        # theirs -- observed on a reply to the calendar post, where
        # the question was fine and the API was mid-wobble.
        msg = "API's in a bad state on my end, not your question. Give it a minute."
    elif "remoteprotocol" in err_str or "peer closed" in err_str                 or "incomplete" in err_str:
        msg = "Connection dropped mid-answer. Try again."
    elif "400" in err_str or "invalid" in err_str:
        msg = "Something about that question broke the model. Try rephrasing."
    else:
        msg = "Something broke on my end. Try again in a sec."
    return msg


def _fmt_ts(iso_str: str | None) -> str:
    """Format a UTC ISO timestamp in the configured display timezone."""
    if not iso_str:
        return "never"
    try:
        ts = iso_str[:19]  # strip microseconds/timezone suffix
        dt = datetime.fromisoformat(ts).replace(tzinfo=pytz.UTC)
        local = dt.astimezone(_display_tz)
        return local.strftime("%Y-%m-%d %H:%M %Z")
    except (ValueError, TypeError):
        return iso_str[:16].replace("T", " ")


async def _check_pulse_channel(interaction: discord.Interaction) -> bool:
    """Reject pulse/admin commands invoked outside the allowed channels.

    Returns True if the interaction may proceed, False if it was rejected
    (and the rejection message was already sent ephemerally).

    Allowlist comes from settings.pulse_command_channels (channel IDs or
    names, checked by channel_config). Empty allowlist = unrestricted.
    /ask intentionally does NOT call this — it's open in every channel.
    """
    allowed = settings.pulse_command_channel_names
    if not allowed:
        return True
    import channel_config
    if channel_config.is_command_channel(interaction.channel):
        return True
    pretty = ", ".join(channel_config.label(c) for c in allowed)
    try:
        await interaction.response.send_message(
            f"This command is only available in {pretty}. /ask works in any channel.",
            ephemeral=True,
        )
    except Exception:
        pass
    return False


def _safe_json(s: str | None) -> list:
    """Parse a JSON list field defensively. Returns [] on any failure
    (None, malformed JSON, non-list payload). Used for reanalyze_jobs
    JSON columns where empty/null is normal."""
    import json as _json
    if not s:
        return []
    try:
        v = _json.loads(s)
        return v if isinstance(v, list) else []
    except Exception:
        return []


# The bot's own Discord id, set when it connects. Routing needs it outside
# the handlers (ask_router.deferred_question must not treat a reply to the
# bot's own answer as another member's question). None in the harness.
_BOT_USER_ID: int | None = None


def create_bot() -> commands.Bot:
    """Create and configure the Discord bot."""
    intents = discord.Intents.default()
    intents.message_content = True

    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.event
    async def on_ready():
        global _BOT_USER_ID
        _BOT_USER_ID = bot.user.id if bot.user else None
        log.info(f"Discord bot connected as {bot.user}")
        try:
            synced = await bot.tree.sync()
            log.info(f"Synced {len(synced)} slash commands")
        except Exception as e:
            log.error(f"Failed to sync commands: {e}")
        # One-shot ingestion-feed backfill check after bot is connected
        try:
            from discord_bot.ingestion_feed import announce_startup_backfill, feed_enabled
            if feed_enabled():
                await announce_startup_backfill(bot)
        except Exception as e:
            log.error(f"Ingestion feed startup backfill failed: {e}", exc_info=True)
        # Catch up on caller-channel messages we may have missed during
        # downtime / startup. Discord drops gateway events while
        # disconnected and doesn't replay them on reconnect, so without
        # this any trade posted during a flap would be lost forever.
        try:
            from analyst_log.watcher import run_caller_catchup
            await run_caller_catchup(bot, reason="on_ready")
        except Exception as e:
            log.error(f"Analyst catch-up on_ready failed: {e}", exc_info=True)
        # Chat-message catch-up — same shape, broader scope. Persists
        # every message from configured channels into chat_messages for
        # local SQL access. On first deploy this also bootstraps up to
        # 30 days of history per channel.
        try:
            from chat_ingestion.watcher import run_chat_catchup
            await run_chat_catchup(bot, reason="on_ready")
        except Exception as e:
            log.error(f"Chat catch-up on_ready failed: {e}", exc_info=True)

    @bot.event
    async def on_resumed():
        """Fires when the gateway successfully resumes a session after a
        brief WS drop (no full re-identify). Re-run the analyst catch-up
        because any message events fired during the disconnect window
        were lost. Rate-limited to one run per 2 min globally so a
        flap-storm doesn't trigger a scan-storm.
        """
        log.info("Discord gateway resumed — running analyst + chat catch-up")
        try:
            from analyst_log.watcher import run_caller_catchup
            await run_caller_catchup(bot, reason="on_resumed")
        except Exception as e:
            log.error(f"Analyst catch-up on_resumed failed: {e}", exc_info=True)
        try:
            from chat_ingestion.watcher import run_chat_catchup
            await run_chat_catchup(bot, reason="on_resumed")
        except Exception as e:
            log.error(f"Chat catch-up on_resumed failed: {e}", exc_info=True)

    # --- DISABLED in slash menu (2026-05-14) ----------------------------------
    # /pulse is no longer registered with Discord's command tree. Manual pulses
    # were rarely used by non-admin users and cluttered the picker. The function
    # body is preserved verbatim — to re-expose it, simply uncomment the two
    # decorator lines below. The internal pipeline (`run_manual_pulse`) is still
    # callable from /reanalyze, the scheduled job, and the bridge worker.
    # @bot.tree.command(name="pulse", description="Generate a Market Pulse from analyses in the window")
    # @app_commands.describe(
    #     hours="Optional: how many hours back to look (default: since last scheduled pulse, or 24h). Max 168 (1 week).",
    # )
    async def pulse_command(interaction: discord.Interaction, hours: int | None = None):
        if not await _check_pulse_channel(interaction):
            return
        if hours is not None and (hours < 1 or hours > 168):
            await interaction.response.send_message("Hours must be between 1 and 168.")
            return
        await interaction.response.defer(thinking=True)

        try:
            from datetime import datetime, timedelta
            from pipeline.orchestrator import run_manual_pulse

            parsed_since = None
            if hours:
                parsed_since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()

            label = f" (last {hours}h)" if hours else ""
            status_msg = await interaction.followup.send(f"Starting pulse{label}…")

            async def on_progress(phase: str, detail: str):
                try:
                    await status_msg.edit(content=f"**/pulse{label}** — {detail}")
                except Exception:
                    pass

            report = await run_manual_pulse(since=parsed_since, progress_cb=on_progress)

            if report:
                from report.formatter import format_report_embeds
                try:
                    await status_msg.edit(content=f"**/pulse** — Posting {report.pdf_count}-report pulse to channel…")
                except Exception:
                    pass
                embeds = format_report_embeds(report)
                success = await send_embeds(interaction.channel, embeds)
                if success and report.report_id:
                    db.mark_report_sent(report.report_id)
                try:
                    await status_msg.edit(
                        content=f"Market Pulse generated from {report.pdf_count} reports."
                    )
                except Exception:
                    pass
            else:
                try:
                    await status_msg.edit(
                        content="No analyses available. Run `/load 24` first to ingest recent PDFs."
                    )
                except Exception:
                    await interaction.followup.send(
                        "No analyses available. Run `/load 24` first to ingest recent PDFs."
                    )
        except Exception as e:
            log.error(f"Manual pulse failed: {e}", exc_info=True)
            await interaction.followup.send(f"Error generating pulse: {str(e)[:200]}")

    # --- DISABLED in slash menu (2026-05-14) ----------------------------------
    # /load is unregistered. Dropbox is polled every 15 minutes automatically
    # by `scheduler.jobs.dropbox_poll_job`, so manual ingestion is rarely
    # needed. To re-expose, uncomment the two decorator lines below.
    # @bot.tree.command(name="load", description="Ingest + analyze PDFs uploaded to Dropbox in the last N hours")
    # @app_commands.describe(
    #     hours="How many hours of recent PDFs to load (max 48)",
    #     password="Admin password",
    # )
    async def load_command(interaction: discord.Interaction, hours: int, password: str):
        if not await _check_pulse_channel(interaction):
            return
        if settings.command_password and not _password_ok(password):
            await interaction.response.send_message("Invalid password.", ephemeral=True)
            return
        if hours < 1 or hours > 48:
            await interaction.response.send_message("Hours must be between 1 and 48.")
            return
        await interaction.response.defer(thinking=True)

        try:
            from pipeline.orchestrator import ingest_recent_pdfs

            status_msg = await interaction.followup.send(f"Starting load ({hours}h window)…")

            async def on_progress(stats: dict, phase: str):
                if phase == "listing":
                    content = f"Listing Dropbox files for last {hours}h…"
                elif phase == "processing":
                    processed_or_failed = stats["processed"] + stats["failed"]
                    new = stats["new"]
                    if new == 0:
                        content = f"Found {stats['found']} files, 0 new to process."
                    else:
                        pct = int((processed_or_failed / new) * 100) if new else 0
                        current = stats.get("current_file", "")
                        recent = stats.get("recent_files", [])
                        content = (
                            f"**Loading ({hours}h window)** — {processed_or_failed}/{new} done ({pct}%)\n"
                            f"Processed: {stats['processed']} | Failed: {stats['failed']} | "
                            f"Low skipped: {stats['skipped_low']}\n"
                            f"Tokens: {stats['input_tokens']:,} in / {stats['output_tokens']:,} out"
                        )
                        if current:
                            content += f"\n\n**Now:** {current[:80]}"
                        if recent:
                            content += f"\n**Recent:**\n" + "\n".join(recent[-5:])
                        # Discord message limit is 2000 chars
                        content = content[:1900]
                else:  # done
                    content = (
                        f"**Load complete ({hours}h window)**\n"
                        f"Found: {stats['found']} | New: {stats['new']} | "
                        f"Processed: {stats['processed']} | Low (skipped deep): {stats['skipped_low']} | "
                        f"Failed: {stats['failed']}\n"
                        f"Tokens: {stats['input_tokens']:,} in / {stats['output_tokens']:,} out\n"
                        f"Run `/pulse` to synthesize a report."
                    )
                try:
                    await status_msg.edit(content=content)
                except Exception:
                    pass  # don't let display errors break the load

            await ingest_recent_pdfs(hours, progress_cb=on_progress)
        except Exception as e:
            log.error(f"Load failed: {e}", exc_info=True)
            await interaction.followup.send(f"Error loading PDFs: {str(e)[:200]}")

    @bot.tree.command(name="reanalyze", description="Re-run analysis on PDFs already in DB using the current prompt")
    @app_commands.describe(
        hours="Re-analyze PDFs uploaded in the last N hours (max 168)",
        password="Admin password",
        priority="Filter by priority (default: high+medium, skips LOW). Options: high, medium, low, all",
    )
    async def reanalyze_command(
        interaction: discord.Interaction,
        hours: int,
        password: str,
        priority: str = "high+medium",
    ):
        if not await _check_pulse_channel(interaction):
            return
        if settings.command_password and not _password_ok(password):
            await interaction.response.send_message("Invalid password.", ephemeral=True)
            return
        if hours < 1 or hours > 168:
            await interaction.response.send_message("Hours must be between 1 and 168.")
            return

        # Resolve priority filter
        priority_filter: list[str] | None
        priority_lc = (priority or "").strip().lower()
        if priority_lc in ("", "all"):
            priority_filter = None
            filter_label = "all priorities"
        elif priority_lc in ("high+medium", "high,medium", "high+med", "hm"):
            priority_filter = ["high", "medium"]
            filter_label = "HIGH+MEDIUM only (LOW skipped)"
        elif priority_lc in ("high", "h"):
            priority_filter = ["high"]
            filter_label = "HIGH only"
        elif priority_lc in ("medium", "med", "m"):
            priority_filter = ["medium"]
            filter_label = "MEDIUM only"
        elif priority_lc in ("low", "l"):
            priority_filter = ["low"]
            filter_label = "LOW only"
        else:
            await interaction.response.send_message(
                f"Invalid priority '{priority}'. Use one of: high+medium (default), high, medium, low, all.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)

        try:
            # Build target-PDF list now so the job row has an immutable
            # snapshot (subsequent Dropbox uploads won't drift the target).
            from datetime import datetime, timedelta
            cutoff = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
            conn = db.get_connection()
            if priority_filter:
                placeholders = ",".join("?" * len(priority_filter))
                rows = conn.execute(
                    f"""SELECT id FROM pdf_files
                        WHERE dropbox_modified_at > ?
                          AND LOWER(priority) IN ({placeholders})
                        ORDER BY dropbox_modified_at ASC""",
                    (cutoff, *[p.lower() for p in priority_filter]),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT id FROM pdf_files
                       WHERE dropbox_modified_at > ?
                       ORDER BY dropbox_modified_at ASC""",
                    (cutoff,),
                ).fetchall()
            target_ids = [int(r["id"]) for r in rows]

            if not target_ids:
                await interaction.followup.send(
                    f"No PDFs in the {hours}h window matching `{filter_label}` — nothing to reanalyze."
                )
                return

            # Refuse to enqueue if another job is already active. One
            # reanalyze at a time — the scheduler processes serially and
            # multiple queued jobs would just queue behind the active one
            # without obvious feedback.
            active = db.get_active_reanalyze_job()
            if active is not None:
                await interaction.followup.send(
                    f"⚠️ Reanalyze job #{active['id']} is already "
                    f"`{active['status']}` ({active['target_count']} target PDFs). "
                    f"Wait for it to complete, then run /reanalyze again. "
                    f"Check `/status` for progress."
                )
                return

            # Post the initial status message so we can edit it later.
            status_msg = await interaction.followup.send(
                f"**Reanalyze queued** ({hours}h window, {filter_label})\n"
                f"Target: {len(target_ids)} PDFs — will start within ~60s on the "
                f"background scheduler.\n"
                f"This job is **persistent**: progress saved to DB after each PDF, "
                f"so a worker restart won't lose your place. The Discord 15-min "
                f"interaction limit no longer matters — completion message will "
                f"be posted to this channel when done."
            )

            # Create the job row. The scheduler's reanalyze_processor will
            # pick it up on its next 60s tick.
            requested_by = str(interaction.user.id) if interaction.user else None
            channel_id = interaction.channel_id
            job_id = db.create_reanalyze_job(
                hours=hours,
                target_pdf_ids=target_ids,
                priority_filter=priority_filter,
                requested_by=requested_by,
                discord_channel_id=channel_id,
                discord_status_message_id=status_msg.id if status_msg else None,
            )
            log.info(
                f"Reanalyze job {job_id} queued: {len(target_ids)} PDFs, "
                f"hours={hours}, filter={priority_filter}, channel={channel_id}"
            )
            try:
                await status_msg.edit(content=(
                    f"**Reanalyze job #{job_id} queued** ({hours}h window, {filter_label})\n"
                    f"Target: {len(target_ids)} PDFs — scheduler will start it within ~60s.\n"
                    f"Progress persisted to DB; check `/status` any time. "
                    f"Final completion message will replace this when done."
                ))
            except Exception:
                pass
        except Exception as e:
            log.error(f"Reanalyze enqueue failed: {e}", exc_info=True)
            await interaction.followup.send(f"Error: {str(e)[:200]}")

    @bot.tree.command(
        name="refresh_profiles",
        description="Force a user-profile refresh via the live bot (no twin-client races)",
    )
    @app_commands.describe(
        password="Admin password",
        force=(
            "When True, bypass the 20-msg delta gate and re-profile EVERY "
            "user above the 30-msg lifetime floor over the 30-day window. "
            "Use after a prompt change to refresh stale dossiers. ~$0.10-0.20 "
            "in Gemini tokens for ~50 users."
        ),
    )
    async def refresh_profiles_command(
        interaction: discord.Interaction,
        password: str,
        force: bool = False,
    ):
        """Trigger _user_profile_refresh_job inline on the live worker.

        Why this exists: running the backfill script via `railway ssh` spawns
        a SECOND discord.Client on the same bot token as this worker, which
        causes gateway-session contention and intermittent WebSocket drops
        mid-scan. Invoking the refresh through a slash command uses the
        worker's already-connected client — no second session, no race.
        Long-running (3-6 min); responds ephemerally on completion.

        `force=True` bypasses the delta gate — every user above the
        30-msg lifetime floor gets re-profiled regardless of how many
        new messages they've accumulated since their last refresh.
        Use after a prompt rewrite to force the new format across all
        existing dossiers in one shot.
        """
        if not await _check_pulse_channel(interaction):
            return
        if settings.command_password and not _password_ok(password):
            await interaction.response.send_message("Invalid password.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            from scheduler.jobs import _user_profile_refresh_job
            log.info(
                "Manual /refresh_profiles triggered by %s (force=%s)",
                interaction.user, force,
            )
            if not await _user_profile_refresh_job(bot=bot, force=force):
                await interaction.followup.send(
                    "A profile refresh is already running. Try again when it finishes.",
                    ephemeral=True,
                )
                return
            mode = "FORCED (all users)" if force else "delta-gated"
            await interaction.followup.send(
                f"✅ Profile refresh complete ({mode}). "
                f"Snapshot pushed to pulse-data branch.",
                ephemeral=True,
            )
        except Exception as e:
            log.error("Manual /refresh_profiles failed: %s", e, exc_info=True)
            await interaction.followup.send(
                f"Refresh failed: {str(e)[:300]}",
                ephemeral=True,
            )

    @bot.tree.command(
        name="backfill_member_trades",
        description="Extract historical member-mode trades from chat_messages into analyst_trades",
    )
    @app_commands.describe(
        password="Admin password",
        days="Window (days). Default 14 — matches the points-ledger window.",
        max_rows=(
            "Hard cap on candidate rows processed (cost guard). Default 500 "
            "is safe — each row is one Gemini OCR call ~$0.0003."
        ),
        dry_run="When true, prints what WOULD be written but doesn't insert.",
    )
    async def backfill_member_trades_command(
        interaction: discord.Interaction,
        password: str,
        days: int = 14,
        max_rows: int = 500,
        dry_run: bool = False,
    ):
        """One-shot backfill: walks chat_messages for posts in
        eager-OCR alert channels by non-callers in the last N days,
        runs extract_trade_from_caption against (content + OCR text),
        and writes analyst_trades rows with tracking_mode='member'.
        Idempotent — dedup'd on (discord_message_id, attachment_id=0)
        so re-running picks up where prior runs left off.

        Why this command exists rather than railway ssh: SSH sessions
        time out at ~10 min; the extraction loop can run 5-15 min for
        the full window. Running inline on the live worker uses the
        already-warm Gemini client and avoids the SSH timeout / key
        management entirely.
        """
        if not await _check_pulse_channel(interaction):
            return
        if settings.command_password and not _password_ok(password):
            await interaction.response.send_message("Invalid password.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            from scripts.backfill_member_trades import run_backfill
            log.info(
                "Manual /backfill_member_trades triggered by %s (days=%d, max=%d, dry=%s)",
                interaction.user, days, max_rows, dry_run,
            )
            result = await run_backfill(
                days=days, max_rows=max_rows, dry_run=dry_run,
            )
            # Compose ephemeral summary
            counts = result["counts"]
            lines = [
                f"✅ Backfill complete ({'DRY RUN' if dry_run else 'LIVE'})",
                f"Window: last {result['days']}d",
                f"Candidates scanned: {result['candidate_count']}",
                "",
                "**Status breakdown:**",
            ]
            for status in sorted(counts.keys()):
                lines.append(f"  - `{status}`: {counts[status]}")
            if result["details"]:
                tag = "Would-write" if dry_run else "Wrote"
                lines.append("")
                lines.append(f"**{tag} (first 15):**")
                for d in result["details"][:15]:
                    lines.append(
                        f"  - {d['posted_at'][:16]} `{d.get('action') or '?'} "
                        f"{d.get('ticker') or '?'} {d.get('strike') or '?'} "
                        f"exp={d.get('expiry') or '?'} gain={d.get('gain_pct') or '?'}` "
                        f"(uid={d['author_id']})"
                    )
            body = "\n".join(lines)
            # Discord 2000-char limit on follow-up content
            if len(body) > 1900:
                body = body[:1900] + "\n…(truncated)"
            await interaction.followup.send(body, ephemeral=True)
        except Exception as e:
            log.error("Manual /backfill_member_trades failed: %s", e, exc_info=True)
            await interaction.followup.send(
                f"Backfill failed: {str(e)[:300]}",
                ephemeral=True,
            )

    @bot.tree.command(
        name="refresh_chat",
        description="Force a chat-message catch-up scan over the last 30 days (gap recovery)",
    )
    @app_commands.describe(
        password="Admin password",
        full_window=(
            "true = ignore latest-stored timestamp and scan the full "
            "30d window (use when there are gaps in stored data). "
            "false = normal resume from latest-stored - 1h buffer."
        ),
    )
    async def refresh_chat_command(
        interaction: discord.Interaction,
        password: str,
        full_window: bool = False,
    ):
        """Trigger run_chat_catchup inline on the live worker. Used to
        force-fill gaps in chat_messages that the normal on_ready /
        on_resumed catch-up missed (e.g. when an early scan failed and
        live ingestion has since moved MAX(posted_at) past the gap,
        hiding it from the resume logic). Channel-allowlisted +
        password-gated; ephemeral response since the body is admin
        diagnostics.
        """
        if not await _check_pulse_channel(interaction):
            return
        if settings.command_password and not _password_ok(password):
            await interaction.response.send_message("Invalid password.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            from chat_ingestion.watcher import run_chat_catchup
            log.info(
                "Manual /refresh_chat triggered by %s (full_window=%s)",
                interaction.user, full_window,
            )
            n_new = await run_chat_catchup(
                bot,
                reason=f"manual/{interaction.user}",
                force=True,
                force_full_window=full_window,
            )
            await interaction.followup.send(
                f"✅ Chat catch-up complete. Stored **{n_new}** new "
                f"rows" + (
                    " (full 30-day window scan)"
                    if full_window else " (resume-from-latest scan)"
                ) + ".",
                ephemeral=True,
            )
        except Exception as e:
            log.error("Manual /refresh_chat failed: %s", e, exc_info=True)
            await interaction.followup.send(
                f"Catch-up failed: {str(e)[:300]}",
                ephemeral=True,
            )

    # --- DISABLED in slash menu (2026-05-14) ----------------------------------
    # /clearqueue is a destructive admin tool that should not be in everyone's
    # picker. Function preserved — uncomment the decorators below if you need
    # to purge a stuck queue. (Alternatively, run db.clear_pending_queue()
    # directly via `railway ssh`.)
    # @bot.tree.command(name="clearqueue", description="Delete pending (DOWNLOADED) PDFs from the queue — destructive, cancels backlog")
    # @app_commands.describe(
    #     password="Admin password",
    #     confirm="Set true to skip the >500 safety check for large purges",
    # )
    async def clearqueue_command(interaction: discord.Interaction, password: str, confirm: bool = False):
        if not await _check_pulse_channel(interaction):
            return
        if settings.command_password and not _password_ok(password):
            await interaction.response.send_message("Invalid password.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        try:
            pending = db.count_pending_queue()
            if pending == 0:
                await interaction.followup.send("Queue is already empty — nothing to clear.")
                return
            if pending > 500 and not confirm:
                await interaction.followup.send(
                    f"⚠️ {pending:,} pending PDFs — this is a large purge. "
                    f"Re-run with `confirm:True` to proceed."
                )
                return

            count = db.clear_pending_queue()
            await interaction.followup.send(
                f"Cleared **{count:,}** pending PDFs from the queue. "
                f"Process job will idle until new uploads arrive."
            )
        except Exception as e:
            log.error(f"Clear queue failed: {e}", exc_info=True)
            await interaction.followup.send(f"Error: {str(e)[:200]}")

    # --- DISABLED in slash menu (2026-05-14) ----------------------------------
    # /seedcursor is a one-shot recovery tool used after Dropbox-cursor
    # mishaps. Not needed in normal operation. Uncomment to re-expose.
    # @bot.tree.command(name="seedcursor", description="Seed Dropbox cursor to current state (skips backfill on next poll)")
    # @app_commands.describe(password="Admin password")
    async def seedcursor_command(interaction: discord.Interaction, password: str):
        if not await _check_pulse_channel(interaction):
            return
        if settings.command_password and not _password_ok(password):
            await interaction.response.send_message("Invalid password.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        try:
            from pipeline.orchestrator import seed_dropbox_cursor_to_now
            ts = seed_dropbox_cursor_to_now()
            await interaction.followup.send(
                f"Dropbox cursor seeded at `{_fmt_ts(ts)}`. "
                "Next 15-min poll will only pick up NEW uploads."
            )
        except Exception as e:
            log.error(f"Seed cursor failed: {e}", exc_info=True)
            await interaction.followup.send(f"Error: {str(e)[:200]}")

    @bot.tree.command(
        name="reminders",
        description="Show upcoming scheduled channel reminders",
    )
    async def reminders_command(interaction: discord.Interaction):
        if not await _check_pulse_channel(interaction):
            return
        from datetime import datetime as _dt
        import pytz as _pytz
        from reminders import calendar as _cal
        tz = _pytz.timezone(settings.timezone)
        today = _dt.now(tz).date()
        try:
            entries = _cal.load_calendar()
            up = _cal.upcoming(entries, today)
        except Exception as e:
            log.warning(f"/reminders: calendar load failed: {e}")
            up = []
        if not up:
            await interaction.response.send_message(
                "📅 No upcoming reminders on the calendar.", ephemeral=False
            )
            return
        lines = []
        for e in up[:25]:
            leads = ", ".join(
                "day-of" if l == 0 else f"{l}d"
                for l in e.get("lead_days", [])
            )
            lines.append(
                f"**{_cal._fmt_date(e['_date'])}** — {e['event']}"
                + (f"  _(lead: {leads})_" if leads else "")
            )
        embed = discord.Embed(
            title="📅 Upcoming reminders",
            description="\n".join(lines),
            color=0xF1C40F,
        )
        await interaction.response.send_message(embed=embed, ephemeral=False)

    @bot.tree.command(name="status", description="Show pipeline health and DB state")
    async def status_command(interaction: discord.Interaction):
        if not await _check_pulse_channel(interaction):
            return
        today = db.get_today_stats()
        full = db.get_pipeline_stats()

        embed = discord.Embed(
            title="Pipeline Status",
            description="PDFs are processed then deleted from disk. Only analysis JSON is stored in DB.",
            color=0x3498DB,
        )

        # Today
        embed.add_field(
            name="Today",
            value=(
                f"Ingested: **{today['total']}** | "
                f"Processed: **{today['processed']}** | "
                f"Pending: **{today['pending']}** | "
                f"Failed: **{today['failed']}**"
            ),
            inline=False,
        )

        # All-time DB state
        status_parts = [f"{s}: {c}" for s, c in full["status_counts"].items()]
        embed.add_field(
            name=f"Total in DB ({full['total_pdfs']} PDFs)",
            value=" | ".join(status_parts) or "empty",
            inline=False,
        )

        # Upload volume windows — what would feed a pulse right now
        lines = [f"Last 24h: **{full.get('uploads_last_24h', 0)}** uploaded"]
        since_last = full.get("uploads_since_last_scheduled")
        if since_last is not None:
            lines.append(f"Since last scheduled pulse: **{since_last}** uploaded")
        else:
            lines.append("Since last scheduled pulse: n/a (no scheduled pulse yet)")
        embed.add_field(
            name="Upload volume (by Dropbox upload time)",
            value="\n".join(lines),
            inline=False,
        )

        # Priority breakdown — always show all three so zeros are visible
        priority_counts = full.get("priority_counts") or {}
        pri_parts = [f"{p}: {priority_counts.get(p, 0)}" for p in ("high", "medium", "low")]
        embed.add_field(
            name="Priority mix",
            value=" | ".join(pri_parts),
            inline=False,
        )

        # Upload date range — tells user how far back the analyses reach
        if full["earliest_upload"] and full["latest_upload"]:
            embed.add_field(
                name="Upload range in DB",
                value=f"Earliest: `{_fmt_ts(full['earliest_upload'])}`\nLatest: `{_fmt_ts(full['latest_upload'])}`",
                inline=False,
            )

        # Tokens all-time
        embed.add_field(
            name="Tokens (all-time)",
            value=f"In: {full['input_tokens']:,} | Out: {full['output_tokens']:,}",
            inline=False,
        )

        # Gemini spend per feature, last 7 days, from the call ledger
        # (2026-09-29). Estimated at list prices; the AI Studio spend
        # page is the bill.
        try:
            spend = db.gemini_spend(days=7)
            if spend:
                total = sum(r["usd"] for r in spend)
                dev = sum(r["usd"] for r in spend if r["development"])
                lines = [f"production ${total - dev:.2f} · development ${dev:.2f}"] + [
                    f"{r['caller']}{' (dev)' if r['development'] else ''}: ${r['usd']:.2f} · {r['calls']:,} calls · "
                    f"{r['input_tokens'] / 1e6:.1f}M in / {r['output_tokens'] / 1e3:.0f}K out"
                    for r in spend[:8]
                ]
                embed.add_field(
                    name=f"Gemini spend, 7d (est. ${total:.2f})",
                    value="\n".join(lines)[:1024],
                    inline=False,
                )
        except Exception as e:
            log.warning(f"/status: gemini spend unavailable: {e}")

        # Opus-bridge ingestion stats (last 24h) — only show if backend
        # is set to opus_bridge OR there's any historical bridge activity.
        from datetime import datetime, timedelta
        bridge_cutoff = (datetime.utcnow() - timedelta(hours=24)).isoformat()
        bridge = db.count_bridge_outcomes_since(bridge_cutoff)
        if settings.high_ingestion_backend == "claude_lane" or bridge["total"] > 0:
            backend = settings.high_ingestion_backend
            n_total = bridge["total"]
            n_completed = bridge["completed"]
            n_fallback = bridge["fallback_to_gemini"]
            n_pending = bridge["pending"] + bridge["committed"]
            n_failed = bridge["failed"]
            success_rate = (
                f"{100 * n_completed / n_total:.0f}%"
                if n_total else "n/a"
            )
            lane = "Claude" if backend == "claude_lane" else "Opus"
            embed.add_field(
                name=f"HIGH hand-off, last 24h (backend={backend})",
                value=(
                    f"Total: **{n_total}** | Completed via {lane}: **{n_completed}** ({success_rate})\n"
                    f"Gemini after fallback: **{bridge['gemini_done']}** | Fallback queued: **{n_fallback}** | "
                    f"In-flight: **{n_pending}** | Hard failed: **{n_failed}**"
                ),
                inline=False,
            )

        # Pulse history
        pulse_lines = []
        if full["last_daily_pulse"]:
            d = full["last_daily_pulse"]
            sent = "sent" if d["discord_sent_at"] else "NOT sent"
            pulse_lines.append(f"**Last scheduled:** {_fmt_ts(d['created_at'])} ({d['pdf_count']} PDFs, {sent})")
        else:
            pulse_lines.append("**Last scheduled:** never")
        if full["last_manual_pulse"]:
            m = full["last_manual_pulse"]
            pulse_lines.append(f"**Last manual:** {_fmt_ts(m['created_at'])} ({m['pdf_count']} PDFs)")
        embed.add_field(name="Pulses", value="\n".join(pulse_lines), inline=False)

        # Dropbox state
        cursor_state = "✅ seeded" if full["cursor_set"] else "❌ unset (next poll will backfill!)"
        embed.add_field(
            name="Dropbox watcher",
            value=f"Cursor: {cursor_state}\nLast poll: `{_fmt_ts(full['last_poll_at'])}`",
            inline=False,
        )

        # Last 5 PDFs ingested
        recent = full.get("recent_pdfs") or []
        if recent:
            lines = []
            for r in recent:
                ts = _fmt_ts(r.get("created_at"))
                pri = (r.get("priority") or "-").lower()
                name = (r.get("file_name") or "")[:55]
                lines.append(f"`{ts}` · **{pri}** · {name}")
            embed.add_field(
                name="Last 5 ingested",
                value="\n".join(lines)[:1024],  # Discord field limit
                inline=False,
            )

        # Reanalyze jobs — surface active/recent so the user can see if a
        # /reanalyze is in flight, queued, or recently completed without
        # spelunking the DB.
        recent_jobs = db.get_recent_reanalyze_jobs(limit=3)
        if recent_jobs:
            lines = []
            for j in recent_jobs:
                done = (
                    len(_safe_json(j.get("processed_pdf_ids")))
                    + len(_safe_json(j.get("failed_pdf_ids")))
                    + len(_safe_json(j.get("bridge_queued_pdf_ids")))
                )
                tot = j.get("target_count") or 0
                pct = int(100 * done / tot) if tot else 0
                created = _fmt_ts(j.get("created_at"))
                lines.append(
                    f"`#{j['id']}` `{created}` · **{j['status']}** · "
                    f"{done}/{tot} ({pct}%) · {j['hours']}h"
                )
            embed.add_field(
                name="Reanalyze jobs (recent 3)",
                value="\n".join(lines)[:1024],
                inline=False,
            )

        await interaction.response.send_message(embed=embed)

    # --- DISABLED in slash menu (2026-05-14) ----------------------------------
    # /reprocess retries a single failed PDF by filename. Built-in scheduler
    # auto-retries failed PDFs up to MAX_RETRY_COUNT, so manual reprocess is
    # rarely needed. Uncomment to re-expose.
    # @bot.tree.command(name="reprocess", description="Retry a failed PDF by filename")
    # @app_commands.describe(filename="The PDF filename to reprocess")
    async def reprocess_command(interaction: discord.Interaction, filename: str):
        if not await _check_pulse_channel(interaction):
            return
        await interaction.response.defer(thinking=True)

        try:
            conn = db.get_connection()
            row = conn.execute(
                "SELECT * FROM pdf_files WHERE file_name LIKE ? AND status = 'FAILED'",
                (f"%{filename}%",),
            ).fetchone()

            if not row:
                await interaction.followup.send(f"No failed PDF found matching '{filename}'")
                return

            pdf_data = dict(row)
            db.update_pdf_status(pdf_data["id"], "DOWNLOADED")

            from pipeline.orchestrator import process_single_pdf
            result = await process_single_pdf(pdf_data)

            if result:
                await interaction.followup.send(
                    f"Reprocessed '{pdf_data['file_name']}' successfully. "
                    f"Priority: {result.priority}, Source: {result.source}"
                )
            else:
                await interaction.followup.send(f"Reprocessing '{pdf_data['file_name']}' failed.")
        except Exception as e:
            log.error(f"Reprocess failed: {e}", exc_info=True)
            await interaction.followup.send(f"Error: {str(e)[:200]}")

    @bot.tree.command(name="ask", description="Gemini powered")
    async def ask_command(interaction: discord.Interaction, question: str):
        question = (question or "").strip()
        if not question:
            await interaction.response.send_message("Ask a question first.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        try:
            user_id = interaction.user.id if interaction.user else 0
            # stored chat this turn may read: the channels the asker sees
            data_access.set_for(interaction.guild, interaction.user)
            chat_context, chat_author_ids = await _fetch_chat_context(
                interaction.channel,
                bot_user_id=bot.user.id if bot.user else None,
                bot_client=bot,
            )
            fetched_urls = await _maybe_fetch_user_urls(question)
            # Profile lookup: ASKER + anyone the question mentions
            # by name or @-mention. Deliberately NOT including
            # chat_author_ids (everyone speaking in recent chat) —
            # that produced 10-15 profiles per call and a
            # cross-attribution risk where the model could pull
            # one user's material against another. The recent-chat
            # block still shows everyone's LITERAL MESSAGES; they
            # just don't get their dossier loaded unless they're
            # the asker or explicitly named.
            mentioned_ids = []
            try:
                mentioned_ids = db.find_users_mentioned_in_text(question)
            except Exception as e:
                log.warning(f"Name-mention lookup failed: {e}")
            # Profile auto-load scope: asker + raw <@USER_ID> mentions
            # TYPED into the slash question (parity with the @mention
            # path's first-class Discord mentions — added 2026-06-10;
            # previously slash loaded asker only). Literal-name-match
            # users still go through the lookup_user_profile tool on
            # both paths (deliberate — avoids dossier cross-loading).
            raw_mention_ids = [
                int(m) for m in re.findall(r"<@!?(\d{15,21})>", question or "")
            ]
            profile_ids = list(set(
                ([user_id] if user_id else []) + raw_mention_ids
            ))
            # Subject-verbatim (parity with @mention path): when the
            # question references OTHER users, inject their recent
            # verbatim messages so the model can quote receipts instead
            # of paraphrasing from profiles.
            try:
                _sv_ids = list(set(mentioned_ids + raw_mention_ids))
                if _sv_ids:
                    subject_verbatim = _format_subject_verbatim_block(
                        _sv_ids,
                        exclude_user_id=user_id,
                    )
                    if subject_verbatim:
                        question = f"{subject_verbatim}\n\n{question}"
            except Exception as e:
                log.warning(f"Subject-verbatim injection failed (/ask): {e}")
            # Filled by _answer_with_gemini when this turn publishes a
            # caller's open book; read back after the send.
            _ask_out_meta: dict = {}
            asker = interaction.user
            # Resolve raw <@USER_ID> mentions in the question to readable
            # @DisplayName (username) so Gemini can connect them to the
            # WHO'S TALKING profiles (also keyed by username).
            question = await _resolve_mentions_in_text(
                bot, interaction.guild, question
            )
            _ch_id = getattr(interaction.channel, "id", None)
            embed = await _answer_with_gemini(
                question,
                user_id,
                chat_context=chat_context,
                fetched_urls=fetched_urls,
                profile_user_ids=profile_ids,
                asker_display_name=(
                    getattr(asker, "display_name", None)
                    or getattr(asker, "name", "")
                    or ""
                ),
                asker_username=getattr(asker, "name", "") or "",
                channel_name=getattr(interaction.channel, "name", "") or "",
                channel_id=int(_ch_id) if _ch_id is not None else None,
                out_meta=_ask_out_meta,
            )
            _embeds, _qfiles = _normalize_ask_result(embed)
            _sent_msg = await interaction.followup.send(
                embeds=_embeds, **({"files": _qfiles} if _qfiles else {}),
                wait=True,
            )
            _record_published_book(_ask_out_meta, _sent_msg, _ch_id)
            _text_embed = next(
                (e for e in _embeds if e.description), None)
            # Cross-window anti-recycling: persist the bot's answer so the
            # next /ask from this asker in this channel can see what hooks
            # we already pulled — see ask_bot_answers table in db.py.
            try:
                if (user_id and _ch_id is not None and _text_embed
                        and _text_embed.description):
                    db.record_ask_bot_answer(
                        asker_user_id=int(user_id),
                        channel_id=int(_ch_id),
                        question=question,
                        answer=_text_embed.description or "",
                        turn=_ask_out_meta.get("turn"),
                    )
            except Exception as e:
                log.info(
                    f"record_ask_bot_answer (/ask slash) failed (non-fatal): {e}"
                )
        except Exception as e:
            log.error(f"/ask failed: {e}", exc_info=True)
            await interaction.followup.send(f"Error: {str(e)[:200]}")

    @bot.event
    async def on_message(message: discord.Message):
        # Ignore the bot's own messages + other bots.
        if message.author.bot:
            return

        # Persistent chat ingestion — store EVERY non-bot message in
        # configured channels so downstream consumers (claim verification,
        # profile refresh, analytics) can read locally instead of scanning
        # Discord history. Best-effort, never blocks downstream handlers.
        try:
            from chat_ingestion.watcher import ingest_message
            await ingest_message(message)
        except Exception as e:
            log.warning(f"Chat ingestion dispatch failed: {e}")

        # Dispatch to the analyst-log watcher.
        # - If the channel is owned by a configured analyst caller: fire
        #   in caller mode (writes the row, posts the announce embed).
        # - Else, if the channel is in `chat_eager_ocr_channels` (the
        #   shared alert rooms + the two new caller channels not yet
        #   wired through analyst_callers): fire in member mode (writes
        #   the row, NO announce, never bleeds into caller /ask context).
        # - Else: skip — the message isn't from a trade-tracking channel.
        # Runs side-by-side with @mention handling below.
        try:
            import channel_config
            chan_name = getattr(message.channel, "name", None)
            matched_caller = (
                channel_config.caller_for(message.channel) if chan_name else None
            )
            if matched_caller:
                from analyst_log.watcher import watch_message
                await watch_message(
                    bot, message, caller=matched_caller, tracking_mode="caller",
                )
            elif chan_name:
                if channel_config.eager_ocr(message.channel):
                    from analyst_log.watcher import watch_message
                    await watch_message(
                        bot, message, caller=None, tracking_mode="member",
                    )
        except Exception as e:
            log.error(f"Analyst watcher dispatch failed: {e}", exc_info=True)

        # Caller corrections to a book the bot just published. Runs in
        # EVERY channel, not just the caller's alerts channel — the
        # whole point is that the correction lands wherever the book was
        # published, which is wherever someone asked. Independent of the
        # mention/reply trigger below: BK's "No AVGO" and "No MU
        # anymore" carried no ping and no reply reference, so gating
        # this on the bot deciding to respond would have missed both.
        try:
            from analyst_log.book_reply import handle_book_correction
            await handle_book_correction(bot, message)
        except Exception as e:
            log.error(f"Book-correction dispatch failed: {e}", exc_info=True)

        # Respond when the bot is explicitly @-mentioned OR when the
        # message is a DIRECT REPLY to one of the bot's own messages.
        # 2026-07-10: 2pale replied to the bot with an image-only SOXL
        # receipt and no ping — the mention-only trigger dropped it
        # entirely; his follow-up ping carried no image, and the bot
        # graded a screenshot it never saw ("6.1x isn't 7x"). A reply
        # to the bot IS addressed to the bot; ping on/off shouldn't
        # decide whether it gets read.
        _is_reply_to_bot = False
        if bot.user is not None and getattr(message, "reference", None):
            _ref = message.reference
            _ref_msg = getattr(_ref, "resolved", None)
            if _ref_msg is None and getattr(_ref, "message_id", None):
                # Gateway didn't resolve the parent (older message) —
                # one fetch; failure just means mention-only behavior.
                try:
                    _ref_msg = await message.channel.fetch_message(
                        _ref.message_id
                    )
                except Exception as _e:
                    # WAS a bare silent except. When this fires the
                    # trigger silently degrades to mention-only, so a
                    # reply-to-bot stops firing and looks identical to a
                    # message that never triggered at all. Logged so the
                    # next occurrence is diagnosable instead of invisible.
                    log.warning(
                        "reply-parent fetch FAILED for message id=%s in "
                        "#%s (parent id=%s): %s: %s — reply-to-bot "
                        "trigger degrades to mention-only for this turn",
                        message.id,
                        getattr(message.channel, "name", "?"),
                        getattr(_ref, "message_id", "?"),
                        type(_e).__name__, _e,
                    )
                    _ref_msg = None
            _ref_author = getattr(_ref_msg, "author", None)
            _is_reply_to_bot = bool(
                _ref_author
                and getattr(_ref_author, "id", None) == bot.user.id
            )
            # A reply to the bot fires EVEN when it @-tags another user
            # (user decision 2026-07-11, reversing a one-day stand-down):
            # replying to the bot's message is engaging the bot, and the
            # bot holding its own in a three-way exchange is the point.
            # The roast-recycle guard keeps repeat material from shipping
            # when it does jump in.
        if bot.user is None or (
            bot.user not in message.mentions and not _is_reply_to_bot
        ):
            await bot.process_commands(message)
            return
        # Strip the mention(s) from the content to get the actual question.
        content = message.content or ""
        for mention in (f"<@{bot.user.id}>", f"<@!{bot.user.id}>"):
            content = content.replace(mention, "")
        question = content.strip()
        # If the user just tagged the bot with NO question text but
        # the message is a reply or a forward, treat the referenced
        # content as the implicit subject and ask the bot to weigh in.
        # Without this, a "@bot" reply with no comment hits the
        # "Mention me with a question" wall even though there's
        # clearly something to engage with (the parent message or
        # forwarded post). The default prompt nudges the bot to
        # respond ABOUT the referenced content; the reply/forward
        # resolution later in this handler injects the actual content.
        if not question:
            has_reference = bool(getattr(message, "reference", None))
            has_snapshot = bool(getattr(message, "message_snapshots", None))
            # A bare tag/reply with an image attached IS the question —
            # "read this" (receipt, chart, screenshot).
            has_images = bool(getattr(message, "attachments", None))
            if has_reference or has_snapshot or has_images:
                question = "Weigh in on this."
            else:
                await message.reply(
                    "Mention me with a question and I'll search the web for you.",
                    mention_author=False,
                )
                return
        try:
            async with message.channel.typing():
                # stored chat this turn may read: the channels the asker sees
                data_access.set_for(message.guild, message.author)
                chat_context, chat_author_ids = await _fetch_chat_context(
                    message.channel,
                    exclude_message_id=message.id,
                    bot_user_id=bot.user.id if bot.user else None,
                    bot_client=bot,
                )
                fetched_urls = await _maybe_fetch_user_urls(question)
                # Scoped profile lookup: ASKER + anyone explicitly
                # named in the question (via Discord @-mention or
                # display-name match). chat_author_ids (everyone
                # speaking in recent chat) deliberately NOT included
                # — see /ask slash command path for the rationale.
                # Reply/forward parent author gets added below.
                mentioned_ids = []
                try:
                    mentioned_ids = db.find_users_mentioned_in_text(question)
                    for u in (message.mentions or []):
                        if not u.bot and u.id != message.author.id:
                            mentioned_ids.append(u.id)
                except Exception as e:
                    log.warning(f"Name-mention lookup failed: {e}")
                # Profile auto-load scope: asker + Discord first-class
                # @-mentions + reply/forward author (the latter is added
                # below when ref_uid is resolved). Literal name matches
                # in question text or reply-parent text no longer trigger
                # profile load — those go through lookup_user_profile.
                # mentioned_ids is still used for subject-verbatim.
                profile_ids = list(set(
                    [message.author.id]
                    + [u.id for u in (message.mentions or []) if not u.bot]
                ))

                # Inject the asker's recent verbatim messages from
                # chat_messages so the model has the actual receipts
                # available if the question references them or if the
                # asker challenges a prior claim with "show me where I
                # said that." Cheap (~50 msgs × ~80 chars = 4 KB) and
                # closes the gaslight loop end-to-end — without this
                # block the model has to rely on the asker's profile
                # (which summarizes but doesn't quote) and the recent
                # chat window (which may not include older receipts).
                # Asker-verbatim block disabled — recent channel chat
                # (50 msgs, 24h) + the asker's profile in WHO'S TALKING
                # already give the model plenty of context about the
                # asker. The verbatim helper (_format_asker_verbatim_block)
                # is kept in the file as dead code in case we want to
                # re-enable for specific rebuttal patterns later.

                # Mention-aware verbatim: when the question references
                # OTHER users (Discord @-mentions or known display-name
                # mentions), inject their recent chat too. Same shape
                # as the asker block, narrower window. Skips the asker
                # since they're already covered.
                try:
                    if mentioned_ids:
                        subject_verbatim = _format_subject_verbatim_block(
                            mentioned_ids,
                            exclude_user_id=message.author.id,
                        )
                        if subject_verbatim:
                            question = f"{subject_verbatim}\n\n{question}"
                except Exception as e:
                    log.warning(f"Subject-verbatim injection failed: {e}")

                # Resolve any referenced message (reply parent or
                # forward snapshot). Discord forwards carry the snapshot
                # content INLINE — not in message.content — so without
                # this the bot would only see the asker's caption ("make
                # him feel better") and miss the actual forwarded post.
                (
                    ref_content,
                    ref_uid,
                    ref_display,
                    ref_attachments,
                ) = await _resolve_referenced_message(bot, message)

                # Add the original author to profile context so the bot
                # has their personality dossier (e.g. forwarding someone
                # crying → bot can address them by name + voice).
                if ref_uid and ref_uid != message.author.id:
                    profile_ids = list(set(profile_ids + [ref_uid]))

                # Subject-detection from reply-parent content.
                # When the asker replies to a previous message that names
                # someone, name-mentions in the parent's text still inform
                # mentioned_ids (for subject-verbatim quoting). Under the
                # narrowed-scope design (2026-06-01), reply-parent name
                # matches no longer auto-load profiles — that goes through
                # lookup_user_profile tool calls. The reply-parent's AUTHOR
                # still triggers profile load below (ref_uid handling).
                # The bot's own earlier answer is not a member's text:
                # "Uncle Sam" in it loaded member Sam (2026-10-08 audit).
                _ref_is_bot = bool(bot.user is not None and ref_uid
                                   and int(ref_uid) == bot.user.id)
                if ref_content and not _ref_is_bot:
                    try:
                        ref_mentioned = db.find_users_mentioned_in_text(
                            ref_content
                        )
                        for uid in ref_mentioned:
                            if uid != message.author.id and (
                                bot.user is None or uid != bot.user.id
                            ):
                                if uid not in mentioned_ids:
                                    mentioned_ids.append(uid)
                    except Exception as e:
                        log.warning(
                            f"Reply-parent name-mention lookup failed: {e}"
                        )

                # Prepend the referenced content to the question so
                # Gemini sees the explicit framing — what was said by
                # whom, and what the asker is asking about it.
                if ref_content:
                    is_forward = bool(
                        getattr(message, "message_snapshots", None)
                    )
                    label = (
                        "FORWARDED MESSAGE"
                        if is_forward
                        else "MESSAGE BEING REPLIED TO"
                    )
                    author_tag = ref_display or "(author not resolved)"
                    if ref_uid:
                        author_tag += f" — user_id {ref_uid}"
                    question = (
                        f"[{label} — from {author_tag}]\n"
                        f'"{ref_content}"\n\n'
                        f"[{(getattr(message.author, 'display_name', None) or message.author.name)}'s message to you]\n"
                        f"{question}"
                    )

                # Scoped image collection: the @mention message + the
                # referenced (reply parent OR forward snapshot) message.
                # Cap at _IMAGE_MAX_PER_CALL total.
                images = await _extract_images_from_message(
                    message,
                    remaining_slots=_IMAGE_MAX_PER_CALL,
                )
                # Pull images from the referenced message's attachments
                # using the same byte-fetch path. Works for both replies
                # and forwards (snapshot.attachments are real Attachment
                # objects with .read()).
                _image_source_msg = message if images else None
                if ref_attachments and len(images) < _IMAGE_MAX_PER_CALL:
                    remaining = _IMAGE_MAX_PER_CALL - len(images)
                    for att in ref_attachments:
                        if remaining <= 0:
                            break
                        ct = (getattr(att, "content_type", None) or "").lower()
                        is_pdf = ct.startswith("application/pdf")
                        if not (ct.startswith("image/") or is_pdf):
                            continue
                        cap = _PDF_MAX_BYTES if is_pdf else _IMAGE_MAX_BYTES
                        if getattr(att, "size", 0) and att.size > cap:
                            continue
                        try:
                            data = await att.read()
                            images.append((data, ct))
                            remaining -= 1
                        except Exception as e:
                            log.info(f"/ask referenced-msg attachment read failed: {e}")

                # Look-back image fallback (2026-07-10): the room's
                # pattern is screenshot first, ask second ("Weigh in on
                # this." 9 seconds after the image, as its own message).
                # If neither the ask nor the referenced message carried
                # an image, scan the asker's OWN last few messages (5-min
                # window) for one so the bot reads the actual receipt
                # instead of grading a screenshot it never saw.
                if not images:
                    try:
                        async for _prev in message.channel.history(
                            limit=8, before=message
                        ):
                            if _prev.author.id != message.author.id:
                                continue
                            _age = (
                                message.created_at - _prev.created_at
                            ).total_seconds()
                            if _age > 300:
                                break
                            if not _prev.attachments:
                                continue
                            _lb = await _extract_images_from_message(
                                _prev, remaining_slots=_IMAGE_MAX_PER_CALL,
                            )
                            if _lb:
                                images = _lb
                                _image_source_msg = _prev
                                log.info(
                                    f"/ask: look-back image pulled from the "
                                    f"asker's message {_prev.id} "
                                    f"({int(_age)}s before the ask)"
                                )
                                break
                    except Exception as e:
                        log.info(f"/ask look-back image scan failed: {e}")

                # Receipt → ledger (2026-07-10): a screenshot handed
                # directly to the bot (reply / tag / look-back) is an
                # entry-or-exit receipt candidate. Route the image-
                # bearing message through the member-mode analyst
                # watcher — OCR → trade extraction → ledger row, no
                # announce; a non-trade image is a silent no-op and the
                # watcher is idempotent by message id. Eager-OCR/caller
                # channels already dispatch in on_message, so only cover
                # the rest.
                if images and _image_source_msg is not None:
                    try:
                        import channel_config as _cc
                        _covered = (
                            _cc.eager_ocr(message.channel)
                            or bool(_cc.caller_for(message.channel))
                        )
                        if not _covered:
                            from analyst_log.watcher import (
                                watch_message as _receipt_watch,
                            )
                            asyncio.create_task(
                                _receipt_watch(
                                    bot, _image_source_msg,
                                    caller=None, tracking_mode="member",
                                ),
                                name=(
                                    f"ask_receipt_ledger_"
                                    f"{_image_source_msg.id}"
                                ),
                            )
                            log.info(
                                f"/ask: receipt-candidate image dispatched "
                                f"to member-mode ledger extraction "
                                f"(msg={_image_source_msg.id})"
                            )
                    except Exception as e:
                        log.info(f"/ask receipt ledger dispatch failed: {e}")

                # Resolve raw <@USER_ID> mentions in the question text
                # so Gemini can connect tagged users to WHO'S TALKING.
                question = await _resolve_mentions_in_text(
                    bot, message.guild, question
                )
                _ch_id = getattr(message.channel, "id", None)
                # Filled by _answer_with_gemini when this turn publishes
                # a caller's open book; read back after the send.
                _ask_out_meta: dict = {}
                embed = await _answer_with_gemini(
                    question,
                    message.author.id,
                    chat_context=chat_context,
                    fetched_urls=fetched_urls,
                    images=images,
                    profile_user_ids=profile_ids,
                    asker_display_name=(
                        getattr(message.author, "display_name", None)
                        or message.author.name
                    ),
                    asker_username=message.author.name,
                    channel_name=getattr(message.channel, "name", "") or "",
                    channel_id=int(_ch_id) if _ch_id is not None else None,
                    out_meta=_ask_out_meta,
                )
                _embeds, _qfiles = _normalize_ask_result(embed)
                _sent_msg = await message.reply(
                    embeds=_embeds, mention_author=False,
                    **({"files": _qfiles} if _qfiles else {})
                )
                _record_published_book(_ask_out_meta, _sent_msg, _ch_id)
                _text_embed = next(
                    (e for e in _embeds if e.description), None)
                # Cross-window anti-recycling: persist the bot's answer.
                try:
                    if (message.author.id and _ch_id is not None
                            and _text_embed and _text_embed.description):
                        db.record_ask_bot_answer(
                            asker_user_id=int(message.author.id),
                            channel_id=int(_ch_id),
                            question=question,
                            answer=_text_embed.description or "",
                            turn=_ask_out_meta.get("turn"),
                        )
                except Exception as e:
                    log.info(
                        f"record_ask_bot_answer (@mention) failed "
                        f"(non-fatal): {e}"
                    )
        except Exception as e:
            log.error(f"@mention /ask failed: {e}", exc_info=True)
            try:
                # Room-voice failure line (2026-07-15: a double-500 shipped
                # "(failed: ServerError: 500 INTERNAL {'error': ...})" as
                # chat text). The raw error stays in logs + the ask-log
                # 'failed' entry; the room gets a human line.
                await message.reply(
                    "→ Gemini choked on that one mid-answer. Run it back "
                    "in a minute.",
                    mention_author=False,
                )
            except Exception:
                pass
        await bot.process_commands(message)

    return bot
