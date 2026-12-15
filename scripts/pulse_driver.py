#!/usr/bin/env python3
"""Pulse routine driver — the decision authority for synthesis control
flow (2026-08-20, redesign spec §7 / sequencing step 1, phase 1).

WHY THIS EXISTS
================
The routine's failure class is not bad step logic — it's decisions
BETWEEN steps living in prose a model can skim. The changelog documents
the skipped-gate class three times (SCRUB dispatched on soft-only lint,
validators not re-run after FIXUP, gates read as advisory). This driver
moves every gate decision into code and — the structural kill — refuses
the commit preflight unless the state file shows every required gate
was actually consulted. A skimmed routine can no longer skip a gate,
because the skip is detected at the single choke point before commit.

Phase 1 (2026-08-20): gates, budgets, decision oracle, preflight.
Phase 2 (2026-12-02): the routine md's deterministic blocks (context
fetch, adjudication input prep, QC inputs) are files in
scripts/pulse_steps/ run by `start` and `step`, and every write to the
pulse-data branch is `publish` or `commit` here, pushed with git by
scripts/pulse_push.py. The md keeps the judgment steps and the order.

CONTRACT
========
Every command prints a final line `DECISION: <TOKEN>[ -- detail]` and
exits 0. The routine reads the literal token and does exactly what the
step's table says for it. All decisions and details are also recorded
in the state file, which `preflight` audits.

Commands:
  gate holiday          -> CONTINUE | SKIP_PULSE
  gate volume           -> CONTINUE (records pdf_count; the wait loop
                           lives in the md block, which runs first)
  gate draft_validate   -> CONTINUE | REROLL_DRAFT (max 2; writes
                           /tmp/draft_reroll_feedback.txt; exit-4
                           numeric-scope-drift items are written to
                           /tmp/edit_verify_items.txt for the EDIT pass)
  gate lint             -> DISPATCH_SCRUB | SKIP_SCRUB
  gate scrub_relint     -> REDISPATCH_SCRUB | CONTINUE (5.7.3 logic:
                           progress + max-2 budget)
  gate final_validate   -> DISPATCH_FIXUP (writes
                           /tmp/final_fixup_violations.json) | CONTINUE
                           (5.75 logic: new-hard delta vs the DRAFT
                           run, deterministic _LEANS restore)
  gate strip            -> CONTINUE (runs the strip, verifies no `## _`
                           headers remain)
  gate adversarial      -> CONTINUE | DISPATCH_REPAIR (max 2; items at
                           /tmp/adversarial_repair_items.json) |
                           DISPATCH_SOFT_REPAIR (one pass, only when
                           the hard budget is untouched) |
                           CONTINUE_WITH_RESIDUAL (budget spent, note
                           appended) | BLOCK (verdict unreadable);
                           --recheck after each repair round.
                           Severity is GATE-assigned from kind
                           (ADVERSARIAL_HARD_KIND_RE); the checker's
                           severity field is ignored.
  record <label> [detail]  free-form trail entry (agent dispatches etc.)
  preflight             -> PASS | BLOCK (the choke point before STEP 6)
  compose               -> PASS | BLOCK (builds the published file with
                           its frontmatter and gate seal; refuses unless
                           the last preflight passed and final.md is the
                           text it covered. The bridge recomputes the seal)
  start                 -> CONTINUE | BLOCK (STEP 2: fresh trail and
                           timestamp, then the context fetch)
  step <name>           runs scripts/pulse_steps/<name>.py, the routine's
                           mechanical steps (they were heredocs in the
                           routine's markdown until 2026-12-02)
  progress <step>       one line in the fire's step log (local, pushed
                           with the pulse)
  publish               -> PASS | BLOCK (STEP 6: pushes the composed pulse
                           and every artifact to pulse-data with git,
                           scripts/pulse_push.py; refuses a file compose
                           did not write)
  commit qc|skip|fail   -> PASS | BLOCK (every other write to pulse-data:
                           the QC review, the holiday marker, a failure
                           marker)
  status                -> dump state

State: {tmp}/driver_state.json. `--tmp DIR` overrides /tmp for tests.
"""
from __future__ import annotations

import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STEPS_DIR = REPO_ROOT / "scripts" / "pulse_steps"

def final_gate_hard_kinds() -> set[str]:
    """The hard-violation kinds STEP 5.75 gates on: the validator's own
    list. Until 2026-11-23 this file kept a second copy, which named
    "released-figure-mismatch" (a kind no validator emits) and left out
    "released-actual-missing", so a print the EDIT pass dropped from the
    recap triggered no repair."""
    try:
        from scripts.pulse_draft_validate import HARD_VIOLATION_KINDS
    except ImportError:  # run as scripts/pulse_driver.py
        from pulse_draft_validate import HARD_VIOLATION_KINDS
    return set(HARD_VIOLATION_KINDS)


def _seal():
    """scripts/pulse_seal.py, same import pattern as _omni()."""
    try:
        from scripts import pulse_seal as m
    except ImportError:  # run as scripts/pulse_driver.py
        import pulse_seal as m
    return m


def _sha(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha_bytes(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def _push_mod():
    """scripts/pulse_push.py, same import pattern as _omni()."""
    try:
        from scripts import pulse_push as m
    except ImportError:  # run as scripts/pulse_driver.py
        import pulse_push as m
    return m


def _omni():
    """scripts/omnipulse_body.py, importable both as a script sibling
    and from the repo root (tests)."""
    try:
        from scripts import omnipulse_body as m
    except ImportError:  # run as scripts/pulse_driver.py
        import omnipulse_body as m
    return m


def _repair():
    """scripts/omnipulse_repair.py, same import pattern as _omni()."""
    try:
        from scripts import omnipulse_repair as m
    except ImportError:  # run as scripts/pulse_driver.py
        import omnipulse_repair as m
    return m


MAX_DRAFT_REROLLS = 2
MAX_SCRUB_ITERS = 2
# Redesign sequencing step 3 (spec §6): repair rounds the adversarial
# gate may dispatch before shipping with a labeled residual note.
MAX_ADVERSARIAL_REPAIRS = 2

# Instrument tokens SCRUB may not add: cashtags and letter-led codes
# with a digit (GSP1MOMO, SPXW7700C). Plain acronyms are not instruments
# (a gloss like "(PCE)" is a legitimate SCRUB rewrite), and neither are
# fiscal-period codes (FY26, Q3, 1H27).
_CASHTAG_TOKEN_RE = re.compile(r"\$[A-Za-z][A-Za-z0-9.]{0,9}\b")
_CODE_TOKEN_RE = re.compile(r"\b[A-Z][A-Z0-9]*\d[A-Z0-9]*\b")
_PERIOD_CODE_RE = re.compile(r"^(?:FY|CY|Q|H|[12]H|COVID)\d{1,4}$")


def _instrument_tokens(text: str) -> set[str]:
    out = {t.upper().rstrip(".") for t in _CASHTAG_TOKEN_RE.findall(text)}
    out |= {t for t in _CODE_TOKEN_RE.findall(text)
            if len(t) >= 4 and not _PERIOD_CODE_RE.match(t)}
    return out


_BLOCK_SPLIT_RE = re.compile(r"(?m)^(?=#{1,3} )")


def revert_new_instruments(pre: str, post: str) -> tuple[str, list[str]]:
    """(post with every heading block that gained an instrument token put
    back to its pre-SCRUB block, the added tokens). The unit is a heading
    block (a ### theme, or a ## section without themes), which SCRUB does
    not merge or split, so nothing inside the block is lost or doubled.
    Blocks pair by heading line first, then by text similarity."""
    import difflib
    added = sorted(_instrument_tokens(post) - _instrument_tokens(pre))
    if not added:
        return post, []
    pre_blocks = _BLOCK_SPLIT_RE.split(pre)
    post_blocks = _BLOCK_SPLIT_RE.split(post)

    def heading(b: str) -> str:
        return b.split("\n", 1)[0].strip()

    by_heading = {heading(b): b for b in pre_blocks if b.startswith("#")}
    for i, b in enumerate(post_blocks):
        if not (_instrument_tokens(b) & set(added)):
            continue
        match = by_heading.get(heading(b))
        if match is None:
            match = max(pre_blocks, key=lambda p: difflib.SequenceMatcher(
                None, p, b, autojunk=False).ratio())
        post_blocks[i] = match
    return "".join(post_blocks), added

# Severity is assigned HERE, deterministically, from the finding's
# kind. It was the checker's field until 2026-08-28, and the checker
# used it to wave its own findings through: two misattributions came
# back marked "soft" and shipped (TS Lombard's numbers credited to
# Goldman), and the 8/27 verdict invented kinds the contract never
# defined ("figure-mismatch", "overstated-claim") with every one soft.
# The contract's hard set is unsupported-figure / misattribution /
# invented-call / fabricated-event; the patterns below match those
# plus the checker's observed synonyms for them. figure-mismatch maps
# hard because the contract's own unsupported-figure definition says
# "numbers the context states differently count too". Everything else
# is soft. The checker supplies kind/quote/why/fix only.
ADVERSARIAL_HARD_KIND_RE = re.compile(
    r"unsupported|misattribut|invented|fabricat|mismatch", re.I)

# Owner call 2026-08-28 (option B): a residual morning ships CLEAN and
# pages the owner instead of carrying a reader-facing accuracy note.
# Preflight verifies the residuals FILE exists whenever the gate
# decided CONTINUE_WITH_RESIDUAL — the page and the QC record replace
# the label as the ship-anyway condition.


class Driver:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        # the checkout whose `origin` the writes to pulse-data go through
        self.repo = REPO_ROOT
        self.state_path = tmp / "driver_state.json"
        self.state = self._load()

    # ------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {"gates": {}, "budgets": {}, "history": []}

    def _save(self):
        self.state_path.write_text(
            json.dumps(self.state, indent=1), encoding="utf-8")

    def _decide(self, gate: str, token: str, detail: str = "") -> str:
        now = datetime.datetime.utcnow().isoformat() + "Z"
        self.state["gates"][gate] = {
            "decision": token, "detail": detail[:400], "at": now,
        }
        self.state["history"].append(
            {"gate": gate, "decision": token, "at": now})
        self._save()
        line = f"DECISION: {token}"
        if detail:
            line += f" -- {detail[:200]}"
        print(line)
        return token

    def _run(self, args: list[str]) -> tuple[int, str]:
        """Run a repo script; return (exit_code, stdout+stderr)."""
        import os
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.run(
            [sys.executable, *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", cwd=str(REPO_ROOT),
            env=env,
        )
        out = (p.stdout or "") + (p.stderr or "")
        # surface the tool's own output for the routine log
        print(out.strip())
        return p.returncode, out

    # ------------------------------------------------------------------
    # The routine's mechanical steps (2026-12-02). They were Python
    # heredocs inside the routine's markdown, which the model had to cut
    # out before it could run them: by line number on 2026-11-30 (one came
    # out with an unclosed quote), with an extractor of its own on 12-01
    # (a syntax error on the first try). They are files in
    # scripts/pulse_steps/ now, and the routine runs them by name.
    # ------------------------------------------------------------------
    def step(self, name: str) -> tuple[int, str]:
        """Run scripts/pulse_steps/<name>.py; (exit code, its output)."""
        import os
        src = STEPS_DIR / f"{name}.py"
        if not re.fullmatch(r"[a-z_]+", name) or not src.is_file():
            known = ", ".join(sorted(p.stem for p in STEPS_DIR.glob("*.py")))
            print(f"unknown step: {name} (steps: {known})")
            return 2, ""
        run = src
        if self.tmp != Path("/tmp"):
            # The steps name their files under /tmp. A test's fire lives
            # somewhere else, so it runs a copy that names that place.
            run = self.tmp / f"_step_{name}.py"
            run.write_text(src.read_text(encoding="utf-8").replace(
                "/tmp/", self.tmp.as_posix() + "/"), encoding="utf-8")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1",
                   PULSE_REPO=str(self.repo),
                   PYTHONPATH=os.pathsep.join(
                       [str(REPO_ROOT), *filter(None, [os.environ.get("PYTHONPATH")])]))
        # Line by line as it runs: the volume wait can take 90 minutes, and
        # a step that printed nothing until it ended would look hung.
        p = subprocess.Popen([sys.executable, str(run)], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", cwd=str(REPO_ROOT), env=env)
        lines = []
        for line in p.stdout:
            lines.append(line)
            print(line, end="", flush=True)
        p.wait()
        out = "".join(lines).strip()
        self.state["history"].append({
            "step": name, "exit": p.returncode,
            "at": datetime.datetime.utcnow().isoformat() + "Z"})
        self._save()
        print(f"STEP {name}: " + ("ok" if p.returncode == 0 else f"FAILED (exit {p.returncode})"))
        return p.returncode, out

    def start(self) -> str:
        """STEP 2: a fresh trail and timestamp for this fire, then the
        context. A fetch that fails leaves a failure marker on the branch."""
        for stale in ("driver_state.json", "progress.json", "holiday_skip.txt"):
            (self.tmp / stale).unlink(missing_ok=True)
        self.state = {"gates": {}, "budgets": {}, "history": []}
        ts = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H-%M-%SZ")
        (self.tmp / "pulse_ts.txt").write_text(ts, encoding="utf-8")
        code, out = self.step("fetch_context")
        if code != 0:
            err = self.tmp / "fetch_error.txt"
            err.write_text(out, encoding="utf-8")
            last = (out.splitlines() or ["no output"])[-1]
            self.commit("fail", ["STEP 2 (fetch context)", last[:200], "--detail", str(err)])
            return self._decide("start", "BLOCK",
                                "the context could not be fetched -- STOP and report; "
                                "a failure marker was written")
        self.progress("STEP_2_DONE")
        return self._decide("start", "CONTINUE", f"pulse ts {ts}")

    # ------------------------------------------------------------------
    # omnipulse mode (spec 2026-09-26-omnipulse-body-in-production.md)
    # ------------------------------------------------------------------
    def omnipulse_mode(self) -> bool:
        """True on an omnipulse day AND a light day: both run with a
        locked body the routine did not write."""
        try:
            return (self.tmp / "pulse_mode.txt").read_text(
                encoding="utf-8").strip() in ("omnipulse", "light")
        except OSError:
            return False

    def _body_path(self) -> Path:
        return self.tmp / "omnipulse_body.md"

    def _headline_path(self) -> Path:
        return self.tmp / "omnipulse_headline.txt"

    def _splice_body(self, path: Path) -> bool:
        """Put the saved Omnipulse headline and body into `path`. The
        body is the Omnipulse editor's; DRAFT and EDIT may not change
        it, so it is re-applied after each of them."""
        try:
            body = self._body_path().read_text(encoding="utf-8")
            head = self._headline_path().read_text(encoding="utf-8").strip()
            path.write_text(_omni().splice(path.read_text(encoding="utf-8"),
                                           head, body), encoding="utf-8")
            return True
        except (OSError, ValueError) as e:
            print(f"omnipulse splice into {path.name} failed: {e}")
            return False

    def _repair_body(self, fn, findings=None) -> list[str]:
        """Apply an omnipulse_repair function to the saved body, keep the
        result as the saved body (every later splice and the preflight
        restore use it) and return its notes. The pilot branch keeps the
        editor's original."""
        try:
            body = self._body_path().read_text(encoding="utf-8")
        except OSError:
            return []
        new, notes = fn(body, findings) if findings is not None else fn(body)
        if notes and new != body:
            self._body_path().write_text(new, encoding="utf-8")
        return notes

    def _body_markers(self) -> list[str]:
        """Strings that must survive in final.md: the body's `###`
        headings, or, for a light body with none, its note text."""
        try:
            body = self._body_path().read_text(encoding="utf-8")
        except OSError:
            return []
        heads = re.findall(r"(?m)^### .+$", body)
        if heads:
            return heads
        paras = [p.strip() for p in re.split(r"\n\s*\n", body)
                 if p.strip() and not p.strip().startswith("#")]
        return paras[:1]

    # ------------------------------------------------------------------
    # gates
    # ------------------------------------------------------------------
    def gate_omnipulse(self, date: str | None = None,
                       src_dir: str | None = None,
                       sha: str | None = None) -> str:
        """STEP 2.4 — use today's Omnipulse as the pulse body, or run the
        classic pulse. Writes pulse_mode.txt either way; every later
        omnipulse branch reads it."""
        import os
        o = _omni()
        mode_file = self.tmp / "pulse_mode.txt"
        # OMNIPULSE_BODY=off forces the classic pulse for one process
        # (smokes, a test fire) without touching the committed switch.
        if not o.ENABLED or os.environ.get("OMNIPULSE_BODY", "").lower() == "off":
            mode_file.write_text("classic", encoding="utf-8")
            (self.tmp / "light_reason.txt").unlink(missing_ok=True)
            return self._decide("omnipulse", "CLASSIC", "switch off")
        # No new bank research since the last pulse (the bridge marks the
        # context no_new_research). Evidence no edition has used may still be
        # on offer, and then the Omnipulse is written from it (2026-12-15).
        # Otherwise the light pulse, never a classic body written from the
        # previous days' notes (owner, 2026-10-08).
        try:
            _ctx = json.loads((self.tmp / "ctx.json").read_text(encoding="utf-8"))
        except Exception:
            _ctx = {}
        no_new = bool(_ctx.get("no_new_research"))

        def light_no_research() -> str:
            # Keeps the "no new bank research" prefix: the Omnipulse streak
            # treats either morning as neutral.
            feed_down = bool(_ctx.get("research_feed_down"))
            reason = ("no new bank research: the research feed is down" if feed_down
                      else "no new bank research since the last pulse")
            note = o.FEED_DOWN_NOTE if feed_down else o.NO_RESEARCH_NOTE
            self._body_path().write_text(o.light_body(note), encoding="utf-8")
            self._headline_path().write_text("", encoding="utf-8")
            (self.tmp / "light_reason.txt").write_text(reason, encoding="utf-8")
            mode_file.write_text("light", encoding="utf-8")
            return self._decide("omnipulse", "LIGHT", reason)
        if no_new:
            from scripts.pilot_config import ROLLING_PACK
            if not ROLLING_PACK:
                return light_no_research()
        if date is None:
            from zoneinfo import ZoneInfo
            date = datetime.datetime.now(
                ZoneInfo("America/New_York")).date().isoformat()
        code, out = self._run([
            "scripts/omnipulse_body.py", "fetch", "--date", date,
            "--body", str(self._body_path()),
            "--headline", str(self._headline_path()),
            *(["--from", src_dir] if src_dir else []),
            *(["--sha", sha] if sha else []),
        ])
        if code == 0:
            # STITCH (cashtag scrub, ETF normalization) runs on the draft
            # before EDIT, and the lint gate re-splices this saved body
            # after EDIT; stitch it once here so the re-splice keeps it.
            body = str(self._body_path())
            self._run(["scripts/pulse_stitch.py", body, body])
            mode_file.write_text("omnipulse", encoding="utf-8")
            (self.tmp / "light_reason.txt").unlink(missing_ok=True)
            return self._decide("omnipulse", "OMNIPULSE", out.strip()[-300:])
        if no_new:
            return light_no_research()
        if code == o.EXIT_LIGHT:
            # Miss day under MISS_DAY="light": the note is the locked
            # body and every omnipulse-day branch applies. The reason is
            # kept for STEP 6's frontmatter and the bridge's ops page.
            # _run returns stdout plus stderr, and fetch prints its retry
            # errors to stderr, which trails stdout in the combined output,
            # so pick the decision line by its prefix instead of taking
            # the last line.
            lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            line = next((ln for ln in reversed(lines)
                         if ln.startswith("omnipulse: none for")),
                        lines[-1] if lines else "miss day")
            m = re.search(r"\((.*)\) -> light pulse$", line)
            reason = (m.group(1) if m else line)[:300]
            (self.tmp / "light_reason.txt").write_text(reason, encoding="utf-8")
            mode_file.write_text("light", encoding="utf-8")
            return self._decide("omnipulse", "LIGHT", reason)
        mode_file.write_text("classic", encoding="utf-8")
        (self.tmp / "light_reason.txt").unlink(missing_ok=True)
        return self._decide("omnipulse", "CLASSIC",
                            out.strip()[-300:] or f"exit {code}")

    def gate_holiday(self) -> str:
        skip = self.tmp / "holiday_skip.txt"
        if skip.exists():
            return self._decide(
                "holiday", "SKIP_PULSE",
                f"US market holiday: {skip.read_text()[:60].strip()}")
        return self._decide("holiday", "CONTINUE")

    def gate_volume(self) -> str:
        try:
            ctx = json.loads((self.tmp / "ctx.json").read_text(
                encoding="utf-8"))
            count = ctx.get("pdf_count") or 0
        except Exception as e:
            return self._decide("volume", "CONTINUE",
                                f"ctx unreadable ({e}) - proceeding")
        # Anchor-fidelity aggregate, one line a human reads every day
        # (2026-08-28). Step 2's checker is warn-only and its stats
        # lived in per-PDF analysis_json where nobody looked -- a
        # warn-only metric nobody sees is how drift goes invisible,
        # which is the lesson the spot-audit exists for. The bridge
        # stamps the aggregate into the context dump; the driver puts
        # it in the state file, which is committed and QC-read daily.
        detail = f"pdf_count={count}"
        anc = ctx.get("anchor_stats") or {}
        if anc.get("total"):
            detail += (f"; anchors {anc.get('matched', 0)}/"
                       f"{anc.get('matched', 0) + anc.get('missed', 0)}"
                       f" matched, {anc.get('empty', 0)} empty, "
                       f"{anc.get('too_short', 0)} too_short "
                       f"(rate={anc.get('match_rate')})")
        return self._decide("volume", "CONTINUE", detail)

    def gate_draft_validate(self) -> str:
        """STEP 4.5 — runs the validator itself, applies the literal
        exit-code decision table, tracks the re-roll budget."""
        out_json = self.tmp / "draft_validation.json"
        omni = self.omnipulse_mode()
        if omni:
            self._splice_body(self.tmp / "draft.md")
        code, _ = self._run([
            "scripts/pulse_draft_validate.py",
            str(self.tmp / "draft.md"), str(self.tmp / "ctx.json"),
            str(out_json), *(["--omnipulse"] if omni else []),
        ])
        rerolls = self.state["budgets"].get("draft_rerolls", 0)
        if code == 3:
            if rerolls >= MAX_DRAFT_REROLLS:
                return self._decide(
                    "draft_validate", "CONTINUE",
                    f"hard residuals after {rerolls} re-rolls -- "
                    f"shipping with residuals recorded (budget spent)")
            self.state["budgets"]["draft_rerolls"] = rerolls + 1
            self._save()
            self._write_reroll_feedback(out_json)
            return self._decide(
                "draft_validate", "REROLL_DRAFT",
                f"hard violations; re-roll {rerolls + 1}/"
                f"{MAX_DRAFT_REROLLS}; feedback at "
                f"{self.tmp / 'draft_reroll_feedback.txt'}")
        if code == 4:
            self._write_edit_verify_items(out_json)
            return self._decide("draft_validate", "CONTINUE",
                                "soft violations only (advisory)")
        if code == 0:
            return self._decide("draft_validate", "CONTINUE", "clean")
        return self._decide("draft_validate", "CONTINUE",
                            f"validator error (exit {code}) -- "
                            f"proceeding, no violations recorded")

    def _write_reroll_feedback(self, out_json: Path):
        try:
            v = json.loads(out_json.read_text(encoding="utf-8"))
            viols = v if isinstance(v, list) else v.get("violations", [])
        except Exception:
            viols = []
        lines = [
            "STRUCTURAL-VIOLATIONS -- your previous DRAFT failed "
            "validation. Each violation describes what you need to "
            "change:", "",
        ]
        for x in viols:
            if x.get("severity") == "hard":
                lines.append(
                    f"- [{x.get('kind')}] {x.get('message', '')[:400]}")
        lines += ["", "Re-roll the DRAFT addressing these violations."]
        (self.tmp / "draft_reroll_feedback.txt").write_text(
            "\n".join(lines), encoding="utf-8")

    def _write_edit_verify_items(self, out_json: Path):
        """Exit-4 carry: numeric-scope-drift items go to the EDIT pass
        as verify-this items (the 2026-07-07 +119% rule: adjudicate
        against the FULL source sentence, never a snippet)."""
        try:
            v = json.loads(out_json.read_text(encoding="utf-8"))
            viols = v if isinstance(v, list) else v.get("violations", [])
        except Exception:
            viols = []
        items = [x for x in viols
                 if x.get("kind") == "numeric-scope-drift"]
        if not items:
            return
        lines = ["VERIFY-THESE-FIGURES (from DRAFT validation):"]
        for x in items:
            lines.append(
                f"- Confirm {x.get('figure', '?')} is scoped the way "
                f"the source scopes it (source subject: "
                f"{x.get('source_subject', '?')}). If the source "
                f"really attached it broadly, leave it; if the draft "
                f"widened a narrow stat, re-scope or drop.")
        (self.tmp / "edit_verify_items.txt").write_text(
            "\n".join(lines), encoding="utf-8")

    def gate_lint(self) -> str:
        """STEP 5.5/5.7.1 — run lint, read the decision sidecar (the
        SINGLE authority on hard vs soft), emit the dispatch token."""
        out_json = self.tmp / "lint_report.json"
        # EDIT ran just before this gate: undo anything it did to the
        # Omnipulse body. Dashes, semicolons and "Bank says" openers in
        # the body are fixed in code first (owner option C, 2026-10-06:
        # "Goldman says" shipped in the 10/5 body because SCRUB is not
        # sent into the locked body).
        if self.omnipulse_mode():
            fixes = self._repair_body(_repair().fix_voice)
            if fixes:
                self.record("omnipulse_body_voice", "; ".join(fixes))
            self._splice_body(self.tmp / "final.md")
        self._run([
            "scripts/pulse_lint.py", str(self.tmp / "final.md"),
            str(out_json), str(self.tmp / "ctx.json"),
        ])
        decision = self._read_lint_decision(out_json)
        self.state.setdefault("lint", {})["last_hard"] = decision.get(
            "hard_issue_count", 0)
        self._save()
        if decision.get("scrub_recommended"):
            return self._decide(
                "lint", "DISPATCH_SCRUB",
                f"{decision.get('hard_issue_count')} hard issue(s)")
        return self._decide("lint", "SKIP_SCRUB",
                            decision.get("reason", "no hard issues"))

    def _read_lint_decision(self, out_json: Path) -> dict:
        try:
            return json.loads(
                Path(str(out_json) + ".decision").read_text(
                    encoding="utf-8"))
        except Exception:
            return {"scrub_recommended": False,
                    "reason": "sidecar missing -- treating as clean",
                    "hard_issue_count": 0}

    def _revert_scrub_instruments(self) -> list[str]:
        """Undo any paragraph where SCRUB added an instrument. SCRUB is a
        voice pass; on 2026-09-28 it swapped a theme's `$VIXY` hedge for
        "puts on Goldman's own momentum index (GSP1MOMO)", a ticker in no
        source, and it shipped. Each such paragraph goes back to its
        pre-SCRUB text. Returns the tokens that triggered a revert."""
        try:
            pre = (self.tmp / "pre_scrub_final.md").read_text(encoding="utf-8")
            post = (self.tmp / "final.md").read_text(encoding="utf-8")
        except OSError:
            return []
        fixed, added = revert_new_instruments(pre, post)
        if added:
            (self.tmp / "final.md").write_text(fixed, encoding="utf-8")
            print(f"RESTORED: SCRUB added {added[:6]}; reverted to pre-SCRUB text")
            self.state["history"].append(
                {"record": "scrub_instrument_revert", "tokens": added[:20]})
            self._save()
        return added

    def gate_scrub_relint(self) -> str:
        """STEP 5.7.3 — re-lint after a SCRUB pass; progress + budget."""
        self._revert_scrub_instruments()
        prev_hard = self.state.get("lint", {}).get("last_hard", 0)
        out_json = self.tmp / "lint_report.json"
        self._run([
            "scripts/pulse_lint.py", str(self.tmp / "final.md"),
            str(out_json), str(self.tmp / "ctx.json"),
        ])
        decision = self._read_lint_decision(out_json)
        hard = decision.get("hard_issue_count", 0)
        self.state.setdefault("lint", {})["last_hard"] = hard
        iters = self.state["budgets"].get("scrub_iters", 1)
        self._save()
        if hard == 0:
            return self._decide("scrub_relint", "CONTINUE",
                                "0 hard issues after SCRUB")
        if iters >= MAX_SCRUB_ITERS:
            return self._decide(
                "scrub_relint", "CONTINUE",
                f"{hard} residual hard issue(s) after "
                f"{iters} SCRUB passes -- shipping with residual "
                f"lint report (budget spent)")
        if hard < prev_hard:
            self.state["budgets"]["scrub_iters"] = iters + 1
            self._save()
            return self._decide(
                "scrub_relint", "REDISPATCH_SCRUB",
                f"progress ({prev_hard} -> {hard}); pass "
                f"{iters + 1}/{MAX_SCRUB_ITERS}")
        return self._decide(
            "scrub_relint", "CONTINUE",
            f"WARNING: SCRUB did not reduce hard issues "
            f"({prev_hard} -> {hard}) -- proceeding")

    def gate_final_validate(self, recheck: bool = False) -> str:
        """STEP 5.75 — re-validate the FINAL doc, compute the new-hard
        delta vs the DRAFT run, deterministically restore a deleted
        ## _LEANS block, and emit FIXUP dispatch when needed."""
        out_json = self.tmp / "final_validation.json"
        self._run([
            "scripts/pulse_draft_validate.py",
            str(self.tmp / "final.md"), str(self.tmp / "ctx.json"),
            str(out_json),
            *(["--omnipulse"] if self.omnipulse_mode() else []),
        ])
        final_v = self._viols(out_json)
        draft_v = self._viols(self.tmp / "draft_validation.json")
        draft_kinds = {x.get("kind") for x in draft_v}
        hard_kinds = final_gate_hard_kinds()
        new_hard = [
            x for x in final_v
            if x.get("kind") in hard_kinds
            and x.get("kind") not in draft_kinds
        ]
        # Deterministic repair: ## _LEANS deleted by EDIT/SCRUB is
        # restored verbatim from the DRAFT — an empty trade board is a
        # silent product failure and needs no LLM to fix.
        if any(x.get("kind") == "leans-block-missing" for x in new_hard):
            if self._restore_leans():
                new_hard = [x for x in new_hard
                            if x.get("kind") != "leans-block-missing"]
        (self.tmp / "final_new_hard.json").write_text(
            json.dumps(new_hard, indent=1), encoding="utf-8")
        gate_name = "final_validate_recheck" if recheck else "final_validate"
        if not new_hard:
            return self._decide(gate_name, "CONTINUE",
                                "no EDIT/SCRUB-introduced hard violations")
        if recheck:
            return self._decide(
                gate_name, "CONTINUE",
                f"WARNING: {len(new_hard)} residual(s) after FIXUP -- "
                f"shipping; residuals in final_validation.json for QC")
        (self.tmp / "final_fixup_violations.json").write_text(
            json.dumps(new_hard, indent=1), encoding="utf-8")
        return self._decide(
            "final_validate", "DISPATCH_FIXUP",
            f"{len(new_hard)} EDIT/SCRUB-introduced hard violation(s); "
            f"violations at {self.tmp / 'final_fixup_violations.json'}; "
            f"after FIXUP run: gate final_validate --recheck")

    def _viols(self, path: Path) -> list[dict]:
        try:
            v = json.loads(path.read_text(encoding="utf-8"))
            return v if isinstance(v, list) else v.get("violations", [])
        except Exception:
            return []

    def _restore_leans(self) -> bool:
        try:
            draft = (self.tmp / "draft.md").read_text(encoding="utf-8")
        except Exception:
            return False
        m = re.search(r"^## _LEANS\n.*?(?=^## |\Z)", draft, re.M | re.S)
        if not m:
            return False
        with open(self.tmp / "final.md", "a", encoding="utf-8") as f:
            f.write("\n\n" + m.group(0).rstrip() + "\n")
        print("RESTORED: ## _LEANS spliced back from draft.md")
        return True

    def gate_strip(self) -> str:
        """STEP 5.8 — strip internal-notes sections, then verify."""
        self._run([
            "scripts/pulse_strip_internal_notes.py",
            str(self.tmp / "final.md"),
        ])
        md = (self.tmp / "final.md").read_text(encoding="utf-8")
        # ## _LEANS is NOT a leak: intentionally preserved through the
        # strip (TRADE BOARD structural source); the bridge removes it
        # at post time. Everything else `## _` is internal notes.
        leaked = [h for h in re.findall(r"^## _\S+", md, re.M)
                  if "_LEANS" not in h]
        if leaked:
            return self._decide(
                "strip", "CONTINUE",
                f"WARNING: internal header(s) survived strip: "
                f"{leaked[:3]} -- investigate before commit")
        return self._decide("strip", "CONTINUE", "no internal headers")

    def gate_adversarial(self, recheck: bool = False) -> str:
        """STEP 5.85 — the blocking pre-commit adversarial check
        (redesign sequencing step 3, spec §6, scoped to the CURRENT
        pipeline: final.md vs the day's research context, no
        briefs/cards/ledger yet).

        The routine dispatches a FRESH sub-agent (no drafting history)
        with ADVERSARIAL_SYSTEM/USER; the agent writes
        {tmp}/adversarial_verdict.json:

            {"findings": [{"severity": "hard"|"soft", "kind": str,
                           "quote": str, "why": str, "fix": str}]}

        This gate is the deterministic half: parse the verdict, demote
        hard findings whose `quote` does not actually appear in
        final.md (a checker hallucinating a sentence must not burn a
        repair round), and decide:

          BLOCK                  verdict missing/unreadable — an
                                 erroring gate is a failed gate
                                 (STANDING RULE 3); re-dispatch the
                                 checker, then re-run this gate
          CONTINUE               no hard findings (softs recorded)
          DISPATCH_REPAIR        hard findings, repair budget left —
                                 items at adversarial_repair_items.json
          CONTINUE_WITH_RESIDUAL budget spent, hard findings remain —
                                 the driver has appended the labeled
                                 residual note (spec's ship-anyway)
        """
        gate_name = "adversarial_recheck" if recheck else "adversarial"
        vpath = self.tmp / "adversarial_verdict.json"
        try:
            raw = json.loads(vpath.read_text(encoding="utf-8"))
            findings = raw["findings"]
            assert isinstance(findings, list)
        except Exception as e:
            return self._decide(
                gate_name, "BLOCK",
                f"adversarial verdict missing or unreadable at {vpath} "
                f"({type(e).__name__}) -- dispatch the checker agent, "
                f"then re-run this gate. An unreadable verdict is a "
                f"FAILED gate, never a pass.")

        try:
            final_md = (self.tmp / "final.md").read_text(encoding="utf-8")
        except Exception:
            return self._decide(gate_name, "BLOCK",
                                "final.md missing -- nothing to check")

        def _norm(s: str) -> str:
            return re.sub(r"\s+", " ", s or "").strip().lower()

        doc = _norm(final_md)
        # Omnipulse mode: the body was checked against the source PDFs by
        # the pilot's citation verifier; this gate covers RECAP and WHAT
        # TO WATCH. Findings quoting the body are recorded, not acted on.
        body_norm = ""
        if self.omnipulse_mode():
            m = re.search(r"(?ms)^## (?:\d+\. )?INSIGHTS & ALPHA.*?(?=^## |\Z)",
                          final_md)
            body_norm = _norm(m.group(0)) if m else ""
        out_of_scope = []
        hard, soft, demoted = [], [], 0
        for f in findings:
            if not isinstance(f, dict):
                continue
            q = _norm(f.get("quote") or "")
            if body_norm and q and q in body_norm:
                out_of_scope.append(f)
                continue
            # Severity is GATE-ASSIGNED from the kind — the checker's
            # own severity field, if present, is ignored (2026-08-28:
            # it marked misattributions soft and they shipped).
            is_hard = bool(ADVERSARIAL_HARD_KIND_RE.search(
                str(f.get("kind") or "")))
            f = {**f, "severity": "hard" if is_hard else "soft"}
            if is_hard:
                # Quote-grounding: a hard finding must point at text
                # that exists. Whitespace-normalized substring, same
                # spirit as the extraction anchor check.
                if _norm(f.get("quote") or "") and \
                        _norm(f.get("quote") or "") in doc:
                    hard.append(f)
                else:
                    demoted += 1
                    soft.append({**f, "severity": "soft",
                                 "demoted": "quote not found in final.md"})
            else:
                soft.append(f)

        if out_of_scope:
            # Fabricated or invented claims in the body are cut, at most
            # two a day; every other body finding stays recorded only
            # (owner option C, 2026-10-06: the 9/29 body shipped a diesel
            # export ban the research never reported).
            budgets = self.state.setdefault("budgets", {})
            left = _repair().MAX_CUTS - budgets.get("omnipulse_body_cuts", 0)
            cut = (self._repair_body(lambda b, f: _repair().cut_findings(b, f, left),
                                     out_of_scope) if left > 0 else [])
            if cut:
                budgets["omnipulse_body_cuts"] = budgets.get("omnipulse_body_cuts", 0) + len(cut)
                self._save()
                self._splice_body(self.tmp / "final.md")
                self.record("omnipulse_body_cut", " | ".join(cut))
                out_of_scope = [{**f, "cut": any(_repair()._norm(f.get("quote") or "")[:60]
                                                 in _repair()._norm(c) for c in cut)}
                                for f in out_of_scope]
            (self.tmp / "adversarial_omnipulse_body.json").write_text(
                json.dumps(out_of_scope, indent=1), encoding="utf-8")
        budgets = self.state.setdefault("budgets", {})
        repairs = budgets.get("adversarial_repairs", 0)
        soft_repairs = budgets.get("adversarial_soft_repairs", 0)
        detail_soft = (f", {len(soft)} soft" if soft else "")
        if demoted:
            detail_soft += f", {demoted} demoted (quote unfound)"

        if not hard:
            # THE SOFT RULE (owner call 2026-08-28, replacing ad-hoc
            # model judgment — 8/27 applied all four softs, 8/28
            # applied none): softs are APPLIED via one repair pass when
            # the hard-repair budget is untouched, and recorded only
            # otherwise. One soft pass ever; a second clean verdict
            # with softs records them.
            # Demoted findings never fuel the soft pass: their quote
            # is not in the document, so a repair agent has nothing to
            # act on -- they are checker errors, recorded for QC only.
            _actionable = [x for x in soft if "demoted" not in x]
            if _actionable and repairs == 0 and soft_repairs == 0:
                budgets["adversarial_soft_repairs"] = 1
                self._save()
                (self.tmp / "adversarial_soft_items.json").write_text(
                    json.dumps(_actionable, indent=1), encoding="utf-8")
                return self._decide(
                    gate_name, "DISPATCH_SOFT_REPAIR",
                    f"0 hard, {len(_actionable)} soft finding(s) and the "
                    f"repair budget is untouched -- apply them: ONE "
                    f"repair pass (SCRUB contract) with items at "
                    f"adversarial_soft_items.json, re-dispatch the "
                    f"checker fresh, then run: gate adversarial "
                    f"--recheck")
            _tail = (" (recorded; soft pass already spent)" if soft
                     and soft_repairs else " (recorded)" if soft else "")
            return self._decide(
                gate_name, "CONTINUE",
                f"0 hard findings{detail_soft}{_tail}")
        if repairs >= MAX_ADVERSARIAL_REPAIRS:
            # OWNER CALL 2026-08-28 (option B): the pulse ships CLEAN.
            # No reader-facing note -- the residuals file is committed
            # for QC and the bridge PAGES THE OWNER at post time via
            # the ops-alert channel. The alternative (a visible
            # accuracy label) was considered and declined.
            (self.tmp / "adversarial_residuals.json").write_text(
                json.dumps(hard, indent=1), encoding="utf-8")
            return self._decide(
                gate_name, "CONTINUE_WITH_RESIDUAL",
                f"{len(hard)} hard finding(s) after {repairs} repair "
                f"pass(es) -- shipping CLEAN (owner call B); residuals "
                f"at adversarial_residuals.json; the bridge pages the "
                f"owner at post time")
        budgets["adversarial_repairs"] = repairs + 1
        self._save()
        (self.tmp / "adversarial_repair_items.json").write_text(
            json.dumps(hard, indent=1), encoding="utf-8")
        return self._decide(
            gate_name, "DISPATCH_REPAIR",
            f"{len(hard)} hard finding(s){detail_soft}; repair "
            f"{repairs + 1}/{MAX_ADVERSARIAL_REPAIRS}; items at "
            f"adversarial_repair_items.json; after the repair agent, "
            f"RE-DISPATCH the checker fresh, then run: "
            f"gate adversarial --recheck")

    # ------------------------------------------------------------------
    def record(self, label: str, detail: str = ""):
        now = datetime.datetime.utcnow().isoformat() + "Z"
        self.state["history"].append(
            {"record": label, "detail": detail[:300], "at": now})
        self._save()
        print(f"RECORDED: {label}")

    # ------------------------------------------------------------------
    def preflight(self) -> str:
        """The choke point before STEP 6. Refuses unless every required
        gate was consulted and the artifact is sane. This is what makes
        a skipped gate DETECTABLE instead of silent."""
        problems: list[str] = []
        gates = self.state.get("gates", {})
        required = ["holiday", "volume", "omnipulse", "draft_validate",
                    "lint", "final_validate", "strip", "adversarial"]
        for g in required:
            if g not in gates:
                problems.append(f"gate never consulted: {g}")
        # The adversarial loop must have CONCLUDED, not just started: a
        # last decision of DISPATCH_REPAIR means the repair/recheck
        # cycle was abandoned mid-flight, and BLOCK means the verdict
        # was never readable. Both are unfinished gates, not passes.
        _adv_last = (gates.get("adversarial_recheck")
                     or gates.get("adversarial") or {}).get("decision")
        if _adv_last in ("DISPATCH_REPAIR", "DISPATCH_SOFT_REPAIR",
                         "BLOCK"):
            problems.append(
                f"adversarial gate unfinished (last decision "
                f"{_adv_last}) -- run the dispatched step, then "
                f"gate adversarial --recheck")
        if _adv_last == "CONTINUE_WITH_RESIDUAL":
            if not (self.tmp / "adversarial_residuals.json").exists():
                problems.append(
                    "adversarial gate shipped with residuals but "
                    "adversarial_residuals.json is missing -- the "
                    "owner page and the QC record depend on it; "
                    "re-run gate adversarial --recheck")
        if gates.get("holiday", {}).get("decision") == "SKIP_PULSE":
            problems.append("holiday gate said SKIP_PULSE -- there is "
                            "nothing to commit today")
        # If lint dispatched SCRUB, the re-lint gate must have run.
        if (gates.get("lint", {}).get("decision") == "DISPATCH_SCRUB"
                and "scrub_relint" not in gates):
            problems.append("lint dispatched SCRUB but scrub_relint "
                            "gate never ran (5.7.3 skipped)")
        # If 5.75 dispatched FIXUP, the recheck must have run.
        if (gates.get("final_validate", {}).get("decision")
                == "DISPATCH_FIXUP"
                and "final_validate_recheck" not in gates):
            problems.append("final_validate dispatched FIXUP but the "
                            "recheck never ran (5.75 re-validation "
                            "skipped)")
        # Artifact sanity.
        final = self.tmp / "final.md"
        if not final.exists():
            problems.append("final.md missing")
        else:
            md = final.read_text(encoding="utf-8")
            if len(md) < 2000:
                problems.append(f"final.md suspiciously small "
                                f"({len(md)} chars)")
            leaked = [h for h in re.findall(r"^## _\S+", md, re.M)
                      if "_LEANS" not in h]
            if leaked:
                problems.append(f"internal header(s) in final.md "
                                f"(strip failed or ran before a later "
                                f"mutation): {leaked[:3]}")
        if not (self.tmp / "draft.md").exists():
            problems.append("draft.md missing (forensics artifact "
                            "required for commit)")
        if self.omnipulse_mode() and final.exists():
            heads = self._body_markers()
            lost = [h for h in heads
                    if h not in final.read_text(encoding="utf-8")]
            if heads and lost:
                # A late pass (SCRUB, FIXUP) broke a theme. Restore the
                # saved body rather than block: a blocked preflight means
                # no pulse at all. SCRUB's wording fixes to the body are
                # lost; lint findings stay recorded for QC.
                self._splice_body(final)
                self.record("omnipulse_body_restored",
                            f"missing before restore: {lost[:3]}")
                lost = [h for h in heads
                        if h not in final.read_text(encoding="utf-8")]
            if not heads or lost:
                problems.append(f"omnipulse body incomplete in final.md "
                                f"(missing: {lost[:3] or 'saved body'})")
        if problems:
            for p in problems:
                print(f"  BLOCK: {p}")
            return self._decide(
                "preflight", "BLOCK",
                f"{len(problems)} problem(s) -- fix and re-run "
                f"preflight; do NOT commit")
        token = self._decide("preflight", "PASS",
                             "all gates consulted, artifact sane -- "
                             "proceed to STEP 6: compose, then push")
        # What this pass covers: compose refuses a final.md that is not
        # this text.
        self.state["gates"]["preflight"]["final_sha256"] = _sha(
            final.read_text(encoding="utf-8"))
        self._save()
        return token

    # ------------------------------------------------------------------
    def compose(self) -> str:
        """STEP 6: build the published file in code and seal it.

        Until 2026-11-23 the routine's model assembled the frontmatter
        and the file by hand, from a heredoc it could not run (its GitHub
        write is refused in the routine's environment). Nothing tied the
        file it pushed to the text the gates had passed. This refuses
        unless the last preflight was a PASS and final.md is still the
        text that pass covered, then writes final_with_frontmatter.md
        with a seal the bridge recomputes (scripts/pulse_seal.py)."""
        import os
        out = self.tmp / "final_with_frontmatter.md"
        out.unlink(missing_ok=True)
        pf = self.state.get("gates", {}).get("preflight") or {}
        if pf.get("decision") != "PASS":
            return self._decide(
                "compose", "BLOCK",
                f"the last preflight is {pf.get('decision') or 'missing'}, "
                f"not PASS -- run preflight and fix what it names")
        try:
            final_md = (self.tmp / "final.md").read_text(encoding="utf-8")
            ctx = json.loads((self.tmp / "ctx.json").read_text(encoding="utf-8"))
        except Exception as e:
            return self._decide("compose", "BLOCK",
                                f"cannot read final.md or ctx.json: {e}")
        if _sha(final_md) != pf.get("final_sha256"):
            return self._decide(
                "compose", "BLOCK",
                "final.md changed after the preflight PASS -- re-run the "
                "gates the change needs (final_validate, strip, "
                "adversarial --recheck), then preflight")
        fm = ["---",
              f"pdf_count: {ctx.get('pdf_count', 0)}",
              # Estimates at ~4 chars a token, from the context the fire
              # read and the text it wrote.
              f"input_tokens: {max(1, (self.tmp / 'ctx.json').stat().st_size // 4)}",
              f"output_tokens: {max(1, len(final_md) // 4)}",
              f"dumped_at_utc: {ctx.get('dumped_at_utc', '')}"]
        # The bridge pages the owner on this line (owner call 2026-08-28).
        res = self.tmp / "adversarial_residuals.json"
        if res.exists():
            try:
                n_res = len(json.loads(res.read_text(encoding="utf-8")))
            except Exception:
                n_res = -1
            fm.append(f"adversarial_residuals: {n_res}")

        def _file(name: str) -> str:
            try:
                return (self.tmp / name).read_text(encoding="utf-8").strip()
            except OSError:
                return ""

        mode = _file("pulse_mode.txt") or "classic"
        fm.append(f"body_source: {mode}")
        if mode == "light":
            why = _file("light_reason.txt").replace("\n", " ")[:200]
            if why:
                fm.append(f"light_reason: {why}")
        # A test fire names its channel here and the bridge posts only
        # there. No line means every configured channel.
        target = (os.environ.get("TARGET_CHANNELS") or "").strip() or _file("target_channels.txt")
        if target:
            fm.append(f"target_channels: {target}")
        fm.append("---")
        text = _seal().stamp("\n".join(fm) + "\n\n" + final_md)
        out.write_bytes(text.encode("utf-8"))
        token = self._decide(
            "compose", "PASS",
            f"{out} written, seal {_seal().read_seal(text)}, "
            f"target {target or 'all configured channels'}")
        # What publish may send: this file, byte for byte.
        self.state["gates"]["compose"]["file_sha256"] = _sha_bytes(out.read_bytes())
        self._save()
        return token

    # ------------------------------------------------------------------
    # Writes to the pulse-data branch (2026-12-02). Every one goes through
    # scripts/pulse_push.py: git, in code, the source file's own bytes.
    # ------------------------------------------------------------------
    def _ts(self) -> str:
        return (self.tmp / "pulse_ts.txt").read_text(encoding="utf-8").strip()

    def _push(self, files: dict, message: str) -> dict:
        return _push_mod().push(files, message, repo=self.repo)

    def _progress_file(self) -> dict:
        """The step log, when the fire wrote one, as a pushable file."""
        try:
            p = self.tmp / "progress.json"
            if p.stat().st_size:
                return {f"pulse-output/progress/{self._ts()}.json": p.read_bytes()}
        except OSError:
            pass
        return {}

    def progress(self, step: str, detail: str = "") -> None:
        """One line in the fire's step log, kept in {tmp}/progress.json and
        pushed with the pulse. Until 2026-12-02 every step PUT its event to
        api.github.com, which the environment refuses: the log reached the
        branch on 9 of 60 pulses."""
        p = self.tmp / "progress.json"
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            doc = {"events": []}
        try:
            doc["ts"] = self._ts()
        except OSError:
            pass
        doc.setdefault("events", []).append({
            "step": step, "detail": detail[:300],
            "time": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")})
        p.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        print(f"progress: {step}")

    def publish(self) -> str:
        """STEP 6: push the composed pulse and every artifact of the fire.

        Refuses unless compose passed and final_with_frontmatter.md is
        still the file compose wrote, with a seal that matches. On a
        failed push it says so and names nothing else to try: the worker's
        backup pulse covers a day the routine did not publish."""
        done = self.state.get("published") or {}
        if done.get("sha"):
            # The bridge moves the pulse out of pending/ once it has posted
            # it. Pushing the file there a second time has nothing to add.
            return self._decide("publish", "PASS",
                                f"already published in commit {done['sha'][:12]}")
        comp = self.state.get("gates", {}).get("compose") or {}
        if comp.get("decision") != "PASS":
            return self._decide(
                "publish", "BLOCK",
                f"compose is {comp.get('decision') or 'missing'}, not PASS -- "
                f"run preflight and compose first")
        try:
            pulse = (self.tmp / "final_with_frontmatter.md").read_bytes()
            ts = self._ts()
        except OSError as e:
            return self._decide("publish", "BLOCK", f"cannot read the composed pulse: {e}")
        if _sha_bytes(pulse) != comp.get("file_sha256"):
            return self._decide(
                "publish", "BLOCK",
                "final_with_frontmatter.md is not the file compose wrote -- "
                "run compose again (never edit that file)")
        bad = _seal().problem(pulse.decode("utf-8", "replace"))
        if bad:
            return self._decide("publish", "BLOCK", bad)
        files, missing = {}, []
        for name, dest, required in PUSH_FILES:
            p = self.tmp / name
            try:
                data = p.read_bytes()
            except OSError:
                data = b""
            if data:
                files[dest.format(ts=ts)] = data
            elif required:
                missing.append(name)
        if missing:
            return self._decide("publish", "BLOCK", f"required file(s) missing: {missing}")
        self.progress("STEP_6_PUBLISH")
        files.update(self._progress_file())
        # The trail that reaches the branch says a publish was attempted.
        self.record("publish_started", f"{len(files)} file(s)")
        files[f"pulse-output/driver/{ts}.json"] = self.state_path.read_bytes()
        try:
            res = self._push(files, f"routine: pulse {ts} + artifacts")
        except Exception as e:
            return self._decide(
                "publish", "BLOCK",
                f"the push failed -- run publish once more; if it BLOCKs again, "
                f"stop and report this text. Do not push another way. git: {e}")
        self.state["published"] = {"sha": res["sha"], "paths": res["paths"]}
        return self._decide(
            "publish", "PASS",
            f"commit {res['sha'][:12]}, {len(res['paths'])} file(s) on pulse-data, "
            f"attempt {res['attempts']}: pulse-output/pending/{ts}.md")

    def _marker(self, title: str, lines: list[str], detail: str = "") -> bytes:
        """A qc-reviews file that explains a fire with no pulse or no review."""
        body = [f"# {title}", ""] + lines
        if detail:
            body += ["", "## Detail", "", "```", detail.strip()[:4000], "```"]
        try:
            log_lines = (self.tmp / "routine.log").read_text(
                encoding="utf-8", errors="replace").splitlines()[-80:]
        except OSError:
            log_lines = ["(routine.log missing)"]
        body += ["", "## Routine log tail (last 80 lines)", "", "```", *log_lines, "```", ""]
        return "\n".join(body).encode("utf-8")

    def commit(self, kind: str, args: list[str]) -> str:
        """Every write to pulse-data that is not the pulse itself.

          commit qc                  the QC review (STEP 7.3), or a marker
                                     saying the reviewer returned nothing
          commit skip                the holiday skip marker (STEP 2.1)
          commit fail <stage> <why> [--detail FILE]   a failure marker
        """
        now = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H-%M-%SZ")
        try:
            ts = self._ts()
        except OSError:
            ts = now
        if kind == "qc":
            try:
                review = (self.tmp / "qc_review.md").read_text(encoding="utf-8").strip()
            except OSError:
                review = ""
            self.progress("STEP_7_QC_DONE" if review else "STEP_7_QC_EMPTY")
            if review:
                files = {f"pulse-output/qc-reviews/{ts}.md": (review + "\n").encode("utf-8")}
                message = f"routine: QC review {ts}"
            else:
                files = {f"pulse-output/qc-reviews/{now}.md": self._marker(
                    f"QC Review — {now}",
                    ["## Status: FAILED at STEP 7 (QC review)", "",
                     f"- **Pulse:** {ts}",
                     "- **Reason:** the QC sub-agent wrote no review "
                     "(qc_review.md missing or empty). The pulse is already published."])}
                message = f"routine: FAILURE at STEP 7 (QC review) ({now})"
        elif kind == "skip":
            try:
                holiday = (self.tmp / "holiday_skip.txt").read_text(encoding="utf-8").strip()
            except OSError:
                holiday = ""
            if not holiday:
                return self._decide("commit_skip", "BLOCK",
                                    "holiday_skip.txt missing: the holiday gate did not say SKIP_PULSE")
            files = {f"pulse-output/qc-reviews/{ts}.md": (
                "# Pulse skipped — US market holiday\n\n"
                f"- Date: {ts[:10]}\n- Holiday: {holiday}\n"
                "- No pulse was synthesized or posted (by design — the pulse fires on\n"
                "  market-open days only). Nothing is wrong. Next scheduled fire is\n"
                "  the next market-open weekday.\n").encode("utf-8")}
            message = f"routine: pulse skipped, US market holiday ({holiday}) {ts}"
        elif kind == "fail":
            stage = args[0] if args else "unknown stage"
            reason = " ".join(args[1:]) or "no reason given"
            detail = ""
            if "--detail" in args:  # a file, never stdin: a step must not wait on input
                i = args.index("--detail")
                try:
                    detail = Path(args[i + 1]).read_text(encoding="utf-8", errors="replace")
                except (OSError, IndexError):
                    detail = ""
                reason = " ".join(args[1:i]) or "no reason given"
            self.progress("FAILED", f"{stage}: {reason}")
            files = {f"pulse-output/qc-reviews/{now}.md": self._marker(
                f"QC Review — {now}",
                [f"## Status: FAILED at {stage}", "",
                 f"- **Time (UTC):** {now}", f"- **Stage:** {stage}",
                 f"- **Reason:** {reason}"], detail)}
            message = f"routine: FAILURE at {stage} ({now})"
        else:
            print(f"unknown commit kind: {kind}")
            return "BLOCK"
        files.update(self._progress_file())
        gate = f"commit_{kind}"
        try:
            res = self._push(files, message)
        except Exception as e:
            return self._decide(gate, "BLOCK", f"the push failed -- report this text; "
                                               f"do not push another way. git: {e}")
        first = sorted(p for p in res["paths"] if "/progress/" not in p)[0]
        return self._decide(gate, "PASS", f"commit {res['sha'][:12]}: {first}")

    def status(self):
        print(json.dumps(self.state, indent=1))


def main() -> int:
    args = sys.argv[1:]
    tmp = Path("/tmp")
    if "--tmp" in args:
        i = args.index("--tmp")
        tmp = Path(args[i + 1])
        del args[i:i + 2]
    if not args:
        print(__doc__)
        return 2
    d = Driver(tmp)
    cmd = args[0]
    if cmd == "gate":
        gate = args[1]
        recheck = "--recheck" in args
        fn = {
            "holiday": d.gate_holiday,
            "volume": d.gate_volume,
            "draft_validate": d.gate_draft_validate,
            "lint": d.gate_lint,
            "scrub_relint": d.gate_scrub_relint,
            "strip": d.gate_strip,
        }.get(gate)
        if gate == "omnipulse":
            src = args[args.index("--from") + 1] if "--from" in args else None
            sha = args[args.index("--sha") + 1] if "--sha" in args else None
            d.gate_omnipulse(src_dir=src, sha=sha)
        elif gate == "final_validate":
            d.gate_final_validate(recheck=recheck)
        elif gate == "adversarial":
            d.gate_adversarial(recheck=recheck)
        elif fn:
            fn()
        else:
            print(f"unknown gate: {gate}")
            return 2
        return 0
    if cmd == "record":
        d.record(args[1], " ".join(args[2:]))
        return 0
    if cmd == "preflight":
        token = d.preflight()
        return 0 if token == "PASS" else 3
    if cmd == "compose":
        return 0 if d.compose() == "PASS" else 3
    if cmd == "start":
        return 0 if d.start() == "CONTINUE" else 3
    if cmd == "step":
        if len(args) < 2:
            print("usage: step <name>")
            return 2
        return d.step(args[1])[0]
    if cmd == "publish":
        return 0 if d.publish() == "PASS" else 3
    if cmd == "commit":
        if len(args) < 2:
            print("usage: commit qc | skip | fail <stage> <why> [--detail FILE]")
            return 2
        return 0 if d.commit(args[1], args[2:]) == "PASS" else 3
    if cmd == "progress":
        if len(args) > 1:
            d.progress(args[1], " ".join(args[2:]))
        return 0
    if cmd == "status":
        d.status()
        return 0
    print(f"unknown command: {cmd}")
    return 2


# Every file `publish` pushes: (file in the fire's tmp directory, path on
# pulse-data with {ts}, required). The pulse and its adjudication are
# required; the rest are pushed when the fire produced them. The driver
# trail and the step log are added by publish itself.
#
# 2026-10-12: the routine pushed only the pulse and its adjudication; the
# driver trail, lint report and adversarial verdict existed in /tmp and
# never reached the branch, so the daily QC reported a published pulse as
# failed. One list in code leaves the push no choice about what to include.
PUSH_FILES = (
    ("final_with_frontmatter.md", "pulse-output/pending/{ts}.md", True),
    ("adjudication.json", "pulse-output/pending-adjudications/{ts}.json", True),
    ("lint_report.json", "pulse-output/lint/{ts}.json", False),
    ("final_validation.json", "pulse-output/lint/{ts}.final-validation.json", False),
    ("adversarial_verdict.json", "pulse-output/adversarial/{ts}.json", False),
    ("adversarial_residuals.json", "pulse-output/adversarial-residuals/{ts}.json", False),
    ("adjudication_inputs.json", "pulse-output/qc-inputs/{ts}.adjudication-inputs.json", False),
    ("draft.md", "pulse-output/drafts/{ts}.md", False),
    ("stitched.md", "pulse-output/stitched/{ts}.md", False),
    ("scrubbed.md", "pulse-output/scrubbed/{ts}.md", False),
    ("pre_scrub_final.md", "pulse-output/pre-scrub/{ts}.md", False),
)


if __name__ == "__main__":
    sys.exit(main())
