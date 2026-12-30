"""What the models may call, and where the results come from.

evidence mode: everything production looked up is already in the prompt. The
only tool is run_python, and only on a question that wants a chart or a
calculation.

tools mode: production's own tool declarations. A call is answered from what
that turn recorded. Anything else returns "not recorded", which is counted and
not held against the model.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

RUN_PYTHON = {
    "name": "run_python",
    "description": (
        "Run Python 3.12 with numpy, pandas and matplotlib, for a calculation or a chart. There is "
        "no network and no file from an earlier call. Print what you need to read back. To show a "
        "chart in the reply, save it with plt.savefig('chart.png'). The last saved image is attached "
        "to your answer."),
    "parameters": {"type": "object", "properties": {
        "code": {"type": "string", "description": "The whole script."}}, "required": ["code"]},
}
WEB_SEARCH = {
    "name": "web_search",
    "description": "Search the web for current facts. Returns passages with their sources.",
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string"}}, "required": ["query"]},
}
# Lookups production makes in code before the model runs. In tools mode a model
# asks for them through the tool that covers the same ground.
_ALSO = {
    "web_search": ("google_search", "ticker_news", "ask_fact", "event_search", "asked_fact"),
    "lookup_ticker_snapshot": ("ticker_primer",),
    "search_chat_messages": ("chat_recap", "room_said"),
    "lookup_price_history": ("price_stats", "event_returns"),
}
_SUBJECT = ("symbol", "symbols", "ticker", "tickers", "topic", "manager", "caller", "member", "username", "author")


def json_schema(node):
    """A google-genai Schema dump as plain JSON Schema."""
    if isinstance(node, list):
        return [json_schema(x) for x in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if v is None:
            continue
        if k == "type" and isinstance(v, str):
            out[k] = v.lower()
        elif k == "properties":
            out[k] = {name: json_schema(x) for name, x in v.items()}
        elif k in ("items", "any_of", "anyOf"):
            out["anyOf" if k.startswith("any") else k] = json_schema(v)
        elif k in ("description", "enum", "required"):
            out[k] = v
    return out


# An answer for another day or another expiry is a wrong answer.
_WHEN = ("date", "start", "end", "start_iso", "end_iso", "start_date", "end_date", "week", "expiration",
         "expiration_iso", "days", "days_back", "term", "interval")
_FREE = ("keyword", "keywords", "query", "contains")


def _same_question(want: dict, have: dict) -> bool:
    for k in _WHEN:
        a, b = str(want.get(k) or "")[:10], str(have.get(k) or "")[:10]
        if a and b and a != b:
            return False
    for k in _FREE:
        a, b = (set(re.findall(r"\w{3,}", str(x.get(k) or "").lower())) for x in (want, have))
        if a and b and not a & b:
            return False
    return True


def _words(args: dict) -> set[str]:
    vals = []
    for k in _SUBJECT:
        v = args.get(k)
        vals += v if isinstance(v, list) else [v] if v else []
    return {re.sub(r"\W", "", str(v)).upper() for v in vals} - {""}


class Replay:
    """Answers tool calls from a turn's recorded lookups."""

    def __init__(self, recorded: list[dict], workdir: Path):
        self.recorded, self.workdir = recorded, Path(workdir)
        self.log: list[dict] = []
        self.chart: Path | None = None

    def call(self, name: str, args: dict) -> str:
        if name == "run_python":
            text, image = run_python(str(args.get("code") or ""), self.workdir)
            if image:
                self.chart = image
            self.log.append({"tool": name, "outcome": "error" if text.startswith("ERROR") else "ran",
                             "args": {"code": str(args.get("code") or "")[:4000]}})
            return text
        allowed = (name, *_ALSO.get(name, ()))
        want = _words(args)
        hits = []
        for r in self.recorded:
            if r["tool"] not in allowed:
                continue
            have = _words(r.get("args") or {})
            if want and have and not (want & have):
                continue
            if name != "web_search" and not _same_question(args, r.get("args") or {}):
                continue
            if name == "query_data":
                # another query's rows would be a wrong answer. The bot's own
                # record keeps the first 80 characters
                a, b = _sql(args), _sql(r.get("args") or {})
                if a != b and not (len(b) >= 60 and r["args"].get("_cut") and a.startswith(b)):
                    continue
            hits.append(r)
        self.log.append({"tool": name, "args": args, "outcome": "recorded" if hits else "not_recorded"})
        if not hits:
            return json.dumps({"status": "not_recorded",
                               "note": "This lookup is not available for this question. Answer with what you have."})
        return "\n\n".join(h["result"] for h in hits[:3])


def _sql(args: dict) -> str:
    return re.sub(r"\s+", " ", str(args.get("sql") or "")).strip().lower().rstrip(";")


_PRELUDE = ("import os\nos.environ['MPLCONFIGDIR']=os.getcwd()\nimport matplotlib\n"
            "matplotlib.use('Agg')\nimport matplotlib.pyplot as _p\n"
            "_n=[0]\ndef _show(*a,**k):\n    _n[0]+=1\n    _p.savefig(f'show_{_n[0]:02d}.png',dpi=130)\n"
            "_p.show=_show\n")
PYTHON = "/opt/evalpy/bin/python"        # a venv with numpy, pandas and matplotlib only


def run_python(code: str, workdir: Path, timeout: int = 30) -> tuple[str, Path | None]:
    """A model wrote this code, so it runs with no network, an empty
    environment, its own process tree, and /root, /home, /tmp, /var, /run and
    /opt replaced by empty folders. The rest of the system is read-only to it.
    Where those walls cannot be built it does not run at all."""
    if not shutil.which("unshare") or not Path(PYTHON).exists():
        return "ERROR: the Python sandbox is not available on this machine", None
    job = Path(tempfile.mkdtemp(prefix="evalpy-"))
    try:
        (job / "main.py").write_text(_PRELUDE + code, encoding="utf-8")
        venv = str(Path(PYTHON).parents[1])
        shell = (f'mount --bind "$1" /mnt && mount --bind {venv} /media || exit 97; '
                 'for d in /root /home /tmp /var /run /opt; do mount -t tmpfs tmpfs $d || exit 97; done; '
                 f'mkdir -p {venv} && mount --bind /media {venv} && cd /mnt || exit 97; '
                 f'ulimit -t 20; ulimit -v 4000000; ulimit -f 40000; exec {PYTHON} -I main.py')
        # as "nobody" on the machine itself, so the system is there to read and not to change
        drop = ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups"] if os.geteuid() == 0 else []
        if drop:
            os.chown(job, 65534, 65534)
            os.chown(job / "main.py", 65534, 65534)
        try:
            r = subprocess.run(
                [*drop, "unshare", "-rmnpf", "--mount-proc", "--kill-child", "sh", "-c", shell, "sh", str(job)],
                env={"PATH": "/usr/bin:/bin", "HOME": "/mnt", "OPENBLAS_NUM_THREADS": "1"},
                capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return f"ERROR: stopped after {timeout} seconds", None
        shots = sorted((p for p in job.glob("*.png") if p.is_file() and not p.is_symlink()),
                       key=lambda p: (p.name != "chart.png", p.stat().st_mtime))
        image = None
        if shots:
            pick = shots[0] if shots[0].name == "chart.png" else shots[-1]
            workdir.mkdir(parents=True, exist_ok=True)
            image = workdir / "chart.png"
            shutil.copyfile(pick, image)
        if r.returncode:
            return f"ERROR (exit {r.returncode}):\n{r.stderr[-1500:]}", image
        return (r.stdout[-6000:] or "(no output)") + ("\n[chart saved]" if image else ""), image
    finally:
        shutil.rmtree(job, ignore_errors=True)
