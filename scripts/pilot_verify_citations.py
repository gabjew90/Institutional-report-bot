"""Resolve the shadow pulse's citations against the editor pack.

Spec section 5: card citations `[cN]` get HARD verification (the
sentence's numbers and bank names must appear in the cited card);
brief citations `[dN]` get existence verification. Metric 4 (ledger
attention) is the distribution of cited card positions, computed here.

Review 2026-09-01: checks run once per SENTENCE (a sentence with two
card cites used to report the same missing figure twice), a sentence
that carries a figure but cites no card is itself a failure (editor
rule 1 is otherwise unenforced), and bank matching is word-bounded on
both sides ("ing" is a bank; "holding" and "JPMorgan" are not
"Morgan Stanley").

Usage:
  pilot_verify_citations.py <shadow.md> <pack.json> --meta-out <meta.json>
      [--stripped-out <clean.md>] [--reask-out <reask.json>] [--final]
      [--drop-failed]

Exit 0 when clean or when --final (record and continue); exit 2 when
failures exist and --reask-out was requested (the workflow re-asks
once).

--drop-failed (owner, 2026-11-23): the clean file is written without the
sentences the check still fails after the re-ask. Until then a failed
sentence was recorded in the meta and published. See drop_failed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

# One marker, or several in one pair of brackets: the editor also writes
# "[c443, c444]" and "[c713, c714, d2]". Until 2026-11-23 only the single
# form was read, so a grouped marker counted as no citation, its ids were
# read as figures, and the clean step left it in the text: the 2026-10-05
# pulse was published with seven such markers in it.
CITE_RE = re.compile(r"\[\s*((?:c|d)\d+(?:\s*[,;]\s*(?:c|d)\d+)*)\s*\]")
_CITE_ID_RE = re.compile(r"(c|d)(\d+)")


def cites_in(text: str) -> list[tuple[str, int]]:
    """Every citation in `text`, in order, grouped markers included."""
    return [(k, int(n)) for g in CITE_RE.findall(text or "")
            for k, n in _CITE_ID_RE.findall(g)]


# A magnitude suffix must end at a word boundary: "16 meeting" used to
# read as "16m" (plan-4.3 stress run, 2026-09-17), and the k/m/bn
# forms are folded into the value below so "40k" in a card matches
# "40,000" in the pulse. The editor writes figures out in plain English
# by contract; the cards keep the source's shorthand.
# "percent" written out is the % sign (the 2026-10-30 edition wrote it
# that way throughout and failed eight sentences the cards carry), and
# "mb/d" is millions of barrels a day. A suffix followed by a slash is
# still a magnitude ("$1.5bn/year"); the one ratio that matters, a
# percentage "m/m", is settled in _norm_num.
_PCT = r"(?:%|\s?(?:percent|per cent)(?![A-Za-z]))"
NUM_RE = re.compile(
    r"(?<![A-Za-z])[$€£¥]?\d[\d,]*(?:\.\d+)?" + _PCT + r"?"
    r"(?:\s?(?:basis points?|bp|bps|mb/d|kb/d|k|K|mn|mm|m|M|bn|bln|B|trn|trln|tn|T|x|times|thousand|million|billion|trillion)"
    r"(?![A-Za-z]))?")
_MAGNITUDE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "mm": 1e6, "million": 1e6,
              "bn": 1e9, "b": 1e9, "bln": 1e9, "billion": 1e9,
              "t": 1e12, "tn": 1e12, "trn": 1e12, "trln": 1e12, "trillion": 1e12}
# "3.5-3.75%" carries the % on the second number only; the pulse writes
# "3.5% to 3.75%". The first bound gets its own % figure.
# The first bound must not itself follow a hyphen: "voting 6-3 to 4.85%"
# is a vote and a rate, and read "3%" as a figure (2026-11-06).
_RANGE_PCT_RE = re.compile(
    r"(?<![\d.\-–])(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)" + _PCT)

# "$155-195bn" and "+$15 to -$40bn" name the magnitude once too: the first
# bound is billions. Read on the card side only, where the shorthand is. The
# analyses write it far more than the claim cards did, and two sentences of
# the first wide-pack rehearsal were cut for it (2026-12-15).
_RANGE_MAG_RE = re.compile(
    r"(?<![\d.\-–A-Za-z])[$€£¥]?(\d[\d,]*(?:\.\d+)?)\s*(?:-|–|to)\s*[+\-−]?[$€£¥]?\d[\d,]*(?:\.\d+)?"
    r"\s?(k|thousand|mn|mm|m|million|bn|bln|b|billion|trn|trln|tn|t|trillion)(?![A-Za-z/])", re.IGNORECASE)


def _fmt(val: float) -> str:
    return str(int(val)) if val == int(val) else f"{val:.6f}".rstrip("0").rstrip(".")


def _aliases(n: str) -> set[str]:
    """A card's "536bp" also satisfies a pulse "5.36%": the editor
    writes percentages by contract. One direction only, and only on
    the card side (review 2026-09-17): a symmetric alias let a card's
    "GDP growth of 3.5%" pass a pulse "spreads widened 350bp"."""
    out = {n}
    if n.endswith("bp"):
        try:
            out.add(_fmt(float(n[:-2]) / 100) + "%")
        except ValueError:
            pass
        # ...and the bare number: "from 88 to 105 basis points, and
        # high-yield from 320 to 410" names the unit once (2026-11-20).
        out.add(n[:-2])
    return out
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z$\[(])")
# A full stop after an initial does not end a sentence: "J.P. Morgan" is
# one name. 33 sentences in 36 editions were cut there (four on the
# published 2026-11-17 edition). The check survived that. The drop would
# not: it would remove half a sentence and publish the other half.
_INITIAL_END_RE = re.compile(r"(?:^|[\s(])(?:[A-Z]\.)+$")


def split_sentences(text: str) -> list[str]:
    out: list[str] = []
    for piece in SENT_SPLIT.split(text):
        if out and _INITIAL_END_RE.search(CITE_RE.sub("", out[-1]).rstrip()):
            out[-1] += " " + piece
        else:
            out.append(piece)
    return out

KNOWN_BANKS = ["goldman", "morgan stanley", "jpm", "jpmorgan", "citi", "bofa", "bank of america",
               "ubs", "rbc", "barclays", "deutsche", "mizuho", "mufg", "rabobank", "ts lombard",
               "ing", "anz", "market ear", "tme", "hsbc", "wells fargo", "nomura", "jefferies"]
# publications that report the banks' research rather than write their own
_RELAY_RE = re.compile(r"zero ?hedge|market ear|\btme\b", re.I)
# "wells fargo", not "wells": the bank check now reads every sentence, and
# "drilling fewer wells" is energy prose (2026-09-25 review).


def _norm_num(tok: str) -> str:
    t = tok.strip().lower().replace(",", "").replace(" ", "")
    t = t.replace("$", "").replace("€", "").replace("£", "").replace("¥", "")
    t = t.replace("percent", "%").replace("mb/d", "m").replace("kb/d", "k")
    t = re.sub(r"(basispoints?|bps|bp)$", "bp", t)
    # A multiple is the bare number: "14.5x" and "14.5 times" are one
    # figure, and "raised guidance 3 times" is a count, not a figure.
    t = re.sub(r"(times|x)$", "", t)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(k|thousand|mn|mm|m|million|bn|bln|b|billion|trn|trln|tn|t|trillion)", t)
    if m:
        return _fmt(float(m.group(1)) * _MAGNITUDE[m.group(2)])
    # A percentage carries no magnitude: "0.3%m/m" is 0.3%, not 0.3% of a
    # million (2026-10-13, four forecasts failed on it).
    if "%" in t:
        t = t[:t.index("%") + 1]
    # One spelling per value: a card's "5.0%", "63.30%" and "$300.00" are
    # the pulse's "5%", "63.3%" and "$300" (five failures in six weeks).
    m = re.fullmatch(r"(\d+\.\d+)(%|bp)?", t)
    if m:
        return _fmt(float(m.group(1))) + (m.group(2) or "")
    return t


_INDEX_NAME_RE = re.compile(
    r"\b(?:nasdaq|russell|s&p|sp|stoxx|nikkei|ftse|dax|cac|hang seng|topix|msci)\s*-?\s*\d{2,4}\b",
    re.IGNORECASE)


def _numbers(text: str, *, card_side: bool = False) -> set[str]:
    """Figures in `text`, normalised. The pulse side keeps each figure
    in the form the sentence used (trailing zeros aside), so a failure
    names text the editor can find; the card side adds the bp aliases."""
    # "Nasdaq 100", "Russell 2000", "S&P 500" are names, not figures
    # (shakedown 2026-09-02: three false failures on one shadow pulse)
    text = _INDEX_NAME_RE.sub(" ", text or "")
    out = set()
    for m in NUM_RE.finditer(text or ""):
        n = _norm_num(m.group(0))
        # bare 1-2 digit counts and calendar years are not figures the
        # card must carry ("2026 capex" cites the estimate, not the year)
        if n and not re.fullmatch(r"\d{1,2}", n) and not re.fullmatch(r"(19|20)\d\d", n):
            out |= _aliases(n) if card_side else {n}
    for m in _RANGE_PCT_RE.finditer(text or ""):
        # "by 2026 to 3.5%" is a year and a figure, not a range
        if re.fullmatch(r"(19|20)\d\d", m.group(1)):
            continue
        out.add(m.group(1) + "%")
    if card_side:
        for m in _RANGE_MAG_RE.finditer(text or ""):
            if not re.fullmatch(r"(19|20)\d\d", m.group(1)):
                out.add(_norm_num(m.group(1) + m.group(2)))
    return out


def _word_in(needle: str, hay: str) -> bool:
    return re.search(r"(?<![a-z])" + re.escape(needle) + r"(?![a-z])", hay) is not None


def _bank_matches(named: str, cited_bank: str) -> bool:
    """Does the bank a sentence names correspond to a cited card's bank?"""
    cb = (cited_bank or "").lower()
    if _word_in(named, cb):
        return True
    aliases = {
        "goldman": ["goldman", "gs"], "jpm": ["jpm", "jpmorgan", "j.p. morgan"],
        "jpmorgan": ["jpm", "jpmorgan", "j.p. morgan"], "citi": ["citi", "citigroup"],
        "bofa": ["bofa", "bank of america"], "bank of america": ["bofa", "bank of america"],
        "deutsche": ["deutsche", "db"], "morgan stanley": ["morgan stanley", "ms"],
        "market ear": ["market ear", "tme"], "tme": ["market ear", "tme"],
    }
    return any(_word_in(a, cb) for a in aliases.get(named, []))


def _rows(md: str) -> list[tuple[int, int, str, list[tuple[str, int]], int]]:
    """Every prose sentence of the body: (line number in `md`, its number
    within that line, the sentence, its citations, its theme). A heading
    line starts a new theme, so a theme is one `###` block or one
    section's lead-in."""
    # Artifacts written before 2026-09-18 carry a `## _LEANS` block that
    # was never prose; the split is a no-op for everything since.
    body = md.split("## _LEANS")[0]
    out = []
    theme = 0
    for ln, para in enumerate(body.split("\n")):
        if para.startswith("#"):
            theme += 1
            continue
        if not para.strip():
            continue
        for sn, s in enumerate(split_sentences(para.strip())):
            out.append((ln, sn, s, cites_in(s), theme))
    return out


def sentences_by_theme(md: str) -> list[tuple[str, list[tuple[str, int]], int]]:
    """Every prose sentence with its citations (possibly none) and the
    number of the theme it sits in."""
    return [(s, cites, theme) for _ln, _sn, s, cites, theme in _rows(md)]


def verify(md: str, pack: dict) -> dict:
    return _check(md, pack)[0]


def _check(md: str, pack: dict) -> tuple[dict, list[tuple[int, int]]]:
    """The check, and for each failure where its sentence is (line number,
    sentence number). The drop needs that; the stored record does not."""
    cards = pack.get("cards") or {}
    docs = pack.get("docs") or {}
    card_count = int(pack.get("card_count") or len(cards))
    failures: list[dict] = []
    at: list[tuple[int, int]] = []
    cited_positions: list[int] = []
    n_card_cites = n_doc_cites = 0
    rows = _rows(md)
    # The banks each theme cites, for a sentence that names a bank and
    # cites nothing (see below).
    theme_banks: dict[int, list[str]] = {}
    for _ln, _sn, _s, _cites, _theme in rows:
        for k, n in _cites:
            src = (cards if k == "c" else docs).get(f"{k}{n}") or {}
            theme_banks.setdefault(_theme, []).append(src.get("bank") or "")
    here = (0, 0)
    for ln, sn, sent, cites, theme in rows:
        # the failures the previous sentence added are recorded at its place
        at += [here] * (len(failures) - len(at))
        here = (ln, sn)
        clean = CITE_RE.sub("", sent)
        sent_nums = _numbers(clean)
        card_keys = [f"c{n}" for k, n in cites if k == "c"]
        for kind, n in cites:
            key = f"{kind}{n}"
            if kind == "d":
                n_doc_cites += 1
                if key not in docs:
                    failures.append({"sentence": sent[:200], "cite": key, "reason": "brief does not exist"})
            else:
                n_card_cites += 1
                if key in cards:
                    cited_positions.append(n)
                else:
                    failures.append({"sentence": sent[:200], "cite": key, "reason": "card does not exist"})
        valid_cards = [cards[k] for k in card_keys if k in cards]
        # Rule 1: a figure needs a card. No card cited at all is a failure
        # in its own right, not a sentence the verifier never looks at.
        if sent_nums and not card_keys:
            failures.append({"sentence": sent[:200], "cite": "",
                             "reason": f"figures with no card citation: {sorted(sent_nums)}"})
            continue
        # A bank named in a sentence must be the bank of a card or brief
        # the sentence cites. Checked before the no-card early exit: on
        # 2026-09-24 "Morgan Stanley takes the other side of the level."
        # carried no figure and no citation, so nothing looked at it, and
        # it was the one sentence of the day's shadow pulse that no source
        # supported (the rest the graders flagged were in files their
        # search skipped). The editor stages a bank-vs-bank argument the
        # cards do not contain; this makes that a re-ask.
        low = clean.lower()
        named = [b for b in KNOWN_BANKS if _word_in(b, low)]
        if named:
            cited_banks = [c.get("bank") or "" for c in valid_cards]
            cited_banks += [(docs.get(f"d{n}") or {}).get("bank") or ""
                            for k, n in cites if k == "d"]
            # A sentence with no citation of its own that opens or closes
            # a bank's argument ("Goldman is buying the rebound.") is
            # checked against the theme: the bank must be one the theme
            # cites. 14 of the 47 failures on published days (2026-09-29
            # to 11-20) were such sentences, each beside cited sentences
            # from that bank. A bank no sentence of the theme cites still
            # fails, which is the 2026-09-24 case this check was built for.
            if not cites:
                cited_banks = theme_banks.get(theme) or []
            # A news site relaying a bank ("Goldman's Ben Snider estimated",
            # filed under ZeroHedge): the bank its card or title names is
            # the one to credit. All 5 failures of this rule in the
            # 2026-12-29 replay were right as written, and the re-ask had
            # the editor credit the site or nobody.
            relayed = " ".join(
                f"{x.get('claim', '')} {x.get('anchor', '')} {x.get('title', '')}"
                for x in valid_cards + [docs.get(f"d{n}") or {} for k, n in cites if k == "d"]
                if _RELAY_RE.search(x.get("bank") or ""))
            if not any(_bank_matches(b, cb) for b in named for cb in [*cited_banks, relayed]):
                failures.append({"sentence": sent[:200],
                                 "cite": ",".join(f"{k}{n}" for k, n in cites),
                                 "reason": (f"bank named ({named}) is not the bank of any "
                                            f"cited card or brief")})
        if not valid_cards:
            continue
        # HARD: every figure in the sentence must be in SOME cited card
        all_nums = _numbers(" ".join(f"{c.get('claim', '')} {c.get('anchor', '')}" for c in valid_cards),
                            card_side=True)
        missing = sorted(x for x in sent_nums if x not in all_nums)
        if missing:
            failures.append({"sentence": sent[:200], "cite": ",".join(card_keys),
                             "reason": f"figures not in cited card(s): {missing}"})
    at += [here] * (len(failures) - len(at))
    # metric 4: quintile distribution of cited positions
    quintiles = [0, 0, 0, 0, 0]
    for p in cited_positions:
        if card_count > 0:
            q = min(4, int((p - 1) * 5 / card_count))
            quintiles[q] += 1
    total = len(cited_positions)
    edge_share = ((quintiles[0] + quintiles[4]) / total) if total else 0.0
    return ({
        "card_citations": n_card_cites,
        "brief_citations": n_doc_cites,
        "distinct_cards_cited": len(set(cited_positions)),
        "card_count": card_count,
        "quintiles": quintiles,
        "edge_quintile_share": round(edge_share, 3),
        "metric4_flag": bool(total) and edge_share > 0.70,
        "failures": failures,
        "word_count": len(CITE_RE.sub("", md.split("## _LEANS")[0]).split()),
    }, at)


def strip_markers(md: str) -> str:
    return re.sub(r"\s?" + CITE_RE.pattern, "", md)


def _remove(md: str, at: set[tuple[int, int]]) -> str:
    """`md` without the sentences at `at`. A line left with no sentence
    goes, and a `###` theme left with no prose loses its heading."""
    lines = md.split("\n")
    by_line: dict[int, set[int]] = {}
    for ln, sn in at:
        by_line.setdefault(ln, set()).add(sn)
    gone = set()
    for ln, sns in by_line.items():
        raw = lines[ln]
        kept = [s for j, s in enumerate(split_sentences(raw.strip())) if j not in sns]
        if kept:
            lines[ln] = raw[:len(raw) - len(raw.lstrip())] + " ".join(kept)
        else:
            gone.add(ln)
    lines = [l for i, l in enumerate(lines) if i not in gone]
    out = []
    for i, l in enumerate(lines):
        if l.startswith("### "):
            prose = False
            for nxt in lines[i + 1:]:
                if nxt.startswith("#"):
                    break
                if nxt.strip():
                    prose = True
                    break
            if not prose:
                continue
        out.append(l)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


# A sentence dropped in one round can be the only citation of a bank that
# its theme's uncited sentences lean on, so the check runs again on what
# is left. Each round removes at least one sentence or ends the loop.
MAX_DROP_ROUNDS = 8


def drop_failed(md: str, pack: dict) -> tuple[str, list[dict], int]:
    """(`md` without every sentence the check fails, what was dropped, how
    many failures are left).

    Owner, 2026-11-23: a figure or a bank's view that no cited card
    carries is not published. The editor gets one re-ask first (the
    workflow); what still fails is removed here, whole sentence, by code.
    Nothing is reworded. Over the 13 published days whose pack could be
    rebuilt this removes 7 sentences, at most one a day.

    The last value is 0 unless the rounds ran out. Production refuses a
    body with failures left, and one that lost too much of its text
    (omnipulse_body.problems), and runs the classic pulse instead."""
    dropped: list[dict] = []
    for _ in range(MAX_DROP_ROUNDS):
        res, at = _check(md, pack)
        if not at:
            return md, dropped, 0
        text = {(ln, sn): s for ln, sn, s, _c, _t in _rows(md)}
        reasons: dict[tuple[int, int], list[str]] = {}
        for f, where in zip(res["failures"], at):
            reasons.setdefault(where, []).append(f["reason"])
        for where in sorted(reasons):
            dropped.append({"sentence": text[where], "reason": "; ".join(reasons[where])})
        md = _remove(md, set(reasons))
    return md, dropped, len(_check(md, pack)[1])


def evidence(md: str, pack: dict) -> str:
    """Each sentence of the edition with the text of the notes it cites. The
    daily review reads it: it has no other sight of them, and on 2026-12-16
    it reported four claims as made up that were in the cited notes."""
    out = ["# What each sentence rests on", "",
           "`claim` is the note's point as extracted, `text` the note's own words."]
    for s, cites, _theme in sentences_by_theme(md):
        out += ["", f"## {CITE_RE.sub('', s).strip()}"]
        if not cites:
            out.append("- no citation of its own")
        for kind, n in cites:
            if kind == "d":
                d = pack["docs"].get(f"d{n}") or {}
                out.append(f"- {d.get('bank')}, {d.get('title')} ({d.get('date')}): {d.get('brief')}")
                continue
            c = pack["cards"].get(f"c{n}") or {}
            d = pack["docs"].get(c.get("doc")) or {}
            out.append(f"- {c.get('bank')}, {d.get('title')} ({d.get('date')}). claim: {c.get('claim')} "
                       f"text: {c.get('anchor')}")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("shadow_md")
    ap.add_argument("pack_json")
    ap.add_argument("--meta-out", required=True)
    ap.add_argument("--stripped-out")
    ap.add_argument("--reask-out")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--drop-failed", action="store_true")
    ap.add_argument("--coverage-out", help="the edition's manifest: what it was shown and what it cites")
    ap.add_argument("--evidence-out", help="each sentence with the notes it cites, for the daily review")
    a = ap.parse_args()
    with open(a.shadow_md, encoding="utf-8") as fh:
        md = fh.read()
    with open(a.pack_json, encoding="utf-8") as fh:
        pack = json.load(fh)
    res = verify(md, pack)
    out_md = md
    if a.drop_failed:
        # A fault here must not cost the day its files: the clean file is
        # then written undropped with no "dropped" record, and production
        # refuses a body whose failures were not dropped.
        try:
            out_md, dropped, left = drop_failed(md, pack)
            words = sum(len(CITE_RE.sub("", d["sentence"]).split()) for d in dropped)
            res["dropped"] = dropped
            res["dropped_share"] = round(words / max(1, res["word_count"]), 3)
            res["remaining_failures"] = left
        except Exception as e:                                   # noqa: BLE001
            out_md = md
            print(f"drop failed: {type(e).__name__}: {e}", file=sys.stderr)
    existing = {}
    if os.path.exists(a.meta_out):
        try:
            with open(a.meta_out, encoding="utf-8") as fh:
                existing = json.load(fh)
        except Exception:
            existing = {}
    existing["citations"] = res
    with open(a.meta_out, "w", encoding="utf-8") as fh:
        json.dump(existing, fh, indent=1)
    if a.stripped_out:
        with open(a.stripped_out, "w", encoding="utf-8") as fh:
            fh.write(strip_markers(out_md))
    if a.coverage_out:
        # from the text after the drop: a dropped sentence used nothing
        try:
            from scripts.omnipulse_body import MAX_BRIEFS
            from scripts.pilot_evidence import coverage
            manifest = {"edition": os.path.basename(a.coverage_out).split(".")[0],
                        "accounting": pack.get("accounting"), "notes": coverage(pack, out_md, MAX_BRIEFS)}
            with open(a.coverage_out, "w", encoding="utf-8") as fh:
                json.dump(manifest, fh, separators=(",", ":"))
        except Exception as e:                                       # noqa: BLE001
            print(f"coverage manifest failed: {type(e).__name__}: {e}", file=sys.stderr)
    if a.evidence_out:
        try:
            with open(a.evidence_out, "w", encoding="utf-8") as fh:
                fh.write(evidence(out_md, pack))
        except Exception as e:                                       # noqa: BLE001
            print(f"evidence file failed: {type(e).__name__}: {e}", file=sys.stderr)
    print(f"citations: {res['card_citations']} card / {res['brief_citations']} brief, "
          f"{len(res['failures'])} failure(s), "
          f"edge-quintile share {res['edge_quintile_share']:.0%}")
    if "dropped" in res:
        print(f"dropped {len(res['dropped'])} sentence(s), {res['dropped_share']:.1%} of the body, "
              f"{res['remaining_failures']} failure(s) left")
    if res["failures"] and a.reask_out and not a.final:
        with open(a.reask_out, "w", encoding="utf-8") as fh:
            json.dump(res["failures"], fh, indent=1)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
