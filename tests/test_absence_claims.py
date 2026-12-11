"""A denial needs a source that denies the same thing (2026-10-30 audit A5:
"The Department of Defense holds no direct reported equity stake" after an
empty news search; the stake was $450M, announced 9-14)."""
from discord_bot import absence_claims as A

HARNESS = ("→ **The Elmet Group ($ELMT)** makes tungsten and molybdenum parts for defense and "
           "semiconductors.\n\n"
           "→ **DOD stake:** The Department of Defense holds no direct reported equity stake in "
           "the company. Its ties run through supply contracts for the F-35 and Javelin.")
LIVE_10_28 = ("Direct DOD involvement functions through defense production grants and supply "
              "contracts rather than a direct equity ownership stake.")


def test_a_denial_that_is_the_whole_answer_leaves_nothing_to_post():
    """2026-11-29 audit A1, neutral text: a news story called made up with no
    search behind it. The denial is the answer, so phase 7 posts a no-answer
    line in its place (after the search the grounding net now forces)."""
    from discord_bot.guard_floor import gutted
    a = ("he made it up. there's no real news about the chief executive being in therapy, "
         "he's just riffing on a fake catalyst to pump behavioral health names like "
         "talkspace (**$TALK**) or lifestance (**$LFST**) as a joke.")
    out, cut = A.check(a, "")
    assert len(cut) == 1 and out == "he made it up." and gutted(a, out)
    assert A.NO_ANSWER_UNGROUNDED.startswith("→ ") and A.NO_ANSWER_GROUNDED.startswith("→ ")


def test_the_no_answer_lines_count_as_no_answer_in_the_outcome_measure():
    import sys
    sys.path.insert(0, "scripts")
    import ask_outcomes
    assert ask_outcomes.gave_up(A.NO_ANSWER_UNGROUNDED) and ask_outcomes.gave_up(A.NO_ANSWER_GROUNDED)


def test_the_elmt_denials_are_found():
    assert A.denials(HARNESS) == [(
        "The Department of Defense holds no direct reported equity stake in the company.", "stake")]
    assert A.denials(LIVE_10_28)[0][1] == "stake"
    assert A.denials("The company has not announced any deal with Nvidia.")[0][1] == "deal"


def test_an_unbacked_denial_is_removed_and_the_rest_stays():
    out, cut = A.check(HARNESS, '{"status": "no_data", "error": "No dated news on ELMT in the last 90 days."}')
    assert cut == ["The Department of Defense holds no direct reported equity stake in the company."]
    assert "no direct reported equity stake" not in out
    assert "Its ties run through supply contracts" in out and "tungsten" in out


def test_a_payload_that_shows_the_stake_does_not_back_the_denial():
    ev = "2026-09-14: Department of War invests $450M in preferred equity, a stake of up to 19.9% (war.gov)"
    assert A.check(LIVE_10_28, ev)[1]


def test_a_denial_the_evidence_makes_is_kept():
    ev = "NEWS TODAY: the news search found no company news dated today; say so plainly"
    answer = "There is no company news dated today. The stock is down 3% with the sector."
    assert A.check(answer, ev) == (answer, [])
    ev = "Filings in the last year: none (no S-1, S-3 or 424B5 filings)"
    assert A.check("No S-3 or 424B5 filings in the last year.", ev)[1] == []


def test_ordinary_negatives_are_not_denials():
    for s in ("MU has no debt maturities until 2028.", "No bank note covers the name.",
              "The stock is not a buy here.", "It did not give guidance.",
              "Revenue did not grow last quarter."):
        assert A.denials(s) == [], s


def test_an_arrow_left_empty_goes():
    answer = "→ The stake was never announced.\n→ Shares are up 4% today."
    out, cut = A.check(answer, "")
    assert cut and out == "→ Shares are up 4% today."


def test_a_denial_at_the_end_of_an_evidence_sentence_counts():
    assert A.supported("stake", "The filing says the fund holds no equity stake.")
    assert A.supported("deal", "The company hasn't signed a deal.")


def test_a_denial_of_something_announced_is_read_whatever_the_thing_is():
    """2026-12-10 18:50: a member posted that a company was raising $70B in
    debt (CNBC had reported it was tapping the debt market for $70B to $80B),
    the asker asked whether that was announced, and the answer denied it from
    a news search that had returned only the company's earnings."""
    s = "No $70 billion debt raise was announced, total debt sits at **$57.2 billion** on the balance sheet."
    assert A.denials("→ " + s) == [(s, "announced")]
    ev = "2026-12-09: the company beat on EPS and raised its AI revenue outlook (PR Newswire). debt $57.2B"
    out, cut = A.check("→ **AVGO** reported Dec 9 after the close.\n\n→ " + s, ev)
    assert cut == [s] and out == "→ **AVGO** reported Dec 9 after the close."
    # evidence that says the same of the same verb backs it
    assert A.check(s, "The company said no debt offering has been announced.")[1] == []
    assert not A.supported("announced", "The $70 billion raise was announced on Thursday.")
    assert A.denials("No new buyback has been officially confirmed.")[0][1] == "confirmed"
    for ok in ("No changes were made to the outlook.", "No bank note covers the name.",
               "The raise was announced on Dec 9."):
        assert A.denials(ok) == [], ok
