"""Publish HIGH-priority source text to the pilot branch (piece 1).

WHY THIS EXISTS
===============
The pilot's readers run on GitHub Actions and therefore cannot reach
the Railway volume or SQLite. Whatever they read, the worker must
publish. This is that publisher: extracted full text plus a small
metadata file per HIGH document, committed to the `pilot-data` orphan
branch (owner call 2026-09-01, option B).

SCOPE DISCIPLINE
================
- HIGH only. The pilot is HIGH-only by design; publishing MEDIUM would
  quietly change the experiment's corpus.
- Gated on `PILOT_PUBLISH_ENABLED`, default OFF. It stays off until
  day -2 of the shakedown, so merely deploying this cannot start
  filling a branch.
- Publishes to `PILOT_BRANCH`, never to the production `pulse-data`
  branch. A bug here must not be able to touch production artifacts;
  that isolation is the entire reason option B was chosen.
- Idempotent by path: a document already published is skipped, so a
  redeploy or a retry does not duplicate the corpus (which would
  double-count in every pilot metric).
"""
from __future__ import annotations

import json
import logging
import re

log = logging.getLogger(__name__)

# A single document's text, capped. Bank PDFs run long and the pilot
# reads them whole; the cap exists so one pathological 400-page
# appendix cannot blow up a commit.
MAX_TEXT_BYTES = 400_000


def _slug(title: str) -> str:
    """Filesystem- and shell-safe slug. Space-free deliberately: the
    reader workflow reads a TSV of paths, and a space in a filename
    would split a field."""
    s = re.sub(r"[^A-Za-z0-9]+", "-", (title or "").strip())
    return re.sub(r"-+", "-", s).strip("-")[:60].lower() or "untitled"


def _file_analysis(pdf_file_id: int, date: str, priority: str, analysis: dict | None, model: str) -> None:
    """A HIGH note's finished analysis where the lane files its own. A
    record that is there already stays."""
    if not analysis or priority != "high":
        return
    from github_bridge import client as gh
    from scripts.pilot_analyze import ANALYSES
    from scripts.pilot_config import PILOT_BRANCH, PILOT_ROOT
    path = f"{PILOT_ROOT}/{ANALYSES}/{date}/{pdf_file_id}.json"
    if not gh.get_file(path, ref=PILOT_BRANCH):
        _put(path, json.dumps({"pdf_file_id": pdf_file_id, "model": model, "analysis": analysis}, default=str),
             f"pilot: analysis {pdf_file_id} ({model})")


def publish_high_document(*, pdf_file_id: int, file_name: str,
                          source: str, title: str, priority: str,
                          published_at: str | None,
                          full_text: str, total_pages: int = 0,
                          date: str | None = None,
                          dropbox_path: str = "", lane: bool = False,
                          analysis: dict | None = None, model: str = "") -> bool:
    """Commit one HIGH document's text + meta. True when published.

    `date` names the folder; by default it is the document's own date
    (`published_at`), else today. The Claude-lane hand-off passes the
    date it will look for the analysis under (github_bridge/claude_lane.py)
    and `lane=True`, which marks the meta so the lane analyses a MEDIUM
    note in source-text-all/ (2026-10-27).

    `analysis` is the finished analysis of a HIGH note the lane did not
    read (Gemini's, around the pulse). It is filed where the lane files its
    own, so the editor's evidence covers the note (scripts/pilot_evidence.py).

    Best-effort by contract: this runs inside the analysis pipeline
    and must never be able to fail an analysis. Every exit is a return,
    never a raise.
    """
    from config import settings
    if not getattr(settings, "pilot_publish_enabled", False):
        return False
    # HIGH feeds the readers (source-text/). MEDIUM is published to
    # source-text-all/ for the GRADERS only (2026-09-02): production's
    # pulse draws on MEDIUM documents too, and grading it against the
    # HIGH-only set marked its sentences "unsupported" for documents the
    # pilot simply never had. Readers never read source-text-all/. LOW is
    # not published.
    pri = (priority or "").strip().lower()
    if pri not in ("high", "medium"):
        return False

    try:
        from github_bridge import client as gh
        from scripts.pilot_config import PILOT_BRANCH, SOURCE_TEXT_ALL_DIR, SOURCE_TEXT_DIR

        base = SOURCE_TEXT_DIR if pri == "high" else SOURCE_TEXT_ALL_DIR
        date = date or (published_at or "")[:10] or _today()
        stem = f"{pdf_file_id}__{_slug(title or file_name)}"
        text_path = f"{base}/{date}/{stem}.txt"
        meta_path = meta_path_for(pdf_file_id, date, base)

        # Idempotence: a published document is never republished. A
        # duplicate would be read twice and double-count in every
        # pilot metric.
        if gh.get_file(meta_path, ref=PILOT_BRANCH):
            _file_analysis(pdf_file_id, date, pri, analysis, model)
            return False

        # NUL bytes survive PDF extraction in about 3% of documents, and
        # ripgrep (the graders' search) treats a file holding one as
        # binary and silently skips it. On 2026-09-24 five of the six
        # shadow sentences graded "unsupported" were in such files (JPM's
        # "favored names remain MS, PNC and FITB" on line 203 of 17527),
        # so the graders scored the pulse against a library they could
        # not read. Readers were unaffected; they read the file whole.
        text, truncated = clean_text(full_text)

        _put(text_path, text, f"pilot: source text {pdf_file_id} ({source})")
        _put(meta_path, json.dumps({
            "pdf_file_id": pdf_file_id,
            "file_name": file_name,
            "source": source,
            "title": title,
            "priority": priority,
            "published_at": published_at,
            "text_path": text_path,
            "truncated": truncated,
            # the Claude analysis lane copies it into its records
            # (scripts/pilot_analyze.py, 2026-10-06)
            "total_pages": int(total_pages or 0),
            # the bank's day, from the Dropbox day folder: the readers take
            # the newest first (scripts/pilot_list_unread.py, 2026-10-07)
            "note_date": note_date_from_path(dropbox_path),
            # handed to the Claude analysis lane (github_bridge/claude_lane.py)
            **({"lane": True} if lane else {}),
        }, indent=1),
            f"pilot: meta {pdf_file_id}")
        _file_analysis(pdf_file_id, date, pri, analysis, model)
        log.info(f"pilot: published {pdf_file_id} ({source}) "
                 f"{len(text)} chars{' [truncated]' if truncated else ''}")
        return True
    except Exception as e:
        # Never fail an analysis over the pilot. A missed document is
        # one fewer card; a raised exception here would be a
        # production incident caused by an experiment.
        log.warning(f"pilot publish failed for {pdf_file_id} "
                    f"(non-fatal): {e}")
        return False


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def title_from_file_name(file_name: str) -> str:
    """A readable title from a PDF's file name, for the pilot meta (the
    Omnipulse editor labels notes by it). Gemini's extracted title is not
    available yet at hand-off. Dropbox names replace ':' '?' and quotes
    with '_': "Rollercoaster_ How August's Seasonal _Gift_ Came" becomes
    "Rollercoaster: How August's Seasonal 'Gift' Came"."""
    t = re.sub(r"\.pdf$", "", (file_name or "").strip(), flags=re.I)
    t = re.sub(r"(^|\s)_([^_]+?)_(?=\s|$)", r"\1'\2'", t)  # _quoted_
    t = re.sub(r"(?<=\w)_(?=\w)", " ", t)  # GS_US_Economics
    t = re.sub(r"_ ", ": ", t)  # colon
    t = t.replace("_", "")  # a trailing ? or '
    return re.sub(r"\s+", " ", t).strip() or (file_name or "")


def lane_note_path(pdf_file_id: int, date: str) -> str:
    """Where a note handed to the lane before triage lives on the pilot
    branch (2026-11-28)."""
    from scripts.pilot_analyze import NOTES
    from scripts.pilot_config import PILOT_ROOT
    return f"{PILOT_ROOT}/{NOTES}/{date}/{int(pdf_file_id)}.json"


def clean_text(full_text: str) -> tuple[str, bool]:
    """(the text as published, whether it was cut). NUL bytes go (see
    publish_high_document) and one document is capped at MAX_TEXT_BYTES."""
    text = (full_text or "").replace("\x00", "")
    truncated = len(text.encode("utf-8")) > MAX_TEXT_BYTES
    if truncated:
        text = text.encode("utf-8")[:MAX_TEXT_BYTES].decode("utf-8", "ignore")
    return text, truncated


# A write to pilot-data is refused while another commit lands on the branch:
# GitHub answers 409, "is at X but expected Y". The lane's run commits a
# record every few seconds while the worker hands it the day's notes, so the
# two collide. Until 2026-12-09 a refused write was tried once more after
# 1.5 s and a second refusal sent the note to Gemini: 27 times on 2026-12-08,
# 26 of them a 409, 23 notes triaged and analysed by Gemini with the lane up
# and returning notes in minutes. Now a refusal is tried again over about 25
# seconds, which outlasts a burst of the run's commits.
_RETRY_WAITS_S = (1.5, 3.0, 6.0, 12.0)
_RETRY_STATUS = (409, 500, 502, 503)
# When a write has failed through every wait, GitHub is down and not busy:
# for this long the next writes get the one short second try they had
# before 2026-12-09, so a day's upload is not held 25 seconds a note
# before Gemini takes it.
_FAIL_FAST_S = 300.0
_fail_fast_until = 0.0


def _put(path: str, body: str, message: str):
    """gh.put_file on the pilot branch, tried again when the write is
    refused because the branch moved or GitHub had a moment. Raises the
    last error."""
    global _fail_fast_until
    import random
    import time
    from github_bridge import client as gh
    from scripts.pilot_config import PILOT_BRANCH
    waits = _RETRY_WAITS_S[:1] if time.monotonic() < _fail_fast_until else _RETRY_WAITS_S
    for wait in (*waits, None):
        try:
            out = gh.put_file(path, body, message, ref=PILOT_BRANCH)
            _fail_fast_until = 0.0
            return out
        except gh.GitHubError as e:
            if e.status not in _RETRY_STATUS:
                raise
            if wait is None:
                _fail_fast_until = time.monotonic() + _FAIL_FAST_S
                raise
            time.sleep(wait + random.uniform(0.0, 0.5))


def publish_lane_note(*, pdf_file_id: int, file_name: str, full_text: str,
                      total_pages: int, date: str, dropbox_path: str = "",
                      folder_path: str = "") -> bool:
    """Commit one note for the lane to triage: its text and what the triage
    prompt needs, in ONE file. True when the file is on the branch. Never
    raises.

    One file, where a triaged note takes two (text and meta): every note
    goes through here, LOW ones included, and a day's research is several
    hundred notes inside an hour. The priority is not known yet, so nothing
    is written to source-text/, the Omnipulse readers' folder. The lane's run
    copies a note there once it has triaged it HIGH (scripts/pilot_analyze.py)."""
    from config import settings
    if not getattr(settings, "pilot_publish_enabled", False):
        return False
    try:
        path = lane_note_path(pdf_file_id, date)
        text, truncated = clean_text(full_text)
        body = json.dumps({
            "pdf_file_id": int(pdf_file_id),
            "file_name": file_name,
            "folder_path": folder_path,
            "total_pages": int(total_pages or 0),
            "note_date": note_date_from_path(dropbox_path),
            "truncated": truncated,
            "text": text,
        }, ensure_ascii=False)
        # put_file overwrites a file that is there (a retried note), so no
        # look-up first.
        _put(path, body, f"lane: note {pdf_file_id} to triage")
        log.info(f"lane: published {pdf_file_id} for triage, {len(text)} chars"
                 f"{' [truncated]' if truncated else ''}")
        return True
    except Exception as e:
        log.warning(f"lane: note {pdf_file_id} not published (non-fatal): {e}")
        return False


def note_date_from_path(dropbox_path: str) -> str | None:
    """'/Current/2026/October/Oct 6/Goldman/x.pdf' -> '2026-10-06'."""
    m = re.search(r"/(\d{4})/[A-Za-z]+/([A-Za-z]{3})[a-z]*\.? (\d{1,2})/", dropbox_path or "")
    if not m or m.group(2).lower() not in _MONTHS:
        return None
    from datetime import date
    try:
        return date(int(m.group(1)), _MONTHS[m.group(2).lower()], int(m.group(3))).isoformat()
    except ValueError:
        return None


def meta_path_for(pdf_file_id: int, date: str, base: str | None = None) -> str:
    """Where a HIGH document's meta file lives on the pilot branch."""
    if base is None:
        from scripts.pilot_config import SOURCE_TEXT_DIR as base
    return f"{base}/{date}/{pdf_file_id}.meta.json"


def _today() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")
