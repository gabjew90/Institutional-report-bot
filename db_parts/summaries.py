"""Cross-table summaries and reports that read several families at once.

Moved verbatim from db.py on 2026-09-01. Every reference to a db.py
function goes through `_db.<name>` so the facade stays the single
patch point and the thread-local connection model lives in db.py.
"""
import logging

import db as _db  # noqa: E402

log = logging.getLogger("db")


# Backwards-compat alias — existing call sites pass no caller and expect
# the legacy (Abe-only-era) global tally. Going forward, prefer
# compute_caller_win_loss_summary(caller='abe') so the intent is explicit.
def compute_abe_win_loss_summary(days: int = 30) -> dict:
    return _db.compute_caller_win_loss_summary(days=days, caller="abe")


def format_analyst_trades_for_context(
    hours: int = 168,
    limit: int = 30,
    caller: str | None = None,
    display: str | None = None,
    tracking_mode: str | None = "caller",
    kind: str = "all",
) -> str:
    """Render the last N hours of trade-tagged rows as a context block for /ask.

    Intentionally OMITS captions and notes — we don't want the bot to quote
    the caller verbatim. The bot gets ticker/strike/expiry/action/gain only,
    and must paraphrase if the user asks "what did he say."

    When `caller` is set, restricts rows + headers to that caller. `display`
    is the human-readable name for headers (defaults to caller.title()).
    None for both = legacy global behavior (kept for backwards compat,
    but the /ask builder always passes both for hard separation).

    `kind` ∈ {"all", "recent", "open", "tally"}:
      - "all" (default) emits RECENT + OPEN + TALLY. Preserves legacy
        early-return: if no recent rows, returns "" even if positions
        or tally would otherwise emit.
      - "recent" emits only the RECENT TRADES block.
      - "open" emits only the CURRENTLY OPEN POSITIONS block.
      - "tally" emits only the W/L TALLY block.
    Any other value raises ValueError.

    Returns "" when there are no trade rows in the window AND kind="all" —
    caller can omit the block entirely.
    """
    if kind not in ("all", "recent", "open", "tally"):
        raise ValueError(
            f"kind must be one of: all, recent, open, tally; got {kind!r}"
        )

    display_name = display or (caller.title() if caller else "Abe")
    header_prefix = display_name.upper()
    out_lines: list[str] = []

    # RECENT TRADES block
    if kind in ("all", "recent"):
        rows = _db.get_recent_analyst_trades(
            hours=hours, limit=limit, caller=caller, tracking_mode=tracking_mode,
        )
        if not rows:
            # Legacy quirk: kind='all' early-returns '' when no recent rows,
            # even if positions/tally would otherwise emit. Preserved so the
            # existing prompt-assembly call site (which checks
            # `if analyst_block:` before appending) keeps its behavior.
            # kind='recent' alone just emits no RECENT block and falls through
            # — but with no other blocks gated in (kind != all), the final
            # join is "".
            if kind == "all":
                return ""
        else:
            out_lines.append(
                f"{header_prefix}'S RECENT TRADES (last {hours // 24} days, "
                f"auto-logged from his alerts channel — for context only, "
                f"don't quote captions; he didn't share them with you):"
            )
            # Whether an open was ever exited is read from the positions
            # (analyst_log/positions.py), never from the row's own mark: on
            # 2026-11-11 this block printed "[expired, no close alert]" on
            # an open directly above its logged close.
            from analyst_log import positions as _P
            _pos_of = _P.position_of(_P.build(rows))
            # Newest first per get_recent_analyst_trades; reverse so the trader
            # reads them chronologically.
            for r in reversed(rows):
                ticker = r.get("ticker") or "?"
                ct = (r.get("contract_type") or "").lower()
                ct_suffix = {"call": "C", "put": "P"}.get(ct, "")
                strike = r.get("strike")
                strike_str = (
                    f"{int(strike) if strike == int(strike) else strike}"
                    if strike is not None else "?"
                )
                expiry = r.get("expiry") or ""
                exp_short = expiry[5:] if len(expiry) >= 10 else expiry  # MM-DD
                action = (r.get("action") or "?").lower()
                # Display rule (mirrors the live announce-line rule):
                # opens/adds carry @price; closes/trims carry (±gain%).
                # 0-values treated as missing (model sentinel, not real data).
                gain = r.get("gain_pct")
                price = r.get("price")
                try:
                    price_f = float(price) if price is not None else None
                except (TypeError, ValueError):
                    price_f = None
                try:
                    gain_f = float(gain) if gain is not None else None
                except (TypeError, ValueError):
                    gain_f = None
                suffix_str = ""
                if action in ("open", "add") and price_f and price_f != 0:
                    suffix_str = f" @{price_f:.2f}"
                elif action in ("close", "trim") and gain_f is not None and gain_f != 0:
                    suffix_str = f" ({gain_f:+.1f}%)"
                posted_at = (r.get("posted_at") or "")[:16].replace("T", " ")

                # Surface inferred-status tags so the bot doesn't claim phantom
                # holdings or fabricate entries that aren't in the log.
                status_tag = ""
                status = r.get("inferred_status")
                _p = _pos_of.get(int(r["id"])) if r.get("id") is not None else None
                if action in ("open", "add"):
                    if _p is not None and _p["status"] == "expired_no_exit":
                        status_tag = " [expired — no close alert]"
                elif status == "close_without_open" and (_p is None or _p["entry"] is None):
                    status_tag = " [exit only — no logged entry]"

                out_lines.append(
                    f"- {posted_at} — {action} {ticker} "
                    f"{strike_str}{ct_suffix} {exp_short}{suffix_str}{status_tag}"
                )

    # CURRENTLY OPEN POSITIONS block
    if kind in ("all", "open"):
        positions = _db.get_current_analyst_positions(
            caller=caller, tracking_mode=tracking_mode,
        )
        if positions:
            if out_lines:
                out_lines.append("")
            out_lines.append(
                f"{header_prefix}'S CURRENTLY OPEN POSITIONS "
                f"(sorted by closest expiry first):"
            )
            for p in positions[:20]:
                ticker = p.get("ticker") or "?"
                ct = (p.get("contract_type") or "").lower()
                ct_suffix = {"call": "C", "put": "P"}.get(ct, "")
                strike = p.get("strike")
                strike_str = (
                    f"{int(strike) if strike == int(strike) else strike}"
                    if strike is not None else "?"
                )
                expiry = p.get("expiry") or ""
                exp_short = expiry[5:] if len(expiry) >= 10 else expiry
                # Display rule: open positions show @entry_price (the original
                # open's price), NOT the last gain pill. Gain% is a closure
                # signal — meaningless mid-flight on an open position.
                # 0-values treated as missing.
                entry_price = p.get("entry_price")
                price_str = ""
                try:
                    ep_f = float(entry_price) if entry_price is not None else None
                except (TypeError, ValueError):
                    ep_f = None
                if ep_f and ep_f != 0:
                    price_str = f" @{ep_f:.2f}"
                out_lines.append(
                    f"- {ticker} {strike_str}{ct_suffix} {exp_short}{price_str}"
                )

    # W/L TALLY block
    # Surface authoritative numbers so the bot doesn't have to recompute on
    # every "what's his win rate?" question. Convention: expirations-without-
    # close count as losses (callers rarely screenshot losers; they leak out
    # as expired open/add rows tagged `expired_unknown`).
    if kind in ("all", "tally"):
        wl = _db.compute_caller_win_loss_summary(
            days=30, caller=caller, tracking_mode=tracking_mode,
        )
        if wl["decided"] > 0:
            if out_lines:
                out_lines.append("")
            out_lines.append(
                f"{header_prefix}'S W/L TALLY (last {wl['days']}d — "
                f"expirations-without-close counted as L):"
            )
            out_lines.append(
                f"- **{wl['wins']}W / {wl['total_losses']}L** "
                f"(documented: {wl['losses_documented']}L, "
                f"silent expiry: {wl['losses_silent_expiry']}L)"
            )
            out_lines.append(
                f"- Win rate: {wl['win_rate_pct']}% on {wl['decided']} decided trades"
            )
            out_lines.append(
                f"- A trade counts once however many exits it had. {wl.get('callout_wins', 0)} of the wins "
                f"had an entry posted before the exit.")
            unknown = wl.get("flat", 0) + wl.get("unsettled", 0) + wl.get("sold_in_part", 0)
            if unknown:
                out_lines.append(
                    f"- {unknown} more have no known result (an exit with no gain, or exits that "
                    f"disagree; position sizes are not logged): in no rate.")
            if wl.get("silent_expiry_worthless") or wl.get("silent_expiry_in_money"):
                # the contract's value at expiry, not a result he posted
                out_lines.append(
                    f"- Of the silent expiries, {wl['silent_expiry_worthless']} contracts finished "
                    f"worthless at expiry and {wl['silent_expiry_in_money']} finished in the money "
                    f"(from the underlying's close on expiry day). Whether he held them is not logged.")
            if wl.get("shown_up_no_exit"):
                # a screenshot of the position held at a gain is not an
                # exit (exit_evidence.py, owner 2026-12-01)
                out_lines.append(
                    f"- {wl['shown_up_no_exit']} more positions were shown on a screenshot at a gain "
                    f"and expired with no exit posted: neither wins nor losses, in no rate.")
            if wl["avg_win_pct"] is not None:
                out_lines.append(f"- Avg win: {wl['avg_win_pct']:+.1f}%")
            if wl["avg_loss_pct"] is not None:
                out_lines.append(f"- Avg documented loss: {wl['avg_loss_pct']:+.1f}%")
            ev = wl.get("everywhere")
            if ev and (ev["wins"], ev["losses"]) != (wl["wins"], wl["losses_documented"]):
                # The tally above is the alerts. His results posted in the
                # main chat are his too (2026-11-19: BK was given "40% win
                # rate" from 10 alerts on a day his rows held 60 winning
                # closes).
                out_lines.append(
                    f"- In every channel he posts in, alerts included: {ev['wins']} winning "
                    f"trades, {ev['losses']} losing, {ev['expired_no_exit']} positions opened "
                    f"and expired with no exit posted. Say which of the two records a figure "
                    f"is from.")

            # Specific trade lists — so the bot doesn't fabricate which
            # tickers were wins vs silent-expiry losses when asked for the
            # breakdown. Each contract rendered as TICKER STRIKE(C/P) MM-DD.
            def _fmt_contract(r: dict) -> str:
                tk = r.get("ticker") or "?"
                ct = (r.get("contract_type") or "").lower()
                ct_suffix = {"call": "C", "put": "P"}.get(ct, "")
                strike = r.get("strike")
                strike_str = (
                    f"{int(strike) if strike == int(strike) else strike}"
                    if strike is not None else "?"
                )
                expiry = r.get("expiry") or ""
                exp_short = expiry[5:] if len(expiry) >= 10 else expiry
                return f"{tk} {strike_str}{ct_suffix} {exp_short}"

            def _money(t: dict) -> str:
                """The logged entry and exit and what one contract made.
                A dollar question is answered from these, never from an
                assumed price (2026-11-11: "2 contracts of every trade"
                was priced at an invented $3.25 average entry)."""
                ep, xp, usd = t.get("entry_price"), t.get("exit_price"), t.get("usd_per_contract")
                if not ep:
                    return ", entry price not logged"
                bits = f", entry {ep:.2f}"
                if xp:
                    bits += f", exit {xp:.2f}"
                if usd is not None:
                    bits += f", {'+' if usd >= 0 else '-'}${abs(usd):,.0f} per contract"
                return bits

            def _gain(w: dict) -> str:
                if w.get("gain_pct") is not None:
                    return f" ({w['gain_pct']:+.1f}%)"
                lo, hi = w.get("gain_range") or (None, None)
                return "" if lo is None else (
                    f" (sold in parts, exits from {lo:+.1f}% to {hi:+.1f}%, overall % unknown)")

            if wl.get("win_trades"):
                out_lines.append("- Winning trades (specific contracts):")
                for w in wl["win_trades"][:25]:
                    gain_str = _gain(w)
                    out_lines.append(f"  · {_fmt_contract(w)}{gain_str}{_money(w)}")
            if wl.get("loss_trades"):
                out_lines.append("- Losing trades (specific contracts):")
                for w in wl["loss_trades"][:25]:
                    gain_str = _gain(w)
                    out_lines.append(f"  · {_fmt_contract(w)}{gain_str}{_money(w)}")
            if wl.get("silent_expiry_trades"):
                out_lines.append(
                    "- Silent-expiry losses (opened, expired, no trim or close "
                    "ever posted; outcome unknown, counted as L):"
                )
                for s in wl["silent_expiry_trades"][:25]:
                    ep = s.get("entry_price")
                    cost = (f", entry {ep:.2f} (${ep * 100:,.0f} per contract at risk)"
                            if ep else ", entry price not logged")
                    out_lines.append(f"  · {_fmt_contract(s)}{cost}")

    return "\n".join(out_lines)


def recompute_trader_ranks_on_profiles() -> None:
    """DEPRECATED — no-op kept for backward compat. trader_rank is
    computed on-read via get_global_trader_ranks() now. The
    user_profiles.trader_rank column is dead storage; ignore values
    you see there from older deploys.
    """
    return  # no-op


def append_ask_interaction(
    *,
    asker_display_name: str,
    asker_username: str,
    channel_name: str,
    question: str,
    answer: str,
    full_prompt: str | None = None,
    interaction_type: str = "gemini",
    tool_trace: list[dict] | None = None,
    raw_answer: str | None = None,
    meta: dict | None = None,
) -> str | None:
    """Append one /ask interaction to today's local log file. Returns the
    log file path (so a caller can later commit it to GitHub), or None on
    any write failure (logged via standard logging — non-fatal).

    Layout: one markdown file per UTC date under settings.pdf_download_dir's
    sibling `/data/ask-logs/` directory. Newest entries are appended at
    the bottom; chronological order preserved. Each entry has:

      ## <UTC timestamp>
      **Asker:** display_name (`username`) in #channel
      **Q:** <question (post-reply-resolution, what gets appended after
              the separator in the actual prompt)>
      **A:**
      <answer text>
      <details><summary>Full prompt sent to Gemini</summary>
      <full augmented user_content — profiles + analyst + chat-context +
       separator + question — exactly the string fed to Gemini>
      </details>
      ---

    `full_prompt` is optional — when None we skip the collapsible block.
    When provided, it's the literal `user_content` string built by
    `_answer_with_gemini` (after `"\n\n".join(sections)`). Gives
    forensic visibility into what the bot ACTUALLY saw — WHO'S TALKING
    profiles, [YOU said earlier]: echoes in recent chat, analyst trade
    logs, etc. — beyond just the question text.

    Completeness extensions (2026-06-10 — the QC grader was producing
    false FAILs because the log showed neither tool activity nor the
    raw model output, so tool-grounded answers looked fabricated):
      - `interaction_type`: "gemini" (full path) | "short_circuit_chat_count"
        (before 2026-10-28: "short_circuit_slur_count" and
        "short_circuit_message_count") | "quota_capped" | "failed".
        Rendered as a tag line so QC sees the FULL record, not just the
        Gemini path.
      - `tool_trace`: compact list of {tool, args, status, result_chars}
        for every tool call the model made — rendered as a TOOLS table.
      - `raw_answer`: the model's output BEFORE voice-lint cleanup /
        retries rewrote it. Only rendered (collapsed) when it differs
        from the posted answer.

    Used by the scheduler's `_ask_log_publish_job` to push the daily files
    to GitHub (pulse-data branch) for browseable QC. Doesn't write to the
    DB — pure file append. The lightweight ask_queries table still gets a
    row separately for quota tracking.
    """
    import logging as _logging
    from pathlib import Path as _Path
    from datetime import datetime, timezone
    _log = _logging.getLogger(__name__)
    try:
        now = datetime.now(timezone.utc)
        date_str = now.strftime("%Y-%m-%d")
        ts_str = now.strftime("%Y-%m-%d %H:%M:%S UTC")

        # /data/ask-logs/ — sibling of /data/pdfs, on the same Railway volume
        from config import settings as _settings
        base_dir = _Path(_settings.pdf_download_dir).resolve().parent
        log_dir = base_dir / "ask-logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{date_str}.md"

        # Header on first write of the day
        is_new = not log_path.exists()
        asker_label = asker_display_name or asker_username or "?"
        if (
            asker_username
            and asker_display_name
            and asker_display_name.lower() != asker_username.lower()
        ):
            asker_label = f"{asker_display_name} (`{asker_username}`)"

        # Truncate stupendously long Q/A to keep the daily file scannable.
        # The Q passed in here is the question text after reply/forward
        # resolution — bracketed [MESSAGE BEING REPLIED TO] block + the
        # user's typed text. 1500 chars would routinely chop the user's
        # text off — bump to match the answer side.
        def _clip(s: str, limit: int = 12000) -> str:
            s = (s or "").strip()
            return s if len(s) <= limit else s[:limit] + "\n\n_…(truncated)_"

        # full_prompt is the FULL user_content sent to Gemini. Cap higher
        # (40k) so profiles + recent chat + analyst blocks all survive.
        # Above that we tail-truncate; the missing tail is almost always
        # historical recent-chat which is the least valuable forensically.
        def _clip_prompt(s: str, limit: int = 40000) -> str:
            s = (s or "").strip()
            if len(s) <= limit:
                return s
            return s[:limit] + "\n\n_…(prompt truncated for log readability)_"

        # Markdown collapsible <details> block — GitHub + most viewers
        # render the summary and hide the body until clicked. Keeps the
        # log skimmable while preserving full forensic fidelity. The
        # fenced code block inside uses ```text to suppress markdown
        # interpretation of any [tags] / **emphasis** inside the prompt.
        if full_prompt:
            prompt_section = (
                "<details>\n"
                f"<summary>📋 Full prompt sent to Gemini "
                f"({len(full_prompt):,} chars — profiles + analyst + "
                f"recent chat + question)</summary>\n\n"
                "```text\n"
                f"{_clip_prompt(full_prompt)}\n"
                "```\n"
                "</details>\n\n"
            )
        else:
            prompt_section = ""

        # Interaction-type tag — only rendered for non-default types so
        # existing Gemini-path entries keep their familiar shape.
        type_line = (
            f"**Type:** `{interaction_type}`\n\n"
            if interaction_type and interaction_type != "gemini" else ""
        )

        # Route/grounding/guard audit stamp (2026-07-09) — one line per
        # entry so QC reads decisions directly instead of inferring them
        # from the presence of Sources/hedges. Railway logs rotate away
        # in ~1 hour; this file is the durable audit record. Rendered
        # only when the caller passed meta (the full Gemini path).
        meta_line = ""
        # what each Gemini call of the turn used (2026-12-30)
        tokens_line = (f"**Tokens:** {meta['tokens']}\n\n"
                       if meta and meta.get("tokens") else "")
        if meta and set(meta) != {"tokens"}:
            try:
                bits = []
                if meta.get("route"):
                    bits.append(
                        f"`{meta['route']}/{meta.get('kind', '?')}`"
                    )
                # The router's shape, read by scripts/ask_scoreboard.py
                # (2026-10-28). Before this date the scoreboard re-runs
                # the router on the logged question instead.
                if meta.get("route_shape"):
                    bits.append(f"shape: {meta['route_shape']}")
                # why the router chose it; "reader: ..." when the model's
                # reading of the question replaced the patterns' route
                if meta.get("route_reason"):
                    bits.append(f"reason: {meta['route_reason']}")
                if "grounded" in meta:
                    n_src = meta.get("sources") or 0
                    bits.append(
                        f"grounded ✅ ({n_src} source"
                        f"{'s' if n_src != 1 else ''})"
                        if meta["grounded"] else "ungrounded"
                    )
                if meta.get("ground_retry"):
                    bits.append(f"retry: {meta['ground_retry']}")
                if meta.get("filter_retry"):
                    bits.append(f"filter-retry: {meta['filter_retry']}")
                # Why .text came back empty, and whether the retry saved
                # it. Without these an entry that shipped a fallback
                # wrapper looked exactly like one that answered badly
                # (2026-09-07).
                if meta.get("empty"):
                    bits.append(f"empty: {meta['empty']}")
                if meta.get("empty_retry"):
                    bits.append(f"empty-retry: {meta['empty_retry']}")
                if meta.get("images"):
                    bits.append(f"images: {meta['images']}")
                if meta.get("retry_calls"):
                    bits.append(f"retry-calls: {meta['retry_calls']}")
                if meta.get("latency_s") is not None:
                    bits.append(f"{meta['latency_s']}s")
                guards = meta.get("guards") or []
                bits.append(
                    "guards: " + (", ".join(guards) if guards else "—")
                )
                meta_line = "**Route:** " + " · ".join(bits) + "\n\n"
                # where each figure, denial and quote came from
                # (discord_bot/answer_trace.py, read by scripts/ask_trace.py)
                if meta.get("trace"):
                    meta_line += f"**Trace:** {meta['trace']}\n\n"
                # what the chart shows (discord_bot/chart_tool.py)
                if meta.get("chart_line"):
                    meta_line += f"**Chart:** {meta['chart_line']}\n\n"
            except Exception:
                meta_line = ""

        # Tool trace table — one row per tool call the model made.
        tools_section = ""
        if tool_trace:
            rows = []
            for t in tool_trace[:12]:
                args_s = ", ".join(
                    f"{k}={v}" for k, v in (t.get("args") or {}).items()
                )[:120]
                rows.append(
                    f"| {t.get('tool', '?')} | {args_s or '—'} | "
                    f"{t.get('status', '?')} | "
                    f"{t.get('result_chars', '?')} |"
                )
            tools_section = (
                "**Tools called:**\n\n"
                "| tool | args | status | result chars |\n"
                "|---|---|---|---|\n"
                + "\n".join(rows) + "\n\n"
            )
            # What each tool returned, clipped (2026-10-10 audit: checking
            # a fantasy answer's numbers needed a replay of the question).
            excerpts = [t for t in tool_trace[:12] if t.get("excerpt")]
            if excerpts:
                tools_section += (
                    "<details>\n<summary>🧾 Tool results (first "
                    "1,500 chars each)</summary>\n\n"
                    + "".join(
                        # four backticks: a result may quote ``` itself
                        f"**{t.get('tool', '?')}**\n\n````json\n"
                        f"{_clip(t['excerpt'], 1600)}\n````\n\n"
                        for t in excerpts)
                    + "</details>\n\n")

        # Raw-answer block — only when cleanup/retries actually changed
        # the output, so the log shows ground truth without doubling
        # every entry.
        raw_section = ""
        if raw_answer and raw_answer.strip() and \
                raw_answer.strip() != (answer or "").strip():
            raw_section = (
                "<details>\n"
                "<summary>🔧 Raw model output (before voice-lint / "
                "retry rewrites)</summary>\n\n"
                "```text\n"
                f"{_clip(raw_answer, 8000)}\n"
                "```\n"
                "</details>\n\n"
            )

        # What the repetition check fired on. The retry and the strip
        # replace it before the raw snapshot above is taken, so until
        # 2026-11-13 the log could not show whether a firing was a loop
        # or a correct answer. Left out when that text was posted as it
        # was (`repetition-shipped`): the raw block already is it.
        rep_section = ""
        rep_original = ((meta or {}).get("repetition_original") or "").strip()
        if rep_original and rep_original != (raw_answer or "").strip():
            rep_section = (
                "<details>\n"
                "<summary>Answer the repetition check fired on</summary>\n\n"
                # four backticks: the answer may carry a ``` block itself
                "````text\n"
                f"{_clip(rep_original, 8000)}\n"
                "````\n"
                "</details>\n\n"
            )

        entry = (
            (f"# /ask interactions — {date_str}\n\n" if is_new else "")
            + f"## {ts_str}\n\n"
            f"**Asker:** {asker_label} in #{channel_name or '(unknown)'}\n\n"
            f"{type_line}"
            f"{meta_line}{tokens_line}"
            f"**Q:** {_clip(question)}\n\n"
            "**A:**\n\n"
            f"{_clip(answer)}\n\n"
            f"{tools_section}"
            f"{raw_section}"
            f"{rep_section}"
            f"{prompt_section}"
            "---\n\n"
        )
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(entry)
        return str(log_path)
    except Exception as e:
        _log.warning(f"append_ask_interaction failed (non-fatal): {e}")
        return None


def _reorder_profile_for_roast_attention(text: str) -> str:
    """Injection-time section reorder (2026-07-10). Stored profiles put
    'Recent trades' ABOVE 'Recent personal life', so the model reads
    money-loss material before it ever reaches the personal color — and
    roasts accordingly ('lame and repetitive', user feedback). At
    injection, personal life now precedes trades: Personality → Voice →
    Retarded takes → Recent personal life → Recent trades. This is the
    tendency-level fix; the prompt hierarchy and the P&L-monotone guard
    are the rule and the floor. Storage format unchanged; returns input
    untouched when either section is missing or already ordered."""
    if (not text or "**Recent trades.**" not in text
            or "**Recent personal life.**" not in text):
        return text
    parts = [p for p in _db._PROFILE_SECTION_SPLIT_RE.split(text) if p.strip()]
    idx_tr = next((i for i, s in enumerate(parts)
                   if s.lstrip().startswith("**Recent trades.**")), None)
    idx_pl = next((i for i, s in enumerate(parts)
                   if s.lstrip().startswith("**Recent personal life.**")),
                  None)
    if idx_tr is None or idx_pl is None or idx_pl < idx_tr:
        return text
    parts[idx_tr], parts[idx_pl] = parts[idx_pl], parts[idx_tr]
    return "\n\n".join(p.strip() for p in parts)


def format_user_profiles_for_context(
    user_ids: list[int],
    *,
    max_chars: int = _db._PROFILES_BLOCK_BUDGET_CHARS,
    max_users: int = _db._PROFILES_BLOCK_MAX_USERS,
) -> str:
    """Render a "WHO'S TALKING" block for the given user_ids. Skips users
    with no profile (lurkers, new joiners). Returns "" when nobody on the
    list has been profiled.

    Budget-aware (fix #4): caps total block at `max_chars` (~18KB) and
    user count at `max_users` (15). When the candidate list exceeds
    either, profiles are prioritized by message_count_at_update DESC
    (most-active members first) so the heaviest yappers — who are most
    likely the subjects/askers — never get cut. Low-activity profiles
    drop from the tail when budget gets tight.

    Header: `- **DisplayName** (username, <@user_id>): <metrics>: <text>`.
    Metrics inline: the global racism-rank with its 30-day counts
    (db.race_board) and the global trader rank with the documented
    ledger line.

    Also injects up to 3 slur_examples and 3 trader_examples per user
    so the bot has actual recent quotes/moments to draw on for Type 3
    clapbacks and trader-rank discussions, not just the prose profile.
    """
    import json as _json
    profiles = _db.get_profiles_for_users(user_ids)
    if not profiles:
        return ""

    # Racism standing is the global board (2026-09-26): race-edged
    # messages over the last 30 days, db.race_board. It replaced a
    # conversation-scoped ordering of the LLM-judged racial_humor_score,
    # whose scope the bot kept misreporting as global and whose number
    # moved 10 -> 92 in two days for one member.
    try:
        race = _db.race_board()
        race_rows = {r["user_id"]: r for r in race["rows"]}
    except Exception as e:
        log.warning(f"race board failed (non-fatal): {e}")
        race, race_rows = None, {}

    # trader_rank — GLOBAL ordering across ALL profiled users (not
    # scoped to this conversation). Computed on-read via
    # get_global_trader_ranks() — see that function's docstring for
    # the deprecation note on the stored trader_rank column.
    trader_rank_by_uid, trader_rank_total = _db.get_global_trader_ranks()

    # Budget enforcement (fix #4): prioritize most-active members so the
    # heaviest yappers — most likely subjects/askers — never get cut.
    # Tail-truncate when total budget exceeded.
    profile_items = sorted(
        profiles.items(),
        key=lambda kv: -(kv[1].get("message_count_at_update") or 0),
    )[:int(max_users)]

    lines = [
        "WHO'S TALKING (background on people active in this conversation):",
    ]
    running_chars = len(lines[0])
    truncated = 0
    for uid, p in profile_items:
        dn = p.get("display_name") or p.get("username") or f"user_{uid}"
        uname = p.get("username") or ""
        # The name stored at the last rebuild can be months old: use the
        # member's latest chat name and keep the old one as a pointer
        # (2026-10-08 audit: a May display name still headed the profile
        # in October).
        current = _latest_display_name(uid)
        renamed_from = ""
        if current and current != dn:
            renamed_from, dn = dn, current
        # No per-profile truncation. The total-block budget below
        # (running_chars > max_chars → omit this profile) provides
        # the only cap. New 5-section profiles average 3000-3500
        # chars; the previous 2500-char per-profile clip was
        # silently dropping the Recent personal life section.
        # With WHO'S TALKING scoped to asker + mentions + reply/
        # forward authors (typically 1-3 profiles), the 18K budget
        # comfortably fits full profile_text for all of them.
        text = _db._reorder_profile_for_roast_attention(
            (p.get("profile_text") or "").strip()
        )
        mention = f"<@{uid}>"
        # What the room calls them (2026-09-24), so "kyle" in the chat or
        # in a draft resolves to this dossier. Inside the name
        # parentheses, not the italic metrics: aliases carry underscores
        # (ry_bry, nft_spaceman), which ended the `_..._` span early and
        # broke _PROFILE_METRICS_RE, so lean mode stopped dropping the
        # racism bit for those members (2026-09-24 review).
        also = _also_called(uid, dn, uname)
        if renamed_from:
            also += f"; profile written under the name {renamed_from}"
        if uname and uname.lower() != dn.lower():
            ident = f"**{dn}** ({uname}, {mention}{also})"
        else:
            ident = f"**{dn}** ({mention}{also})"

        # Ranks inline, each with the counts behind it.
        #
        # The rationales are NOT injected (2026-09-19). Both are written
        # to justify a score: `racism_rationale` in trust-and-safety
        # register ("anchored by casual bigotry and stereotyping dropped
        # directly into chat"), `trader_rationale` as a character sketch
        # ("high-octane options degen who full-ports into deep OTM index
        # contracts"). Injected on every call they became the bot's
        # default vocabulary for a member — the source of both the
        # preachy tone the owner flagged and the repeated cached line
        # (four answers in eight minutes on 2026-09-18 carrying the same
        # "industrial-grade operation on unbridled slurs" phrasing).
        # `profile_text` below already carries Personality / Voice /
        # Retarded takes / Recent trades / Recent personal life, which is
        # richer and specific. When a question is actually ABOUT a score,
        # `lookup_user_profile` and the leaderboard helpers still serve
        # both rationales on demand — which is where a justification
        # belongs.
        metric_bits: list[str] = []
        if race is not None:
            rr = race_rows.get(uid)
            if rr:
                metric_bits.append(
                    f"racism-rank #{rr['rank']}/{race['total']} (30d: "
                    f"{rr['race_edged']} race-edged of {rr['messages']} msgs, "
                    f"{rr['racial_slurs']} racial slurs)")
            else:
                metric_bits.append(
                    "racism-rank: unranked (30d: 0 race-edged msgs)")
        # trader_rank — computed on-read from current trader_score
        # values, not the (now-deprecated) stored column. Includes
        # rank/total for the answer like "you're #7 of 32 profiled."
        tr = trader_rank_by_uid.get(uid)
        if tr:
            metric_bits.append(f"trader-rank #{tr}/{trader_rank_total}")
        else:
            metric_bits.append("trader-rank: not scored")
        # The documented record, from analyst_trades (2026-09-19). Ranks
        # are opinions the scorer formed; this is what the member's log
        # actually says. Without it the writer infers an outcome from the
        # room's register, and in that register everyone is losing.
        try:
            ledger_line = _db.format_member_ledger_line(
                _db.member_ledger_summary(uid)
            )
        except Exception as e:
            log.warning(f"ledger line failed for {uid} (non-fatal): {e}")
            ledger_line = ""
        if ledger_line:
            metric_bits.append(ledger_line)
        # A member who has not posted in a month: their "Recent" sections
        # are from then (2026-10-08 audit: a profile last fed in April
        # still said "recent activity: INTC pre-market").
        stale = _stale_note(p.get("last_seen_message_at"))
        if stale:
            metric_bits.append(stale)
        metrics_line = " · ".join(metric_bits)

        # Examples surface is now profile_text itself — the Voice,
        # Retarded takes, Recent trades, and Recent personal life
        # sections inside the markdown body carry all the ammo the
        # bot needs. Old slur_examples regex extraction stays as a
        # deterministic fallback for profiles that haven't been
        # re-run under the 5-section structure yet.
        try:
            slur_ex_list = _json.loads(p.get("slur_examples") or "[]")
        except Exception:
            slur_ex_list = []

        examples_section = ""
        # Only show the regex slur examples as a small inline block
        # IF the profile_text doesn't already contain a Voice section
        # (old-format profiles). The body of the profile carries
        # everything else.
        if slur_ex_list and "**Voice" not in (text or ""):
            ex_lines = ["  recent slur usage (regex fallback):"]
            for ex in slur_ex_list[:3]:
                snippet = (ex or "")[:140].replace("\n", " ").strip()
                if snippet:
                    ex_lines.append(f"    · {snippet}")
            examples_section = "\n" + "\n".join(ex_lines)

        rendered = (
            f"- {ident} — _{metrics_line}_:{examples_section}\n{text}\n"
        )
        if running_chars + len(rendered) > int(max_chars):
            truncated += 1
            continue
        lines.append(rendered)
        running_chars += len(rendered) + 1  # +1 for newline join
    if truncated > 0:
        lines.append(
            f"_(...{truncated} additional profile(s) omitted to fit context budget)_"
        )
    return "\n".join(lines)


def format_named_member_records(named: dict[int, list[str]],
                                exclude_ids=()) -> str:
    """One line per member NAMED in the question who has no dossier
    loaded: who they are, what the room calls them, their documented
    record. Never the profile body.

    2026-09-24: "kyle came out as gay today can you congratulate him?"
    got "takes real courage to finally admit his true passion isn't just
    blowing accounts on weekly lottos" while his log carried 17 wins to
    3 losses. Only the asker's dossier loads for a name typed in plain
    text (deliberate: one member's material must not bleed into
    another's answer), so the writer had no record for Kyle and the
    ledger check had no way to tie "kyle" to him. The record is a fact
    about the person being talked about, not roast material, so it
    loads where the dossier does not.

    Header format matches WHO'S TALKING so `_profile_member_ids` maps
    these members too.
    """
    ids = [u for u in (named or {}) if u not in set(exclude_ids or ())]
    if not ids:
        return ""
    try:
        profiles = _db.get_profiles_for_users(ids) or {}
    except Exception as e:
        log.warning(f"named-member records: profile read failed: {e}")
        return ""
    lines = []
    for uid in ids:
        p = profiles.get(uid)
        if not p:
            continue
        dn = p.get("display_name") or p.get("username") or f"user_{uid}"
        uname = p.get("username") or dn
        try:
            ledger = _db.format_member_ledger_line(_db.member_ledger_summary(uid))
        except Exception as e:
            log.warning(f"named-member records: ledger failed for {uid}: {e}")
            ledger = ""
        bits = ["named in the question, record only (no profile loaded)"]
        # no ledger line for a member with no logged trades: most of
        # the room never posts a screenshot, and "no trades" handed to
        # the writer reads as a jab ("never posts receipts")
        if ledger:
            bits.append(ledger)
        also = _also_called(uid, dn, uname)
        lines.append(f"- **{dn}** ({uname}, <@{uid}>{also}) — _{' · '.join(bits)}_")
    if not lines:
        return ""
    # Data only. The rule that a trading claim must match the record is
    # enforced by discord_bot/pnl_claims.py, so it is not restated here
    # (CLAUDE.md policy 1: code or prompt, never both).
    return "MEMBERS NAMED IN THE QUESTION (documented record):\n" + "\n".join(lines)


ALSO_CALLED_MAX = 5


def _also_called(uid: int, dn: str, uname: str) -> str:
    """`; also called: a, b` for a header, or "". Shortest names first:
    those are what the room types ("kyle", "tulch", "wock"); long
    retired full names ("a bullish grand nagus") are the least likely
    to appear in a sentence."""
    try:
        known = {(dn or "").lower(), (uname or "").lower()}
        al = [a for a in _db.aliases_for(uid) if a not in known]
    except Exception:
        return ""
    al = sorted(al, key=lambda s: (len(s), s))[:ALSO_CALLED_MAX]
    return ("; also called: " + ", ".join(al)) if al else ""


def receipts_ceiling_from_points(points: int) -> int:
    """DEPRECATED — kept for backwards-compat with any external caller.

    The scoring system switched from min(base, ceiling) to additive
    (base + receipts, no receipts cap). This helper is no longer
    consumed by the profile builder. The pre-additive ceiling tier
    table is preserved below as historical reference only.

    Original docstring (kept for context — values are stale):
    Mapped rolling points → trader_score ceiling.

        0      points → 65   ("no receipts — can't certify edge")
        1-4    points → 70   ("starting to post; sliver above no-receipts")
        5-9    points → 75   ("real but sparse receipts; wins-only window")
        10-19  points → 85   ("documented edge; ceiling lifts substantially")
        20-29  points → 92   ("sustained two-sided posting; near-top")
        30+    points → 100  ("full receipt cadence; no ceiling")
    """
    p = max(0, int(points))
    if p == 0:
        return 65
    if p <= 4:
        return 70
    if p <= 9:
        return 75
    if p <= 19:
        return 85
    if p <= 29:
        return 92
    return 100


WAL_TRUNCATE_WAIT_MS = 5000


def vacuum_db() -> dict:
    """VACUUM the database (weekly, quiet hour). Reclaims pages freed by
    the retention purges so the file — and the OS page cache Railway
    meters as memory — shrinks. Returns before/after page counts.
    Cannot run inside a transaction; brief write lock.

    VACUUM writes the whole database through the -wal file, which SQLite then
    keeps at that size for reuse. Railway bills the cached copy of it: about
    0.5 GB after every Sunday run in December 2026, until the next restart.
    The checkpoint empties the file. It waits at most WAL_TRUNCATE_WAIT_MS for
    readers, because writers wait with it, and gives up with `wal_busy` 1: the
    file then stays until the next run or restart, as before."""
    conn = _db.get_connection()
    before = conn.execute("PRAGMA page_count").fetchone()[0]
    free_before = conn.execute("PRAGMA freelist_count").fetchone()[0]
    conn.commit()
    conn.execute("VACUUM")
    after = conn.execute("PRAGMA page_count").fetchone()[0]
    wait_ms = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    conn.execute(f"PRAGMA busy_timeout={WAL_TRUNCATE_WAIT_MS}")
    try:
        wal_busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    finally:
        conn.execute(f"PRAGMA busy_timeout={wait_ms}")
    return {"pages_before": before, "freelist_before": free_before,
            "pages_after": after, "wal_busy": wal_busy}


def _stale_note(last_seen: str | None, days: int = 30) -> str:
    """'last active 2026-04-29: the Recent sections are from then, not now'
    for a member silent `days` or longer; '' otherwise."""
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(str(last_seen or "")[:19].replace(" ", "T"))
    except ValueError:
        return ""
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    if (datetime.now(timezone.utc) - t).days < days:
        return ""
    return f"last active {t.date().isoformat()}: the Recent sections are from then, not now"


def _latest_display_name(uid) -> str:
    """The member's display name on their newest stored message, or ""."""
    try:
        row = _db.get_connection().execute(
            "SELECT author_display FROM chat_messages WHERE author_id = ? "
            "AND author_display IS NOT NULL AND author_display != '' "
            "ORDER BY posted_at DESC LIMIT 1", (int(uid),)).fetchone()
        return (row[0] or "").strip() if row else ""
    except Exception:
        return ""
