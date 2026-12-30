#!/usr/bin/env python3
"""Single source of truth for pilot wiring — destination, model
pinning, and reader tiers.

WHY THIS FILE
=============
The owner's destination decision for the pilot tree is OUTSTANDING
(plan §0). Every piece reads its root from here, so that decision
changes ONE constant and nothing else. Same for the model strings:
the plan's freeze rule makes a mid-pilot model change a clock restart,
which is only enforceable if there is exactly one place the strings
live.

Override PILOT_ROOT with the PILOT_ROOT env var (the workflows pass
it) so a relocation needs no code edit at all.
"""
from __future__ import annotations

import hashlib
import os

# Which repository holds what (2026-12-16, owner). The code and the jobs stay
# in the public repository, where Actions are free. Bank research text and
# member data live in the private one, at the same paths on branches of the
# same names. False sends every write back to the public repository.
PRIVATE_DATA = True
PUBLIC_REPO = "gabjew90/Institutional-report-bot"
PRIVATE_REPO = "gabjew90/institutional-report-bot-private"
DATA_REPO = PRIVATE_REPO if PRIVATE_DATA else PUBLIC_REPO
PRIVATE_PATHS = ("pilot", "ask-logs", "ask-qc", "profile-snapshots")
# The pulse's input and the routine's working files, which quote the bank
# notes (step 2, 2026-12-16). The routine reads and pushes them through its
# own checkout of the private repository. False sends them back to the public
# one and changes nothing else.
PRIVATE_PULSE_FILES = True
PULSE_FILE_DIRS = ("pulse-context", "pulse-output")
# What a reader of the pulse is meant to see. Everything else under
# pulse-output/ is private, a folder added later included.
PUBLIC_PULSE_DIRS = ("pulse-output/archive", "pulse-output/web")
# The finished Omnipulse, on the public pulse-data branch.
PUBLIC_EDITION_DIR = "omnipulse"


def is_private(path: str) -> bool:
    """Does this path belong in the private repository?"""
    parts = path.strip("/").split("/")
    if parts[0] in PULSE_FILE_DIRS:
        return (PRIVATE_DATA and PRIVATE_PULSE_FILES
                and "/".join(parts[:2]) not in PUBLIC_PULSE_DIRS)
    return PRIVATE_DATA and parts[0] in PRIVATE_PATHS


# Where the pilot tree lives. Owner decision 2026-09-01 (option B):
# a dedicated ORPHAN branch, not the production pulse-data branch, so
# the pilot cannot touch production artifacts even by accident, the
# pulse archive's history stays readable, and cleanup after the
# verdict is deleting one branch.
PILOT_BRANCH = os.environ.get("PILOT_BRANCH", "pilot-data")
# Root WITHIN that branch's checkout. Env-overridable so a relocation
# still needs no code edit.
PILOT_ROOT = os.environ.get("PILOT_ROOT", "pilot")

# Subdirectory NAMES, and the rooted paths derived from them. A tool
# that is handed the pilot root at runtime (pilot_list_unread) joins the
# names; everything else uses the rooted constants. Both come from here,
# so a relocation is still one edit — before 2026-09-03 the unread
# scanner spelled "source-text" and "cards" itself and a rename would
# have left it globbing the old layout, reporting zero unread forever.
SOURCE_TEXT_SUBDIR = "source-text"
SOURCE_TEXT_ALL_SUBDIR = "source-text-all"
CARDS_SUBDIR = "cards"
SHADOW_SUBDIR = "shadow"
GRADES_SUBDIR = "grades"
OPS_SUBDIR = "ops"

SOURCE_TEXT_DIR = f"{PILOT_ROOT}/source-text"
# MEDIUM documents, for the graders' source set only (2026-09-02); the
# readers never read this tree.
SOURCE_TEXT_ALL_DIR = f"{PILOT_ROOT}/source-text-all"
CARDS_DIR = f"{PILOT_ROOT}/cards"
SHADOW_DIR = f"{PILOT_ROOT}/shadow"
GRADES_DIR = f"{PILOT_ROOT}/grades"      # history only since 2026-11-23
SCOREBOARD_PATH = f"{PILOT_ROOT}/scoreboard.md"

# PINNED model strings (plan §3.7). Bare "opus"/"sonnet" are aliases
# that can move server-side mid-pilot — the shape behind two retracted
# findings in this repo. A change to any of these restarts the pilot
# clock; that is the whole reason they live in one place.
# Owner call 2026-09-16: every reader on Sonnet. Opus read the top-bank
# tier (55-70% of HIGH documents, 20-50 turns each) and that spend
# exhausted the shared seven-day Claude limit on 9/15, costing two
# production pulses. The grades showed no fidelity gap between the two
# reader tiers. The tier LABEL stays: the ledger and graders still
# split by it, and it keeps the option to put Opus back on one tier.
MODEL_READER_TOP = "claude-sonnet-5"    # GS/MS/JPM/Citi/DB/BofA
MODEL_READER_REST = "claude-sonnet-5"   # everything else
# 2026-12-30: the style guide was tested on Opus 5.6 and production ran Opus 5.
# See NOTES.md of that day.
MODEL_EDITOR = "claude-opus-5-6"

# Reader tiering (plan §3.2 — this plan's deviation, recorded).
# Matches the multimodal trigger's top-bank line so the two tier
# definitions in this repo cannot drift apart.
TOP_BANK_SOURCES = (
    "goldman", "gs", "morgan stanley", "ms", "jpm", "jpmorgan",
    "j.p. morgan", "citi", "citigroup", "deutsche", "db",
    "bofa", "bank of america", "merrill",
)


def reader_tier(source: str) -> tuple[str, str]:
    """(tier_name, pinned_model_string) for a document's source."""
    s = (source or "").strip().lower()
    if any(b in s for b in TOP_BANK_SOURCES):
        return "top", MODEL_READER_TOP
    return "rest", MODEL_READER_REST


# The editor writes from every HIGH note's verified evidence, across days,
# and not only from the notes a reader carded that morning
# (scripts/pilot_evidence.py, 2026-12-15, owner approved). False returns the
# one-day card pack, its unread-file rule and the light pulse on every
# morning without an upload, with no other change.
ROLLING_PACK = True
# MEDIUM notes' analyses fill room the HIGH notes leave in that pack
# (2026-12-15, owner approved). False returns the HIGH-only pack.
MEDIUM_FILL = True

# Topic-label contract (spec §4 amendment, 2026-09-10). A label is a
# pulse theme, at most this many per document; the verifier re-asks a
# document over the cap. Part of the frozen reader contract, so it
# lives with the other freeze-controlled values.
MAX_LABELS_PER_DOC = 5

# Hard grouping key for macro claims (instruments == []). Built from the
# calendar whitelist the pulse already hard-filters to (report/news_data
# TIER1_KEYWORDS), the RECAP market snapshot, and four corpus families
# neither covers. Closed set: the verifier coerces anything else to
# OTHER and counts it, so a bad vocabulary shows up in the ops record
# instead of in the ledger.
MACRO_KEYS = (
    # calendar whitelist
    "FED", "ECB", "BOJ", "BOE",
    "CPI", "PCE", "PPI", "JOBS", "GDP", "RETAIL_SALES", "ISM",
    # RECAP market snapshot
    "UST", "DXY", "GOLD", "OIL", "SPX", "VIX", "BTC",
    # corpus families the whitelist lacks
    "POSITIONING", "CREDIT", "FISCAL", "GEOPOLITICS",
    "OTHER",
)


def prompt_sha(text: str) -> str:
    """Short stable hash of a prompt's text, recorded in provenance.

    A pinned model string plus a prompt hash is what makes the freeze
    rule auditable after the fact rather than a promise: any day whose
    artifacts carry a different hash was graded under different
    instructions.
    """
    return hashlib.sha256(
        (text or "").encode("utf-8")).hexdigest()[:12]


def provenance(model_requested: str, model_version_returned: str | None,
               prompt_text: str) -> dict:
    """The provenance block every cards/grade file carries (§3.7).

    `model_version_returned` is recorded separately from the request
    because a pinned request string is a REQUEST, not a guarantee —
    the fixture harness learned this when a "-preview" alias moved
    under two baselines.
    """
    return {
        "model_requested": model_requested,
        "model_version_returned": model_version_returned or "unreported",
        "prompt_sha": prompt_sha(prompt_text),
    }


# Read give-up (2026-09-05). Five documents of 64-132 KB failed at the
# reader's turn limit on every one of fourteen runs on 2026-09-04: a 65%
# failure rate made of the same five files, ~100 wasted reader calls,
# and an editor day voided because they never left the unread list. A
# document that fails MAX_READ_ATTEMPTS reads is recorded under
# read-failures/<date>/<id>.json and is no longer "unread"; the editor
# meta records it as given_up_at_edit so the coverage gap stays visible.
READ_FAILURES_SUBDIR = "read-failures"
READ_FAILURES_DIR = f"{PILOT_ROOT}/read-failures"
MAX_READ_ATTEMPTS = 3
