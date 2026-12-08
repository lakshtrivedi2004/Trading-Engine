#!/usr/bin/env python3
"""
zero_hero_scanner.py - live expiry-day "zero-hero" alert scanner for Nifty (NSE) and Sensex (BSE).

It polls the option chain and scores six triggers on each side (calls / puts):
  T1 move beats the straddle (2 pts)   T2 OI-wall break (1)      T3 writers covering (1)
  T4 cheap-strike ignition (2)         T5 order-book pressure (1) T6 volatility expanding (1)
WATCH at 4+ when the move or a wall break is part of it. HERO ALERT at 5+ only when T1 and T6 fired
plus T2 or T4, between 10:30 AM and 2:55 PM. After a HERO ALERT it paper-tracks the suggested strike and
prints BOOK HALF / TRAIL EXIT / TIME STOP / MOVE FAILING messages. Telegram gets HERO and EXIT messages
(add --tg-watch to also send WATCH).

Data: Angel One SmartAPI, with the repo's .angel.env (ANGEL_API_KEY, ANGEL_CLIENT_ID, ANGEL_PIN,
ANGEL_TOTP_SECRET - the login the BTST desk and gamma_blast use). One login, one WebSocket (SNAP_QUOTE)
for the spot and the expiry's strikes within +-3% of spot - LTP, OI, day volume, best bid / ask and their
quantities; a REST snapshot (getMarketData FULL) only when the socket is quiet. NIFTY options on NFO,
SENSEX on BFO; the lot from Angel's scrip master.
  --replay FILE   replay snapshots saved earlier with --record
  --demo KIND     synthetic expiry day: trend | dead | fair | reversal (to see what alerts look like)
  --selftest      run built-in checks (Angel parsing, offline + demo days)

Examples
  python zero_hero_scanner.py --index NIFTY --record nifty_2026-12-08.jsonl
  python zero_hero_scanner.py --index SENSEX --interval 20
  python zero_hero_scanner.py --index NIFTY --demo trend
  python zero_hero_scanner.py --index NIFTY --replay nifty_2026-12-08.jsonl

Phone alerts (live): the Telegram bot in .angel.env (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID) - or
--tg-token / --tg-chat (env TG_BOT_TOKEN / TG_CHAT_ID); --no-telegram for none.

Settlement rule built in: from 7 Dec 2026 expiring index options stop at 3:30 PM and settle on the
3:00-3:30 PM VWAP, so the "variance clock" below treats 3:00-3:30 PM as an averaging window.

This tool only prints alerts; it never places orders. Not investment advice: thresholds are starting points - replay past
expiries (record them with --record) before trusting them.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import random
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

INDEX_CONFIG = {
    # lot: a fallback - live, the lot comes from Angel's scrip master (Sensex 25 from January 2027)
    "NIFTY": dict(lot=65, step=50, target=2.5, cheap_lo=1.0, cheap_hi=6.0),
    "SENSEX": dict(lot=20, step=100, target=4.0, cheap_lo=2.0, cheap_hi=12.0),
}

# ---- thresholds (starting points; tune with --replay) ----
TH = dict(
    move_ratio=1.5,        # T1: realised move / priced move since the anchor (9:20 or 12:00)
    move_ratio_30m=2.0,    # T1: same over the last 30 minutes
    wall_hold_polls=2,     # T2: refreshes spot must stay beyond the wall
    wall_window_min=30,    # T2: a break counts for this many minutes
    oi_drop=0.07,          # T3: wall OI below peak by this fraction
    ignite_mult=2.0,       # T4: LTP vs its low over the last 20 minutes
    ignite_gain=0.03,      # T4: ...and the gain is at least 3% of the ATM straddle (filters tick noise)
    ignite_vol=3.0,        # T4: last-5-min volume vs average 5-min volume
    book_ratio=1.5,        # T5: bid qty vs ask qty
    iv_expand=1.10,        # T6: implied per-minute sd vs anchor ...
    rv_expand=1.40,        # T6: ... or realised per-minute variance (last 30 min) vs implied
    t1_hold=2,             # T1 must hold for this many refreshes in a row
    hero_after="10:30",    # no HERO ALERT before this time (opening noise) ...
    hero_until="14:55",    # ... or after this time (the 3:00-3:30 PM settlement average gets locked in)
    hero_repeat_min=30,    # a further HERO ALERT on the same side needs this gap (or a score 2 higher)
    watch=4, hero=5,       # score levels
    cooldown_min=15,       # repeat an alert on the same side only if the score rises or after this long
    dead_ratio=0.7,        # dead-day flag at 12:30
)

SETTLE_START, SETTLE_END = 15 * 60, 15 * 60 + 30   # 3:00-3:30 PM averaging window (minutes)
SQRT2PI = math.sqrt(2 * math.pi)


# ----------------------------------------------------------------------------- helpers
def now_ist() -> dt.datetime:
    return dt.datetime.now(IST)


def num(x) -> float:
    """Parse numbers that may arrive as '1,234.50', '-', None or ''."""
    if x is None:
        return 0.0
    if isinstance(x, (int, float)):
        return float(x) if math.isfinite(float(x)) else 0.0
    s = str(x).strip().replace(",", "")
    if s in ("", "-", "--", "null", "None", "NaN"):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def first(d: dict, *keys):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def npdf(z: float) -> float:
    return math.exp(-0.5 * z * z) / SQRT2PI


def ncdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def clock_min(ts: dt.datetime) -> float:
    ts = ts.astimezone(IST)
    return ts.hour * 60 + ts.minute + ts.second / 60.0


def hhmm(t_min: float) -> str:
    t = int(round(t_min * 60))
    return f"{t // 3600:02d}:{(t % 3600) // 60:02d}:{t % 60:02d}"


def var_units(t_min: float) -> float:
    """Remaining variance of the settlement value, in 'minutes of variance' (random-walk model).
    Before 3:00 PM: minutes left to 3:00 + 10 (the 30-min average counts as 10 minutes).
    During 3:00-3:30 PM the average gets locked in: n^3 / (3 L^2) with n minutes left."""
    L = SETTLE_END - SETTLE_START
    if t_min <= SETTLE_START:
        return (SETTLE_START - t_min) + L / 3.0
    n = max(SETTLE_END - t_min, 0.0)
    return n ** 3 / (3.0 * L * L)


def sd_from_straddle(straddle: float, offset: float) -> float:
    """Solve the normal-model straddle s*2*pdf(x/s) + x*(2*cdf(x/s)-1) = straddle for s.
    offset = spot - ATM strike."""
    x = abs(offset)
    if straddle <= x + 1e-9:
        return 1e-6

    def f(s):
        z = x / s
        return s * 2 * npdf(z) + x * (2 * ncdf(z) - 1)

    lo, hi = 1e-6, max(10 * straddle, 1.0)
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if f(mid) < straddle:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def bachelier(mu: float, k: float, s: float, side: str) -> float:
    s = max(s, 1e-9)
    if side == "CE":
        d = (mu - k) / s
        return (mu - k) * ncdf(d) + s * npdf(d)
    d = (k - mu) / s
    return (k - mu) * ncdf(d) + s * npdf(d)


# ----------------------------------------------------------------------------- data model
@dataclass
class Quote:
    ltp: float = 0.0
    oi: float = 0.0
    chg_oi: float = 0.0
    volume: float = 0.0
    iv: float = 0.0
    bid: float = 0.0
    ask: float = 0.0
    bid_qty: float = 0.0
    ask_qty: float = 0.0

    def price(self) -> float:
        if self.bid > 0 and self.ask > 0 and self.ask >= self.bid and (self.ask - self.bid) <= max(0.2 * self.ask, 1.0):
            return 0.5 * (self.bid + self.ask)
        return self.ltp


@dataclass
class Snapshot:
    ts: dt.datetime
    spot: float
    chain: Dict[float, Dict[str, Quote]]
    expiry: str = ""

    def to_json(self) -> str:
        return json.dumps({
            "ts": self.ts.isoformat(), "spot": self.spot, "expiry": self.expiry,
            "chain": {str(k): {s: q.__dict__ for s, q in v.items()} for k, v in self.chain.items()},
        })

    @staticmethod
    def from_json(line: str) -> "Snapshot":
        d = json.loads(line)
        ts = dt.datetime.fromisoformat(d["ts"])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=IST)
        chain = {float(k): {s: Quote(**q) for s, q in v.items()} for k, v in d["chain"].items()}
        return Snapshot(ts, float(d["spot"]), chain, d.get("expiry", ""))


# ----------------------------------------------------------------------------- source: Angel One
ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)            # the repo's arb/ package: Angel login, scrip master, websocket feed

ANGEL_INDEX = {
    # option segment, spot (REST exchange + token), websocket exchange types (1 NSE_CM, 2 NSE_FO, 3 BSE_CM,
    # 4 BSE_FO) - as in gamma_blast.py and arb/config.py
    "NIFTY": dict(segment="NFO", spot_exch="NSE", spot_token="99926000", ws_spot=1, ws_opt=2),
    "BANKNIFTY": dict(segment="NFO", spot_exch="NSE", spot_token="99926009", ws_spot=1, ws_opt=2),
    "SENSEX": dict(segment="BFO", spot_exch="BSE", spot_token="99919000", ws_spot=3, ws_opt=4),
}


def angel_contracts(master: list, index: str) -> Dict[str, dict]:
    """{expiry 'DD-Mon-YYYY': {"lot": n, "legs": [(strike, side, token)]}} from Angel's scrip master."""
    seg = ANGEL_INDEX[index]["segment"]
    by: Dict[dt.date, dict] = {}
    for x in master:
        if x.get("name") != index or x.get("exch_seg") != seg or x.get("instrumenttype") != "OPTIDX":
            continue
        side = str(x.get("symbol", ""))[-2:]
        if side not in ("CE", "PE"):
            continue
        try:
            exp = dt.datetime.strptime(str(x["expiry"]).upper(), "%d%b%Y").date()
            k = float(x["strike"]) / 100.0
            lot = int(float(x.get("lotsize") or 0))
        except (KeyError, TypeError, ValueError):
            continue
        by.setdefault(exp, {"lot": lot, "legs": []})["legs"].append((k, side, str(x["token"])))
    return {d.strftime("%d-%b-%Y"): v for d, v in sorted(by.items())}


def angel_quote(row: dict) -> Quote:
    """A Quote from a getMarketData FULL row (rupees; depth = the best 5 bids / asks)."""
    depth = row.get("depth") or {}
    buy = (depth.get("buy") or [{}])[0] or {}
    sell = (depth.get("sell") or [{}])[0] or {}
    return Quote(ltp=num(row.get("ltp")), oi=num(row.get("opnInterest")), volume=num(row.get("tradeVolume")),
                 bid=num(buy.get("price")), ask=num(sell.get("price")),
                 bid_qty=num(buy.get("quantity")), ask_qty=num(sell.get("quantity")))


def angel_snapshot(legs, quotes: Dict[str, Quote], spot: float, ts: dt.datetime, expiry: str) -> Snapshot:
    """The chain {strike: {side: Quote}} for the subscribed legs that have a price."""
    chain: Dict[float, Dict[str, Quote]] = {}
    for k, side, tok in legs:
        q = quotes.get(tok)
        if q is not None and (q.ltp > 0 or q.bid > 0 or q.ask > 0):
            chain.setdefault(k, {})[side] = q
    return Snapshot(ts, spot, chain, expiry)


def _market_hours() -> bool:
    now = now_ist()
    return now.weekday() < 5 and 9 * 60 + 15 <= clock_min(now) <= 15 * 60 + 30


class AngelSource:
    """Angel One SmartAPI with the repo's .angel.env (arb.config.Credentials: ANGEL_API_KEY, ANGEL_CLIENT_ID,
    ANGEL_PIN, ANGEL_TOTP_SECRET - the login the BTST desk and gamma_blast use). One login and one WebSocket
    (arb.feed.MarketFeed, SNAP_QUOTE: LTP, OI, day volume, best bid / ask and their quantities) for the
    index spot and the expiry's strikes within +-band of spot. fetch() reads the socket's memory, so a poll
    costs no API call and no rate limit. The spot moving past 60% of the band subscribes again around the
    new spot. No ticks (socket down, market shut): a REST getMarketData FULL snapshot, at most every 30 s.
    websocket=False (btst/zerohero.py in the expiry service): no socket of its own - each fetch() one
    snapshot of the spot and the strikes around it: from quotes_fn (the expiry recorder's websocket,
    btst/expiryrec.py) when it has them, else REST (50 tokens a call). last_src says which.
    Angel has no previous-day OI, so chg_oi stays 0 (no trigger uses it); IV is not given (none uses it)."""
    BATCH = 50                                       # getMarketData: at most 50 tokens a call
    TOKEN_ERRORS = ("AG8001", "AG8002", "AG8003")    # invalid / expired / missing token: log in again

    def __init__(self, index: str = "NIFTY", expiry: Optional[str] = None, band: float = 0.03, log=None,
                 session=None, master=None, websocket: bool = True, quotes_fn=None):
        self.index, self.cfg, self.band, self.ws = index, ANGEL_INDEX[index], band, websocket
        self.quotes_fn, self.last_src = quotes_fn, None
        self.log = log or (lambda m: print(f"[angel] {m}", file=sys.stderr, flush=True))
        if session is None:
            from arb.config import Credentials
            from arb.feed import AngelSession
            creds = Credentials.load()
            if creds.missing():
                raise RuntimeError(f"Angel credentials missing in .angel.env: {creds.missing()}")
            session = AngelSession(creds).login(retry_for_sec=120.0, log=self.log)
            self.log("Angel login ok")
        self.session = session
        if master is None:
            from arb.instruments import load_scrip_master
            master, how = load_scrip_master()
            self.log(f"scrip master: {how}")
        self.contracts = angel_contracts(master, index)
        if not self.contracts:
            raise RuntimeError(f"no {index} options ({self.cfg['segment']}) in Angel's scrip master")
        self.expiry = self._pick(expiry)
        self.lot = self.contracts[self.expiry]["lot"] or INDEX_CONFIG[index]["lot"]
        self.feed, self.center, self.legs = None, None, []
        self._rest_at = 0.0

    def _pick(self, expiry: Optional[str]) -> str:
        if not expiry:
            return pick_expiry(list(self.contracts))
        want = parse_date(expiry)
        for e in self.contracts:
            if parse_date(e) == want:
                return e
        raise RuntimeError(f"{self.index} expiry {expiry} is not in Angel's scrip master "
                           f"(the next ones: {list(self.contracts)[:4]})")

    def expiries(self) -> List[str]:
        return list(self.contracts)

    # -- REST (start-up spot, and the fallback when the socket is quiet)
    def _rest(self, exch_tokens: Dict[str, List[str]]) -> Dict[str, dict]:
        api, out = self.session.api, {}
        flat = [(ex, t) for ex, toks in exch_tokens.items() for t in toks]
        for i in range(0, len(flat), self.BATCH):
            part: Dict[str, List[str]] = {}
            for ex, t in flat[i:i + self.BATCH]:
                part.setdefault(ex, []).append(t)
            if i:
                time.sleep(0.12)                     # Angel's quote limit: 10 a second
            r = api.getMarketData("FULL", part)
            if isinstance(r, dict) and not r.get("status") and r.get("errorcode") in self.TOKEN_ERRORS:
                self.session.login()
                r = api.getMarketData("FULL", part)
            if not (isinstance(r, dict) and r.get("status") and r.get("data")):
                msg = (r.get("message") or r.get("errorcode")) if isinstance(r, dict) else r
                raise RuntimeError(f"Angel market data refused: {str(msg)[:160]}")
            for row in r["data"].get("fetched") or []:
                out[str(row.get("symbolToken"))] = row
        return out

    def _legs_around(self, spot: float):
        return [lg for lg in self.contracts[self.expiry]["legs"] if abs(lg[0] / spot - 1) <= self.band]

    # -- websocket
    def _subscribe(self, spot: float, why: str):
        from arb.feed import MarketFeed
        legs = self._legs_around(spot)
        if self.feed is not None:
            self.feed.stop()
        f = MarketFeed(self.session, len(legs) + 4, correlation_id="zerohero01", log=self.log, stale_sec=30.0,
                       market_open=_market_hours)
        f.register(self.cfg["spot_token"], self.cfg["ws_spot"])
        for _, _, tok in legs:
            f.register(tok, self.cfg["ws_opt"])
        f.start()
        self.feed, self.center, self.legs = f, spot, legs
        ks = sorted({k for k, _, _ in legs})
        self.log(f"websocket ({why}): {self.index} {self.expiry}, spot {spot:,.2f}, {len(legs)} options "
                 f"{ks[0]:g}-{ks[-1]:g} (+-{100 * self.band:g}%), lot {self.lot}")
        deadline = time.time() + 12                  # let the first snapshot ticks arrive
        while time.time() < deadline and (self._ws_spot() <= 0 or self._coverage() < 0.8):
            time.sleep(0.2)

    def _ws_spot(self) -> float:
        st = self.feed.store
        s = st.slot_of_token.get(self.cfg["spot_token"])
        return float(st.ltp[s]) if s is not None and st.tick_count[s] > 0 else 0.0

    def _coverage(self) -> float:
        st = self.feed.store
        slots = [st.slot_of_token[t] for _, _, t in self.legs]
        return float((st.tick_count[slots] > 0).mean()) if slots else 0.0

    def _rest_spot(self) -> float:
        q = self._rest({self.cfg["spot_exch"]: [self.cfg["spot_token"]]})
        spot = num((q.get(self.cfg["spot_token"]) or {}).get("ltp"))
        if spot <= 0:
            raise RuntimeError(f"{self.index} spot not read from Angel")
        return spot

    def _rest_poll(self) -> Snapshot:
        """REST only: the strikes around the spot, picked again when the spot leaves 60% of the band."""
        if self.center is None:
            spot = self._rest_spot()
            self.center, self.legs = spot, self._legs_around(spot)
            self.log(f"REST: {self.index} {self.expiry}, spot {spot:,.2f}, {len(self.legs)} options (+-"
                     f"{100 * self.band:g}%), lot {self.lot}")
        got = None
        if self.quotes_fn is not None:
            try:
                got = self.quotes_fn([t for _, _, t in self.legs])
            except Exception as e:
                self.log(f"websocket quotes not read ({e!r}) - REST")
        if got:
            spot, quotes = got
            snap, self.last_src = angel_snapshot(self.legs, quotes, spot, now_ist(), self.expiry), "websocket"
        else:
            snap, self.last_src = self._rest_snapshot(min_gap=0.0), "REST"
        if abs(snap.spot / self.center - 1) > 0.6 * self.band:       # the next look reads the new strikes
            self.log(f"spot {snap.spot:,.0f} left the band around {self.center:,.0f} - strikes picked again")
            self.center, self.legs = snap.spot, self._legs_around(snap.spot)
        return snap

    def fetch(self) -> Optional[Snapshot]:
        """The chain now; None when there is nothing new to give (no ticks, REST taken under 30 s ago)."""
        if not self.ws:
            return self._rest_poll()
        if self.feed is None:
            self._subscribe(self._rest_spot(), "start")
        spot = self._ws_spot()
        if spot > 0 and abs(spot / self.center - 1) > 0.6 * self.band:
            self._subscribe(spot, f"spot {spot:,.0f} left the band around {self.center:,.0f}")
            spot = self._ws_spot()
        if spot > 0 and self._coverage() >= 0.5:
            st, quotes = self.feed.store, {}
            for _, _, tok in self.legs:
                s = st.slot_of_token[tok]
                if st.tick_count[s] > 0:
                    quotes[tok] = Quote(ltp=float(st.ltp[s]), oi=float(st.oi[s]), volume=float(st.volume[s]),
                                        bid=float(st.bid[s]), ask=float(st.ask[s]),
                                        bid_qty=float(st.bid_qty[s]), ask_qty=float(st.ask_qty[s]))
            return angel_snapshot(self.legs, quotes, spot, now_ist(), self.expiry)
        return self._rest_snapshot()

    def _rest_snapshot(self, min_gap: float = 30.0) -> Optional[Snapshot]:
        if time.time() - self._rest_at < min_gap:
            return None
        self._rest_at = time.time()
        q = self._rest({self.cfg["spot_exch"]: [self.cfg["spot_token"]],
                        self.cfg["segment"]: [t for _, _, t in self.legs]})
        spot = num((q.get(self.cfg["spot_token"]) or {}).get("ltp"))
        if spot <= 0:
            raise RuntimeError(f"{self.index} spot not read (websocket and REST)")
        if self.ws:
            self.log("no websocket ticks - a REST snapshot (at most every 30 s)")
        return angel_snapshot(self.legs, {t: angel_quote(r) for t, r in q.items()}, spot, now_ist(), self.expiry)

    def close(self):
        if self.feed is not None:
            self.feed.stop()


DATE_FORMATS = ("%d-%b-%Y", "%d%b%Y", "%d %b %Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %B %Y", "%d-%B-%Y",
                "%Y-%m-%dT%H:%M:%S", "%d-%b-%Y %H:%M:%S")


def parse_date(text: str) -> Optional[dt.date]:
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return dt.datetime.strptime(str(text).strip().title() if fmt == "%d%b%Y" else str(text).strip(),
                                        fmt).date()
        except ValueError:
            continue
    return None


def pick_expiry(expiries: List[str], _fmt_hint: str = "") -> str:
    """Nearest expiry on or after today (08-Dec-2026, 08DEC2026, 2026-12-08 ...)."""
    today = now_ist().date()
    parsed = sorted((d, e) for e in expiries if (d := parse_date(e)) and d >= today)
    if not parsed:
        raise RuntimeError(f"no upcoming expiry found in {expiries[:5]} - pass --expiry")
    return parsed[0][1]


def expiry_is_today(expiry: str) -> Optional[bool]:
    d = parse_date(expiry)
    return None if d is None else d == now_ist().date()


# ----------------------------------------------------------------------------- alerts
class Alerter:
    def __init__(self, tg_token: Optional[str] = None, tg_chat: Optional[str] = None,
                 beep: bool = True, log_path: Optional[str] = None, quiet: bool = False, tg_watch: bool = False):
        self.tg_token, self.tg_chat, self.beep, self.quiet = tg_token, tg_chat, beep, quiet
        self.tg_levels = {"HERO ALERT", "EXIT"} | ({"WATCH"} if tg_watch else set())
        self.log = open(log_path, "a", encoding="utf-8") if log_path else None
        self.sent: List[str] = []

    def status(self, line: str):
        if not self.quiet:
            print(line, flush=True)

    def alert(self, level: str, text: str):
        msg = f"[{level}] {text}"
        self.sent.append(msg)
        colour = {"HERO ALERT": "\033[1;92m", "WATCH": "\033[1;93m", "EXIT": "\033[1;91m",
                  "INFO": "\033[1;96m"}.get(level, "")
        if not self.quiet:
            print(f"{colour}{msg}\033[0m" + ("\a" if self.beep and level != "INFO" else ""), flush=True)
        if self.log:
            self.log.write(msg + "\n")
            self.log.flush()
        if self.tg_token and self.tg_chat and level in self.tg_levels:
            try:
                body = urllib.parse.urlencode({"chat_id": self.tg_chat, "text": msg}).encode()
                urllib.request.urlopen(f"https://api.telegram.org/bot{self.tg_token}/sendMessage", body, timeout=5)
            except Exception as exc:
                print(f"[telegram] send failed: {exc}", file=sys.stderr)


# ----------------------------------------------------------------------------- engine
@dataclass
class Anchor:
    t: float
    spot: float
    sd_min: float
    tau: float


class Engine:
    def __init__(self, index: str, alerter: Alerter, anchors=("09:20", "12:00")):
        self.index = index
        self.cfg = INDEX_CONFIG[index]
        self.al = alerter
        self.anchor_times = [int(a[:2]) * 60 + int(a[3:]) for a in anchors]
        self.anchors: Dict[int, Anchor] = {}
        self.hist: deque = deque(maxlen=5000)          # (t, spot, sd_min, tau)
        self.low: Dict[Tuple[float, str], float] = {}  # lowest LTP since 11:00
        self.vol_hist: Dict[Tuple[float, str], deque] = defaultdict(lambda: deque(maxlen=400))
        self.ltp_hist: Dict[Tuple[float, str], deque] = defaultdict(lambda: deque(maxlen=400))
        self.vol_base: Dict[Tuple[float, str], Tuple[float, float]] = {}
        self.oi_peak: Dict[Tuple[float, str], float] = {}
        self.oi_hist: Dict[Tuple[float, str], deque] = defaultdict(lambda: deque(maxlen=400))
        self.pending_wall: Dict[str, Optional[float]] = {"CE": None, "PE": None}
        self.beyond: Dict[str, int] = {"CE": 0, "PE": 0}
        self.t1_run: Dict[str, int] = {"CE": 0, "PE": 0}
        self.last_hero: Dict[str, float] = {"CE": -1e9, "PE": -1e9}
        self.broken: Dict[str, Optional[Tuple[float, float]]] = {"CE": None, "PE": None}
        self.last_alert: Dict[str, Tuple[int, float]] = {"CE": (0, -1e9), "PE": (0, -1e9)}
        self.morning = [math.inf, -math.inf]
        self.dead_checked = False
        self.position: Optional[dict] = None
        self.last_status_t = -1e9
        self.scores: List[dict] = []                   # for tests / analysis

    # -- small utilities
    def _hist_at(self, t_target: float):
        best = None
        for row in self.hist:
            if row[0] <= t_target:
                best = row
            else:
                break
        return best

    @staticmethod
    def _ratio(spot, a_spot, a_sd, a_tau, tau):
        dv = a_tau - tau
        if dv <= 0.5 or a_sd <= 0:
            return 0.0
        return (spot - a_spot) / (a_sd * math.sqrt(dv))

    def update(self, snap: Snapshot) -> Optional[dict]:
        t = clock_min(snap.ts)
        if t >= SETTLE_END - 0.5 or t < 9 * 60 + 15 or not snap.chain or snap.spot <= 0:
            return None
        spot, cfg = snap.spot, self.cfg
        strikes = sorted(snap.chain)
        atm = min(strikes, key=lambda k: abs(k - spot))
        ce_atm, pe_atm = snap.chain[atm].get("CE"), snap.chain[atm].get("PE")
        if not ce_atm or not pe_atm:
            return None
        straddle = ce_atm.price() + pe_atm.price()
        if straddle <= 0:
            return None
        tau = var_units(t)
        sd_rem = sd_from_straddle(straddle, spot - atm)
        sd_min = sd_rem / math.sqrt(max(tau, 1e-6))
        self.hist.append((t, spot, sd_min, tau))

        for at in self.anchor_times:
            if at not in self.anchors and t >= at:
                self.anchors[at] = Anchor(t, spot, sd_min, tau)
        if t < 12 * 60:
            self.morning[0] = min(self.morning[0], spot)
            self.morning[1] = max(self.morning[1], spot)

        # ---- move-vs-straddle ratios
        usable = [a for at, a in sorted(self.anchors.items()) if t - a.t >= 15]
        anchor = usable[-1] if usable else None
        r_anchor = self._ratio(spot, anchor.spot, anchor.sd_min, anchor.tau, tau) if anchor else 0.0
        h30 = self._hist_at(t - 30) if t - self.hist[0][0] >= 25 else None
        r30 = self._ratio(spot, h30[1], h30[2], h30[3], tau) if h30 else 0.0
        iv_ratio = sd_min / anchor.sd_min if anchor and anchor.sd_min > 0 else 1.0
        rv_ratio = self._rv_ratio(t)

        # ---- per-strike tracking
        for k in strikes:
            for side, q in snap.chain[k].items():
                key = (k, side)
                if t >= 11 * 60 and q.ltp > 0:
                    self.low[key] = min(self.low.get(key, q.ltp), q.ltp)
                self.ltp_hist[key].append((t, q.ltp))
                self.vol_hist[key].append((t, q.volume))
                if key not in self.vol_base and t >= 11 * 60:
                    self.vol_base[key] = (t, q.volume)
                self.oi_peak[key] = max(self.oi_peak.get(key, 0.0), q.oi)
                self.oi_hist[key].append((t, q.oi))

        width = max(2.5 * straddle, 4 * cfg["step"])
        out = {"t": t, "spot": spot, "straddle": straddle, "r_anchor": r_anchor, "r30": r30,
               "iv_ratio": iv_ratio, "rv_ratio": rv_ratio, "sides": {}}
        for side in ("CE", "PE"):
            out["sides"][side] = self._score_side(side, snap, t, spot, straddle, width, r_anchor, r30,
                                                  iv_ratio, rv_ratio, sd_min, tau)
        self.scores.append(out)

        self._dead_day_check(t, spot, iv_ratio)
        self._alerts(snap, out, t)
        self._track_position(snap, out, t)
        if t - self.last_status_t >= 5:
            self.last_status_t = t
            ce, pe = out["sides"]["CE"], out["sides"]["PE"]
            self.al.status(f"{hhmm(t)} {self.index} {spot:,.2f} | straddle {straddle:.1f} | move/straddle "
                           f"{r_anchor:+.2f} (30m {r30:+.2f}) | IV x{iv_ratio:.2f} RV x{rv_ratio:.2f} | score CE {ce['score']} PE {pe['score']}")
        return out

    def _rv_ratio(self, t: float) -> float:
        """Realised variance per minute over the last 30 minutes / implied variance per minute."""
        rows = [r for r in self.hist if r[0] >= t - 30]
        if len(rows) < 20:
            return 1.0
        rv = sum((b[1] - a[1]) ** 2 for a, b in zip(rows, rows[1:]))
        iv = sum(((a[2] + b[2]) / 2) ** 2 * (b[0] - a[0]) for a, b in zip(rows, rows[1:]))
        return rv / iv if iv > 0 else 1.0

    def _score_side(self, side, snap, t, spot, straddle, width, r_anchor, r30, iv_ratio, rv_ratio, sd_min, tau):
        cfg, sgn = self.cfg, (1 if side == "CE" else -1)
        strikes = sorted(snap.chain)
        otm = [k for k in strikes if (k - spot) * sgn > 0 and side in snap.chain[k]]
        near = [k for k in otm if abs(k - spot) <= width]
        trig = {}

        # T1 move beats the straddle (stricter for the short 30-minute window: it is tested more often)
        r_side = max(sgn * r_anchor, sgn * r30)
        raw_t1 = sgn * r_anchor >= TH["move_ratio"] or sgn * r30 >= TH["move_ratio_30m"]
        self.t1_run[side] = self.t1_run[side] + 1 if raw_t1 else 0
        trig["T1"] = self.t1_run[side] >= TH["t1_hold"]

        # T2 wall break
        wall = max(near, key=lambda k: snap.chain[k][side].oi, default=None)
        pw = self.pending_wall[side]
        if pw is not None and (spot - pw) * sgn > 0:
            self.beyond[side] += 1
            if self.beyond[side] >= TH["wall_hold_polls"]:
                self.broken[side] = (pw, t)
                self.pending_wall[side], self.beyond[side] = wall, 0
        else:
            self.beyond[side] = 0
            self.pending_wall[side] = wall
        br = self.broken[side]
        trig["T2"] = bool(br and t - br[1] <= TH["wall_window_min"] and (spot - br[0]) * sgn > 0)

        # T3 writers covering at the broken (or current) wall: its OI is well below its intraday peak
        t3 = False
        wk = br[0] if br and t - br[1] <= TH["wall_window_min"] else wall
        if wk is not None and side in snap.chain.get(wk, {}):
            peak = self.oi_peak.get((wk, side), 0.0)
            cur = snap.chain[wk][side].oi
            t3 = peak > 0 and cur <= (1 - TH["oi_drop"]) * peak
        trig["T3"] = t3

        # T4 ignition at a cheap OTM strike: doubled off its 20-minute low on a volume burst
        best = None
        for k in otm:
            q = snap.chain[k].get(side)
            if not q or q.ltp < cfg["cheap_lo"]:
                continue
            recent = [p for (tt, p) in self.ltp_hist[(k, side)] if tt >= t - 20 and p > 0]
            low = min(recent) if recent else 0.0
            if not low or low > cfg["cheap_hi"]:
                continue
            if q.ltp - low < max(0.5 * cfg["cheap_lo"], TH["ignite_gain"] * straddle):
                continue
            mult = q.ltp / low
            vh = self.vol_hist[(k, side)]
            v5 = [v for (tt, v) in vh if tt <= t - 5]
            vol5 = q.volume - v5[-1] if v5 else 0.0
            base = self.vol_base.get((k, side))
            avg5 = (q.volume - base[1]) / max((t - base[0]) / 5.0, 1.0) if base else 0.0
            if mult >= TH["ignite_mult"] and vol5 > 0 and vol5 >= TH["ignite_vol"] * max(avg5, 1e-9):
                if best is None or mult > best[1]:
                    best = (k, mult)
        trig["T4"] = best is not None

        # candidate strikes: (1) nearest the target premium, (2) just beyond the next wall if still cheap,
        # (3) the ignition strike
        cands = []
        priced = [k for k in otm if snap.chain[k][side].ltp > 0]
        if priced:
            cands.append(min(priced, key=lambda k: abs(snap.chain[k][side].ltp - cfg["target"])))
        if wall is not None:
            beyond = [k for k in otm if (k - wall) * sgn > 0 and 0 < snap.chain[k][side].ltp <= 4 * cfg["target"]]
            if beyond:
                cands.append(min(beyond, key=lambda k: abs(k - wall)))
        if best:
            cands.append(best[0])
        cands = list(dict.fromkeys(cands))

        # T5 order-book pressure at the first candidate with a book
        t5 = False
        for k in cands:
            q = snap.chain[k][side]
            if q.ask_qty > 0 and q.bid_qty > 0:
                t5 = q.bid_qty >= TH["book_ratio"] * q.ask_qty
                break
        trig["T5"] = t5

        # T6 volatility expanding: market makers raising implied vol, or the index moving more per minute than priced
        trig["T6"] = iv_ratio >= TH["iv_expand"] or rv_ratio >= TH["rv_expand"]

        score = 2 * trig["T1"] + trig["T2"] + trig["T3"] + 2 * trig["T4"] + trig["T5"] + trig["T6"]
        s_rem = sd_min * math.sqrt(max(tau, 1e-6))
        cand_info = []
        for k in cands:
            q = snap.chain[k][side]
            recent = [p for (tt, p) in self.ltp_hist[(k, side)] if tt >= t - 20 and p > 0]
            low20 = min(recent) if recent else q.ltp
            p_itm = 1 - ncdf(sgn * (k - spot) / max(s_rem, 1e-9))
            cand_info.append(dict(strike=k, ltp=q.ltp, dist_straddles=abs(k - spot) / straddle,
                                  low20=low20, p_itm=p_itm, lot_cost=q.ltp * cfg["lot"]))
        return dict(score=int(score), trig=trig, wall=wall, broken=br, r_side=r_side, cands=cand_info)

    def _dead_day_check(self, t, spot, iv_ratio):
        if self.dead_checked or t < 12 * 60 + 30:
            return
        self.dead_checked = True
        a = self.anchors.get(self.anchor_times[0])
        if not a:
            return
        r = abs(self._ratio(spot, a.spot, a.sd_min, a.tau, var_units(t)))
        inside = self.morning[0] <= spot <= self.morning[1]
        if r < TH["dead_ratio"] and iv_ratio < 1.0 and inside:
            self.al.alert("INFO", f"{hhmm(t)} {self.index}: DEAD-DAY SIGNS - move/straddle {r:.2f}, vol not "
                                  f"expanding, spot inside the morning range. Zero-hero odds are poor today.")

    def _alerts(self, snap, out, t):
        for side in ("CE", "PE"):
            s = out["sides"][side]
            score, trig = s["score"], s["trig"]
            last_score, last_t = self.last_alert[side]
            fired = [k for k, v in trig.items() if v]
            hero_after = int(TH["hero_after"][:2]) * 60 + int(TH["hero_after"][3:])
            hero_until = int(TH["hero_until"][:2]) * 60 + int(TH["hero_until"][3:])
            if (score >= TH["hero"] and trig["T1"] and trig["T6"] and (trig["T2"] or trig["T4"])
                    and hero_after <= t <= hero_until):
                level = "HERO ALERT"
            elif (score >= TH["watch"] and (trig["T1"] or trig["T2"]) and t - self.last_hero[side] > 30
                  and t <= hero_until + 15):
                level = "WATCH"
            else:
                continue
            gap = TH["hero_repeat_min"] if level == "HERO ALERT" and t - self.last_hero[side] < 60 else TH["cooldown_min"]
            if score < last_score + 2 and t - last_t < gap:
                continue
            self.last_alert[side] = (score, t)
            if level == "HERO ALERT":
                self.last_hero[side] = t
            cands = "; ".join(
                f"{c['strike']:.0f}{side} Rs{c['ltp']:.2f} (was Rs{c['low20']:.2f} 20 min ago at the low, "
                f"{c['dist_straddles']:.1f} straddles away, model ITM {100 * c['p_itm']:.0f}%, lot Rs{c['lot_cost']:.0f})"
                for c in s["cands"][:3])
            wall = f"broken wall {s['broken'][0]:.0f}" if s["broken"] else (
                f"wall {s['wall']:.0f}" if s["wall"] else "no wall")
            self.al.alert(level, f"{hhmm(t)} {self.index} {side} score {score} [{','.join(fired)}] "
                                 f"spot {out['spot']:,.2f} move/straddle {s['r_side']:+.2f} {wall} | {cands}")
            if level == "HERO ALERT" and (self.position is None or self.position["done"]) and s["cands"]:
                c = s["cands"][0]
                if c["ltp"] > 0:
                    self.position = dict(side=side, strike=c["strike"], entry=c["ltp"], peak=c["ltp"],
                                         half=False, done=False, time_stop=False)

    def _track_position(self, snap, out, t):
        p = self.position
        if not p or p["done"]:
            return
        q = snap.chain.get(p["strike"], {}).get(p["side"])
        if not q:
            return
        px = q.ltp
        p["peak"] = max(p["peak"], px)
        tag = f"{p['strike']:.0f}{p['side']} (alert price Rs{p['entry']:.2f}, now Rs{px:.2f}, peak Rs{p['peak']:.2f})"
        if not p["half"] and px >= 3 * p["entry"]:
            p["half"] = True
            self.al.alert("EXIT", f"{hhmm(t)} BOOK HALF at 3x: {tag}")
        if p["peak"] >= 2 * p["entry"] and px <= 0.5 * p["peak"]:
            p["done"] = True
            self.al.alert("EXIT", f"{hhmm(t)} TRAIL EXIT - fell to half its peak: {tag}")
            return
        if t >= 15 * 60 + 10 and not p["time_stop"]:
            p["time_stop"] = True
            itm = (out["spot"] - p["strike"]) * (1 if p["side"] == "CE" else -1)
            self.al.alert("EXIT", f"{hhmm(t)} TIME STOP 3:10 PM - settlement average is mostly locked "
                                  f"({'in the money by %.0f pts' % itm if itm > 0 else 'still OTM'}): {tag}")
        s = out["sides"][p["side"]]
        br = s["broken"]
        if br and s["r_side"] < 0.5 and (out["spot"] - br[0]) * (1 if p["side"] == "CE" else -1) < 0:
            p["done"] = True
            self.al.alert("EXIT", f"{hhmm(t)} MOVE FAILING - back inside the wall {br[0]:.0f}: {tag}")


# ----------------------------------------------------------------------------- demo day generator
def demo_day(index: str, kind: str = "trend", seed: int = 3, straddle_920: Optional[float] = None,
             date: dt.date = dt.date(2026, 12, 8)) -> List[Snapshot]:
    """Synthetic expiry day (1-minute snapshots) for testing the alert logic. Not market data."""
    rnd = random.Random(seed)
    cfg = INDEX_CONFIG[index]
    s0 = 25600.0 if index == "NIFTY" else 83400.0
    step = cfg["step"]
    if straddle_920 is None:
        straddle_920 = 170.0 if index == "NIFTY" else 554.0
    sd_min_imp = (straddle_920 / (2 * npdf(0))) / math.sqrt(var_units(9 * 60 + 20))
    strikes = [round(s0 / step) * step + i * step for i in range(-40, 41)]
    call_wall = (math.floor(s0 / (4 * step)) + 1) * 4 * step + 2 * step   # big call OI above spot
    put_wall = (math.ceil(s0 / (4 * step)) - 1) * 4 * step - 2 * step     # big put OI below spot
    oi = {}
    for k in strikes:
        base_ce = 4000 * math.exp(-max(k - s0, 0) / (6 * step)) + 300
        base_pe = 4000 * math.exp(-max(s0 - k, 0) / (6 * step)) + 300
        oi[(k, "CE")] = base_ce * (1 + (2.5 if k % (2 * step) == 0 else 0) + (6 if k == call_wall else 0)) if k >= s0 - 2 * step else 400.0
        oi[(k, "PE")] = base_pe * (1 + (2.5 if k % (2 * step) == 0 else 0) + (6 if k == put_wall else 0)) if k <= s0 + 2 * step else 400.0
    vol = {key: 0.0 for key in oi}
    prev_px: Dict[Tuple[float, str], float] = {}
    snaps: List[Snapshot] = []
    spot = s0
    for minute in range(9 * 60 + 16, 15 * 60 + 30):
        # realised path
        if kind == "dead":
            drift, real = 0.0, 0.55
        elif kind == "fair":
            drift, real = 0.0, 1.0
        elif kind == "trend":
            drift, real = (0.0, 0.9) if minute < 12 * 60 + 40 else (0.010 * s0 / 100.0, 1.3)
        else:  # reversal: grind down in the morning, rip up after 13:00
            drift, real = (-0.0035 * s0 / 100.0, 0.8) if minute < 13 * 60 else (0.012 * s0 / 100.0, 1.3)
        d_spot = drift + rnd.gauss(0, 1) * sd_min_imp * real
        spot += d_spot
        iv_mult = 1.0 if kind in ("dead", "fair") or minute < 12 * 60 + 50 else 1.15
        s_rem = sd_min_imp * iv_mult * math.sqrt(max(var_units(minute), 1e-6))
        chain = {}
        for k in strikes:
            ent = {}
            for side in ("CE", "PE"):
                px = max(round(bachelier(spot, k, s_rem, side) / 0.05) * 0.05, 0.05)
                key = (k, side)
                prev = prev_px.get(key, px)
                rising = px > prev
                sgn = 1 if side == "CE" else -1
                dist = (k - spot) * sgn                                    # >0 = OTM
                # writers cover as spot runs at their strike; fresh writing on the other side
                if 0 < dist < 1.2 * s_rem and d_spot * sgn > 0:
                    oi[key] *= 1 - min(0.03, 0.4 * abs(d_spot) / max(s_rem, 1))
                elif dist < 0 and d_spot * sgn > 0:
                    oi[key] *= 1.002
                elif 0 < dist < 2 * s_rem:
                    oi[key] *= 1.001
                activity = 1 + 8 * abs(px - prev) / max(prev, 0.05)
                vol[key] += (oi[key] * 0.02 + 50) * activity * (0.8 + 0.4 * rnd.random())
                bq, aq = (1800, 900) if rising else (900, 1300)
                ent[side] = Quote(ltp=px, oi=round(oi[key]), volume=round(vol[key]), bid=max(px - 0.05, 0.05),
                                  ask=px + 0.05, bid_qty=bq, ask_qty=aq)
                prev_px[key] = px
            chain[k] = ent
        ts = dt.datetime.combine(date, dt.time(minute // 60, minute % 60), tzinfo=IST)
        snaps.append(Snapshot(ts, round(spot, 2), chain, date.strftime("%d-%b-%Y")))
    return snaps


# ----------------------------------------------------------------------------- self test
SAMPLE_MASTER = [
    {"name": "NIFTY", "exch_seg": "NFO", "instrumenttype": "OPTIDX", "symbol": "NIFTY08DEC2625800CE",
     "token": "42754", "strike": "2580000.000000", "expiry": "08DEC2026", "lotsize": "65"},
    {"name": "NIFTY", "exch_seg": "NFO", "instrumenttype": "OPTIDX", "symbol": "NIFTY08DEC2625800PE",
     "token": "42755", "strike": "2580000.000000", "expiry": "08DEC2026", "lotsize": "65"},
    {"name": "NIFTY", "exch_seg": "NFO", "instrumenttype": "OPTIDX", "symbol": "NIFTY15DEC2625800CE",
     "token": "50001", "strike": "2580000.000000", "expiry": "15DEC2026", "lotsize": "65"},
    {"name": "NIFTY", "exch_seg": "NFO", "instrumenttype": "FUTIDX", "symbol": "NIFTY29DEC26FUT",
     "token": "60001", "strike": "-1", "expiry": "29DEC2026", "lotsize": "65"},
    {"name": "SENSEX", "exch_seg": "BFO", "instrumenttype": "OPTIDX", "symbol": "SENSEX26D1083400CE",
     "token": "870001", "strike": "8340000.000000", "expiry": "10DEC2026", "lotsize": "20"},
]
SAMPLE_ROW = {"symbolToken": "42754", "ltp": 2.5, "opnInterest": 300000, "tradeVolume": 2500000,
              "depth": {"buy": [{"price": 2.45, "quantity": 9750, "orders": 12}],
                        "sell": [{"price": 2.55, "quantity": 6500, "orders": 9}]}}


class _FakeApi:
    """getMarketData FULL as Angel answers it - for the offline checks."""

    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def getMarketData(self, mode, exch_tokens):
        toks = [t for ts in exch_tokens.values() for t in ts]
        self.calls.append((mode, len(toks)))
        return {"status": True, "data": {"fetched": [self.rows[t] for t in toks if t in self.rows]}}


def run_snapshots(index: str, snaps: List[Snapshot], quiet: bool) -> Tuple[Engine, Alerter]:
    al = Alerter(beep=False, quiet=quiet)
    eng = Engine(index, al)
    for s in snaps:
        eng.update(s)
    return eng, al


def selftest() -> int:
    ok = True
    q = angel_quote(SAMPLE_ROW)
    ok &= q.ltp == 2.5 and q.oi == 300000 and q.bid == 2.45 and q.ask == 2.55 and q.bid_qty == 9750 \
        and q.ask_qty == 6500 and q.volume == 2500000
    c = angel_contracts(SAMPLE_MASTER, "NIFTY")
    ok &= list(c) == ["08-Dec-2026", "15-Dec-2026"] and c["08-Dec-2026"]["lot"] == 65 \
        and sorted(c["08-Dec-2026"]["legs"]) == [(25800.0, "CE", "42754"), (25800.0, "PE", "42755")]
    ok &= list(angel_contracts(SAMPLE_MASTER, "SENSEX")) == ["10-Dec-2026"]
    ok &= parse_date("08DEC2026") == dt.date(2026, 12, 8) == parse_date("08-Dec-2026")
    # the REST fallback, batched 50 a call: 120 legs + the spot -> 3 calls
    legs = [(25000.0 + 50 * i, side, f"{i}{side}") for i in range(60) for side in ("CE", "PE")]
    rows = {t: dict(SAMPLE_ROW, symbolToken=t, ltp=10.0 + i) for i, (_, _, t) in enumerate(legs)}
    rows["99926000"] = {"symbolToken": "99926000", "ltp": 26012.5}
    api = _FakeApi(rows)
    master = [{"name": "NIFTY", "exch_seg": "NFO", "instrumenttype": "OPTIDX", "symbol": f"NIFTY08DEC26{k:g}{sd}",
               "token": t, "strike": str(k * 100), "expiry": "08DEC2026", "lotsize": "65"} for k, sd, t in legs]
    src = AngelSource("NIFTY", expiry="08DEC2026", session=SimpleNamespace(api=api, login=lambda: None),
                      master=master, log=lambda m: None)
    src.legs = src.contracts["08-Dec-2026"]["legs"]
    snap = src._rest_snapshot()
    ok &= (snap is not None and snap.spot == 26012.5 and len(snap.chain) == 60 and src.lot == 65
           and snap.chain[25000.0]["PE"].bid_qty == 9750 and [n for _, n in api.calls] == [50, 50, 21]
           and src._rest_snapshot() is None)                 # a second REST read within 30 s: nothing
    print("angel parsing:", "ok" if ok else "FAILED")
    results = {}
    for index in ("NIFTY", "SENSEX"):
        for kind in ("dead", "fair", "trend", "reversal"):
            heroes, firsts = 0, []
            for seed in range(1, 6):
                _, al = run_snapshots(index, demo_day(index, kind, seed=seed), quiet=True)
                h = [m for m in al.sent if m.startswith("[HERO ALERT]")]
                heroes += bool(h)
                if h:
                    firsts.append(h[0].split()[2])
            results[(index, kind)] = (heroes, firsts)
            print(f"{index:6s} {kind:8s}: HERO ALERT on {heroes}/5 synthetic days; first alerts at {firsts}")
    ok &= all(results[(i, "trend")][0] >= 4 and results[(i, "reversal")][0] >= 4 and results[(i, "dead")][0] <= 1
              and results[(i, "fair")][0] <= 2 for i in ("NIFTY", "SENSEX"))
    print("selftest:", "PASSED" if ok else "FAILED")
    return 0 if ok else 1


# ----------------------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Expiry-day zero-hero alert scanner (Nifty / Sensex) on Angel One")
    ap.add_argument("--index", choices=sorted(INDEX_CONFIG), default="NIFTY")
    ap.add_argument("--expiry", help="the contract's expiry (08-Dec-2026 or 08DEC2026); default the nearest")
    ap.add_argument("--interval", type=float, default=20.0,
                    help="seconds between looks at the chain (default 20 - the thresholds are tuned for it)")
    ap.add_argument("--band", type=float, default=3.0, help="strikes subscribed: within this %% of spot (default 3)")
    ap.add_argument("--record", help="append every snapshot to this JSONL file (for replay/backtest)")
    ap.add_argument("--replay", help="replay a JSONL file recorded with --record")
    ap.add_argument("--demo", choices=["trend", "dead", "fair", "reversal"])
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--tg-token", default=os.environ.get("TG_BOT_TOKEN"),
                    help="Telegram bot token (live default: TELEGRAM_BOT_TOKEN in .angel.env)")
    ap.add_argument("--tg-chat", default=os.environ.get("TG_CHAT_ID"),
                    help="Telegram chat id (live default: TELEGRAM_CHAT_ID in .angel.env)")
    ap.add_argument("--no-telegram", action="store_true", help="no Telegram messages")
    ap.add_argument("--tg-watch", action="store_true", help="also send WATCH alerts to Telegram")
    ap.add_argument("--log", default="zero_hero_alerts.log")
    ap.add_argument("--no-beep", action="store_true")
    ap.add_argument("--force", action="store_true", help="run even if today is not the contract's expiry day")
    a = ap.parse_args(argv)

    if a.selftest:
        return selftest()
    if a.replay and not os.path.exists(a.replay):
        ap.error(f"no recording {a.replay} - a replay plays a file saved by a live run with --record "
                 f"(e.g. on the expiry day: --index {a.index} --record {a.replay}); --demo trend shows a "
                 f"synthetic day now")
    if a.demo or a.replay:                  # Telegram only when asked for by --tg-token / --tg-chat
        alerter = Alerter(None if a.no_telegram else a.tg_token, a.tg_chat, beep=not a.no_beep, log_path=a.log,
                          tg_watch=a.tg_watch)
        engine = Engine(a.index, alerter)
        snaps = demo_day(a.index, a.demo, seed=a.seed) if a.demo else \
            [Snapshot.from_json(line) for line in open(a.replay, encoding="utf-8") if line.strip()]
        for s in snaps:
            engine.update(s)
        print(f"\n{len([m for m in alerter.sent if 'HERO' in m])} hero alert(s), "
              f"{len([m for m in alerter.sent if 'WATCH' in m])} watch alert(s).")
        return 0

    # live: Angel One with the repo's .angel.env - market data and, unless --no-telegram, the bot
    from arb.config import Credentials
    creds = Credentials.load()
    tg_token = None if a.no_telegram else (a.tg_token or creds.telegram_bot_token or None)
    tg_chat = a.tg_chat or creds.telegram_chat_id or None
    alerter = Alerter(tg_token, tg_chat, beep=not a.no_beep, log_path=a.log, tg_watch=a.tg_watch)
    src = AngelSource(a.index, a.expiry, band=a.band / 100.0)
    INDEX_CONFIG[a.index]["lot"] = src.lot             # the lot from Angel's scrip master
    engine = Engine(a.index, alerter)
    today = expiry_is_today(src.expiry)
    alerter.alert("INFO", f"{a.index} via Angel One (websocket), expiry {src.expiry}, lot {src.lot}, looking "
                          f"every {a.interval:.0f}s; Telegram {'on' if tg_token and tg_chat else 'off'}")
    if today is False and not a.force:
        alerter.alert("INFO", "Today is NOT this contract's expiry day. These rules are tuned for expiry day; "
                              "use --force to run anyway.")
        return 2
    rec = open(a.record, "a", encoding="utf-8") if a.record else None
    last = None
    try:
        while True:
            if clock_min(now_ist()) >= SETTLE_END:
                alerter.alert("INFO", "3:30 PM - expiring contract has stopped trading. Done.")
                break
            try:
                snap = src.fetch()
            except Exception as exc:
                print(f"[fetch] {exc}", file=sys.stderr)
                snap = None
            if snap is not None and snap is not last:  # a snapshot is used once (a repeat would count twice)
                last = snap
                try:
                    if rec:
                        rec.write(snap.to_json() + "\n")
                        rec.flush()
                    engine.update(snap)
                except Exception as exc:
                    print(f"[engine] {exc}", file=sys.stderr)
            time.sleep(a.interval)
    except KeyboardInterrupt:
        pass
    finally:
        src.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
