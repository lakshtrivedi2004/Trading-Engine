"""Switching the BTST desk between paper and live (owner, 24 Oct 2026),
setting its principal (owner, 4 Nov 2026), and exiting the open trade from the
page (owner, 6 Nov 2026).

    LIVE -> PAPER, no trade open    switch.
    LIVE -> PAPER, a live trade     only with exit_trade (the page asks first):
                                    the trade is sold at market now - in market
                                    hours - and closed, then the switch. Without
                                    it, or with the market shut, nothing changes.
                                    A live expiry hedge still open (its BTST
                                    closed or not) is sold the same way first.
    PAPER -> LIVE                   switch at once. An open paper trade is
                                    parked: its position, target and P&L saved,
                                    no longer managed, not counted against live
                                    trades; it resumes on the next switch back
                                    to PAPER.
The mode is saved (.btst_mode) so a restart keeps it. Every switch is logged
and sent to Telegram.

The principal (config/btst.json "principal") is set from the page too: each
new trade invests trade_pct (10%) of it, from the next signal. An open trade
keeps its size - its top-ups add up to its own first amount. Saved
(.btst_principal, over config/btst.json) so a restart keeps it; logged and
sent to Telegram.

Exit (the page's button, in market hours): the target is cancelled first - if
the cancel is not confirmed nothing is sold (never two sells at once); if it
had filled, the trade closes as a target hit. Then what the account holds is
sold at market and the trade closed (exit_reason manual_exit).
"""
import math

from btst.logbook import fmt


def switch(strategy, to, exit_trade=False, make_broker=None, save_mode=None, notify=None, log=print):
    if to not in ("paper", "live"):
        return {"ok": False, "error": "to must be paper or live"}
    with strategy.lock:                         # never while step() is managing the same trade
        cur = strategy.broker.mode
        if to == cur:
            return {"ok": True, "mode": to, "note": f"already {to.upper()}"}
        job = strategy.store.open_job()
        notes = []
        if job and job.get("mode") == "live":
            sym = job["contract"]["symbol"]
            if not exit_trade:
                log(fmt("WARN", "mode", f"switch to {to.upper()} refused - live trade {job['job_id']} is open"))
                return {"ok": False, "need_exit": True, "job_id": job["job_id"], "symbol": sym,
                        "qty": job["position"]["qty"],
                        "error": f"a LIVE trade is open ({sym} x{job['position']['qty']}) - sell it at market "
                                 f"first, or stay LIVE"}
            if not strategy._market_open(strategy.now()):
                log(fmt("WARN", "mode", f"switch to {to.upper()} refused - the market is shut, {sym} can't be sold now"))
                return {"ok": False, "error": f"the market is closed - the live position {sym} can only be sold in "
                                              f"market hours; still LIVE"}
            log(fmt("TRADE", "mode", f"switch to {to.upper()}: selling the live trade {sym} at market first"))
            if not strategy.exit_now(job, "mode_switch_exit"):
                return {"ok": False, "error": f"the market sell of {sym} did not complete - still LIVE; "
                                              f"see the log and the Angel app"}
            notes.append(f"the live trade {sym} was sold at market")
        elif job:                               # an open paper trade: saved, set aside
            strategy.park(job, f"switched to {to.upper()}")
            notes.append(f"the paper trade {job['contract']['symbol']} is parked (saved; it resumes on PAPER)")
        hedges = [j for j in strategy.store.hedge_jobs() if (j.get("hedge") or {}).get("mode") == "live"] \
            if cur == "live" and hasattr(strategy.store, "hedge_jobs") else []
        for hj in hedges:                       # a live expiry hedge: sold first, like a live trade
            hsym = hj["hedge"]["contract"]["symbol"]
            if not exit_trade:
                log(fmt("WARN", "mode", f"switch to {to.upper()} refused - the live expiry hedge {hsym} is open"))
                return {"ok": False, "need_exit": True, "job_id": hj["job_id"], "symbol": hsym,
                        "qty": hj["hedge"]["position"]["qty"],
                        "error": f"a LIVE expiry hedge is open ({hsym}) - sell it at market first, or stay LIVE"}
            if not strategy._market_open(strategy.now()):
                return {"ok": False, "error": f"the market is closed - the live expiry hedge {hsym} can only be sold "
                                              f"in market hours; still LIVE"}
            log(fmt("TRADE", "mode", f"switch to {to.upper()}: selling the live expiry hedge {hsym} at market first"))
            if not strategy.hedge_exit_now(hj, "mode_switch_exit"):
                return {"ok": False, "error": f"the market sell of the hedge {hsym} did not complete - still LIVE; "
                                              f"see the log and the Angel app"}
            notes.append(f"the live expiry hedge {hsym} was sold at market")
        if save_mode:
            save_mode(to)
        if make_broker:
            strategy.broker = make_broker(to)
        if getattr(strategy, "prices", None) is not None:
            strategy.prices.stop()
        if to == "paper":
            j = strategy.unpark("paper")
            if j:
                notes.append(f"the parked paper trade {j['contract']['symbol']} resumed")
        if hasattr(strategy, "adopt_hedges"):
            strategy.adopt_hedges()             # the new broker takes its mode's open hedges back
        log(fmt("WARN" if to == "live" else "INFO", "mode",
                f"mode switched {cur.upper()} -> {to.upper()}" + (f" ({'; '.join(notes)})" if notes else "")))
        if notify:
            try:
                notify(f"🌙 <b>BTST</b> mode is now <b>{to.upper()}</b>" + (f"\n{'; '.join(notes)}" if notes else ""))
            except Exception:
                pass
        return {"ok": True, "mode": to, "note": "; ".join(notes)}


PRINCIPAL_MIN, PRINCIPAL_MAX = 1000.0, 10_00_00_000.0      # Rs 1,000 - Rs 10 crore: a typo guard


def set_principal(strategy, amount, save=None, notify=None, log=print):
    try:
        v = float(amount)
    except (TypeError, ValueError):
        v = float("nan")
    if not math.isfinite(v) or not PRINCIPAL_MIN <= v <= PRINCIPAL_MAX:
        return {"ok": False, "error": f"the principal must be a number of rupees, Rs {PRINCIPAL_MIN:,.0f} - "
                                      f"Rs {PRINCIPAL_MAX:,.0f} (got {amount!r})"}
    v = float(round(v))
    with strategy.lock:                         # never in the middle of an entry
        was = float(strategy.c("principal", 0) or 0)
        if save:
            save(v)
        strategy.cfg["principal"] = v
        per = strategy.trade_amount()
        cap = per * (1 + float(strategy.c("amount_tolerance_pct", 5.0)) / 100.0)
        job = strategy.store.open_job()
        note = (f"the open trade {job['contract']['symbol']} keeps its size; its top-ups add up to its own "
                f"first amount" if job and job.get("position") else "")
        msg = (f"principal Rs {was:,.0f} -> Rs {v:,.0f}: each new trade Rs {per:,.0f} "
               f"({float(strategy.c('trade_pct', 10.0)):g}%), the most lots below Rs {cap:,.0f}"
               + (f" ({note})" if note else ""))
        log(fmt("WARN" if strategy.broker.mode == "live" else "INFO", "capital", msg))
        if notify:
            try:
                notify(f"🌙 <b>BTST</b> principal is now <b>Rs {v:,.0f}</b> ({strategy.broker.mode.upper()}): "
                       f"each new trade Rs {per:,.0f}" + (f"\n{note}" if note else ""))
            except Exception:
                pass
        return {"ok": True, "principal": v, "was": was, "trade_amount": per, "cap": round(cap, 2), "note": note}


def open_positions(strategy):
    """What the desk itself holds now, for the page's Exit dialog: the open BTST and every open expiry hedge
    of this mode (owner, 10 Dec 2026). Only the desk's own quantities - a trade made in the Angel app is not
    the desk's: it is never listed and never sold (every exit sells at most the desk's quantity)."""
    out = []
    mode = strategy.broker.mode
    j = strategy.store.open_job()
    if j and j.get("status") == "open" and j.get("position"):
        p, c = j["position"], j["contract"]
        sold = int((j.get("exit_sold") or {}).get("qty") or 0)
        out.append({"kind": "btst", "job_id": j["job_id"], "mode": j.get("mode"), "symbol": c["symbol"],
                    "side": c.get("side"), "qty": int(p["qty"]) - sold, "avg_price": p.get("avg_price"),
                    "ltp": j.get("last_ltp"), "target_price": j.get("target_price")})
    try:
        hedges = strategy.store.hedge_jobs()
    except Exception:
        hedges = []
    for x in hedges:
        h = x.get("hedge") or {}
        if h.get("status") != "open" or h.get("mode") != mode or not h.get("contract") or not h.get("position"):
            continue
        sold = int((h.get("exit_sold") or {}).get("qty") or 0)
        out.append({"kind": "hedge", "job_id": x["job_id"], "mode": h.get("mode"), "symbol": h["contract"]["symbol"],
                    "side": h.get("side"), "qty": int(h["position"]["qty"]) - sold,
                    "avg_price": h["position"].get("avg_price"), "ltp": h.get("last_ltp"),
                    "target_price": h.get("target_price")})
    return out


def exit_hedge(strategy, job_id, log=print):
    """Sell one open expiry hedge at market now - its target cancelled first (never two sells), and only the
    hedge's own quantity (what the account holds beyond it is not the desk's and stays)."""
    with strategy.lock:
        job = strategy.store.get_job(job_id) if job_id else None
        h = (job or {}).get("hedge") or {}
        if not job or h.get("status") != "open" or not h.get("contract"):
            return {"ok": False, "kind": "hedge", "error": f"no open expiry hedge on {job_id}"}
        sym, q = h["contract"]["symbol"], int(h["position"]["qty"])
        if h.get("mode") != strategy.broker.mode:
            return {"ok": False, "kind": "hedge", "symbol": sym,
                    "error": f"the hedge is a {h.get('mode')} one - switch to {str(h.get('mode')).upper()} to sell it"}
        if not strategy._market_open(strategy.now()):
            log(fmt("WARN", "exit", f"exit of the hedge {sym} asked from the page refused - the market is shut"))
            return {"ok": False, "kind": "hedge", "symbol": sym,
                    "error": f"the market is closed - {sym} can only be sold in market hours "
                             f"({strategy.c('market_open', '09:15')} - {strategy.c('market_close', '15:45')})"}
        log(fmt("TRADE", "exit", f"exit of the expiry hedge asked from the page: {sym} x{q} ({h.get('mode')}) - "
                                 f"its target cancelled first, then the hedge's own quantity sold at market"))
        closed = strategy.hedge_exit_now(job, "manual_exit")
        h2 = (strategy.store.get_job(job_id) or {}).get("hedge") or {}
        r = h2.get("result") or {}
        if not closed:
            return {"ok": False, "kind": "hedge", "symbol": sym,
                    "error": f"the market sell of the hedge {sym} did not complete - see the log and the Angel app"}
        return {"ok": True, "kind": "hedge", "symbol": sym, "qty": r.get("qty"), "exit_price": r.get("exit_price"),
                "exit_reason": r.get("exit_reason"), "net_pnl": r.get("net_pnl"), "pnl_pct": r.get("pnl_pct")}


def exit_all(strategy, log=print):
    """Every position the desk holds (the BTST, CE or PE, and its hedge on the other side), each sold on its
    own; one that fails does not stop the others. Trades made in the Angel app are never touched."""
    items = open_positions(strategy)
    if not items:
        return {"ok": False, "error": "the desk holds nothing open", "results": []}
    if not strategy._market_open(strategy.now()):
        return {"ok": False, "error": f"the market is closed - exits only in market hours "
                                      f"({strategy.c('market_open', '09:15')} - {strategy.c('market_close', '15:45')})",
                "results": []}
    log(fmt("TRADE", "exit", "exit ALL asked from the page: " + ", ".join(
        f"{i['kind']} {i['symbol']} x{i['qty']}" for i in items) + " - the desk's own quantities only"))
    results = []
    for i in items:
        r = exit_trade(strategy, log=log) if i["kind"] == "btst" else exit_hedge(strategy, i["job_id"], log=log)
        results.append(dict(r, kind=i["kind"], job_id=i["job_id"], symbol=r.get("symbol") or i["symbol"]))
    bad = [r for r in results if not r.get("ok")]
    return {"ok": not bad, "results": results,
            "error": "; ".join(f"{r['symbol']}: {r.get('error')}" for r in bad) if bad else None}


def exit_trade(strategy, log=print):
    """Sell the open BTST at market now - its target cancelled first; only the job's own quantity."""
    with strategy.lock:                         # never while step() is managing the same trade
        job = strategy.store.open_job()
        if not job or job.get("status") != "open":
            return {"ok": False, "error": "no trade is open" if not job else
                    f"the trade is {job.get('status')} - nothing to exit"}
        jid, sym, q = job["job_id"], job["contract"]["symbol"], job["position"]["qty"]
        if not strategy._market_open(strategy.now()):
            log(fmt("WARN", "exit", f"exit of {sym} asked from the page refused - the market is shut"))
            return {"ok": False, "error": f"the market is closed - {sym} can only be sold in market hours "
                                          f"({strategy.c('market_open', '09:15')} - {strategy.c('market_close', '15:45')})"}
        log(fmt("TRADE", "exit", f"exit asked from the page: {sym} x{q} ({job.get('mode')}) - the target "
                                 f"cancelled first, then the job's own quantity sold at market"))
        gone = strategy._cancel_resting(job, "exit asked from the page")
        if gone == "unsure":
            return {"ok": False, "error": f"the target did not confirm cancelled - nothing sold (never two sells "
                                          f"at once); check the Angel app and try again"}
        if gone != "closed":
            job = strategy.store.get_job(jid)
            st = strategy._target_state(job)
            if st is not None and st["final"] and not st.get("filled"):
                job = dict(job, target_order=None)      # cancelled, nothing filled: not cancelled a second time
            if not strategy.exit_now(job, "manual_exit"):
                return {"ok": False, "error": f"the market sell of {sym} did not complete - see the log and the "
                                              f"Angel app"}
        r = (strategy.store.get_job(jid) or {}).get("result") or {}
        return {"ok": True, "kind": "btst", "symbol": sym, "qty": r.get("qty"), "exit_price": r.get("exit_price"),
                "exit_reason": r.get("exit_reason"), "net_pnl": r.get("net_pnl"), "pnl_pct": r.get("pnl_pct")}
