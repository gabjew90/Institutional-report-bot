"""The synthesis routine's mechanical steps, one file each (2026-12-02).

They were Python heredocs inside docs/superpowers/routines/synthesis-routine.md
until then, and the routine's model had to cut them out of the markdown
before it could run them. `python3 scripts/pulse_driver.py step <name>` runs
one; `start` runs fetch_context. Each file is a script, not a module to
import: it reads and writes the fire's files under /tmp.
"""
from pathlib import Path

_HERE = Path(__file__).resolve().parent
ROUTINE_MD = _HERE.parent.parent / "docs" / "superpowers" / "routines" / "synthesis-routine.md"


def routine_text() -> str:
    """The routine's instructions and the source of every step it runs, as
    one text: what a check that greps "the routine" for a rule should read."""
    parts = [ROUTINE_MD.read_text(encoding="utf-8")]
    parts += [p.read_text(encoding="utf-8") for p in sorted(_HERE.glob("*.py"))
              if p.name != "__init__.py"]
    return "\n".join(parts)
