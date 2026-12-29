"""Narrow repairs to the locked Omnipulse body (owner option C, 2026-10-06)."""
from scripts import omnipulse_repair as R

# the 2026-09-29 diesel brief shape
DIESEL = ("### Diesel squeeze\n"
          "Diesel futures rose 91 cents to $6.52. The White House is preparing a 90-day ban "
          "on diesel exports. Refiners are running near capacity.\n")


def test_a_sentence_opening_with_a_bank_is_left_as_written():
    # the 2026-10-05 opener, rewritten to "In Goldman's view" until 2026-12-29
    body = "Goldman says the widening is driven by political risk."
    assert R.fix_voice(body) == (body, [])


def test_dashes_and_semicolons_become_commas_but_tables_are_left_alone():
    out, notes = R.fix_voice("Yields rose — sharply; stocks held.\n| a; b |")
    assert out.splitlines()[0] == "Yields rose, sharply, stocks held."
    assert out.splitlines()[1] == "| a; b |"
    assert len(notes) == 2


def test_a_fabricated_event_sentence_is_cut_and_nothing_else():
    findings = [{"kind": "fabricated-event",
                 "quote": "The White House is preparing a 90-day ban on diesel exports"},
                {"kind": "overstated-claim", "quote": "Refiners are running near capacity"}]
    out, cut = R.cut_findings(DIESEL, findings)
    assert cut == ["The White House is preparing a 90-day ban on diesel exports."]
    assert "preparing a 90-day ban" not in out
    assert "Refiners are running near capacity." in out, "judgment kinds are recorded, not cut"
    assert out.startswith("### Diesel squeeze\n")


def test_cuts_are_capped_and_need_the_quote_in_the_body():
    body = "One thing happened. Two things happened. Three things happened."
    fs = [{"kind": "fabricated-event", "quote": q} for q in
          ("One thing happened", "Two things happened", "Three things happened")]
    out, cut = R.cut_findings(body, fs)
    assert len(cut) == R.MAX_CUTS and out == "Three things happened."
    _, none = R.cut_findings(body, [{"kind": "invented-call", "quote": "a sentence not in the body"}])
    assert none == []


def test_a_heading_is_never_cut():
    out, cut = R.cut_findings("### The White House diesel ban\nText here.",
                              [{"kind": "fabricated-event", "quote": "The White House diesel ban"}])
    assert cut == [] and out.startswith("### The White House diesel ban")


def test_number_ranges_and_minus_signs_survive_the_dash_fix():
    out, _ = R.fix_voice("Core PCE rose 0.2–0.3% while GDP tracks –0.4%. Rates — finally — fell.")
    assert out == "Core PCE rose 0.2 to 0.3% while GDP tracks -0.4%. Rates, finally, fell."


def test_the_cut_limit_is_what_is_left_of_the_day():
    body = "One thing happened. Two things happened."
    fs = [{"kind": "fabricated-event", "quote": "One thing happened"},
          {"kind": "fabricated-event", "quote": "Two things happened"}]
    out, cut = R.cut_findings(body, fs, max_cuts=1)
    assert cut == ["One thing happened."] and out == "Two things happened."
    assert R.cut_findings(body, fs, max_cuts=0)[1] == []
