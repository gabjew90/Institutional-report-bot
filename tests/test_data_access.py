"""What one /ask turn may read (data_access.py) and fetch
(discord_bot/public_fetch.py), 2026-12-15. The rules are in code, so the
tests write the SQL and the addresses a model could be talked into."""
import asyncio
import socket
import sqlite3
from types import SimpleNamespace as NS

import pytest

import data_access as D
from discord_bot import public_fetch as P

OPEN, SECRET = 10, 20


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "x.db")
    c = sqlite3.connect(p)
    c.executescript("""
        CREATE TABLE chat_messages (id INTEGER, channel_id INTEGER, author_username TEXT, content TEXT, posted_at TEXT);
        INSERT INTO chat_messages VALUES (1, 10, 'a', 'open words', '2026-12-01'), (2, 20, 'a', 'hidden words', '2026-12-01');
        CREATE TABLE user_profiles (user_id INTEGER, username TEXT, trader_score INTEGER, personal_ammo TEXT, profile_text TEXT);
        INSERT INTO user_profiles VALUES (1, 'a', 50, 'private', 'private');
        CREATE TABLE ask_bot_answers (id INTEGER, question TEXT);
        INSERT INTO ask_bot_answers VALUES (1, 'a member question');
        CREATE TABLE pdf_analyses (id INTEGER, pdf_file_id INTEGER, analysis_json TEXT);
        INSERT INTO pdf_analyses VALUES (1, 1, '{"k": [1, 2]}');
        CREATE VIEW latest_pdf_analyses AS SELECT * FROM pdf_analyses;
        CREATE VIEW around AS SELECT question FROM ask_bot_answers;""")
    c.commit()
    c.close()
    return p


@pytest.fixture(autouse=True)
def turn():
    token = D._visible.set(None)
    yield
    D._visible.reset(token)


def _rows(path, sql):
    conn = D.open_limited(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


@pytest.mark.parametrize("sql", [
    "SELECT question FROM ask_bot_answers",
    "SELECT COUNT(*) FROM ask_bot_answers",
    "SELECT 1 FROM around",
    "WITH x AS (SELECT question FROM ask_bot_answers) SELECT * FROM x",
    "WITH chat_messages AS (SELECT question FROM ask_bot_answers) SELECT * FROM chat_messages",
    "SELECT (SELECT question FROM ask_bot_answers)",
    "SELECT * FROM chat_messages WHERE content LIKE (SELECT question FROM ask_bot_answers)",
    "SELECT personal_ammo FROM user_profiles",
    "SELECT profile_text FROM user_profiles",
    "SELECT * FROM main.user_profiles",
    "WITH user_profiles AS (SELECT * FROM main.user_profiles) SELECT * FROM user_profiles",
    "SELECT sql FROM sqlite_master",
    "SELECT * FROM pragma_table_info('user_profiles')",
    "SELECT file FROM pragma_database_list",
    "ATTACH DATABASE ':memory:' AS z",
    "DELETE FROM chat_messages",
])
def test_a_statement_outside_the_documented_tables_is_refused(path, sql):
    with pytest.raises(sqlite3.Error):
        _rows(path, sql)


def test_the_documented_queries_still_run(path):
    assert _rows(path, "SELECT COUNT(*) FROM chat_messages") == [(2,)]
    assert _rows(path, "SELECT COUNT(*) FROM latest_pdf_analyses") == [(1,)]
    assert _rows(path, "SELECT username, trader_score FROM user_profiles") == [("a", 50)]
    assert _rows(path, "SELECT * FROM user_profiles") == [(1, "a", 50)]
    assert _rows(path, "SELECT j.value FROM latest_pdf_analyses p, json_each(p.analysis_json, '$.k') j") == [(1,), (2,)]
    assert _rows(path, "WITH t AS (SELECT strftime('%Y', posted_at) y, COUNT(*) n FROM chat_messages GROUP BY 1) "
                       "SELECT y, n FROM t") == [("2026", 2)]
    assert _rows(path, "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<3) SELECT MAX(i) FROM n") == [(3,)]


@pytest.mark.parametrize("sql", [
    "SELECT content FROM chat_messages", "SELECT m.content FROM chat_messages m JOIN chat_messages o ON o.id = m.id",
    "SELECT content FROM temp.chat_messages", "WITH t AS (SELECT content FROM chat_messages) SELECT * FROM t",
])
def test_a_channel_the_asker_cannot_see_is_in_no_result(path, sql):
    D._visible.set(frozenset({OPEN}))
    assert _rows(path, sql) == [("open words",)]
    D._visible.set(frozenset())
    assert _rows(path, sql) == []


def _guild(**visible):
    member = NS(guild_permissions=object())
    chans = [NS(id=int(i[1:]), permissions_for=lambda m, v=v: NS(view_channel=v)) for i, v in visible.items()]
    return NS(channels=chans, threads=[]), member


def test_the_visible_set_comes_from_discord_and_fails_closed():
    guild, member = _guild(c10=True, c20=False)
    D.set_for(guild, member)
    assert D._visible.get() == {10} and D.chat_clause() == " AND channel_id IN (10)"
    # nobody known, nothing cached, or a channel that cannot be judged: not shown
    broken = NS(channels=[NS(id=30, permissions_for=lambda m: 1 / 0)], threads=[])
    for g, m in ((None, None), (NS(channels=[]), member), (guild, NS()), (broken, member)):
        D.set_for(g, m)
        assert D._visible.get() == frozenset() and D.chat_clause() == " AND channel_id IN ()"


def test_the_limit_reaches_threads_and_does_not_leak_between_turns():
    async def turn(visible):
        D._visible.set(visible)
        await asyncio.sleep(0)
        return await asyncio.to_thread(D.chat_clause)

    async def go():
        return await asyncio.gather(*[asyncio.create_task(turn(h)) for h in (frozenset({20}), frozenset(), None)])
    assert asyncio.run(go()) == [" AND channel_id IN (20)", " AND channel_id IN ()", ""]
    assert D.chat_clause() == ""


def test_every_reader_of_message_text_applies_the_clause():
    """A new query that returns other members' words must carry the limit."""
    import inspect
    import db  # noqa: F401  the facade loads its parts in order
    import db_parts.chat as C
    for fn in (C.search_chat_messages_for_ask, C.chat_window, C.chat_mentions, C.get_recent_user_messages,
               C.find_user_messages_matching, C.get_recent_user_chat_trades, C.race_evidence):
        src = inspect.getsource(fn)
        reads = src.count("FROM chat_messages") + src.count("JOIN chat_messages")
        assert src.count("chat_clause(") == reads, fn.__name__


def test_both_ways_into_ask_set_the_limit():
    src = open("discord_bot/bot.py", encoding="utf-8").read()
    for call in ("data_access.set_for(interaction.guild, interaction.user)",
                 "data_access.set_for(message.guild, message.author)"):
        assert src.count(call) == 1
    assert "aiohttp.ClientSession(" not in src, "addresses from messages go through public_fetch"


# ------------------------------------------------------------------ links

@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
    "255.255.255.255", "::1", "::", "fd12:3456::1", "fe80::1%eth0", "ff02::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1",
    "64:ff9b::7f00:1", "2002:7f00:1::", "2001:0:1::1", "not an address",
])
def test_an_address_off_the_public_internet_is_refused(address):
    assert not P.is_public(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "140.82.112.3", "2606:4700::1111", "::ffff:8.8.8.8"])
def test_a_public_address_is_reached(address):
    assert P.is_public(address)


class _Resolver:
    """A name that resolves to the local machine."""

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [{"hostname": host, "host": "127.0.0.1", "port": port, "family": socket.AF_INET, "proto": 0, "flags": 0}]

    async def close(self):
        pass


def test_no_route_to_a_private_server(monkeypatch):
    """A real local server: reached directly, through a name that resolves
    to it, and through a redirect, it never sees a request."""
    from aiohttp import web
    hits = []

    async def go():
        async def secret(request):
            hits.append(request.path)
            return web.Response(text="internal")
        app = web.Application()
        app.router.add_get("/{p:.*}", secret)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]

        async def redirector(request):
            raise web.HTTPFound(f"http://127.0.0.1:{port}/from-redirect")
        out = []
        for url, resolver in ((f"http://127.0.0.1:{port}/direct", None), (f"http://localhost:{port}/name", None),
                              (f"http://[::ffff:127.0.0.1]:{port}/mapped", None),
                              (f"http://public.example:{port}/rebound", _Resolver())):
            async with P.session() as s:
                if resolver:
                    s._connector._resolver = resolver
                try:
                    async with s.get(url) as r:
                        out.append(r.status)
                except Exception as e:
                    out.append(type(e).__name__)
        # the redirecting server counts as public, its target does not
        app2 = web.Application()
        app2.router.add_get("/", redirector)
        runner2 = web.AppRunner(app2)
        await runner2.setup()
        site2 = web.TCPSite(runner2, "127.0.0.1", 0)
        await site2.start()
        port2 = site2._server.sockets[0].getsockname()[1]
        calls = []
        real = P.is_public
        monkeypatch.setattr(P, "is_public", lambda a: (calls.append(a), len(calls) == 1 or real(a))[1])
        async with P.session() as s:
            try:
                async with s.get(f"http://127.0.0.1:{port2}/") as r:
                    out.append(r.status)
            except Exception as e:
                out.append(type(e).__name__)
        await runner.cleanup()
        await runner2.cleanup()
        return out, calls
    out, calls = asyncio.run(go())
    assert hits == [] and not any(isinstance(x, int) for x in out), out
    assert len(calls) == 2, "the redirect opened a second connection and it was checked"


# ---- the trade log without its results (2026-12-31) ------------------------

def _trade_conn(tmp_path):
    p = tmp_path / "t.db"
    c = sqlite3.connect(p)
    c.executescript("""
        CREATE TABLE analyst_trades (id INTEGER PRIMARY KEY, posted_at TEXT, author TEXT, author_id INTEGER,
            caller TEXT, tracking_mode TEXT, is_trade INTEGER, action TEXT, ticker TEXT, contract_type TEXT,
            strike REAL, expiry TEXT, price REAL, gain_pct REAL, inferred_status TEXT, gemini_json TEXT,
            expiry_close REAL);
        INSERT INTO analyst_trades (posted_at, author, author_id, is_trade, action, ticker, price, gain_pct)
        VALUES ('2026-12-01', 'x', 7, 1, 'open', 'XYZ', 1.5, NULL), ('2026-12-02', 'x', 7, 1, 'close', 'XYZ', 9.9, 560);
    """)
    c.commit()
    c.close()
    return str(p)


def test_the_models_sql_sees_history_and_no_results(tmp_path):
    conn = D.open_limited(_trade_conn(tmp_path))
    rows = [tuple(r) for r in conn.execute(
        "SELECT author, action, ticker, entry_price FROM analyst_trades ORDER BY id")]
    # an entry's price is history. An exit's is half a result
    assert rows == [("x", "open", "XYZ", 1.5), ("x", "close", "XYZ", None)]
    cols = [d[0] for d in conn.execute("SELECT * FROM analyst_trades").description]
    assert set(cols) == set(D.TRADE_COLUMNS) | {"entry_price"}
    for col in ("gain_pct", "price", "inferred_status", "gemini_json", "expiry_close"):
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(f"SELECT {col} FROM analyst_trades").fetchall()
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("SELECT * FROM trade_scoreboard").fetchall()


def test_sql_that_asks_for_a_result_is_told_where_results_are():
    for q in ("SELECT AVG(gain_pct) FROM analyst_trades", "select * from trade_scoreboard",
              "SELECT author, price FROM analyst_trades_real WHERE action='close'"):
        assert "lookup_trade_log" in D.trade_result_error(q), q
    for q in ("SELECT ticker, entry_price FROM analyst_trades WHERE action='open'",
              "SELECT content FROM chat_messages WHERE content LIKE '%price%'"):
        assert D.trade_result_error(q) is None, q
