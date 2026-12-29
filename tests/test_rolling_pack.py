"""The editor's pack across days (scripts/pilot_evidence.py, 2026-12-15).
Each test is a class of failure, stated as a property of the selection: no
bank, file name or id decides what is read, nothing leaves the pool without
a reason, and only a posted edition uses anything."""
import json
import random
from collections import Counter

import pytest

from scripts import omnipulse_body as O
from scripts import pilot_evidence as E
from scripts.pilot_editor_pack import build_pack

MON, TUE, WED = "2026-12-14", "2026-12-15", "2026-12-16"


class Tree:
    """A pilot-data checkout."""

    def __init__(self, root):
        self.root = root
        self.editions = []

    def put(self, path, body):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")

    def note(self, nid, bank, title, *, day=MON, note_date=None, n=8, kind="strategy", analysed=True, cards=0,
             status="target", name=None, words=None, label="high"):
        quotes = [f"{words or title} says item {i} reaches {1000 + i} points by the end of next year" for i in range(n)]
        if label == "medium":            # what the lane leaves for one: its text and its analysis
            self.put(f"lane/notes/{day}/{nid}.json", {"pdf_file_id": nid, "text": "\n".join(quotes),
                                                      "note_date": note_date or day})
            self.analyse(nid, bank, title, quotes, day=day, kind=kind, status=status, label=label)
            return quotes
        self.put(f"source-text/{day}/{nid}__{name or 'x'}.txt", "\n".join(quotes))
        self.put(f"source-text/{day}/{nid}.meta.json", {"pdf_file_id": nid, "source": bank, "title": title,
                                                        "note_date": note_date or day, "file_name": name or title})
        if analysed:
            self.analyse(nid, bank, title, quotes, day=day, kind=kind, status=status)
        if cards:
            self.put(f"cards/{day}/{nid}.json", {"brief": "b", "reader_tier": "top", "cards": [
                {"bank": bank, "claim": q, "anchor": q, "status": status, "instruments": [], "direction": "neutral",
                 "conviction": "medium"} for q in quotes[:cards]]})
        return quotes

    def analyse(self, nid, bank, title, quotes, *, day=MON, kind="strategy", status="target",
                label="high"):
        self.put(f"analyses/{day}/{nid}.json", {"pdf_file_id": nid, "analysis": {
            "source": bank, "title": title, "report_type": kind, "priority": label, "key_insights": ["One.", "Two."],
            "theme_stances": [], "entities_mentioned": [], "key_data_points": [
                {"metric": f"{title} item {i}", "figure": str(1000 + i), "source_bank": bank, "context": "",
                 "figure_status": status, "anchor": q} for i, q in enumerate(quotes)]}})

    def pack(self, day):
        return E.rolling_pack(str(self.root), day)

    def edit(self, day, r, cite=lambda cards: [], post=True):
        """An edition written from pack `r`, and posted or not."""
        cites = cite(r["meta"]["cards"])
        md = "# H\n\n## 2. THE MAIN EVENT\n\n### m\n\nA " + " ".join(f"[{c}]" for c in cites) + ".\n"
        self.put(f"shadow/{day}.coverage.json", {"edition": day, "notes": E.coverage(r["meta"], md, 5)})
        if post:
            self.editions.append(day)
        self.put("coverage/published.json", {"editions": self.editions})


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "START", "2026-12-01")
    return Tree(tmp_path)


def _titles(r):
    return sorted((d["bank"], d["title"]) for d in r["meta"]["docs"].values())


def _sums(r):
    a = r["accounting"]
    return sum(a[k] for k in O.NOTE_STATES) == a["high_notes"]


BANKS = ["Goldman Sachs"] * 30 + ["ANZ"] * 4 + ["Bank of America"] * 6 + ["UBS"] * 5 + ["ZeroHedge"] * 15


def test_ids_file_names_and_listing_order_decide_nothing(tmp_path, monkeypatch):
    """The 12-08 failure: ids follow the alphabetical folder listing, and
    the readers took the highest ids. The same notes under shuffled ids and
    names make the same pack, when not all of them fit."""
    monkeypatch.setattr(E, "START", "2026-12-01")
    monkeypatch.setattr(E, "MAX_PACK_CHARS", 25_000)
    seen = []
    for seed in range(4):
        rnd = random.Random(seed)
        t = Tree(tmp_path / str(seed))
        ids = rnd.sample(range(1, 99999), len(BANKS))
        order = list(enumerate(BANKS))
        rnd.shuffle(order)
        for nid, (k, bank) in zip(ids, order):
            t.note(nid, bank, f"Note {k}", name=f"{rnd.random()}-{bank}")
        r = t.pack(TUE)
        assert 0 < len(_titles(r)) < len(BANKS) and _sums(r)
        seen.append((_titles(r), sorted(c["claim"] for c in r["meta"]["cards"].values())))
    assert all(s == seen[0] for s in seen)


def test_no_bank_is_favoured_when_the_pack_is_full(tmp_path, monkeypatch):
    """Over many drops each bank gets in about as often as its share."""
    monkeypatch.setattr(E, "START", "2026-12-01")
    monkeypatch.setattr(E, "MAX_PACK_CHARS", 25_000)
    got, of = Counter(), Counter(BANKS)
    runs = 12
    for seed in range(runs):
        t = Tree(tmp_path / str(seed))
        for k, bank in enumerate(sorted(BANKS)):         # ids in alphabetical order, as Dropbox lists
            t.note(k + 1, bank, f"Drop {seed} note {k}")
        got.update(b for b, _ in _titles(t.pack(TUE)))
    rate = {b: got[b] / (of[b] * runs) for b in of}
    assert max(rate.values()) - min(rate.values()) < 0.25, rate


def test_a_note_analysed_after_the_edition_is_in_the_next_one(tree):
    """1,185 notes were lost this way between 10-13 and 11-16."""
    for i in range(12):
        tree.note(i, "UBS", f"Early {i}")
    q = tree.note(99, "Citi", "Late note", analysed=False)
    tree.put("lane/waiting.json", {"waiting": [{"id": 99}]})
    r = tree.pack(TUE)
    assert r["accounting"]["awaiting"] == 1 and r["accounting"]["ids"]["awaiting"] == [99] and _sums(r)
    tree.edit(TUE, r)
    tree.analyse(99, "Citi", "Late note", q)
    tree.put("lane/waiting.json", {"waiting": []})
    r = tree.pack(WED)
    assert ("Citi", "Late note") in _titles(r) and r["accounting"]["awaiting"] == 0


def test_a_partial_batch_makes_an_edition_and_says_what_it_lacks(tree):
    for i in range(40):
        tree.note(i, "UBS", f"N{i}", analysed=i < 5)
    r = tree.pack(MON)
    assert not r["quiet"] and r["accounting"]["packed"] == 5 and r["accounting"]["no_evidence"] == 35 and _sums(r)
    meta = {"unread_source_files_at_edit": 35, "accounting": r["accounting"]}
    good = "# H\n\n## 2. THE MAIN EVENT\n\n### a\n\nx\n\n## 3. BRIEFS\n\n### b\n\nx\n\n### c\n\nx\n"
    assert O.problems(good, meta) == []
    # a note in no state is a lost note, and the edition does not ship
    assert O.problems(good, {"accounting": {**r["accounting"], "no_evidence": 34}})
    # the old rule stands for an edition with no accounting
    assert O.problems(good, {"unread_source_files_at_edit": 35})


def test_an_edition_that_is_not_posted_uses_nothing(tree):
    for i in range(15):
        tree.note(i, "UBS", f"N{i}")
    r = tree.pack(TUE)
    tree.edit(TUE, r, cite=lambda cards: list(cards), post=False)
    assert _titles(tree.pack(WED)) == _titles(r)
    assert len(tree.pack(WED)["meta"]["cards"]) == len(r["meta"]["cards"])


def test_a_cited_claim_is_spent_and_the_rest_of_the_note_is_not(tree):
    for i in range(15):
        tree.note(i, "UBS", f"N{i}", n=10)
    r = tree.pack(TUE)
    tree.edit(TUE, r, cite=lambda cards: ["c1"])
    used = r["meta"]["cards"]["c1"]
    after = tree.pack(WED)["meta"]["cards"].values()
    assert used["key"] not in {c["key"] for c in after}
    assert sum(c["file"] == used["file"] for c in after) == 9, "one claim used, nine still on offer"


def test_evidence_that_was_never_shown_cannot_be_closed_by_the_cap(tree, monkeypatch):
    """Two uncited editions spend the items that were SHOWN twice. What the
    cap held back is shown next, ahead of what was already shown."""
    monkeypatch.setattr(E, "MAX_PACK_CHARS", 9_000)
    for i in range(6):
        tree.note(i, "UBS", f"N{i}", n=20)
    everything = {k for n in E.load_notes(str(tree.root), TUE) for k in (i["_key"] for i in n["items"])}
    shown = Counter()
    days = ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"]
    for d in days:
        r = tree.pack(d)
        if not r["meta"].get("cards"):
            break
        keys = {c["key"] for c in r["meta"]["cards"].values()}
        unseen_left = everything - set(shown)
        if unseen_left:
            assert keys & unseen_left, "unseen evidence waits while seen evidence is shown again"
        shown.update(keys)
        tree.edit(d, r)
    assert max(shown.values()) <= E.SHOWN_LIMIT
    assert set(shown) == everything, "every item reached an editor before anything was dropped"


def test_every_note_is_in_exactly_one_state_whatever_happens(tmp_path, monkeypatch):
    """Random arrivals, late analyses, failures, edits and failed posts."""
    monkeypatch.setattr(E, "START", "2026-12-01")
    monkeypatch.setattr(E, "MAX_PACK_CHARS", 30_000)
    days = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15"]
    for seed in range(6):
        rnd, t, nid, pending = random.Random(seed), Tree(tmp_path / str(seed)), 0, []
        for d in days:
            for _ in range(rnd.choice([0, 0, 25])):
                nid += 1
                args = (nid, rnd.choice(BANKS), f"S{seed} N{nid}")
                kw = dict(day=d, n=rnd.randint(1, 12), kind=rnd.choice(["strategy", "morning_briefing"]),
                          status=rnd.choice(["target", "level", "released", "forecast"]))
                late = rnd.random() < 0.4
                q = t.note(*args, analysed=not late, cards=rnd.choice([0, 0, 3]) if not late else 0, **kw)
                if late:
                    pending.append((args, q, kw))
            for p in list(pending):
                if rnd.random() < 0.5:
                    (i, b, ti), q, kw = p
                    t.analyse(i, b, ti, q, day=kw["day"], kind=kw["kind"], status=kw["status"])
                    pending.remove(p)
            t.put("lane/waiting.json", {"waiting": [{"id": p[0][0]} for p in pending]})
            r = t.pack(d)
            assert _sums(r), r["accounting"]
            assert r["accounting"]["high_notes"] == nid
            if r["meta"].get("cards"):
                t.edit(d, r, cite=lambda c: rnd.sample(sorted(c), min(3, len(c))), post=rnd.random() < 0.7)


def test_the_same_passage_from_two_uploads_is_one_item(tree):
    for i in range(12):
        tree.note(i, "UBS", f"N{i}")
    tree.note(50, "BofA", "The Flow Show", words="hartnett")
    tree.note(51, "Bank of America", "20261203 - BofA The Flow Show", words="hartnett")
    r = tree.pack(TUE)
    assert sum("hartnett" in c["anchor"] for c in r["meta"]["cards"].values()) == 8
    tree.edit(TUE, r, cite=lambda cards: [k for k, c in cards.items() if "hartnett" in c["anchor"]])
    # used once, it is used under either name, and under a third one
    tree.note(52, "BofA", "Flow Show copy", day=WED, words="hartnett")
    assert not any("hartnett" in c["anchor"] for c in tree.pack(WED)["meta"]["cards"].values())


def test_shelf_life_follows_the_claim_and_not_the_file(tree):
    """A level is stale in days. A target in the same old note is not, and
    neither limit says anything to /ask."""
    tree.note(1, "UBS", "Levels", day="2026-12-08", note_date="2026-12-04", status="level")
    tree.note(2, "UBS", "Targets", day="2026-12-08", note_date="2026-12-04", status="target")
    first = tree.pack("2026-12-08")
    assert {t for _, t in _titles(first)} == {"Levels", "Targets"}, "every note is offered once soon after it arrives"
    later = tree.pack("2026-12-15")
    assert later["accounting"]["expired"] == 1 and later["accounting"]["ids"]["expired"] == [1]
    assert tree.pack("2026-12-24")["accounting"]["expired"] == 2
    import inspect
    from discord_bot import research_tool
    assert "pilot_evidence" not in inspect.getsource(research_tool)


def test_a_quiet_day_runs_on_a_backlog_and_not_on_scraps(tree):
    for i in range(30):
        tree.note(i, "UBS", f"N{i}", day="2026-12-08", n=12)
    r = tree.pack(TUE)                       # nothing arrived for a week
    assert not r["quiet"] and r["meta"]["from_backlog"]
    tree.edit(TUE, r, cite=lambda cards: list(cards)[:-5])
    assert "thin" in tree.pack(WED)["quiet"] and _sums(tree.pack(WED))


# ---------------------------------------------------------- what can be cited

def test_an_item_from_an_analysis_is_its_quote_or_it_is_nothing():
    text = "We raise our year-end target to 8,300 from 8,100. The path is bumpy but higher."
    a = {"source": "Citi", "title": "Outlook", "entities_mentioned": [
            {"name": "Micron", "ticker": "MU", "asset_class": "stock"}],
         "key_data_points": [
             {"metric": "S&P 500 target", "figure": "8,300", "source_bank": "Citi", "figure_status": "target",
              "anchor": "year-end target to 8,300 from 8,100"},
             {"metric": "invented", "figure": "9,000", "source_bank": "Citi", "figure_status": "target",
              "anchor": "year-end target to 8,300 from 8,100"},       # the figure is not in its quote
             {"metric": "misquoted", "figure": "8,400", "figure_status": "target",
              "anchor": "our year-end target goes to 8,400"}],        # the quote is not in the note
         "theme_stances": [
             {"theme": "equities", "stance": "supportive", "conviction": "high", "key_argument": "Higher with bumps.",
              "evidence": "The path is bumpy but higher."},
             {"theme": "equities", "stance": "skeptical", "key_argument": "No quote.", "evidence": ""}]}
    items = E.items_from_analysis(a, text)
    assert [(i["status"], i["claim"]) for i in items] == [("view", "Higher with bumps."), ("target", "S&P 500 target: 8,300")]
    assert items[0]["direction"] == "bullish" and items[1]["bank"] == "Citi"


def test_both_kinds_of_evidence_pass_and_fail_the_same_citation_check(tree):
    from scripts.pilot_verify_citations import verify
    for i in range(11):
        tree.note(i, "UBS", f"N{i}", cards=8 if i % 2 else 0)
    meta = tree.pack(TUE)["meta"]
    tiers = {}
    for cid, c in meta["cards"].items():
        tiers.setdefault(c["tier"], cid)
    assert set(tiers) == {"analysis", "top"}
    for cid in tiers.values():
        import re
        fig = re.findall(r"reaches (\d+)", meta["cards"][cid]["anchor"])[0]
        head = "# H\n\n## 2. THE MAIN EVENT\n\n### m\n\n"
        assert verify(head + f"UBS sees {fig} points [{cid}].\n", meta)["failures"] == []
        assert verify(head + f"UBS sees 4321 points [{cid}].\n", meta)["failures"]
        assert verify(head + f"Goldman sees {fig} points [{cid}].\n", meta)["failures"]


def test_the_pack_stays_inside_its_size_and_gives_each_note_a_real_share(tree):
    for i in range(150):
        tree.note(i, "UBS", f"N{i}", n=15, cards=15 if i < 20 else 0)
    r = tree.pack(TUE)
    per = Counter(c["file"] for c in r["meta"]["cards"].values())
    assert len(r["md"]) <= E.MAX_PACK_CHARS and len(per) == 150 and min(per.values()) >= E.FIRST_SHARE


def test_the_editor_sees_what_was_published_and_cannot_cite_it(tree):
    for i in range(12):
        tree.note(i, "UBS", f"N{i}")
    tree.put("coverage/published.json", {"editions": [], "released": ["2026-12-10: Nov CPI in line"],
                                         "recent": [{"date": "2026-12-09", "text": "## BRIEFS\n\n### The old theme"}]})
    md = tree.pack(TUE)["md"]
    assert md.index("Nov CPI") < md.index("The old theme") < md.index("# EDITOR PACK")
    assert "never cite it" in md


# --------------------------------------------------------------- the gate

def _driver(tmp_path, ctx):
    from scripts.pulse_driver import Driver
    d = Driver(tmp_path)
    (tmp_path / "ctx.json").write_text(json.dumps(ctx), encoding="utf-8")
    return d


@pytest.mark.parametrize("code,expected", [(0, "OMNIPULSE"), (3, "LIGHT")])
def test_a_morning_without_an_upload_uses_the_backlog_or_goes_light(tmp_path, monkeypatch, code, expected):
    monkeypatch.delenv("OMNIPULSE_BODY", raising=False)
    d = _driver(tmp_path, {"no_new_research": True})
    monkeypatch.setattr(d, "_run", lambda a, **k: (code, "omnipulse: x"))
    assert expected in d.gate_omnipulse(date=TUE)
    assert (tmp_path / "pulse_mode.txt").read_text() == expected.lower()


def test_a_day_the_editor_skipped_is_not_waited_for():
    files = {f"{O.EDITION_DIR}/{TUE}.skip.json": "{}"}
    slept = []
    assert O.fetch(TUE, "", wait_s=600, _sleep=slept.append, _get=lambda p, t: files.get(p)) is None
    assert slept == [] and "nothing to write" in O.LAST_FETCH_REASON


# ------------------------------------------------------------ the trade board

def _call(bank, tk, pt, rating="Buy"):
    return {"source": bank, "ticker": tk, "pt": pt, "rating": rating, "action": "upgrade", "rationale": "why",
            "date": "2026-12-03"}


def test_a_call_is_on_the_board_once_until_it_changes():
    from report.pulse_sections import inject_sections, render_trade_board, unpublished_calls
    calls = [_call("Goldman Sachs", f"T{chr(65 + i)}", f"${100 + i}") for i in range(8)]
    past, boards = [], []
    for _ in range(4):
        board = render_trade_board([], TUE, hc_calls=unpublished_calls(calls, past))
        boards.append([ln for ln in board.split("\n") if ln.startswith("- ")])
        past.append(inject_sections("# T\n\n## 1. RECAP\n\nx\n\n## WHAT TO WATCH\n\ny", board))
    assert [len(b) for b in boards] == [3, 3, 2, 0], "the rest of the drop follows, then nothing is repeated"
    assert "**Goldman Sachs** upgraded **$TA** to Buy on Dec 3, with a price target of $100." in boards[0][0]
    changed = [{**calls[0], "pt": "$140"}]
    assert unpublished_calls(changed, past) == changed
    # the boards published before calls were dated are read too
    old = "## TRADE BOARD\n\n- **Goldman Sachs** $TA · Buy, PT $100 · why\n\n## 3. WHAT TO WATCH\n"
    assert unpublished_calls(calls[:1], [old]) == []


# ------------------------------------------------ MEDIUM notes as a supplement

def _labels(r, medium):
    ids = {int(c["file"].split(".")[0]) for c in r["meta"]["cards"].values()}
    return ids - medium, ids & medium


def test_medium_fills_room_and_never_takes_a_high_notes_place(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "START", "2026-12-01")
    for size in (0, 6_000, 60_000):              # none, less than HIGH needs, plenty
        t = Tree(tmp_path / str(size))
        for i in range(30):
            t.note(i, "GS", f"High {i}")
        monkeypatch.setattr(E, "MAX_PACK_CHARS", max(size, 1) or 1)
        monkeypatch.setattr(E, "MEDIUM_FILL", False)
        before = {c["key"] for c in t.pack(TUE)["meta"].get("cards", {}).values()}
        for i in range(100, 160):
            t.note(i, "ING", f"Medium {i}", label="medium")
        assert {c["key"] for c in t.pack(TUE)["meta"].get("cards", {}).values()} == before      # the switch
        monkeypatch.setattr(E, "MEDIUM_FILL", True)
        r = t.pack(TUE)
        after = {c["key"] for c in r["meta"].get("cards", {}).values()}
        assert before <= after and _sums(r)
        assert len(r["md"]) <= max(size, 1) or not r["meta"].get("cards")
        if size == 60_000:
            assert len(after) > len(before)


def test_the_supplement_has_its_own_ceiling_and_lasts(tree, monkeypatch):
    monkeypatch.setattr(E, "MEDIUM_MAX_CHARS", 12_000)
    medium = set(range(100, 160))
    for i in medium:
        tree.note(i, "ING", f"Medium {i}", label="medium")
    r = tree.pack(TUE)
    first = _labels(r, medium)[1]
    assert 0 < len(first) < 30                   # room for all of them, and it is not filled
    tree.edit(TUE, r)
    assert _labels(tree.pack(WED), medium)[1].isdisjoint(first)      # the next morning reads others
    book = r["accounting"]["medium"]
    assert book["notes"] == 60 == sum(v for k, v in book.items() if k != "notes")
    assert r["accounting"]["high_notes"] == 0 and _sums(r)           # HIGH's own count is untouched


def test_medium_evidence_lives_by_the_same_rules(tree):
    tree.note(1, "GS", "High", n=4)
    q = tree.note(100, "ING", "Medium", n=4, label="medium")
    tree.note(101, "SEB", "Twin", n=4, label="medium", words="High")      # HIGH already offers these passages
    r = tree.pack(TUE)
    by = {c["anchor"]: (k, c) for k, c in r["meta"]["cards"].items()}
    assert {c["file"] for _, c in by.values()} == {"1.json", "100.json"}
    cid, card = by[q[0]]
    assert "medium" not in r["md"].split("## ")[0].lower() and card["tier"] == "analysis"
    from scripts.pilot_verify_citations import verify
    good = "# H\n\n## 2. THE MAIN EVENT\n\n### T\n\nING puts it at 1,000 points [%s].\n" % cid
    assert not verify(good, r["meta"])["failures"]
    assert verify(good.replace("1,000", "7,500"), r["meta"])["failures"]
    tree.edit(TUE, r, cite=lambda cards: [cid], post=False)
    assert q[0] in {c["anchor"] for c in tree.pack(WED)["meta"]["cards"].values()}       # not posted: not used
    tree.edit(TUE, r, cite=lambda cards: [cid])
    assert q[0] not in {c["anchor"] for c in tree.pack(WED)["meta"]["cards"].values()}


def test_a_note_is_counted_once_and_low_notes_never_enter(tree):
    tree.note(1, "GS", "High")
    tree.put(f"analyses/{MON}/2.json", {"analysis": {"priority": "low", "title": "x"}})
    tree.put(f"analyses/{MON}/3.json", {"analysis": {"priority": "medium", "title": "no text", "source": "ING"}})
    r = tree.pack(TUE)
    assert r["accounting"]["medium"] == {"notes": 1, "packed": 0, "deferred": 0, "spent": 0, "expired": 0,
                                         "no_evidence": 1}


# --------------------------------------------------- the editor may write nothing

def test_the_editor_can_decline_and_prose_is_not_a_refusal():
    from scripts.pilot_finalize_edit import declined
    assert declined("NO EDITION: nothing new since Wednesday.") == "nothing new since Wednesday"
    assert declined("**NO EDITION**\n") == "no reason given"
    assert declined("# No edition of this rally is like the last\n\n## 2. THE MAIN EVENT\n") is None
    assert declined("") is None and declined("I could not read the pack.") is None


def test_a_note_is_titled_by_its_text_and_not_by_its_file_name(tree):
    quotes = tree.note(1, "GS", "Broadcom review")
    tree.put(f"source-text/{MON}/1.meta.json", {"pdf_file_id": 1, "source": "GS", "title": "FX Trader Call",
                                                "note_date": MON, "file_name": "FX Trader Call.pdf"})
    md = tree.pack(TUE)["md"]
    assert quotes and "Broadcom review" in md and "FX Trader Call" not in md


def test_an_edition_from_the_backlog_says_so(tree, tmp_path):
    md = "# H\n\n## 2. THE MAIN EVENT\n\n### M\n\nText.\n\n## 3. BRIEFS\n\n### A\n\nA.\n\n### B\n\nB.\n"
    plain = O.to_insights(md, {"pack": {"from_backlog": False}})[1]
    assert plain == O.to_insights(md)[1] and O.BACKLOG_LINE not in plain
    said = O.to_insights(md, {"pack": {"from_backlog": True}})[1]
    assert said.replace(O.BACKLOG_LINE + "\n\n", "") == plain and said.index("### M") < said.index(O.BACKLOG_LINE)
    # the packer's word reaches the edition's meta
    import subprocess
    import sys
    for name, text in (("raw", md), ("pack", json.dumps({"from_backlog": True})), ("prompt", "p")):
        (tmp_path / name).write_text(text, encoding="utf-8")
    subprocess.run([sys.executable, "scripts/pilot_finalize_edit.py", "--raw", str(tmp_path / "raw"), "--out",
                    str(tmp_path / "o.md"), "--meta", str(tmp_path / "m.json"), "--model", "m", "--prompt",
                    str(tmp_path / "prompt"), "--pack", str(tmp_path / "pack")], check=True)
    assert json.loads((tmp_path / "m.json").read_text(encoding="utf-8"))["pack"]["from_backlog"] is True
