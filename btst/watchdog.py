"""The desk's main loop watched (owner, 1 Jan 2027: the loop sat 4.5 hours in one
Angel call and nothing said so - the service looked up, the page hung, the 15:30
exit never ran).

run_btst.py calls beat() after every pass; a thread calls check() every 15 s. No
pass for watchdog_alert_sec (180 s): one ERROR in the log with where the main
thread is stuck (its stack), and one Telegram alert; running again: said once."""
import sys
import threading
import time
import traceback

from btst.logbook import fmt


class Watchdog:
    def __init__(self, log, notify=None, alert_sec=180.0, clock=time.time, thread_id=None):
        self.log, self.notify, self.alert_sec, self.clock = log, notify, float(alert_sec), clock
        self.thread_id = thread_id if thread_id is not None else threading.main_thread().ident
        self.last = clock()
        self.stalled_at = None              # when the stall was said

    def beat(self):
        now = self.clock()
        if self.stalled_at is not None:
            mins = (now - self.last) / 60.0
            self.stalled_at = None
            self.log(fmt("WARN", "watchdog", f"the desk's main loop is running again after {mins:.1f} min"))
            self._tell(f"✅ <b>BTST DESK RUNNING AGAIN</b> after {mins:.0f} min stuck - check the open trade")
        self.last = now

    def where(self):
        """The main thread's stack now (the last frames), or ''."""
        f = sys._current_frames().get(self.thread_id)
        if f is None:
            return ""
        return "".join(traceback.format_stack(f)[-8:]).rstrip()

    def check(self):
        """True if a stall was said now."""
        age = self.clock() - self.last
        if age < self.alert_sec or self.stalled_at is not None:
            return False
        self.stalled_at = self.clock()
        self.log(fmt("ERROR", "watchdog", f"the desk's main loop has not finished a pass for {age:.0f} s - it is "
                                          f"stuck; nothing is managed until it moves. Where:\n{self.where()}"))
        self._tell(f"🚨 <b>BTST DESK STUCK</b> - no pass for {age / 60:.0f} min: the open trade is not managed "
                   f"(no target check, no exit). Check the Angel app; restart trading-btst if it does not recover.")
        return True

    def _tell(self, text):
        if self.notify is None:
            return
        try:
            self.notify(text)
        except Exception as e:
            self.log(fmt("WARN", "watchdog", f"Telegram alert not sent: {e!r}"))

    def run(self, stop, every=15.0):
        while not stop.wait(every):
            try:
                self.check()
            except Exception as e:
                self.log(fmt("WARN", "watchdog", f"check failed: {e!r}"))


def start(dog, stop, every=15.0):
    t = threading.Thread(target=dog.run, args=(stop, every), daemon=True, name="btst-watchdog")
    t.start()
    return t
