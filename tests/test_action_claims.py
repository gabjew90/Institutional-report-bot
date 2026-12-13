"""No reminder, timer or ping capability: never claim one (2026-10-08 audit)."""
from discord_bot import action_claims as A


def test_reminder_requests_get_the_honest_answer():
    for q in ("remind me to ping Wock in 2h13m", "can you remind me tomorrow to sell",
              "set a timer for 10 min", "ping BK in an hour"):
        assert A.guard("stopwatch is running.", q) == (A.HONEST_LINE, True), q


def test_a_claimed_ping_is_replaced():
    assert A.guard("consider wock officially pinged.", "you never sent me a reminder")[1]


def test_ordinary_answers_are_untouched():
    for q, a in (("who pinged me earlier", "BK pinged you at 3 PM about NVDA."),
                 ("whats NVDA at", "NVDA is at 180"),
                 ("remind me what you said about MU", "You said MU earnings are the 17th.")):
        assert A.guard(a, q) == (a, False), q


def test_questions_about_pings_and_dates_are_not_requests():
    for q in ("why did BK ping me in general?", "remind me when NVDA reports", "tell me when NVDA reports"):
        assert A.guard("BK pinged you about NVDA; NVDA reports Nov 19.", q)[1] is False, q
    assert A.guard("ok", "can you remind me to sell at 2")[1]


def test_a_request_to_be_told_when_something_happens_keeps_its_answer_under_one_line():
    # audit run 17 A2: "tell me as soon as avgo reports" got the rundown and no word of the request
    answer = "→ **AVGO** reports Thu Dec 10 after the close."
    for q in ("tell me as soon as avgo reports", "remind me when avgo reports", "let me know when nvda drops",
              "can you let me know once the fed decides", "avgo tonight. tell me the second it reports",
              "give me a heads up when spy breaks 700"):
        assert A.asks_notice(q) and A.is_reminder_request(q), q
        assert A.guard(answer, q) == (answer, False), q
        out, added = A.notify_first(answer, q)
        assert added and out == A.NOTIFY_LINE + "\n\n" + answer, q
    # the line is added once, and never to the honest answer
    assert A.notify_first(A.NOTIFY_LINE + "\n\n" + answer, "tell me as soon as avgo reports")[1] is False
    assert A.notify_first(A.HONEST_LINE, "tell me as soon as avgo reports")[1] is False
    # a claim under such a request is still replaced
    assert A.guard("I'll ping you the second it drops.", "tell me as soon as avgo reports") == (A.HONEST_LINE, True)


def test_a_question_that_only_reads_like_one_gets_no_line():
    for q in ("tell me when nvda reports", "tell me when to sell", "remind me what you said about MU",
              "let me know if nvda is a buy", "what happens once the fed cuts", "who told BK when to sell",
              "remind me to sell at 2"):
        assert A.notify_first("→ answer.", q) == ("→ answer.", False), q
