"""The spending limit, enforced in code.

Every attempt at a call first reserves its worst case: all input at the
dearest input price plus the whole output allowance. The reservation is
refused when the reserved and spent money together would pass a limit, so a
run can end short and cannot end over. After the reply the reservation is
replaced by the cost of the tokens the provider reported. A call whose cost is
unknown (a dropped connection) stays charged at its worst case.

The ledger is an append-only JSONL file kept in the private data folder, one
file for every run, so the ceiling covers all experiments together.
"""
from __future__ import annotations

import contextlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    import fcntl
except ImportError:                      # Windows: one process at a time only
    fcntl = None

from .settings import HARD_CEILING_USD, STAGE_CEILING_USD, Config


class BudgetRefused(RuntimeError):
    pass


def cost_of(cfg: Config, usage: dict) -> float:
    """List-price cost of one call. `output` includes the thinking tokens."""
    p = cfg.price
    cached = min(usage.get("cached", 0), usage.get("input", 0))
    written = min(usage.get("cache_write", 0), usage.get("input", 0) - cached)
    plain = usage.get("input", 0) - cached - written
    usd = (plain * p.input + cached * p.cached
           + written * (p.cache_write if p.cache_write is not None else p.input)
           + usage.get("output", 0) * p.output) / 1e6
    return usd + usage.get("refusal_fees", 0) * p.refusal_fee


def worst_case(cfg: Config, prompt_chars: int, max_output: int) -> float:
    """2.5 characters a token is under every tokenizer measured on /ask
    prompts (about 4), so the estimate is above the real count."""
    p = cfg.price
    tokens = prompt_chars / 2.5 + 500
    dearest = max(p.input, p.cache_write or 0)
    return (tokens * dearest + max_output * p.output) / 1e6 + p.refusal_fee


class Budget:
    def __init__(self, ledger: Path, approvals: Path, ceiling: float | None = None):
        self.ledger = Path(ledger)
        self.approvals = Path(approvals)
        env = os.environ.get("MODEL_EVAL_CEILING_USD")
        limits = [HARD_CEILING_USD]
        limits += [float(x) for x in (ceiling, env) if x not in (None, "")]
        self.ceiling = min(limits)
        if not all(x >= 0 for x in limits):
            raise ValueError("the ceiling must be a number of dollars, 0 or more")

    # -- approvals ---------------------------------------------------------
    def approved(self, stage: str) -> dict | None:
        try:
            return json.loads(self.approvals.read_text(encoding="utf-8")).get(stage)
        except FileNotFoundError:
            return None

    def approve(self, stage: str, by: str, reference: str) -> None:
        """Records the owner's go-ahead. The full stage needs calibration to
        have been run first, so it cannot be approved ahead of it."""
        if stage not in STAGE_CEILING_USD:
            raise ValueError(f"unknown stage {stage}")
        if not by.strip() or not reference.strip():
            raise ValueError("an approval names the person and the message it came in")
        if stage == "full" and not any(
                e["stage"] == "calibration" and e["type"] == "settle" for e in self.entries()):
            raise BudgetRefused("the full run needs a finished calibration first")
        data = {}
        with contextlib.suppress(FileNotFoundError):
            data = json.loads(self.approvals.read_text(encoding="utf-8"))
        data[stage] = {"by": by, "reference": reference, "at": _now()}
        self.approvals.parent.mkdir(parents=True, exist_ok=True)
        self.approvals.write_text(json.dumps(data, indent=1), encoding="utf-8")

    # -- the ledger --------------------------------------------------------
    def entries(self) -> list[dict]:
        if not self.ledger.exists():
            return []
        # split on the newline alone; a damaged line stops the run
        return [json.loads(x) for x in self.ledger.read_text(encoding="utf-8").split("\n") if x]

    @staticmethod
    def committed(entries: list[dict], stage: str | None = None) -> float:
        open_, total = {}, 0.0
        for e in entries:
            if stage and e["stage"] != stage:
                continue
            if e["type"] == "reserve":
                open_[e["id"]] = e["usd"]
            else:
                open_.pop(e["id"], None)
                total += e["usd"]
        return total + sum(open_.values())

    @contextlib.contextmanager
    def _locked(self):
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(self.ledger.with_suffix(".lock"), "w") as lock:
            if fcntl:
                fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def _append(self, row: dict) -> None:
        with open(self.ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def reserve(self, stage: str, cfg: Config, usd: float, turn: str) -> str:
        if cfg.provider != "fake" and not self.approved(stage):
            raise BudgetRefused(f"the {stage} stage has no recorded approval")
        with self._locked():
            entries = self.entries()
            total, used = self.committed(entries), self.committed(entries, stage)
            if total + usd > self.ceiling:
                raise BudgetRefused(f"${total:.4f} committed, ${usd:.4f} more would pass the "
                                    f"${self.ceiling:.2f} ceiling")
            if used + usd > STAGE_CEILING_USD[stage]:
                raise BudgetRefused(f"${used:.4f} committed to {stage}, ${usd:.4f} more would pass "
                                    f"its ${STAGE_CEILING_USD[stage]:.2f} limit")
            rid = uuid.uuid4().hex
            self._append({"type": "reserve", "id": rid, "at": _now(), "stage": stage,
                          "config": cfg.key, "turn": turn, "usd": round(usd, 8)})
        return rid

    def settle(self, rid: str, stage: str, cfg: Config, turn: str, usage: dict | None,
               reserved: float, note: str = "") -> float:
        usd = reserved if usage is None else cost_of(cfg, usage)
        with self._locked():
            self._append({"type": "settle", "id": rid, "at": _now(), "stage": stage,
                          "config": cfg.key, "turn": turn, "usd": round(usd, 8),
                          "usage": usage, "note": note})
        return usd


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
