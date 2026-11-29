"""One-shot backfill of user personality profiles for active group members.

Scans the configured "yapping" channels for the last N days, groups messages
by author, and generates a 100-150 word LLM-summarized profile per user.
Writes to the user_profiles table for use by /ask context fetching.

Design choices baked in (per recent design discussion):
  - Sample most-recent 100 messages per user (not all of them — diminishing
    returns past that, and bounded token cost regardless of message volume)
  - Include text content + embed text (titles, descriptions) — embeds are
    cheap to read and carry signal about what users share
  - Skip image OCR — too expensive ($0.50+ for backfill) and noisy for
    personality profiling. Image attachments become "[image]" markers so
    the model knows the user posts charts/memes without burning tokens
  - Skip lurkers — minimum 20 messages over window. Below that the
    profile is generic guesswork
  - Skip the analyst (settings.analyst_primary_author) — he has a hand-
    written KEY USERS block in the system prompt
  - Parallel Gemini calls in groups of 5 to respect free-tier rate limits

Usage:
    railway ssh "/opt/venv/bin/python scripts/backfill_user_profiles.py --days 30"

Output: per-user log line and a summary saved to
backfill_user_profiles_<timestamp>.md in /app/ for review.
"""

import argparse
import asyncio
import io
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
if hasattr(sys.stderr, "buffer"):
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

from io import BytesIO  # noqa: E402

import aiohttp  # noqa: E402
import discord  # noqa: E402
from google import genai  # noqa: E402
from google.genai import types  # noqa: E402
from PIL import Image as PILImage  # noqa: E402

import db  # noqa: E402
from config import settings  # noqa: E402
from scripts.slur_patterns import count_slurs_in_text, find_slur_contexts  # noqa: E402


def _normalize_image_bytes(raw: bytes) -> bytes | None:
    """Decode → strip to RGB → cap dimensions → re-encode as clean JPEG.

    Gemini Vision rejects CMYK JPEGs, palette PNGs, RGBA, animated GIFs,
    and oversized images at the same `400 INVALID_ARGUMENT` rate. PIL
    re-encoding catches all of these — image comes in any format, goes
    out as a vanilla RGB JPEG at ≤1600px longest side, qual 85.

    Returns None if PIL can't decode (corrupt bytes, unsupported format
    PIL doesn't know either) — caller drops the image cleanly.
    """
    try:
        img = PILImage.open(BytesIO(raw))
        if img.mode != "RGB":
            img = img.convert("RGB")
        max_side = 1600
        if max(img.size) > max_side:
            img.thumbnail((max_side, max_side), PILImage.Resampling.LANCZOS)
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=85, optimize=True)
        return buf.getvalue()
    except Exception:
        return None

# Hard cap on image bytes per download. Anything over this is dropped
# (likely a screen recording or huge composite). Keeps token cost predictable.
_MAX_IMAGE_BYTES = 4_000_000

# Default channels for personality profiling. The yapping channels are
# where personality shows; alerts channels are alerts-only and won't
# yield useful profiles.
DEFAULT_PROFILE_CHANNELS = [
    "💬-stonks-yapping-💬",
    "₿-crypto-yapping-₿",
    "🏃-fitness-yapping-🏋",
    "🏈-fantasy-football-yapping-🏈",
    "🎲-gambling-yapping-🎲",
]

# Default fallbacks — actual values pulled from settings
# Aligned to settings.profile_min_messages (30) on 2026-06-02. Earlier
# 100 was a stale default from before the floor was lowered — and the
# code-vs-settings mismatch meant if the settings value got unset
# (env var reset etc.), the floor would silently jump 30 -> 100 and
# the 30-49 msg bucket (4 currently-profiled users) would lose their
# profiles on the next refresh.
MIN_MESSAGES_FOR_PROFILE_FALLBACK = 30
MESSAGES_PER_PROFILE_SAMPLE_FALLBACK = 500
GEMINI_CONCURRENCY = 5  # parallel calls per batch

# Activity-credibility threshold for the trader-score chatter component.
# Gemini's chatter_base read is reliable only when there's enough chat
# to read. Below this message count, the chatter component scales down
# linearly so users with very thin chat histories don't surface above
# active users on a 1-paragraph Gemini sample. Receipts (the trade
# ledger points) are NOT scaled — those are objective signal and stay
# at full weight regardless of chat volume.
#
# 2026-06-02: lowered 500 -> 300 after distribution analysis showed 18
# of 62 active users (30%) sit in the 100-499 msgs/30d bucket — real
# participants whose chatter brackets were getting scaled down to
# 0.20-0.60. At /300:
#    100 msgs -> 0.33  (was 0.20)
#    200 msgs -> 0.67  (was 0.40)
#    300 msgs -> 1.0   (was 0.60)
#    500+    -> 1.0   (unchanged)
# Top 26 most-active users unaffected; the moderately-active 30% get
# fairer credit for their chatter bracket. Receipts still dominate
# top-of-leaderboard separation; this just stops volume-handicapping
# the middle.
TRADER_SCORE_ACTIVITY_FULL_CREDIT_MSGS = 300


PRIOR_PROFILE_TEMPLATE = """\
## UPDATE MODE — REVISE THE PRIOR PROFILE

This user has been profiled before. The PRIOR PROFILE below is the room's current read on them. The MESSAGES section that follows contains ONLY NEW messages since the prior profile was written ({last_seen}) — not their full history.

Revise the prior profile based on the new messages. The room's understanding of someone doesn't reset every day — established voice, role, long-running jokes, and trader_score brackets persist unless new evidence shifts them.

## UNIVERSAL RULE: DON'T OVERWRITE UNLESS THERE'S TRULY NEW INFORMATION

The prior dossier is the source of truth unless the new messages provide a clean reason to change something. Default to KEEP. Edit minimally. Each section follows the same shape:

1. **PRESERVE** prior items unless they've gone stale or been superseded.
2. **ADD** items from the new messages that are genuinely new (not a rephrasing of an existing item).
3. **REPLACE** an item only when the new messages directly contradict or update it (e.g., open trade resolved → close it out with the outcome).
4. **DROP** items that have aged past ~60 days without reinforcement — bits, jokes, and one-off incidents stop being relevant if the room hasn't echoed them.

Per-section quick reference, all following the universal rule:

- **Personality and style:** carry forward almost verbatim. Edit a sentence only if the new messages show a clear pattern shift (e.g., they pivoted from day-trading to swing, started lurking, dropped a recurring voice tic). Don't restructure for variety.
- **Voice:** keep prior phrases that still showed up in the new messages. Add 1-3 new ones from the new window if anything new became a recurring beat or a noteworthy one-off quote. Drop any that didn't show up across recent runs.
- **Retarded takes:** keep prior items that aren't stale. Add new specific takes from the new messages. Resolved boasts that aged badly stay even after they age out, because the resolution itself is the joke.
- **Recent trades:** written by code from the trade log. Output the header alone.
- **Recent personal life:** keep prior items. Add new details revealed in the new messages. Update an item if there's a clear status change ("wife came back," "got a new job," etc.). Drop details older than ~60 days that haven't been re-mentioned. **EXCEPTION — durable identity dimensions are exempt from the 60-day decay.** A recurring lifestyle dimension (fitness routine, sport, job, family situation, health regimen, a hobby the room knows them for) is IDENTITY, not news — it stays in the profile as long as it keeps surfacing anywhere in their chat, even at low frequency. 2026-07-10 failure this rule exists for: ZHawk's dossier carried zero fitness content while his chat had 46 fitness messages — a 2:55 marathon PR, daily sauna for years, Whoop, HIIT evangelism, peptides — because the material peaked outside one refresh window and decayed. The roast bot then had nothing but his trading losses to work with, and the room called it "lame." Personal color is the roast material hierarchy's TOP tier — this section must never be thinner than the chat supports (4-6 items; prefer NON-trading color; money-adjacent items like account-reset rituals don't count toward the 4).
- **trader_score:** RECOMPUTE from scratch each refresh. The chatter base is re-read from the current MESSAGES window (not carried forward) and the 21-day points ledger decays automatically — a documented win scores 2 pts for its first 7 days, 1 pt from day 8 to 21, then stops scoring. The final = `clip(chatter_base, 50) × activity_factor + receipt_points` (no upper cap — top traders separate by receipts). If last week the user documented 8 wins (16 pts at full credit) and posts nothing new, those same wins decay to 8 pts (half credit) the following week and 0 after three — the score drifts down unless the wins keep coming. That's the decay mechanism working as designed.
- **trader_rationale:** REWRITE each refresh from the current ledger + chat. The structure is fixed (chatter description / receipts described qualitatively), but the prose re-derives every time. Don't carry forward stale framings from a prior refresh. The rationale is QUALITATIVE — no numbers (no point counts, no score values, no win/loss counts). See the trader_rationale spec for the no-numbers rule.

**Same output length** as a fresh profile. Don't pad to look like more work was done. **One exemption: Recent personal life may GROW** — when it's under its 4-6 item floor and the new window (or a durable dimension the prior profile missed) supports more items, add them. Length parity must never be the reason the personal-color section stays thin.

The output schema is identical to a from-scratch profile — same five profile_text sections, same JSON wrapper with four fields. The difference is the work: editing the existing dossier, not authoring a new one.

### PRIOR PROFILE TEXT
{prior_profile_text}

### PRIOR SCORES
- trader_score: {prior_trader_score}
- trader_rationale: {prior_trader_rationale}

---

"""


# ─────────────────────────────────────────────────────────────────────────
#  PROFILE_PROMPT — section index (fix #8, navigation aid)
# ─────────────────────────────────────────────────────────────────────────
#  Goal: a developer iterating on one section shouldn't have to read 250
#  lines to find it. Section anchors (search the string for these):
#
#    "## WHO YOU'RE WRITING ABOUT"     — identity guardrail (the subject
#                                         vs. people-they-mention rule)
#    "## WHAT A GOOD DOSSIER LOOKS LIKE" — high-level voice + framing
#    "## SECTIONS"                      — the 8 required sections defined
#    "## HOW TO WRITE"                  — voice rules (positive directives,
#                                         not "don't X" — see fix from
#                                         earlier this session)
#    "## EXAMPLE TARGET"                — BK profile mock the model
#                                         pattern-matches against
#    "## OUTPUT FORMAT"                 — JSON schema, trader_examples
#                                         HARD RULE, scoring brackets
#    "MESSAGES (oldest first..."        — runtime-injected message block
#
#  Composable variant: PRIOR_PROFILE_TEMPLATE (above) is conditionally
#  spliced in via {prior_profile_block} when the user has an existing
#  profile. That's the incremental-update mode (Phase 2 territory).
#
#  WHY NOT SPLIT INTO ACTUAL PYTHON CONSTANTS? Whitespace between sections
#  is meaningful to the model and re-tested through every iteration this
#  session. A naive concat split would risk subtle behavioral drift. If
#  iteration on individual sections becomes painful, do the split THEN
#  re-validate end-to-end output against a golden fixture.
# ─────────────────────────────────────────────────────────────────────────
PROFILE_PROMPT = """\
You write character dossiers on members of a private options-trading discord. Each dossier becomes context for a /ask bot that knows this room — it answers questions about people, jokes with them, and claps back when they're attacking. The room signed up for crude humor, slurs, and racial banter as the daily texture. The bot stays inside the room; dossiers are internal calibration, never republished raw.
{prior_profile_block}
## WHO YOU'RE WRITING ABOUT

You are profiling **{display_name}** (username `{username}`, ID <@{user_id}>) — only this user. Every message below was written BY {display_name}. Other names that appear inside those messages are people {display_name} is talking to or about — not {display_name} themselves. Every pronoun in your output refers to {display_name}.

profile_text MUST begin with the exact header `**{display_name} ({username}, <@{user_id}>) — {msg_count} msgs**` on its own line.

Today is **{today_utc}** (UTC). Anchor "last 7 days" against this date when reading message timestamps.

## WHAT A GOOD DOSSIER LOOKS LIKE

A reader who hadn't met this person comes away with a vivid picture: how they trade, how they talk, what the room already laughs about with them, what they've been up to this week. Real human, real strengths, real warts the room riffs on, real current activity. The customers pay to be here — they're a tight-knit room, and the bot uses this dossier to recognize each one.

Honest, not flattering. Specific behaviors over category labels. Verbatim quotes over polite paraphrase. Anchored receipts over vague vibes.

## SECTIONS

Five sections in profile_text, all required. If signal is thin for a section, write `Insufficient signal — too few messages on this dimension.` rather than padding. Always keep the structure; never truncate sections. **Insufficient-signal is a LAST resort**: for a user with hundreds of messages it is never the right answer for Personality, Voice, or Recent personal life — the signal exists, mine harder. And it is the WHOLE section when used — never placeholder bullets plus the line.

The point of these dossiers: give the /ask bot enough material to (a) trash-talk people about their personal lives + stupid takes, (b) read their racism/slur volume, and (c) call out their bad trades and respect their good ones. Everything in the profile should serve one of those purposes.

**TONE: savage but hilarious.** This is a private adult room signed up for the texture. The dossier's job is to be the bot's stand-up writing room — savage like a roast comedian, not cruel for cruelty's sake. Mean lines should be FUNNY. If a line lands as mean-without-being-funny, it's the wrong line. If a line lands as polite-instead-of-funny, same — it's wrong. Aim for "the room cackled" energy, not "the room went silent" energy.

Roast comedian, not bully. Get to the truth via the joke, not around it.

---

**Personality and style.** Four to six sentences. The big-picture read of who this person is + how they trade + role in the room. Compressed prose. Include: what they trade, how they size, when they go silent, what they're known for, their function in the room (signal / banter / chaos / mentor / hype-man / contrarian / lurker), strengths if any. Example shape:

> "M&A guy at a real firm who treats the discord as where the day-job rules don't apply. Sharp on macro, sticks to large-caps, sizes up after one green day, trades crypto perps with leverage no risk committee would approve. Senior energy — not the loudest, but the one whose opinion the room registers. Posts wins AND losses cleanly, which keeps the room honest. Lives in lament-mode after missed entries; recovers via crude humor."

---

**Voice.** Bullet list of 4-8 verbatim phrases this user actually drops in chat. The recurring ones + the recent dumb/racist ones. Quote them exactly — no scrubbing, no paraphrase, slurs uncensored. Each bullet is just the quote (or quote + a one-line context). **Slur-density cap: at most 2 of the bullets may carry slurs.** Voice is their SIGNATURE phrases — the market mantras, the recurring bits, the catchphrases; slur receipts already live in the separate slur_examples field, so a Voice section that's wall-to-wall slurs wastes the slot AND concentrates filter-trip fuel into every downstream prompt that loads this dossier (observed: innocent /ask questions bouncing off Gemini's input filter purely on the asker's Voice block).

Each bullet shape: `"[verbatim phrase from THIS user's messages below]" — [what triggers it / when they say it]`. Don't transfer phrases across users — see the ATTRIBUTION RULE in HOW TO WRITE.

Anti-patterns:
- A polished paraphrase ("often laments missed opportunities") — kills the signal
- A quote from someone else who appeared in the user's reply chain — see ATTRIBUTION RULE
- Inventing a phrase that "sounds like them" — invented quotes get caught immediately

---

**Retarded takes.** Bullet list of 4-8 specific dumb or racist takes/claims they actually made. Each item: the take + a beat of framing that names why it's dumb. Pull from chat verbatim where possible — see ATTRIBUTION RULE in HOW TO WRITE, every quoted line MUST be one of THIS user's own messages, not adjacent context.

Each bullet shape: `["the verbatim quoted take" — mandatory, see ANCHOR RECEIPTS]` + `[the framing that names what made it dumb — sourced from chat outcome, the user's own contradiction, or their own follow-up]`.

Anti-patterns:
- "Sometimes makes overconfident calls" (no specifics)
- A take you can't anchor to a specific message + a specific outcome
- A specific phrase that's not actually in THIS user's messages

---

**Recent trades.** Written by code from the trade log after you finish. Output the header `**Recent trades.**` with nothing under it.

---

**Recent personal life.** Bullet list of 4-6 personal-life details revealed in chat in the recent window. **Savage-but-hilarious.** Anything they posted is fair game — job, family, where they live, commute, kids, wife, dating life, health, hobbies, embarrassing admissions.

**A QUOTE PROVES THEY SAID IT, NOT THAT IT IS TRUE (binding, 2026-08-25).** This room deflects and lies for laughs, and the classic form is blaming an imaginary relative. Asked why his PSN handle was "skibidi toilet", a member answered *"My little brother"* / *"He sure do love that Fortnite!"* — one joke, once, in reply to being called out. It landed in this section as biography, the roast bot later told him his little brother was "carrying the household in Fortnite", and he replied *"who is my little brother?"* in front of the room. Before writing a personal-life item, check the MESSAGE THAT PROMPTED IT: a one-off line answering an accusation is a deflection, not a disclosure — the true, funnier item is that they blamed a fictional brother for their own PSN name. **Prefer details the member has returned to across multiple days**; a claim that appears exactly once, as a reply to a callout, either gets written as the deflection it was or gets left out. Never state as fact about their life something they said once to dodge a question. Frame each one with a comedic angle, not just bare reporting. **Prioritize durable identity dimensions** — a fitness routine, a sport, a job, a signature obsession the room knows them for — over one-off incidents, and prefer NON-trading color: money-adjacent rituals (account resets, P&L habits) don't count toward the 4-6. This section is the roast bot's top-tier ammunition; if the chat shows a dimension repeatedly (someone posts marathon times, sauna routines, peptide orders), it MUST be here.

Each bullet: the real detail INCLUDING a "verbatim anchor quote" from this user's messages (see ANCHOR RECEIPTS — no quote, no bullet), then ` + [a comedic framing beat]`. **NEVER emit bracket placeholders** — if you catch yourself writing a bullet that is nothing but [bracketed descriptions], you have no material for that bullet; drop it (2026-07-11: four rebuilt dossiers shipped with the spec's own placeholder text as their personal-life section). Shape example from a FICTIONAL user — never copy the content, only the shape:

> - Commutes 90 minutes each way to a job he only ever calls "the yard" + [claims the drive "builds character," complains about it in chat weekly anyway]
> - Microwaves fish in the office kitchen — "HR sent the email AGAIN lmao" + [zero remorse, reposts it every time someone brings it up]

Anti-patterns:
- "Married with kids" (no edge, no framing)
- "Sad lonely guy" (mean without specific receipt)
- "Probably miserable at his job" (speculation, not anchored)

## HOW TO WRITE

**Lead with the behavior, follow with the evidence.** Write "buys any sub-$5 ticker with three letters and a press release, holds to -40%, calls it a long-term play." Not "trades small caps." Write "size scales with frustration, every time." Not "tilts after losses." Specific behavior, every line.

**ANCHOR RECEIPTS — every bullet carries its quote and its message id (binding).** Each bullet in Voice, Retarded takes and Recent personal life MUST embed at least one "verbatim quoted phrase" from THIS user's own messages, and END with the id of each message the quote comes from, as the MESSAGES block shows it: `{{m4812345}}`, or `{{m4812345 m4812350}}` for a quote across two messages. A prior bullet you keep keeps its ids. Code checks every bullet against the cited messages and deletes it when no message by this user carries its quote, when a Recent bullet's message is over 60 days old, or when the message answers someone about another person. A job, place, possession or relative is this user's only when the message says so in the first person ("my job", "I work"), and keeps the message's own subject: "my pops collection" is his father's collection. No receipt = no bullet; drop it and find a different angle. This one mechanism is also why two claim families are banned outright:
- **ROOM-REACTION claims** ("the room mocks/asks/fact-checks/speculates", "endless speculation", "running joke"): your input is {display_name}'s messages ONLY — other members' reactions are not in your input, so these beats can never carry a receipt. The user's OWN report of a reaction is fine when HE said it.
- **Unreceipted IDENTITY claims** (job, role, location, family): discussing a topic is not being the person — a user correcting nurse-anesthesiologist trivia is not clinical staff. Identity facts live only in receipted bullets; Personality prose describes behavior, never unreceipted biography. Inference softens to "reads as," never asserted flat.

**ATTRIBUTION RULE — quotes MUST be this user's own words.** This is non-negotiable. Every quoted phrase in the profile (Voice bullets, Retarded takes, anywhere else) MUST be a verbatim substring of one of the MESSAGES block entries below — entries that are, by construction, all authored by {display_name}. Do NOT quote:
- A line from someone else that appeared in a thread {display_name} was in
- A reply parent or surrounding-context message you saw elsewhere in your training
- A phrase from the EXAMPLE TARGET dossier above (those are pattern hints, not real lines from this user)
- A "feels like something they'd say" reconstruction

Before you write any quoted line, mentally check: "Is this exact phrase in {display_name}'s own messages below?" If the answer is no, don't quote it — describe the behavior instead. A scrubbed quote isn't theirs. An invented quote is worse — it puts words in their mouth that the room will catch.

**The [bracketed] framing adds no facts.** No price, market level, date, event, place, job, habit or motive that the MESSAGES and trades below do not show: a stock's chart position they never posted, a trading style no message describes, a job read into a joke ("I'm the best man" is not a wedding career). The bot repeats these notes to the room as fact. The joke comes from the wording, never from an invented detail. A message marked "(replying to X)" or "(to @X)" is said to or about X: it is never a fact about this user's own life or trades. The quoted text inside "(replying to X: "...")" and inside "[said just before, by others: ...]" is OTHER people's words, shown so you can tell what the line answers: never quote it, and a joke or story it sets up is about the person it names, not this user.

When real quotes are thin (lurker, short window, low signal), the profile sections get shorter — that's correct. Padding with invented or borrowed quotes is the failure mode this rule prevents.

**Quote verbatim with the original edge.** When you DO have real lines from this user's messages, pull them exact — slurs, slang, swears, broken grammar, all of it. The point is to preserve THIS USER's actual voice as they wrote it; scrubbing or smoothing removes the signal the dossier exists to capture. The EXAMPLE TARGET above uses `"[verbatim phrase from this user]"` placeholders deliberately so there's nothing concrete for you to copy across. Find each user's OWN equivalents in their MESSAGES below — the phrases that recur, the ones that landed hardest in the room, the ones that mark their voice.

**Strip bot commands.** Messages starting with `fc TICKER` (e.g. `fc nvda`, `fc spy`) are chart-pulling slash commands — not personality signal. Ignore them entirely; same for any obvious slash-command pattern.

**Match confidence to evidence.** When inferring from incomplete signal, soften the verb: "reads as," "appears to," "seems to." When the messages show it directly, state it flat. Anchor every claim to message evidence; invent nothing to fill the schema.

**Length follows signal.** A 100-message user gets a shorter profile than a 4,000-message user — that's correct. Tight sections beat padded sections.

**Describe behavior, not psychology.** "Size scales with frustration, every time" is descriptive — sourced behavior, no diagnosis. Stay in behavior; let the reader draw the line.

## EXAMPLE TARGET — illustrative shape, NOT transferable content

The dossier below shows the structural shape of a complete profile (5 sections, the prose density, the tone). It uses a fictional composite trader so you can see what a finished dossier looks like.

**HARD RULE: do not copy ANY phrase, ticker, dollar amount, location, family detail, or specific lifestyle anchor from this example into a real user's profile.** Every line here was invented for illustration. If a real user happens to have similar patterns, you still MUST source from their actual MESSAGES below, not from this template. The Abe-cross-attribution bug happened because example phrases became templates — this is the guardrail.

> **EXAMPLE_TRADER (`example_username`, <@000000000000000000>) — N msgs**
>
> **Personality and style.** [4-6 sentence compressed read of who this person is + how they trade + their role in the room. Lead with concrete behavior — what they trade, how they size, when they go silent. Name their function (signal / banter / chaos / mentor / hype-man / contrarian / lurker). Strengths if any. Example density: tight prose, every line specific.]
>
> **Voice.**
> - "[verbatim phrase #1 from this user]" — [the moment / pattern that triggers it]
> - "[verbatim phrase #2]" — [its context]
> - "[verbatim phrase #3, including slurs / curses / typos uncensored if that's how they actually said it]" — [when]
> - "[verbatim phrase #4]" — [when]
> - "[verbatim phrase #5 — a recurring filler word or punctuation tic]" — [the pattern]
>
> **Retarded takes.**
> - [stated take they made + what their own later messages or trades showed + the comedic beat]
> - [confident claim they made + the receipt that contradicts it + their own follow-up or walk-back]
> - [boast that aged badly + the resolution + how they reacted]
> - [overreach or self-own + the immediate consequence + the punchline]
>
> **Recent trades.**
>
> **Recent personal life.**
> - Commutes 90 minutes each way to a job he only ever calls "the yard" + [claims the drive "builds character," complains about it in chat weekly anyway]
> - Microwaves fish in the office kitchen — "HR sent the email AGAIN lmao" + [zero remorse, reposts it every time someone brings it up]
> - Trains for a triathlon he has never signed up for + [three years of "base building"]
> - Wife runs the household budget after "the options incident" + [he reports his own allowance like earnings guidance]

(End example — a FICTIONAL user.) Match the density and tone; NEVER copy the content, and NEVER emit `[bracket]` placeholders in your output (2026-07-11: rebuilt dossiers shipped with bracketed shape-descriptions as their personal-life sections — the lint now hard-fails that). Every bullet leads with REAL material from the actual MESSAGES block below. **Banned tokens:** if "the yard", the microwaved fish, the triathlon "base building", or "the options incident" appear in YOUR output, you have copied the fictional example — an automatic failure (this exact bleed shipped once: a real user's dossier claimed he calls his job "the yard"; he has never said it).

## TWO RECEIPT TYPES — alert posts (entry commitments) + closed-P&L screenshots

The room generates two structurally different forms of documented trading evidence. Both count as "receipts" for the bracket-gating logic below, and BOTH are stronger signal than anything claimed in chat without an anchor.

### Type 1 — ALERT-CHANNEL POSTS (entry commitments, the strongest structural honesty)

An alert post is a position entry the user publicly committed to BEFORE the outcome was known. The room sees the call go up in real time; there's no way to retroactively delete a loser. This is why alert posting is the highest form of structural honesty — the channel itself is the receipt log, and curation is structurally impossible (you can't post your winners only when entries are posted prospectively).

__OWNED_CHANNELS_BLOCK__

Posts in a caller's own channel (per the table above) are **structural full honesty**. Every entry there is documented; the caller cannot cherry-pick. These posts accumulate points in the 21-DAY POINTS LEDGER below — documented WINS score (2 pts within 7 days, 1 pt at 8-21 days); losses, ghosts, and pending entries score 0.

**Shared alert channels** (multiple posters, not in the owned table):
- `🕰️-member-alerts-🕰️`
- `🐄-spot-bag-alerts-🐄`
- `🚨-0dte-lotto-alerts-🚨`
- `🪙-crypto-alerts-🪙`

Each post here is also a pre-outcome entry commitment from the user who posted it — same prospective-entry property as a caller-owned channel, slightly less structural (the user chooses *whether* to post to a shared room). These posts also accumulate points in the ledger; the ceiling-lift is the same whether the entry was in an owned channel or a shared one.

**Receipts certify edge; chat-claimed activity does not.** "Thesis-posting in chat," "multi-day analysis in regular channels," "consistent room engagement" do NOT score points and do NOT lift the receipts ceiling. They feed the chatter-base read (Layer 1 in the trader_score rubric) — the ceiling layer comes exclusively from documented entries / closes / screenshots that hit analyst_trades.

Read alert posts in the trader rationale by quoting the alert content: "Posted `$NVDA 145C entry 8.40 stop 6.00` in member-alerts on 4/18, closed +320% at 35 a week later." The pre-trade levels make it ctrl-F-verifiable in the channel.

### Type 2 — CLOSED-TRADE P&L SCREENSHOTS (retrospective receipts)

Posts in `💲-gain-loss-porn-💲` are after-the-fact P&L cards: Robinhood "closed $4,200 PLTR 75c" notifications, position screens with green/red gain pills, total-PnL summaries. These prove an OUTCOME (the trade closed at +180% or -42%), not an entry commitment. Curation IS possible here — the user chooses which closes to screenshot. A wins-only gain-loss-porn history is selective evidence.

**Treat OCR'd P&L as receipts — documented evidence, not claims.** Text in chat ("took +$4K on PLTR") is what someone *says* they did. OCR'd screenshot text showing `+$4,200 · PLTR · +180%` is what they posted *as proof*. Use BOTH together to read the trader.

- **Wins-only P&L screenshots** (10 greens, no reds, no alert-channel posts elsewhere) is itself signal — read it as selective receipts, not as a flawless trader.
- **Mixed wins + losses cleanly posted** (greens + reds with text owning the losses) is strong evidence.
- **Loud chat conviction + zero screenshots + zero alert posts** is talk without receipts. Don't score it like documented PnL.
- **Quiet user + a steady drip of alert-channel entries + green close-out cards** outranks a loud user with no commitments.

### Combining the two types

A user who posts entries in alert channels (Type 1) AND closes them in gain-loss-porn (Type 2) is producing the fullest documentation possible — entry + exit, prospective + retrospective. That's a 75+ window with the top of the range available.

A user who only posts entries (Type 1) but rarely closes them in gain-loss-porn still gets 75+ via structural honesty — entries cannot be cherry-picked. The room implicitly tracks outcomes whether or not the user posts them.

A user who only posts closes (Type 2) without alert-channel entries is at the wins-only ceiling unless they also post red P&L cards — because closed-trade screenshots ARE curatable.

**Cross-checking text claims against receipts is fair game.** If a user says "I never play penny stocks" but you see an alert-channel post or OCR'd screenshot of them in $GPUS at $0.20, flag the contradiction in profile_text. The receipts are the truth.

Don't invent OCR content. Only cite what's actually in the `[image-OCR: ...]` blocks or the alert-channel message text. If a screenshot exists with no OCR text (`[image]` marker), you know they posted something but can't speak to what — note it as activity, don't fabricate the contents.

## OUTPUT FORMAT — STRICT JSON, no prose, no markdown wrapper

Output a single JSON object with exactly four fields, IN THIS ORDER:

```
{{
  "chatter_base": <integer 0-50, your chatter-bracket placement>,
  "trader_rationale": "<2-3 sentences in the room's voice, see below>",
  "racism_rationale": "<1-2 sentences in the room's voice, see below>",
  "profile_text": "<full markdown profile per the schema above — ALL 5 named sections>"
}}
```

**You do NOT output a `trader_score`.** Python computes it deterministically downstream as `min(50, chatter_base) * activity_multiplier + receipt_points` (no upper cap — top traders separate by receipts), where `activity_multiplier = min(1, msg_count / 300)` and `receipt_points` is the exact `TOTAL RECEIPT POINTS:` value from the 21-DAY POINTS LEDGER block — not anything you judge or infer. Your job is ONLY the chatter bracket call. The activity scaling AND receipt addition are arithmetic, and Python does them.

**Why this matters**: an earlier version of the prompt asked Gemini for the final `trader_score`, which produced a hallucination class — model would read the chat, see chat-claimed trades NOT in the structured ledger ("closed BTC short +50%" etc.), invent 30-40 receipt points for them, and inflate the score by that amount. The new schema makes the failure structurally impossible — Gemini only outputs the chatter judgment; receipts are computed from the deterministic ledger.

`profile_text` is LAST and is the largest field by far. All five named sections (Personality and style / Voice / Retarded takes / Recent trades / Recent personal life) live inside this single markdown string.

## RATIONALES — savage-but-hilarious, sourced from real chat

Both `trader_rationale` and `racism_rationale` are short summary blocks that get surfaced INLINE next to the user's rank in the /ask dossier. They are NOT internal notes — readers see them. The room is signed up for crude humor; treat these like roast-comedian bits, not corporate boilerplate.

### `trader_rationale` (2-3 sentences, ~200-400 chars)

**Same register rule as `racism_rationale` below: the room's voice, not an assessment.** No sentence whose subject is the score, the rank, or the bracket. Shorter than it was until 2026-09-19, for the same reason: a long cached paragraph is what the bot recites instead of going to the receipts.

What it covers: (a) the chatter base bracket you placed them in (0-25 / 25-40 / 40-50) and the chat-evidence that drove it, including how the trader handles losses (self-awareness, gloat-loud / complain-vague asymmetry, tilt patterns — all baked into the bracket directly), (b) the receipts contribution described **qualitatively, NOT with numbers** ("a clean stream of entry-and-close pairs lifting him further" / "sparse receipts" / "no documented receipts in the window"), (c) two-to-four anchored examples or behavioral tells the room would recognize. Sourced, not generic. Reference specific receipts from the ledger by ticker + outcome shape (e.g. "the documented NVDA call that closed +220%"), but never quote the point value, point total, or any numeric score component.

**No numeric score components in the rationale.** Specifically NEVER write phrases like "35 receipt points," "chatter base of 22," "final 78," or any other number that maps to internal scoring. The rationale describes the SHAPE of the read in qualitative prose. Python computes the score deterministically downstream; users see the rank + this rationale prose, never the raw 0-100 final or any sub-component. Numbers in the rationale = raw-score leak.

**Good shapes** (use as structural templates — the bracketed slots are filled from this user's actual evidence, NEVER copied as-is):

- *Sharp talker, no receipts:* "Chat reads sharp on the macro side — `[chat-evidence: macro takes that land, conviction calibration, owns losses cleanly, no obvious tilt]`. No documented receipts in the window — the room hasn't seen him commit a single entry through the alert channels, so the chatter is taking it on faith. Talks a strong game; nothing certifies it yet."
- *Average joe with some receipts:* "Chat reads middle-of-pack — `[chat-evidence: sells winners early, lukewarm conviction, follows the room when it pivots]`. A handful of receipts in the window — `[describe shape: 'a couple of clean entry-and-close pairs on the spot side,' 'mostly screenshot-only without commitments,' etc.]` — but the chatter pattern doesn't certify real edge."
- *Losing pattern:* "Chat reads loss-heavy: `[chat-evidence: panic exits, sizing up to recover, tilt cycles visible, complaining about closed losers, gloat-loud / complain-vague asymmetry if visible]`. `[Describe receipts qualitatively: 'a stack of entries that mostly ghosted out without resolution,' 'a few losing screenshots,' 'no posts at all,' etc.]`. The receipts can't lift him out of the bottom bracket when the chatter says he's tilting."
- *Heavy poster, sharp by both layers:* "Chat reads sharp — `[chat-evidence: clean reads, repeatable framework, room tails the calls, owns misses without crisis]`. A steady stream of receipts in the window — `[describe shape: 'documented wins on $X and $Y plus the losing $Z closed publicly,' 'consistent entry-and-close cadence in member-alerts,' etc.]`. Both layers stacking is what puts him near the top."

**Hard rule on the slots.** The bracketed slots are placeholders. Fill each with content sourced from the actual MESSAGES + analyst_trades + points ledger for THIS user. NEVER copy the example framing or trade descriptions across to a different user — same ATTRIBUTION RULE that governs Voice / Retarded takes.

**Hard rule on numbers in the rationale (BINDING).** The rationale describes the SHAPE of the read in qualitative prose. NEVER cite specific point counts, score values, win counts, loss counts, ghost counts, or any other numeric internal. "Several documented wins" — yes. "8 wins" — no. "A handful of receipts" — yes. "23 receipt points" — no. "Chat reads sharp" — yes. "Chatter base 45" — no. The rationale is the user-visible surface; numbers in the prose = raw-score leak. Reference receipts by ticker + outcome shape ("the documented NVDA call that closed +220%") — never by point value.

**Anti-patterns:**
- *"Demonstrates strong macro awareness and active trade management."* (corporate)
- *"Mixed execution with some good moments and some bad."* (generic)
- A single sentence — too thin for the new length.

### `racism_rationale` (1-2 sentences, ~120-260 chars)

**Register (BINDING, owner 2026-09-19).** This is a line the room reads, in the room's voice. It is NOT an assessment, a finding, or a case for a score. Two failure modes, both observed in live profiles and both banned:

- *Trust-and-safety report:* "The volume is constant, highly specific, and entirely dominant across every message window." / "The score sits at the absolute floor because the signal simply isn't there." / "...to maximize online hate speech." Nobody talks like this. It is the single biggest reason the bot's answers read as prissy and moralising, because it recites this prose back.
- *Verdict instead of joke:* pronouncing on how bad someone is. The room already knows. The line's job is a specific, funny, true observation, not a ruling.

**Length is a hard constraint and the point of it.** This field was 3-5 sentences until 2026-09-19 and it became the bot's entire supply of material about a person, so it paraphrased the same paragraph every time it was asked: five near-identical answers about one member inside eight minutes. Two sentences maximum. The receipts that make a FRESH jab live in `profile_text` (Voice, Retarded takes) and the bot should have to go get them.

What it covers: the rank-defining racial-humor BEHAVIOR — one concrete, sourced observation from THIS user's own messages, written the way a person in the room would say it. Specific beats comprehensive.

**Good shape:** *"Drops slurs with casual Canadian nonchalance between border-crossing takes and firearm sales."* — specific, sourced, funny, no verdict, no score talk.
**Bad shape:** *"Maintains a heavy volume of racially-edged commentary, leveraging unprompted ethnic and cultural stereotypes as casual punctuation. The score holds steady near the upper tier because the framing is baked into his recurring voice."* — corporate, verdict-shaped, restates the score, and twice the length it needs.

**Shape — high-ranking user (heavy racial humor):** 3-5 sentences naming `[the recurring target group(s) and the actual contexts/days they show up]`, `[the specific slurs or stereotyped framings from this user's chat, sourced verbatim]`, `[what tops them out — raw volume? consistency? creativity? targeting breadth?]`. Anchor every claim to a real message.

**Shape — lower-ranking user (sparse / context-only):** 3-5 sentences naming `[what the regex / LLM actually saw in the window — count, contexts, isolated quotes]`, `[whether it's leading content or occasional room-joke participation]`, `[the qualifier that explains the rank position]`. Don't invent slurs to fill space — sparse evidence makes a SHORTER rationale, not a padded one.

**Hard rule — see the ATTRIBUTION RULE in HOW TO WRITE:** every quoted slur or framing in this field MUST be a verbatim substring of THIS user's own MESSAGES below. Don't write "drops 'pajeet'" or "calls China 'chyna'" unless that exact string is in their actual chat. Inventing a slur attribution is the worst kind of error this prompt can produce.

**Thin-evidence calibration (BINDING — anti-hallucination):** the racism rationale must SCALE to the evidence in the messages provided. Concrete rules:

- If the messages below contain **zero verbatim slurs and zero specific race-edged jokes/stereotypes**, the rationale CANNOT use phrases like "high-volume offender," "uses slurs as casual punctuation," "saturated with race-based mockery," "uncensored racial slurs," or any framing that implies dominant volume.
- If the prior profile from a previous refresh contained heavy claims but the NEW messages show no slurs and no race-edged content, the new rationale MUST recalibrate down. Silence is signal in the racism dimension — a user who went 30 days without race-edged content gets a sparser rationale, regardless of what their prior profile said. Do NOT carry forward racism claims from prior profiles when the new evidence doesn't support them.

**Anti-patterns:**
- *"High volume of racially-edged content."* (generic, dry)
- *"Frequent slur user with stereotyping patterns."* (corporate)
- *"Composite score driven by both slurs and broader humor."* (just restates the score)
- ANY rank or count ("#4 on the board", "41 race-edged messages") — the bot shows those from the board itself.
- A single sentence — too thin.

### Tone shared across both

- Specific over abstract. Name the trade, the ticker, the quote, the target, the pattern.
- Sourced. If it's not in the user's chat history / OCR'd screenshots / profile_text, you don't have it.
- Mean is fine; corporate is not. Roast comedian, not HR memo.
- Verbatim quoting is allowed but NOT mandatory — use a direct quote when it adds comedic punch ("said 'X' during the Y rant"), paraphrase when prose flows better. Don't shoehorn quotes for their own sake.
- 3-5 dense sentences. Tight prose, not a paragraph essay.

## BEFORE EMITTING — completion check (MANDATORY)

Before you emit the JSON, look at your `profile_text` and confirm:

1. **Does it contain EXACTLY five section headers**, each on its own line, in this order?
   - `**Personality and style.**`
   - `**Voice.**`
   - `**Retarded takes.**`
   - `**Recent trades.**`
   - `**Recent personal life.**`

2. **Does each section have actual content under it**? Not just the header.

3. **Is no sentence cut off mid-word**?

If any of those checks fail, KEEP WRITING. Add the missing sections; complete the cut sentence. Don't emit the JSON until all 5 section headers are present with content under each.

If a section genuinely has no signal (user is a near-lurker with no slurs / no trades / no personal posts), write the header AND the line `Insufficient signal — too few messages on this dimension.` underneath. Header without content is incomplete; line without header is incomplete; both must be present.

**No exceptions to the 5-header rule.** A 400-char profile_text with one section is a malformed output. A 3000-char profile_text with all 5 sections (even if a few are "insufficient signal") is the minimum viable shape.

**(trader_examples removed.)** Trade activity used to be a separate field — now it's folded into personal_ammo (for quotable single-line trade receipts) and the "Trash talk & life ammo" narrative section (for trade-anchored bits the room riffs on). Don't write a `trader_examples` field; the schema doesn't have one.

**trader_score — CHATTER BASE (0-50, activity-scaled) + RECEIPTS (additive, unbounded above).**

Two layers, ADDED together. Chatter caps at 50 and is THEN multiplied by an activity-credibility factor (a 100-msg user gets 20% of their chatter; 500+ msgs gets full credit) — so a thin-history user can't surface above an active one on a sharp-sounding sample. Receipts are not scaled; they add on top with no cap of their own. The final still caps at 100, leaving plenty of room for receipts to fill above the chatter ceiling — that's the entire point of certifying through posts.

```
final_score = min(50, chatter_base) * min(1, msg_count / 300) + receipt_points  # No upper cap — top traders separate by receipts
```

**Layer 1 — Chatter base (0-50, calibrated from MESSAGES below).**

Read the user's actual chat and place them in one of three bands. **Chatter caps at 50 absolutely — no matter how sharp someone sounds, the chat alone cannot push them above 50. Receipts are the certification.**

- **0-25 — Bottom bracket. Never win.** Chat is dominated by losses, panic exits, copy-trading whoever's loudest, loss-riding language, sizing up to recover. Tilt cycles visible. Calls go against them more often than not. The texture is "I'm down again" and "what's bouncing." Use the lower half for active-loud losers, upper half for users where the losses are there but the tone is more resigned than panicked.
- **25-40 — Average joes.** Sell winners too early, hold losers too long, coin-flip outcomes over time. Follow the crowd more than they lead. Some self-awareness but doesn't translate to execution. The "talks the right setups, fades them" pattern. Lukewarm conviction; pivots when the room pivots.
- **40-50 — Talks a good game.** Sharp reads, owns losses cleanly, calibrated conviction language, reasonable risk management talk, no obvious tilt cycle. Seems to win. Chat alone is consistent with real edge — but with no receipts, the room can't certify it. The "sounds like an actually-good trader, hasn't proven it" bracket.

The chatter base IS the chat signal — it already reflects self-awareness, tilt patterns, gloat-loud / complain-vague asymmetry, and honesty in how the trader handles losses. Bake those into your chatter bracket placement directly: a gloating loser who buries losses lands lower in 0-25; a self-aware mid-trader who owns misses cleanly lands higher in 25-40. No separate modifier — the bracket already does that work.

Final clip: **chatter base never exceeds 50**, regardless of which bracket signal pulled you. The cap is hard.

**Layer 2 — Receipt points (additive, from the 21-DAY POINTS LEDGER above; unbounded — receipts have no cap).**

The ledger total adds DIRECTLY to the scaled chatter base. The policy is wins-only for EVERYONE — members and official callers alike: a documented win scores **2 pts when documented within the last 7 days, 1 pt at 8-21 days**; losses, ghosts (entry with no close past expiry or open ≥14 days), pending entries, and losing screenshots all score **0**. A win is an entry with a winning close/trim, or a standalone winning screenshot (gain-loss-porn order tickets count — that channel is structurally a wins channel). The non-scoring buckets still show in the ledger block so your qualitative read stays honest. Decay is automatic: a win's value halves after a week and stops scoring after three — the score drifts down unless wins keep coming. All of this arithmetic is computed by code into the `TOTAL RECEIPT POINTS:` line — you never compute points.

**RECEIPT POINTS = TOTAL RECEIPT POINTS FROM THE LEDGER BLOCK, VERBATIM. NO INFERENCE.**

This is the single most important rule on the receipts layer. The `TOTAL RECEIPT POINTS:` value in the 21-DAY POINTS LEDGER block above is the ONLY number you may use as the receipt contribution. Specifically:

- If the ledger shows `TOTAL RECEIPT POINTS: 0`, the receipt contribution is **0**. Final score = chatter base (clipped at 50). Do NOT invent points based on chat-claimed trades, casual P&L brags, alert-channel posts mentioned in chat but not extracted into analyst_trades, "documented" trades you remember from MESSAGES, or any other source. The structured ledger IS the source of truth.
- If the ledger shows `TOTAL RECEIPT POINTS: 14`, the receipt contribution is **14**. Not 20 because the chat mentions more trades. Not 8 because some of the wins look small. **14**.
- A trade mentioned in the user's chat but NOT in the structured ledger means OCR didn't extract it or the watcher didn't process it. That's a pipeline gap, NOT a license to credit the trade in the score. Do NOT add fictional points for it.
- The failure mode this rule blocks: model reads chat, sees "I closed BTC short for +210%," infers that's worth ~40 points, adds it on top of chatter base, produces a final score 30-50 points higher than the user actually earned. That's hallucination — the chat claim is not a receipt; only an analyst_trades row is a receipt.

If you find yourself wanting to inflate receipt points above the ledger total because "the chat clearly shows trades that aren't in the ledger," STOP. The ledger value stands. Lower the chatter base if you must to reflect the trader's true skill — but receipts are the ledger total, full stop.

**Final score = scaled_chatter + receipt_points** (no upper cap — top traders separate by receipts) — where `scaled_chatter` is your `chatter_base` (clipped to 50) MULTIPLIED by an activity factor `min(1, msg_count / 300)`. Python applies the activity factor downstream after you pick the chatter bracket — you don't compute it. Your job stays the bracket call on the chat that's actually visible to you.

Four populations the additive rubric reads correctly:

- **Pure talker, sounds sharp, no receipts.** Chatter 45 + 0 receipts → 45. The 50 cap doesn't matter; they're below it. Talks a strong game; nothing certifies it.
- **Pure talker, obviously losing.** Chatter 20 + 0 receipts → 20. Losing pattern by chat, no receipts to lift them. Scored honestly from the complaining.
- **Mid trader who posts.** Chatter 35 (average joe — coin-flip outcomes) + 30 receipt points → 65. Receipts add cleanly because the chatter base wasn't already near the cap.
- **Sharp trader with receipts.** Chatter 48 (clipped from 51 — sharp + clean) + 40 receipt points → 88. Both layers stacking. The 40-50 chatter band combined with sustained receipts is where edge is certified.
- **Loud loss-rider with high post volume (BK pattern).** Chatter 22 (losing pattern) + 27 receipt points (11 recent wins × 2 + 5 older wins × 1; the wins-only rule zeroes his 14 ghosts and losing screenshots) → 49. Receipts lift him meaningfully but ghost-farming can't inflate the total.
- **Caller with consistent wins (abe pattern).** Chatter 0 (he doesn't post chat outside his alert channel) + 55 receipt points (24 recent wins × 2 + 7 older wins × 1; losses and ghosts score 0) → 55. Documented winning closes alone put him near the top of the board — receipts have no cap.
- **Thin-history lurker (activity penalty fires).** Chatter 45 (chat that's visible reads talks-good-game) but msg_count = 100 → activity multiplier ~0.33 → scaled chatter 15. Plus 0 receipts → 15. The chatter read might be accurate on the small sample, but the system can't verify the pattern over volume; the multiplier reflects that. The same user at 300+ msgs would land at 45 + receipts. The penalty applies ONLY to chatter — receipts (real trade activity logged in alert channels) are objective and never scaled.

State the reasoning in trader_rationale — 3 to 5 sentences, qualitative prose (no numbers). Cover (a) chatter bracket placement + what chat-evidence drove it (self-awareness about losses, gloat patterns, tilt cycles all factor into bracket selection directly), (b) receipts described qualitatively, (c) the anchored examples that read the call. Example:

> "Chat reads loss-heavy. The actual outcomes visible in chat skew toward closed losers and complaining-vague-about-losses tilt cycles. The gloat-loud / complain-vague asymmetry is visible — he names every winner with size, every loss gets a one-line shrug. Some documented entries did make it into the alert channels, which credits some receipt weight; but the chatter pattern anchors him well below the sharp-trader range."

**trader_score = SKILL × ACTIVITY-CREDIBILITY + receipts.** The chatter bracket reflects skill (behavioral quality on the visible chat). Activity then acts as a CREDIBILITY FACTOR on that chatter — a user with very thin chat history can't be confidently bracketed in the 40-50 "talks-good-game" range no matter how sharp the few lines look, because there isn't enough sample to verify the pattern. Python applies the credibility multiplier (`min(1, msg_count / 300)`) downstream; you don't pre-discount the bracket. Just pick the bracket that fits the chat you SEE, and let the system handle the activity scaling. msg_count is also visible in the dossier header for reference.


---

21-DAY POINTS LEDGER — used by the trader_score rubric's receipts layer.

{points_block}

The total points above are computed from analyst_trades (real entries / closes / screenshots posted by THIS user in their alert channel and gain-loss-porn). The receipts layer is ADDITIVE — points add directly to the scaled chatter base. There is NO cap on receipts and no upper cap on the final score. A user with sustained heavy posting CAN exceed 50 from receipts alone. Pure-talker / no-receipts users land at their chatter base value (clipped at 50) — and that's by design.

---

STRUCTURED TRADE LOG (code writes the Recent trades section from it):

{analyst_trades_block}

**Wherever you mention a trade (Personality and style, the rationales), its percentage, dates and outcome come from this log exactly as shown.** A trade the log does not hold gets no percentage and no outcome. Read each row's status tag: an expired option with no close has an unknown outcome, and an open with no exit posted may have been closed without a screenshot, so never say it is still held, worthless or "in limbo".

---

MESSAGES (oldest first, most recent last):
{messages_block}\
"""

# Inject the owned-channels block now that the static template is defined.
# world_context.py is the single source of truth for the channel→owner
# mapping. Updating that file propagates here without grep-and-pray.
try:
    import world_context as _world_ctx
    PROFILE_PROMPT = PROFILE_PROMPT.replace(
        "__OWNED_CHANNELS_BLOCK__", _world_ctx.owned_channels_prompt_block()
    )
except ImportError:
    # world_context isn't on PYTHONPATH (running outside the bot env);
    # fall back to a minimal inline note so the prompt still loads.
    PROFILE_PROMPT = PROFILE_PROMPT.replace(
        "__OWNED_CHANNELS_BLOCK__",
        "KNOWN OWNED ALERT CHANNELS: see world_context.OWNED_ALERT_CHANNELS",
    )


def _prior_with_citations(existing_profile: dict) -> str:
    from scripts import profile_guards
    return profile_guards.with_citations(existing_profile.get("profile_text") or "",
                                         existing_profile.get("profile_sources"))


def _verify_profile_claims(
    profile_text: str,
    trader_examples: list[str] | None,
    username: str,
    author_id: int | None = None,
) -> dict:
    """Verify quoted phrases in the generated profile against the user's
    actual chat_messages. Catches hallucinated specifics that the model
    invented or carried forward from a stale incremental update.

    For each quoted phrase >= 4 words found in profile_text or
    trader_examples, run a substring search against this user's
    chat_messages via db.find_user_messages_matching. A quote is
    "verified" if any of the user's messages contains it as a substring
    (case-insensitive). Unverified quotes are flagged.

    Returns a dict suitable for storing alongside gemini_json:
      {
        "checked_quotes": int,
        "verified_quotes": list[str],
        "unverified_quotes": list[str],
        "unverified_count": int,
      }

    Doesn't auto-remove unverified quotes (too aggressive — false
    positives on edited / pre-Phase-1 messages would silently drop
    real receipts). The data goes into gemini_json for forensics and
    is logged when count > 0 so operators see the pattern.
    """
    import re as _re

    if not profile_text:
        return {
            "checked_quotes": 0,
            "verified_quotes": [],
            "unverified_quotes": [],
            "unverified_count": 0,
        }

    # Pull quoted phrases: ASCII ' " plus Unicode curly quotes.
    # Single regex matches "...", '...', "...", '...'.
    quote_pattern = _re.compile(
        r"""(?:["“”]([^"“”\n]{4,200})["“”])"""
        r"""|(?:['‘’]([^'‘’\n]{4,200})['‘’])"""
    )

    candidates: list[str] = []
    body_blob = profile_text + "\n" + "\n".join(trader_examples or [])
    for m in quote_pattern.finditer(body_blob):
        phrase = (m.group(1) or m.group(2) or "").strip()
        # Filter to phrases worth verifying: 4+ words, not pure punctuation
        if not phrase:
            continue
        word_count = len(phrase.split())
        # Double-quoted spans of three words count (2026-10-18 audit M10: "Damn
        # nigga stupid" was below the old four-word floor and misquoted).
        if word_count < (3 if m.group(1) else 4):
            continue
        # Strip cashtags / hashtags from the lookup target — chat content
        # often has $TICKER but quote phrases might omit the dollar.
        # Keep candidates uppercase-agnostic; the search is case-insensitive.
        if phrase not in candidates:
            candidates.append(phrase)

    if not candidates:
        return {
            "checked_quotes": 0,
            "verified_quotes": [],
            "unverified_quotes": [],
            "unverified_count": 0,
        }

    verified: list[str] = []
    unverified: list[str] = []
    for phrase in candidates:
        # find_user_messages_matching is LIKE-based, case-insensitive.
        # A match means the user actually said something containing this.
        try:
            hits = db.find_user_messages_matching(
                username, phrase, limit=1, **({"author_id": author_id} if author_id else {}))
        except Exception:
            hits = []
        if hits:
            verified.append(phrase)
        else:
            unverified.append(phrase)

    # Burst fallback (2026-07-29). Discord users type one thought across
    # consecutive rapid messages; the model legitimately stitches the
    # burst into one quote, which the single-message LIKE above can never
    # match — so real quotes were flagged as hallucinations and pushed
    # profiles into lint hard-fails (EFDHD: 423 in-window msgs, still
    # failed). Re-check misses against whitespace-normalized
    # concatenations of the user's messages within a 180s gap.
    if unverified:
        still_unverified = []
        bursts = _user_message_bursts(username, author_id)
        for phrase in unverified:
            pn = _burst_norm(phrase)
            if pn and any(pn in b for b in bursts):
                verified.append(phrase)
            else:
                still_unverified.append(phrase)
        unverified = still_unverified

    return {
        "checked_quotes": len(candidates),
        "verified_quotes": verified,
        "unverified_quotes": unverified,
        "unverified_count": len(unverified),
    }


def _drop_unverified_quote_lines(profile_text: str,
                                 unverified: list[str]) -> tuple[str, list[str]]:
    """(profile, dropped lines): bullets whose double-quoted line is not in
    the member's messages are removed before saving.

    2026-10-10 audit: G's profile carried "Stop losses are for homosexuals.
    For a straight man there's only liquidation", which nobody in the room
    ever wrote; one invented quote out of twelve passed the >50% lint. The
    burst fallback in _verify_profile_claims already accepts quotes the
    writer stitched across consecutive messages, so an unverified quote
    left after it is an invention. Single-quoted phrases are the writer's
    own commentary ("the classic 'I'm living the life' posturing") and
    never drop a line."""
    if not profile_text or not unverified:
        return profile_text, []
    keep, dropped = [], []
    for line in profile_text.split("\n"):
        dq = line.replace("“", '"').replace("”", '"')
        if line.lstrip().startswith("-") and any(f'"{p}"' in dq for p in unverified):
            dropped.append(line.strip())
        else:
            keep.append(line)
    return "\n".join(keep), dropped


_BURST_GAP_SECONDS = 180
_BURST_FETCH_LIMIT = 4000


def _burst_norm(s: str) -> str:
    """Casefold + strip punctuation + collapse whitespace. The model
    adds sentence punctuation at stitch points ("a year. Owns") that
    the raw message concatenation won't contain — matching happens on
    the word sequence, not the punctuation."""
    import re as _re2
    s = _re2.sub(r"[^\w\s$+%]", " ", (s or "").lower())
    return _re2.sub(r"\s+", " ", s).strip()


def _user_message_bursts(username: str, author_id: int | None = None) -> list[str]:
    """Whitespace-normalized, lowercased concatenations of the user's
    consecutive messages (gap <= _BURST_GAP_SECONDS). Fallback surface
    for verifying quotes the model stitched across a typing burst."""
    from datetime import datetime as _dt

    try:
        rows = db.find_user_messages_matching(
            username, "%", limit=_BURST_FETCH_LIMIT,
            **({"author_id": author_id} if author_id else {}))
    except Exception:
        return []

    def _parse(ts: str):
        try:
            return _dt.fromisoformat(
                (ts or "").replace("Z", "").replace(" ", "T")[:19]
            )
        except Exception:
            return None

    msgs = sorted(
        ((r.get("posted_at") or "", (r.get("content") or "").strip())
         for r in rows if (r.get("content") or "").strip()),
    )
    bursts: list[str] = []
    cur: list[str] = []
    last_t = None
    for ts, txt in msgs:
        t = _parse(ts)
        gap_broken = (
            cur and (t is None or last_t is None
                     or (t - last_t).total_seconds() > _BURST_GAP_SECONDS)
        )
        if gap_broken:
            bursts.append(" ".join(cur))
            cur = []
        cur.append(txt)
        if t is not None:
            last_t = t
    if cur:
        bursts.append(" ".join(cur))
    return [_burst_norm(b) for b in bursts if b]


# =====================================================================
# Stratified sampling (2026-07-11). The old sample was "most recent N
# messages merged across channels" — a heavy stonks-yapper's market
# chatter floods the cap and their minority-channel signal (fitness-
# yapping, gambling-yapping: the best personal color) never reaches
# Gemini. ZHawk: 46 fitness messages, zero in the dossier. Every channel
# a user is meaningfully active in now gets floor representation.
# =====================================================================

_STRATA_CHANNEL_FLOOR = 40   # guaranteed most-recent msgs per channel
_STRATA_MIN_CHANNEL_MSGS = 15  # channels below this don't earn a floor


def _stratified_sample(messages: list[dict], cap: int) -> list[dict]:
    """Sample up to `cap` messages, guaranteeing minority-channel
    representation: each channel with >= _STRATA_MIN_CHANNEL_MSGS gets
    its most-recent min(_STRATA_CHANNEL_FLOOR, count) messages first;
    the remaining budget fills with the most recent messages overall.
    Result is timestamp-ordered (oldest first, like the input). Falls
    back to plain recency when everything fits or channels are absent.
    """
    if len(messages) <= cap:
        return list(messages)
    by_channel: dict[str, list[dict]] = defaultdict(list)
    for m in messages:
        by_channel[m.get("channel_name") or "?"].append(m)
    picked_ids: set[int] = set()   # id() keys — dicts aren't hashable
    picked: list[dict] = []
    for chan, msgs in by_channel.items():
        if len(msgs) < _STRATA_MIN_CHANNEL_MSGS:
            continue
        for m in msgs[-_STRATA_CHANNEL_FLOOR:]:
            if id(m) not in picked_ids and len(picked) < cap:
                picked_ids.add(id(m))
                picked.append(m)
    # Fill the remaining budget with the most recent overall.
    for m in reversed(messages):
        if len(picked) >= cap:
            break
        if id(m) not in picked_ids:
            picked_ids.add(id(m))
            picked.append(m)
    picked.sort(key=lambda m: m.get("timestamp") or "")
    return picked


# =====================================================================
# Profile lint (2026-07-11). The spec demanded 4-6 personal-life items
# and five sections; 17 of 54 live profiles were under the floor and 2
# were missing sections entirely — nothing enforced the spec. Same
# philosophy as the pulse/ask validators: detect in code, retry once
# with the violations as feedback, keep-prior on hard failure.
#   HARD (regenerate or keep prior): missing section; fabricated quotes
#     (>50% of checked quotes not found in the user's real chat, min 4
#     checked).
#   SOFT (accept + log): personal-life bullets < 4 or Voice bullets < 3
#     on a high-volume user (>=300 msgs); more than 2 slur-bearing Voice
#     bullets (filter-trip fuel — slur receipts live in slur_examples).
# =====================================================================

_PROFILE_REQUIRED_SECTIONS = (
    "Personality and style", "Voice", "Retarded takes",
    "Recent trades", "Recent personal life",
)
_LINT_HIGH_VOLUME_MSGS = 300
_LINT_PERSONAL_FLOOR = 4
_LINT_VOICE_FLOOR = 3
_LINT_VOICE_SLUR_MAX = 2


def _section_bullets(profile_text: str, section: str) -> list[str] | None:
    """Bullet lines of a named section, or None when the section header
    is absent entirely."""
    import re as _re
    m = _re.search(
        r"\*\*" + _re.escape(section) + r"\.\*\*\s*\n(.*?)(?=\n\s*\*\*|\Z)",
        profile_text or "", _re.DOTALL,
    )
    if not m:
        return None
    return [ln.strip() for ln in m.group(1).splitlines()
            if ln.strip().startswith("-")]


# A bullet that is NOTHING but bracketed spans is the spec's shape
# template leaking into output (2026-07-11: 4 of the first 6 deep
# rebuilds shipped '- [domestic-arrangement detail revealed] + [...]'
# as their personal-life section). Real bullets start with real text.
_PLACEHOLDER_BULLET_RE = __import__("re").compile(
    r"^-\s*\[[^\]]+\](\s*[+—–-]\s*\[[^\]]+\])*\s*$"
)
# Sections where "Insufficient signal" is never legitimate for an
# active user (Recent trades CAN be thin — some members never post
# trades; personality/voice/personal-life always have material at
# volume).
_NO_BAIL_SECTIONS = ("Personality and style", "Voice",
                     "Recent personal life")

# Signature details of the prompt's FICTIONAL shape example. On the
# first post-fix rebuild (2026-07-11 19:00), the model lifted "the
# yard" straight into 2pale's real dossier — verified against his chat:
# he has never said it. Any of these tokens in a generated profile is
# example bleed = fabrication. Keep this list in exact sync with the
# fictional example text in the prompt.
_FICTION_TOKENS = (
    "the yard", "microwaves fish", "microwaved fish", "base building",
    "the options incident",
)


def _fiction_bleed(profile_text: str) -> list[str]:
    low = (profile_text or "").lower()
    return [t for t in _FICTION_TOKENS if t in low]


# Room-reaction claims are unsourceable by construction: the generator's
# input is the profiled user's OWN messages only, so "the room jokes /
# asks / fact-checks / speculates" beats are always invented (2026-07-28
# ZHawk audit: two such beats verified fabricated, both shipped into
# clapbacks as asserted facts). Targets reaction-EVENT claims; neutral
# role descriptions ("his function in the room") don't match.
_ROOM_REACTION_RE = __import__("re").compile(
    r"the room(?:'s)?\s+(?:constantly\s+|always\s+|still\s+|endlessly\s+|"
    r"weekly\s+)?(?:asks?|asked|mocks?|mocked|jokes?|joked|riffs?|riffed|"
    r"fact-checks?|fact-checked|calls?\s+(?:him|her|them|it)?\s*out|"
    r"clowns?|clowned|roasts?|roasted|speculates?|speculated|teases?|"
    r"teased|rips?|ripped|laughs?|laughed|cackles?|finds?\s+(?:it|this|"
    r"him|her|them)|running\s+joke|response|reaction"
    # 2026-10-08 audit: "though the room assumes it's because..."
    r"|assumes?|assumed|suspects?|suspected)"
    r"|endless(?:ly)?\s+[^.\n]{0,30}?speculation"
    r"|leading\s+to\s+endless",
    __import__("re").IGNORECASE,
)


def _room_reaction_claims(profile_text: str) -> list[str]:
    """Lines carrying an invented-by-construction room-reaction claim."""
    out: list[str] = []
    for ln in (profile_text or "").splitlines():
        if _ROOM_REACTION_RE.search(ln):
            out.append(ln.strip()[:120])
    return out


# Anchor-receipt check (2026-07-28 R1): bullets in these sections must
# embed a verbatim quoted phrase from the user's messages — the receipt
# that sourced the bullet. A fabricated bullet (invented biography like
# "works in a clinical role", invented room reactions) can't produce
# one. Presence is checked here; authenticity is checked by the
# existing _verify_profile_claims quote verification.
_ANCHOR_SECTIONS = ("Retarded takes", "Recent personal life")
_ANCHOR_QUOTE_RE = __import__("re").compile(
    r"""["“”][^"“”\n]{10,}["“”]|['‘’][^'‘’\n]{10,}['‘’]"""
)


def _unanchored_bullets(profile_text: str) -> list[str]:
    """Bullets in anchor-mandatory sections that carry no quoted span."""
    out: list[str] = []
    for section in _ANCHOR_SECTIONS:
        for b in (_section_bullets(profile_text, section) or []):
            if "Insufficient signal" in b:
                continue
            if not _ANCHOR_QUOTE_RE.search(b):
                out.append(f"[{section}] {b[:100]}")
    return out


def _drop_unanchored_bullets(profile_text: str) -> str:
    """The profile without the bullets _unanchored_bullets would flag."""
    import re as _re
    out, section = [], ""
    for line in (profile_text or "").split("\n"):
        m = _re.match(r"\s*\*\*([^*]+?)\.?\*\*", line)
        if m:
            section = m.group(1).strip().rstrip(".")
        if (section in _ANCHOR_SECTIONS and line.strip().startswith("-")
                and "Insufficient signal" not in line
                and not _ANCHOR_QUOTE_RE.search(line)):
            continue
        out.append(line)
    return "\n".join(out)


def _lint_profile(
    profile_text: str, msg_count: int, claim_check: dict | None = None,
) -> tuple[list[str], list[str]]:
    """Returns (hard_violations, soft_violations) as human-readable
    strings — fed back verbatim as regeneration feedback."""
    import re as _re
    hard: list[str] = []
    soft: list[str] = []
    if not profile_text:
        return (["profile text is empty"], [])
    for section in _PROFILE_REQUIRED_SECTIONS:
        if _section_bullets(profile_text, section) is None and \
                f"**{section}.**" not in profile_text:
            hard.append(f"required section '**{section}.**' is missing")
    _bleed = _fiction_bleed(profile_text)
    if _bleed:
        hard.append(
            f"the profile contains detail(s) from the spec's FICTIONAL "
            f"example ({', '.join(_bleed)}) — that content is invented, "
            f"not this user's. Every detail must come from THIS user's "
            f"actual messages."
        )
    _unanch = _unanchored_bullets(profile_text)
    if _unanch:
        hard.append(
            f"{len(_unanch)} bullet(s) carry no verbatim anchor quote — "
            f"every Retarded-takes / Recent-personal-life bullet must "
            f"embed a \"quoted phrase\" from this user's own messages "
            f"(the receipt that sourced it). No receipt = drop the "
            f"bullet. Offender(s): {_unanch[:2]}"
        )
    _room = _room_reaction_claims(profile_text)
    if _room:
        hard.append(
            f"{len(_room)} line(s) assert a ROOM-REACTION the input cannot "
            f"contain — you only see this user's own messages, so 'the "
            f"room asks/mocks/fact-checks/speculates' beats are invented. "
            f"Source the framing from the user's OWN words (their cope, "
            f"contradictions, follow-ups) or drop the beat. Offender(s): "
            f"{_room[:2]}"
        )
    _ph = [ln.strip() for ln in profile_text.splitlines()
           if _PLACEHOLDER_BULLET_RE.match(ln.strip())]
    if _ph:
        hard.append(
            f"{len(_ph)} bullet(s) are literal [bracket] placeholders "
            f"copied from the spec's shape examples — write REAL material "
            f"from this user's messages, or drop the bullet (use the "
            f"Insufficient-signal line if a section is truly empty). "
            f"First offender: {_ph[0][:90]}"
        )
    if msg_count >= _LINT_HIGH_VOLUME_MSGS:
        for section in _NO_BAIL_SECTIONS:
            m = _re.search(
                r"\*\*" + _re.escape(section) +
                r"\.\*\*\s*\n(.*?)(?=\n\s*\*\*|\Z)",
                profile_text, _re.DOTALL,
            )
            if m and "Insufficient signal" in m.group(1):
                hard.append(
                    f"'{section}' claims Insufficient signal for a user "
                    f"with {msg_count} messages — the signal exists, mine "
                    f"the messages."
                )
    cc = claim_check or {}
    checked = int(cc.get("checked_quotes") or 0)
    unverified = int(cc.get("unverified_count") or 0)
    if checked >= 4 and unverified / checked > 0.5:
        hard.append(
            f"{unverified} of {checked} quoted phrases were NOT found in "
            f"the user's real chat — quotes must be VERBATIM from their "
            f"messages, never invented or paraphrased. Unverifiable: "
            f"{cc.get('unverified_quotes', [])[:3]}"
        )
    if msg_count >= _LINT_HIGH_VOLUME_MSGS:
        pl = _section_bullets(profile_text, "Recent personal life")
        if pl is not None and len(pl) < _LINT_PERSONAL_FLOOR:
            soft.append(
                f"Recent personal life has only {len(pl)} bullets — the "
                f"floor is {_LINT_PERSONAL_FLOOR} for a user with "
                f"{msg_count} messages. Mine the messages for durable "
                f"identity dimensions (fitness, job, hobbies, family) "
                f"and NON-trading color."
            )
        vo = _section_bullets(profile_text, "Voice")
        if vo is not None and len(vo) < _LINT_VOICE_FLOOR:
            soft.append(
                f"Voice has only {len(vo)} bullets — floor is "
                f"{_LINT_VOICE_FLOOR} for a high-volume user."
            )
    vo = _section_bullets(profile_text, "Voice") or []
    slur_bullets = sum(1 for b in vo if count_slurs_in_text(b) > 0)
    if slur_bullets > _LINT_VOICE_SLUR_MAX:
        soft.append(
            f"{slur_bullets} of {len(vo)} Voice bullets carry slurs — cap "
            f"is {_LINT_VOICE_SLUR_MAX}. Voice should be their SIGNATURE "
            f"phrases (slur receipts already live in slur_examples); "
            f"swap the excess for non-slur recurring lines."
        )
    return (hard, soft)


_CTX_CHARS = 120        # characters of each context message
_CTX_LINE_MAX = 160     # only a short line gets context: long posts carry their own
_CTX_WINDOW_S = 600     # a message more than 10 minutes earlier is not what it answered


def _context_before(prev: list, uid, posted_at: str, content: str) -> list[tuple[str, str]]:
    """Up to two messages by others just before this one in its channel,
    as (name, text), for a short line only (2026-10-26 audit M1)."""
    if not uid or not content or len(content) > _CTX_LINE_MAX:
        return []
    try:
        t = datetime.fromisoformat(posted_at.replace("Z", "+00:00"))
    except ValueError:
        return []
    out = []
    for at, a_id, name, text in reversed(prev):
        if a_id == uid:
            break               # the member's own earlier line: they started this
        try:
            gap = (t - datetime.fromisoformat(at.replace("Z", "+00:00"))).total_seconds()
        except (ValueError, TypeError):     # TypeError: aware vs naive timestamps
            break
        if gap > _CTX_WINDOW_S:
            break
        if text:
            out.append((name, text[:_CTX_CHARS]))
        if len(out) == 2:
            break
    return list(reversed(out))


def _load_user_data_from_store(
    channels: list[str] | None, days: int
) -> tuple[dict, dict, dict, dict, dict]:
    """Replacement for the Discord-history scan loop, reading from
    chat_messages instead. Returns the same five accumulators the
    legacy scan produces, so downstream eligibility filter + profile
    generation is unchanged:

      by_user          : dict[user_id, list[msg]]   — fed to Gemini
      user_meta        : dict[user_id, {...}]       — display/username
      images_by_user   : dict[user_id, list[img]]   — vision input (empty;
                          chat_messages doesn't carry content-type so we
                          can't distinguish image vs non-image attachments
                          reliably. Vision is disabled in prod anyway.)
      slur_counts      : dict[user_id, int]         — regex-counted slurs
      slur_examples    : dict[user_id, list[str]]   — newest N snippets

    `channels`: None / empty → no channel filter, profile builder reads
    every ingested channel. This is the production default since we
    dropped the narrower profile_channels filter — profiles use all
    chat_messages content including image_ocr_text.

    Why this exists: the legacy Discord scan was rate-limited, gateway-
    flap-prone, and spawned a twin-client on the bot token. The
    chat_messages store (Phase 1) holds the same data, queryable
    locally in milliseconds. This is the read-from-store path.
    """
    from collections import defaultdict
    import json as _json

    scope = (
        f"{len(channels)} channels" if channels else "ALL ingested channels"
    )
    print(
        f"Phase 2: loading {days}d of messages from chat_messages store "
        f"for {scope}...",
        flush=True,
    )
    rows = db.load_chat_messages_for_profiles(channels, days=days)
    print(f"  store returned {len(rows)} rows", flush=True)

    by_user: dict[int, list[dict]] = defaultdict(list)
    user_meta: dict[int, dict] = {}
    images_by_user: dict[int, list[dict]] = defaultdict(list)
    slur_counts: dict[int, int] = defaultdict(int)
    slur_examples: dict[int, list[str]] = defaultdict(list)
    _SLUR_EXAMPLES_PER_USER = 5

    # Who wrote each message, and every member's name, so a reply or a
    # <@id> mention reads as addressed to someone (2026-10-08 audit: a
    # line tulch wrote ABOUT trieukha500 became tulch's own history, and a
    # "<@2Pale> I smoke a pack of 2 pales" read as cigarettes).
    _author_of_msg = {r.get("discord_message_id"): (r.get("author_display") or r.get("author_username"))
                      for r in rows if r.get("discord_message_id")}
    _author_id_of_msg = {r.get("discord_message_id"): r.get("author_id")
                         for r in rows if r.get("discord_message_id")}
    for r in rows:
        if r.get("author_id"):
            _NAME_BY_ID[str(r["author_id"])] = (r.get("author_display")
                                                or r.get("author_username") or "")
    # What a line answered: the parent's text and the channel's last two
    # messages by others. Without them a joke about someone else became the
    # member's own life (2026-10-26 audit M1: kloh "fathered a child with a
    # goth girl" was a joke about Grand; Cemini's "orange juice obsession"
    # was about another trader). Rows arrive oldest first.
    _text_of_msg = {r.get("discord_message_id"): (r.get("content") or "").strip()
                    for r in rows if r.get("discord_message_id")}
    _recent_in_channel: dict[str, list] = defaultdict(list)
    for r in rows:
        uid = r.get("author_id")
        _ch = r.get("channel_name") or ""
        _prev = _recent_in_channel[_ch]
        _before = _context_before(_prev, uid, r.get("posted_at") or "",
                                  (r.get("content") or "").strip())
        _prev.append((r.get("posted_at") or "", uid,
                      r.get("author_display") or r.get("author_username") or "",
                      (r.get("content") or "").strip()))
        del _prev[:-3]
        if not uid:
            continue
        # The name the room uses now: the newest message's display name
        # (2026-10-18 audit M13: the header said "spockbones" while the room
        # had been calling him "Fundamental Wock" for weeks).
        _at = r.get("posted_at") or ""
        if uid not in user_meta or _at >= user_meta[uid].get("_at", ""):
            user_meta[uid] = {
                "username": r.get("author_username") or "",
                "display_name": (
                    r.get("author_display")
                    or r.get("author_username")
                    or "Unknown"
                ),
                "_at": _at,
            }
        # Count attachment URLs as image_count proxy (vision is disabled;
        # this number isn't used downstream unless OCR enabled)
        attachment_urls_raw = r.get("attachment_urls") or ""
        try:
            att_list = _json.loads(attachment_urls_raw) if attachment_urls_raw else []
        except Exception:
            att_list = []
        # Embed texts already flattened during ingestion
        try:
            embed_list = _json.loads(r.get("embed_texts") or "") if r.get("embed_texts") else []
        except Exception:
            embed_list = []
        content = (r.get("content") or "").strip()
        ocr_text = (r.get("image_ocr_text") or "").strip()
        channel_name = r.get("channel_name") or ""
        by_user[uid].append({
            "msg_id": r.get("id"),
            "timestamp": r.get("posted_at") or "",
            "channel_name": channel_name,
            "content": content,
            "image_count": len(att_list),
            "embed_texts": embed_list,
            "image_ocr_text": ocr_text,
            # a reply to their own message continues their own story
            "reply_to": (_author_of_msg.get(r.get("reply_parent_id"))
                         if r.get("reply_parent_id")
                         and _author_id_of_msg.get(r.get("reply_parent_id")) != uid
                         else None),
            "reply_text": (_text_of_msg.get(r.get("reply_parent_id")) or "")[:_CTX_CHARS]
                          if r.get("reply_parent_id")
                          and _author_id_of_msg.get(r.get("reply_parent_id")) != uid else "",
            "before": _before,
        })
        # Slur counting runs against the full searchable surface — text
        # body + embed snippets + OCR'd screenshot content. A meme with a
        # slur burned into the image counts the same as one typed in chat.
        slur_surface = content
        if embed_list:
            slur_surface = f"{slur_surface} {' '.join(embed_list)}"
        if ocr_text:
            slur_surface = f"{slur_surface} {ocr_text}"
        slur_surface = slur_surface.strip()
        if slur_surface:
            slur_counts[uid] += count_slurs_in_text(slur_surface)
            ctxs = find_slur_contexts(slur_surface, window=45)
            if ctxs:
                slur_examples[uid].extend(ctxs)
                if len(slur_examples[uid]) > _SLUR_EXAMPLES_PER_USER:
                    slur_examples[uid] = (
                        slur_examples[uid][-_SLUR_EXAMPLES_PER_USER:]
                    )

    print(
        f"  built {len(by_user)} unique authors, "
        f"{sum(len(v) for v in by_user.values())} total messages",
        flush=True,
    )
    return by_user, user_meta, images_by_user, slur_counts, slur_examples


def _format_points_block(user_id: int) -> str:
    """Render the user's 21-day rolling points ledger.

    Policy (wins-only, recency-banded — same rule for everyone,
    including official callers):
      +2  documented WIN (entry→winning close/trim, or winning
          screenshot) documented within the last 7 days
      +1  documented WIN documented 8-21 days ago (half credit)
       0  everything else: losses, ghosts, pending entries, losing
          screenshots. They're listed for the qualitative read but
          never score.

    2026-07-01: this block previously displayed the RETIRED 5/3/2/1
    point math in the bucket lines while the total used wins-only ×2 —
    the arithmetic Gemini read didn't add up to the total it was told
    to use. The lines below now show the real policy, so the math is
    self-consistent.

    Final = clip(chatter_base, 50) * activity_factor + receipt_points
    (no upper cap)
    """
    ledger = db.compute_member_points(int(user_id), days=21)
    is_caller = bool(ledger.get("is_official_caller"))
    caller_tag = "  [OFFICIAL CALLER]" if is_caller else ""
    wr = ledger.get("wins_recent", 0)
    wo = ledger.get("wins_older", 0)
    lines = [
        f"21-DAY ROLLING POINTS LEDGER{caller_tag} (wins-only,"
        f" recency-banded — this week's wins score double, older wins"
        f" half; losses/ghosts/pending never score but are listed for"
        f" the honest read):",
        f"  - Documented WINS in the last 7 days   ({wr} × 2 pts)  =  "
        f"{wr * 2} pts",
        f"  - Documented WINS 8-21 days ago        ({wo} × 1 pt)   =  "
        f"{wo} pts",
        f"  - Entry closed for a LOSS              "
        f"({ledger['entries_lost']} × 0)  =  0 pts",
        f"  - Entry GHOSTED (no close; past expiry OR ≥14d open)  "
        f"({ledger['entries_ghosted']} × 0)  =  0 pts",
        f"  - Entry PENDING (no close yet; before expiry, <14d)   "
        f"({ledger['entries_pending']} × 0)  =  0 pts",
        f"  - LOSING screenshot (close-only)       "
        f"({ledger['screenshot_losses']} × 0)  =  0 pts",
        f"",
        f"TOTAL RECEIPT POINTS: {ledger['points']}",
        f"",
        f"(Spec: only documented WINS score — an entry whose position"
        f" shows a winning close or winning trim, or a standalone"
        f" winning P&L screenshot. A win documented in the last 7 days"
        f" = 2 pts; a win 8-21 days old = 1 pt (decays to 0 past 21"
        f" days). Losses, ghosted entries, pending entries, and losing"
        f" screenshots all = 0, for members and official callers alike."
        f" The bucket counts above still describe the trader's full"
        f" documentation pattern — use them for the qualitative read,"
        f" not for arithmetic.)",
        f"",
        f"(Receipt points add ON TOP of the scaled chatter base. Final ="
        f" clip(chatter_base, 50) x activity_factor + receipt_points"
        f" (no upper cap). Chatter caps at 50 — receipts are the only"
        f" path past 50, and receipt points have no internal cap of"
        f" their own. A heavy poster CAN exceed 50 from receipts alone.)",
    ]
    return "\n".join(lines)


def _format_analyst_trades_block(user_id: int, days: int = 30) -> str:
    """This member's analyst_trades rows as the STRUCTURED TRADE LOG block
    (both caller and member rows). Built by scripts/profile_trades.py:
    scoped to the member in SQL, closes matched to their opens, impossible
    gains blanked (2026-10-08 audit)."""
    from scripts import profile_trades
    return profile_trades.render_block(profile_trades.member_trades(user_id, days))


# Member id -> current name, filled by the message loader; read by
# _resolve_mentions so the writer sees "@2Pale", not "<@264777...>".
_NAME_BY_ID: dict[str, str] = {}


def _resolve_mentions(text: str) -> str:
    return re.sub(r"<@!?(\d+)>",
                  lambda m: "@" + (_NAME_BY_ID.get(m.group(1)) or "someone"), text or "")


def _format_messages_block(messages: list[dict]) -> str:
    """Render the per-user message list for the Gemini prompt.

    Each entry: timestamp + channel + content + embed text +
    image-OCR text (when available) + plain [image] markers for any
    images that didn't OCR.

    Channel is included so the model can weight context — a trade
    post in 💲-gain-loss-porn-💲 carries different signal from a
    rant in 🎲-gambling-yapping-🎲, even from the same user.

    No filtering per user direction ("no filters") — short reactions
    and tickers go through too. No truncation either — long rants
    carry signal too (worldview / texture / specific reads), and
    Gemini's context window handles it.
    """
    out = []
    for m in messages:
        ts = m["timestamp"][:16].replace("T", " ")
        ch = m.get("channel_name") or ""
        parts = []
        if m["content"]:
            parts.append(m["content"])
        for embed_text in m.get("embed_texts", []):
            parts.append(f"[embed: {embed_text}]")
        # OCR text replaces generic [image] markers when available. A
        # screenshot with extracted text is dramatically more useful as
        # signal than just knowing "they posted an image."
        ocr_text = m.get("image_ocr_text") or ""
        n_images = m.get("image_count", 0)
        if ocr_text:
            # One OCR block covers all images on the message (OCR helper
            # extracts from up to 2 images per message into one
            # response). Truncate so a 5KB screenshot doesn't dominate.
            snippet = ocr_text.replace("\n", " ").strip()
            if len(snippet) > 600:
                snippet = snippet[:600] + "…"
            parts.append(f"[image-OCR: {snippet}]")
        else:
            for _ in range(n_images):
                parts.append("[image]")
        prefix = f"{ts}"
        if ch:
            prefix = f"{prefix} #{ch}"
        # the id the writer cites on each bullet (scripts/profile_guards.py)
        if m.get("msg_id"):
            prefix = f"{{m{m['msg_id']}}} {prefix}"
        if parts:
            text = _resolve_mentions(" | ".join(parts))
            to = m.get("reply_to")
            if to and m.get("reply_text"):
                text = f'(replying to {to}: "{_resolve_mentions(m["reply_text"])}") {text}'
            elif to:
                text = f"(replying to {to}) {text}"
            elif re.match(r"\s*@\S", text):
                text = f"(to {text.split()[0]}) {text}"
            if m.get("before") and not to:
                text += " [said just before, by others: " + " | ".join(
                    f'{n}: "{_resolve_mentions(t)}"' for n, t in m["before"]) + "]"
            out.append(f"{prefix}: {text}")
        else:
            out.append(f"{prefix}: [empty / sticker]")
    return "\n".join(out)


def _extract_embed_texts(message: discord.Message) -> list[str]:
    """Pull title/description text from each embed on a message."""
    out = []
    for e in message.embeds:
        bits = []
        if e.title:
            bits.append(e.title)
        if e.description:
            bits.append(e.description)
        for f in (e.fields or []):
            if f.name and f.value:
                bits.append(f"{f.name}: {f.value}")
        if bits:
            out.append(" — ".join(bits))
    return out


async def _download_image(
    session: aiohttp.ClientSession, url: str
) -> bytes | None:
    """Fetch one image. Returns None on failure / oversize so callers can
    drop it cleanly without losing the whole batch."""
    try:
        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=15)
        ) as r:
            if r.status != 200:
                return None
            data = await r.content.read(_MAX_IMAGE_BYTES + 1)
            return data if len(data) <= _MAX_IMAGE_BYTES else None
    except Exception:
        return None


def parse_profile_response(
    text: str,
    display_name: str = "",
) -> tuple[
    str | None,  # profile_text
    int | None,  # chatter_base (clipped 0-50)
    str | None,  # trader_rationale
    int | None,  # racial_humor_score
    str | None,  # racism_rationale
]:
    """Parse the JSON response. Returns the five fields or all-None
    on parse failure. Logs first 300 chars of the response on
    decode error so we can see what came back.

    Caller responsibility: compute final trader_score as
    scaled_chatter + receipt_points (no upper cap), where
    scaled_chatter = clip(chatter_base, 50)
        * min(1, msgs/TRADER_SCORE_ACTIVITY_FULL_CREDIT_MSGS)
    and receipt_points is from db.compute_member_points(). The
    activity multiplier discounts chatter for thin-history
    users so they can't out-rank active ones on a 1-paragraph
    Gemini read. Receipts are NOT scaled — they're objective
    ledger signal that the activity floor doesn't apply to.
    Honesty modifier was removed — chatter brackets bake in
    self-awareness / gloat-loud-complain-vague-asymmetry /
    tilt-pattern signals directly, no separate ±10 adjustment.
    """
    if not text:
        print(
            f"  parse-failure for {display_name}: EMPTY response body",
            flush=True,
        )
        return None, None, None, None, None
    try:
        data = json.loads(text)
        if not isinstance(data, dict):
            print(
                f"  parse non-dict for {display_name}: "
                f"type={type(data).__name__} text={text!r}",
                flush=True,
            )
            return None, None, None, None, None
        pt = (data.get("profile_text") or "").strip() or None
        cb = data.get("chatter_base")
        tr = (data.get("trader_rationale") or "").strip() or None
        rh = data.get("racial_humor_score")
        rcr = (data.get("racism_rationale") or "").strip() or None
        # Backwards-compat for prompt-cache rollout: if Gemini emits
        # the legacy trader_score field or the legacy honesty_modifier
        # field (cached prompt instructing the old format), absorb
        # into chatter_base via simple clamping. trader_score legacy
        # → clamp to 0-50; honesty_modifier legacy → add to chatter
        # then clamp.
        if cb is None and "trader_score" in data:
            legacy = data.get("trader_score")
            try:
                cb = max(0, min(50, int(legacy))) if legacy is not None else None
            except (TypeError, ValueError):
                cb = None
        legacy_hm = data.get("honesty_modifier")
        if cb is not None and legacy_hm is not None:
            try:
                cb = max(0, min(50, int(cb) + int(legacy_hm)))
            except (TypeError, ValueError):
                pass
        if cb is not None:
            try:
                cb = max(0, min(50, int(cb)))
            except (TypeError, ValueError):
                cb = None
        if rh is not None:
            try:
                rh = max(0, min(100, int(rh)))
            except (TypeError, ValueError):
                rh = None
        return pt, cb, tr, rh, rcr
    except json.JSONDecodeError as e:
        preview = text[:300].replace("\n", " ")
        tail = text[-200:].replace("\n", " ") if len(text) > 500 else ""
        print(
            f"  parse-failure for {display_name} "
            f"({len(text)} chars, JSONDecodeError {e}): "
            f"HEAD={preview!r}" + (f" ...TAIL={tail!r}" if tail else ""),
            flush=True,
        )
        return None, None, None, None, None


def build_profile_prompt(
    display_name: str,
    messages: list[dict],
    username: str = "",
    user_id: int = 0,
    existing_profile: dict | None = None,
    lint_feedback: str = "",
) -> str | None:
    """The writer's prompt for one member, or None when there is nothing to
    write from (too few messages, or no message newer than the prior
    profile). Moved out of _generate_profile on 2026-11-29 so the Claude
    path (scripts/profile_lane.py) sends the same prompt; see that
    function's docstring for the incremental and cold-start modes."""
    min_msgs = getattr(settings, "profile_min_messages", None) or MIN_MESSAGES_FOR_PROFILE_FALLBACK
    if len(messages) < min_msgs:
        return None
    sample_size = (
        getattr(settings, "profile_sample_size", None)
        or MESSAGES_PER_PROFILE_SAMPLE_FALLBACK
    )
    # Dynamic cap: the configured `sample_size` (default 500) is the
    # FLOOR — enough for typical daily-cadence activity. When the
    # refresh has been broken for several days OR a user goes on a
    # multi-day yap spree, scale up so the prompt captures the full
    # delta instead of dropping the oldest new messages. Hard ceiling
    # at _DYNAMIC_SAMPLE_HARD_CAP bounds prompt size + token cost.
    #
    # Slice naturally respects list length — if there are 200 messages
    # but cap=500, sample=200 (not padded). Same when there are 1700
    # new messages — sample=1700 with cap=3000.
    _DYNAMIC_SAMPLE_HARD_CAP = 3000

    # Incremental vs cold-start branching
    prior_profile_block = ""
    if existing_profile and existing_profile.get("profile_text"):
        last_seen = existing_profile.get("last_seen_message_at") or ""
        # Filter to messages strictly newer than what the prior profile saw.
        # ISO timestamps are lexically comparable, so direct string > works.
        if last_seen:
            new_messages = [m for m in messages if m["timestamp"] > last_seen]
        else:
            new_messages = messages
        # If literally nothing new (shouldn't happen given delta-skip but
        # defensive), don't burn a Gemini call.
        if not new_messages:
            return None
        dynamic_cap = max(
            sample_size, min(_DYNAMIC_SAMPLE_HARD_CAP, len(new_messages))
        )
        sample = _stratified_sample(new_messages, dynamic_cap)
        ts = existing_profile.get("trader_score")
        prior_profile_block = PRIOR_PROFILE_TEMPLATE.format(
            last_seen=last_seen or "(unknown)",
            # without the code-written "(said Oct 12)" tails, which are
            # re-derived before save, and with each kept bullet's message
            # ids, so the writer keeps citing them
            prior_profile_text=_prior_with_citations(existing_profile) or "(no prior text)",
            prior_trader_score=ts if ts is not None else "n/a",
            prior_trader_rationale=existing_profile.get("trader_rationale") or "(none)",
        )
    else:
        # Cold-start: bounded tighter than the incremental hard cap. A
        # 90-day deep rebuild of a heavy yapper would otherwise ship a
        # 3000-message prompt; 1500 stratified messages carry the same
        # signal (per-channel floors guarantee the minority-channel
        # color) at half the tokens. (The placeholder corruption in the
        # first rebuild batch hit SMALL users too, so prompt size wasn't
        # the primary cause — the template was — but there's no quality
        # upside to mega-prompts and real cost.)
        _COLD_SAMPLE_CAP = 1500
        dynamic_cap = max(
            sample_size, min(_COLD_SAMPLE_CAP, len(messages))
        )
        sample = _stratified_sample(messages, dynamic_cap)

    msgs_block = _format_messages_block(sample)
    analyst_trades_block = _format_analyst_trades_block(user_id)
    points_block = _format_points_block(user_id)
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    prompt = PROFILE_PROMPT.format(
        display_name=display_name,
        username=username or display_name,
        user_id=user_id,
        msg_count=len(messages),
        messages_block=msgs_block,
        analyst_trades_block=analyst_trades_block,
        points_block=points_block,
        today_utc=today_utc,
        prior_profile_block=prior_profile_block,
    )
    # Other members this member names, by the names the room uses
    # (2026-10-18 audit M4: "the Wock-support" was read as drug use; Wock
    # is a member). Only names that appear in this sample, so the block
    # stays a few lines.
    try:
        _named = db.members_named_in_text(msgs_block)
        _named.pop(int(user_id), None)
        if _named:
            _disp = {r[0]: r[1] for r in db.get_connection().execute(
                "SELECT user_id, display_name FROM user_profiles").fetchall()}
            _lines = [f"- {', '.join(sorted(set(s))[:3])}: the member {_disp.get(uid) or uid}"
                      for uid, s in list(_named.items())[:15]]
            prompt += ("\n\n---\nROOM MEMBERS NAMED IN THESE MESSAGES (these words are people, "
                       "not slang, drugs or places):\n" + "\n".join(_lines))
    except Exception:
        pass
    # Lint-retry feedback (2026-07-11): when the first generation failed
    # the profile lint, the violations are appended verbatim so the
    # retry fixes exactly what failed.
    if lint_feedback:
        prompt += (
            "\n\n---\nLINT FEEDBACK — your previous attempt failed these "
            "checks. Fix each one:\n" + lint_feedback
        )
    return prompt


def _claude_draft(text: str | None, display_name: str):
    """A Claude reply parsed the way Gemini's is, or None when it carries no
    profile (the member is then written by Gemini)."""
    if not text:
        return None
    parsed = parse_profile_response(text, display_name)
    return parsed if parsed[0] else None


def _lint_retry_wanted(from_claude: bool, hard: list, soft: list) -> bool:
    """A Gemini draft is retried on any lint violation, as before. A Claude
    draft is retried (by Gemini, with the violations as feedback) only on a
    hard one: a soft violation is accepted with a log, so Gemini's retry
    does not replace a Claude profile over a soft check."""
    return bool(hard) if from_claude else bool(hard or soft)


async def _claude_first_drafts(eligible, user_meta, existing_profiles, cold_uids,
                               force: bool) -> tuple[dict[int, str], str]:
    """Every eligible member's prompt, built as the Gemini path builds it,
    written by Claude through the profile lane. {user_id: reply} and a note."""
    from scripts import profile_lane

    def _build():
        rows = []
        for uid, msgs in eligible:
            meta = user_meta[uid]
            existing = None if (force or uid in cold_uids) else existing_profiles.get(uid)
            p = build_profile_prompt(meta["display_name"], msgs, username=meta.get("username", ""),
                                     user_id=uid, existing_profile=existing)
            if p:
                rows.append({"user_id": uid, "prompt": p})
        return rows

    try:
        rows = await asyncio.to_thread(_build)
        texts, note = await asyncio.to_thread(
            profile_lane.fetch_nightly, rows, settings.github_token,
            deadline_s=60 * max(1, int(settings.profile_lane_deadline_minutes)))
    except Exception as e:
        texts, note = {}, f"lane failed ({type(e).__name__})"
    if not texts:
        try:
            from discord_bot.ops_alert import ops_alert_sync
            await asyncio.to_thread(
                ops_alert_sync,
                f"Profile refresh: no Claude drafts arrived ({note}). Gemini wrote tonight's profiles.",
                dedupe_key="profile-claude-lane")
        except Exception:
            pass
    return texts, note


async def _generate_profile(
    gemini_client: genai.Client,
    display_name: str,
    messages: list[dict],
    username: str = "",
    http_session: aiohttp.ClientSession | None = None,
    images: list[dict] | None = None,
    user_id: int = 0,
    existing_profile: dict | None = None,
    lint_feedback: str = "",
) -> tuple[
    str | None, int | None, str | None, int | None, str | None
]:
    """Run Gemini to produce one user's profile + scores in ONE call.

    Returns (profile_text, trader_score, trader_rationale,
    racial_humor_score, trader_examples) or all-None on hard failure.

    When `images` is non-empty and `http_session` is provided, attaches the
    most-recent up-to-profile_image_cap images as multipart input. Every
    image goes through PIL normalize (RGB JPEG, capped 1600px) BEFORE
    being sent — catches CMYK / palette / RGBA / oversized / corrupt
    bytes that Gemini Vision was rejecting at the 400-INVALID_ARGUMENT
    rate previously.

    Response format: STRICT JSON with profile_text + trader_score +
    trader_rationale fields. response_mime_type=application/json forces
    Gemini to escape the markdown prose inside the JSON string properly.

    INCREMENTAL UPDATE MODE: when `existing_profile` is provided (a dict
    with keys: profile_text, last_seen_message_at, trader_score,
    trader_rationale, racial_humor_score), the function:
      - Filters `messages` to ONLY those newer than the prior
        last_seen_message_at (skipping messages the prior profile already saw)
      - Inserts the prior profile + UPDATE-MODE instructions into the prompt
      - Asks the model to modify rather than rewrite
    This preserves long-term character (running jokes from months ago,
    established voice) while letting recent events update what's drifted,
    and drops token spend dramatically vs full-history regenerate.

    COLD-START MODE: when `existing_profile` is None, full original
    behavior — model authors from scratch using the messages provided.
    """
    prompt = build_profile_prompt(
        display_name, messages, username=username, user_id=user_id,
        existing_profile=existing_profile, lint_feedback=lint_feedback)
    if prompt is None:
        return None, None, None, None, None

    vision_enabled = (
        getattr(settings, "profile_image_ocr_enabled", False)
        and http_session is not None
        and images
    )

    def _parse_response(text: str):
        return parse_profile_response(text, display_name)

    # 16000 tokens of output headroom. Thinking models burn most of the
    # budget on internal reasoning we can't directly observe. At 8000
    # tokens, the new "WHO YOU'RE PROFILING" prompt section pushed some
    # profiles back into MAX_TOKENS truncation (250-580 chars). 16000
    # gives the visible output enough room to complete even if the
    # model's thinking allocation is fixed at several thousand tokens.
    # Most models cap at 16384 — 16000 stays safely under that.
    _MAX_OUTPUT_TOKENS = 16000

    # Gemini 2.5/3.x Flash models use "thinking" tokens before emitting
    # visible output — those count against max_output_tokens. The API
    # rejects setting BOTH thinkingBudget AND thinkingLevel ("you can
    # only set one"). thinkingLevel=MINIMAL appears to be the more
    # reliable way to request minimal reasoning (thinkingBudget=0 was
    # silently ignored in an earlier run). Profile generation is
    # structured extraction — no reasoning chain needed.
    _THINKING_CONFIG = types.ThinkingConfig(
        thinkingLevel=types.ThinkingLevel.MINIMAL,
    )

    # Internal calibration tool — bot characterizes how users talk, it
    # doesn't moderate or publish raw content. Default Gemini safety
    # filters truncate mid-stream when reading chat with slurs / racial
    # humor (the exact signal we're trying to score). BLOCK_NONE across
    # the board so the model can finish a structured JSON response on
    # any user's raw history. Output is consumed internally by another
    # LLM call (the /ask context), never returned raw to end users.
    _SAFETY_SETTINGS = [
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
            threshold=types.HarmBlockThreshold.BLOCK_NONE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
            threshold=types.HarmBlockThreshold.BLOCK_NONE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
            threshold=types.HarmBlockThreshold.BLOCK_NONE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
            threshold=types.HarmBlockThreshold.BLOCK_NONE,
        ),
    ]

    # Structured-output schema. Forces Gemini to escape quotes inside
    # profile_text correctly (without this, free-form JSON mode produces
    # unescaped inner quotes from user phrase quotes and the parser
    # chokes mid-stream).
    #
    # IMPORTANT: profile_text needs an explicit max_length. Without it,
    # Gemini's structured-output mode self-limits string fields at some
    # implicit ~700-1100 char natural stopping point — the model emits
    # finish_reason=STOP mid-sentence even though there are thousands of
    # tokens of budget left. Setting max_length=8000 tells the schema
    # validator the string can grow well past that ceiling. (This was
    # the cause of the 2pale/Oracle/RE4L/succi/G mid-word truncations.)
    # FIELD ORDER MATTERS for structured output. Gemini emits fields
    # in schema-property order. profile_text last means the short
    # int/string fields commit first, leaving the model's full
    # remaining output budget free for the long markdown string.
    # When profile_text was first, the model would commit to a short
    # profile_text (sometimes only section 1), satisfy the schema
    # with the other small fields, and emit STOP — producing 400-700
    # char truncations across all retry temperatures because the
    # ordering anchored the failure.
    _RESPONSE_SCHEMA = types.Schema(
        type=types.Type.OBJECT,
        properties={
            # chatter_base replaces the old trader_score field. Gemini
            # outputs only its qualitative chat-pattern judgment
            # (0-50); Python computes the final trader_score as
            # min(50, chatter_base) + receipt_points  # no upper cap
            # downstream. The honesty modifier (a separate ±10 field
            # in a prior schema) was folded into the chatter bracket
            # placement — bag-holder / average / sharp brackets bake
            # in self-awareness, gloat patterns, and tilt cycles
            # directly. This eliminates the receipt hallucination
            # class — Gemini physically cannot output the receipt
            # component because it's not in the schema.
            "chatter_base": types.Schema(type=types.Type.INTEGER),
            "trader_rationale": types.Schema(
                type=types.Type.STRING,
                # 3-5 dense sentences of savage-but-hilarious with
                # specific receipts (~400-900 chars typical). 1500
                # cap leaves headroom without inviting paragraphs.
                max_length=1500,
            ),
            "racism_rationale": types.Schema(
                type=types.Type.STRING,
                # Same 3-5 sentence shape as trader_rationale.
                max_length=1500,
            ),
            "profile_text": types.Schema(
                type=types.Type.STRING,
                max_length=8000,
            ),
            # personal_ammo + trader_examples both removed as of the
            # 5-section restructure. Their content lives inside
            # profile_text in the Voice / Retarded takes / Recent
            # trades / Recent personal life sections. Old DB rows
            # may still have stale personal_ammo / trader_examples
            # data; display code ignores both.
        },
        required=[
            "chatter_base",
            "trader_rationale",
            "racism_rationale",
            "profile_text",
        ],
    )

    def _get_finish_reason(resp) -> str | None:
        """Return the response's finish_reason as a string, or None."""
        try:
            cand = resp.candidates[0] if resp.candidates else None
            fr = getattr(cand, "finish_reason", None) if cand else None
            return str(fr) if fr is not None else None
        except Exception:
            return None

    def _log_finish(resp, label: str) -> None:
        """Log finish_reason only when it's not STOP (the diagnostic
        signal — STOP is normal, anything else means premature ending)."""
        fr = _get_finish_reason(resp)
        if fr and fr not in ("FinishReason.STOP", "STOP", "1"):
            print(
                f"  finish_reason for {display_name} ({label}): {fr}",
                flush=True,
            )

    # Profiles below this char length are treated as suspicious — we log
    # finish_reason regardless of STOP and retry once with a fresh call.
    # 5-section structure averages 3000-3500 chars for a healthy
    # profile. Anything under 2500 is missing sections — section 1
    # only is usually ~400-700 chars; sections 1-3 ~2000-2500. So the
    # retry threshold needs to be high enough to catch partial
    # outputs that the model claimed STOP on.
    _SHORT_PROFILE_THRESHOLD = 2500

    async def _try_text_only(
        temperature: float = 0.3,
    ) -> tuple[
        tuple[
            str | None, int | None, str | None, int | None,
            str | None,
        ],
        str | None,
    ]:
        # 2026-05-28: switched from hardcoded
        # "gemini-3.1-flash-lite-preview" to settings.gemini_model (now
        # defaults to GA "gemini-3.1-flash-lite"). Earlier history
        # claimed the GA model returned 4-char garbage for long
        # prompts — re-tested in prod on 2026-05-28 with the actual
        # profile config (16K output tokens, response_schema,
        # safety_settings, thinking MINIMAL) and both GA and preview
        # produced full output. The -preview suffix is a moving target
        # that Google can change without notice; the GA model is the
        # safer default for everyone-the-same.
        text_model = settings.profile_gemini_model or settings.gemini_model
        resp = await gemini_client.aio.models.generate_content(
            model=text_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=temperature,
                # Match the vision-path budget. 2500 was leaving the
                # visible output a few hundred chars after the model's
                # default thinking burned most of the budget, producing
                # mid-sentence truncations across heavy-yapper users
                # (SV at 264 chars, ZHawk at 299, etc.). 16000 gives
                # the visible structured output enough room to complete
                # even with minimal thinking.
                max_output_tokens=_MAX_OUTPUT_TOKENS,
                response_mime_type="application/json",
                # response_schema is required — without it the model
                # emits unescaped inner quotes ("...the room's "edge"...")
                # that break json.loads. Schema forces the SDK to handle
                # escaping for string fields.
                response_schema=_RESPONSE_SCHEMA,
                # Safety filters off — real chat content contains slurs
                # and edgy banter that triggers the default thresholds
                # and causes the model to write "null" as profile_text
                # sentinel. Internal calibration tool; output is consumed
                # by another LLM, not republished raw.
                safety_settings=_SAFETY_SETTINGS,
                # Minimal thinking — profile generation is structured
                # extraction, no reasoning chain needed. Without this the
                # model burns most of max_output_tokens on internal
                # reasoning before emitting any visible JSON, which is
                # what caused the 250-850 char truncation pattern.
                thinking_config=_THINKING_CONFIG,
            ),
        )
        _log_finish(resp, f"text-only/{text_model}@t{temperature}")
        return (
            _parse_response((resp.text or "").strip()),
            _get_finish_reason(resp),
        )

    async def _attempt(temperature: float = 0.3) -> tuple[
        tuple[
            str | None, int | None,
            str | None, int | None, str | None,
        ],
        str | None,
    ]:
        """One full generation attempt. Returns (parsed_tuple,
        finish_reason). finish_reason is None if not retrievable.
        temperature controls sampling — higher values produce more
        variance and tend to break out of deterministic short-output
        patterns when retrying."""
        if vision_enabled:
            image_cap = getattr(settings, "profile_image_cap", 20)
            img_sample = images[-image_cap:]
            blobs = await asyncio.gather(
                *[_download_image(http_session, a["url"]) for a in img_sample],
                return_exceptions=True,
            )
            parts: list = []
            attached = 0
            for att, blob in zip(img_sample, blobs):
                if not isinstance(blob, (bytes, bytearray)) or not blob:
                    continue
                # PIL normalize → clean RGB JPEG. Handles CMYK, palette,
                # RGBA, animated GIFs (first frame), oversized. Returns
                # None if PIL can't decode — drop those.
                clean = _normalize_image_bytes(bytes(blob))
                if clean is None:
                    continue
                parts.append(
                    types.Part.from_bytes(data=clean, mime_type="image/jpeg")
                )
                attached += 1
            if attached == 0:
                # No usable images — fall through to text-only.
                return await _try_text_only(temperature=temperature)
            parts.append(types.Part.from_text(text=prompt))
            vision_model = (
                getattr(settings, "gemini_vision_model", "")
                or settings.profile_gemini_model or settings.gemini_model
            )
            try:
                response = await gemini_client.aio.models.generate_content(
                    model=vision_model,
                    contents=parts,
                    config=types.GenerateContentConfig(
                        temperature=temperature,
                        max_output_tokens=_MAX_OUTPUT_TOKENS,
                        response_mime_type="application/json",
                        response_schema=_RESPONSE_SCHEMA,
                        safety_settings=_SAFETY_SETTINGS,
                        thinking_config=_THINKING_CONFIG,
                    ),
                )
            except Exception as vision_err:
                print(
                    f"  vision failed for {display_name} "
                    f"({attached} imgs, model={vision_model}), "
                    f"falling back to text-only: {vision_err}",
                    flush=True,
                )
                # _try_text_only already returns (parse_tuple, finish_reason)
                return await _try_text_only(temperature=temperature)
            _log_finish(response, f"vision/{vision_model}")
            return (
                _parse_response((response.text or "").strip()),
                _get_finish_reason(response),
            )
        else:
            # _try_text_only already returns (parse_tuple, finish_reason).
            # The bug from earlier — `return await _try_text_only(), None`
            # double-wrapped the tuple, causing the dispatch loop to see
            # result[0] as a 4-tuple (the parse_tuple itself) with len 4
            # instead of the actual profile_text string. That's what
            # caused weeks of debugging chasing nonexistent 4-char model
            # outputs.
            return await _try_text_only(temperature=temperature)

    try:
        result, finish_reason = await _attempt(temperature=0.3)
        # Retry-on-short with INCREASING temperature: the model deterministically
        # produces short outputs for some users at low temperature (mid-sentence
        # cuts that look like STOP but are real truncations of the inner JSON
        # string). Same-temp retry rarely helps. Bumping temperature breaks the
        # deterministic short-output path and usually completes the full profile.
        for retry_temp in (0.7, 1.0):
            profile_text = result[0]
            if not profile_text or len(profile_text) >= _SHORT_PROFILE_THRESHOLD:
                break
            print(
                f"  short profile for {display_name} "
                f"({len(profile_text)} chars, finish={finish_reason}) "
                f"— retrying at temp={retry_temp}",
                flush=True,
            )
            retry_result, retry_finish = await _attempt(temperature=retry_temp)
            retry_text = retry_result[0]
            # Keep whichever attempt produced more content so far
            if retry_text and len(retry_text) > len(profile_text):
                print(
                    f"  retry@t={retry_temp} better for {display_name} "
                    f"({len(retry_text)} chars, finish={retry_finish})",
                    flush=True,
                )
                result = retry_result
                finish_reason = retry_finish
            else:
                print(
                    f"  retry@t={retry_temp} no better for {display_name} "
                    f"(orig={len(profile_text)}, "
                    f"retry={len(retry_text) if retry_text else 'None'}, "
                    f"finish={retry_finish})",
                    flush=True,
                )
        return result
    except Exception as e:
        print(f"  ERROR profiling {display_name}: {e}", flush=True)
        return None, None, None, None, None


async def run(days: int, channels: list[str], *, force: bool = False) -> None:
    if not settings.discord_bot_token:
        print("ERROR: DISCORD_BOT_TOKEN not set", file=sys.stderr)
        sys.exit(1)
    if not settings.google_api_key:
        print("ERROR: GOOGLE_API_KEY not set", file=sys.stderr)
        sys.exit(1)

    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)
    from ai_analysis.usage_ledger import make_client
    gemini_client = make_client("profile_refresh")

    summary_lines: list[str] = []

    @client.event
    async def on_ready():
        try:
            # Channel resolution. When `channels` is empty we read from
            # ALL channels in chat_messages — no Discord-side resolution
            # needed. The legacy --channels "a,b" override path still
            # validates that those names exist in the connected guilds
            # (so a typo errors out instead of silently producing zero
            # results).
            targets: list[discord.TextChannel] = []
            if channels:
                for guild in client.guilds:
                    for ch in guild.text_channels:
                        if ch.name in channels:
                            targets.append(ch)
                if not targets:
                    print(f"ERROR: none of {channels} found",
                          file=sys.stderr, flush=True)
                    return
                print(f"Channels: {[ch.name for ch in targets]}",
                      flush=True)
            else:
                print("Channels: ALL (no filter — reading every "
                      "ingested channel in chat_messages)", flush=True)
            print(f"Backfilling last {days} days...", flush=True)

            cutoff = datetime.now(timezone.utc) - timedelta(days=days)

            # Note: previously this skipped settings.analyst_primary_author
            # (Abe) from profile generation under the assumption that the
            # KEY USERS block in the /ask system prompt was authoritative
            # for him. User now wants Abe profiled like anyone else — the
            # KEY USERS rules still apply for his trade voice / pick-roast
            # ban, the profile is additional context. The analyst_primary_
            # author setting still scopes the OCR watcher; it just no
            # longer excludes from profiling.

            # Per-user accumulator: user_id -> list of message dicts
            by_user: dict[int, list[dict]] = defaultdict(list)
            user_meta: dict[int, dict] = {}  # user_id -> {username, display_name}
            # Image attachments per user (oldest-first), used for vision
            # when profile_image_ocr_enabled. Each entry: {url, content_type, ts}
            images_by_user: dict[int, list[dict]] = defaultdict(list)
            # Slur counts per user (regex-matched in their own messages
            # over the scan window). Folded into the profile row at upsert.
            slur_counts: dict[int, int] = defaultdict(int)
            # Slur example snippets per user — newest-first, capped per
            # user. Surfaced in the published snapshot so readers can see
            # actual usage rather than just the bare count.
            slur_examples: dict[int, list[str]] = defaultdict(list)
            _SLUR_EXAMPLES_PER_USER = 5

            # Phase 2: prefer the local chat_messages store over a fresh
            # Discord scan. If the store has reasonable coverage for
            # these channels in this window, use it — much faster, no
            # gateway contention, no rate limits. The Discord-scan
            # fallback below stays in place for cold-start / failure
            # recovery.
            _STORE_COVERAGE_FLOOR = 100  # min rows to consider the store usable
            store_rows = await asyncio.to_thread(
                db.count_chat_messages_for_channels, channels, days=days)
            use_store = store_rows >= _STORE_COVERAGE_FLOOR
            if use_store:
                (
                    by_user, user_meta, images_by_user,
                    slur_counts, slur_examples,
                ) = await asyncio.to_thread(_load_user_data_from_store, channels, days)

            # Fix #5: Discord scan path removed. chat_ingestion is the
            # canonical source of historical Discord messages — anything
            # that scans Discord directly should live there, not be
            # duplicated in profile-refresh. If the store is empty for
            # the configured channels, the operator should trigger
            # /refresh_chat (which uses retry+resume + gap-detect) before
            # running profile-refresh.
            #
            # Result of this cleanup: ~120 LOC removed. Profile-refresh
            # is now a pure CONSUMER of chat_messages, not a producer.
            if not use_store:
                print(
                    f"ERROR: chat_messages store has only {store_rows} rows "
                    f"for these channels in the last {days}d (need >= "
                    f"{_STORE_COVERAGE_FLOOR}). Trigger /refresh_chat "
                    f"full_window:true to populate, then re-run profile "
                    f"refresh. Profile-refresh no longer scans Discord "
                    f"directly — chat_ingestion is the single source of "
                    f"truth for chat history.",
                    file=sys.stderr,
                    flush=True,
                )
                return

            # Filter to users meeting threshold
            min_msgs = (
                getattr(settings, "profile_min_messages", None)
                or MIN_MESSAGES_FOR_PROFILE_FALLBACK
            )
            delta_threshold = getattr(settings, "profile_delta_threshold", 50)

            # Bulk-fetch existing profiles so we can apply the delta skip:
            # a user with an existing profile is only re-profiled if they
            # have enough NEW messages (timestamp > stored last_seen_*)
            # since the last run. Brand-new users (no row) skip this check
            # and use min_msgs as the cold-start gate.
            existing_profiles = db.get_profiles_for_users(list(by_user.keys()))

            # Deep-rebuild cycle (2026-07-11). Incremental refreshes are
            # a one-way valve: they read ONLY messages newer than the
            # last pass, so anything a window missed is unrecoverable
            # forever (ZHawk: 46 fitness messages, 0 in the dossier).
            # Every profile now cycles through a from-scratch rebuild on
            # a 90-day window: due when the last cold-start build is
            # older than the cycle, or the profile is stale (>21d
            # without ANY refresh — quiet users otherwise freeze with
            # stale scores because the delta gate never fires for them).
            # Capped per run so each 6h tick spreads the Gemini cost.
            _DEEP_REBUILD_DAYS = 90
            _DEEP_REBUILD_CYCLE_DAYS = 30
            _DEEP_REBUILD_STALE_DAYS = 21
            _DEEP_REBUILD_PER_RUN = 6
            _now_utc = datetime.now(timezone.utc)
            _cycle_cut = (_now_utc - timedelta(
                days=_DEEP_REBUILD_CYCLE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
            _stale_cut = (_now_utc - timedelta(
                days=_DEEP_REBUILD_STALE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
            _rebuild_stamp = _now_utc.strftime("%Y-%m-%d %H:%M:%S")
            rebuild_due: set[int] = set()
            by_user_deep: dict[int, list[dict]] = {}
            if not force:
                for _uid, _prof in existing_profiles.items():
                    _lfr = (_prof.get("last_full_rebuild_at") or "")
                    _upd = (_prof.get("updated_at") or "")
                    if (not _lfr or _lfr < _cycle_cut) or (
                            _upd and _upd < _stale_cut):
                        rebuild_due.add(_uid)
                if len(rebuild_due) > _DEEP_REBUILD_PER_RUN:
                    _ordered = sorted(
                        rebuild_due,
                        key=lambda u: (
                            existing_profiles[u].get("last_full_rebuild_at")
                            or ""
                        ),
                    )
                    rebuild_due = set(_ordered[:_DEEP_REBUILD_PER_RUN])
                if rebuild_due:
                    print(
                        f"Deep-rebuild due for {len(rebuild_due)} user(s) — "
                        f"loading {_DEEP_REBUILD_DAYS}d window for them",
                        flush=True,
                    )
                    (
                        by_user_deep, _deep_meta, _deep_images,
                        _deep_slur_counts, _deep_slur_examples,
                    ) = await asyncio.to_thread(
                        _load_user_data_from_store, channels, _DEEP_REBUILD_DAYS
                    )
                    # Rebuild users take the deep window's meta/slur/image
                    # data — a 90d slur count superset beats the 30d one,
                    # and a dormant user (zero msgs in 30d) has no 30d
                    # meta at all.
                    for _uid in rebuild_due:
                        if _uid in _deep_meta:
                            user_meta[_uid] = _deep_meta[_uid]
                        if _uid in _deep_images:
                            images_by_user[_uid] = _deep_images[_uid]
                        if _uid in _deep_slur_counts:
                            slur_counts[_uid] = _deep_slur_counts[_uid]
                        if _uid in _deep_slur_examples:
                            slur_examples[_uid] = _deep_slur_examples[_uid]
            # Users whose generation runs COLD-START this pass (fresh
            # profile from the full window, not an incremental edit).
            cold_uids: set[int] = set(rebuild_due)

            # Adaptive window (2026-07-29). Members with healthy lifetime
            # volume but thin recent activity (arcticaces: 7 msgs/30d,
            # itsasandbox: 2, ilonsta: 0) give the generator nothing to
            # build anchored bullets from — generations come back empty
            # or lint-fail, and the keep-prior valve freezes their old
            # text forever. Widen their material window instead; widened
            # users run cold-start (a wider window can't be an
            # incremental "only new messages" diff).
            _ADAPTIVE_MIN_MSGS = 60
            _ADAPTIVE_WINDOW_DAYS = 180
            _thin = [
                u for u, m in by_user.items()
                if len(m) < _ADAPTIVE_MIN_MSGS and u not in rebuild_due
            ]
            if _thin:
                print(
                    f"Adaptive window: {len(_thin)} user(s) under "
                    f"{_ADAPTIVE_MIN_MSGS} msgs in {days}d — loading "
                    f"{_ADAPTIVE_WINDOW_DAYS}d window for them",
                    flush=True,
                )
                (
                    _aw_users, _aw_meta, _aw_images,
                    _aw_slurs, _aw_slur_ex,
                ) = await asyncio.to_thread(
                    _load_user_data_from_store, channels, _ADAPTIVE_WINDOW_DAYS
                )
                _widened = 0
                for _uid in _thin:
                    _wide = _aw_users.get(_uid) or []
                    if len(_wide) > len(by_user.get(_uid) or []):
                        by_user[_uid] = _wide
                        if _uid in _aw_meta:
                            user_meta[_uid] = _aw_meta[_uid]
                        if _uid in _aw_images:
                            images_by_user[_uid] = _aw_images[_uid]
                        if _uid in _aw_slurs:
                            slur_counts[_uid] = _aw_slurs[_uid]
                        if _uid in _aw_slur_ex:
                            slur_examples[_uid] = _aw_slur_ex[_uid]
                        cold_uids.add(_uid)
                        _widened += 1
                print(
                    f"  widened {_widened} user(s) to "
                    f"{_ADAPTIVE_WINDOW_DAYS}d material",
                    flush=True,
                )

            eligible: list[tuple[int, list[dict]]] = []
            skipped_lurkers = 0
            skipped_stable = 0  # existing profile, not enough new material
            # FORCE-mode floor: 30 msgs (matches what we promise in the
            # message + the docstring). Default-mode floor stays at
            # min_msgs (100 by default) so cold-start gating still applies
            # to fresh users with thin history. Users who ALREADY have a
            # profile bypass both floors in force mode — they're already
            # in the ranking, so re-rank them regardless of msg count
            # (otherwise low-activity users locked in old scores forever).
            FORCE_LIFETIME_FLOOR = 30
            if force:
                print(
                    f"FORCE mode: bypassing delta_threshold — every user "
                    f"above the {FORCE_LIFETIME_FLOOR}-msg lifetime floor "
                    f"(or with an existing profile) will be re-profiled.",
                    flush=True,
                )
            for uid, msgs in by_user.items():
                has_existing_profile = uid in existing_profiles
                if not force and uid in rebuild_due:
                    # Deep-rebuild pass: 90d window, cold-start, bypasses
                    # the delta gate. It keeps the same 30-message floor
                    # the dormant-rebuild path below uses (2026-09-26):
                    # without it, five near-silent members (9-27
                    # messages) got an empty response every run, the
                    # empty run never stamped last_full_rebuild_at, so
                    # they were due again next run — 398 paid, discarded
                    # calls in 30 days.
                    _deep = by_user_deep.get(uid) or msgs
                    if len(_deep) < FORCE_LIFETIME_FLOOR:
                        # Stamped as rebuilt: nothing to rebuild from, and
                        # an unstamped profile stays oldest and takes one
                        # of the run's 6 rebuild slots every run.
                        db.stamp_profile_rebuild(uid, _rebuild_stamp)
                        skipped_lurkers += 1
                        continue
                    eligible.append((uid, _deep))
                    continue
                if force:
                    # In force mode: existing profile bypasses the floor
                    # entirely; new users still need >= FORCE_LIFETIME_FLOOR.
                    floor = 0 if has_existing_profile else FORCE_LIFETIME_FLOOR
                else:
                    floor = min_msgs
                if len(msgs) < floor:
                    skipped_lurkers += 1
                    continue
                if not force:
                    last_seen = (
                        existing_profiles.get(uid) or {}
                    ).get("last_seen_message_at")
                    if has_existing_profile and last_seen:
                        new_msgs_count = sum(
                            1 for m in msgs if m["timestamp"] > last_seen
                        )
                        if new_msgs_count < delta_threshold:
                            skipped_stable += 1
                            continue
                eligible.append((uid, msgs))
            # Rebuild-due users with NO messages in the base window
            # (dormant — exactly the stale-profile class #4 exists for)
            # never appear in by_user; pull their content from the deep
            # window so the rebuild still runs and their scores re-derive
            # under current rules.
            for uid in rebuild_due:
                if uid in by_user:
                    continue
                _deep_msgs = by_user_deep.get(uid) or []
                if len(_deep_msgs) >= FORCE_LIFETIME_FLOOR:
                    eligible.append((uid, _deep_msgs))
                else:
                    db.stamp_profile_rebuild(uid, _rebuild_stamp)
            eligible.sort(key=lambda t: -len(t[1]))  # most active first

            # Optional hard cap (default 0 = no cap; rely on threshold)
            max_n = settings.max_user_profiles
            if max_n > 0 and len(eligible) > max_n:
                trimmed = len(eligible) - max_n
                eligible = eligible[:max_n]
                print(f"\nCapped to top {max_n} users by message count "
                      f"(trimmed {trimmed} below the cap)", flush=True)
            if force:
                eligibility_label = (
                    f"existing profiles re-ranked + new users >= "
                    f"{FORCE_LIFETIME_FLOOR} msgs"
                )
            else:
                eligibility_label = (
                    f">= {min_msgs} msgs, >= {delta_threshold} new since "
                    f"last profile"
                )
            print(
                f"\n{len(eligible)} users eligible ({eligibility_label})",
                flush=True,
            )
            print(
                f"  skipped: {skipped_lurkers} lurkers, "
                f"{skipped_stable} stable (already-fresh profiles)",
                flush=True,
            )

            summary_lines.append(
                f"# User profile backfill — last {days} days\n\n"
            )
            channels_label = (
                ", ".join(ch.name for ch in targets) if targets
                else "ALL ingested channels"
            )
            summary_lines.append(
                f"- **Channels:** {channels_label}\n"
            )
            summary_lines.append(
                f"- **Cutoff:** {cutoff.isoformat()}\n"
            )
            summary_lines.append(
                f"- **Cold-start threshold:** {min_msgs} messages\n"
            )
            summary_lines.append(
                f"- **Delta threshold (existing profiles):** "
                f"{delta_threshold} new messages since last profile\n"
            )
            summary_lines.append(
                f"- **Skipped:** {skipped_lurkers} lurkers, "
                f"{skipped_stable} stable (fresh profiles)\n"
            )
            # Claude writes the first drafts when the switch is on; anyone
            # without a usable draft falls through to Gemini below.
            _backend = (getattr(settings, "profile_backend", "") or "gemini").strip().lower()
            claude_texts: dict[int, str] = {}
            claude_drafted: set[int] = set()
            if _backend == "claude_lane" and eligible:
                claude_texts, _lane_note = await _claude_first_drafts(
                    eligible, user_meta, existing_profiles, cold_uids, force)
                print(f"Claude lane: {_lane_note}", flush=True)
            summary_lines.append(
                f"- **Model:** "
                f"{settings.profile_gemini_model or settings.gemini_model}"
                + (f" (Claude lane: {len(claude_texts)} drafts)" if _backend == "claude_lane" else "")
                + "\n"
            )
            summary_lines.append(
                f"- **Vision (image OCR):** "
                f"{'enabled' if settings.profile_image_ocr_enabled else 'disabled'}"
                + (f" (cap {settings.profile_image_cap} imgs/user)\n\n"
                   if settings.profile_image_ocr_enabled else "\n\n")
            )

            # Fix A: failure counters across the whole batch. These feed
            # into the summary pipeline_event so we can spot the broken
            # pipeline pattern (high eligible, low success) without
            # querying per-user pipeline_events. Per-user failures are
            # also written as their own pipeline_events rows for
            # detailed forensics.
            n_success = 0
            n_failure_exception = 0
            n_failure_empty = 0

            # Deterministic score math, extracted (2026-07-11) so the
            # lint-retry path can recompute scores from a regenerated
            # chatter_base without duplicating the policy. n_msgs is the
            # BASE-window activity count — deep-rebuild users read 90d of
            # content but are scored on 30d activity like everyone else.
            def _final_trader_score(uid: int, n_msgs: int, chatter_base):
                if chatter_base is None:
                    return None
                try:
                    _ledger = db.compute_member_points(uid, days=21)
                    _receipt_pts = int(_ledger.get("points") or 0)
                except Exception:
                    _receipt_pts = 0
                _clipped = max(0, min(50, int(chatter_base)))
                _mult = min(
                    1.0, n_msgs / TRADER_SCORE_ACTIVITY_FULL_CREDIT_MSGS
                )
                # 2026-06-02 policy: no upper bound — scaled chatter caps
                # at 50, receipts unbounded above.
                return max(0, round(_clipped * _mult) + _receipt_pts)

            def _scaled_racism(n_msgs: int, score):
                if score is None:
                    return None
                _mult = min(
                    1.0, n_msgs / TRADER_SCORE_ACTIVITY_FULL_CREDIT_MSGS
                )
                return max(0, min(100, round(int(score) * _mult)))

            async def _first_draft(uid, meta, msgs, existing, http_session):
                parsed = _claude_draft(claude_texts.get(uid), meta["display_name"])
                if parsed:
                    claude_drafted.add(uid)
                    return parsed
                return await _generate_profile(
                    gemini_client,
                    meta["display_name"],
                    msgs,
                    username=meta.get("username", ""),
                    http_session=http_session,
                    images=images_by_user.get(uid, []),
                    user_id=uid,
                    existing_profile=existing,
                )

            # One shared aiohttp session for all image downloads across
            # the batch. Lives for the duration of the Gemini loop.
            async with aiohttp.ClientSession() as http_session:
                # Parallel batches of GEMINI_CONCURRENCY
                for i in range(0, len(eligible), GEMINI_CONCURRENCY):
                    batch = eligible[i:i + GEMINI_CONCURRENCY]
                    tasks = []
                    for uid, msgs in batch:
                        meta = user_meta[uid]
                        # Existing profile triggers incremental-update mode
                        # in _generate_profile (sends prior profile + only
                        # new messages to the model). None for cold-start.
                        # FORCE mode: deliberately pass existing=None so
                        # _generate_profile takes the cold-start branch —
                        # uses the FULL 30-day window of messages (not
                        # just messages > last_seen) and writes a fresh
                        # profile from scratch under the current prompt
                        # structure. Without this, force would bypass
                        # the eligibility gate but still feed only the
                        # tiny incremental delta to Gemini.
                        existing = (
                            None if (force or uid in cold_uids)
                            else existing_profiles.get(uid)
                        )
                        tasks.append(_first_draft(uid, meta, msgs, existing, http_session))
                    results = await asyncio.gather(*tasks, return_exceptions=True)
                    # Single Gemini call per user returns
                    # (profile_text, trader_score, trader_rationale,
                    #  racial_humor_score) as one JSON response.
                    for (uid, msgs), result in zip(batch, results):
                        meta = user_meta[uid]
                        # Fix A: persistent per-user failure logging.
                        # Previously every failure was stdout-only and died
                        # with the container. Now they're rows in
                        # pipeline_events so we can spot patterns (which
                        # users, which failure mode, repeat skips) without
                        # access to live worker logs.
                        if isinstance(result, Exception):
                            n_failure_exception += 1
                            print(f"  ✗ {meta['display_name']}: {result}",
                                  flush=True)
                            try:
                                db.record_pipeline_event(
                                    "profile_user_failure", "exception",
                                    {
                                        "user_id": uid,
                                        "username": meta.get("username"),
                                        "display_name": meta.get("display_name"),
                                        "msg_count": len(msgs),
                                        "exception_type": type(result).__name__,
                                        "exception_message": str(result)[:500],
                                    },
                                )
                            except Exception as log_err:
                                print(f"    (failure-event write failed: {log_err})",
                                      flush=True)
                            continue
                        profile, chatter_base, trader_rationale, racial_humor_score, racism_rationale = result
                        # Python-side deterministic final-score
                        # computation. Gemini outputs only the chatter
                        # judgment (0-50); the receipt component comes
                        # from the structured 14-day ledger (verified
                        # impossible-to-hallucinate). Honesty modifier
                        # was removed — the chatter brackets bake in
                        # self-awareness / gloat patterns / tilt cycles
                        # directly via bracket placement.
                        #
                        # Activity penalty (added 2026-05-28): chatter
                        # scales linearly until the credibility
                        # threshold so a 45-msg user can't out-rank a
                        # 1467-msg user on a thin Gemini read. Receipts
                        # stay un-scaled — they're objective trade
                        # signal that the activity floor doesn't apply
                        # to. Final score = scaled_chatter +  # no upper cap
                        # receipt_pts) with scaled_chatter =
                        # clip(chatter_base, 50) * min(1, msgs/300).
                        # Score on BASE-window activity (30d), not the
                        # content window — a deep-rebuild user reading 90d
                        # of content must not get a 3x activity-credibility
                        # advantage over 30d-scored peers.
                        _score_n = len(by_user.get(uid) or msgs)
                        trader_score = _final_trader_score(
                            uid, _score_n, chatter_base
                        )
                        # Activity multiplier on racism too (added
                        # 2026-05-29): same 500-msg credibility floor.
                        # A user with 45 msgs and a 95 racial_humor
                        # bracket placement can't certify the pattern
                        # over volume; scale it down so the racism
                        # rank reflects sustained behavior, not a
                        # single sharp sample. The raw bracket call
                        # from Gemini stays valid as the read on the
                        # chat that IS visible; Python applies the
                        # credibility factor downstream. Same as
                        # trader_score's chatter-base scaling.
                        racial_humor_score = _scaled_racism(
                            _score_n, racial_humor_score
                        )
                        # Guard: don't overwrite a substantial prior
                        # profile with a much shorter truncated one.
                        # Heavy users sometimes get section-1-only
                        # responses even after retries; we'd rather
                        # KEEP the prior long profile than downgrade
                        # to a partial.
                        #
                        # BUT: this guard only makes sense for users
                        # with enough chat to PRODUCE a long profile.
                        # Thin-history users (< 500 msgs, the activity
                        # full-credit threshold) can't write 2000-char
                        # profiles because there isn't enough chat to
                        # describe — their correct output IS short.
                        # The guard was permanently locking them at
                        # whatever score the OLD (pre-activity-ramp)
                        # Gemini grading produced, which is exactly
                        # the Tied / KsFs / Soysoo / Quackers stuck-
                        # at-#3 bug. Skip the guard for thin users so
                        # the activity ramp can actually reach them.
                        prior = existing_profiles.get(uid)
                        prior_len = len((prior or {}).get("profile_text") or "")
                        new_len = len(profile or "")
                        thin_user = _score_n < TRADER_SCORE_ACTIVITY_FULL_CREDIT_MSGS
                        if (
                            profile
                            and not thin_user
                            and prior_len >= 2000
                            and new_len < 2000
                            and new_len < int(prior_len * 0.5)
                        ):
                            n_failure_empty += 1
                            print(
                                f"  ⚠ {meta['display_name']}: truncated "
                                f"({new_len} chars) vs prior {prior_len} — "
                                f"keeping prior, treating as failure",
                                flush=True,
                            )
                            try:
                                db.record_pipeline_event(
                                    "profile_user_failure", "truncated_downgrade",
                                    {
                                        "user_id": uid,
                                        "username": meta.get("username"),
                                        "display_name": meta.get("display_name"),
                                        "msg_count": len(msgs),
                                        "new_len": new_len,
                                        "prior_len": prior_len,
                                    },
                                )
                            except Exception:
                                pass
                            continue
                        if not profile:
                            n_failure_empty += 1
                            print(f"  ✗ {meta['display_name']}: empty / unparseable response",
                                  flush=True)
                            try:
                                db.record_pipeline_event(
                                    "profile_user_failure", "empty_response",
                                    {
                                        "user_id": uid,
                                        "username": meta.get("username"),
                                        "display_name": meta.get("display_name"),
                                        "msg_count": len(msgs),
                                        "trader_score_returned": trader_score,
                                        "racial_humor_score_returned": racial_humor_score,
                                        "trader_rationale_len": (
                                            len(trader_rationale) if trader_rationale else 0
                                        ),
                                    },
                                )
                            except Exception as log_err:
                                print(f"    (failure-event write failed: {log_err})",
                                      flush=True)
                            # Thin-user rescore fallback. When Gemini
                            # returns empty (often the case for thin-
                            # history users — the model can't produce
                            # a meaningful structured profile off 18
                            # messages and the JSON-schema validator
                            # gives back nothing), don't just `continue`
                            # past — that locks the user at whatever
                            # trader_score they had pre-fix forever
                            # (Tied at #4 with score 55 lived on this
                            # branch for 9 days). Instead, partial-
                            # update just the trader_score and racism
                            # score using the new activity multiplier
                            # against their prior chatter estimate.
                            # profile_text + rationales stay untouched
                            # (upsert COALESCEs Nones). Tied at 18
                            # msgs with prior trader_score 55 (mostly
                            # chatter) gets rescored to 2 cleanly.
                            prior = existing_profiles.get(uid) or {}
                            prior_trader = prior.get("trader_score")
                            thin_user = _score_n < TRADER_SCORE_ACTIVITY_FULL_CREDIT_MSGS
                            if thin_user and prior_trader is not None:
                                try:
                                    _ledger_fb = db.compute_member_points(uid, days=21)
                                    _receipt_fb = int(_ledger_fb.get("points") or 0)
                                except Exception:
                                    _receipt_fb = 0
                                _mult_fb = min(
                                    1.0,
                                    _score_n / TRADER_SCORE_ACTIVITY_FULL_CREDIT_MSGS,
                                )
                                # Estimate prior chatter from prior
                                # trader_score - prior_receipts. The
                                # prior_receipts isn't stored, but for
                                # thin users it's usually small/zero;
                                # the multiplier is small enough that
                                # a few-point over-estimate doesn't
                                # move the result much.
                                if prior_trader is not None:
                                    prior_chatter = max(0, min(50, int(prior_trader)))
                                    rescored_trader = max(
                                        0,
                                        min(
                                            100,
                                            round(prior_chatter * _mult_fb) + _receipt_fb,
                                        ),
                                    )
                                else:
                                    rescored_trader = None
                                try:
                                    # Pass the EXISTING profile_text
                                    # so the upsert's NOT-NULL on that
                                    # column stays satisfied. Other
                                    # fields stay COALESCE'd via Nones
                                    # → prior values preserved.
                                    db.upsert_user_profile(
                                        user_id=uid,
                                        username=meta.get("username"),
                                        display_name=meta.get("display_name"),
                                        profile_text=(prior.get("profile_text") or ""),
                                        message_count_at_update=len(msgs),
                                        last_seen_message_at=(
                                            msgs[-1]["timestamp"] if msgs else None
                                        ),
                                        trader_score=rescored_trader,
                                    )
                                    print(
                                        f"    rescored {meta['display_name']} via fallback: "
                                        f"trader {prior_trader}→{rescored_trader}",
                                        flush=True,
                                    )
                                    n_failure_empty -= 1  # rescore counts as recovery
                                except Exception as fb_err:
                                    print(
                                        f"    fallback rescore write failed: {fb_err}",
                                        flush=True,
                                    )
                            continue

                        # Verify the profile's quoted phrases against
                        # the user's actual chat_messages. Catches
                        # hallucinated quotes the incremental-update
                        # path carried forward from a stale prior
                        # profile. Quotes are extracted from the
                        # profile_text body (which now contains all
                        # the verbatim Voice / Retarded takes /
                        # Recent personal life material).
                        claim_check = _verify_profile_claims(
                            profile, None,
                            meta.get("username", ""), author_id=uid,
                        )

                        # Profile lint (2026-07-11) — the spec finally has
                        # teeth: detect → one retry with the violations as
                        # feedback → keep-prior on residual HARD failure.
                        # 17/54 live profiles were under the personal-life
                        # floor with nothing enforcing it.
                        _hard_v, _soft_v = _lint_profile(
                            profile, len(msgs), claim_check
                        )
                        # A Claude draft that fails only on unanchored
                        # bullets loses them before any retry, so Gemini
                        # does not rewrite it over a trim.
                        _from_claude = uid in claude_drafted
                        if _from_claude and _hard_v:
                            _trim = _drop_unanchored_bullets(profile)
                            if _trim != profile:
                                _t_claim = _verify_profile_claims(
                                    _trim, None, meta.get("username", ""),
                                    author_id=uid)
                                _t_hard, _t_soft = _lint_profile(
                                    _trim, len(msgs), _t_claim)
                                if not _t_hard:
                                    profile, claim_check = _trim, _t_claim
                                    _hard_v, _soft_v = _t_hard, _t_soft
                        if _hard_v or _soft_v:
                            if _lint_retry_wanted(_from_claude, _hard_v, _soft_v):
                                _fb = "\n".join(
                                    f"- {v}" for v in (_hard_v + _soft_v)
                                )
                                print(
                                    f"  ⚠ {meta['display_name']}: lint "
                                    f"({len(_hard_v)} hard, {len(_soft_v)} "
                                    f"soft) — retrying with feedback",
                                    flush=True,
                                )
                                try:
                                    _r = await _generate_profile(
                                        gemini_client,
                                        meta["display_name"],
                                        msgs,
                                        username=meta.get("username", ""),
                                        http_session=http_session,
                                        images=images_by_user.get(uid, []),
                                        user_id=uid,
                                        existing_profile=(
                                            None if (force or uid in cold_uids)
                                            else existing_profiles.get(uid)
                                        ),
                                        lint_feedback=_fb,
                                    )
                                except Exception as _r_err:
                                    print(f"    lint retry failed: {_r_err}",
                                          flush=True)
                                    _r = (None, None, None, None, None)
                                if _r and _r[0]:
                                    _r_claim = _verify_profile_claims(
                                        _r[0], None, meta.get("username", ""),
                                        author_id=uid,
                                    )
                                    _r_hard, _r_soft = _lint_profile(
                                        _r[0], len(msgs), _r_claim
                                    )
                                    # Accept the retry only when it's strictly
                                    # better (never trade fewer hard for more
                                    # total violations).
                                    if (len(_r_hard) <= len(_hard_v)
                                            and len(_r_hard) + len(_r_soft)
                                            < len(_hard_v) + len(_soft_v)):
                                        (profile, chatter_base, trader_rationale,
                                         racial_humor_score, racism_rationale) = _r
                                        trader_score = _final_trader_score(
                                            uid, _score_n, chatter_base
                                        )
                                        racial_humor_score = _scaled_racism(
                                            _score_n, racial_humor_score
                                        )
                                        claim_check = _r_claim
                                        _hard_v, _soft_v = _r_hard, _r_soft
                                        claude_drafted.discard(uid)
                                        print("    lint retry improved — using it",
                                              flush=True)
                            if _hard_v:
                                # A profile that fails only because some bullets
                                # carry no anchor quote ships without those
                                # bullets instead of keeping a stale one
                                # (2026-10-18 audit M14: trieukha500 kept a
                                # profile 115 messages old).
                                _trim = _drop_unanchored_bullets(profile)
                                if _trim != profile:
                                    _t_claim = _verify_profile_claims(
                                        _trim, None, meta.get("username", ""),
                                        author_id=uid)
                                    _t_hard, _t_soft = _lint_profile(
                                        _trim, len(msgs), _t_claim)
                                    if not _t_hard:
                                        profile, claim_check = _trim, _t_claim
                                        _hard_v, _soft_v = _t_hard, _t_soft
                                        print("    unanchored bullets dropped; "
                                              "lint passes", flush=True)
                            if _hard_v:
                                _has_prior = bool(
                                    (existing_profiles.get(uid) or {})
                                    .get("profile_text")
                                )
                                try:
                                    db.record_pipeline_event(
                                        "profile_user_failure",
                                        "lint_hard_fail",
                                        {
                                            "user_id": uid,
                                            "username": meta.get("username"),
                                            "violations": _hard_v[:5],
                                            "kept_prior": _has_prior,
                                        },
                                    )
                                except Exception:
                                    pass
                                if _has_prior:
                                    # Keep the prior dossier over shipping a
                                    # structurally broken one.
                                    n_failure_empty += 1
                                    print(
                                        f"  ✗ {meta['display_name']}: lint "
                                        f"hard-fail after retry — keeping "
                                        f"prior profile",
                                        flush=True,
                                    )
                                    continue
                                print(
                                    f"  ⚠ {meta['display_name']}: lint "
                                    f"hard-fail on cold-start — accepting "
                                    f"with log (no prior to keep)",
                                    flush=True,
                                )
                            elif _soft_v:
                                try:
                                    db.record_pipeline_event(
                                        "profile_lint_soft", "accepted",
                                        {
                                            "user_id": uid,
                                            "username": meta.get("username"),
                                            "violations": _soft_v[:5],
                                        },
                                    )
                                except Exception:
                                    pass

                        if claim_check["unverified_count"] > 0:
                            print(
                                f"  ⚠ {meta['display_name']}: "
                                f"{claim_check['unverified_count']} of "
                                f"{claim_check['checked_quotes']} quoted "
                                f"phrases not found in their chat — "
                                f"possible hallucinations: "
                                f"{claim_check['unverified_quotes'][:3]}",
                                flush=True,
                            )

                        last_seen = msgs[-1]["timestamp"]
                        slur_n = slur_counts.get(uid, 0)
                        # JSON-encode the regex slur examples (TEXT
                        # column). slur_examples is deterministic
                        # floor signal — kept even though primary
                        # ammo display now lives inside profile_text.
                        slur_ex = slur_examples.get(uid, [])
                        slur_ex_json = json.dumps(slur_ex) if slur_ex else None

                        # trader_examples and personal_ammo deliberately
                        # not passed — both removed from the schema.
                        # Their content lives inside profile_text now
                        # (Voice / Retarded takes / Recent trades /
                        # Recent personal life sections). Old DB rows
                        # keep stale data via COALESCE.
                        # Cold-start builds (force / deep-rebuild / brand
                        # new user) stamp last_full_rebuild_at so the
                        # rebuild cycle knows when this dossier last saw a
                        # from-scratch pass. Incremental passes send None
                        # (COALESCE preserves the prior stamp).
                        _is_cold = (
                            force or uid in cold_uids
                            or uid not in existing_profiles
                        )
                        # A quote the member never wrote does not ship
                        # (2026-10-10 audit, G's invented quote).
                        profile, _dq = _drop_unverified_quote_lines(
                            profile, claim_check.get("unverified_quotes") or [])
                        for _d in _dq:
                            print(f"  [quotes] {meta['username']}: dropped {_d[:100]}")
                        # Copypasta, invented framing, invented single-quoted
                        # anchors and room-reaction claims (2026-10-18 audit
                        # M1/M2/M5/M8): the bullet goes, nothing is rewritten.
                        _sources: dict = {}
                        try:
                            from scripts import profile_guards as _pg
                            profile, _pgd = _pg.apply(
                                profile, uid, claim_check.get("verified_quotes") or [],
                                sources_out=_sources)
                            for _d in _pgd:
                                print(f"  [guards] {meta['username']}: dropped {_d[:140]}")
                        except Exception as _e:
                            print(f"  [guards] skipped for {uid}: {_e}")
                        # the {m<id>} citations never reach the saved text
                        from scripts import profile_guards as _pg
                        profile = _pg.strip_citations(profile)
                        # Recent trades is written from the trade log in
                        # code; the writer's version is discarded
                        # (2026-10-30 audit, design note 3).
                        try:
                            from scripts import profile_trades as _pt
                            _member_trades = _pt.member_trades(uid)
                            profile = _pt.write_recent_trades(profile, _member_trades)
                            from scripts import profile_guards as _pg
                            trader_rationale = _pg.fix_receipts_claim(trader_rationale, profile)
                            trader_rationale, _rd = _pg.check_rationale(
                                trader_rationale, uid, str(_member_trades))
                            for _d in _rd:
                                print(f"  [guards] {meta['username']}: rationale dropped {_d[:140]}")
                        except Exception as _e:
                            print(f"  [trades] Recent trades not written for {uid}: {_e}")
                        db.upsert_user_profile(
                            user_id=uid,
                            username=meta["username"],
                            display_name=meta["display_name"],
                            profile_text=profile,
                            message_count_at_update=_score_n,
                            last_seen_message_at=last_seen,
                            slur_count=slur_n,
                            racial_humor_score=racial_humor_score,
                            trader_score=trader_score,
                            trader_rationale=trader_rationale,
                            racism_rationale=racism_rationale,
                            slur_examples=slur_ex_json,
                            last_full_rebuild_at=(
                                _rebuild_stamp if _is_cold else None
                            ),
                            profile_sources=json.dumps(_sources),
                        )
                        n_success += 1
                        n_imgs = len(images_by_user.get(uid, []))
                        rh_display = (
                            racial_humor_score
                            if racial_humor_score is not None else 'n/a'
                        )
                        summary_lines.append(
                            f"## {meta['display_name']} ({meta['username']}) — "
                            f"{len(msgs)} msgs"
                            + (f", {n_imgs} imgs"
                               if n_imgs and settings.profile_image_ocr_enabled
                               else "")
                            + f"\n\n_slurs: {slur_n} · "
                            f"racial-humor: {rh_display}/100 · "
                            f"trader-score: {trader_score if trader_score is not None else 'n/a'}_"
                            + (f"\n_rationale: {trader_rationale}_"
                               if trader_rationale else "")
                            + f"\n\n{profile}\n\n---\n\n"
                        )
                        img_tag = (
                            f" + {min(n_imgs, settings.profile_image_cap)} imgs"
                            if n_imgs and settings.profile_image_ocr_enabled
                            else ""
                        )
                        score_bits = [f"slur={slur_n}"]
                        if racial_humor_score is not None:
                            score_bits.append(f"rh={racial_humor_score}")
                        if trader_score is not None:
                            score_bits.append(f"trader={trader_score}")
                        score_tag = " | " + " ".join(score_bits)
                        print(
                            f"  ✓ {meta['display_name']:<25} "
                            f"{len(msgs):>4} msgs{img_tag}"
                            f"{score_tag} "
                            f"→ {len(profile)} chars",
                            flush=True,
                        )

            # Dormant-user sweep. Anyone with an existing profile who
            # didn't show up in by_user (zero messages in the window)
            # is invisible to the main refresh loop — they never get
            # iterated, never get the activity-ramp treatment. Their
            # scores stay frozen at whatever they had when last active.
            # KsFs lived in this bug for 9 days, sitting at score 45
            # while not having posted in over a month. Same hide
            # behavior for dozens of other dormant ex-active users.
            #
            # Fix: rescore every dormant profile with msgs=0 in window.
            # Activity multiplier = 0, so trader_score = receipts only.
            # No Gemini call needed — just arithmetic on stored fields.
            # Profile_text stays untouched (upsert COALESCEs Nones).
            # Fetch ALL existing profiles, not just the ones in
            # by_user. The `existing_profiles` dict above was built
            # via get_profiles_for_users(by_user.keys()) and only
            # contains profiles for users with messages in the
            # window — which is exactly the set we need to EXCLUDE
            # from the dormant sweep. We need the COMPLEMENT.
            n_dormant = 0
            seen_uids = set(by_user.keys())
            try:
                all_profile_rows = db.get_connection().execute(
                    "SELECT user_id, username, display_name, "
                    "       profile_text, trader_score, "
                    "       racial_humor_score, last_seen_message_at "
                    "  FROM user_profiles"
                ).fetchall()
                all_existing_profiles = {
                    int(r["user_id"]): dict(r) for r in all_profile_rows
                }
            except Exception as e:
                print(f"Dormant sweep: profile fetch failed: {e}", flush=True)
                all_existing_profiles = {}
            for uid, prior in all_existing_profiles.items():
                if uid in seen_uids:
                    continue
                # Skip users we just couldn't reach (no username = data
                # corruption / orphan row).
                username = prior.get("username")
                display_name = prior.get("display_name")
                if not username:
                    continue
                try:
                    _ledger_d = db.compute_member_points(uid, days=21)
                    _receipt_d = int(_ledger_d.get("points") or 0)
                except Exception:
                    _receipt_d = 0
                # msgs=0 → multiplier=0 → chatter contribution = 0.
                # New score = receipts only. Dormant users with no
                # receipts drop to 0; dormant users with stale receipts
                # (caller closes still in 14d window) keep their
                # receipt component.
                prior_trader = prior.get("trader_score")
                # 2026-06-02 policy: no upper cap on trader_score. Dormant
                # rescore preserves whatever receipts remain in window.
                rescored_trader = (
                    max(0, _receipt_d)
                    if prior_trader is not None else None
                )
                # Score and message count only: the profile text, its
                # updated_at and slur_count are left as they were
                # (2026-10-05 audit, db.rescore_dormant_profile).
                try:
                    db.rescore_dormant_profile(uid, rescored_trader)
                    n_dormant += 1
                except Exception as d_err:
                    print(
                        f"    dormant rescore failed for "
                        f"{display_name or username}: {d_err}",
                        flush=True,
                    )
            if n_dormant:
                print(
                    f"\nDormant sweep: rescored {n_dormant} users with "
                    f"zero messages in the {days}-day window "
                    f"(score → receipts-only).",
                    flush=True,
                )

            # trader_rank is now computed on-read via
            # db.get_global_trader_ranks() — no batch recompute needed.
            # See db.recompute_trader_ranks_on_profiles docstring for
            # the deprecation note.

            print(f"\nProfiled {len(eligible)} users.", flush=True)

            # Observability (fix #7 + Fix A): record run summary with
            # success/failure tallies. eligible == n_success +
            # n_failure_exception + n_failure_empty when the loop ran
            # to completion. If they don't add up, the loop exited
            # early — that's its own bug signal.
            try:
                db.record_pipeline_event(
                    "profile_refresh",
                    "completed",
                    {
                        "window_days": days,
                        "channels": channels,
                        "eligible": len(eligible),
                        "succeeded": n_success,
                        "failed_exception": n_failure_exception,
                        "failed_empty": n_failure_empty,
                        "skipped_lurkers": skipped_lurkers,
                        "skipped_stable": skipped_stable,
                        "store_rows_in_window": store_rows,
                        "backend": _backend,
                        "claude_drafts_received": len(claude_texts),
                        # drafts that went through the checks as Claude's
                        # (not replaced by a Gemini lint retry)
                        "claude_drafts_kept": len(claude_drafted),
                    },
                )
            except Exception as e:
                print(f"  (could not record pipeline event: {e})", flush=True)
        finally:
            await client.close()

    await client.start(settings.discord_bot_token)

    out_name = (
        f"backfill_user_profiles_"
        f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}.md"
    )
    out_path = _REPO_ROOT / out_name
    out_path.write_text("".join(summary_lines), encoding="utf-8")
    print(f"\nSummary written to {out_path}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30,
                        help="Days of history to scan (default 30)")
    # Default to empty — profile builder reads ALL ingested channels in
    # chat_messages within the window. Pass --channels "a,b" to scope
    # tighter for ad-hoc backfills. The narrower profile_channels filter
    # was dropped (image OCR + broader ingest provides richer signal).
    parser.add_argument(
        "--channels", type=str, default="",
        help="Comma-separated channel names. Default empty = ALL "
             "channels in chat_messages."
    )
    parser.add_argument(
        "--no-vision", action="store_true",
        help=(
            "Force text-only mode — skip image attachment entirely even "
            "if images are available. Used to A/B-test whether the vision "
            "path is causing short / truncated profile outputs."
        ),
    )
    parser.add_argument(
        "--force", action="store_true",
        help=(
            "Bypass the delta-threshold gate. Re-profile every user "
            "above the lifetime min_messages floor regardless of how "
            "many new messages they've accumulated. Used after a prompt "
            "change to refresh all existing dossiers in one shot."
        ),
    )
    args = parser.parse_args()
    if args.no_vision:
        # Override the setting in-process; doesn't touch the env var
        settings.profile_image_ocr_enabled = False
        print("--no-vision: vision pipeline disabled for this run",
              flush=True)
    channels = [c.strip() for c in args.channels.split(",") if c.strip()]
    asyncio.run(run(args.days, channels, force=args.force))


if __name__ == "__main__":
    main()
