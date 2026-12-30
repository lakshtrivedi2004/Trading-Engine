"""Statistics over every BTST job in MongoDB, per mode (paper and live apart)."""


def summary(jobs, mode=None):
    """Totals for the closed trades of one mode (or all)."""
    closed = [j for j in jobs if j.get("status") == "closed" and j.get("result")
              and (mode is None or j.get("mode") == mode)]
    closed.sort(key=lambda j: j.get("trade_date", ""))
    nets = [float(j["result"].get("net_pnl") or 0) for j in closed]
    pcts = [float(j["result"].get("pnl_pct") or 0) for j in closed]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    eq, peak, dd = 0.0, 0.0, 0.0
    for x in nets:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    n = len(closed)
    count = lambda f: sum(1 for j in closed if f(j["result"]))
    return {
        "mode": mode or "all", "trades": n, "wins": len(wins), "losses": len(losses),
        "win_rate": round(100.0 * len(wins) / n, 1) if n else 0.0,
        "net_pnl": round(sum(nets), 2), "invested_total": round(sum(float(j["result"].get("invested") or 0)
                                                                   for j in closed), 2),
        "avg_pnl": round(sum(nets) / n, 2) if n else 0.0,
        "avg_pct": round(sum(pcts) / n, 2) if n else 0.0,
        "best": round(max(nets), 2) if nets else 0.0, "worst": round(min(nets), 2) if nets else 0.0,
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "profit_factor": round(sum(wins) / -sum(losses), 2) if sum(losses) < 0 else None,
        "max_drawdown": round(dd, 2),
        "target_hits": count(lambda r: r.get("target_hit")),
        "time_exits": count(lambda r: str(r.get("exit_reason", "")).startswith(("time_exit", "overdue_exit", "new_signal"))),
        "averaged": count(lambda r: r.get("averaged")),
        "trailed": count(lambda r: r.get("trailed")),
        "charges": round(sum(float(j["result"].get("charges") or 0) for j in closed), 2),
        "open_or_failed": sum(1 for j in jobs if (mode is None or j.get("mode") == mode)
                              and j.get("status") not in ("closed",)),
        **hedge_summary(jobs, mode, round(sum(nets), 2)),
    }


def _hedges_closed(jobs, mode=None):
    """The closed expiry hedges (owner, 26 Nov 2026) of one mode: (job, hedge, its result)."""
    out = []
    for j in jobs:
        h = j.get("hedge") or {}
        if h.get("status") == "closed" and h.get("result") and (mode is None or h.get("mode") == mode):
            out.append((j, h, h["result"]))
    return out


def hedge_summary(jobs, mode=None, btst_net=0.0):
    """The expiry hedges' totals, apart from the BTSTs' - and both together."""
    hs = _hedges_closed(jobs, mode)
    nets = [float(r.get("net_pnl") or 0) for _, _, r in hs]
    return {"hedges": len(hs), "hedge_net": round(sum(nets), 2),
            "hedge_wins": sum(1 for x in nets if x > 0), "hedge_target_hits": sum(1 for _, _, r in hs if r.get("target_hit")),
            "hedge_invested": round(sum(float(r.get("invested") or 0) for _, _, r in hs), 2),
            "hedge_charges": round(sum(float(r.get("charges") or 0) for _, _, r in hs), 2),
            "hedge_skipped": sum(1 for j in jobs if (j.get("hedge") or {}).get("status") in ("skipped", "failed")
                                 and (mode is None or (j.get("hedge") or {}).get("mode") == mode)),
            "with_hedges_net": round(float(btst_net) + sum(nets), 2)}


def capital(jobs, principal, mode=None):
    """The principal through the closed trades of one mode, oldest first: each
    exit adds its net P&L (the trade size stays the same - no compounding)."""
    closed = [(j, j["result"], None) for j in jobs if j.get("status") == "closed" and j.get("result")
              and (mode is None or j.get("mode") == mode)]
    closed += [(j, r, h) for j, h, r in _hedges_closed(jobs, mode)]     # an expiry hedge's net is money too
    closed.sort(key=lambda x: (x[1].get("closed_at") or "", x[0].get("created_at") or ""))
    principal = float(principal or 0)
    eq, peak, dd, dd_pct, curve = principal, principal, 0.0, 0.0, []
    for j, r, h in closed:
        net = float(r.get("net_pnl") or 0)
        eq += net
        peak = max(peak, eq)
        if peak - eq > dd:
            dd, dd_pct = peak - eq, (100.0 * (peak - eq) / peak if peak else 0.0)
        s, hc = j.get("signal") or {}, (h or {}).get("contract") or {}
        curve.append({"at": r.get("closed_at"), "date": j.get("trade_date"), "job_id": j.get("job_id"),
                      "trade": (f"hedge {hc.get('index', '')} {_g(hc.get('strike'))} {hc.get('side', '')}".strip()
                                if h else f"{s.get('indices', '')} {_g(s.get('strike_price'))} {s.get('side', '')}".strip()),
                      "hedge": bool(h),
                      "symbol": hc.get("symbol") if h else (j.get("contract") or {}).get("symbol"),
                      "invested": r.get("invested"),
                      "net_pnl": round(net, 2), "pnl_pct": r.get("pnl_pct"), "exit_reason": r.get("exit_reason"),
                      "capital": round(eq, 2), "change_pct": round(100.0 * (eq - principal) / principal, 2)
                      if principal else None})
    return {"mode": mode or "all", "principal": principal, "capital": round(eq, 2),
            "net": round(eq - principal, 2), "pct": round(100.0 * (eq - principal) / principal, 2) if principal else None,
            "peak": round(peak, 2), "low": round(min([principal] + [c["capital"] for c in curve]), 2),
            "max_drawdown": round(dd, 2), "max_drawdown_pct": round(dd_pct, 2), "trades": len(curve), "curve": curve}


def _g(x):
    try:
        return format(float(x), "g")
    except (TypeError, ValueError):
        return x if x is not None else ""


def by_day(jobs, quiet_days=()):
    """One row per day, newest first: the signal, the trade and its result -
    and the days whose scan window passed with no signal (no trade)."""
    rows = []
    traded = {j.get("trade_date") for j in jobs}
    for d in quiet_days:
        if d.get("date") in traded:                 # a day with a trade (or a signal) is not a no-signal day
            continue
        rows.append({"date": d.get("date"), "job_id": "", "mode": "", "status": "no signal - no trade",
                     "signal": "", "messages_read": d.get("messages_read", 0),
                     "reason": f"{d.get('messages_read', 0)} messages read in the scan window, none a signal"})
    for k, j in enumerate(sorted(jobs, key=lambda j: (j.get("trade_date", ""), j.get("created_at", "")),
                                 reverse=True)):
        r, s, c, p = j.get("result") or {}, j.get("signal") or {}, j.get("contract") or {}, j.get("position") or {}
        to, tr, dec = j.get("target_order") or {}, j.get("trail") or {}, j.get("decision") or {}
        now_px = r.get("exit_price") if r else j.get("last_ltp")
        avg = p.get("avg_price")
        pnl = r.get("net_pnl") if r else ((now_px - avg) * p["qty"] if now_px and avg and p.get("qty") else None)
        pct = r.get("pnl_pct") if r else (round(100.0 * (now_px - avg) / avg, 2) if now_px and avg else None)
        row = {
            "date": j.get("trade_date"), "job_id": j.get("job_id"), "mode": j.get("mode"),
            "status": j.get("status"), "signal": f"{s.get('indices', '')} {_g(s.get('strike_price'))} "
                                                  f"{s.get('side', '')} @ {_g(s.get('price'))}".strip(),
            "signal_at": (j.get("message") or {}).get("date"), "parsed_by": s.get("parsed_by"),
            "symbol": c.get("symbol"), "exchange": c.get("exchange"), "expiry": c.get("expiry"),
            "qty": p.get("qty"), "entry_price": p.get("entry_price"), "entry_qty": p.get("entry_qty"),
            "buy_at": p.get("entry_at"), "avg_price": avg, "invested": p.get("invested"),
            "added_qty": p.get("added_qty"), "added_price": p.get("added_price"), "added_at": p.get("added_at"),
            "now_price": now_px, "now_at": r.get("closed_at") or j.get("last_ltp_at"), "live_pnl": pnl,
            "now_source": None if r else j.get("last_ltp_source"),
            "live_pct": pct, "high": j.get("ltp_high"), "low": j.get("ltp_low"),
            "target": j.get("target_price"), "target_kind": to.get("kind"), "target_variety": to.get("variety"),
            "target_status": j.get("target_last_status"), "watched": bool(j.get("soft_target")),
            "trail": ({"active": tr.get("active"), "initial": tr.get("initial"), "floor": tr.get("floor"),
                       "ref": tr.get("ref"), "low": tr.get("low"), "steps": len(tr.get("steps") or []),
                       "stop_reason": tr.get("stop_reason")} if tr else None),
            "amo": j.get("amo"), "scenario": r.get("scenario") or dec.get("scenario"),
            "opened_pct": dec.get("pnl_pct"), "exit_reason": r.get("exit_reason"), "exit_price": r.get("exit_price"),
            "exit_at": r.get("closed_at"), "net_pnl": r.get("net_pnl"), "pnl_pct": r.get("pnl_pct"),
            "charges": r.get("charges"), "held_hours": r.get("held_hours"), "mfe_pct": r.get("mfe_pct"),
            "mae_pct": r.get("mae_pct"), "reason": j.get("reject_reason", ""),
            "signal_price": s.get("price"), "target_mult": j.get("target_mult"),
            "amo_entry": ({k: (j.get("amo_entry") or {}).get(k) for k in ("price", "qty", "for_day", "until", "filled",
                                                                           "avg", "how", "gift_open")} if j.get("amo_entry") else None),
        }
        ext = (j.get("recording") or {}).get("extremes")
        if not ext and avg and p.get("qty"):        # no recording: the high / low seen while the trade was open
            hi, lo = r.get("max_ltp") or j.get("ltp_high"), r.get("min_ltp") or j.get("ltp_low")
            if hi and lo:
                # times unknown: the high against the first buy (a top-up only follows a fall), the low
                # against the final position
                e_px, e_q = float(p.get("entry_price") or avg), int(p.get("entry_qty") or p["qty"])
                topped = bool(j.get("topups"))
                hp, hq = (e_px, e_q) if topped else (avg, p["qty"])
                ext = {"max_profit": round((float(hi) - hp) * hq, 2), "max_profit_price": hi,
                       "max_profit_pct": round(100.0 * (float(hi) - hp) / hp, 2),
                       "max_loss": round((float(lo) - avg) * p["qty"], 2), "max_loss_price": lo,
                       "max_loss_pct": round(100.0 * (float(lo) - avg) / avg, 2),
                       "basis": "while the trade was open (no recording" + ("; approximate around the top-ups)"
                                                                           if topped else ")")}
        row["extremes"] = ext
        h = j.get("hedge") or {}
        if h:
            hp, hr = h.get("position") or {}, h.get("result") or {}
            hl = (round((float(h["last_ltp"]) - float(hp["avg_price"])) * int(hp["qty"]), 2)
                  if h.get("status") == "open" and h.get("last_ltp") and hp.get("qty") else None)
            row["hedge"] = {"status": h.get("status"), "symbol": (h.get("contract") or {}).get("symbol"),
                            "side": h.get("side"), "qty": hp.get("qty"), "avg_price": hp.get("avg_price"),
                            "target": h.get("target_price"), "pnl": hr.get("net_pnl") if hr else hl,
                            "exit_reason": hr.get("exit_reason"), "reason": h.get("reason")}
        row["topups"] = j.get("topups") or []
        row["missed_topups"] = j.get("missed_topups") or []
        gc, gn, gm = j.get("gift_close") or {}, j.get("gift_check") or {}, j.get("gift_target") or {}
        gb = j.get("gift_base") or {}
        row["gift"] = ({"close": gc.get("price"), "close_at": gc.get("at"),            # the entry day's close
                        "base": gb.get("price"), "base_time": gb.get("time") or gb.get("at"),   # its 16:35 open
                        "night": gn.get("price"), "night_at": gn.get("at"), "night_move": gn.get("move"),
                        "morning": gm.get("price"), "morning_at": gm.get("at"), "move": gm.get("move"),
                        "points": gm.get("favour"), "measured": gm.get("measured"), "action": gm.get("action"),
                        "mult": gm.get("mult"), "mult_before": gm.get("mult_before"), "target_before": gm.get("target_before"), "target": gm.get("target"),
                        "applied": gm.get("applied"), "tries": gm.get("tries")}
                       if gc or gn or gm else None)
        if k < 30:                                  # the newest trades carry their whole story
            row["timeline"] = {"events": j.get("events") or [], "targets": j.get("target_history") or [],
                               "amo": j.get("amo_history") or [], "gift": j.get("gift_reads") or [],
                               "orders": [{x: o.get(x) for x in ("kind", "side", "qty", "price_sent", "avg_price",
                                                                  "filled", "status", "order_id", "variety", "at",
                                                                  "error", "duration")}
                                          for o in j.get("orders") or []]}
        rows.append(row)
    rows.sort(key=lambda r: r.get("date") or "", reverse=True)
    return rows
