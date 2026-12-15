"""Build the shadow editor's input pack from the pilot card tree.

The pack is what the editor reads: every brief (d1..dN) and every card
(c1..cN) for the window, the ledger's groupings beside them, and the
concentration stats. Grouping filters nothing (spec section 4): the
editor sees every brief and every card whatever the ledger thinks.

Card numbering IS the ledger order the editor sees, and metric 4
(ledger attention) measures which positions get cited, so the order is
deterministic: instrument groups by bank_count descending then name,
cards inside a group for/against/neutral, then macro cards, then
anything left. Brief numbering follows the cards' first appearance.

Outputs: <out>.md (the pack the prompt embeds) and <out>.json (the id
maps the citation verifier resolves against).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from datetime import date, timedelta

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from scripts.pilot_ledger import build, load_cards  # noqa: E402


def window_dirs(cards_root: str, day_iso: str, days: int) -> list[str]:
    d0 = date.fromisoformat(day_iso)
    wanted = {(d0 - timedelta(days=i)).isoformat() for i in range(days + 1)}
    out = []
    for p in sorted(glob.glob(os.path.join(cards_root, "*"))):
        if os.path.isdir(p) and os.path.basename(p) in wanted:
            out.append(p)
    return out


def load_window(cards_root: str, day_iso: str, days: int) -> list[dict]:
    cards: list[dict] = []
    for d in window_dirs(cards_root, day_iso, days):
        cards.extend(load_cards(d))
    return cards


def has_own_day_cards(cards_root: str, day_iso: str) -> bool:
    """Cards exist for the edit date ITSELF, not merely somewhere in the
    window. `--days 1` widens the window to yesterday so a late reader
    still counts, and on 2026-09-03 that turned into the editor writing
    the day's shadow pulse from 09-02's 9 documents while 25 fresh
    source files sat unread. A stale pulse grades like a real one (m2
    fidelity fell 97% -> 70% and read as a quality signal), so the
    editor must refuse rather than fall back."""
    d = os.path.join(cards_root, day_iso)
    return os.path.isdir(d) and bool(load_cards(d))


def doc_ids(cards_root: str, day_iso: str, days: int) -> list[int]:
    """Document ids with cards in the window (card files are <id>.json).
    Ids grow with arrival, so the highest one marks how far an edition read."""
    ids = []
    for d in window_dirs(cards_root, day_iso, days):
        for p in glob.glob(os.path.join(d, "*.json")):
            stem = os.path.basename(p).split(".")[0]
            if stem.isdigit():
                ids.append(int(stem))
    return ids


def last_edition_max_id(cards_root: str, day_iso: str) -> int | None:
    """The highest document id the previous published edition packed, from
    its shadow meta; None when unknown."""
    shadow = os.path.join(os.path.dirname(os.path.normpath(cards_root)), "shadow")
    prior = [m for m in sorted(glob.glob(os.path.join(shadow, "*.meta.json")))
             if os.path.basename(m)[:10] < day_iso]
    if not prior:
        return None
    try:
        with open(prior[-1], encoding="utf-8") as fh:
            v = (json.load(fh).get("pack") or {}).get("max_doc_id")
        return int(v) if v else None
    except Exception:
        return None


def has_fresh_cards(cards_root: str, day_iso: str, days: int) -> bool:
    """Cards the previous edition has not seen: the edit date's own, or
    cards in the window for documents that arrived after the last edition
    (2026-10-08: Oct 7's research landed at 6 PM ET, filed under Oct 7, and
    the Oct 8 edition refused because its own folder was empty)."""
    if has_own_day_cards(cards_root, day_iso):
        return True
    prev = last_edition_max_id(cards_root, day_iso)
    return prev is not None and any(i > prev for i in doc_ids(cards_root, day_iso, days))


EXIT_STALLED = 2     # research is waiting and the readers did not card it
EXIT_QUIET = 3       # nothing new arrived since the last edition


def nothing_new(cards_root: str, day_iso: str, days: int,
                unread: list[dict], given_up: list[dict]) -> bool:
    """No research arrived since the last edition: nothing is waiting for a
    reader and no document in the window used up its read attempts. The
    feed delivers in batches on some days and nothing on others (no upload
    between 2026-11-11 and 11-13), and a morning with nothing to read is
    not a failed run. A given-up document the last edition already passed
    is old news and does not count."""
    if unread:
        return False
    d0 = date.fromisoformat(day_iso)
    window = {(d0 - timedelta(days=i)).isoformat() for i in range(days + 1)}
    prev = last_edition_max_id(cards_root, day_iso)
    for g in given_up:
        if g.get("date") not in window:
            continue
        doc = str(g.get("id") or "")
        if prev is not None and doc.isdigit() and int(doc) <= prev:
            continue
        return False
    return True


def _load_list(path: str | None) -> list[dict] | None:
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _doc_key(c: dict) -> str:
    return c.get("_file") or f"{c.get('bank')}::{c.get('document')}"


def _card_in_group(c: dict, inst: str) -> bool:
    """Membership in a ledger group: a ticker, the legacy `_MACRO`
    bucket, or a `_MACRO:<KEY>` macro-key bucket."""
    insts = c.get("instruments") or []
    if inst.startswith("_MACRO"):
        if insts:
            return False
        mk = str(c.get("macro_key") or "").strip().upper()
        return inst == (f"_MACRO:{mk}" if mk else "_MACRO")
    return inst in insts


def _group_label(inst: str) -> str:
    if inst == "_MACRO":
        return "MACRO (no instrument)"
    if inst.startswith("_MACRO:"):
        return f"MACRO · {inst.split(':', 1)[1]}"
    return inst


def order_cards(cards: list[dict], ledger: dict) -> list[dict]:
    """Deterministic ledger order (see module docstring)."""
    seen: set[int] = set()
    ordered: list[dict] = []

    # Walk the ledger's groups but take EVERY card in the group, not
    # the ledger's bank-deduplicated entries: the ledger keeps one
    # voice per bank per side, and driving the order from that put a
    # bank's second card on the same name at the very end of the pack
    # (found in the 2026-09-01 dry run). Same-bank cards stay together.
    side_rank = {"bullish": 0, "bearish": 1, "neutral": 2}
    groups = sorted(ledger["by_instrument"].items(),
                    key=lambda kv: (-kv[1]["bank_count"], kv[0]))
    ordered_groups = [g for g in groups if not g[0].startswith("_MACRO")] + \
        [g for g in groups if g[0].startswith("_MACRO")]
    for inst, _g in ordered_groups:
        members = [c for c in cards if id(c) not in seen
                   and _card_in_group(c, inst)]
        members.sort(key=lambda c: (side_rank.get(c.get("direction"), 3),
                                    str(c.get("bank") or "")))
        for c in members:
            seen.add(id(c))
            ordered.append(c)
    for c in cards:
        if id(c) not in seen:
            seen.add(id(c))
            ordered.append(c)
    assert len(ordered) == len(cards), (len(ordered), len(cards))
    return ordered


def _day_label(iso: str | None) -> str:
    """'published Sep 23; ' for a brief header, '' when unknown."""
    try:
        return f"published {date.fromisoformat(iso).strftime('%b %d')}; " if iso else ""
    except ValueError:
        return ""


def _date_suffix(iso: str | None) -> str:
    try:
        return f", {date.fromisoformat(iso).strftime('%b %d')}" if iso else ""
    except ValueError:
        return ""


def build_pack(cards: list[dict], briefs: dict[str, dict]) -> tuple[str, dict]:
    ledger = build(cards)
    ordered = order_cards(cards, ledger)
    card_ids: dict[int, str] = {}
    doc_ids: dict[str, str] = {}
    for i, c in enumerate(ordered, 1):
        card_ids[id(c)] = f"c{i}"
        k = _doc_key(c)
        if k not in doc_ids:
            doc_ids[k] = f"d{len(doc_ids) + 1}"
    for k in briefs:
        if k not in doc_ids:
            doc_ids[k] = f"d{len(doc_ids) + 1}"

    lines: list[str] = []
    lines.append(f"# EDITOR PACK — {ledger['document_count']} documents, "
                 f"{ledger['card_count']} cards")
    lines.append("")
    lines.append("## Concentration")
    for bank, share in sorted(ledger["bank_concentration"].items(),
                              key=lambda kv: -kv[1]):
        lines.append(f"- {bank}: {share:.0%} of cards")
    lines.append(f"- reader tiers: {json.dumps(ledger['tier_counts'])}")
    lines.append("")
    lines.append("## Briefs (cite a brief as [dN] for the mechanism it argues)")
    lines.append("")
    for k, did in sorted(doc_ids.items(), key=lambda kv: int(kv[1][1:])):
        b = briefs.get(k) or {}
        lines.append(f"### [{did}] {b.get('bank', '?')} — {b.get('title', k)} "
                     f"({_day_label(b.get('date'))}reader tier {b.get('tier', '?')})")
        lines.append((b.get("brief") or "(no brief)").strip())
        lines.append("")
    lines.append("## Ledger (cite a card as [cN] for every figure and attributed call)")
    lines.append("")
    lines.append("Groups are a backstop warning, not a filter: read every card.")
    lines.append("")
    pos = 0
    groups = sorted(ledger["by_instrument"].items(),
                    key=lambda kv: (-kv[1]["bank_count"], kv[0]))
    printed: set[int] = set()

    def card_line(c):
        return (f"- [{card_ids[id(c)]}] {c.get('bank')}: {c.get('claim')} "
                f"({c.get('status')}, {c.get('direction')}, "
                f"{c.get('conviction')} conviction"
                + (f", {c.get('timeframe')}" if c.get("timeframe") else "")
                + f") ← {doc_ids[_doc_key(c)]}"
                + _date_suffix((briefs.get(_doc_key(c)) or {}).get("date")))

    for inst, g in groups:
        label = _group_label(inst)
        lines.append(f"### {label} — {g['bank_count']} bank(s): "
                     f"{len(g['for'])} for / {len(g['against'])} against / "
                     f"{len(g['neutral'])} neutral")
        for c in ordered:
            if id(c) in printed:
                continue
            if _card_in_group(c, inst):
                printed.add(id(c))
                lines.append(card_line(c))
                pos += 1
        lines.append("")
    rest = [c for c in ordered if id(c) not in printed]
    if rest:
        lines.append("### Other")
        for c in rest:
            lines.append(card_line(c))
        lines.append("")
    if ledger["by_figure"]:
        lines.append("## Same figure, several banks (hard key)")
        for fk, entries in ledger["by_figure"].items():
            if len(entries) > 1:
                lines.append(f"- {' / '.join(str(x) for x in fk)}: "
                             + "; ".join(f"{e['bank']}" for e in entries))
        lines.append("")
    if ledger["by_topic_label"]:
        lines.append("## Reader topic labels (soft key; may fragment)")
        for label, entries in sorted(ledger["by_topic_label"].items(),
                                     key=lambda kv: -len(kv[1]))[:40]:
            lines.append(f"- {label}: {len(entries)} card(s)")
        lines.append("")

    meta = {
        "cards": {card_ids[id(c)]: {
            "bank": c.get("bank"), "claim": c.get("claim"),
            "anchor": c.get("anchor"), "status": c.get("status"),
            "instruments": c.get("instruments") or [],
            "direction": c.get("direction"), "conviction": c.get("conviction"),
            "doc": doc_ids[_doc_key(c)], "file": c.get("_file"),
            "tier": c.get("_reader_tier"),
            **({"key": c["_key"]} if c.get("_key") else {}),
        } for c in ordered},
        "docs": {did: {"key": k, **(briefs.get(k) or {})}
                 for k, did in doc_ids.items()},
        "card_count": len(ordered),
        "document_count": len(doc_ids),
    }
    return "\n".join(lines) + "\n", meta


def load_briefs(cards_root: str, day_iso: str, days: int) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for d in window_dirs(cards_root, day_iso, days):
        for path in sorted(glob.glob(os.path.join(d, "*.json"))):
            try:
                with open(path, encoding="utf-8") as fh:
                    doc = json.load(fh)
            except Exception:
                continue
            meta = {}
            src = doc.get("source_text_path") or ""
            meta_path = src.replace(".txt", "").split("__")[0] + ".meta.json" if src else ""
            if meta_path and os.path.exists(meta_path):
                try:
                    with open(meta_path, encoding="utf-8") as fh:
                        meta = json.load(fh)
                except Exception:
                    meta = {}
            first = (doc.get("cards") or [{}])[0] if doc.get("cards") else {}
            out[os.path.basename(path)] = {
                "bank": meta.get("source") or first.get("bank") or "?",
                "title": meta.get("title") or first.get("document") or os.path.basename(path),
                "tier": doc.get("reader_tier"),
                "brief": doc.get("brief") or "",
                "source_text_path": src,
                # the day folder the note was published into. Two
                # "Early Morning Reid" briefs from consecutive days read
                # identically without it, and on 2026-09-24 the editor
                # took a running count from the older one.
                "date": os.path.basename(d),
            }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cards_root")
    ap.add_argument("--date", required=True, help="YYYY-MM-DD (UTC)")
    ap.add_argument("--days", type=int, default=1,
                    help="how many prior day-directories to include (default 1)")
    ap.add_argument("--out", required=True, help="path stem: writes <out>.md and <out>.json")
    ap.add_argument("--allow-stale", action="store_true",
                    help="pack even when the edit date has no cards of its own "
                         "(backfill only; a scheduled run must never pass this)")
    ap.add_argument("--unread", default=None,
                    help="pilot_list_unread.py --out file; with --given-up, a date "
                         "with no cards and nothing waiting exits 3 instead of 2")
    ap.add_argument("--given-up", default=None,
                    help="pilot_list_unread.py --given-up-out file")
    ap.add_argument("--rolling", action="store_true",
                    help="every HIGH note's evidence not yet used, whatever day it "
                         "arrived (scripts/pilot_evidence.py); --days does not apply")
    a = ap.parse_args()
    if a.rolling:
        from scripts.pilot_evidence import rolling_pack
        r = rolling_pack(os.path.dirname(os.path.normpath(a.cards_root)), a.date)
        book = {k: v for k, v in r["accounting"].items() if k != "ids"}
        print(f"research: {json.dumps(book)}")
        if r["quiet"]:
            print(f"QUIET: {r['quiet']}", file=sys.stderr)
            return EXIT_QUIET
        meta = {**r["meta"], "accounting": r["accounting"]}
        with open(a.out + ".md", "w", encoding="utf-8") as fh:
            fh.write(r["md"])
        with open(a.out + ".json", "w", encoding="utf-8") as fh:
            json.dump(meta, fh, indent=1)
        print(f"pack: {meta['document_count']} docs, {meta['card_count']} items "
              f"-> {a.out}.md ({len(r['md'])} chars)")
        return 0
    if not a.allow_stale and not has_fresh_cards(a.cards_root, a.date, a.days):
        unread, gave_up = _load_list(a.unread), _load_list(a.given_up)
        if unread is not None and gave_up is not None and nothing_new(
                a.cards_root, a.date, a.days, unread, gave_up):
            print(f"QUIET: no research arrived for {a.date} since the last edition. "
                  f"Nothing to edit.", file=sys.stderr)
            return EXIT_QUIET
        print(f"REFUSING: no reader cards for {a.date} in {a.cards_root}. "
              f"The readers did not run or produced nothing; editing now would "
              f"write today's pulse from an earlier day's cards (2026-09-03).",
              file=sys.stderr)
        return EXIT_STALLED
    cards = load_window(a.cards_root, a.date, a.days)
    from scripts.pilot_evidence import item_key
    for c in cards:
        c["_key"] = item_key(c.get("anchor") or c.get("claim") or "")
    briefs = load_briefs(a.cards_root, a.date, a.days)
    md, meta = build_pack(cards, briefs)
    ids = doc_ids(a.cards_root, a.date, a.days)
    meta["max_doc_id"] = max(ids) if ids else None
    with open(a.out + ".md", "w", encoding="utf-8") as fh:
        fh.write(md)
    with open(a.out + ".json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1)
    print(f"pack: {meta['document_count']} docs, {meta['card_count']} cards "
          f"-> {a.out}.md ({len(md)} chars)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
