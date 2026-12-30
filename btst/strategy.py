"""BTST from a Telegram channel's signals (owner, 23 Oct 2026).

Day D, scan_start - scan_end (15:15 - 16:00 IST): every channel message posted
in the window is read once. Orders can be placed until market_close (15:45 -
the market's hours changed in 2026; the channel posted every October signal at
15:33 - 15:39); a signal read after it is saved with its reading, not traded. A BTST signal (btst/signal.py) is entered at
market - the option it names, nearest expiry after today (btst/contracts.py),
the most lots whose total is below trade_pct (10%) of the principal (Rs
2,00,000 - owner, 3 Nov 2026; was 1,50,000) + amount_tolerance_pct (10%; was 5%) - Rs 22,000, the same every trade, no
compounding; none if one lot costs that much - CARRYFORWARD - and a target LIMIT sell is placed at target_mult x
the signal's price (2 x for every index, SENSEX too - owner, 29 Oct 2026; per index in
config/btst.json "target_mult"). One BTST a day; no signal,
no trade (the day is still recorded, btst_days).

Day D+1 (the next trading day), tracked live from the open (owner, 26 Oct
2026), against the first buy price; at most 100% of the first amount added:
    down less than 30%: the target stays
    first down 30% (topup_first_loss_pct; owner, 20 Nov 2026 - was 25%): add
        50%; the target cut 25% (target_cut_pct - owner, 7 Dec 2026; 0 from
        20 Nov, 25% before) - then from there 1 point lower per point
        (trail_step_points) below that buy, never under the new average + 10%
    then down 50%: add the other 50%; target = the new average + 10%
    already down 50% when first seen (a gap down): add 100%; target =
        the new average + 10%
Each add of x (that % of the first amount) buys the most lots whose cost is
within x + topup_tolerance_pct (10%), at the price then - at least 1 lot
(owner, 6 Nov 2026; was the count nearest x): Rs 30,000 bought at 100, at 70
x = Rs 15,000, so the most lots within Rs 16,500.
Opening at -30% or better (in profit, or down 30% at most - owner, 6 Nov
2026; -25% until 20 Nov): the other 50% goes in at the open as a resting LIMIT BUY at
limit_topup_loss_pct (53%) below the first buy (100 -> 47, the most lots within
Rs 16,500 there) instead of the -50% buy; the -30% buy is as above (the
target cut 25%, then 1 point lower per point). Filled: the target is not reset - it keeps
trailing 1 point per point, its floor now the new average + 10%. Cancelled at
any exit and when the target fills - a cancel not confirmed is tried again
every limit_cancel_retry_sec (10) until the order is final. Refused by the
exchange: the -50% buy stands. Opening below -30%: no limit order, the rules
above.
The option's expiry day as D+1 (owner, 26 Nov 2026 - every index; any other
day the rules above; was two limit buys, 50% at -60% and 50% at -87%): ONE
LIMIT BUY at the open - expiry_topup_pct (100%) of the first amount at
expiry_topup_loss_pct (-87%); filled, the target = the new average +
expiry_target_pct (5%) - no cut, no trailing. The target filled first (or
the exit): the limit buy is cancelled. Refused: bought at market when the
price is there.
The expiry hedge (owner, 26 Nov 2026 - only when D+1 is the option's expiry
day): right after the BTST buy on day D, the cheapest option of the OTHER
side (a CE trade buys a PE, a PE trade a CE), same index and expiry, priced
within hedge_price_range (SENSEX / BANKNIFTY Rs 4-12, the rest Rs 2.5-10;
none there: the top raised hedge_range_extend, 5 points), the most lots
within hedge_amount_pct (10%) + hedge_amount_extra_pct (2.5%) of what the
BTST buy cost - none if one lot does not fit. Target hedge_target_mult (20) x
its buy price; refused (above the upper circuit), tried again every
hedge_target_retry_sec (300) until it is placed, and sold at market if the
price gets there meanwhile. Not hit: sold at market at exit_at (15:30) on the
expiry day, with the BTST. Kept on the BTST's job (job["hedge"]), its own
orders, its own P&L - never in the BTST's.
GIFT Nifty is read at the entry day's close and at gift_check_at (01:00) and
reported - information only (btst/gift.py). Read again at gift_target_at
(09:11) on D+1, it sets the target (owner, 3 Nov 2026): g points in the
trade's favour (up for a CE, down for a PE) since GIFT's evening session
opened (gift_base_at, 16:35) on the entry day - a weekend or holiday between
is in the span (owner, 12 Nov 2026; was since the close) - 0 to
gift_target_small_points (50) for us: the target comes down to
gift_target_small_mult (1.72) x the signal's price (owner, 16 Nov 2026);
against us, or over 50 and under gift_target_min_points (160): the target
stays; from 160 - min(3.9, 2 + (g - 100) / 100 - d) x the signal's price, d
gift_target_deduct (0.2: 190 points, 2.7 x). The top-ups and the trailing
above then work from that target as from the 2 x.
GIFT Nifty turning (owner, 7 Dec 2026): from gift_reversal_from (09:35) on
D+1, on every fresh GIFT price (the recorder reads it every second), GIFT
gift_reversal_points (100) or more against the trade (down for a CE, up for a
PE) from its 09:11 price: in profit, or down less than
gift_reversal_max_loss_pct (10%) on the average, the trade is sold at market
at once - the target not waited for; down 10% or more it is held, the rules
above go on, and it is checked again on every new price: once held it is sold
only when better than gift_reversal_recover_pct (-5% - owner, 23 Dec 2026;
-10% before) while GIFT is still 100+ against (_gift_reversal).
The entry-day flip (owner, 23 Dec 2026): on day D itself, from the buy until
flip_stop_before_close_sec (60 s) before market_close, the BTST more than
flip_loss_pct (6%) below the SIGNAL's price (the channel's "Buy 310"; the
average buy only if the signal has none - owner, 28 Dec 2026: the buy before,
and a fill 4.6% above the signal flipped at -1.9% from it) is sold at market
and the OTHER side
bought (a CE trade turns into a PE, a PE into a CE): same index, same expiry,
the strike as far from the index on the other side (index 26,000, a 25,750 PE
-> the 26,250 CE; the nearest strike listed), the BTST's amount (trade_pct of
the principal), target target_mult (2 x) its own buy price. That trade (the
flip, a job of its own: flip_of) then follows every rule above - the AMO, the
09:11 GIFT target, the GIFT turn, the exit at 15:30, a new signal - except the
top-ups: none at all, no limit buy, no trailing, and no expiry hedge of its
own. The BTST's hedge, if it has one, is sold at market once the flip is
bought - it is on the flip's side now (owner, 28 Dec 2026; kept before); not
sold at once (the market closed, no price): every pass from the next open
until it is (_hedge_manage). It never flips
again. Everything the switch needs (the strike, its price, the lots, the
funds) is settled before the BTST is sold: anything missing, the BTST is kept
and looked at again every flip_retry_sec (10). Too late - the sell cannot be
done before the cut-off - nothing is done: the BTST is kept and the rules
above go on (_entry_day_flip).
Every target change (placed, AMO, trailed, replaced) is kept on the job
(target_history), and the trailing state (trail) with each step.
The exchange cancels every order at the close. Live, the target goes back in
at amo_at (17:00) on day D as an AMO for the next open, so an opening spike
fills it; it stays through the decision (averaging down cancels it first -
never two sells at once), and an AMO the exchange rejects at the open is
replaced by a normal target. Paper places the target again at the open. At
exit_at (15:30 - owner, 20 Nov 2026; was 15:14) whatever is still open is
cancelled and sold at market. A signal read in the scan window (15:15-15:45)
while the trade is still open on its exit day: the trade is sold at market at
once (exit reason new_signal; tried again every pass until it is out) and the
new signal is then entered (owner, 20 Nov 2026). Every step - the message, the signal, each order, the decision, the
close with its metrics - is written to MongoDB (services/mongo.py) under the
job's id, and logged ("LEVEL area | text", btst/logbook.py) with the reason
for every trade not taken. No stop-loss, by the owner's design.
A special session (Muhurat trading - btst/special.py, config/btst.json
"special_sessions") is a trading day at its own hours, every clock time above
moved with it; an AMO target Angel has not sent by its open is replaced by a
normal target.

Above the index's freeze quantity (config/btst.json "freeze_qty") every order
goes in as several (btst/broker.py); an exit sell that fills only part sells
the rest on the next pass, never more than is held (owner, 9 Nov 2026).

Never more than one trade open; a job left half-entered by a crash is not
retried - it is marked for a human to look at.
"""
import math
import queue
import threading
import time
import traceback
from datetime import datetime, time as dtime, timedelta

from arb.instruments import IST, now_ist
from btst import chart as CH
from btst import gift as G
from btst import hedge as H
from btst import recorder as REC
from btst import signal as S
from btst import special as SP
from btst import stats as ST
from btst.contracts import days_left, find_option, tick_round
from btst.logbook import fmt


# The resting limit top-ups a job can have: one at -53%; on the option's expiry day one at -87%
# (owner, 26 Nov 2026). limit_topup2 is the second of the old expiry rule (-60% / -87%, 14 Nov 2026):
# still read for the jobs that have one.
LIMIT_KEYS = ("limit_topup", "limit_topup2")
GIFT_MOVES = ("raise", "lower")            # a morning GIFT decision that changes the target

# What the page shows of the rules - with the values the code falls back to.
RULE_DEFAULTS = {"exit_at": "15:30", "exit_for_new_signal": True, "topup_first_loss_pct": 30.0, "topup_first_pct": 50.0,
                 "topup_second_loss_pct": 50.0, "target_cut_pct": 25.0, "floor_target_pct": 10.0,
                 "trail_step_points": 1.0, "amo_at": "17:00", "market_open": "09:15", "market_close": "15:45",
                 "session_refresh_at": "09:14", "trade_amount": 0, "amount_tolerance_pct": 5.0,
                 "principal": 0, "trade_pct": 10.0, "topup_tolerance_pct": 10.0, "limit_topup_loss_pct": 0.0,
                 "expiry_topup_loss_pct": 87.0, "expiry_topup_pct": 100.0, "expiry_target_pct": 5.0,
                 "hedge_enabled": True, "hedge_price_range": {"SENSEX": [4.0, 12.0], "BANKNIFTY": [4.0, 12.0],
                                                              "default": [2.5, 10.0]},
                 "hedge_range_extend": 5.0, "hedge_amount_pct": 10.0, "hedge_amount_extra_pct": 2.5,
                 "hedge_target_mult": 20.0, "hedge_target_retry_sec": 300,
                 "gift_check_at": "01:00", "gift_base_at": "16:35", "gift_base_until": "17:00",
                 "gift_target_at": "09:11", "gift_target_min_points": 160.0,
                 "gift_target_max_mult": 3.9, "gift_target_deduct": 0.2, "gift_target_until": "09:15",
                 "gift_target_small_points": 50.0, "gift_target_small_mult": 1.72,
                 "gift_reversal_enabled": True, "gift_reversal_from": "09:35", "gift_reversal_points": 100.0,
                 "gift_reversal_max_loss_pct": 10.0, "gift_reversal_fresh_sec": 30, "gift_reversal_recover_pct": 5.0,
                 "flip_enabled": True, "flip_loss_pct": 6.0, "flip_stop_before_close_sec": 60, "flip_retry_sec": 10,
                 "exit_reject_retry_sec": 30, "expiry_sell_until": "15:31", "open_entry_until": "09:20",
        "open_entry_min_points": 0}

# The index itself (the flip's strike is as far from it on the other side): exchange and token for a quote.
INDEX_SPOT = {"NIFTY": ("NSE", "99926000"), "BANKNIFTY": ("NSE", "99926009"), "FINNIFTY": ("NSE", "99926037"),
              "MIDCPNIFTY": ("NSE", "99926074"), "SENSEX": ("BSE", "99919000")}


def _no_channel(job):
    """A job for the page: without the channel's name (owner, 24 Oct 2026)."""
    if not job:
        return job
    j = dict(job)
    if isinstance(j.get("message"), dict):
        j["message"] = {k: v for k, v in j["message"].items() if k != "channel"}
    return j


def _hm(s):
    p = [int(x) for x in str(s).split(":")]
    return p[0] * 3600 + p[1] * 60 + (p[2] if len(p) > 2 else 0)


def _secs(t):
    return t.hour * 3600 + t.minute * 60 + t.second


def _clock(secs):
    """HH:MM:SS for seconds since midnight (HH:MM on the minute)."""
    secs = int(round(secs))
    h, m, s = secs // 3600, (secs % 3600) // 60, secs % 60
    return f"{h:02d}:{m:02d}" + (f":{s:02d}" if s else "")


def _first_line(text, n=90):
    lines = [x.strip() for x in str(text or "").splitlines() if x.strip()]
    s = " / ".join(lines[:2])
    return s if len(s) <= n else s[:n] + "..."


class BtstStrategy:
    def __init__(self, cfg, store, broker, master_fn, llm, channel, log=print, now=now_ist,
                 notifier=None, cost_model=None, prices=None, recorder=None, candles=None, quotes=None):
        self.cfg, self.store, self.broker = cfg, store, broker
        self.master_fn, self.llm, self.channel = master_fn, llm, channel
        self.log, self.now, self.notifier = log, now, notifier
        self.cm = cost_model
        self.prices = prices            # btst/ticks.py PriceWatch: websocket ticks + the day high
        self.inbox = queue.Queue()
        self.last_ltp_at = 0.0
        self.last_store_at = 0.0
        self.last_order_check = 0.0
        self.last_limit_check = 0.0
        self.last_leftover_check = 0.0
        self.touch_said = None
        self.managing = False
        self.pending_entry = None           # the job sold for a new signal: that signal goes in once it is out
        self.gift_rec = None                # GIFT Nifty, session by session (btst/giftrec.py), on its own thread
        self.last_trail_modify = 0.0
        self.last_offhours_price = 0.0     # 0: the first pass after a start fetches at once
        self.gift_fetch = G.fetch           # GIFT Nifty (btst/gift.py); tests replace it
        self.gift_failed_at = 0.0
        self.gift_target_try_at = 0.0       # the last try at putting a raised target in (_gift_target)
        self.gift_base_try_at = 0.0         # the last read for the 16:35 baseline (_gift_base)
        self.gift_fails = {}                # job_id -> (morning GIFT reads failed, the last error)
        self.recorder = recorder            # btst/recorder.py: every price of a trade's option
        self.candles_fn = candles           # (contract, from, to) -> 1-minute bars, to fill gaps
        self.rec_jobs, self.rec_map, self.rec_checked, self.rec_failed = [], {}, 0.0, {}
        self.rec_candle_tries = {}          # job_id -> saves put off for Angel's candles
        self.rec_backfill_at = {}           # job_id -> clock of its last gap check (none yet: at once)
        self.sess_low = {}                  # job_id -> (session date, lowest price, epoch ms) - the top-up rule
        self.quotes_fn = quotes             # [contracts] -> {token: ltp}: the expiry hedge's strikes, one call a batch
        self.rec_extra, self.hedge_extra = [], []   # the websocket's contracts besides the open job's
        self.hedging = False                # an expiry hedge open in market hours (1 s passes)
        self.last_hedge_check = 0.0
        self.last_hedge_store = 0.0
        if self.prices is not None and self.recorder is not None:
            self.prices.on_tick = self._on_tick
        self.health = {}                # the runner's view: session, websocket, reader, holidays
        self.lock = threading.RLock()   # one pass of step() or one mode switch at a time
        self.last_status_log = 0.0
        self.window_said = {}           # day -> "open" / "closed" already logged
        self.status_note = "starting"
        self.enabled = True                 # the desk ON / OFF from the page (set_enabled; .btst_enabled)
        self.enabled_info = {}

    # ── settings and logging ────────────────────────────────────────────────
    def c(self, k, default=None, day=None):
        """A setting - a clock time as it is on `day` (today): moved on a special session's day."""
        return SP.at(self.cfg, day or self.now().date(), k, self.cfg.get(k, default))

    def _market_open(self, now):
        """Orders can be placed: market_open - market_close (09:15 - 15:45) on a trading day."""
        return SP.phase(self.cfg, now) == "open"

    def target_mult(self, index):
        m = self.c("target_mult", {}) or {}
        return float(m.get(index, m.get("default", 2.0)))

    def _ts(self):
        return self.now().isoformat(timespec="seconds")

    def _log(self, area, text, level="INFO"):
        self.log(fmt(level, area, text))

    def _say(self, text, job_id=None, notify=False, area="event", level="INFO"):
        """Log it, keep it on the job in MongoDB, and (notify) send it to Telegram."""
        self._log(area, text + (f" [{job_id}]" if job_id else ""), level)
        if job_id:
            try:
                self.store.add_event(job_id, self._ts(), text)
            except Exception as e:
                self._log("mongo", f"event write for {job_id} failed: {e!r}", "ERROR")
        if notify and self.notifier:
            try:
                self.notifier.send(f"🌙 <b>BTST</b> {text}")
            except Exception as e:
                self._log("telegram", f"alert not sent: {e!r}", "WARN")

    def ai_models(self):
        """The models that read a signal, in turn: ai_model, then ai_fallback_models (no repeats)."""
        out = []
        for m in [self.c("ai_model")] + list(self.c("ai_fallback_models", []) or []):
            if m and str(m) not in out:
                out.append(str(m))
        return out

    def _history(self, jid, kind, **fields):
        """One line of the job's target history (placed, amo, trail, cancel ...)."""
        try:
            self.store.update_job(jid, push={"target_history": dict(at=self._ts(), kind=kind, **fields)})
        except Exception as e:
            self._log("mongo", f"target history for {jid} not saved: {e!r}", "ERROR")

    def _next_session(self, day):
        """The first trading day after `day` (weekends and holidays skipped, a special session not)."""
        d = day + timedelta(days=1)
        while not SP.trading_day(self.cfg, d):
            d += timedelta(days=1)
        return d

    # ── messages (the Telegram reader's thread puts, step() takes) ─────────
    def on_message(self, msg):
        text = getattr(msg, "raw_text", None) or getattr(msg, "text", None) or ""
        self.inbox.put({"id": int(msg.id), "date": msg.date, "text": text})

    def _ist(self, when):
        return when.astimezone(IST) if when.tzinfo else when.replace(tzinfo=IST)

    def _in_window(self, when):
        """A message posted today between scan_start and scan_end (IST)."""
        t, now = self._ist(when), self.now()
        return (t.date() == now.date()
                and _hm(self.c("scan_start", "15:15")) <= _secs(t) < _hm(self.c("scan_end", "15:30")))

    def _window_edges(self):
        """Say once a day when the scan window opens and when it closes."""
        now = self.now()
        day = now.date().isoformat()
        if not SP.trading_day(self.cfg, now.date()):
            return
        s, e, t = _hm(self.c("scan_start", "15:15")), _hm(self.c("scan_end", "15:30")), _secs(now)
        said = self.window_said.setdefault(day, set())
        if s <= t < e and "open" not in said:
            said.add("open")
            self._log("window", f"scan window OPEN {self.c('scan_start', '15:15')}-{self.c('scan_end', '15:30')}: "
                                f"reading the channel for a BTST signal")
        if t >= e and "closed" not in said and ("open" in said or t < e + 3600):
            said.add("closed")
            read = self.store.messages_on(day)
            sigs = [m for m in read if m.get("is_signal")]
            self._log("window", f"scan window CLOSED: {len(read)} message(s) read today, {len(sigs)} signal(s)")

    def _process_messages(self):
        skipped = 0
        while True:
            try:
                m = self.inbox.get_nowait()
            except queue.Empty:
                break
            posted = self._ist(m["date"])
            if not self._in_window(m["date"]):
                skipped += 1                    # not today's scan window - never read
                continue
            if self.store.message_seen(self.channel, m["id"]):
                self._log("message", f"#{m['id']} ({posted:%H:%M:%S}) already read before - skipped")
                continue
            self._log("message", f"#{m['id']} posted {posted:%H:%M:%S}: {_first_line(m['text'])}")
            models = self.ai_models()
            if self.llm is not None and S.has_markers(m["text"], tuple(self.c("markers", ["BTST", "Disclaimer"]))):
                self._log("ai", f"#{m['id']} has the markers - asking {' then '.join(models) or 'the model'} "
                                f"to read it")
            t0 = time.time()
            res = S.parse(m["text"], llm=self.llm, model=models or None,
                          markers=tuple(self.c("markers", ["BTST", "Disclaimer"])),
                          ai_fallback_regex=bool(self.c("ai_fallback_regex", True)),
                          thinking=self.c("ai_thinking", "low"))
            ai = res.get("ai") or {}
            for err in ai.get("failed_first") or []:
                self._log("ai", f"#{m['id']} {err} - the next model asked", "WARN")
            if "answer" in ai:
                mdl = (ai.get("meta") or {}).get("model")
                self._log("ai", f"#{m['id']} model answered{f' ({mdl})' if mdl else ''} in "
                                f"{time.time() - t0:.1f}s: {ai['answer']}")
            elif "error" in ai:
                self._log("ai", f"#{m['id']} model call failed: {ai['error']}", "WARN")
            strict = S.strict_read(m["text"])
            if strict:
                self._log("signal", f"#{m['id']} strict read of the line: {strict}")
            doc = {"channel": self.channel, "msg_id": m["id"], "date": posted.isoformat(timespec="seconds"),
                   "text": m["text"], "is_signal": res["is_signal"], "reason": res["reason"],
                   "parsed_by": res["parsed_by"], "signal": res["signal"], "ai": res["ai"],
                   "read_at": self._ts()}
            try:
                self.store.save_message(doc)
            except Exception as e:
                self._log("mongo", f"#{m['id']} could not be saved: {e!r}", "ERROR")
            if not res["is_signal"]:
                self._log("signal", f"#{m['id']} NOT a signal - {res['reason']}",
                          "WARN" if "refused" in res["reason"] or "unavailable" in res["reason"] else "INFO")
                continue
            self._log("signal", f"#{m['id']} SIGNAL ({res['parsed_by']}): {res['signal']} - {res['reason']}")
            self._on_signal(res, m)
        if skipped:
            self._log("message", f"{skipped} message(s) outside today's "
                                 f"{self.c('scan_start', '15:15')}-{self.c('scan_end', '15:30')} window - not read")

    def _on_signal(self, res, m):
        today = self.now().date().isoformat()
        sig = res["signal"]
        what = f"{sig['indices']} {sig['strike_price']:g} {sig['side']} @ {sig['price']:g}"
        done = self.store.job_for_trade_date(today)
        if done:
            self._say(f"signal {what} (message {m['id']}) ignored - one BTST a day, "
                      f"today's is {done['job_id']} ({done.get('status')})", area="signal", level="WARN")
            return
        j = self.store.open_job()
        if j and self._expired_out(j):          # its option stopped trading today: done, not in the way (29 Dec)
            j = self.store.open_job()
        if not j:
            aj = self.store.amo_entry_job()
            if aj and str(aj.get("trade_date") or "") < today and self._market_open(self.now()):
                if not self._amo_entry_stop(aj, f"the new signal {what}"):
                    self._say(f"signal {what} ignored - the AMO buy of {aj['job_id']} is not confirmed cancelled",
                              aj["job_id"], True, "signal", "ERROR")
                    return
                j = self.store.open_job()       # it filled before the cancel: an open trade, sold for the signal
        if j:
            if self._sells_for_signal(j, today):
                self._exit_for_signal(j, res, m, what)
                return
            self._say(f"signal {what} ignored - {j['job_id']} is still open", area="signal", level="WARN")
            return
        self._take_signal(sig, res, m, what)

    def _sells_for_signal(self, j, today):
        """A trade open on its exit day (entered before today), the market open:
        sold for the new signal (exit_for_new_signal - owner, 20 Nov 2026)."""
        return (bool(self.c("exit_for_new_signal", True)) and j.get("status") == "open"
                and str(j.get("trade_date") or "") < today and self._market_open(self.now())
                and _secs(self.now()) < _hm(self.c("market_close", "15:45")))

    def _exit_for_signal(self, j, res, m, what):
        """The open trade sold at market now, the new signal kept on it
        (exit_requested) - entered as soon as the trade is out (_pending_entry),
        this pass if the sell fills. Not out: the sell is tried again on every
        pass (_manage)."""
        jid = j["job_id"]
        posted = self._ist(m["date"])
        req = {"at": self._ts(), "reason": "new_signal", "what": what, "signal": res,
               "message": {"id": m["id"], "date": posted.isoformat(timespec="seconds"), "text": m["text"]}}
        self.store.update_job(jid, set_={"exit_requested": req})
        self.pending_entry = jid
        self._say(f"signal {what} (message {m['id']}, {posted:%H:%M:%S}) while {jid} "
                  f"({j['contract']['symbol']}) waits for its {self.c('exit_at', '15:30')} exit - selling it at "
                  f"market now, then the new trade", jid, True, "signal", "TRADE")
        self._exit_market(self.store.get_job(jid) or j, "new_signal")
        self._pending_entry()

    def _pending_entry(self):
        """The signal a trade was sold for: entered once that trade is closed."""
        jid = self.pending_entry
        if not jid:
            return
        old = self.store.get_job(jid)
        if old and old.get("status") == "open":
            return                              # its sell is tried again on the next pass
        self.pending_entry = None
        req = (old or {}).get("exit_requested") or {}
        if not req or req.get("entered"):
            return
        self.store.update_job(jid, set_={"exit_requested": dict(req, entered=self._ts())})
        res, mm = req["signal"], req["message"]
        m = {"id": mm["id"], "date": datetime.fromisoformat(mm["date"]), "text": mm["text"]}
        today = self.now().date().isoformat()
        if mm["date"][:10] != today:            # the sell went through only on a later day: that signal is old
            self._say(f"{jid} was sold for the signal {req['what']} of {mm['date'][:10]} - not entered today",
                      jid, True, "signal", "WARN")
            return
        done = self.store.job_for_trade_date(today)
        if done:
            self._say(f"signal {req['what']} not entered - today's BTST is already {done['job_id']}",
                      area="signal", level="WARN")
            return
        self._log("entry", f"{jid} is out ({(old.get('result') or {}).get('exit_reason')}) - entering the signal "
                           f"{req['what']} it was sold for")
        self._take_signal(res["signal"], res, m, req["what"])

    def _take_signal(self, sig, res, m, what):
        close = self.c("market_close", "15:45")
        if _secs(self.now()) >= _hm(close):
            self._after_close_signal(sig, res, m, what, close)
            return
        self._log("entry", f"signal {what} accepted - entering ({self.broker.mode.upper()})")
        self._enter(sig, res, m)

    def _after_close_signal(self, sig, res, m, what, close):
        """Read after the market closed: kept as the day's job (rejected, with
        the signal and the reason) - on the page and in MongoDB - not traded."""
        now = self.now()
        posted = self._ist(m["date"])
        job = {"job_id": self.store.new_job_id(), "status": "rejected", "mode": self.broker.mode,
               "trade_date": now.date().isoformat(), "created_at": now.isoformat(timespec="seconds"),
               "message": {"channel": self.channel, "msg_id": m["id"], "date": posted.isoformat(timespec="seconds"),
                           "text": m["text"]},
               "signal": dict(sig, parsed_by=res["parsed_by"]), "orders": [], "events": [],
               "reject_reason": f"posted {posted:%H:%M:%S}, after the market closed at {close} - "
                                f"no order possible until the next open"}
        jid = self.store.insert_job(job)
        self._say(f"signal {what} (message {m['id']}, posted {posted:%H:%M:%S}) read after the market closed "
                  f"at {close} - saved, NOT traded (no order can be placed until tomorrow's open)",
                  jid, True, "signal", "WARN")

    # ── entry ───────────────────────────────────────────────────────────────
    def _enter(self, sig, res, m):
        now = self.now()
        today = now.date()
        job = {"job_id": self.store.new_job_id(), "status": "entering", "mode": self.broker.mode,
               "trade_date": today.isoformat(), "created_at": now.isoformat(timespec="seconds"),
               "message": {"channel": self.channel, "msg_id": m["id"],
                           "date": self._ist(m["date"]).isoformat(timespec="seconds"), "text": m["text"]},
               "signal": dict(sig, parsed_by=res["parsed_by"]), "orders": [], "events": []}
        jid = self.store.insert_job(job)
        self._log("entry", f"job {jid} created (status entering)")
        what = f"{sig['indices']} {sig['strike_price']:g} {sig['side']} @ {sig['price']:g}"
        try:
            master = self.master_fn()
            c = find_option(master, sig["indices"], sig["strike_price"], sig["side"], today)
        except Exception as e:                  # never leave the job 'entering': it would block the day
            self.store.update_job(jid, set_={"status": "rejected", "reject_reason": f"contract lookup: {e!r}"})
            self._say(f"{what}: contract lookup failed ({e!r}) - not traded", jid, True, "contract", "ERROR")
            self._log("contract", traceback.format_exc(), "ERROR")
            return
        if c is None:
            self.store.update_job(jid, set_={"status": "rejected", "reject_reason": "no such contract"})
            self._say(f"{what}: no {sig['indices']} {sig['strike_price']:g} {sig['side']} contract after today "
                      f"in the scrip master ({len(master)} rows) - not traded", jid, True, "contract", "WARN")
            return
        self._log("contract", f"{c['symbol']} token {c['token']} on {c['exchange']}, expiry {c['expiry']} "
                              f"({days_left(c, today)} days), lot {c['lot_size']}, tick {c['tick']}")
        ltp = self.broker.ltp(c)
        self.store.update_job(jid, set_={"contract": c, "ltp_at_signal": ltp, "days_to_expiry": days_left(c, today)})
        if ltp is None:
            self.store.update_job(jid, set_={"status": "rejected", "reject_reason": "no LTP"})
            self._say(f"{what}: no price for {c['symbol']} - not traded", jid, True, "entry", "ERROR")
            return
        lots, sizing = self._size(c, ltp)
        if not lots:
            self.store.update_job(jid, set_={"status": "rejected", "reject_reason": sizing, "sizing": sizing})
            self._say(f"{what}: {sizing} - not traded", jid, True, "entry", "WARN")
            return
        qty = lots * c["lot_size"]
        self._log("entry", f"{c['symbol']}: {lots} lot(s) = {qty} qty, LTP {ltp} (signal {sig['price']:g}) - {sizing}")
        self.store.update_job(jid, set_={"lots": lots, "sizing": sizing})
        need = ltp * qty * 1.05
        funds = self.broker.funds()
        self._log("entry", f"funds check: need about Rs {need:,.0f} (LTP x qty + 5%), "
                           f"available Rs {funds:,.0f}" if funds is not None else "funds unreadable")
        if funds is not None and funds < need:
            self.store.update_job(jid, set_={"status": "rejected",
                                             "reject_reason": f"funds Rs {funds:,.0f} < Rs {need:,.0f}"})
            self._say(f"{what}: {c['symbol']} needs about Rs {need:,.0f}, the account has "
                      f"Rs {funds:,.0f} - not traded", jid, True, "entry", "WARN")
            return
        self._log("order", f"BUY {c['symbol']} x{qty} at market ({self.broker.mode})", "TRADE")
        buy = self.broker.buy_market(c, qty)
        buy.update(kind="buy", at=self._ts())
        self.store.add_order(jid, buy)
        if not buy.get("ok"):
            self.store.update_job(jid, set_={"status": "failed", "reject_reason": buy.get("error")})
            self._say(f"{what}: BUY {c['symbol']} x{qty} not filled - {buy.get('error')}", jid, True,
                      "order", "ERROR")
            return
        q, px = int(buy["filled"]), float(buy["avg_price"])
        mult = self.target_mult(sig["indices"])
        target = tick_round(sig["price"] * mult, c["tick"], up=True)
        self._log("order", f"BUY filled {q} @ {px:.2f} (order {buy.get('order_id')}, status {buy.get('status')})",
                  "TRADE")
        pos = {"qty": q, "avg_price": round(px, 2), "invested": round(px * q, 2),
               "entry_price": round(px, 2), "entry_qty": q, "entry_at": self._ts()}
        self.store.update_job(jid, set_={"status": "open", "position": pos, "target_price": target,
                                         "target_mult": mult, "ltp_high": px, "ltp_low": px})
        self._start_recording(jid, c, pos["entry_at"], today)
        self._say(f"BOUGHT {c['symbol']} x{q} @ {px:.2f} (Rs {px * q:,.0f}; signal {sig['price']:g}"
                  + (f"; {len(buy['legs'])} orders - above the freeze quantity" if buy.get("legs") else "")
                  + f"); target {target:.2f} = {mult:g} x the signal's price", jid, True, "entry", "TRADE")
        self._place_target(self.store.get_job(jid), target, "target")
        if self._hedge_due(self.store.get_job(jid)):
            self._hedge_enter(self.store.get_job(jid))

    def _size(self, c, ltp):
        """(lots, why). trade_amount (Rs 20,000) + amount_tolerance_pct (10%),
        the same every trade - no compounding: the most lots whose total is
        below the amount + 5% (owner, 24 Oct 2026); none if one lot is not. With
        no trade_amount, a fixed `lots`."""
        amount = self.trade_amount()
        per_lot = ltp * int(c["lot_size"])
        if amount <= 0:
            n = max(1, int(self.c("lots", 1)))
            return n, f"fixed {n} lot(s) = Rs {n * per_lot:,.0f}"
        tol = float(self.c("amount_tolerance_pct", 5.0))
        hi, lo = amount * (1 + tol / 100.0), amount * (1 - tol / 100.0)
        n = int(math.ceil(hi / per_lot - 1e-9)) - 1        # the most lots whose total stays below the cap
        if n < 1:
            return 0, (f"one lot ({c['lot_size']} x {ltp:g} = Rs {per_lot:,.0f}) is not below Rs {hi:,.0f} "
                       f"(Rs {amount:,.0f} + {tol:g}%)")
        cost = n * per_lot
        where = "within" if cost >= lo else "under"
        return n, (f"{n} lot(s) x Rs {per_lot:,.0f} = Rs {cost:,.0f} for Rs {amount:,.0f} +/- {tol:g}% "
                   f"({where} the band Rs {lo:,.0f} - {hi:,.0f}; always below Rs {hi:,.0f})")

    def trade_amount(self):
        """Rs per trade: trade_pct (10%) of the principal (Rs 2,00,000) - the
        STARTING principal, so every trade is the same (no compounding); an
        explicit trade_amount if there is no principal."""
        principal = float(self.c("principal", 0) or 0)
        if principal > 0:
            return principal * float(self.c("trade_pct", 10.0)) / 100.0
        return float(self.c("trade_amount", 0) or 0)

    def _place_target(self, job, price, kind):
        c, q = job["contract"], int(job["position"]["qty"])
        self._log("order", f"SELL {c['symbol']} x{q} LIMIT {price:.2f} DAY ({kind})", "TRADE")
        o = self.broker.place_limit_sell(c, q, price)
        o.update(kind=kind, at=self._ts(), price=price)
        self.store.add_order(job["job_id"], o)
        self.store.update_job(job["job_id"], set_={"target_price": price, "target_order": o,
                                                   "target_last_status": o.get("status"),
                                                   "soft_target": not o.get("ok")})
        self._history(job["job_id"], kind, price=price, qty=q, order_id=o.get("order_id"),
                      variety=o.get("variety", "NORMAL"), ok=bool(o.get("ok")), status=o.get("status"),
                      error=o.get("error"), watched=not o.get("ok"))
        if o.get("ok"):
            self._say(f"target SELL {c['symbol']} x{q} @ {price:.2f} placed ({o.get('order_id')}, "
                      f"{o.get('status')})", job["job_id"], area="order", level="TRADE")
        else:
            self._say(f"target order refused ({o.get('error')}) - watching the price instead and selling "
                      f"at market at {price:.2f}", job["job_id"], True, "order", "WARN")

    # ── the next day ────────────────────────────────────────────────────────
    def _manage(self, job):
        now = self.now()
        if not self._market_open(now):
            return
        jid = job["job_id"]
        ltp = self._watch(job)                  # first, so the day's high and low include this pass
        tp = job.get("target_price")
        peak = self.prices.peak() if self.prices is not None else None
        touched = bool(tp and ((peak and peak >= tp) or (ltp and ltp >= tp)))
        if touched and self.touch_said != (jid, tp):
            self.touch_said = (jid, tp)
            self._log("manage", f"the price reached the target {tp:.2f}: LTP {ltp}, highest traded since the "
                                f"target went in {peak} - checking the order now", "TRADE")
        to = job.get("target_order")
        st = None
        # Paper decides its fill here, every pass. Live, the exchange fills the
        # order whatever we do: its state is read every order_poll_sec, and at
        # once when the price has reached the target.
        due = (self.broker.mode == "paper" or touched
               or time.time() - self.last_order_check >= float(self.c("order_poll_sec", 3)))
        if to and to.get("ok") and due:
            self.last_order_check = time.time()
            st = self.broker.order_state(to)
            status = (st or {}).get("status", "unreadable")
            if status != job.get("target_last_status"):
                self._log("order", f"target order {to.get('order_id')} is now {status}"
                                   + (f" (filled {st['filled']} @ {st['avg']})" if st and st.get("filled") else ""),
                          "TRADE" if status == "complete" else ("WARN" if status in ("rejected", "unreadable") else "INFO"))
                self.store.update_job(jid, set_={"target_last_status": status})
                job["target_last_status"] = status
            if st and st["status"] == "complete":
                self._close(job, "target", st["avg"] or job["target_price"], None)
                return
            exiting = bool((job.get("exit_requested") or {}) and not job["exit_requested"].get("entered")) \
                or _secs(now) >= _hm(self.c("exit_at", "15:30"))   # our own exit cancelled it: no new target
            if (st and st["final"] and st["status"] in ("cancelled", "rejected") and not exiting
                    and job.get("outside_checked") != to.get("order_id")):
                self.store.update_job(jid, set_={"outside_checked": to.get("order_id")})
                if self._sold_outside(job):     # cancelled and sold in the Angel app (owner, 29 Dec 2026)
                    return
            if (st and to.get("kind") == "amo_target" and st["status"] in ("rejected", "cancelled")
                    and now.date().isoformat() > job["trade_date"] and not exiting):
                self._say(f"the AMO target {to.get('order_id')} was {st['status']} at the open"
                          + (f" ({st['text']})" if st.get("text") else "")
                          + f" - placing a normal target at {tp:.2f}", jid, True, "order", "WARN")
                self._place_target(job, tp, "target_day2")
                return
        self._status_line(job, ltp, st)
        if job.get("soft_target") and touched:
            self._log("exit", f"the price reached the watched target {tp:.2f} (LTP {ltp}, highest {peak}) - "
                              f"selling", "TRADE")
            self._exit_market(job, "target (watched)")
            return
        if now.date().isoformat() <= job["trade_date"]:
            self._entry_day_flip(job, ltp)      # the entry day: only the -6% switch to the other side
            return
        planned = self._next_session(datetime.fromisoformat(job["trade_date"]).date())
        if now.date() > planned:                # the desk was down on the planned day: out now
            self._log("exit", f"the trade was due out on {planned} (the desk was not running then) - "
                              f"closing at market now", "WARN")
            self._exit_market(job, "overdue_exit")
            return
        if self._gift_target(job):              # not read by 09:15 (the desk down, NSE IX down): it stays
            job = self.store.get_job(jid) or job
            if job.get("status") != "open":
                return
        if not job.get("decision"):
            self._session_start(job, ltp)       # the open: the target back in, the rules armed
            return
        req = job.get("exit_requested")
        if req and not req.get("entered"):
            self._log("exit", f"selling at market for the new signal {req.get('what')} (read {req.get('at')})", "TRADE")
            self._exit_market(job, "new_signal")
            return
        if _secs(now) >= _hm(self.c("exit_at", "15:30")):
            self._log("exit", f"{self.c('exit_at', '15:30')} reached - target not hit, closing at market", "TRADE")
            self._exit_market(job, "time_exit")
            return
        if self._gift_reversal(job, ltp):
            return
        if self._limit_topup_check(self.store.get_job(jid) or job):
            return
        if self._topup_rules(self.store.get_job(jid) or job, ltp):
            return
        if (job.get("trail") or {}).get("active"):
            self._trail(job, ltp)

    # ── GIFT Nifty turning against the trade (owner, 7 Dec 2026) ──────────
    def _gift_reversal(self, job, ltp):
        """From gift_reversal_from (09:35) on the next session, on every fresh
        GIFT Nifty price (the recorder's, read every gift_record_sec): GIFT
        gift_reversal_points (100) or more against the trade - down for a CE,
        up for a PE - from its price at the morning read (gift_target_at,
        09:11; 180+ then 80+ for a CE is 100 down): the market may be turning.
        The trade in profit, or down less than gift_reversal_max_loss_pct (10%)
        on its average: sold at market at once, the target not waited for.
        Down 10% or more: held (said once), the rules go on, and it is checked
        again on every new price - sold the moment it is better than
        gift_reversal_recover_pct (-5% - owner, 23 Dec 2026; -10% before)
        while GIFT is still 100+ against. No 09:11 price, or GIFT not recording
        or older than gift_reversal_fresh_sec (30 s): nothing. True if it sold."""
        if not self.c("gift_reversal_enabled", True) or not ltp:
            return False
        now = self.now()
        if _secs(now) < _hm(self.c("gift_reversal_from", "09:35")):
            return False
        gt = job.get("gift_target") or {}
        live = dict(self.gift_rec.live) if self.gift_rec is not None else {}
        if gt.get("price") is None or live.get("status") != "recording" or live.get("last") is None:
            return False
        try:
            age = (now - datetime.fromisoformat(live.get("read_at") or live["at"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            return False
        if age > float(self.c("gift_reversal_fresh_sec", 30)):
            return False
        side = (job.get("signal") or {}).get("side", "")
        ref, gift = float(gt["price"]), float(live["last"])
        against = ref - gift if side == "CE" else gift - ref
        pts = float(self.c("gift_reversal_points", 100.0))
        if against < pts - 1e-9:
            return False
        jid, avg = job["job_id"], float(job["position"]["avg_price"])
        pct = 100.0 * (float(ltp) - avg) / avg
        lim = float(self.c("gift_reversal_max_loss_pct", 10.0))
        rec = dict(job.get("gift_reversal") or {})
        back = float(self.c("gift_reversal_recover_pct", 5.0))
        held = rec.get("action") == "held"      # held at -10% or worse: sold only once better than -5%
        bar = back if held else lim
        seen = {"ref": ref, "ref_at": gt.get("at"), "gift": gift, "gift_at": live.get("at"),
                "against": round(against, 2), "ltp": float(ltp), "pnl_pct": round(pct, 2)}
        what = (f"GIFT Nifty {gift:,.1f} is {against:.0f} points against our {side} since its "
                f"{str(gt.get('at') or '')[11:16]} price {ref:,.1f} ({pts:g}+)")
        if pct > -bar:
            if rec.get("action") != "sold":
                self.store.update_job(jid, set_={"gift_reversal": dict(rec, **seen, action="sold", sold_at=self._ts(),
                                                                       first_at=rec.get("first_at") or self._ts())})
                self._say(f"{what} - the market may be turning: the trade is {pct:+.1f}% (better than -{bar:g}%"
                          + (f", held since it was -{lim:g}% or worse" if held else "") + ") - "
                          f"selling at market now, not waiting for the target {float(job['target_price']):.2f}",
                          jid, True, "exit", "TRADE")
            self._exit_market(self.store.get_job(jid) or job, "gift_reversal")
            return True
        if not rec.get("held_at"):
            self.store.update_job(jid, set_={"gift_reversal": dict(seen, action="held", held_at=self._ts(),
                                                                   first_at=self._ts())})
            self._say(f"{what}, but the trade is {pct:+.1f}% (-{lim:g}% or worse) - held, the rules go on; sold the "
                      f"moment it is better than -{back:g}% while GIFT stays {pts:g}+ against", jid, True, "exit", "WARN")
        return False

    def _status_line(self, job, ltp, st):
        """Every log_status_sec while a trade is open: where it stands."""
        if time.time() - self.last_status_log < float(self.c("log_status_sec", 60)):
            return
        self.last_status_log = time.time()
        p = job["position"]
        pnl = (ltp - p["avg_price"]) * p["qty"] if ltp else None
        pct = 100.0 * (ltp - p["avg_price"]) / p["avg_price"] if ltp else None
        self._log("manage", f"{job['contract']['symbol']} x{p['qty']} avg {p['avg_price']:.2f} | LTP {ltp} "
                            + (f"({pct:+.1f}%, Rs {pnl:+,.0f}) " if pnl is not None else "")
                            + f"| target {job['target_price']:.2f} ({(st or {}).get('status') or ('watched' if job.get('soft_target') else job.get('target_last_status', '?'))})"
                            + (f" | price via {self.prices.state()['source']}" if self.prices is not None else "")
                            + (f" | decision {job['decision']['scenario']}" if job.get("decision") else " | decision at the next open"))

    def _watch(self, job):
        """The price this pass - from the websocket, or the LTP call while it is
        quiet (btst/ticks.py) - with the high and low kept for the metrics."""
        if self.prices is not None:
            ltp = self.prices.price(job["contract"])
            peak = self.prices.peak()
        else:
            if time.time() - self.last_ltp_at < float(self.c("ltp_poll_sec", 1)):
                return job.get("last_ltp")
            self.last_ltp_at = time.time()
            ltp, peak = self.broker.ltp(job["contract"]), None
        if not ltp:
            if time.time() - self.last_store_at >= 30:
                self.last_store_at = time.time()
                self._log("manage", f"no price for {job['contract']['symbol']} this pass", "WARN")
            return job.get("last_ltp")
        hi = max(float(job.get("ltp_high") or ltp), ltp, peak or 0.0)
        lo = min(float(job.get("ltp_low") or ltp), ltp)
        src = (self.prices.state().get("source") or "ltp call") if self.prices is not None else "ltp call"
        upd = {"last_ltp": ltp, "last_ltp_at": self._ts(), "ltp_high": hi, "ltp_low": lo, "last_ltp_source": src}
        moved = hi != job.get("ltp_high") or lo != job.get("ltp_low") or src != job.get("last_ltp_source")
        job.update(upd)
        if moved or time.time() - self.last_store_at >= float(self.c("ltp_store_sec", 5)):
            self.last_store_at = time.time()        # MongoDB: on a new high or low, else every few seconds
            self.store.update_job(job["job_id"], set_=upd)
        return ltp

    def _session_start(self, job, ltp):
        """The first pass of the next session: the open is recorded and the
        target goes back in unless it is still at the exchange (the AMO)."""
        jid, pos = job["job_id"], job["position"]
        if not ltp:
            ltp = self.broker.ltp(job["contract"])
        if not ltp:
            self._log("decision", "no price yet at the open - trying again on the next pass", "WARN")
            return
        base = float(pos["entry_price"])
        pnl_pct = 100.0 * (ltp - base) / base
        decision = {"at": self._ts(), "ltp": ltp, "pnl_pct": round(pnl_pct, 2), "avg_before": pos["avg_price"],
                    "scenario": "hold"}
        self.store.update_job(jid, set_={"decision": decision})
        job["decision"] = decision
        first, second = float(self.c("topup_first_loss_pct", 30.0)), float(self.c("topup_second_loss_pct", 50.0))
        lim = float(self.c("limit_topup_loss_pct", 0) or 0)
        flip = bool(job.get("no_topup"))        # the entry-day flip: no top-up of any kind (owner, 23 Dec 2026)
        expiry = self._expiry_day(job) and not flip
        limit = lim > 0 and pnl_pct >= -first - 1e-9 and not job.get("limit_topup") and not expiry and not flip
        fl = self.c("floor_target_pct", 10.0)
        if flip:
            self._say(f"session open: {ltp:.2f} vs the buy {base:.2f} = {pnl_pct:+.1f}%. {job['contract']['symbol']} is "
                      f"the entry-day flip of {job.get('flip_of')}: no top-up, no limit buy, no trailing - the target "
                      f"{float(job['target_price']):.2f} and the GIFT rules only; out at {self.c('exit_at', '15:30')} "
                      f"if not hit", jid, True, "decision")
        elif expiry:
            e = self._topup_levels(job)[1]
            ep = self.c("expiry_target_pct", 5.0)
            self._say(f"session open: {ltp:.2f} vs the buy {base:.2f} = {pnl_pct:+.1f}%. {job['contract']['symbol']} "
                      f"expires today - one LIMIT BUY now: {float(self.c('expiry_topup_pct', 100.0)):g}% at -{e:g}% "
                      f"({base * (1 - e / 100):.2f}); filled, the target = the new average + {ep:g}% (no cut, no "
                      f"trailing); the target filled first, the limit buy is cancelled; out at "
                      f"{self.c('exit_at', '15:30')} if not hit", jid, True, "decision")
        else:
            self._say(f"session open: {ltp:.2f} vs the buy {base:.2f} = {pnl_pct:+.1f}%. Watching live: at -{first:g}% "
                      f"({base * (1 - first / 100):.2f}) top up {self.c('topup_first_pct', 50.0):g}% and "
                      + (f"cut the target {self._cut_pct():g}%, then " if self._cut_pct() else "the target, not cut, ")
                      + "1 point lower per point; "
                      + (f"the other {100 - float(self.c('topup_first_pct', 50.0)):g}% as a LIMIT BUY at -{lim:g}% "
                         f"({base * (1 - lim / 100):.2f}), placed now, instead of the -{second:g}% buy - the target "
                         f"trailing on to the average + {fl:g}%"
                         if limit else f"at -{second:g}% ({base * (1 - second / 100):.2f}) top up to 100%, target = "
                                       f"average + {fl:g}%")
                      + f"; out at {self.c('exit_at', '15:30')} if not hit", jid, True, "decision")
        st = self._target_state(job)
        if st and st["status"] == "complete":
            self._close(job, "target", st["avg"] or job["target_price"], None)
            return
        to = job.get("target_order") or {}
        if (st and not st["final"] and to.get("kind") == "amo_target" and st.get("not_sent")
                and SP.special(self.cfg, self.now().date())):
            # a special session: an AMO Angel has not sent by the open is not at the exchange
            gone = self._cancel_resting(job, "the AMO was not sent to the special session - a normal target instead")
            if gone == "closed":
                return
            if gone is None:
                self._place_target(self.store.get_job(jid), job["target_price"], "target_day2")
        elif st and not st["final"]:
            self._log("decision", f"the target order {to.get('order_id')} ({to.get('variety', 'NORMAL')}, "
                                  f"{st['status']}) is still at the exchange - kept, no second sell placed")
            self._history(jid, "kept_at_open", price=job["target_price"], order_id=to.get("order_id"),
                          status=st["status"])
        else:
            self._place_target(self.store.get_job(jid), job["target_price"], "target_day2")
        if limit:
            self._place_limit_topup(self.store.get_job(jid))
        if expiry:
            self._expiry_limits(self.store.get_job(jid))
        self._topup_rules(self.store.get_job(jid), ltp)

    def _topup_rules(self, job, ltp):
        """Owner, 26 Oct 2026 - the price tracked live, against the FIRST buy
        price; at most 100% of the first amount added in all:
          already -50% or worse, nothing added yet -> add 100%; target =
              the new average + 10%
          first reaches -30% (topup_first_loss_pct)  -> add 50%; the target
              cut 25% (target_cut_pct - owner, 7 Dec 2026; 0 from 20 Nov,
              25% before), then 1 point lower per point below that buy,
              never under the new average + 10% (there trailing stops)
          after that, reaches -50%                  -> add the other 50%;
              target = the new average + 10% (trailing ends)
        The option's expiry day (owner, 26 Nov 2026): one level instead,
        -87% for 100%, a limit buy placed at the open (_expiry_limits) - at
        market only if it was refused; the target then the new average + 5%.
        True if it acted this pass."""
        if not ltp or job.get("status") != "open" or job.get("no_topup"):   # the flip: no top-up (23 Dec 2026)
            return False
        base = float(job["position"]["entry_price"])
        low, low_ms = self._session_low(job, ltp)
        done = float(job.get("topped_pct") or 0.0)
        first, second = self._topup_levels(job)    # the option's expiry day: -87% (both)
        half = float(self.c("topup_first_pct", 50.0))
        limit = bool((job.get("limit_topup") or {}).get("ok"))  # the other 50% rests as a limit buy (at -53%)
        expiry = self._expiry_day(job)
        did = {u.get("step") for u in job.get("topups") or []}

        def step_for(loss):
            if expiry:                          # one level, its limit buy's; at market only if that was refused
                placed = any((job.get(k) or {}).get("ok") for k in LIMIT_KEYS)
                if placed or did & {"first", "second", "full", "limit", "limit2"}:
                    return None
                return (float(self.c("expiry_topup_pct", 100.0)), "full") if loss >= second else None
            if limit:
                firsted = any(u.get("step") in ("first", "full") for u in job.get("topups") or [])
                return (half, "first") if not firsted and loss >= first else None
            if done <= 0 and loss >= second:
                return 100.0, "full"
            if done <= 0 and loss >= first:
                return half, "first"
            if 0 < done < 100 and loss >= second:
                return 100.0 - done, "second"
            return None

        loss_now = 100.0 * (base - float(ltp)) / base
        loss_low = 100.0 * (base - float(low)) / base
        now_ms = int(self.now().timestamp() * 1000)
        recent = not low_ms or now_ms - int(low_ms) <= float(self.c("missed_after_sec", 15)) * 1000
        # 1. the price now is in a top-up range: the rule as it stands
        st = step_for(loss_now)
        if st:
            self._missed = (False, None, None)
            return self._topup(job, ltp, st[0], loss_now, st[1])
        # 2. a dip the socket saw a moment ago (between two looks): live too
        st = step_for(loss_low)
        if st and recent:
            self._missed = (True, low, low_ms)
            return self._topup(job, ltp, st[0], loss_low, st[1])
        # 3. a dip missed (the desk down, a gap) and the price is back above the
        #    range: no buy - the target goes to the safe average + 10% (owner, 26 Oct 2026)
        if st:
            return self._missed_safe_target(job, ltp, low, low_ms, loss_low, st[1])
        return False

    def _expiry_day(self, job):
        """Today is the option's expiry (the next session after the buy): the
        expiry-day top-ups (owner, 14 Nov 2026 - every index)."""
        return str((job.get("contract") or {}).get("expiry_date") or "") == self.now().date().isoformat()

    def _expiry_limits(self, job):
        """The option's expiry day, at the open (owner, 26 Nov 2026): the one
        top-up as a resting LIMIT BUY - expiry_topup_pct (100%) at
        expiry_topup_loss_pct (-87%). Refused: bought at market when the price
        is there (_topup_rules). Cancelled at the exit or when the target fills."""
        if not job.get("limit_topup"):
            self._place_limit_topup(job, "limit_topup", self._topup_levels(job)[1],
                                    float(self.c("expiry_topup_pct", 100.0)))

    def _topup_levels(self, job):
        """(first, second) loss % that top up: -30% / -50%; on the option's
        expiry day one level, expiry_topup_loss_pct (87), as both."""
        if self._expiry_day(job):
            e = float(self.c("expiry_topup_loss_pct", 87.0))
            return e, e
        return float(self.c("topup_first_loss_pct", 30.0)), float(self.c("topup_second_loss_pct", 50.0))

    def _cut_pct(self):
        """The cut of the target at the first top-up: target_cut_pct (25% -
        owner, 7 Dec 2026: cut, then trailing from the cut target; 0 from
        20 Nov 2026, 25% before). Never under the new average + 10%."""
        return float(self.c("target_cut_pct", 25.0) or 0.0)

    def _target_pct(self, job):
        """The target over the average after a top-up: floor_target_pct (10%),
        on the option's expiry day expiry_target_pct (5%)."""
        return float(self.c("expiry_target_pct", 5.0) if self._expiry_day(job) else self.c("floor_target_pct", 10.0))

    def _missed_safe_target(self, job, ltp, low, low_ms, loss_low, step):
        """A top-up range crossed unseen, the price now outside it: nothing is
        bought, the target becomes the average + floor_target_pct (10%) if
        that is lower - once for each level missed."""
        jid, c, pos = job["job_id"], job["contract"], job["position"]
        level = "second" if step in ("second", "full") else "first"
        handled = list(job.get("missed_levels") or [])
        if level in handled:
            return False
        floor_pct = self._target_pct(job)
        safe = tick_round(float(pos["avg_price"]) * (1 + floor_pct / 100.0), c["tick"], up=True)
        cur = float(job["target_price"])
        when = datetime.fromtimestamp(low_ms / 1000, tz=IST).strftime("%H:%M:%S") if low_ms else "?"
        rec = {"at": self._ts(), "step": "missed", "level": level, "loss_pct": round(loss_low, 2), "low": low,
               "low_at": (datetime.fromtimestamp(low_ms / 1000, tz=IST).isoformat(timespec="seconds")
                          if low_ms else None), "ltp": round(float(ltp), 2), "qty": 0,
               "action": "safe_target" if safe < cur else "kept", "target_before": cur,
               "target_after": min(cur, safe), "avg_before": pos["avg_price"], "avg_after": pos["avg_price"],
               "qty_before": pos["qty"], "qty_after": pos["qty"], "mode": job.get("mode")}
        self.store.update_job(jid, set_={"missed_levels": handled + [level]}, push={"missed_topups": rec})
        if safe < cur:
            moved = self._move_target(job, safe, "safe_target",
                                      f"a top-up at {-loss_low:.1f}% was missed (low {low} at {when}); the price is "
                                      f"back at {ltp} - no buy, the target to the average + {floor_pct:g}%")
            if moved and (job.get("trail") or {}).get("active"):
                self.store.update_job(jid, set_={"trail": dict(job["trail"], active=False, stopped_at=self._ts(),
                                                               stop_reason="safe target after a missed top-up")})
        self._say(f"missed top-up: the price reached {low} ({-loss_low:.1f}%) at {when} while the desk was not "
                  f"watching, and is back at {ltp:.2f} - outside the range, so nothing bought; "
                  + (f"target {cur:.2f} -> {safe:.2f} (the average {pos['avg_price']} + {floor_pct:g}%, safe)"
                     if safe < cur else f"the target {cur:.2f} is already below the safe {safe:.2f} - kept"),
                  jid, True, "decision", "WARN")
        return True

    def _session_low(self, job, ltp):
        """(the lowest price of the next session so far, its epoch ms): this
        pass's price, every websocket tick, Angel's candles for minutes the desk
        was down - and kept on the job, so a restart does not forget it."""
        jid = job["job_id"]
        day = self.now().date()
        cur = self.sess_low.get(jid)
        if not cur or cur[0] != day or getattr(self, "_low_dirty", {}).get(jid):
            low, at = float(job.get("session_low") or 0) or None, None
            if job.get("session_low_day") != day.isoformat():
                low = None
            if self.recorder is not None:
                start = datetime.combine(day, dtime.fromisoformat(self.c("market_open", "09:15")), tzinfo=IST)
                s_ms = int(start.timestamp() * 1000)
                for ms, px in self.recorder.read(jid):
                    if ms >= s_ms and (low is None or px < low):
                        low, at = px, ms
                for b in self.recorder.read_candles(jid)["bars"].values():
                    if b["t"] >= s_ms and (low is None or b["l"] < low):
                        low, at = b["l"], b["t"]
            cur = (day, low if low is not None else float(ltp), at)
            self.sess_low[jid] = cur
            getattr(self, "_low_dirty", {}).pop(jid, None)
        if float(ltp) < cur[1]:
            cur = (day, float(ltp), int(self.now().timestamp() * 1000))
            self.sess_low[jid] = cur
        if cur[1] != job.get("session_low") or job.get("session_low_day") != day.isoformat():
            self.store.update_job(jid, set_={"session_low": cur[1], "session_low_day": day.isoformat(),
                                             "session_low_at": (datetime.fromtimestamp(cur[2] / 1000, tz=IST)
                                                                .isoformat(timespec="seconds") if cur[2] else None)})
            job["session_low"], job["session_low_day"] = cur[1], day.isoformat()
        return cur[1], cur[2]

    def _topup(self, job, ltp, pct, loss, step):
        """Add pct% of the first amount (x) at market: the most whole lots whose
        cost is within x + topup_tolerance_pct (10%) at this price, at least 1;
        then the target as the rule says. Never two sells: the
        resting target (or AMO) is cancelled first."""
        jid, c = job["job_id"], job["contract"]
        pos = job["position"]
        first_amount = float(pos["entry_price"]) * int(pos["entry_qty"])
        expiry = self._expiry_day(job)
        floor_pct = self._target_pct(job)       # the option's expiry day: 5%, after each top-up
        gone = self._cancel_resting(job, f"top-up {pct:g}% at {-loss:.1f}% - a new target for the whole position follows")
        if gone == "closed":
            return True
        if gone == "unsure":
            return True                         # tried again on the next pass
        job = self.store.get_job(jid)
        pos = job["position"]
        lot = int(c["lot_size"])
        amount = first_amount * pct / 100.0
        cap = amount * (1 + float(self.c("topup_tolerance_pct", 10.0)) / 100.0)
        n = max(1, int(math.floor(cap / (ltp * lot) + 1e-9)))
        add = n * lot
        missed, low, low_ms = getattr(self, "_missed", (False, None, None))
        if missed:
            when = datetime.fromtimestamp(low_ms / 1000, tz=IST).strftime("%H:%M:%S") if low_ms else "?"
            self._log("decision", f"the price touched {low:.2f} ({-loss:.1f}%) at {when}, between two looks - "
                                  f"topping up now at the market (~{ltp:.2f})", "WARN")
        self._log("decision", f"{-loss:.1f}% below the buy {pos['entry_price']:.2f}: top up {pct:g}% of "
                              f"Rs {first_amount:,.0f} = Rs {amount:,.0f} -> {n} lot(s) = {add} qty @ ~{ltp:.2f} "
                              f"(Rs {add * ltp:,.0f}; the most lots within Rs {cap:,.0f}, at least 1)", "TRADE")
        self._log("order", f"BUY {c['symbol']} x{add} at market (top-up {step})", "TRADE")
        buy = self.broker.buy_market(c, add)
        buy.update(kind=f"topup_{step}", at=self._ts())
        self.store.add_order(jid, buy)
        if not buy.get("ok"):
            fails = int(job.get("topup_failures") or 0) + 1
            self.store.update_job(jid, set_={"topup_failures": fails})
            self._say(f"top-up BUY x{add} not filled ({buy.get('error')}) - the target {job['target_price']:.2f} "
                      f"goes back in" + ("; trying again on the next pass" if fails < 3 else "; no more tries"),
                      jid, True, "order", "ERROR")
            if fails >= 3:
                self.store.update_job(jid, set_={"topped_pct": 100.0})
            self._place_target(self.store.get_job(jid), job["target_price"], "target_after_failed_topup")
            return True
        q2, p2 = int(buy["filled"]), float(buy["avg_price"])
        q = int(pos["qty"]) + q2
        avg = (float(pos["avg_price"]) * int(pos["qty"]) + p2 * q2) / q
        floor = tick_round(avg * (1 + floor_pct / 100.0), c["tick"], up=True)
        done = float(job.get("topped_pct") or 0.0) + pct
        if step == "first" and not expiry:
            target = max(floor, tick_round(float(job["target_price"]) * (1 - self._cut_pct() / 100.0),
                                           c["tick"], up=True))
        else:
            target = floor
        topups = list(job.get("topups") or []) + [{"at": buy["at"], "step": step, "pct": pct, "loss_pct": round(loss, 2),
                                                   "missed": bool(missed), "low": low,
                                                   "low_at": (datetime.fromtimestamp(low_ms / 1000, tz=IST)
                                                              .isoformat(timespec="seconds") if low_ms else None),
                                                   "ltp": round(float(ltp), 2), "qty": q2, "price": round(p2, 2),
                                                   "amount": round(p2 * q2, 2), "order_id": buy.get("order_id"),
                                                   "qty_before": int(pos["qty"]), "qty_after": q,
                                                   "avg_before": round(float(pos["avg_price"]), 2),
                                                   "avg_after": round(avg, 2),
                                                   "invested_after": round(float(pos["invested"]) + p2 * q2, 2),
                                                   "target_before": job.get("target_price"), "target_after": target,
                                                   "floor": floor, "mode": job.get("mode")}]
        new_pos = dict(pos, qty=q, avg_price=round(avg, 2), invested=round(float(pos["invested"]) + p2 * q2, 2),
                       added_qty=int(pos.get("added_qty") or 0) + q2, added_price=round(p2, 2),
                       added_amount=round(float(pos.get("added_amount") or 0) + p2 * q2, 2), added_at=buy["at"])
        decision = dict(job.get("decision") or {}, scenario="topup_100" if done >= 100 else "topup_50",
                        added_qty=new_pos["added_qty"], added_price=round(p2, 2), avg_after=round(avg, 2),
                        added_amount=new_pos["added_amount"], first_invested=round(first_amount, 2))
        upd = {"position": new_pos, "topped_pct": done, "topups": topups, "decision": decision}
        if step == "first" and target > floor:
            upd["trail"] = {"active": True, "ref": round(p2, 2), "low": round(p2, 2), "initial": target, "floor": floor,
                            "step": float(self.c("trail_step_points", 1.0)), "started_at": buy["at"], "steps": []}
        elif job.get("trail"):
            upd["trail"] = dict(job["trail"], active=False, stopped_at=self._ts(),
                                stop_reason=f"top-up to {done:g}%: target = average + {floor_pct:g}%")
        self.store.update_job(jid, set_=upd)
        self._say(f"{-loss:.1f}% below the buy: topped up {pct:g}% ({q2} @ {p2:.2f}, Rs {p2 * q2:,.0f}) - now "
                  f"{q} @ {avg:.2f}; target {target:.2f}"
                  + ((f" (cut {self._cut_pct():g}%; then" if self._cut_pct() else " (not cut;")
                     + f" 1 point lower per point below {p2:.2f}, never under {floor:.2f})"
                     if step == "first" and target > floor
                     else f" (= average + {floor_pct:g}%" + (", the option's expiry day)" if expiry else ")")),
                  jid, True, "decision", "TRADE")
        self._place_target(self.store.get_job(jid), target, f"target_after_topup_{step}")
        return True

    # ── the limit top-up (opened above -30%) ───────────────────────────────
    def _place_limit_topup(self, job, key="limit_topup", lim=None, pct=None):
        """The other 50% (x) as a resting LIMIT BUY at limit_topup_loss_pct (53%)
        below the first buy: the most lots within x + topup_tolerance_pct
        (10%) at that price, at least 1. Refused: the -50% buy stands.
        The option's expiry day: the one top-up, -87% for 100% (owner, 26 Nov
        2026 - _expiry_limits)."""
        jid, c, pos = job["job_id"], job["contract"], job["position"]
        base, lot = float(pos["entry_price"]), int(c["lot_size"])
        first_amount = base * int(pos["entry_qty"])
        lim = float(self.c("limit_topup_loss_pct", 53.0) if lim is None else lim)
        pct = 100.0 - float(self.c("topup_first_pct", 50.0)) if pct is None else float(pct)
        expiry = self._expiry_day(job)
        price = tick_round(base * (1 - lim / 100.0), c["tick"], up=False)
        amount = first_amount * pct / 100.0
        cap = amount * (1 + float(self.c("topup_tolerance_pct", 10.0)) / 100.0)
        q = max(1, int(math.floor(cap / (price * lot) + 1e-9))) * lot
        self._log("order", f"BUY {c['symbol']} x{q} LIMIT {price:.2f} DAY (limit top-up at -{lim:g}%)", "TRADE")
        o = self.broker.place_limit_buy(c, q, price)
        rec = dict(o, kind=key, at=self._ts(), price=price, pct=pct, loss_pct=lim,
                   amount=round(amount, 2), cap=round(cap, 2), booked=0)
        self.store.add_order(jid, rec)
        self.store.update_job(jid, set_={key: rec})
        second = float(self.c("topup_second_loss_pct", 50.0))
        if expiry:
            self._say(f"LIMIT BUY {c['symbol']} x{q} @ {price:.2f} " + (
                f"resting (-{lim:g}% below the buy {base:.2f}: {pct:g}% of Rs {first_amount:,.0f} = Rs {amount:,.0f}, "
                f"the most lots within Rs {cap:,.0f}) - filled, the target = the new average + "
                f"{self.c('expiry_target_pct', 5.0):g}%; cancelled if the target fills first"
                if rec.get("ok") else f"(-{lim:g}%) was not placed ({rec.get('error')}) - bought at market at "
                                      f"-{lim:g}% instead"), jid, True, "decision" if rec.get("ok") else "order",
                "TRADE" if rec.get("ok") else "WARN")
        elif rec.get("ok"):
            self._say(f"LIMIT BUY {c['symbol']} x{q} @ {price:.2f} resting (-{lim:g}% below the buy {base:.2f}: "
                      f"{pct:g}% of Rs {first_amount:,.0f} = Rs {amount:,.0f}, the most lots within Rs {cap:,.0f}) - "
                      f"instead of the -{second:g}% buy; filled, the target keeps trailing 1 point per point down "
                      f"to the new average + {self.c('floor_target_pct', 10.0):g}%", jid, True, "decision", "TRADE")
        else:
            self._say(f"the LIMIT BUY {c['symbol']} x{q} @ {price:.2f} (-{lim:g}%) was not placed ({rec.get('error')}) "
                      f"- the -{second:g}% top-up stands", jid, True, "order", "WARN")

    def _limit_fill(self, job, new, px, lt, key="limit_topup"):
        """The job's update for `new` more bought by the limit top-up at px:
        the position, the average, the top-up's record. The target is not
        reset (owner, 6 Nov 2026): it stays and keeps trailing 1 point per
        point, its floor now the new average + floor_target_pct (10%). The
        option's expiry day: the target = the new average + expiry_target_pct
        (5%), no trailing (owner, 14 Nov 2026). (update, target)."""
        c, pos = job["contract"], job["position"]
        floor_pct = self._target_pct(job)
        q = int(pos["qty"]) + new
        avg = (float(pos["avg_price"]) * int(pos["qty"]) + px * new) / q
        floor = tick_round(avg * (1 + floor_pct / 100.0), c["tick"], up=True)
        pct = float(lt["pct"]) * new / int(lt["qty"])
        done = float(job.get("topped_pct") or 0.0) + pct
        base, at = float(pos["entry_price"]), self._ts()
        first_amount = base * int(pos["entry_qty"])
        target = floor if self._expiry_day(job) else float(job["target_price"])
        step = "limit" if key == "limit_topup" else "limit2"
        topups = list(job.get("topups") or []) + [{"at": at, "step": step, "pct": round(pct, 2),
                                                   "loss_pct": round(100.0 * (base - px) / base, 2), "missed": False,
                                                   "low": None, "low_at": None, "ltp": None, "qty": new,
                                                   "price": round(px, 2), "amount": round(px * new, 2),
                                                   "order_id": lt.get("order_id"), "qty_before": int(pos["qty"]),
                                                   "qty_after": q, "avg_before": round(float(pos["avg_price"]), 2),
                                                   "avg_after": round(avg, 2),
                                                   "invested_after": round(float(pos["invested"]) + px * new, 2),
                                                   "target_before": target, "target_after": target,
                                                   "floor": floor, "mode": job.get("mode")}]
        new_pos = dict(pos, qty=q, avg_price=round(avg, 2), invested=round(float(pos["invested"]) + px * new, 2),
                       added_qty=int(pos.get("added_qty") or 0) + new, added_price=round(px, 2),
                       added_amount=round(float(pos.get("added_amount") or 0) + px * new, 2), added_at=at)
        decision = dict(job.get("decision") or {}, scenario="topup_limit",
                        added_qty=new_pos["added_qty"], added_price=round(px, 2), avg_after=round(avg, 2),
                        added_amount=new_pos["added_amount"], first_invested=round(first_amount, 2))
        upd = {"position": new_pos, "topped_pct": round(done, 2), "topups": topups, "decision": decision,
               key: dict(lt, booked=int(lt.get("booked") or 0) + new)}
        if job.get("trail"):                    # trailing on (again) to the lower floor
            upd["trail"] = dict(job["trail"], floor=floor, active=target > floor + 1e-9)
        return upd, target

    def _limit_topup_check(self, job):
        """The resting limit top-ups (one; two on the option's expiry day),
        every order_poll_sec (paper: every pass). True if one acted."""
        keys = [k for k in LIMIT_KEYS if (job.get(k) or {}).get("ok") and not (job.get(k) or {}).get("final")]
        if not keys:
            return False
        if self.broker.mode != "paper" and time.time() - self.last_limit_check < float(self.c("order_poll_sec", 3)):
            return False
        self.last_limit_check = time.time()
        for k in keys:
            if self._limit_check_one(self.store.get_job(job["job_id"]) or job, k):
                return True
        return False

    def _limit_check_one(self, job, key):
        """A fill: the target cancelled, the position booked, the target back
        in for the whole position (_limit_fill). True if it acted."""
        lt = job.get(key) or {}
        if not lt.get("ok") or lt.get("final"):
            return False
        st = self.broker.order_state(lt)
        if not st:
            return False
        jid, c = job["job_id"], job["contract"]
        if st["status"] != lt.get("status"):
            self._log("order", f"limit top-up {lt.get('order_id')} is now {st['status']}"
                               + (f" (filled {st['filled']} @ {st['avg']})" if st.get("filled") else ""),
                      "TRADE" if st.get("filled") else ("WARN" if st["status"] == "rejected" else "INFO"))
        lt = dict(lt, status=st["status"], final=bool(st["final"]))
        new = int(st["filled"] or 0) - int(lt.get("booked") or 0)
        if new <= 0:
            self.store.update_job(jid, set_={key: lt})
            if st["final"] and st["status"] != "complete":
                self._say(f"the limit top-up {lt.get('order_id')} is {st['status']}" + (f" ({st['text']})" if st.get("text")
                          else "") + f" - nothing bought; no -{lt.get('loss_pct', 50):g}% buy today", jid, True,
                          "order", "WARN")
            return False
        px = float(st["avg"] or lt["price"])
        gone = self._cancel_resting(job, f"the limit top-up bought {new} @ {px:.2f} - a new target for the whole "
                                         f"position follows")
        if gone == "closed":
            return True                         # the target filled first: _close cancelled this and said what it bought
        if gone == "unsure":
            return True                         # booked on the next pass, once the target is cancelled
        job = self.store.get_job(jid)
        upd, target = self._limit_fill(job, new, px, lt, key)
        self.store.update_job(jid, set_=upd)
        p = upd["position"]
        self._say(f"limit top-up filled: +{new} @ {px:.2f} ({-upd['topups'][-1]['loss_pct']:.1f}% below the buy) - now "
                  f"{p['qty']} @ {p['avg_price']:.2f}; target {target:.2f} for all {p['qty']}, "
                  + (f"= the average + {self._target_pct(job):g}% (the option's expiry day)" if self._expiry_day(job)
                     else f"trailing 1 point per point, floor {upd['topups'][-1]['floor']:.2f} (= the average + "
                     f"{self.c('floor_target_pct', 10.0):g}%)" if job.get("trail") else
                     f"the -{self._topup_levels(job)[0]:g}% top-up and its trailing to come"), jid, True, "decision", "TRADE")
        self._place_target(self.store.get_job(jid), target, "target_after_limit_topup")
        return True

    def _limit_topup_stop(self, job, why, book=True):
        """Every resting limit top-up cancelled (an exit, a close - the target
        filled first). (the job now, quantity bought and not booked)."""
        extra = 0
        for k in LIMIT_KEYS:
            job, n = self._limit_stop_one(job, why, book, k)
            extra += n
        return job, extra

    def _limit_stop_one(self, job, why, book, key):
        """One limit top-up cancelled. book: what it bought before the cancel
        joins the position (then it is sold too); else only counted."""
        lt = job.get(key) or {}
        if not lt.get("ok") or lt.get("final"):
            return job, 0
        jid = job["job_id"]
        self._log("order", f"cancelling the limit top-up {lt.get('order_id')} - {why}")
        st = self.broker.cancel(lt)
        self.store.add_order(jid, {"kind": "limit_topup_cancel", "at": self._ts(), "order_id": lt.get("order_id"),
                                   "state": st, "why": why})
        lt = dict(lt, status=(st or {}).get("status", "unknown"), final=bool(st and st["final"]))
        if not st or not st["final"]:
            self._say(f"the limit top-up {lt.get('order_id')} did not confirm cancelled ({(st or {}).get('status')}) "
                      f"- check the Angel app", jid, True, "order", "ERROR")
        new = int((st or {}).get("filled") or 0) - int(lt.get("booked") or 0)
        if new > 0 and book:
            job = self.store.get_job(jid)
            upd, _ = self._limit_fill(job, new, float(st["avg"] or lt["price"]), lt, key)
            upd[key] = dict(upd[key], status=lt["status"], final=lt["final"])
            self.store.update_job(jid, set_=upd)
            self._say(f"the limit top-up bought {new} @ {float(st['avg'] or lt['price']):.2f} before the cancel - "
                      f"booked, sold with the rest", jid, True, "order", "WARN")
            return self.store.get_job(jid), 0
        self.store.update_job(jid, set_={key: lt})
        return self.store.get_job(jid) or job, max(0, new)

    def _limit_leftovers(self):
        """A limit top-up still resting after its trade closed (its cancel not
        confirmed): cancelled again every limit_cancel_retry_sec (10) until it
        is final (owner, 6 Nov 2026: cancelled whatever happens). After the
        session the exchange has cancelled it (a DAY order)."""
        if time.time() - self.last_leftover_check < float(self.c("limit_cancel_retry_sec", 10)):
            return
        self.last_leftover_check = time.time()
        for j, key in ((j, k) for j in self.store.recent_jobs(5) for k in LIMIT_KEYS):
            lt = j.get(key) or {}
            if j.get("status") != "closed" or not lt.get("ok") or lt.get("final") or j.get("mode") != self.broker.mode:
                continue
            jid, oid = j["job_id"], lt.get("order_id")
            closed_day = str((j.get("result") or {}).get("closed_at") or "")[:10]
            if closed_day != self.now().date().isoformat() or not self._market_open(self.now()):
                self.store.update_job(jid, set_={key: dict(lt, status="expired", final=True)})
                self._log("order", f"the limit top-up {oid} of {jid}: the session is over - a DAY order, gone")
                continue
            st = self.broker.cancel(lt)
            if not st or not st["final"]:
                self._log("order", f"the limit top-up {oid} of the closed trade {jid} is still "
                                   f"{(st or {}).get('status', 'unreadable')} - cancelling again", "WARN")
                continue
            self.store.update_job(jid, set_={key: dict(lt, status=st["status"], final=True)})
            extra = int(st.get("filled") or 0) - int(lt.get("booked") or 0)
            self._say(f"the limit top-up {oid} of the closed trade is now {st['status']}"
                      + (f" - it bought {extra} of {j['contract']['symbol']}: the account holds them, sell them in "
                         f"the Angel app" if extra > 0 else ""), jid, True, "order", "ERROR" if extra > 0 else "INFO")

    # ── the trailing target (after the first top-up) ───────────────────────
    def _trail(self, job, ltp):
        """1 point lower for each point the price has fallen below the top-up
        buy (the lowest since then), never under the floor (the average + 10%);
        at the floor the trailing stops. It only ever comes down."""
        tr = dict(job["trail"])
        if not ltp:
            return
        jid, c = job["job_id"], job["contract"]
        low = min(float(tr["low"]), float(ltp))
        moved_low = low < float(tr["low"])
        tr["low"] = round(low, 2)
        drop = math.floor((float(tr["ref"]) - low) / float(tr["step"]) + 1e-9) * float(tr["step"])
        want = max(float(tr["floor"]), tick_round(float(tr["initial"]) - max(0.0, drop), c["tick"], up=True))
        cur = float(job["target_price"])
        if want >= cur - 1e-9 or time.time() - self.last_trail_modify < float(self.c("trail_modify_gap_sec", 3)):
            if moved_low:
                self.store.update_job(jid, set_={"trail": tr})
                job["trail"] = tr
            return
        self.last_trail_modify = time.time()
        why = (f"price {ltp} - lowest {low:.2f}, {drop:g} point(s) below the top-up buy {float(tr['ref']):.2f}")
        if not self._move_target(job, want, "trail", why):
            self.store.update_job(jid, set_={"trail": tr})
            return
        tr["steps"] = list(tr.get("steps") or []) + [{"at": self._ts(), "ltp": ltp, "low": tr["low"],
                                                     "from": cur, "to": want}]
        if want <= float(tr["floor"]) + 1e-9:
            tr.update(active=False, stopped_at=self._ts(),
                      stop_reason=f"reached the floor {float(tr['floor']):.2f} (average + "
                                  f"{self.c('floor_target_pct', 10.0):g}%) - trailing stops")
            self._say(f"target trailed to its floor {want:.2f} - trailing stops", jid, True, "trail", "TRADE")
        self.store.update_job(jid, set_={"trail": tr})
        job["trail"] = tr

    def _move_target(self, job, price, kind, why):
        """The resting target to `price` (modified in place: one sell all along).
        True if the target is now `price`."""
        jid, c = job["job_id"], job["contract"]
        q, cur = int(job["position"]["qty"]), float(job["target_price"])
        to = job.get("target_order") or {}
        if job.get("soft_target") or not to.get("ok"):
            self.store.update_job(jid, set_={"target_price": price})
            job["target_price"] = price
            self._history(jid, kind, price=price, previous=cur, watched=True, why=why)
            self._log("trail", f"watched target {cur:.2f} -> {price:.2f} ({why})", "TRADE")
            return True
        r = self.broker.modify_sell(to, c, q, price)
        if r.get("ok"):
            to = dict(to, price=price, price_sent=price)
            self.store.update_job(jid, set_={"target_price": price, "target_order": to})
            job.update(target_price=price, target_order=to)
            self._history(jid, kind, price=price, previous=cur, order_id=to.get("order_id"), why=why)
            self._log("trail", f"target {cur:.2f} -> {price:.2f} ({why})", "TRADE")
            return True
        st = self.broker.order_state(to)
        if st and st["status"] == "complete":
            self._log("trail", "the target had filled before the modify - closing as a target hit", "TRADE")
            self._close(job, "target", st["avg"] or cur, None)
            return False
        if st and st["final"]:
            self._log("trail", f"the target {to.get('order_id')} is {st['status']} - placing a new one at {price:.2f}",
                      "WARN")
            self._place_target(job, price, "target_trail")
            return True
        self._log("trail", f"modify to {price:.2f} refused ({r.get('error')}) - trying again shortly", "WARN")
        self._history(jid, kind + "_refused", price=price, previous=cur, order_id=to.get("order_id"),
                      error=r.get("error"))
        return False

    def _target_state(self, job):
        """The resting target's state at the broker, or None if there is none."""
        to = job.get("target_order")
        if not (to and to.get("ok")):
            return None
        return self.broker.order_state(to)

    def _cancel_resting(self, job, why):
        """Cancel the target still at the exchange (the AMO) before another
        sell goes in - never two at once. 'closed' if it had filled (closed as a
        target hit), 'unsure' if the cancel is not confirmed, else None."""
        jid, c = job["job_id"], job["contract"]
        st = self._target_state(job)
        if st is None or (st["final"] and st["status"] != "complete"):
            return None
        to = job["target_order"]
        if st["status"] != "complete":
            self._log("order", f"cancelling the target {to.get('order_id')} ({to.get('variety', 'NORMAL')}) - {why}")
            st = self.broker.cancel(to)
            self.store.add_order(jid, {"kind": "target_cancel", "at": self._ts(), "order_id": to.get("order_id"),
                                       "variety": to.get("variety", "NORMAL"), "state": st, "why": why})
        if st and st["status"] == "complete":
            self._log("exit", "the target had filled - closing as a target hit", "TRADE")
            self._close(job, "target", st["avg"] or job["target_price"], None)
            return "closed"
        if not st or not st["final"]:
            self._say(f"the target {to.get('order_id')} did not confirm cancelled ({(st or {}).get('status')}) - "
                      f"no new order sent; check the Angel app", jid, True, "order", "ERROR")
            return "unsure"
        if st.get("filled"):
            held = self.broker.net_qty(c)
            if held is not None:
                self.store.update_job(jid, set_={"position": dict(job["position"], qty=int(held))})
            self._say(f"{st['filled']} of the target filled before the cancel - the account holds {held}",
                      jid, True, "order", "WARN")
        return None

    # ── after the close (live): the target as an AMO for the next open ─────
    def _amo_slot(self, now):
        """The day of the latest amo_at (17:00): today's from 17:00, yesterday's
        until amo_until (08:55) the next morning; None in between."""
        t = _secs(now)
        if t >= _hm(self.c("amo_at", "17:00")):
            return now.date()
        if t < _hm(self.c("amo_until", "08:55")):
            return now.date() - timedelta(days=1)
        return None

    def _amo_check(self, job):
        """Every day at amo_at - weekends and holidays too: Angel drops an AMO
        over a weekend or a holiday - while a live trade waits for its next
        session: the target AMO is kept if it is at Angel, placed if not."""
        if (self.broker.mode != "live" or not self.c("amo_exit", True)
                or not hasattr(self.broker, "place_amo_sell") or job.get("decision")):
            return
        now = self.now()
        slot = self._amo_slot(now)
        if slot is None or slot.isoformat() < job["trade_date"]:
            return
        jid, key = job["job_id"], slot.isoformat()
        rec = job.get("amo_check") or {}
        if rec.get("slot") == key:
            if rec.get("done") or int(rec.get("attempts") or 0) >= int(self.c("amo_tries", 3)):
                return
            if rec.get("failed_at") and (now - datetime.fromisoformat(rec["failed_at"])).total_seconds() \
                    < float(self.c("amo_retry_sec", 300)):
                return
        else:
            rec = {"slot": key, "attempts": 0}
        to = job.get("target_order") or {}
        st = self._target_state(job)
        if st and st["status"] == "complete":
            self._close(job, "target", st["avg"] or job["target_price"], None)
            return
        if st and not st["final"] and to.get("kind") == "amo_target":
            rec.update(done=True, checked_at=self._ts(), action="kept")
            self.store.update_job(jid, set_={"amo_check": rec},
                                  push={"amo_history": {"at": self._ts(), "slot": key, "action": "kept",
                                                        "order_id": to.get("order_id"), "status": st["status"]}})
            self._log("order", f"{key} {self.c('amo_at', '17:00')} check: the AMO target {to.get('order_id')} is at "
                               f"Angel ({st['status']}) - kept")
            return
        why = ("no target order at Angel" if not to.get("ok") else
               f"the target {to.get('order_id')} ({to.get('variety', 'NORMAL')}) is "
               f"{(st or {}).get('status', 'unreadable')}")
        o = self._place_amo(job, why)
        rec["attempts"] = int(rec.get("attempts") or 0) + 1
        hist = {"at": self._ts(), "slot": key, "action": "placed" if o.get("ok") else "refused", "why": why,
                "order_id": o.get("order_id"), "status": o.get("status"), "error": o.get("error"),
                "price": job["target_price"], "qty": int(job["position"]["qty"])}
        if o.get("ok"):
            rec.update(done=True, checked_at=self._ts(), action="placed")
        else:
            rec.update(failed_at=self._ts(), error=o.get("error"))
            last = rec["attempts"] >= int(self.c("amo_tries", 3))
            self._say(f"AMO target refused ({o.get('error')}) - "
                      + ("no more tries: the target goes in normally at the open" if last
                         else f"retrying in {float(self.c('amo_retry_sec', 300)) / 60:g} min "
                              f"({rec['attempts']}/{self.c('amo_tries', 3)})"),
                      jid, last, "order", "ERROR" if last else "WARN")
        self.store.update_job(jid, set_={"amo_check": rec}, push={"amo_history": hist})

    def _place_amo(self, job, why):
        jid, c = job["job_id"], job["contract"]
        q, tp = int(job["position"]["qty"]), float(job["target_price"])
        self._log("order", f"AMO SELL {c['symbol']} x{q} LIMIT {tp:.2f} for the next open ({why})", "TRADE")
        o = self.broker.place_amo_sell(c, q, tp)
        o.update(kind="amo_target", at=self._ts(), price=tp)
        self.store.add_order(jid, o)
        if o.get("ok"):
            amo = {"order_id": o.get("order_id"), "uid": o.get("uid"), "price": tp, "qty": q,
                   "placed_at": o["at"], "status": o.get("status"), "why": why}
            self.store.update_job(jid, set_={"amo": amo, "target_order": o, "target_last_status": o.get("status"),
                                             "soft_target": False})
            self._history(jid, "amo_target", price=tp, qty=q, order_id=o.get("order_id"), variety="AMO",
                          status=o.get("status"), why=why)
            self._say(f"AMO target SELL {c['symbol']} x{q} @ {tp:.2f} placed for the next open "
                      f"({o.get('order_id')}, {o.get('status')}); cancelled and sold at market at "
                      f"{self.c('exit_at', '15:30')} if not hit", jid, True, "order", "TRADE")
        return o

    def _after_close(self, job):
        self._amo_check(job)
        self._gift(job)
        self._gift_target(job)

    # ── recording a trade's prices (btst/recorder.py) ──────────────────────
    def _start_recording(self, jid, c, start_iso, trade_day):
        """From the fill to market_close of the next trading day - past the exit too."""
        if self.recorder is None:
            return
        nxt = self._next_session(trade_day)
        until = datetime.combine(nxt, dtime.fromisoformat(self.c("market_close", "15:45", day=nxt)), tzinfo=IST)
        rec = {"status": "recording", "token": str(c["token"]), "symbol": c["symbol"], "exchange": c["exchange"],
               "from": start_iso, "until": until.isoformat(timespec="seconds"), "file": self.recorder.path(jid)}
        self.store.update_job(jid, set_={"recording": rec})
        self.rec_checked = 0.0
        self._log("record", f"recording {c['symbol']}'s prices for {jid} until {rec['until']} (every tick, "
                            f"saved to MongoDB after that)")

    def _on_tick(self, token, price, ts):
        """The websocket's thread (and LTP calls): a price for each trade recording this contract."""
        for jid in self.rec_map.get(str(token), ()):
            self.recorder.record(jid, ts, price)
            low = self.sess_low.get(jid)
            if low and low[0] == datetime.fromtimestamp(ts, tz=IST).date() and price < low[1]:
                self.sess_low[jid] = (low[0], price, int(ts * 1000))   # the socket's thread: read by _topup_rules

    def _recording_pass(self):
        if self.recorder is None:
            return
        if time.time() - self.rec_checked >= 10:
            self.rec_checked = time.time()
            try:
                self.rec_jobs = self.store.recording_jobs()
            except Exception as e:
                self._log("record", f"recording list unreadable: {e!r}", "WARN")
        now, live, rec_map = self.now(), [], {}
        for j in self.rec_jobs:
            r = j.get("recording") or {}
            until = datetime.fromisoformat(r["until"])
            if now >= until + timedelta(minutes=2):
                if time.time() - self.rec_failed.get(j["job_id"], 0.0) >= 300:
                    self._finalize_recording(j)
                continue
            live.append(j)
            rec_map.setdefault(r["token"], []).append(j["job_id"])
            self._backfill_gaps(j)
        self.rec_map = rec_map
        self.rec_extra = [j["contract"] for j in live if j.get("contract")]

    def _window_minutes(self, start, end):
        """Every minute (epoch ms of its start) the market traded between start and end."""
        out = []
        d = start.date()
        while d <= end.date():
            if SP.trading_day(self.cfg, d):
                o = dtime.fromisoformat(self.c("market_open", "09:15", day=d))
                c = dtime.fromisoformat(self.c("market_close", "15:45", day=d))
                a = max(start, datetime.combine(d, o, tzinfo=IST))
                b = min(end, datetime.combine(d, c, tzinfo=IST))
                t = int(a.timestamp()) // 60 * 60_000
                while t < int(b.timestamp() * 1000):
                    out.append(t)
                    t += 60_000
            d += timedelta(days=1)
        return out

    def _backfill_gaps(self, job, force=False, final=False):
        """The minutes of the window with no tick - the desk down, the socket
        silent - from Angel's 1-minute candles, into the recording's candle
        cache. Right after a start and every backfill_every_sec (300 s); a
        minute asked once is not asked again (no candle = no trade). At most
        backfill_calls (3) requests a pass outside the final save. Returns the
        minutes still not asked for."""
        if self.recorder is None or self.candles_fn is None:
            return 0
        jid = job["job_id"]
        if not force and time.time() - self.rec_backfill_at.get(jid, 0.0) < float(self.c("backfill_every_sec", 300)):
            return 0
        self.rec_backfill_at[jid] = time.time()
        r, c = job["recording"], job.get("contract") or {}
        start = datetime.fromisoformat(r["from"])
        until = datetime.fromisoformat(r["until"])
        end = until if final else min(until, self.now() - timedelta(minutes=2))   # whole minutes Angel has closed
        if end <= start:
            return 0
        have = {ms - ms % 60_000 for ms, _ in self.recorder.read(jid)}
        cache = self.recorder.read_candles(jid)
        gaps = [t for t in self._window_minutes(start, end) if t not in have and t not in cache["checked"]]
        if not gaps:
            return 0
        by_day = {}                            # one request per trading day: its first to its last gap
        for t in gaps:
            by_day.setdefault(datetime.fromtimestamp(t / 1000, tz=IST).date(), []).append(t)
        filled = asked = calls = 0
        for day_, mins in sorted(by_day.items()):
            if not final and calls >= int(self.c("backfill_calls", 3)):
                break
            calls += 1
            a, b = min(mins), max(mins)
            a_dt, b_dt = datetime.fromtimestamp(a / 1000, tz=IST), datetime.fromtimestamp(b / 1000 + 60, tz=IST)
            try:
                got = self.candles_fn(c, a_dt, b_dt) or []
            except Exception as e:
                self._log("record", f"{jid}: Angel's candles {a_dt:%d %b %H:%M}-{b_dt:%H:%M} not read ({e!r}) - "
                                    f"tried again later", "WARN")
                break
            want = set(mins)
            for bar in got:
                if bar["t"] in want:
                    cache["bars"][bar["t"]] = dict(bar, src="candle")
                    filled += 1
            cache["checked"].update(want)
            asked += len(want)
        if asked:
            self.recorder.save_candles(jid, cache)
            if not hasattr(self, "_low_dirty"):
                self._low_dirty = {}
            self._low_dirty[jid] = True             # a dip while the desk was down may be in them
            self._log("record", f"{jid}: {asked} minute(s) with no tick (the desk down or the socket silent) "
                                f"asked from Angel's 1-minute candles - {filled} had trades, filled")
        return sum(1 for t in gaps if t not in cache["checked"])

    def _finalize_recording(self, job):
        """The window is over: 1-minute bars (gaps from Angel's candles), the
        gzipped ticks and the trade's events into MongoDB; the local file goes
        once the copy is checked."""
        jid, r, c = job["job_id"], job["recording"], job.get("contract") or {}
        try:
            ticks = self.recorder.read(jid)
            missing = self._backfill_gaps(job, force=True, final=True)
            if missing and self.candles_fn is not None:
                tries = self.rec_candle_tries.get(jid, 0) + 1
                self.rec_candle_tries[jid] = tries
                if tries < 3:                   # often a rate limit: the save waits and tries again
                    raise RuntimeError(f"{missing} minute(s) still unfilled from Angel's candles; try {tries} of 3")
                self._log("record", f"{jid}: {missing} minute(s) could not be filled from Angel's candles - "
                                    f"saved with what there is", "WARN")
            tick_bars = REC.bars(ticks)
            candle_bars = list(self.recorder.read_candles(jid)["bars"].values())
            merged = REC.merge(tick_bars, candle_bars)
            gz = self.recorder.compress(jid)
            try:
                from bson import Binary
                gz_value = Binary(gz)
            except ImportError:
                gz_value = gz
            filled = sum(1 for b in merged if b.get("src") == "candle")
            fresh = self.store.get_job(jid) or job
            ext = CH.extremes(fresh, merged, ticks)
            self.store.save_ticks({"job_id": jid, "symbol": r.get("symbol"), "token": r.get("token"),
                                   "exchange": r.get("exchange"), "from": r.get("from"), "until": r.get("until"),
                                   "count": len(ticks), "bars": merged, "gz": gz_value, "gz_bytes": len(gz),
                                   "candle_minutes": filled, "events": CH.events(fresh), "extremes": ext,
                                   "saved_at": self._ts()})
            check = self.store.get_ticks(jid)
            if not check or int(check.get("count", -1)) != len(ticks):
                raise RuntimeError("the saved copy does not match the local file")
            self.recorder.remove(jid)
            self.store.update_job(jid, set_={"recording": dict(r, status="saved", count=len(ticks), bars=len(merged),
                                                               candle_minutes=filled, gz_bytes=len(gz),
                                                               extremes=ext, saved_at=self._ts())})
            self.rec_checked = 0.0
            self._log("record", f"{jid}: {len(ticks)} prices -> {len(merged)} 1-minute bars ({filled} from Angel's "
                                f"candles), {len(gz):,} bytes gzipped - saved to MongoDB; local file removed")
        except Exception as e:
            self.rec_failed[jid] = time.time()
            self._log("record", f"{jid}: recording not saved ({e!r}) - the local file stays; trying again in 5 min",
                      "ERROR")

    def extremes(self, job):
        """Max profit / max loss over the recorded window: saved with the
        recording, or from the local file while it runs (cached 15 s)."""
        rec = job.get("recording") or {}
        if rec.get("status") == "saved":
            return rec.get("extremes")
        if rec.get("status") != "recording" or self.recorder is None:
            return None
        cache = getattr(self, "_ext_cache", {})
        hit = cache.get(job["job_id"])
        if hit and time.time() - hit[0] < 15:
            return hit[1]
        ext = CH.extremes(job, self.recorder.all_bars(job["job_id"]), self.recorder.read(job["job_id"]))
        if ext:
            ext["basis"] = "recorded so far (the recording runs to " + rec.get("until", "?")[:16].replace("T", " ") + ")"
        cache[job["job_id"]] = (time.time(), ext)
        self._ext_cache = cache
        return ext

    def day_view(self, day):
        """History (the page's day picker): the trades entered on `day` and those
        whose next session was `day`, with their rows, and the messages read."""
        d = datetime.fromisoformat(day).date()
        jobs = []
        for j in self.store.recent_jobs(2000):
            td = j.get("trade_date")
            if not td:
                continue
            nxt = self._next_session(datetime.fromisoformat(td).date())
            if td == day or (nxt == d and j.get("status") not in ("rejected",)):
                jobs.append(dict(_no_channel(j), next_session=nxt.isoformat(),
                                 role="entered" if td == day else "next session"))
        rows = ST.by_day(jobs)
        for r in rows:
            j = next((x for x in jobs if x["job_id"] == r.get("job_id")), None)
            if j and (j.get("recording") or {}).get("status") == "recording":
                r["extremes"] = self.extremes(j) or r.get("extremes")
        phase = SP.phase(self.cfg, datetime.combine(d, dtime(12, 0), tzinfo=IST))
        return {"date": day, "phase": phase, "trading_day": SP.trading_day(self.cfg, d),
                "jobs": jobs, "rows": [r for r in rows if r.get("job_id")],
                "messages": [{k: v for k, v in m.items() if k != "channel"} for m in self.store.messages_on(day)],
                "no_signal": self.store.get_day(day), "gift": self._gift_day(day)}

    def _gift_day(self, day):
        """GIFT Nifty's sessions that started on `day` (btst/giftrec.py), without their minutes."""
        try:
            out = []
            for g in self.store.gift_sessions_on(day):
                g = {k: v for k, v in g.items() if k not in ("points", "last_minute", "gz")}
                out.append(g)
            return out
        except Exception as e:
            self._log("gift", f"GIFT Nifty sessions of {day} unreadable: {e!r}", "WARN")
            return []

    def _gift_series(self, job, bars):
        """GIFT Nifty a minute at a time over the trade's chart (the buy to the
        recording's end): each price with its change since its session's base
        (the session before's last price); the sessions; GIFT at the buy."""
        p = job.get("position") or {}
        a = p.get("entry_at") or (job.get("created_at"))
        rec = job.get("recording") or {}
        b = rec.get("until") or (job.get("result") or {}).get("closed_at") or self._ts()
        if not a:
            return None
        try:
            docs = self.store.gift_between(str(a)[:19], str(b)[:19] + "+05:30")
        except Exception as e:
            self._log("gift", f"GIFT Nifty for the chart unreadable: {e!r}", "WARN")
            return None
        a_ms = int(datetime.fromisoformat(str(a)).timestamp() * 1000)
        b_ms = int(datetime.fromisoformat(str(b)).timestamp() * 1000)
        pts, sessions, at_buy = [], [], None
        live = dict(self.gift_rec.live) if self.gift_rec is not None else {}
        for d in docs:
            d.pop("gz", None)
            base = d.get("base")
            if live.get("status") == "recording" and live.get("session_id") == d.get("session_id") and live.get("at"):
                t = int(datetime.fromisoformat(live["at"]).timestamp() * 1000)     # the price read seconds ago
                if not d.get("points") or t > d["points"][-1][0]:
                    d["points"] = list(d.get("points") or []) + [[t, live["last"]]]
            sessions.append({k: d.get(k) for k in ("session_id", "session", "start", "end", "base", "base_from",
                                                     "first", "high", "low", "last", "change", "expiry")})
            for t, px in d.get("points") or []:
                if t <= a_ms:
                    at_buy = px
                if a_ms - 60000 <= t <= b_ms and base:
                    pts.append({"t": t, "p": px, "chg": round(px - base, 2), "s": d.get("session")})
        pts.sort(key=lambda x: x["t"])
        if at_buy is None and pts:
            at_buy = pts[0]["p"]
        return {"points": pts, "sessions": sessions, "at_buy": at_buy}

    def chart(self, job_id):
        """The page's chart for a trade: from MongoDB once saved, from the local file while recording."""
        job = self.store.get_job(job_id)
        if not job:
            return {"error": f"no job {job_id}"}
        saved = self.store.get_ticks(job_id, raw=True) if (job.get("recording") or {}).get("status") == "saved" else None
        if saved:
            bars, source = saved.get("bars") or [], "mongo"
            ticks = REC.unzip(saved["gz"]) if saved.get("gz") else None
        elif self.recorder is not None:
            bars, source, ticks = self.recorder.all_bars(job_id), "recording", self.recorder.read(job_id)
        else:
            bars, source, ticks = [], "none", None
        out = CH.build(_no_channel(job), bars, ticks)
        out["source"] = source
        out["gift"] = self._gift_series(job, bars)
        base = float((job.get("position") or {}).get("entry_price") or 0)
        if base:                                # the top-up levels, against the first buy price
            l1, l2 = float(self.c("topup_first_loss_pct", 30.0)), float(self.c("topup_second_loss_pct", 50.0))
            out["levels"] = [{"label": f"-{l1:g}% top-up", "price": round(base * (1 - l1 / 100), 2)},
                             {"label": f"-{l2:g}% top-up", "price": round(base * (1 - l2 / 100), 2)}]
            out["entry_price"] = base
        return out

    # ── GIFT Nifty, information only (btst/gift.py) ────────────────────────
    def _gift_read(self, what, retry_sec=None, note="nothing depends on it", jid=None, kind=None, day=None):
        """A GIFT Nifty quote - the near-month contract on `day` (today)."""
        gap = float(self.c("gift_retry_sec", 300) if retry_sec is None else retry_sec)
        if time.time() - self.gift_failed_at < gap:
            return None
        try:
            q = self.gift_fetch(day or self.now().date())
        except Exception as e:
            self.gift_failed_at = time.time()
            self._log("gift", f"GIFT Nifty {what} not read ({e!r}) - trying again in {gap / 60:g} min; {note}",
                      "WARN")
            if jid and kind == "morning":       # counted, not saved: the record says how many tries failed
                n, _ = self.gift_fails.get(jid, (0, None))
                self.gift_fails[jid] = (n + 1, repr(e))
            return None
        self._gift_saved(jid, kind, q)
        return q

    def _gift_saved(self, jid, kind, q):
        """A GIFT Nifty price fetched for a trade, kept on its job once
        (gift_reads, owner 3 Nov 2026): close / base / night / morning. A
        failed try is not saved."""
        if not jid:
            return
        rec = dict({k: q.get(k) for k in ("price", "day_change", "prev_close", "expiry", "high", "low", "time")},
                   at=self._ts(), kind=kind)
        try:
            self.store.update_job(jid, push={"gift_reads": rec})
        except Exception as e:
            self._log("mongo", f"GIFT Nifty read for {jid} not saved: {e!r}", "ERROR")

    def _gift(self, job):
        """The entry day's close, and GIFT Nifty's first price after its
        evening session opens (gift_base_at, 16:35 - owner, 12 Nov 2026): the
        baseline for the target (_gift_base). gift_check_at (01:00) on the
        next session's date: its move since, for or against the trade - tried
        until the morning read (_gift_target) starts at 09:11."""
        if not self.c("gift_enabled", True):
            return
        now = self.now()
        jid, trade_day = job["job_id"], datetime.fromisoformat(job["trade_date"]).date()
        t = _secs(now)
        if self._gift_base(job, now, trade_day):
            return
        if now.date() == trade_day and t >= _hm(self.c("market_close", "15:45")) and not job.get("gift_close"):
            q = self._gift_read("at the close", jid=jid, kind="close")
            if q:
                self.store.update_job(jid, set_={"gift_close": dict(q, at=self._ts())})
                self._log("gift", f"GIFT Nifty at the close: {q['price']:,.1f} ({q['expiry']} future; day change "
                                  f"{q.get('day_change')}) - the baseline for the {self.c('gift_check_at', '01:00')} "
                                  f"check")
            return
        planned = self._next_session(trade_day)
        stop = (self.c("gift_target_at", "09:11") if self.c("gift_target_enabled", True)   # the morning read takes over
                else self.c("market_open", "09:15"))
        if (now.date() != planned or job.get("gift_check") or t < _hm(self.c("gift_check_at", "01:00"))
                or t >= _hm(stop)):
            return
        q = self._gift_read("check", jid=jid, kind="night")
        if not q:
            return
        base = (job.get("gift_base") or {}).get("price")
        measured = "since 16:35 on the entry day"
        if not base:
            base, measured = (job.get("gift_close") or {}).get("price"), "since the entry day's close"
        move = q["price"] - base if base else q.get("day_change")
        side = (job.get("signal") or {}).get("side", "")
        verdict = G.against(side, move)
        measured = measured if base else "on the day (NSE IX)"
        rec = dict(q, at=self._ts(), base=base, move=round(move, 2) if move is not None else None,
                   verdict=verdict, measured=measured)
        self.store.update_job(jid, set_={"gift_check": rec})
        self._say(f"GIFT Nifty {q['price']:,.1f}: {move:+.0f} points {measured} - "
                  + ({"against": f"AGAINST our {side}: a weak open for this trade is likely",
                      "with": f"with our {side}", "flat": "flat"}[verdict])
                  + "; the live rules act on the open's price (information only)",
                  jid, True, "gift", "WARN" if verdict == "against" else "INFO")

    def _gift_base(self, job, now, trade_day):
        """The entry day, gift_base_at (16:35) - gift_base_until (17:00): GIFT
        Nifty's first price traded once its evening session is open - the
        morning's move is measured from it (owner, 12 Nov 2026). The contract
        is the one the morning reads (the near month on the next session's
        date - a GIFT expiry that day is not compared across two contracts).
        Not read by then: none, the target stays. True while it is trying."""
        a, b = self.c("gift_base_at", "16:35"), self.c("gift_base_until", "17:00")
        if now.date() != trade_day or job.get("gift_base") or not _hm(a) <= _secs(now) < _hm(b):
            return False
        gap = float(self.c("gift_base_retry_sec", 30))
        if time.time() - self.gift_base_try_at < gap:
            return True
        self.gift_base_try_at = time.time()
        jid = job["job_id"]
        q = self._gift_read(f"at its {a} open", gap,
                            f"tried until {b} - the morning's move is measured from it",
                            day=self._next_session(trade_day))
        opened = datetime.combine(trade_day, dtime.fromisoformat(a), tzinfo=IST)
        if not q or (q.get("time") and datetime.fromisoformat(q["time"]) < opened):
            return True                         # not traded since the open yet: its last price is the day session's
        self._gift_saved(jid, "base", q)
        self.store.update_job(jid, set_={"gift_base": dict(q, at=self._ts())})
        self._log("gift", f"GIFT Nifty at its {a} open: {q['price']:,.1f} ({q['expiry']} future, traded "
                          f"{(q.get('time') or '?')[11:19]}) - tomorrow's {self.c('gift_target_at', '09:11')} move "
                          f"is measured from it")
        return True

    def _gift_target(self, job):
        """Owner, 3 Nov 2026: GIFT Nifty at gift_target_at (09:11) on the next
        session's date sets the target. Its move since its evening session
        opened on the entry day (_gift_base, 16:35 - owner, 12 Nov 2026; not
        read: the target stays), g points in the trade's favour (up for a CE,
        down for a PE): 0 to gift_target_small_points (50) - down to
        gift_target_small_mult (1.72) x the signal's price (owner, 16 Nov
        2026); against us, or over 50 and under gift_target_min_points (160),
        the target stays; from 160 it becomes min(gift_target_max_mult, m +
        (g - 100) / 100 - d) x the signal's price, m the trade's multiple (2),
        d gift_target_deduct (0.2; 0.1 at first - owner, 3 Nov 2026) - 190
        points: 2.7 x; the most 3.9 x from 310 points (3 x at first - owner,
        10 Nov 2026). Once a trade, never after a top-up. A failed read is
        tried again (gift_target_retry_sec, 20 s) until gift_target_until
        (09:15, the open - owner, 3 Nov 2026); not read by then, the target
        stays. True if it changed the job."""
        if not self.c("gift_enabled", True) or not self.c("gift_target_enabled", True):
            return False
        gt = job.get("gift_target") or {}
        if gt and (gt.get("action") not in GIFT_MOVES or gt.get("applied")):
            return False
        now, jid = self.now(), job["job_id"]
        t = _secs(now)
        if (now.date() != self._next_session(datetime.fromisoformat(job["trade_date"]).date())
                or t < _hm(self.c("gift_target_at", "09:11")) or job.get("status") not in ("open", "amo_entry")):
            return False
        if job.get("topups"):
            if not gt:
                return False
            self.store.update_job(jid, set_={"gift_target": dict(gt, action="dropped", dropped_at=self._ts())})
            self._say(f"the GIFT Nifty target {gt['target']:.2f} was not placed before the top-up - the top-up's "
                      f"target stands", jid, True, "gift", "WARN")
            return True
        if not gt:
            until = self.c("gift_target_until", "09:15")
            if t >= _hm(until):
                tries, err = self.gift_fails.get(jid, (0, None))
                self.store.update_job(jid, set_={"gift_target": {"at": self._ts(), "action": "unread",
                                                                 "tries": tries, "error": err}})
                self._say(f"GIFT Nifty not read by {until} - the target stays {float(job['target_price']):.2f}",
                          jid, True, "gift", "WARN")
                return True
            q = self._gift_read("for the target", self.c("gift_target_retry_sec", 20),
                                f"the target stays {float(job['target_price']):.2f} until it is read",
                                jid=jid, kind="morning")
            if not q:
                return False
            gt = self._gift_rule(job, q)
            self.store.update_job(jid, set_={"gift_target": gt})
            job["gift_target"] = gt
            side = (job.get("signal") or {}).get("side", "")
            pts = (f"{gt['favour']:+.0f} points {gt['measured']} for our {side}" if gt["favour"] is not None
                   else f"no move - {gt['measured']}")
            small = gt.get("rule") == "small"
            if gt["action"] not in GIFT_MOVES:
                self._say(f"GIFT Nifty {q['price']:,.1f}: {pts}"
                          + ("" if gt["favour"] is None
                             else f" - against us" if gt["favour"] < 0 and gt.get("mult") is None
                             else f" - over {gt['small_points']:g}, under {gt['min_points']:g}" if gt.get("mult") is None
                             else f" - {gt['mult']:g} x = {gt['target']:.2f} is not "
                                  + ("below" if small else "above") + " it")
                          + f", the target stays {gt['target_before']:.2f}", jid, True, "gift")
                return True
            self._say(f"GIFT Nifty {q['price']:,.1f}: {pts} "
                      + (f"(0 to {gt['small_points']:g})" if small else f"(>= {gt['min_points']:g})")
                      + f" - target {gt['mult_before']:g} x -> {gt['mult']:g} x the signal's "
                        f"{float(job['signal']['price']):g} = {gt['target']:.2f} (was {gt['target_before']:.2f}); the "
                        f"top-ups and trailing work from it", jid, True, "gift", "TRADE")
        if time.time() - self.gift_target_try_at < float(self.c("gift_target_modify_gap_sec", 10)):
            return False
        self.gift_target_try_at = time.time()
        return self._apply_gift_target(job, gt)

    def _gift_rule(self, job, q):
        """The decision for a GIFT Nifty quote `q` (see _gift_target)."""
        base = (job.get("gift_base") or {}).get("price")
        move = q["price"] - base if base else None
        side = (job.get("signal") or {}).get("side", "")
        favour = None if move is None else round(move if side == "CE" else -move, 2)
        lo = float(self.c("gift_target_min_points", 160.0))
        small = float(self.c("gift_target_small_points", 50.0))
        m0 = float(job.get("target_mult") or self.target_mult((job.get("signal") or {}).get("indices")))
        cur = float(job["target_price"])
        rec = dict(q, at=self._ts(), base=base, move=round(move, 2) if move is not None else None, favour=favour,
                   measured=f"since {self.c('gift_base_at', '16:35')} on the entry day" if base
                   else f"GIFT's {self.c('gift_base_at', '16:35')} price on the entry day was not read", min_points=lo,
                   small_points=small, mult_before=m0, target_before=cur, mult=None, target=cur, action="kept",
                   applied=False)
        if favour is not None and 0 <= favour <= small + 1e-9:     # a little our way: the target comes down
            mult = float(self.c("gift_target_small_mult", 1.72))
            target = tick_round(float(job["signal"]["price"]) * mult, job["contract"]["tick"], up=True)
            return dict(rec, rule="small", mult=mult, target=target,
                        action="lower" if target < cur - 1e-9 else "kept")
        if favour is None or favour < lo:
            return rec
        mult = round(min(float(self.c("gift_target_max_mult", 3.9)),
                         m0 + (favour - 100.0) / 100.0 - float(self.c("gift_target_deduct", 0.2))), 4)
        target = tick_round(float(job["signal"]["price"]) * mult, job["contract"]["tick"], up=True)
        return dict(rec, rule="raise", mult=mult, target=target, action="raise" if target > cur + 1e-9 else "kept")

    def _apply_gift_target(self, job, gt):
        """The new target in (raised, or lowered): the resting sell modified (the AMO before the
        open, live), or - none resting (paper before the open: yesterday's DAY
        target died) - the price the open places. True once it is in."""
        jid, price, cur = job["job_id"], float(gt["target"]), float(job["target_price"])
        why = f"GIFT Nifty {gt['favour']:+.0f} points {gt['measured']}: {gt['mult']:g} x the signal's price"
        st = self._target_state(job)
        if st and st["status"] == "complete":
            return False                        # filled at the old price: _manage closes it as a target hit
        if st is None or st["final"]:
            self.store.update_job(jid, set_={"target_price": price})
            self._history(jid, "gift_target", price=price, previous=cur, why=why)
            self._log("gift", f"target {cur:.2f} -> {price:.2f} ({why}) - placed at that price at the open", "TRADE")
        elif not self._move_target(job, price, "gift_target", why):
            return False                        # refused: tried again shortly
        self.store.update_job(jid, set_={"target_mult": gt["mult"],
                                         "gift_target": dict(gt, applied=True, applied_at=self._ts())})
        return True

    def _offhours_price(self, job):
        """The market shut, a trade open: its last traded price from Angel at
        once after a start and every offhours_price_sec (600 s) - the page
        shows the trade's P&L on it. No websocket (nothing trades)."""
        if time.time() - self.last_offhours_price < float(self.c("offhours_price_sec", 600)):
            return
        self.last_offhours_price = time.time()
        jid, c, p = job["job_id"], job["contract"], job["position"]
        rest = getattr(self.prices, "rest_quote", None) if self.prices is not None else None
        try:
            q = rest(c) if rest else None
            ltp = (q or {}).get("ltp") if rest else self.broker.ltp(c)
        except Exception as e:
            ltp = None
            self._log("manage", f"last price for {c['symbol']} unreadable: {e!r}", "WARN")
        if not ltp:
            self._log("manage", f"no last traded price for {c['symbol']} (market closed) - the page keeps "
                                f"{job.get('last_ltp')}", "WARN")
            return
        ltp = float(ltp)
        upd = {"last_ltp": ltp, "last_ltp_at": self._ts(), "last_ltp_source": "last traded price (market closed)",
               "ltp_high": max(float(job.get("ltp_high") or ltp), ltp),
               "ltp_low": min(float(job.get("ltp_low") or ltp), ltp)}
        self.store.update_job(jid, set_=upd)
        job.update(upd)
        pct = 100.0 * (ltp - p["avg_price"]) / p["avg_price"]
        self._log("manage", f"{c['symbol']} last traded {ltp:.2f} (market closed): {pct:+.2f}%, "
                            f"Rs {(ltp - p['avg_price']) * p['qty']:+,.0f} on {p['qty']} @ {p['avg_price']:.2f}")

    def _exit_market(self, job, reason):
        ef = job.get("exit_fail") or {}
        if (ef.get("status") == "rejected"     # refused by Angel (funds, RMS): again only after exit_reject_retry_sec
                and time.time() - float(ef.get("clock") or 0) < float(self.c("exit_reject_retry_sec", 30))):
            return
        job = self._limit_topup_stop(job, reason)[0]   # never a buy left resting; what it bought is sold too
        jid, c = job["job_id"], job["contract"]
        q = int(job["position"]["qty"])
        to = job.get("target_order")
        if to and to.get("ok"):
            self._log("exit", f"cancelling target order {to.get('order_id')}")
            st = self.broker.cancel(to)
            self._log("exit", f"target order after the cancel: {st}")
            self.store.add_order(jid, {"kind": "target_cancel", "at": self._ts(), "order_id": to.get("order_id"),
                                       "state": st})
            if st and st["status"] == "complete":
                self._log("exit", "the target filled before the cancel - closing as a target hit", "TRADE")
                self._close(job, "target", st["avg"] or job["target_price"], None)
                return
            if st and st.get("filled"):
                self._log("exit", f"{st['filled']} of the target filled before the cancel", "TRADE")
                q -= int(st["filled"])
        sold = job.get("exit_sold") or {}           # an earlier exit that sold part: only the rest now
        q -= int(sold.get("qty") or 0)
        held = self.broker.net_qty(c)
        self._log("exit", f"the broker holds {held} of {c['symbol']}, the job {q}")
        if held is not None and held < q:
            self._say(f"the account holds {held} of {c['symbol']}, the job {q} - selling {max(0, held)}",
                      jid, True, "exit", "WARN")
            q = max(0, held)
        if q <= 0:
            self._close(job, f"{reason} (nothing left at the broker)", float(sold["value"]) / int(sold["qty"])
                        if sold else job.get("last_ltp") or 0.0, None)
            return
        self._log("order", f"SELL {c['symbol']} x{q} at market ({reason})", "TRADE")
        sell = self.broker.sell_market(c, q)
        sell.update(kind="exit", at=self._ts(), reason=reason)
        self.store.add_order(jid, sell)
        if not sell.get("ok"):
            n = int(ef.get("n") or 0) + 1
            rej = sell.get("status") == "rejected"
            self.store.update_job(jid, set_={"exit_fail": {"n": n, "at": self._ts(), "clock": time.time(),
                                                           "status": sell.get("status"), "error": sell.get("error")}})
            again = (f"tried again every {float(self.c('exit_reject_retry_sec', 30)):g} s" if rej
                     else "retrying")
            if n == 1:
                self._say(f"EXIT SELL {c['symbol']} x{q} not filled ({sell.get('error')}) - {again}; "
                          f"check the Angel app", jid, True, "order", "ERROR")
            else:
                self._log("order", f"EXIT SELL {c['symbol']} x{q} not filled, try {n} ({sell.get('error')}) - {again}",
                          "ERROR" if n % 10 == 0 else "WARN")
            return
        self._log("order", f"SELL filled {sell['filled']} @ {sell['avg_price']:.2f} (order {sell.get('order_id')})",
                  "TRADE")
        self._history(jid, "exit", price=float(sell["avg_price"]), qty=int(sell["filled"]),
                      order_id=sell.get("order_id"), why=reason)
        f, px = int(sell["filled"]), float(sell["avg_price"])
        if sold:                                    # the average over every exit sell
            px = (float(sold["value"]) + px * f) / (int(sold["qty"]) + f)
        if f < q:
            n = int(sold.get("qty") or 0) + f
            self.store.update_job(jid, set_={"exit_sold": {"qty": n, "value": round(px * n, 4)}})
            self._say(f"EXIT SELL {c['symbol']}: {f} of {q} sold @ {float(sell['avg_price']):.2f} - the other "
                      f"{q - f} on the next pass", jid, True, "order", "WARN")
            return
        self._close(job, reason, px, sell)

    # ── the entry-day flip (owner, 23 Dec 2026) ─────────────────────────────
    def _flip_cutoff(self):
        """The last second a switch is started: flip_stop_before_close_sec (60) before market_close (15:45)."""
        return _hm(self.c("market_close", "15:45")) - float(self.c("flip_stop_before_close_sec", 60))

    def _entry_day_flip(self, job, ltp):
        """Day D, the BTST more than flip_loss_pct (6%) below the signal's price (the
        average buy if the signal has none - owner, 28 Dec 2026): sold at
        market and the other side bought - see the module's note. Every check
        before the sell; anything missing: kept, looked at again every
        flip_retry_sec (10). Past the cut-off: nothing done, kept (said once).
        A flip never flips again. True if it acted this pass."""
        if not self.c("flip_enabled", True) or job.get("flip_of") or job.get("status") != "open":
            return False
        jid = job["job_id"]
        fl = dict(job.get("flip") or {})
        if fl.get("action") in ("kept", "flipped", "failed", "no_switch"):
            return False
        if fl.get("action") == "selling":       # the sell went in on an earlier pass and is not done yet
            return self._flip_go(job, fl)
        if not ltp:
            return False
        avg = float(job["position"]["avg_price"])
        sigpx = float((job.get("signal") or {}).get("price") or 0)
        ref = sigpx if sigpx > 0 else avg       # from the signal's price, not the fill (owner, 28 Dec 2026)
        loss = 100.0 * (ref - float(ltp)) / ref
        lim = float(self.c("flip_loss_pct", 6.0))
        vs = f"{float(ltp):.2f} vs the signal's {ref:g}, bought {avg:.2f}" if sigpx > 0 else \
            f"{float(ltp):.2f} vs the buy {avg:.2f} - the signal had no price"
        if loss <= lim + 1e-9:
            return False
        cut = self._flip_cutoff()
        if _secs(self.now()) >= cut:
            self.store.update_job(jid, set_={"flip": dict(fl, action="kept", at=self._ts(), ltp=float(ltp),
                                                         loss_pct=round(loss, 2), ref=ref, why="too late")})
            self._say(f"down {loss:.1f}% ({vs}) - past {_clock(cut)}, too late to "
                      f"switch sides before the {self.c('market_close', '15:45')} close: the BTST is kept, the usual "
                      f"rules go on", jid, True, "flip", "WARN")
            return False
        if fl.get("tried_at") and time.time() - float(fl.get("tried_clock") or 0) < float(self.c("flip_retry_sec", 10)):
            return False
        plan, why = self._flip_plan(job, float(ltp))
        if plan is None:
            new = dict(fl, action="waiting", why=why, tried_at=self._ts(), tried_clock=time.time(),
                       loss_pct=round(loss, 2), ref=ref, ltp=float(ltp))
            self.store.update_job(jid, set_={"flip": new})
            if why != fl.get("why"):
                self._say(f"down {loss:.1f}% ({vs}) - not switched: {why}. The BTST "
                          f"is kept; looked at again every {float(self.c('flip_retry_sec', 10)):g} s until "
                          f"{_clock(cut)}", jid, True, "flip", "WARN")
            return False
        nc = plan["contract"]
        fl = dict(fl, **plan, action="selling", at=self._ts(), ltp=float(ltp), avg=avg, ref=ref,
                  ref_how="signal" if sigpx > 0 else "buy", loss_pct=round(loss, 2), why=None)
        self.store.update_job(jid, set_={"flip": fl})
        self._say(f"down {loss:.1f}% ({vs}; more than {lim:g}%) the day it was bought - "
                  f"switching sides: {job['contract']['symbol']} sold at market, then {nc['symbol']} x{plan['qty']} "
                  f"(~{plan['quote']:.2f}; index {plan['spot']:,.2f}, as far on the other side) bought, target "
                  f"{self.target_mult(nc['index']):g} x its price, no top-up", jid, True, "flip", "TRADE")
        return self._flip_go(self.store.get_job(jid) or job, fl)

    def _index_spot(self, c):
        """(the index now, how) - its own quote; else from the option's strike by put-call parity
        (strike + CE - PE of that expiry). (None, why) if neither."""
        ex_tok = INDEX_SPOT.get(str(c["index"]).upper())
        if self.quotes_fn is None:
            return None, "no quote source"
        if ex_tok:
            q = self.quotes_fn([{"exchange": ex_tok[0], "token": ex_tok[1], "symbol": c["index"]}]) or {}
            v = q.get(ex_tok[1]) or q.get(str(ex_tok[1]))
            if v and float(v) > 0:
                return float(v), "the index"
        other = [x for x in H.chain(self.master_fn(), c["index"], H.other_side(c["side"]), c["expiry_date"])
                 if abs(float(x["strike"]) - float(c["strike"])) < 1e-6]
        if other:
            q = {str(k): v for k, v in (self.quotes_fn([other[0], c]) or {}).items()}
            mine, theirs = q.get(str(c["token"])), q.get(str(other[0]["token"]))
            if mine and theirs:
                ce, pe = (mine, theirs) if c["side"] == "CE" else (theirs, mine)
                return float(c["strike"]) + float(ce) - float(pe), "put-call parity"
        return None, f"no {c['index']} price"

    def _flip_plan(self, job, ltp):
        """(plan, None) or (None, why): the other side's strike as far from the index, its price, the lots
        (the BTST's amount) and the funds - all settled before anything is sold."""
        c, pos = job["contract"], job["position"]
        side = H.other_side(c["side"])
        try:
            spot, how = self._index_spot(c)
            if spot is None:
                return None, how
            cands = H.chain(self.master_fn(), c["index"], side, c["expiry_date"])
            if not cands:
                return None, f"no {c['index']} {side} expiring {c['expiry_date']} in the scrip master"
            want = 2 * spot - float(c["strike"])
            nc = min(cands, key=lambda x: (abs(float(x["strike"]) - want), float(x["strike"])))
            nc = {k: v for k, v in nc.items() if k != "role"}      # a trade of its own, not a hedge
            q = {str(k): v for k, v in (self.quotes_fn([nc]) or {}).items()}
            px = q.get(str(nc["token"]))
            if not px or float(px) <= 0:
                return None, f"no price for {nc['symbol']}"
            px = float(px)
            lots, sizing = self._size(nc, px)
            if not lots:
                return None, f"{nc['symbol']} @ {px:g}: {sizing}"
            qty = lots * int(nc["lot_size"])
            need = px * qty * 1.05
            held = int(pos["qty"]) - int((job.get("exit_sold") or {}).get("qty") or 0)
            funds = self.broker.funds()
            if funds is not None and funds + held * ltp < need:
                return None, (f"{nc['symbol']} x{qty} needs about Rs {need:,.0f}; the account has Rs {funds:,.0f} "
                              f"+ about Rs {held * ltp:,.0f} from the BTST's sale")
        except Exception as e:
            self._log("flip", f"{job['job_id']}: {e!r}\n{traceback.format_exc()}", "ERROR")
            return None, f"error while choosing the strike: {e!r}"
        return {"contract": nc, "quote": px, "lots": lots, "qty": qty, "sizing": sizing, "spot": round(spot, 2),
                "spot_how": how, "mirror": round(want, 2), "from_strike": float(c["strike"]),
                "from_side": c["side"]}, None

    def _flip_go(self, job, fl):
        """The BTST sold (tried again every pass until the cut-off), then the other side bought."""
        jid = job["job_id"]
        if job.get("status") == "open":
            if _secs(self.now()) >= self._flip_cutoff():
                part = int((job.get("exit_sold") or {}).get("qty") or 0)
                self.store.update_job(jid, set_={"flip": dict(fl, action="kept", why="the sell not done by the cut-off")})
                self._say(f"the sell for the switch did not go through by {_clock(self._flip_cutoff())} - the BTST is "
                          f"kept, the usual rules go on"
                          + (f". {part} of it WAS sold: check the Angel app" if part else ""),
                          jid, True, "flip", "ERROR" if part else "WARN")
                return False
            self._exit_market(job, "flip_loss")
            job = self.store.get_job(jid) or job
            if job.get("status") == "open":
                return True                     # not (all) sold: the next pass tries again
        reason = (job.get("result") or {}).get("exit_reason")
        if reason != "flip_loss":               # the target filled at the cancel, nothing held, ...
            self.store.update_job(jid, set_={"flip": dict(fl, action="no_switch", why=f"closed {reason}")})
            self._say(f"the BTST closed ({reason}) - nothing to switch, the other side not bought", jid, True,
                      "flip", "WARN")
            return True
        self._flip_enter(job, fl)
        return True

    def _flip_enter(self, old, fl):
        """The other side bought at market: a job of its own (flip_of), the target target_mult x its buy
        price, no top-up and no hedge (_session_start, _topup_rules, _hedge_due); the BTST's hedge sold
        (_hedge_manage, the same pass)."""
        now, oid = self.now(), old["job_id"]
        nc = fl["contract"]
        today = now.date()
        sig = {"indices": nc["index"], "strike_price": float(nc["strike"]), "side": nc["side"],
               "price": fl["quote"], "parsed_by": "flip", "flip_of": oid}
        job = {"job_id": self.store.new_job_id(), "status": "entering", "mode": self.broker.mode,
               "trade_date": old["trade_date"], "created_at": now.isoformat(timespec="seconds"),
               "message": old.get("message"), "signal": sig, "orders": [], "events": [],
               "flip_of": oid, "no_topup": True, "contract": nc, "ltp_at_signal": fl["quote"],
               "days_to_expiry": days_left(nc, today), "lots": fl["lots"], "sizing": fl["sizing"]}
        jid = self.store.insert_job(job)
        self.store.update_job(oid, set_={"flip": dict(fl, action="buying", to=jid)})
        qty = int(fl["qty"])
        self._log("order", f"BUY {nc['symbol']} x{qty} at market (the flip of {oid})", "TRADE")
        buy = self.broker.buy_market(nc, qty)
        buy.update(kind="buy", at=self._ts())
        self.store.add_order(jid, buy)
        if not buy.get("ok"):
            self.store.update_job(jid, set_={"status": "failed", "reject_reason": buy.get("error")})
            self.store.update_job(oid, set_={"flip": dict(fl, action="failed", to=jid, why=buy.get("error"))})
            self._say(f"the switch: BTST sold, but BUY {nc['symbol']} x{qty} not filled ({buy.get('error')}) - "
                      f"no trade open now", jid, True, "flip", "ERROR")
            return
        q, px = int(buy["filled"]), float(buy["avg_price"])
        mult = self.target_mult(nc["index"])
        target = tick_round(px * mult, nc["tick"], up=True)
        pos = {"qty": q, "avg_price": round(px, 2), "invested": round(px * q, 2),
               "entry_price": round(px, 2), "entry_qty": q, "entry_at": self._ts()}
        self.store.update_job(jid, set_={"status": "open", "position": pos, "target_price": target,
                                         "target_mult": mult, "ltp_high": px, "ltp_low": px,
                                         "signal": dict(sig, price=round(px, 2))})
        self.store.update_job(oid, set_={"flip": dict(fl, action="flipped", to=jid, bought=round(px, 2), qty=q)})
        self._start_recording(jid, nc, pos["entry_at"], today)
        oh = (self.store.get_job(oid) or old).get("hedge") or {}
        hs = (f"; the BTST's hedge {oh['contract']['symbol']} sold at market - it is on this side now"
              if oh.get("status") == "open" and oh.get("contract") else "")
        self._say(f"FLIP BOUGHT {nc['symbol']} x{q} @ {px:.2f} (Rs {px * q:,.0f}) - the other side of {oid} "
                  f"({old['contract']['symbol']}, down {fl['loss_pct']:.1f}% from "
                  f"{'the buy' if fl.get('ref_how') == 'buy' else 'the signal'}); target {target:.2f} = {mult:g} x "
                  f"its price; no top-up, no hedge of its own{hs}; the usual exit rules", jid, True, "flip", "TRADE")
        self._place_target(self.store.get_job(jid), target, "target")

    # ── the AMO entry, a sale outside the desk, an expired option (owner, 29 Dec 2026) ──
    def amo_entry(self, sig, res, m, price=None, market=False):
        """A signal entered by an AMO LIMIT BUY at its price for the next open (owner,
        29 Dec 2026: the 15:44 SENSEX call the desk could not take). Placed after the
        close of the signal's day; the job is that day's BTST, status amo_entry until
        the buy fills - then open, with every usual rule: the target target_mult x
        the signal's price (the 09:11 GIFT rule sets it before the open, measured
        from GIFT's 16:35 open that evening), the open's decision and the top-ups
        from the fill, the GIFT turn, out at exit_at; no hedge, no entry-day flip.
        Not filled by exit_at, or a new signal first: cancelled (a part filled is the
        trade). The job id, or None (said why).

        market=True (owner, 30 Dec 2026: "kal market khulte hi agar GIFT signal ki
        direction mein hai to market price par trade le lena, baaki rules same"): no
        order tonight; at the next open (_open_entry) GIFT Nifty is read - its move
        since its 16:35 evening open on the signal's day (else since the close) more
        than open_entry_min_points (0) the signal's way (up for a CE, down for a PE):
        bought at market at once, sized on the price then; else no trade."""
        now = self.now()
        today = now.date()
        what = f"{sig['indices']} {sig['strike_price']:g} {sig['side']} @ {sig['price']:g}"
        px = float(price if price is not None else sig["price"])
        done = self.store.job_for_trade_date(today.isoformat())
        why = ("only after the close of a trading day" if not (SP.trading_day(self.cfg, today)
                                                                and _secs(now) >= _hm(self.c("market_close", "15:45")))
               else f"today's BTST is already {done['job_id']} ({done.get('status')})" if done
               else "a trade is still open" if self.store.open_job()
               else "an AMO entry is already waiting" if self.store.amo_entry_job() else None)
        if why:
            self._say(f"AMO entry {what} not placed - {why}", area="entry", level="WARN")
            return None
        c = find_option(self.master_fn(), sig["indices"], sig["strike_price"], sig["side"], today)
        if c is None:
            self._say(f"AMO entry {what}: no such contract after today - not placed", area="entry", level="WARN")
            return None
        nxt = self._next_session(today)
        lots, sizing = self._size(c, px)
        if not lots:
            self._say(f"AMO entry {what}: {sizing} - not placed", area="entry", level="WARN")
            return None
        qty = lots * int(c["lot_size"])
        need = px * qty * 1.05
        funds = self.broker.funds()
        if funds is not None and funds < need:
            self._say(f"AMO entry {what}: {c['symbol']} x{qty} needs about Rs {need:,.0f}, the account has "
                      f"Rs {funds:,.0f} - not placed", area="entry", level="WARN")
            return None
        mult = self.target_mult(sig["indices"])
        target = tick_round(float(sig["price"]) * mult, c["tick"], up=True)
        posted = self._ist(m["date"])
        if market:
            return self._open_entry_job(sig, res, m, c, nxt, lots, sizing, qty, target, mult, posted, what)
        job = {"job_id": self.store.new_job_id(), "status": "amo_entry", "mode": self.broker.mode,
               "trade_date": today.isoformat(), "created_at": now.isoformat(timespec="seconds"),
               "message": {"channel": self.channel, "msg_id": m["id"], "date": posted.isoformat(timespec="seconds"),
                           "text": m["text"]},
               "signal": dict(sig, parsed_by=res.get("parsed_by")), "orders": [], "events": [], "contract": c,
               "days_to_expiry": days_left(c, today), "lots": lots, "sizing": sizing, "target_price": target,
               "target_mult": mult, "ltp_at_signal": sig["price"],
               "amo_entry": {"price": px, "qty": qty, "for_day": nxt.isoformat(), "at": self._ts(),
                             "until": self.c("exit_at", "15:30")}}
        base = self._amo_gift_base(today, nxt)
        if base:
            job["gift_base"] = base
        jid = self.store.insert_job(job)
        self._log("order", f"AMO BUY {c['symbol']} x{qty} LIMIT {px:.2f} for the {nxt} open ({self.broker.mode})",
                  "TRADE")
        o = (self.broker.place_amo_buy(c, qty, px, day=nxt))
        o.update(kind="amo_buy", at=self._ts(), price=px)
        self.store.add_order(jid, o)
        if not o.get("ok"):
            self.store.update_job(jid, set_={"status": "failed", "reject_reason": f"AMO buy refused: {o.get('error')}"})
            self._say(f"AMO BUY {c['symbol']} x{qty} @ {px:.2f} refused ({o.get('error')}) - not entered", jid, True,
                      "entry", "ERROR")
            return None
        self.store.update_job(jid, set_={"amo_entry": dict(job["amo_entry"], order=o)})
        self._say(f"AMO BUY placed: {c['symbol']} x{qty} ({lots} lot(s)) LIMIT {px:.2f} for the {nxt} open - the "
                  f"signal {what} of {posted:%d %b %H:%M:%S}. Filled: target {target:.2f} = {mult:g} x the signal's "
                  f"price (the 09:11 GIFT rule first"
                  + (f", from GIFT's {base['price']:,.1f} at {str(base.get('time') or '')[11:16]}" if base else
                     " - GIFT's 16:35 open not known: the target stays")
                  + f"), then the usual rules; not filled by {self.c('exit_at', '15:30')}: cancelled", jid, True,
                  "entry", "TRADE")
        return jid

    def _open_entry_job(self, sig, res, m, c, nxt, lots, sizing, qty, target, mult, posted, what):
        """amo_entry(market=True): the job, no order - bought at the open by _open_entry."""
        now = self.now()
        until = self.c("open_entry_until", "09:20")
        pts = float(self.c("open_entry_min_points", 0))
        job = {"job_id": self.store.new_job_id(), "status": "amo_entry", "mode": self.broker.mode,
               "trade_date": now.date().isoformat(), "created_at": now.isoformat(timespec="seconds"),
               "message": {"channel": self.channel, "msg_id": m["id"], "date": posted.isoformat(timespec="seconds"),
                           "text": m["text"]},
               "signal": dict(sig, parsed_by=res.get("parsed_by")), "orders": [], "events": [], "contract": c,
               "days_to_expiry": days_left(c, now.date()), "lots": lots, "sizing": sizing, "target_price": target,
               "target_mult": mult, "ltp_at_signal": sig["price"],
               "amo_entry": {"how": "market_if_gift", "price": float(sig["price"]), "qty": qty, "for_day": nxt.isoformat(),
                             "at": self._ts(), "until": until, "min_points": pts}}
        base = self._amo_gift_base(now.date(), nxt)
        if base:
            job["gift_base"] = base
        jid = self.store.insert_job(job)
        way = "up" if sig["side"] == "CE" else "down"
        self._say(f"OPEN ENTRY set: {c['symbol']} - the signal {what} of {posted:%d %b %H:%M:%S}. At the {nxt} open "
                  f"(09:15): GIFT Nifty {way} more than {pts:g} points since its "
                  + (f"{base['price']:,.1f} at {str(base.get('time') or '')[11:16]}" if base else
                     f"{self.c('gift_base_at', '16:35')} open this evening")
                  + f" - BUY at market at once (about {lots} lot(s) = {qty} at the signal's price; sized on the price "
                    f"then), target {target:.2f} = {mult:g} x the signal's price (the 09:11 GIFT rule first), then the "
                    f"usual rules; GIFT not {way}: no trade. No order tonight.", jid, True, "entry", "TRADE")
        return jid

    def _open_entry(self, job):
        """amo_entry(market=True) at the open: GIFT Nifty the signal's way - bought
        at market; not - no trade. A buy refused is tried again every
        order_poll_sec until open_entry_until (09:20)."""
        jid, c, a = job["job_id"], job["contract"], dict(job.get("amo_entry") or {})
        side = (job.get("signal") or {}).get("side", "")
        now = self.now()
        g = a.get("gift_open")
        if not g:
            base = (job.get("gift_base") or {}).get("price")
            measured = f"since {self.c('gift_base_at', '16:35')} on the signal's day"
            if not base:
                base, measured = (job.get("gift_close") or {}).get("price"), "since the signal day's close"
            q = self._gift_read("at the open, for the open entry", 5, "the 09:11 read is used", jid=jid, kind="open")
            src = "at the open"
            if not q:
                gt = job.get("gift_target") or {}
                q, src = ({"price": gt["price"], "time": gt.get("time")} if gt.get("price") else None), "the 09:11 read"
            if not base or not q:
                self._amo_entry_none(job, "GIFT Nifty " + ("not read at the open" if base else
                                                           "has no base (its 16:35 open / the close not read)")
                                     + " - its direction unknown, not bought")
                return
            move = float(q["price"]) - float(base)
            favour = round(move if side == "CE" else -move, 2)
            ok = favour > float(a.get("min_points") or 0)
            g = {"price": q["price"], "time": q.get("time"), "base": base, "move": round(move, 2), "favour": favour,
                 "measured": measured, "src": src, "with": ok, "at": self._ts()}
            a["gift_open"] = g
            self.store.update_job(jid, set_={"amo_entry": a})
            job["amo_entry"] = a
            if not ok:
                self._amo_entry_none(job, f"GIFT Nifty {float(q['price']):,.1f} ({src}): {favour:+.0f} points {measured} "
                                          f"for our {side} - not the signal's way, not bought")
                return
            self._say(f"GIFT Nifty {float(q['price']):,.1f} ({src}): {favour:+.0f} points {measured} for our {side} - "
                      f"the signal's way: buying {c['symbol']} at market", jid, True, "entry", "TRADE")
        if _secs(now) >= _hm(a.get("until") or self.c("open_entry_until", "09:20")):
            self._amo_entry_none(job, f"the market buy not done by {a.get('until')} ({a.get('last_error')})")
            return
        if (self.broker.mode != "paper" and a.get("tried_at")
                and time.time() - float(a.get("tried_clock") or 0) < float(self.c("order_poll_sec", 3))):
            return
        ltp = self.broker.ltp(c)
        if not ltp:
            self._log("entry", f"open entry {jid}: no price for {c['symbol']} yet - tried again", "WARN")
            return
        lots, sizing = self._size(c, ltp)
        if not lots:
            self._amo_entry_none(job, f"{sizing} at the open's {ltp:g}")
            return
        qty = lots * int(c["lot_size"])
        need, funds = ltp * qty * 1.05, self.broker.funds()
        if funds is not None and funds < need:
            self._amo_entry_none(job, f"{c['symbol']} x{qty} needs about Rs {need:,.0f}, the account has Rs {funds:,.0f}")
            return
        self._log("order", f"BUY {c['symbol']} x{qty} at market at the open ({self.broker.mode}) - {sizing}", "TRADE")
        buy = self.broker.buy_market(c, qty)
        buy.update(kind="open_buy", at=self._ts())
        self.store.add_order(jid, buy)
        if buy.get("ok") and int(buy.get("filled") or 0) > 0:
            self.store.update_job(jid, set_={"lots": int(buy["filled"]) // int(c["lot_size"]) or lots, "sizing": sizing})
            job["amo_entry"] = dict(a, qty=qty)
            self._amo_entry_filled(job, int(buy["filled"]), float(buy["avg_price"]), {"status": "complete", "order": buy})
            return
        a.update(tried_at=self._ts(), tried_clock=time.time(), tries=int(a.get("tries") or 0) + 1,
                 last_error=buy.get("error") or buy.get("status"))
        self.store.update_job(jid, set_={"amo_entry": a})
        self._say(f"BUY {c['symbol']} x{qty} at market not filled ({a['last_error']}) - tried again until {a['until']}",
                  jid, a["tries"] == 1, "order", "ERROR")

    def _amo_gift_base(self, today, nxt):
        """GIFT Nifty's first price of its evening session today (the recorder's), as
        _gift_base would have read it at 16:35 - only on the contract the morning
        read uses."""
        try:
            evening = [d for d in self.store.gift_sessions_on(today.isoformat()) if d.get("session") == 2]
            q = self._gift_read("for the AMO entry", 0, "the target stays without it", day=nxt) if evening else None
        except Exception as e:
            self._log("gift", f"the AMO entry's GIFT base not read: {e!r}", "WARN")
            return None
        if not evening or not q or not evening[-1].get("first"):
            return None
        d = evening[-1]
        if str(d.get("expiry") or "") != str(q.get("expiry") or ""):
            self._log("gift", f"GIFT's evening session is on {d.get('expiry')}, the morning reads {q.get('expiry')} - "
                              f"no base: the target stays", "WARN")
            return None
        return {"price": float(d["first"]), "time": d.get("first_at"), "expiry": d.get("expiry"), "at": self._ts(),
                "from": f"the GIFT recorder's session {d.get('session_id')}: its first price"}

    def _amo_entry_pass(self, job):
        """The AMO entry, every pass: before the open the GIFT reads of any BTST;
        the market open, its buy watched - filled: the trade; not by exit_at:
        cancelled."""
        now = self.now()
        if not self._market_open(now):
            self._gift(job)
            self._gift_target(job)
            return
        a = job.get("amo_entry") or {}
        if now.date().isoformat() < str(a.get("for_day") or ""):
            return
        if a.get("how") == "market_if_gift":
            self._open_entry(job)
            return
        if (self.broker.mode != "paper"
                and time.time() - self.last_order_check < float(self.c("order_poll_sec", 3))):
            return
        self.last_order_check = time.time()
        st = self.broker.order_state(a.get("order") or {})
        if st and (st["status"] == "complete" or (st["final"] and st.get("filled"))):
            self._amo_entry_filled(job, int(st["filled"] or a["qty"]), float(st["avg"] or a["price"]), st)
            return
        if st and st["final"]:
            self._amo_entry_none(job, f"the AMO buy was {st['status']}" + (f" ({st['text']})" if st.get("text") else ""))
            return
        if st and st["status"] != a.get("last_status"):
            self.store.update_job(job["job_id"], set_={"amo_entry": dict(a, last_status=st["status"])})
            self._log("entry", f"AMO buy {(a.get('order') or {}).get('order_id')} of {job['job_id']} is "
                               f"{st['status']}" + (f" ({st['filled']} filled)" if st.get("filled") else ""))
        if _secs(now) >= _hm(self.c("exit_at", "15:30")):
            self._amo_entry_stop(job, f"{self.c('exit_at', '15:30')} reached")

    def _amo_entry_stop(self, job, why):
        """The AMO buy cancelled: True once settled - nothing filled (the job not
        filled) or a part (that part is the trade); False if the cancel is not
        confirmed (tried again next pass)."""
        a = job.get("amo_entry") or {}
        if a.get("how") == "market_if_gift":        # no order at Angel
            self._amo_entry_none(job, f"{why} - not bought")
            return True
        st = self.broker.cancel(a.get("order") or {})
        self.store.add_order(job["job_id"], {"kind": "amo_buy_cancel", "at": self._ts(), "why": why, "state": st})
        if st and (st["status"] == "complete" or (st["final"] and st.get("filled"))):
            self._amo_entry_filled(job, int(st["filled"] or a["qty"]), float(st["avg"] or a["price"]), st)
            return True
        if st and st["final"]:
            self._amo_entry_none(job, f"{why} - the AMO buy cancelled, nothing filled")
            return True
        if not a.get("cancel_said"):
            self.store.update_job(job["job_id"], set_={"amo_entry": dict(a, cancel_said=self._ts())})
            self._say(f"the AMO buy {(a.get('order') or {}).get('order_id')} ({why}) did not confirm cancelled "
                      f"({(st or {}).get('status')}) - tried again; check the Angel app", job["job_id"], True,
                      "entry", "ERROR")
        return False

    def _amo_entry_none(self, job, why):
        a = job.get("amo_entry") or {}
        self.store.update_job(job["job_id"], set_={"status": "not_filled", "reject_reason": why})
        self._say((f"OPEN ENTRY {job['contract']['symbol']} not bought" if a.get("how") == "market_if_gift" else
                   f"AMO BUY {job['contract']['symbol']} @ {a.get('price')} not filled") + f" - {why}; no trade",
                  job["job_id"], True, "entry", "WARN")

    def _amo_entry_filled(self, job, q, px, st):
        """Filled: an open BTST of its signal's day from here - the open's decision
        (the target in, top-ups armed) on the next pass, then the usual rules."""
        jid, c = job["job_id"], job["contract"]
        now = self.now()
        pos = {"qty": q, "avg_price": round(px, 2), "invested": round(px * q, 2), "entry_price": round(px, 2),
               "entry_qty": q, "entry_at": self._ts()}
        a = dict(job.get("amo_entry") or {}, filled=q, avg=round(px, 2), filled_at=self._ts(), state=st)
        self.store.update_job(jid, set_={"status": "open", "position": pos, "ltp_high": px, "ltp_low": px,
                                         "amo_entry": a})
        self._start_recording(jid, c, pos["entry_at"], datetime.fromisoformat(job["trade_date"]).date())
        part = q < int(a.get("qty") or q) and a.get("how") != "market_if_gift"
        self._say(("BOUGHT AT THE OPEN" if a.get("how") == "market_if_gift" else "AMO BUY FILLED")
                  + f" {c['symbol']} x{q}" + (f" of {a.get('qty')}" if part else "")
                  + f" @ {px:.2f} (Rs {px * q:,.0f}; signal {float(job['signal']['price']):g}) - target "
                    f"{float(job['target_price']):.2f}; the usual rules from now"
                  + (f", out at once ({self.c('exit_at', '15:30')} passed)"
                     if _secs(now) >= _hm(self.c("exit_at", "15:30")) else ""), jid, True, "entry", "TRADE")

    def close_outside(self, jid, price, at=None, why="sold outside the desk"):
        """An open BTST sold outside the desk (the Angel app): closed in the books at
        that price, no order sent; a signal it was being sold for is not entered
        later from it. True if closed."""
        job = self.store.get_job(jid)
        if not job or job.get("status") != "open":
            return False
        q = int(job["position"]["qty"]) - int((job.get("exit_sold") or {}).get("qty") or 0)
        to = job.get("target_order") or {}
        if to:
            self.store.update_job(jid, set_={"target_order": dict(to, final=True, status=to.get("status") or "cancelled")})
        self.store.add_order(jid, {"kind": "outside_sell", "side": "SELL", "filled": q, "avg_price": float(price),
                                   "ok": True, "status": "complete", "at": at or self._ts(), "why": why})
        req = job.get("exit_requested") or {}
        if req and not req.get("entered"):
            self.store.update_job(jid, set_={"exit_requested": dict(req, entered=f"not entered from it: {why}")})
        self._close(self.store.get_job(jid), "sold outside the desk", float(price), None)
        j = self.store.get_job(jid) or {}
        r = dict(j.get("result") or {}, outside=why, needs_review=True)
        if at:
            r["closed_at"] = at
        self.store.update_job(jid, set_={"result": r})
        return True

    def _sold_outside(self, job):
        """The target found cancelled: the account holds none of the trade any more -
        sold outside the desk (the Angel app). Closed at Angel's sell price that day
        (the last price if unknown), to be checked. True if closed."""
        c = job["contract"]
        q = int(job["position"]["qty"]) - int((job.get("exit_sold") or {}).get("qty") or 0)
        held = self.broker.net_qty(c)
        if held is None or held >= q:
            return False
        if held > 0:
            self._say(f"the account holds {held} of {c['symbol']}, the trade {q} - part sold outside the desk? "
                      f"Check the Angel app", job["job_id"], True, "exit", "ERROR")
            return False
        px = self.broker.sold_price(c) if hasattr(self.broker, "sold_price") else None
        how = "Angel's sell price today" if px else "the last price (Angel's sell price not known)"
        px = px or float(job.get("last_ltp") or 0.0)
        self._say(f"{c['symbol']}: the target was cancelled and the account holds none of it - sold outside the "
                  f"desk (the Angel app?). Closed in the books @ {px:.2f} ({how}); check it", job["job_id"], True,
                  "exit", "ERROR")
        return self.close_outside(job["job_id"], px, why=f"the account held 0 after the target was cancelled ({how})")

    def _expired_out(self, job):
        """Its option's expiry day past expiry_sell_until (15:31: it stops trading at
        15:30), or a later day, and still open: no sell can go through - closed in the
        books as expired at its last price, to be checked; nothing sent (29 Dec 2026:
        527 sells refused after 15:30). True if closed."""
        xd = (job.get("contract") or {}).get("expiry_date")
        now = self.now()
        today = now.date().isoformat()
        if (job.get("status") != "open" or not xd or today < xd
                or (today == xd and _secs(now) < _hm(self.c("expiry_sell_until", "15:31")))):
            return False
        px = float(job.get("last_ltp") or (job.get("position") or {}).get("avg_price") or 0.0)
        req = job.get("exit_requested") or {}
        if req and not req.get("entered"):      # the signal it was sold for goes in now, not from this sale
            self.store.update_job(job["job_id"], set_={"exit_requested": dict(req, entered="expired - not sold")})
        self._close(self.store.get_job(job["job_id"]) or job, "expired (not sold - check the Angel app)", px, None)
        j = self.store.get_job(job["job_id"]) or {}
        self.store.update_job(job["job_id"], set_={"result": dict(j.get("result") or {}, needs_review=True)})
        self._say(f"{job['contract']['symbol']} expired {xd} and the trade was still open (its sells did not go "
                  f"through) - closed in the books @ {px:.2f}, the last price; the exchange settles it. Check the "
                  f"Angel app", job["job_id"], True, "exit", "ERROR")
        return True

    # ── close and metrics ───────────────────────────────────────────────────
    def _cost(self, orders):
        if self.cm is None:
            return 0.0
        from arb.costs import leg_cost
        total = 0.0
        for o in orders:
            if o.get("filled") and o.get("avg_price"):
                total += leg_cost(float(o["avg_price"]), int(o["filled"]), o.get("side", "BUY"), "OPT", self.cm)
                parts = sum(1 for x in o.get("legs") or [] if x.get("filled", 1))   # above the freeze: several orders
                total += max(0, parts - 1) * self.cm.brokerage_per_order * (1 + self.cm.gst_rate)
        return total

    def _close(self, job, reason, exit_px, sell):
        jid = job["job_id"]
        _, extra = self._limit_topup_stop(self.store.get_job(jid) or job, f"the trade closed ({reason})", book=False)
        if extra:
            self._say(f"the limit top-up bought {extra} of {job['contract']['symbol']} before it was cancelled - the "
                      f"account holds them after this close: sell them in the Angel app", jid, True, "order", "ERROR")
        job = self.store.get_job(jid) or job
        pos, sig = job["position"], job["signal"]
        q, avg, inv = int(pos["qty"]), float(pos["avg_price"]), float(pos["invested"])
        orders = list(job.get("orders") or [])
        if reason == "target" and exit_px:
            orders.append({"side": "SELL", "filled": q, "avg_price": exit_px,
                           "legs": (job.get("target_order") or {}).get("legs")})
        gross = (float(exit_px) - avg) * q
        cost = self._cost(orders)
        net = gross - cost
        entered = datetime.fromisoformat(pos["entry_at"])
        now = self.now()
        hi, lo = float(job.get("ltp_high") or avg), float(job.get("ltp_low") or avg)
        if exit_px:                             # the exit traded there, whatever the polls saw
            hi, lo = max(hi, float(exit_px)), min(lo, float(exit_px))
        dec = job.get("decision") or {}
        metrics = {
            "closed_at": now.isoformat(timespec="seconds"), "exit_reason": reason,
            "exit_price": round(float(exit_px), 2), "qty": q, "avg_price": round(avg, 2),
            "invested": round(inv, 2), "gross_pnl": round(gross, 2), "charges": round(cost, 2),
            "net_pnl": round(net, 2), "pnl_pct": round(100.0 * net / inv, 2) if inv else 0.0,
            "gross_pct": round(100.0 * (float(exit_px) - avg) / avg, 2) if avg else 0.0,
            "target_price": job.get("target_price"), "target_hit": reason.startswith("target"),
            "signal_price": sig.get("price"), "entry_price": pos.get("entry_price"),
            "entry_slippage_pct": round(100.0 * (pos["entry_price"] - sig["price"]) / sig["price"], 2)
            if sig.get("price") else None,
            "scenario": dec.get("scenario", "closed_on_entry_day"),
            "open_pnl_pct_next_day": dec.get("pnl_pct"),
            "averaged": float(job.get("topped_pct") or 0) > 0, "topped_pct": job.get("topped_pct") or 0,
            "topups": len(job.get("topups") or []),
            "trailed": bool((job.get("trail") or {}).get("steps")),
            "trail_steps": len((job.get("trail") or {}).get("steps") or []),
            "target_initial": (job.get("target_history") or [{}])[0].get("price"),
            "target_changes": len(job.get("target_history") or []),
            "amo_placed": sum(1 for a in job.get("amo_history") or [] if a.get("action") == "placed"),
            "entry_at": pos.get("entry_at"),
            "added_qty": pos.get("added_qty", 0), "added_price": pos.get("added_price"),
            "max_ltp": hi, "min_ltp": lo,
            "mfe_pct": round(100.0 * (hi - avg) / avg, 2) if avg else 0.0,
            "mae_pct": round(100.0 * (lo - avg) / avg, 2) if avg else 0.0,
            "held_hours": round((now - entered).total_seconds() / 3600.0, 2),
            "days_to_expiry_at_entry": job.get("days_to_expiry"),
            "mode": job.get("mode"),
            "flip_of": job.get("flip_of"),
        }
        self.store.update_job(jid, set_={"status": "closed", "result": metrics})
        self._log("close", f"metrics {jid}: " + ", ".join(f"{k}={v}" for k, v in metrics.items()))
        self._say(f"CLOSED {job['contract']['symbol']} x{q} @ {exit_px:.2f} ({reason}) - net Rs {net:+,.0f} "
                  f"({metrics['pnl_pct']:+.1f}% of Rs {inv:,.0f}, charges Rs {cost:,.0f})", jid, True,
                  "close", "TRADE")

    # ── the expiry hedge (owner, 26 Nov 2026 - btst/hedge.py) ───────────────
    def _hedge_due(self, job):
        """The BTST's option expires on the next session: the other side's hedge goes in with it."""
        c = (job or {}).get("contract") or {}
        if (not self.c("hedge_enabled", True) or not c.get("expiry_date") or job.get("hedge") or not job.get("position")
                or job.get("flip_of")):         # the flip: no hedge of its own (owner, 23 Dec 2026)
            return False
        nxt = self._next_session(datetime.fromisoformat(job["trade_date"]).date())
        return c["expiry_date"] == nxt.isoformat()

    def _hedge_save(self, jid, h):
        self.store.update_job(jid, set_={"hedge": h})

    def _hedge_enter(self, job):
        """Right after the BTST buy: the cheapest other-side option in the band, the most
        lots within 10% + 2.5% of what the BTST cost, at market; then its 20 x target.
        Never stops the BTST: every failure is said and kept on the job (hedge)."""
        jid, c, pos = job["job_id"], job["contract"], job["position"]
        side = H.other_side(c["side"])
        lo, hi = H.price_band(self.c("hedge_price_range"), c["index"])
        ext = float(self.c("hedge_range_extend", 5.0))
        pct, extra = float(self.c("hedge_amount_pct", 10.0)), float(self.c("hedge_amount_extra_pct", 2.5))
        invested = float(pos["entry_price"]) * int(pos["entry_qty"])
        h = {"status": "looking", "at": self._ts(), "mode": self.broker.mode, "index": c["index"], "side": side,
             "expiry_date": c["expiry_date"], "band": [lo, hi], "extend": ext, "btst_symbol": c["symbol"],
             "btst_side": c["side"], "btst_invested": round(invested, 2), "orders": [], "target_history": []}
        what = f"{c['index']} {side} expiring {c['expiry_date']}"

        def skip(why, level="WARN"):
            h.update(status="skipped", reason=why, closed_at=self._ts())
            self._hedge_save(jid, h)
            self._say(f"expiry hedge ({what}) not bought - {why}", jid, True, "hedge", level)

        try:
            if self.quotes_fn is None:
                return skip("no quote source for the other side's strikes")
            cands = H.chain(self.master_fn(), c["index"], side, c["expiry_date"])
            if not cands:
                return skip(f"no {side} of that expiry in the scrip master")
            ltps = {str(k): v for k, v in (self.quotes_fn(cands) or {}).items()}
            hc, ltp, band, extended = H.pick(cands, ltps, lo, hi, ext)
            near = sorted((float(ltps[x["token"]]), x["strike"]) for x in cands if ltps.get(x["token"])
                          and lo - 1e-9 <= float(ltps[x["token"]]) <= hi + ext + 1e-9)
            h.update(strikes=len(cands), priced=sum(1 for x in cands if ltps.get(x["token"])),
                     in_band=[{"strike": k, "ltp": p} for p, k in near[:8]])
            if hc is None:
                return skip(f"none of the {len(cands)} {side} strikes ({h['priced']} priced) is between Rs {lo:g} and "
                            f"Rs {hi:g}, nor up to Rs {hi + ext:g}")
            n, amount, cap, per_lot = H.size(invested, ltp, hc["lot_size"], pct, extra)
            h.update(contract=hc, ltp_at_pick=ltp, band_used=list(band), extended=extended,
                     budget={"pct": pct, "extra_pct": extra, "amount": round(amount, 2), "cap": round(cap, 2),
                             "per_lot": round(per_lot, 2), "lots": n})
            if n < 1:
                return skip(f"{hc['symbol']} @ {ltp:g}: one lot ({hc['lot_size']} x {ltp:g} = Rs {per_lot:,.0f}) is "
                            f"above Rs {cap:,.0f} ({pct + extra:g}% of the BTST's Rs {invested:,.0f})")
        except Exception as e:
            self._log("hedge", f"{jid}: {e!r}\n{traceback.format_exc()}", "ERROR")
            return skip(f"error while choosing the strike: {e!r}", "ERROR")
        qty = n * int(hc["lot_size"])
        self._log("hedge", f"{hc['symbol']} @ {ltp:g}: the cheapest {side} within Rs {band[0]:g}-{band[1]:g}"
                           + (f" (none within Rs {lo:g}-{hi:g}: the band raised {ext:g})" if extended else "")
                           + f" - {n} lot(s) = {qty} qty, ~Rs {qty * ltp:,.0f} (the most within Rs {cap:,.0f})", "TRADE")
        self._log("order", f"BUY {hc['symbol']} x{qty} at market (expiry hedge)", "TRADE")
        buy = self.broker.buy_market(hc, qty)
        buy.update(kind="hedge_buy", at=self._ts())
        h["orders"].append(buy)
        if not buy.get("ok"):
            h.update(status="failed", reason=f"buy not filled: {buy.get('error')}", closed_at=self._ts())
            self._hedge_save(jid, h)
            self._say(f"expiry hedge BUY {hc['symbol']} x{qty} not filled - {buy.get('error')}", jid, True, "hedge",
                      "ERROR")
            return
        q, px = int(buy["filled"]), float(buy["avg_price"])
        mult = float(self.c("hedge_target_mult", 20.0))
        target = tick_round(px * mult, hc["tick"], up=True)
        h.update(status="open", position={"qty": q, "avg_price": round(px, 2), "invested": round(px * q, 2),
                                          "entry_at": buy["at"]},
                 target_price=target, target_mult=mult, last_ltp=px, last_ltp_at=buy["at"],
                 ltp_high=px, ltp_low=px, target_tries=0)
        self._hedge_save(jid, h)
        self._say(f"EXPIRY HEDGE BOUGHT {hc['symbol']} x{q} @ {px:.2f} (Rs {px * q:,.0f}) - the {side} against the "
                  f"{c['side']} BTST, the cheapest within Rs {band[0]:g}-{band[1]:g}"
                  + (" (band raised)" if extended else "") + f", {pct:g}-{pct + extra:g}% of its Rs {invested:,.0f}; "
                  f"target {target:.2f} = {mult:g} x; out at {self.c('exit_at', '15:30')} on {c['expiry_date']} "
                  f"if not hit", jid, True, "hedge", "TRADE")
        try:
            self._hedge_target(jid, h)
        except Exception as e:                  # bought: the pass tries the target again
            self._log("hedge", f"{jid}: target not placed ({e!r}) - tried again shortly", "ERROR")

    def _hedge_target(self, jid, h, why="target"):
        """The hedge's target as a LIMIT DAY sell. Refused (above the upper circuit -
        it moves through the day): tried again every hedge_target_retry_sec (300)."""
        hc, q, tp = h["contract"], int(h["position"]["qty"]), float(h["target_price"])
        tries = int(h.get("target_tries") or 0) + 1
        self._log("order", f"SELL {hc['symbol']} x{q} LIMIT {tp:.2f} DAY (hedge {why}, try {tries})", "TRADE")
        o = self.broker.place_limit_sell(hc, q, tp)
        o.update(kind="hedge_target", at=self._ts(), price=tp)
        h["orders"] = list(h.get("orders") or []) + [o]
        h["target_history"] = list(h.get("target_history") or []) + [
            {"at": o["at"], "kind": why, "price": tp, "ok": bool(o.get("ok")), "status": o.get("status"),
             "error": o.get("error"), "order_id": o.get("order_id")}]
        h.update(target_order=o, target_tries=tries, target_try_at=o["at"], target_last_status=o.get("status"))
        self._hedge_save(jid, h)
        wait = float(self.c("hedge_target_retry_sec", 300))
        if o.get("ok"):
            self._say(f"hedge target SELL {hc['symbol']} x{q} @ {tp:.2f} placed ({o.get('order_id')}, "
                      f"{o.get('status')}" + (f", try {tries}" if tries > 1 else "") + ")", jid, tries > 1, "hedge",
                      "TRADE")
        else:
            self._say(f"hedge target {hc['symbol']} @ {tp:.2f} refused ({o.get('error')}) - above the upper circuit? "
                      f"Tried again every {wait / 60:g} min until it is placed; sold at market if the price reaches "
                      f"{tp:.2f} meanwhile", jid, tries == 1, "hedge", "WARN")

    def _hedges(self):
        """Every open expiry hedge of this mode, every pass: its price, target, retries and exit."""
        try:
            jobs = self.store.hedge_jobs()
        except Exception as e:
            self._log("hedge", f"open hedges unreadable: {e!r}", "WARN")
            return
        mine = [j for j in jobs if j["hedge"].get("mode") == self.broker.mode and j["hedge"].get("contract")]
        self.hedge_extra = [j["hedge"]["contract"] for j in mine]
        self.hedging = bool(mine) and self._market_open(self.now())
        for j in mine:
            try:
                self._hedge_manage(j)
            except Exception as e:
                self._log("hedge", f"{j['job_id']}: {e!r}\n{traceback.format_exc()}", "ERROR")

    def _hedge_price(self, h):
        """Its own price - never through the open BTST's watch (btst/ticks.py side_price)."""
        if self.prices is not None and hasattr(self.prices, "side_price"):
            return self.prices.side_price(h["contract"])
        return self.broker.ltp(h["contract"])

    def _hedge_manage(self, job):
        jid, h = job["job_id"], dict(job["hedge"])
        now, today = self.now(), self.now().date().isoformat()
        xd = h["expiry_date"]
        if not self._market_open(now):
            if today > xd or (today == xd and _secs(now) >= _hm(self.c("market_close", "15:45"))):
                self._hedge_expired(job, h)
            return
        if today > xd or (today == xd and _secs(now) >= _hm(self.c("expiry_sell_until", "15:31"))):
            self._hedge_expired(job, h)         # its option stopped trading: no sell can go through (29 Dec 2026)
            return
        ltp = self._hedge_price(h)
        if ltp:
            hi, lo = max(float(h.get("ltp_high") or ltp), ltp), min(float(h.get("ltp_low") or ltp), ltp)
            moved = hi != h.get("ltp_high") or lo != h.get("ltp_low")
            h.update(last_ltp=ltp, last_ltp_at=self._ts(), ltp_high=hi, ltp_low=lo)
            if moved or time.time() - self.last_hedge_store >= float(self.c("ltp_store_sec", 5)):
                self.last_hedge_store = time.time()
                self._hedge_save(jid, h)
        tp = float(h["target_price"])
        to = h.get("target_order") or {}
        resting = bool(to.get("ok")) and not to.get("final")
        if resting and str(to.get("at") or "")[:10] < today:
            # a DAY order of an earlier session: the exchange cancelled it at that close
            h["target_order"] = to = dict(to, final=True, status="expired")
            h["target_last_status"] = "expired"
            resting = False
            self._hedge_save(jid, h)
            self._log("hedge", f"{jid}: the hedge target {to.get('order_id')} of {str(to.get('at'))[:10]} died at "
                               f"that close (a DAY order) - placing it again")
        touched = bool(ltp and ltp >= tp)
        if resting and (self.broker.mode == "paper" or touched
                        or time.time() - self.last_hedge_check >= float(self.c("order_poll_sec", 3))):
            self.last_hedge_check = time.time()
            st = self.broker.order_state(to)
            if st and st["status"] == "complete":
                self._hedge_close(job, h, "target", st["avg"] or tp, None)
                return
            if st and st["final"]:
                h["target_order"] = to = dict(to, final=True, status=st["status"], text=st.get("text"))
                h["target_last_status"] = st["status"]
                resting = False
                if st.get("filled"):
                    sold = h.get("exit_sold") or {}
                    n = int(sold.get("qty") or 0) + int(st["filled"])
                    h["exit_sold"] = {"qty": n, "value": round(float(sold.get("value") or 0)
                                                               + float(st["avg"] or tp) * int(st["filled"]), 4)}
                self._hedge_save(jid, h)
                self._say(f"hedge target {to.get('order_id')} is {st['status']}"
                          + (f" ({st['text']})" if st.get("text") else "")
                          + f" - placed again within {float(self.c('hedge_target_retry_sec', 300)) / 60:g} min",
                          jid, False, "hedge", "WARN")
            elif st and st["status"] != h.get("target_last_status"):
                h["target_last_status"] = st["status"]
                self._hedge_save(jid, h)
        if (job.get("flip") or {}).get("action") == "flipped":
            # the BTST switched sides: the hedge is on the flip's side now - sold at market (owner, 28 Dec
            # 2026); the market closed or no fill: every pass from the next open until it is
            self._hedge_exit(job, h, "flip")
            return
        if today > xd or (today == xd and _secs(now) >= _hm(self.c("exit_at", "15:30"))):
            self._hedge_exit(job, h, "time_exit" if today == xd else "overdue_exit")
            return
        if not resting and touched:
            self._log("hedge", f"{h['contract']['symbol']} at {ltp} reached the target {tp:.2f} with no order at the "
                               f"exchange - selling at market", "TRADE")
            self._hedge_exit(job, h, "target (watched)")
            return
        if not resting:
            last = h.get("target_try_at")
            wait = float(self.c("hedge_target_retry_sec", 300))
            if not last or (now - datetime.fromisoformat(last)).total_seconds() >= wait \
                    or str(last)[:10] < today:
                self._hedge_target(jid, h, "target_retry" if h.get("target_tries") else "target")

    def _hedge_exit(self, job, h, reason):
        """The target cancelled (never two sells), then what is held sold at market."""
        jid, hc, today = job["job_id"], h["contract"], self.now().date().isoformat()
        if (h.get("exit_fail_status") == "rejected"
                and time.time() - float(h.get("exit_fail_clock") or 0) < float(self.c("exit_reject_retry_sec", 30))):
            return
        sold = h.get("exit_sold") or {}
        q = int(h["position"]["qty"]) - int(sold.get("qty") or 0)
        to = h.get("target_order") or {}
        if to.get("ok") and not to.get("final") and str(to.get("at") or "")[:10] == today:
            st = self.broker.cancel(to)
            h["orders"] = list(h.get("orders") or []) + [{"kind": "hedge_target_cancel", "at": self._ts(),
                                                          "order_id": to.get("order_id"), "state": st}]
            if st and st["status"] == "complete":
                self._hedge_close(job, h, "target", st["avg"] or h["target_price"], None)
                return
            if not st or not st["final"]:
                self._hedge_save(jid, h)
                self._say(f"hedge target {to.get('order_id')} did not confirm cancelled "
                          f"({(st or {}).get('status')}) - nothing sold (never two sells); tried again next pass",
                          jid, True, "hedge", "ERROR")
                return
            h["target_order"] = dict(to, final=True, status=st["status"])
            if st.get("filled"):
                f = int(st["filled"])
                q -= f
                n = int(sold.get("qty") or 0) + f
                sold = h["exit_sold"] = {"qty": n, "value": round(float(sold.get("value") or 0)
                                                                  + float(st["avg"] or h["target_price"]) * f, 4)}
        held = self.broker.net_qty(hc)
        if held is not None and held < q:
            self._say(f"the account holds {held} of {hc['symbol']}, the hedge {q} - selling {max(0, held)}",
                      jid, True, "hedge", "WARN")
            q = max(0, held)
        if q <= 0:
            px = float(sold["value"]) / int(sold["qty"]) if sold.get("qty") else float(h.get("last_ltp") or 0.0)
            self._hedge_close(job, h, f"{reason} (nothing left at the broker)", px, None)
            return
        self._log("order", f"SELL {hc['symbol']} x{q} at market (hedge {reason})", "TRADE")
        sell = self.broker.sell_market(hc, q)
        sell.update(kind="hedge_exit", at=self._ts(), reason=reason)
        h["orders"] = list(h.get("orders") or []) + [sell]
        if not sell.get("ok"):
            n = int(h.get("exit_failures") or 0) + 1
            h.update(exit_failures=n, exit_fail_status=sell.get("status"), exit_fail_clock=time.time())
            self._hedge_save(jid, h)
            self._say(f"hedge EXIT SELL {hc['symbol']} x{q} not filled ({sell.get('error')}) - retrying every pass; "
                      f"check the Angel app", jid, n == 1, "hedge", "ERROR")
            return
        f, px = int(sell["filled"]), float(sell["avg_price"])
        if sold.get("qty"):
            px = (float(sold["value"]) + px * f) / (int(sold["qty"]) + f)
        if f < q:
            n = int(sold.get("qty") or 0) + f
            h["exit_sold"] = {"qty": n, "value": round(px * n, 4)}
            self._hedge_save(jid, h)
            self._say(f"hedge EXIT SELL {hc['symbol']}: {f} of {q} sold @ {float(sell['avg_price']):.2f} - the other "
                      f"{q - f} on the next pass", jid, True, "hedge", "WARN")
            return
        self._hedge_close(job, h, reason, px, sell)

    def _hedge_close(self, job, h, reason, exit_px, sell, review=False):
        jid, hc, pos = job["job_id"], h["contract"], h["position"]
        q, avg, inv = int(pos["qty"]), float(pos["avg_price"]), float(pos["invested"])
        orders = list(h.get("orders") or [])
        if reason == "target" and exit_px:
            orders.append({"side": "SELL", "filled": q - int((h.get("exit_sold") or {}).get("qty") or 0),
                           "avg_price": exit_px, "legs": (h.get("target_order") or {}).get("legs")})
        gross = (float(exit_px) - avg) * q
        cost = self._cost(orders)
        net = gross - cost
        hi = max(float(h.get("ltp_high") or avg), float(exit_px or 0))
        lo = min(float(h.get("ltp_low") or avg), float(exit_px)) if exit_px else float(h.get("ltp_low") or avg)
        res = {"closed_at": self._ts(), "exit_reason": reason, "exit_price": round(float(exit_px), 2), "qty": q,
               "avg_price": round(avg, 2), "invested": round(inv, 2), "gross_pnl": round(gross, 2),
               "charges": round(cost, 2), "net_pnl": round(net, 2),
               "pnl_pct": round(100.0 * net / inv, 2) if inv else 0.0,
               "times": round(float(exit_px) / avg, 2) if avg else None,
               "target_price": h.get("target_price"), "target_hit": reason.startswith("target"),
               "target_tries": int(h.get("target_tries") or 0), "max_ltp": hi, "min_ltp": lo,
               "mode": h.get("mode"), "needs_review": review}
        h.update(status="closed", result=res)
        self._hedge_save(jid, h)
        self._log("close", f"hedge metrics {jid}: " + ", ".join(f"{k}={v}" for k, v in res.items()))
        self._say(f"HEDGE CLOSED {hc['symbol']} x{q} @ {float(exit_px):.2f} ({reason}) - net Rs {net:+,.0f} "
                  f"({res['pnl_pct']:+.1f}% of Rs {inv:,.0f}, charges Rs {cost:,.0f})", jid, True, "hedge",
                  "ERROR" if review else "TRADE")

    def _hedge_expired(self, job, h):
        """Still open after its expiry day's close (the desk was down at the exit):
        the exchange settles it - closed at the last price seen, to be checked."""
        self._hedge_close(job, h, "expired (not sold - check the Angel app)", float(h.get("last_ltp") or 0.0), None,
                          review=True)

    def hedge_exit_now(self, job, reason):
        """Sell an open hedge at market now (a switch away from live). True if closed."""
        if not self._market_open(self.now()):
            return False
        self._hedge_exit(job, dict(job["hedge"]), reason)
        j = self.store.get_job(job["job_id"]) or {}
        return (j.get("hedge") or {}).get("status") == "closed"

    def adopt_hedges(self):
        """After a start or a switch back: the paper broker takes the open hedges of its mode back."""
        if not hasattr(self.broker, "adopt_hedge"):
            return
        try:
            for j in self.store.hedge_jobs():
                if j["hedge"].get("mode") == self.broker.mode:
                    self.broker.adopt_hedge(j)
        except Exception as e:
            self._log("hedge", f"open hedges not adopted: {e!r}", "WARN")

    def hedge_row(self, job):
        """A job's hedge for the page: what was bought, its target, and its P&L now or at the close."""
        h = job.get("hedge") or {}
        hc, p, r = h.get("contract") or {}, h.get("position") or {}, h.get("result") or {}
        ltp = h.get("last_ltp")
        live = (round((float(ltp) - float(p["avg_price"])) * int(p["qty"]), 2)
                if h.get("status") == "open" and ltp and p.get("qty") else None)
        to = h.get("target_order") or {}
        return {"job_id": job.get("job_id"), "trade_date": job.get("trade_date"), "mode": h.get("mode"),
                "status": h.get("status"), "reason": h.get("reason"), "index": h.get("index"), "side": h.get("side"),
                "btst_symbol": h.get("btst_symbol"), "btst_side": h.get("btst_side"),
                "btst_invested": h.get("btst_invested"), "expiry_date": h.get("expiry_date"),
                "symbol": hc.get("symbol"), "strike": hc.get("strike"), "lot_size": hc.get("lot_size"),
                "band": h.get("band"), "band_used": h.get("band_used"), "extended": h.get("extended"),
                "in_band": h.get("in_band"), "budget": h.get("budget"), "ltp_at_pick": h.get("ltp_at_pick"),
                "qty": p.get("qty"), "avg_price": p.get("avg_price"), "invested": p.get("invested"),
                "entry_at": p.get("entry_at"), "target_price": h.get("target_price"),
                "target_mult": h.get("target_mult"), "target_tries": h.get("target_tries"),
                "target_status": ("placed - " + str(h.get("target_last_status") or "open")) if to.get("ok")
                and not to.get("final") else ("refused - retrying" if h.get("status") == "open" else
                                             h.get("target_last_status")),
                "target_error": (h.get("target_history") or [{}])[-1].get("error"),
                "last_ltp": ltp, "last_ltp_at": h.get("last_ltp_at"), "ltp_high": h.get("ltp_high"),
                "ltp_low": h.get("ltp_low"), "live_pnl": live,
                "live_pct": round(100.0 * live / float(p["invested"]), 2) if live is not None and p.get("invested")
                else None, "result": r or None}

    def pair(self, open_job, jobs):
        """The BTST and its expiry hedge side by side, with the P&L of both and the total -
        the page's top on the entry day and the expiry day (owner, 26 Nov 2026)."""
        today = self.now().date().isoformat()
        cand = [x for x in ([open_job] if open_job else []) + list(jobs) if x and x.get("hedge")
                and (x["hedge"].get("contract") or x["hedge"].get("status") == "skipped")]
        j = next((x for x in cand if x.get("status") == "open" or x["hedge"].get("status") == "open"
                  or today in (x.get("trade_date"), x["hedge"].get("expiry_date"))), None)
        if j is None:
            return None
        p, r = j.get("position") or {}, j.get("result") or {}
        if j.get("status") == "closed":
            b_pnl, b_state = r.get("net_pnl"), "closed"
        elif j.get("last_ltp") and p.get("qty"):
            b_pnl, b_state = round((float(j["last_ltp"]) - float(p["avg_price"])) * int(p["qty"]), 2), "open"
        else:
            b_pnl, b_state = None, j.get("status")
        hr = self.hedge_row(j)
        h_pnl = (hr["result"] or {}).get("net_pnl") if hr["status"] == "closed" else hr["live_pnl"]
        parts = [x for x in (b_pnl, h_pnl) if x is not None]
        return {"job_id": j["job_id"], "trade_date": j.get("trade_date"), "expiry_date": hr["expiry_date"],
                "expiry_today": hr["expiry_date"] == today, "btst": {
                    "symbol": (j.get("contract") or {}).get("symbol"), "side": (j.get("contract") or {}).get("side"),
                    "state": b_state, "qty": p.get("qty"), "avg_price": p.get("avg_price"),
                    "invested": p.get("invested"), "last_ltp": j.get("last_ltp"),
                    "exit_price": r.get("exit_price"), "target_price": j.get("target_price"), "pnl": b_pnl,
                    "net": j.get("status") == "closed"},
                "hedge": dict(hr, pnl=h_pnl), "total": round(sum(parts), 2) if parts else None,
                "invested": round(float(p.get("invested") or 0) + float(hr.get("invested") or 0), 2)}

    # ── mode switches (btst/modes.py) ──────────────────────────────────────
    def park(self, job, why):
        """An open paper trade set aside by a switch to live: its position,
        target and P&L kept as they are now; not managed until a switch back."""
        jid, p = job["job_id"], job["position"]
        ltp = job.get("last_ltp")
        pnl = round((ltp - p["avg_price"]) * p["qty"], 2) if ltp else None
        pct = round(100.0 * (ltp - p["avg_price"]) / p["avg_price"], 2) if ltp else None
        state = {"at": self._ts(), "why": why, "last_ltp": ltp, "last_ltp_at": job.get("last_ltp_at"),
                 "pnl": pnl, "pnl_pct": pct, "qty": p["qty"], "avg_price": p["avg_price"],
                 "target_price": job.get("target_price"), "decision": (job.get("decision") or {}).get("scenario")}
        self.store.update_job(jid, set_={"status": "parked", "parked": state})
        self._say(f"paper trade {job['contract']['symbol']} x{p['qty']} @ {p['avg_price']} parked ({why}) - "
                  f"saved at {ltp} ({pct:+.2f}%, Rs {pnl:+,.0f}); it resumes on a switch back to PAPER"
                  if ltp else f"paper trade {job['contract']['symbol']} parked ({why}); it resumes on a switch "
                              f"back to PAPER", jid, True, "mode", "WARN")
        return state

    def unpark(self, mode):
        """The newest trade parked in `mode`, managed again (the paper broker
        takes its position and target back)."""
        parked = self.store.parked_jobs(mode)
        if not parked:
            return None
        j = parked[0]
        self.store.update_job(j["job_id"], set_={"status": "open", "unparked_at": self._ts()})
        j = self.store.get_job(j["job_id"])
        if hasattr(self.broker, "adopt"):
            self.broker.adopt(j)
        self._say(f"paper trade {j['contract']['symbol']} x{j['position']['qty']} resumed (parked "
                  f"{(j.get('parked') or {}).get('at', '?')})", j["job_id"], True, "mode")
        return j

    def exit_now(self, job, reason):
        """Sell an open trade at market now (a switch away from live). The
        market must be open. True if the trade is closed."""
        if not self._market_open(self.now()):
            return False
        self._exit_market(job, reason)
        j = self.store.get_job(job["job_id"])
        return bool(j and j.get("status") == "closed")

    # ── the loop ────────────────────────────────────────────────────────────
    def resume(self):
        """On start: a job left 'entering' by a crash is not retried."""
        j = self.store.open_job()
        if j and j["status"] == "entering":
            self.store.update_job(j["job_id"], set_={"status": "needs_review",
                                                     "reject_reason": "the service stopped during entry"})
            self._say(f"job {j['job_id']} was being entered when the service stopped - not retried; "
                      f"check the Angel app for {j.get('contract', {}).get('symbol', 'the contract')}",
                      j["job_id"], True, "resume", "ERROR")
        elif j:
            self._say(f"resuming {j['job_id']} ({j['contract']['symbol']} x{j['position']['qty']} "
                      f"@ {j['position']['avg_price']}, target {j.get('target_price')})", area="resume")
            if self.recorder is not None and not j.get("recording"):
                self._start_recording(j["job_id"], j["contract"], j["position"].get("entry_at") or self._ts(),
                                      datetime.fromisoformat(j["trade_date"]).date())
            if hasattr(self.broker, "adopt"):
                self.broker.adopt(j)            # paper: the position and target lived in the old process
            if (j.get("exit_requested") or {}) and not j["exit_requested"].get("entered"):
                self.pending_entry = j["job_id"]
                self._say(f"{j['job_id']} was being sold for the signal {j['exit_requested'].get('what')} - "
                          f"selling it again, then that signal", j["job_id"], True, "resume", "WARN")
        else:
            self._log("resume", "no open trade to resume")
        aj = self.store.amo_entry_job()
        if aj:
            a = aj.get("amo_entry") or {}
            if a.get("how") == "market_if_gift":
                self._say(f"resuming the open entry {aj['job_id']}: BUY {aj['contract']['symbol']} at market at the "
                          f"{a.get('for_day')} open if GIFT Nifty is the signal's way", area="resume")
            else:
                self._say(f"resuming the AMO entry {aj['job_id']}: BUY {aj['contract']['symbol']} x{a.get('qty')} LIMIT "
                          f"{a.get('price')} for the {a.get('for_day')} open", area="resume")
            if hasattr(self.broker, "adopt_amo_buy") and a.get("how") != "market_if_gift":
                self.broker.adopt_amo_buy(aj)
        self.adopt_hedges()
        today = self.now().date().isoformat()
        for x in self.store.recent_jobs(5):     # sold for a signal, stopped before it went in
            req = x.get("exit_requested") or {}
            if (x.get("status") != "open" and req and not req.get("entered")
                    and str((x.get("result") or {}).get("closed_at") or "")[:10] == today):
                self.pending_entry = x["job_id"]
                self._log("resume", f"{x['job_id']} was sold for the signal {req.get('what')} - entering it now")

    def _record_quiet_day(self):
        """After the scan window of a trading day with no job at all: no signal,
        no trade - saved, so the page lists every trading day."""
        now = self.now()
        today = now.date().isoformat()
        if not SP.trading_day(self.cfg, now.date()) or _secs(now) < _hm(self.c("scan_end", "15:30")):
            return
        if self.store.any_job_on(today) or self.store.day_recorded(today):
            return
        read = self.store.messages_on(today)
        looked = sum(1 for m in read if "marker" not in str(m.get("reason", "")))
        self.store.save_day({"date": today, "status": "no_signal", "messages_read": len(read),
                             "looked_like_signals": looked, "at": self._ts()})
        self._say(f"{today}: no BTST signal between {self.c('scan_start', '15:15')} and "
                  f"{self.c('scan_end', '15:30')} ({len(read)} messages read, {looked} with the markers) - "
                  f"no trade", area="day")

    def step(self):
        with self.lock:
            if not self.enabled:
                self._off_pass()
                return
            self._step()

    def set_enabled(self, on, by="the page"):
        """The desk ON / OFF (owner, 3 Dec 2026) - in place of stopping the service.
        OFF: the page, the Telegram reader and the GIFT recorder keep running, but
        nothing is traded - no signal read or taken, the open trade and any hedge
        left exactly as they are (no exit, top-up, target change or AMO), the same as
        a stopped service; the page's Exit trade button still works. ON: back to
        normal - a trade whose exit day went by while OFF is sold at once (overdue)."""
        on = bool(on)
        with self.lock:                     # never in the middle of a pass
            was = self.enabled
            self.enabled = on
            self.enabled_info = {"on": on, "at": self._ts(), "by": by}
            if not on:
                self.managing = self.hedging = False
                if self.prices is not None:
                    try:
                        self.prices.stop()
                    except Exception as e:
                        self._log("price", f"websocket stop failed: {e!r}", "WARN")
                self.status_note = self._off_note()
        j = self.store.open_job()
        held = (f" - the open trade {j['contract']['symbol']} x{j['position']['qty']} is left as it is "
                f"(no exit, top-up, target change or AMO) until ON" if j and j.get("status") == "open" else "")
        if on == was:
            self._log("desk", f"desk already {'ON' if on else 'OFF'} (asked from {by})")
        elif on:
            self._say(f"🟢 desk ON (from {by}) - signals read {self.c('scan_start', '15:15')}-"
                      f"{self.c('scan_end', '15:30')}, the open trade managed again", notify=True, area="desk",
                      level="TRADE")
        else:
            self._say(f"🔴 desk OFF (from {by}) - no signal read or traded{held}", notify=True, area="desk",
                      level="TRADE")
        return {"ok": True, "enabled": on, "changed": on != was, "at": self.enabled_info["at"]}

    def _off_note(self):
        at = str(self.enabled_info.get("at") or "")
        return (f"desk OFF{' since ' + at[11:16] if at else ''} - no signal read, the open trade left as it is; "
                f"turn it ON on the page")

    def _off_pass(self):
        """The desk OFF: the messages that came are put down as not read (so turning it
        ON, or a restart, never takes a signal from while it was OFF); nothing else."""
        self.managing = self.hedging = False
        self.status_note = self._off_note()
        skipped = 0
        while True:
            try:
                m = self.inbox.get_nowait()
            except queue.Empty:
                break
            if not self._in_window(m["date"]) or self.store.message_seen(self.channel, m["id"]):
                skipped += 1
                continue
            posted = self._ist(m["date"])
            self._log("message", f"#{m['id']} posted {posted:%H:%M:%S} while the desk is OFF - not read: "
                                 f"{_first_line(m['text'])}", "WARN")
            try:
                self.store.save_message({"channel": self.channel, "msg_id": m["id"],
                                         "date": posted.isoformat(timespec="seconds"), "text": m["text"],
                                         "is_signal": False, "reason": "the desk was OFF - not read",
                                         "parsed_by": "", "signal": None, "ai": None, "desk_off": True,
                                         "read_at": self._ts()})
            except Exception as e:
                self._log("mongo", f"#{m['id']} could not be saved: {e!r}", "ERROR")
        return skipped

    def _step(self):
        for name, fn in (("window", self._window_edges), ("message", self._process_messages),
                         ("day", self._record_quiet_day)):
            try:
                fn()
            except Exception as e:
                self._log(name, f"error: {e!r}\n{traceback.format_exc()}", "ERROR")
        try:
            job = self.store.open_job()
            if job and job["status"] == "open" and self._expired_out(job):
                job = self.store.open_job()
            self.managing = bool(job and job["status"] == "open"
                                 and self._market_open(self.now()))
            if job and job["status"] == "open":
                if self.managing:
                    self._manage(job)
                else:
                    self._after_close(job)
                    self._offhours_price(job)
                self.status_note = f"managing {job['job_id']}"
            else:
                self.status_note = (f"waiting for a signal ({self.c('scan_start', '15:15')} - "
                                    f"{self.c('scan_end', '15:30')})")
                aj = self.store.amo_entry_job()
                if aj:
                    self._amo_entry_pass(aj)
                    aj = self.store.get_job(aj["job_id"]) or aj
                    if aj.get("status") == "amo_entry":
                        a = aj.get("amo_entry") or {}
                        self.status_note = (
                            f"OPEN ENTRY {aj['contract']['symbol']} ({aj['job_id']}) - at market at the {a.get('for_day')} "
                            f"open if GIFT Nifty is the signal's way" if a.get("how") == "market_if_gift" else
                            f"AMO BUY {aj['contract']['symbol']} x{a.get('qty')} @ {a.get('price')} "
                            f"({aj['job_id']}) - waiting for the {a.get('for_day')} open")
            self._pending_entry()
            self._limit_leftovers()
            self._hedges()
            self._recording_pass()
            if self.prices is not None:
                self.prices.set_extra(list(self.rec_extra) + list(self.hedge_extra))
                if not self.managing:
                    self.prices.release()       # no open trade: the socket keeps only what is recorded
                if self._market_open(self.now()) and (self.managing or self.prices.extra):
                    self.prices.pulse()
                else:
                    self.prices.stop()          # the market shut, or nothing to watch: no socket
        except Exception as e:
            self._log("manage", f"error: {e!r}\n{traceback.format_exc()}", "ERROR")

    def wait_sec(self):
        """Seconds to the next pass: manage_poll_sec (1) while a trade or an expiry
        hedge is open in market hours, poll_sec (3) otherwise."""
        return float(self.c("manage_poll_sec", 1) if self.managing or self.hedging else self.c("poll_sec", 3))

    def status(self):
        j = self.store.open_job()
        jobs = self.store.recent_jobs(20)
        return {"now": self.now().isoformat(timespec="seconds"), "mode": self.broker.mode,
                "market": SP.phase(self.cfg, self.now()),
                "special_sessions": SP.upcoming(self.cfg, self.now().date()),
                "note": self.status_note,
                "enabled": self.enabled, "enabled_info": dict(self.enabled_info),
                "window": f"{self.c('scan_start', '15:15')}-{self.c('scan_end', '15:30')}",
                "gift_live": dict(self.gift_rec.live) if self.gift_rec is not None else None,
                "open_job": _no_channel(j), "jobs": [_no_channel(x) for x in jobs],
                "hedges": [self.hedge_row(x) for x in jobs if x.get("hedge")],
                "pair": self.pair(j, jobs),
                "messages": [{k: v for k, v in m.items() if k != "channel"} for m in self.store.recent_messages(20)],
                "price": self.prices.state() if self.prices is not None else None,
                "health": dict(self.health),
                "parked": [_no_channel(x) for x in self.store.parked_jobs()],
                "next_session": self._next_session(datetime.fromisoformat(j["trade_date"]).date() if j
                                                   else self.now().date()).isoformat(),
                "rules": dict({k: self.c(k, v) for k, v in RULE_DEFAULTS.items()}, trade_amount=self.trade_amount())}
