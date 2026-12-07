"""Zero Hero on the BTST desk (owner, 7 Dec 2026).

zero_hero_scanner.py's Engine, run inside the desk on each expiry day for the index that expires that day
(NIFTY on its weekly expiry, SENSEX on its): 09:15 - 15:30, a look at the option chain every
zero_hero_interval_sec (20) s. It reads through the desk's own Angel login (btst/session.Api - no second
login, and the desk's websocket is left alone): REST getMarketData FULL for the index spot and the expiry's
strikes within +-3% of spot, 50 tokens a call (NIFTY 2 calls a look, SENSEX 3).

Alerts only - it never places an order. The page /zerohero shows it (btst/web.py). Every alert also goes in
the desk's log (area "zerohero") and, with zero_hero_telegram on, to the alert channel. Each look is kept in
data/zero_hero/<INDEX>_<date>.jsonl: a restart in the day plays the file back first (the 09:20 and 12:00
anchors and the alerts already given come back, nothing is said twice), and zero_hero_scanner.py --replay
plays it later.

Config (config/btst.json): zero_hero (true), zero_hero_indices (["NIFTY", "SENSEX"]), zero_hero_interval_sec
(20), zero_hero_band_pct (3), zero_hero_telegram (false), zero_hero_record (true).
"""
import html
import os
import threading
import time
from types import SimpleNamespace

import zero_hero_scanner as Z
from arb.instruments import now_ist
from btst.logbook import fmt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, "data", "zero_hero")
PLAN_AT = 9 * 60            # the day's expiries read from 09:00 (the scrip master of the day)
START = 9 * 60 + 15         # the first look
END = Z.SETTLE_END          # 15:30: the expiring contracts stop trading


def _mins(ts):
    return ts.hour * 60 + ts.minute + ts.second / 60.0


class _Alerts(Z.Alerter):
    """The scanner's alerts kept for the page, written to the desk's log, and (if asked) sent to Telegram.
    While a day's recording is played back (live False) they are kept only: they were said when they happened."""

    def __init__(self, log, notify=None):
        super().__init__(None, None, beep=False, quiet=True)
        self._log, self._notify = log, notify
        self.rows, self.status_line, self.live = [], "", True
        self.ts = None                      # the look being scored: an alert's time

    def status(self, line):
        self.status_line = line

    def alert(self, level, text):
        self.sent.append(f"[{level}] {text}")
        self.rows.append({"at": (self.ts or now_ist()).isoformat(timespec="seconds"), "level": level, "text": text,
                          "replayed": not self.live})
        if not self.live:
            return
        self._log(fmt("INFO", "zerohero", f"[{level}] {text}"))
        if self._notify and level in ("HERO ALERT", "EXIT"):
            try:
                self._notify(f"⚡ <b>ZERO HERO · {html.escape(level)}</b>\n{html.escape(text)}")
            except Exception as e:
                self._log(fmt("WARN", "zerohero", f"Telegram send failed: {e!r}"))


class _Run:
    """One index on its expiry day."""

    def __init__(self, index, src, engine, alerts, record):
        self.index, self.src, self.engine, self.alerts, self.record = index, src, engine, alerts, record
        self.last = None                    # the Engine's last scored look
        self.looks = self.errors = 0
        self.last_at = self.last_error = self.error_said_at = None
        self.replayed = 0
        self.fh = None

    def score(self, snap):
        self.alerts.ts = snap.ts
        out = self.engine.update(snap)
        if out:
            self.last = out


class ZeroHeroDesk:
    def __init__(self, api, master_fn, cfg=lambda k, d=None: d, log=print, notify=None, now=now_ist,
                 record_dir=DIR):
        """api: the desk's Angel calls (btst/session.Api); master_fn() -> the scrip master's rows."""
        self.api, self.master_fn, self.c, self.log, self.notify, self.now = api, master_fn, cfg, log, notify, now
        self.dir = record_dir
        self.lock = threading.Lock()
        self.day, self.planned, self.runs, self.next = None, False, {}, []
        self.phase, self.note, self.error = "starting", "", None

    # -- the day
    def _plan(self, now):
        rows = self.master_fn()
        runs, nxt = {}, []
        for idx in self.c("zero_hero_indices", ["NIFTY", "SENSEX"]) or []:
            if idx not in Z.ANGEL_INDEX:
                continue
            contracts = Z.angel_contracts(rows, idx)
            try:
                exp = Z.pick_expiry(list(contracts))
            except RuntimeError:
                continue
            d = Z.parse_date(exp)
            nxt.append({"index": idx, "expiry": exp, "date": d.isoformat(), "today": d == now.date(),
                        "lot": contracts[exp]["lot"]})
            if d == now.date():
                runs[idx] = self._new_run(idx, exp, rows, now)
        with self.lock:
            self.runs, self.next, self.planned = runs, nxt, True
        self.log(fmt("INFO", "zerohero", "the day's expiries: " + ", ".join(
            f"{x['index']} {x['expiry']}{' (TODAY - scanned 09:15-15:30)' if x['today'] else ''}" for x in nxt)))

    def _new_run(self, idx, exp, rows, now):
        src = Z.AngelSource(idx, expiry=exp, band=float(self.c("zero_hero_band_pct", 3)) / 100.0,
                            session=SimpleNamespace(api=self.api, login=lambda: None), master=rows,
                            log=lambda m: self.log(fmt("INFO", "zerohero", m)), websocket=False)
        Z.INDEX_CONFIG[idx]["lot"] = src.lot             # the lot from Angel's scrip master
        alerts = _Alerts(self.log, self.notify if self.c("zero_hero_telegram", False) else None)
        engine = Z.Engine(idx, alerts)
        record = os.path.join(self.dir, f"{idx}_{now.date().isoformat()}.jsonl") \
            if self.c("zero_hero_record", True) else None
        run = _Run(idx, src, engine, alerts, record)
        if record and os.path.exists(record):            # a restart in the day: the looks so far played back
            alerts.live = False
            try:
                with open(record, encoding="utf-8") as fh:
                    for line in fh:
                        if line.strip():
                            run.score(Z.Snapshot.from_json(line))
                            run.replayed += 1
            except Exception as e:
                self.log(fmt("WARN", "zerohero", f"{idx}: the day's recording not played back fully: {e!r}"))
            alerts.live = True
            self.log(fmt("INFO", "zerohero", f"{idx}: {run.replayed} look(s) of today played back from {record}"))
        return run

    def _look(self, run, now):
        try:
            snap = run.src.fetch()
        except Exception as e:
            run.errors += 1
            run.last_error = f"{now.strftime('%H:%M:%S')} {str(e)[:200]}"
            if run.error_said_at is None or time.time() - run.error_said_at > 600:   # in the log once in 10 min
                run.error_said_at = time.time()
                self.log(fmt("WARN", "zerohero", f"{run.index}: no look at the chain: {e!r}"))
            return
        if snap is None:
            return
        run.looks += 1
        run.last_at = snap.ts.isoformat(timespec="seconds")
        if run.record:
            try:
                if run.fh is None:
                    os.makedirs(os.path.dirname(run.record), exist_ok=True)
                    run.fh = open(run.record, "a", encoding="utf-8")
                run.fh.write(snap.to_json() + "\n")
                run.fh.flush()
            except OSError as e:
                self.log(fmt("WARN", "zerohero", f"{run.index}: {run.record} not written ({e!r}) - not recorded"))
                run.record = None
        run.score(snap)

    def _close_files(self):
        for run in self.runs.values():
            if run.fh is not None:
                run.fh.close()
                run.fh = None

    def step(self):
        """One turn of the loop; the seconds to wait before the next."""
        now = self.now()
        t = _mins(now)
        if not self.c("zero_hero", True):
            self.phase, self.note = "off", "turned off in config/btst.json (zero_hero)"
            return 60.0
        if self.day != now.date():
            self._close_files()
            with self.lock:
                self.day, self.planned, self.runs, self.next, self.error = now.date(), False, {}, [], None
        if not self.planned:
            if t < PLAN_AT:
                self.phase, self.note = "waiting", "the day's expiries are read at 09:00"
                return 30.0
            try:
                self._plan(now)
                self.error = None
            except Exception as e:
                self.phase, self.error = "error", f"{now.strftime('%H:%M:%S')} the day's expiries not read: {e!r}"
                self.note = "the scrip master could not be read - tried again in a minute"
                self.log(fmt("WARN", "zerohero", self.error))
                return 60.0
        if not self.runs:
            self.phase, self.note = "no_expiry", "no index expires today"
            return 60.0
        names = " and ".join(self.runs)
        if t < START:
            self.phase, self.note = "waiting", f"{names} expires today - the scan starts at 09:15"
            return max(1.0, min(30.0, (START - t) * 60))
        if t >= END:
            self._close_files()
            self.phase, self.note = "done", "15:30 - the expiring contracts have stopped trading"
            return 60.0
        t0 = time.time()
        for run in list(self.runs.values()):
            self._look(run, now)
        every = float(self.c("zero_hero_interval_sec", 20))
        self.phase, self.note = "scanning", f"{names} expiry - a look at the chain every {every:g} s"
        return max(1.0, every - (time.time() - t0))

    def run(self, stop):
        while not stop.is_set():
            try:
                wait = self.step()
            except Exception as e:                          # never let the desk's thread die of the scanner
                self.phase, self.error = "error", f"{self.now().strftime('%H:%M:%S')} {e!r}"[:300]
                self.log(fmt("ERROR", "zerohero", f"loop error: {e!r}"))
                wait = 60.0
            stop.wait(wait)
        self._close_files()

    # -- the page
    def _run_view(self, run):
        e, out, src = run.engine, run.last, run.src
        ks = sorted({k for k, _, _ in src.legs})
        d = Z.parse_date(src.expiry)
        v = {"index": run.index, "expiry": src.expiry, "date": d.isoformat() if d else None, "lot": src.lot, "looks": run.looks, "replayed": run.replayed,
             "last_at": run.last_at, "errors": run.errors, "last_error": run.last_error, "legs": len(src.legs),
             "strikes": [ks[0], ks[-1]] if ks else None, "status": run.alerts.status_line,
             "record": os.path.relpath(run.record, ROOT) if run.record else None,
             "anchors": {Z.hhmm(at): {"spot": a.spot, "at": Z.hhmm(a.t)} for at, a in sorted(e.anchors.items())},
             "position": dict(e.position) if e.position else None,
             "alerts": list(reversed(run.alerts.rows[-60:]))}
        if out:
            v["now"] = {"t": Z.hhmm(out["t"]), "spot": out["spot"], "straddle": out["straddle"],
                        "r_anchor": out["r_anchor"], "r30": out["r30"], "iv_ratio": out["iv_ratio"],
                        "rv_ratio": out["rv_ratio"]}
            v["sides"] = {side: {"score": s["score"], "trig": s["trig"], "wall": s["wall"], "r_side": s["r_side"],
                                 "broken": [s["broken"][0], Z.hhmm(s["broken"][1])] if s["broken"] else None,
                                 "cands": s["cands"]} for side, s in out["sides"].items()}
        return v

    def state(self):
        with self.lock:
            runs = list(self.runs.values())
            nxt = list(self.next)
        th = Z.TH
        return {"now": self.now().isoformat(timespec="seconds"), "phase": self.phase, "note": self.note,
                "error": self.error, "interval": float(self.c("zero_hero_interval_sec", 20)),
                "band_pct": float(self.c("zero_hero_band_pct", 3)), "telegram": bool(self.c("zero_hero_telegram", False)),
                "next": nxt, "runs": [self._run_view(r) for r in runs],
                "rules": {"watch": th["watch"], "hero": th["hero"], "hero_after": th["hero_after"],
                          "hero_until": th["hero_until"], "max_score": 8}}

    def summary(self):
        """The few words the desk page's Zero Hero button shows."""
        with self.lock:
            runs = list(self.runs.values())
        out = {"phase": self.phase, "note": self.note, "heroes": 0, "watches": 0, "scores": {}}
        for r in runs:
            out["heroes"] += sum(1 for a in r.alerts.rows if a["level"] == "HERO ALERT")
            out["watches"] += sum(1 for a in r.alerts.rows if a["level"] == "WATCH")
            if r.last:
                out["scores"][r.index] = {s: v["score"] for s, v in r.last["sides"].items()}
        return out


def start(desk, stop):
    t = threading.Thread(target=desk.run, args=(stop,), daemon=True, name="zero-hero")
    t.start()
    return t
