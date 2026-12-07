#!/usr/bin/env python3
"""BTST desk: the Telegram channel's BTST signals traded overnight (owner, 23 Oct 2026).

    venv/bin/python run_btst.py              # page on config/btst.json "port" (9000)
    venv/bin/python run_btst.py --port 9001

Mode is .btst_mode (repo root): "live" sends real orders, anything else is
paper. The page switches it (POST /api/mode, btst/modes.py): to PAPER with a
live trade open only after selling it at market; to LIVE at once, parking an
open paper trade. The principal set on the page (POST /api/principal) is
.btst_principal, over config/btst.json "principal". The page's Exit button
(POST /api/exit) sells the open trade at market, its target cancelled first.

Reads from .angel.env: the Angel login (ANGEL_*), TELEGRAM_BTST_CHANNEL (the
signal channel's link or @name - only there, never in the code), TELEGRAM_API_ID / _HASH (the
user login, see arb/utils.py), GEMINI_API_KEY (signal reading), DATABASE_URL
(MongoDB), TELEGRAM_BOT_TOKEN / _CHAT_ID (alerts). The procedure is
btst/strategy.py; settings are config/btst.json. Every step is logged
(btst/logbook.py) to btst.log (systemd) and shown on the page's /logs.
"""
import argparse
import json
import logging
import os
import signal
import sys
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
logging.getLogger("smartConnect").setLevel(logging.WARNING)

from arb.config import CostModel, Credentials, _load_env_file      # noqa: E402
from arb.feed import AngelSession                                  # noqa: E402
from arb.instruments import load_scrip_master, now_ist             # noqa: E402
from arb.utils import read_channel_messages                        # noqa: E402
from btst import modes, web                                        # noqa: E402
from btst.broker import AngelBtstBroker, PaperBtstBroker           # noqa: E402
from btst.holidays import Holidays                                 # noqa: E402
from btst import special                                           # noqa: E402
from btst.logbook import Logbook, fmt                              # noqa: E402
from btst.recorder import TickRecorder                             # noqa: E402
from btst.session import AngelSessions, Api                        # noqa: E402
from btst.ticks import PriceWatch                                  # noqa: E402
from btst.strategy import BtstStrategy                             # noqa: E402
from services.mongo import MongoStore                              # noqa: E402

MODE_FILE = os.path.join(ROOT, ".btst_mode")
PRINCIPAL_FILE = os.path.join(ROOT, ".btst_principal")
ENABLED_FILE = os.path.join(ROOT, ".btst_enabled")     # "off": the desk OFF from the page (kept over restarts)
CONFIG = os.path.join(ROOT, "config", "btst.json")
READER_RETRY_SEC = 300.0
BOOK = Logbook(path=os.path.join(ROOT, "btst.log"))


def log(msg, level="INFO", area="desk"):
    BOOK.log(fmt(level, area, msg))


def read_mode():
    try:
        m = open(MODE_FILE).read().strip().lower()
    except OSError:
        m = ""
    return "live" if m == "live" else "paper"


def read_enabled():
    """The desk ON unless .btst_enabled says "off" (the page's ON / OFF button)."""
    try:
        return open(ENABLED_FILE).read().strip().lower() != "off"
    except OSError:
        return True


def read_principal():
    """The principal set on the page, or None (config/btst.json's stands)."""
    try:
        v = float(open(PRINCIPAL_FILE).read().strip())
    except (OSError, ValueError):
        return None
    return v if modes.PRINCIPAL_MIN <= v <= modes.PRINCIPAL_MAX else None


class DailyMaster:
    """The scrip master's rows, loaded once a day. load_scrip_master() answers
    (rows, where from) - the rows alone go to find_option."""

    def __init__(self, loader=load_scrip_master, today=lambda: now_ist().date()):
        self.loader, self.today, self.day, self.rows = loader, today, None, None

    def __call__(self):
        today = self.today()
        if self.day != today:
            t0 = time.time()
            try:
                rows, src = self.loader()
            except Exception as e:
                log(f"scrip master load failed: {e!r}", "ERROR", "contract")
                raise
            if not isinstance(rows, list) or not rows:
                log(f"scrip master unusable ({type(rows).__name__}, from {src})", "ERROR", "contract")
                raise ValueError(f"scrip master unusable: {type(rows).__name__} from {src}")
            self.rows, self.day = rows, today
            log(f"scrip master for {today}: {len(rows):,} contracts ({src}) in {time.time() - t0:.1f}s",
                area="contract")
        return self.rows


def make_llm(cfg, env):
    # each call: ai_timeout_sec, tried 1 + ai_max_retries times - then the next of
    # ai_fallback_models (btst/signal.py), then the pattern read
    retries, timeout = int(cfg.get("ai_max_retries", 1)), float(cfg.get("ai_timeout_sec", 60))
    try:
        if str(cfg.get("ai_provider", "gemini_api")) == "vertex":
            from services.vertex_ai_mime import VertexAILLM
            return VertexAILLM(max_retries=retries, timeout_sec=timeout)
        from services.vertex_ai_mime import GeminiAPILLM
        key = str(env.get("GEMINI_API_KEY", "")).strip()
        if not key:
            log("GEMINI_API_KEY is not set: signals are read by the strict pattern alone", "WARN", "ai")
            return None
        llm = GeminiAPILLM(api_key=key, model_name=cfg.get("ai_model"), max_retries=retries, timeout_sec=timeout)
        log(f"model client ready: Gemini API, {' then '.join([cfg.get('ai_model')] + list(cfg.get('ai_fallback_models') or []))}"
            f" ({timeout:g} s a call, {1 + retries} tr{'y' if retries == 0 else 'ies'} each; then the template read)",
            area="ai")
        return llm
    except Exception as e:
        log(f"no model client ({e!r}): signals are read by the strict pattern alone", "ERROR", "ai")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-telegram-alerts", action="store_true")
    args = ap.parse_args()

    cfg = json.load(open(CONFIG))
    log(f"starting (pid {os.getpid()}); config {CONFIG}: "
        + ", ".join(f"{k}={v}" for k, v in cfg.items()), area="start")
    principal = read_principal()
    if principal is not None:
        log(f"principal Rs {principal:,.0f} (set on the page, {PRINCIPAL_FILE}; config/btst.json has "
            f"Rs {float(cfg.get('principal') or 0):,.0f})", area="start")
        cfg["principal"] = principal
    env = _load_env_file(os.path.join(ROOT, ".angel.env"))
    env.update({k: v for k, v in os.environ.items() if k.startswith(("TELEGRAM_", "GEMINI_"))})
    channel = str(env.get("TELEGRAM_BTST_CHANNEL", "")).strip()
    # never shown on the page or in the log: the link, @name and bare name
    BOOK.hide(channel, channel.rstrip("/").rsplit("/", 1)[-1], channel.rstrip("/").rsplit("/", 1)[-1].lstrip("@"))
    if not channel:
        log("TELEGRAM_BTST_CHANNEL is not set in .angel.env - cannot start", "ERROR", "start")
        raise SystemExit("TELEGRAM_BTST_CHANNEL is not set in .angel.env (the signal channel's t.me link)")
    creds = Credentials.load()
    if creds.missing():
        log(f"missing Angel credentials in .angel.env: {creds.missing()} - cannot start", "ERROR", "start")
        raise SystemExit(f"missing Angel credentials in .angel.env: {creds.missing()}")

    store = MongoStore(db_name=cfg.get("mongo_db", "trading_btst"))
    try:
        store.ping()
        store.ensure_indexes()
    except Exception as e:
        log(f"MongoDB unreachable: {e!r} - cannot start", "ERROR", "mongo")
        raise
    log(f"MongoDB ok (db {cfg.get('mongo_db', 'trading_btst')})", area="mongo")
    hols = Holidays(log=BOOK.log)
    hols.refresh()
    sess = AngelSessions(lambda: AngelSession(creds).login(retry_for_sec=120.0, log=BOOK.sink("angel")),
                         log=BOOK.log)
    sess.ensure()
    api = Api(sess)
    llm = make_llm(cfg, env)

    master = DailyMaster()

    rest = AngelBtstBroker(api, protection_pct=cfg.get("market_protection_pct", 2.5), log=BOOK.log,
                           freeze_qty=cfg.get("freeze_qty"))

    prices = PriceWatch(session_fn=sess.session, rest_quote=rest.quote, log=BOOK.log,
                        ltp_poll_sec=float(cfg.get("ltp_poll_sec", 1)), ws_fresh_sec=float(cfg.get("ws_fresh_sec", 5)),
                        use_ws=bool(cfg.get("use_websocket", True)),
                        hours=(cfg.get("market_open", "09:15"), cfg.get("market_close", "15:45")),
                        ws_dead_sec=float(cfg.get("ws_dead_sec", 90)), phase=lambda: special.phase(cfg))

    def make_broker(mode):
        log(f"broker: {mode.upper()}" + (" - real orders, CARRYFORWARD" if mode == "live"
                                        else " - simulated fills at the live price (websocket ticks)"), area="mode")
        return rest if mode == "live" else PaperBtstBroker(prices.price, log=BOOK.log, watch=prices,
                                                           side_ltp=prices.side_price)

    notifier = None
    alert_channel = str(env.get("TELEGRAM_CHANNEL_NAME", "")).strip()
    if cfg.get("notify_telegram", True) and not args.no_telegram_alerts and alert_channel \
            and env.get("TELEGRAM_API_ID") and env.get("TELEGRAM_API_HASH"):
        # owner, 27 Oct 2026: as the Telegram user to TELEGRAM_CHANNEL_NAME - not the bot / TELEGRAM_CHAT_ID
        from btst.notify import ChannelNotifier
        notifier = ChannelNotifier(channel=alert_channel, log=BOOK.log).start()
        log("Telegram alerts on: posted to the alert channel (TELEGRAM_CHANNEL_NAME) as the Telegram user",
            area="telegram")
    else:
        log("Telegram alerts off (TELEGRAM_API_ID, TELEGRAM_API_HASH and TELEGRAM_CHANNEL_NAME needed)",
            "WARN", "telegram")

    mode = read_mode()
    def candles(c, a, b):
        """Angel's 1-minute candles for contract c between a and b - the gaps in a recording."""
        from datetime import datetime as _dt
        r = api.getCandleData({"exchange": c["exchange"], "symboltoken": str(c["token"]), "interval": "ONE_MINUTE",
                               "fromdate": a.strftime("%Y-%m-%d %H:%M"), "todate": b.strftime("%Y-%m-%d %H:%M")}) or {}
        out = []
        for row in r.get("data") or []:
            t = int(_dt.fromisoformat(str(row[0])).timestamp() * 1000)
            out.append({"t": t - t % 60000, "o": float(row[1]), "h": float(row[2]), "l": float(row[3]),
                        "c": float(row[4]), "n": 0})
        if not out and isinstance(r, dict) and r.get("status") is False:
            raise RuntimeError(r.get("message"))
        return out

    strategy = BtstStrategy(cfg, store, make_broker(mode), master, llm, channel, log=BOOK.log,
                            notifier=notifier, cost_model=CostModel.load(), prices=prices,
                            recorder=TickRecorder() if cfg.get("record_ticks", True) else None, candles=candles,
                            quotes=rest.quotes)
    strategy.enabled = read_enabled()
    if not strategy.enabled:
        log(f"the desk is OFF ({ENABLED_FILE}) - no signal read or traded, the open trade left as it is, "
            f"until it is turned ON on the page", "WARN", "desk")
    strategy.resume()
    lock = threading.Lock()

    def save_mode(to):
        with open(MODE_FILE, "w") as fh:
            fh.write(to)

    def switch_mode(to, exit_trade=False):
        log(f"mode switch to {to!r} asked from the page" + (" (sell the live trade first)" if exit_trade else ""),
            area="mode")
        return modes.switch(strategy, to, exit_trade=exit_trade, make_broker=make_broker, save_mode=save_mode,
                            notify=notifier.send if notifier else None, log=BOOK.log)

    def save_principal(v):
        with open(PRINCIPAL_FILE, "w") as fh:
            fh.write(f"{v:.0f}")

    def set_principal(amount):
        log(f"principal {amount!r} asked from the page", area="capital")
        return modes.set_principal(strategy, amount, save=save_principal,
                                   notify=notifier.send if notifier else None, log=BOOK.log)

    def set_enabled(on):
        log(f"desk {'ON' if on else 'OFF'} asked from the page", area="desk")
        try:
            with open(ENABLED_FILE, "w") as fh:
                fh.write("on" if on else "off")
        except OSError as e:
            log(f"{ENABLED_FILE} not saved ({e!r}) - the switch holds until a restart", "ERROR", "desk")
        return strategy.set_enabled(on, by="the page")

    def exit_now():
        log("exit of the open trade asked from the page", area="exit")
        return modes.exit_trade(strategy, log=BOOK.log)

    port = args.port or int(cfg.get("port", 9000))
    web.serve(strategy, store, switch_mode, port=port, book=BOOK, set_principal=set_principal, exit_now=exit_now,
              set_enabled=set_enabled)
    log(f"BTST desk {mode.upper()} | page http://0.0.0.0:{port} (logs /logs) | "
        f"scan {cfg.get('scan_start')}-{cfg.get('scan_end')} | model {cfg.get('ai_model') if llm else 'none'}",
        area="start")
    for s_ in special.upcoming(cfg, now_ist().date()):
        log(f"special session {s_['date']} ({s_.get('name', '')}): {s_['open']} - {s_['close']} - GIFT Nifty for the "
            f"target {s_['gift_target_at']}, out at {s_['exit_at']}, signals read {s_['scan_start']} - "
            f"{s_['scan_end']}", area="start")
    if cfg.get("freeze_qty"):
        log("live orders above the freeze quantity go in as several: "
            + ", ".join(f"{k} {v}" for k, v in cfg["freeze_qty"].items()), area="start")
    if notifier and cfg.get("notify_startup", False):
        notifier.send(f"🌙 <b>BTST DESK UP</b> · <code>{mode.upper()}</code>")

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    if cfg.get("gift_record", True):        # GIFT Nifty session by session, on its own thread (btst/giftrec.py)
        from btst import gift as GIFT, giftrec
        strategy.gift_rec = giftrec.GiftRecorder(store, GIFT.Feed(), cfg=strategy.c, log=BOOK.log,
                                                 base_fn=GIFT.moneycontrol if cfg.get("gift_base_moneycontrol", True)
                                                 else None)
        giftrec.start(strategy.gift_rec, stop)
        log(f"GIFT Nifty recorder on: sessions {cfg.get('gift_sessions') or giftrec.SESSIONS}, read every "
            f"{cfg.get('gift_record_sec', 1)} s - every new price kept ({giftrec.DIR} while the session runs, "
            f"gzipped into MongoDB btst_gift when it ends), the figures saved every "
            f"{cfg.get('gift_save_sec', 60)} s", area="gift")

    if cfg.get("zero_hero", True):          # the expiry-day zero-hero scanner, alerts only (btst/zerohero.py)
        from btst import zerohero
        strategy.zero_hero = zerohero.ZeroHeroDesk(api, master, cfg=strategy.c, log=BOOK.log,
                                                   notify=notifier.send if notifier else None)
        zerohero.start(strategy.zero_hero, stop)
        log(f"Zero Hero scanner on: {', '.join(cfg.get('zero_hero_indices') or ['NIFTY', 'SENSEX'])} on its expiry "
            f"day 09:15-15:30, a look every {cfg.get('zero_hero_interval_sec', 20)} s on the desk's Angel login "
            f"(REST, no second login or websocket); alerts only, no orders - page /zerohero; Telegram "
            f"{'on' if cfg.get('zero_hero_telegram') and notifier else 'off'}", area="zerohero")

    def start_reader():
        log(f"starting the Telegram reader on the signal channel (last {cfg.get('read_last_messages', 50)} "
            f"messages, poll {cfg.get('channel_poll_sec', 5)} s)", area="channel")
        return read_channel_messages(channel=channel, last_messages=int(cfg.get("read_last_messages", 50)),
                                     on_message=strategy.on_message,
                                     poll_sec=float(cfg.get("channel_poll_sec", 5)), stop_event=stop,
                                     log=BOOK.log)
    reader, reader_at = start_reader(), time.time()
    beat_at, reader_down_said = time.time(), False
    while not stop.is_set():
        try:
            hols.refresh()                          # once a day
            sess.daily(strategy.c("session_refresh_at", "09:14"), special.trading_day(cfg, now_ist().date()))
        except Exception as e:
            log(f"daily refresh error: {e!r}", "ERROR", "angel")
        strategy.health = {"angel": sess.state(), "reader": "up" if reader.is_alive() else "DOWN",
                           "holidays": hols.state(), "price": prices.state()}
        if not reader.is_alive():
            strategy.status_note = "Telegram reader stopped (see the log) - retrying every 5 min"
            if not reader_down_said:
                log("the Telegram reader has stopped - no signals can arrive; retrying every "
                    f"{READER_RETRY_SEC:.0f} s", "ERROR", "channel")
                reader_down_said = True
            if time.time() - reader_at > READER_RETRY_SEC:
                reader, reader_at, reader_down_said = start_reader(), time.time(), False
        strategy.step()
        if time.time() - beat_at >= float(cfg.get("heartbeat_sec", 300)):
            beat_at = time.time()
            j = store.open_job()
            log(f"alive | {strategy.broker.mode.upper()}{'' if strategy.enabled else ' | DESK OFF'} | reader {'up' if reader.is_alive() else 'DOWN'} | "
                f"{strategy.status_note} | open job {j['job_id'] + ' ' + j['status'] if j else 'none'} | "
                f"{strategy.inbox.qsize()} message(s) queued", area="heartbeat")
        stop.wait(strategy.wait_sec())
    log("BTST desk stopping (signal received)", area="start")
    prices.stop()
    if notifier:
        notifier.stop()


if __name__ == "__main__":
    main()
