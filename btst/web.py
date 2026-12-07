"""The BTST page and its JSON, on its own port (config/btst.json "port", 9000).

    GET  /             the page: mode, the open trade, every day's trade, the
                       statistics per mode, the last channel messages read
    GET  /api/state    the same as JSON
    GET  /logs         the desk's log (btst/logbook.py): every message read, why
                       it was or was not a signal, every order, every decision,
                       every error - filtered by kind, day and text
    GET  /api/logs?limit=&group=errors|trades|signals|ai&q=&day=YYYY-MM-DD
    GET  /api/day?date=YYYY-MM-DD   History: that day's trades (entered, or in their next
                       session), their rows, and the messages read
    GET  /api/gift     GIFT Nifty now (btst/giftrec.py) - the page reads it every second
    GET  /api/chart?job=ID   a trade's recorded prices as 1-minute bars, its target,
                       average, position and P&L at each minute, and its events
    POST /api/mode?to=paper|live[&exit=1]   switch mode (btst/modes.py): exit=1 sells an
                       open live trade at market first; an open paper trade is parked
    POST /api/principal?amount=RS   set the principal (btst/modes.py): each new trade
                       invests trade_pct (10%) of it; an open trade keeps its size
    POST /api/exit     sell the open trade at market now (btst/modes.py): its target
                       cancelled first; market hours only
    GET  /zerohero     the Zero Hero page (btst/zerohero.py): the expiry-day scanner's
                       scores, triggers, strikes and alerts - it never places an order
    GET  /api/zerohero the same as JSON
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from btst import stats
from btst.logbook import GROUPS, fmt
from arb.instruments import now_ist

PAGE = r"""<!DOCTYPE html>
<meta charset="utf-8">
<title>BTST Desk</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root{--ink:#202122;--dim:#54595d;--rule:#a2a9b1;--hair:#c8ccd1;--bg:#fff;--panel:#f8f9fa;--surface:#fff;--track:#eaecf0;
        --link:#3366cc;--up:#14866d;--down:#d33;--warn:#b07d00;--upbg:#e8f5f0;--downbg:#fdecec;--warnbg:#fff6dd}
  @media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--ink:#e8e6e3;--dim:#9aa0a6;--rule:#3a3f44;--hair:#33383d;--bg:#14181c;--panel:#1b2025;--surface:#20262b;--track:#2a2f35;--link:#8ab4f8;--up:#3ecf9c;--down:#ff6b6b;--warn:#f0c24a;--upbg:#14302a;--downbg:#2a1616;--warnbg:#2c2614}}
  :root[data-theme="dark"]{--ink:#e8e6e3;--dim:#9aa0a6;--rule:#3a3f44;--hair:#33383d;--bg:#14181c;--panel:#1b2025;--surface:#20262b;--track:#2a2f35;--link:#8ab4f8;--up:#3ecf9c;--down:#ff6b6b;--warn:#f0c24a;--upbg:#14302a;--downbg:#2a1616;--warnbg:#2c2614}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 -apple-system,"Segoe UI",Roboto,"Helvetica Neue",sans-serif;font-variant-numeric:tabular-nums}
  .wrap{max-width:1180px;margin:0 auto;padding:22px 16px 60px}
  h1{font-family:Georgia,"Times New Roman",serif;font-weight:400;font-size:28px;margin:0}
  h2{font-family:Georgia,"Times New Roman",serif;font-weight:400;font-size:20px;margin:30px 0 10px;padding-bottom:4px;border-bottom:1px solid var(--rule)}
  a{color:var(--link)}
  .head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;border-bottom:1px solid var(--rule);padding-bottom:8px}
  .head .right{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
  #ctl{display:inline-flex;flex-wrap:wrap;gap:8px}
  .chips{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 2px;align-items:center}
  .chip{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--hair);background:var(--surface);padding:1px 9px;font-size:12px;border-radius:12px;white-space:nowrap}
  .chip i{width:7px;height:7px;border-radius:50%;background:var(--dim);display:inline-block}
  .chip.ok i{background:var(--up)} .chip.bad i{background:var(--down)} .chip.mid i{background:var(--warn)}
  .chip.live{background:var(--down);border-color:var(--down);color:#fff;font-weight:600}
  .chip.paper{font-weight:600}
  .chip.off{background:var(--warn);border-color:var(--warn);color:#000;font-weight:700}
  .chip.ce{color:var(--up);border-color:var(--up)} .chip.pe{color:var(--down);border-color:var(--down)}
  .sub{color:var(--dim);font-size:13px;margin:2px 0}
  .btn{border:1px solid var(--hair);background:var(--surface);color:var(--ink);padding:6px 12px;font:inherit;font-size:13px;cursor:pointer;border-radius:2px;text-decoration:none;display:inline-block}
  .btn:hover{background:var(--panel)} .btn:disabled{opacity:.5;cursor:default}
  .btn.danger{border-color:var(--down);color:var(--down)}
  .btn.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
  .setcap{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 10px}
  .setcap .inp{width:150px;cursor:text}
  #history .card{margin-bottom:6px}
  .fab{position:fixed;right:16px;bottom:16px;z-index:20;padding:10px 16px;font-size:14px;box-shadow:0 2px 10px rgba(0,0,0,.25)}
  .fab[hidden]{display:none}
  .card{border:1px solid var(--hair);background:var(--panel);padding:14px 16px}
  .cardhead{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;align-items:flex-start}
  .sym{font-size:20px;font-weight:600;display:flex;gap:6px;align-items:center;flex-wrap:wrap}
  .hero{text-align:right} .hero .pnl{font-size:30px;line-height:1.1;font-weight:600}
  .n{font-size:12px;color:var(--dim)}
  .phase{margin:12px 0 0;padding:7px 10px;background:var(--surface);border-left:3px solid var(--link);font-size:14px}
  .bar{position:relative;height:10px;background:var(--track);border:1px solid var(--hair);margin:26px 0 22px}
  .bar>b{position:absolute;top:0;bottom:0;left:0}
  .bar .mk{position:absolute;top:-19px;transform:translateX(-50%);font-size:11px;color:var(--dim);white-space:nowrap}
  .bar .tick{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--ink);transform:translateX(-1px)}
  .bar .lab{position:absolute;top:13px;font-size:11px;color:var(--dim);white-space:nowrap}
  .grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));margin-top:10px}
  .box{border:1px solid var(--hair);background:var(--surface);padding:9px 11px;min-width:0}
  .k{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:var(--dim)}
  .v{font-size:18px;margin-top:2px;overflow-wrap:anywhere}
  .plan{margin-top:10px;border:1px solid var(--hair);background:var(--surface);padding:9px 11px}
  .plan table{margin:4px 0 0} .plan td{border:0;border-bottom:1px solid var(--hair);padding:4px 6px;text-align:left;white-space:normal}
  .plan tr:last-child td{border-bottom:0}
  .tbl{overflow-x:auto}
  table{border-collapse:collapse;width:100%;font-size:13px}
  th,td{border:1px solid var(--hair);padding:5px 8px;text-align:right;vertical-align:top}
  th{background:var(--panel);text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim);font-weight:600;white-space:nowrap}
  td:first-child,th:first-child{text-align:left} td.l{text-align:left}
  td .n{display:block;white-space:nowrap}
  tr.quiet td{color:var(--dim);background:var(--panel)}
  tr.det>td{background:var(--panel);text-align:left;padding:8px 10px}
  .det h4{margin:8px 0 3px;font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--dim);font-weight:600}
  .det table{margin:2px 0 6px;font-size:12px} .det td{white-space:normal}
  .up{color:var(--up)} .down{color:var(--down)} .warn{color:var(--warn)} .dim{color:var(--dim)}
  .tag{display:inline-block;font-size:11px;padding:0 6px;border-radius:9px;border:1px solid var(--hair);background:var(--surface);color:var(--dim);margin:1px 2px 1px 0;white-space:nowrap}
  .tag.open{color:var(--up);border-color:var(--up)} .tag.closed{color:var(--ink)} .tag.rej{color:var(--warn);border-color:var(--warn)}
  .tag.win{background:var(--upbg);color:var(--up);border-color:var(--up)} .tag.loss{background:var(--downbg);color:var(--down);border-color:var(--down)}
  .linkbtn{border:0;background:none;color:var(--link);cursor:pointer;font:inherit;font-size:12px;padding:0}
  .modes{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(320px,1fr))}
  .mode h3{margin:0 0 6px;font-size:14px;font-weight:600}
  .kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:6px}
  .kpis div{border:1px solid var(--hair);background:var(--surface);padding:6px 8px;font-size:12px;color:var(--dim)}
  .kpis b{display:block;font-size:16px;color:var(--ink);font-weight:500}
  .empty{color:var(--dim);font-style:italic;padding:6px 0}
  pre{white-space:pre-wrap;margin:0;font:12px/1.4 ui-monospace,Menlo,monospace;max-height:8.6em;overflow:auto}
  details.msgs summary{cursor:pointer;color:var(--dim);font-size:13px;margin-bottom:6px}
  .chartbox{margin-top:10px;border:1px solid var(--hair);background:var(--surface);padding:8px 10px}
  .chartbox svg{width:100%;height:auto;display:block}
  .chartbox .legend{font-size:11px;color:var(--dim);display:flex;gap:12px;flex-wrap:wrap;margin-bottom:4px}
  .chartbox .readout{font-size:12px;min-height:18px;color:var(--ink)}
  .chartbox text{font:10px -apple-system,"Segoe UI",Roboto,sans-serif;fill:var(--dim)}
  .zdot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--up);vertical-align:middle;margin-left:4px}
  .gift{margin:8px 0 0;padding:7px 10px;background:var(--surface);border:1px solid var(--hair);font-size:13px;display:flex;flex-wrap:wrap;gap:4px 12px;align-items:baseline}
  .gift .k{color:var(--dim)} .gift .big{font-size:18px;font-weight:600} .gift .n{color:var(--dim);font-size:12px}
  @media (max-width:640px){.hero{text-align:left}.hero .pnl{font-size:24px}.kpis{grid-template-columns:repeat(2,1fr)}}
</style>
<script>
(function(){
  var KEY = "btst-theme";
  function dark(){ var t = document.documentElement.getAttribute("data-theme");
    return t === "dark" || (t !== "light" && matchMedia("(prefers-color-scheme: dark)").matches); }
  var saved = null; try{ saved = localStorage.getItem(KEY); }catch(e){}
  if (saved === "dark" || saved === "light") document.documentElement.setAttribute("data-theme", saved);
  window.toggleTheme = function(){ var next = dark() ? "light" : "dark";
    try{ localStorage.setItem(KEY, next); }catch(e){}
    document.documentElement.setAttribute("data-theme", next); paintTheme(); };
  window.paintTheme = function(){ var b = document.getElementById("themeBtn"); if (b) b.textContent = dark() ? "☀️" : "🌙"; };
  window.addEventListener("DOMContentLoaded", paintTheme);
})();
</script>
<div class="wrap">
  <div class="head">
    <h1>BTST Desk</h1>
    <div class="right"><button class="btn" onclick="goHome()" title="close History, back to the top">🏠 Home</button><span id="ctl"></span><button class="btn" id="histbtn" onclick="toggleHistory()" title="any day's trades and how they went">History</button><a class="btn" id="zhbtn" href="/zerohero" target="_blank" rel="noopener" title="the expiry-day zero-hero scanner - alerts only, no orders">⚡ Zero Hero</a><a class="btn" id="logbtn" href="/logs" target="_blank" rel="noopener">View logs</a>
      <button class="btn" id="themeBtn" onclick="toggleTheme()" title="Dark / light">🌙</button></div>
  </div>
  <button class="btn fab" id="fab" onclick="goHome()" title="close History, back to the top" hidden>🏠 Home</button>
  <div class="chips" id="chips"><span class="chip">connecting…</span></div>
  <div id="giftlive"></div>
  <p class="sub" id="sub"></p>
  <div id="history" hidden>
    <h2>History</h2>
    <div class="chips" style="margin-bottom:8px">
      <button class="btn" onclick="shiftDay(-1)" title="the day before">‹</button>
      <input type="date" id="hday" class="btn" onchange="pickDay(this.value)">
      <button class="btn" onclick="shiftDay(1)" title="the day after">›</button>
      <button class="btn" onclick="HIST.day = ((LAST && LAST.now) || new Date().toISOString()).slice(0, 10); loadDay()">Today</button>
      <a class="btn" id="histlog" href="/logs" target="_blank" rel="noopener">That day's log</a>
      <button class="btn" onclick="toggleHistory()">Close</button>
    </div>
    <div id="histbody"></div>
  </div>
  <div id="pair"></div>
  <h2>Open trade</h2><div id="open"></div>
  <h2>Capital</h2>
  <!-- its own row, not inside #capital: that is redrawn every 3 s, which would wipe a figure half typed -->
  <div class="setcap"><label class="sub" for="capin">Principal ₹</label>
    <input class="btn inp" id="capin" type="number" min="1000" step="1000" inputmode="numeric" oninput="capNote()"
      onkeydown="if (event.key === 'Enter') setPrincipal()">
    <button class="btn" id="capbtn" onclick="setPrincipal()">Set principal</button>
    <span class="sub" id="capnote"></span></div>
  <div id="capital"></div>
  <h2>Trades</h2><div class="tbl" id="days"></div>
  <h2>Top-ups</h2><div class="tbl" id="topups"></div>
  <h2>Expiry hedges</h2><div class="tbl" id="hedges"></div>
  <h2>Statistics</h2><div id="stats"></div>
  <h2>System</h2><div id="sys"></div>
  <h2>Channel messages</h2><div id="msgs"></div>
</div>
<script>
const esc = s => String(s ?? "").replace(/[<>&"]/g, c => ({"<":"&lt;",">":"&gt;","&":"&amp;",'"':"&quot;"}[c]));
const num = x => x != null && x !== "" && !isNaN(x);
const n0 = x => !num(x) ? "–" : Number(x).toLocaleString("en-IN", {maximumFractionDigits: 0});
const n2 = x => !num(x) ? "–" : Number(x).toLocaleString("en-IN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
// why the morning GIFT read left the target where it was
const giftWhy = (g, R) => !num(g.favour) ? "no move read" : g.favour < 0 ? "against us"
  : !num(g.mult) ? `over ${R.gift_target_small_points}, under ${R.gift_target_min_points}`
  : `${g.mult}× is not ${g.favour <= R.gift_target_small_points ? "below" : "above"} it`;
const cls = x => x > 0 ? "up" : (x < 0 ? "down" : "");
const rs = x => !num(x) ? "–" : (x < 0 ? "−₹" : (x > 0 ? "+₹" : "₹")) + n0(Math.abs(x));
const rsp = x => !num(x) ? "–" : "₹" + n0(x);
const pc = x => !num(x) ? "–" : (x > 0 ? "+" : "") + n2(x) + "%";
const MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
const DOW = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
const tm = s => !s ? "–" : `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1] || ""} ${s.slice(11, 16)}`;
const tms = s => !s ? "–" : `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1] || ""} ${s.slice(11, 19)}`;
const day = s => { if (!s) return "–"; const d = new Date(s.slice(0, 10) + "T12:00:00Z"); return `${DOW[d.getUTCDay()]} ${d.getUTCDate()} ${MON[d.getUTCMonth()]}`; };
const SCEN = {hold: "No top-up", topup_50: "Topped up 50%: target trailing",
  topup_100: "Topped up 100%: target = average + 10%", topup_limit: "Limit buy filled: the target trailing on, floor average + 10%",
  hold_small_loss: "Down ≤ 20%: target held", average_down: "Averaged (old rule)", average_down_deep: "Averaged, trailing (old rule)",
  average_down_failed: "Average-down buy failed", average_down_skipped: "Average down skipped", closed_on_entry_day: "Closed on the entry day"};
const EXIT = {gift_reversal: "GIFT turned against us - sold early", target: "Target hit", "target (watched)": "Target hit (watched)", time_exit: "Time exit", new_signal: "Sold for the next signal", overdue_exit: "Exit at the next open (missed day)",
  manual_exit: "Exited from the page"};
const MARKET = {open: ["Market open", "ok"], preopen: ["Pre-open", "mid"], closed: ["Market closed", ""], weekend: ["Weekend", ""], holiday: ["Holiday", ""]};
const OPEN_ROWS = new Set();
let BUSY = false, LAST = null, EXITING = false, TOGGLING = false;
async function toggleDesk(){
  const d = LAST || {}, j = d.open_job && d.open_job.status === "open" ? d.open_job : null, on = d.enabled !== false;
  const tr = j ? `${(j.contract || {}).symbol} x${(j.position || {}).qty} @ ${(j.position || {}).avg_price}` : "";
  const overdue = j && d.next_session && (d.now || "").slice(0, 10) > d.next_session;
  if (on){
    if (!confirm("Turn the BTST desk OFF?\n\nWhile OFF: no signal is read or taken"
        + (j ? `, and the open ${j.mode === "live" ? "LIVE " : ""}trade (${tr}) is left exactly as it is - no exit, top-up, target change or AMO` : "")
        + ".\nThe page, the Telegram reader and GIFT Nifty keep running; the Exit trade button still works."
        + "\nIt stays OFF over restarts until you turn it ON here.")) return;
  } else if (!confirm("Turn the BTST desk ON?\n\nSignals are read again in the window, and the open trade is managed."
      + (overdue ? `\n\nThe open trade (${tr}) was due out on ${day(d.next_session)} - it is sold at market at once (in market hours).` : ""))) return;
  TOGGLING = true; drawHead(d);
  const r = await (await fetch(`/api/enabled?on=${on ? 0 : 1}`, {method: "POST"})).json().catch(e => ({ok: false, error: String(e)}));
  TOGGLING = false;
  if (!r.ok) alert("Not changed: " + r.error);
  tick();
}

async function switchMode(to){
  const d = LAST || {}, j = d.open_job, parked = (d.parked || []).filter(x => x.mode === "paper")[0];
  const tr = x => x ? `${(x.contract || {}).symbol} x${(x.position || {}).qty} @ ${(x.position || {}).avg_price}` : "";
  const liveHedge = (d.hedges || []).find(h => h.status === "open" && h.mode === "live");
  let exit = false;
  if (to === "live"){
    if (!confirm("Switch BTST to LIVE - real orders with real money?"
        + (j ? `\n\nThe open paper trade (${tr(j)}) is saved and parked: no longer managed, and it resumes when you switch back to PAPER.` : ""))) return;
  } else if ((j && j.mode === "live") || liveHedge){
    const r = j ? (d.days || []).find(x => x.job_id === j.job_id) || {} : {};
    if (!confirm((j && j.mode === "live" ? `A LIVE trade is open: ${tr(j)}, P&L ${rs(r.live_pnl)} (${pc(r.live_pct)}).\n` : "")
        + (liveHedge ? `A LIVE expiry hedge is open: ${liveHedge.symbol} x${liveHedge.qty} @ ${liveHedge.avg_price}, P&L ${rs(liveHedge.live_pnl)}.\n` : "")
        + `\nOK = sell ${j && j.mode === "live" && liveHedge ? "both" : "it"} at market now, then switch to PAPER.\nCancel = keep LIVE (no switch).`)) return;
    exit = true;
  } else if (!confirm("Switch BTST to PAPER?" + (parked ? `\n\nThe parked paper trade (${tr(parked)}) resumes.` : ""))) return;
  BUSY = true; drawHead(d);
  const r = await (await fetch(`/api/mode?to=${to}${exit ? "&exit=1" : ""}`, {method: "POST"})).json().catch(e => ({ok: false, error: String(e)}));
  BUSY = false;
  alert(r.ok ? `BTST is now ${r.mode.toUpperCase()}` + (r.note ? `\n\n${r.note}` : "") : "Not switched: " + r.error);
  tick();
}
async function exitTrade(){
  const d = LAST || {}, j = d.open_job;
  if (!j || j.status !== "open"){ alert("No trade is open."); return; }
  const c = j.contract || {}, p = j.position || {}, r = (d.days || []).find(x => x.job_id === j.job_id) || {};
  if (d.market !== "open"){ alert(`The market is closed - ${c.symbol} can only be sold ${(d.rules || {}).market_open}–${(d.rules || {}).market_close}.`); return; }
  if (!confirm(`Exit ${c.symbol} x${p.qty} now${j.mode === "live" ? " - a LIVE trade, real orders" : " (paper)"}?\n\n`
      + `1. The target ${n2(j.target_price)} is cancelled (if it does not confirm, nothing is sold).\n`
      + `2. What the account holds is sold at market.\n\nP&L now: ${rs(r.live_pnl)} (${pc(r.live_pct)}).`)) return;
  EXITING = true; drawHead(d);
  const res = await (await fetch("/api/exit", {method: "POST"})).json().catch(e => ({ok: false, error: String(e)}));
  EXITING = false;
  alert(res.ok ? `Exited ${res.symbol}: ${res.qty ? `sold ${n0(res.qty)} @ ${n2(res.exit_price)}` : "nothing left at the broker"}`
      + ` · net ${rs(res.net_pnl)} (${pc(res.pnl_pct)})` + (res.exit_reason && res.exit_reason !== "manual_exit" ? `\n\n${EXIT[res.exit_reason] || res.exit_reason}` : "")
    : "Not exited: " + res.error);
  tick();
}
function toggle(id){ OPEN_ROWS.has(id) ? OPEN_ROWS.delete(id) : OPEN_ROWS.add(id); if (LAST) drawTrades(LAST); }

function drawHead(d){
  const h = d.health || {}, a = h.angel || {}, p = h.price || d.price || {}, live = d.mode === "live";
  const mk = MARKET[d.market] || [d.market || "–", ""];
  const chip = (txt, st, title) => `<span class="chip ${st || ""}" title="${esc(title || "")}"><i></i>${esc(txt)}</span>`;
  const lp = d.log_problems_today || 0;
  const off = d.enabled === false, offAt = ((d.enabled_info || {}).at || "");
  document.getElementById("chips").innerHTML =
    (off ? `<span class="chip off" title="turned OFF ${esc(offAt.slice(0, 16).replace("T", " "))} - nothing read or traded">DESK OFF</span>` : "")
    + `<span class="chip ${live ? "live" : "paper"}">${live ? "LIVE" : "PAPER"}</span>`
    + chip(mk[0], mk[1])
    + (d.special_sessions || []).slice(0, 1).map(s => chip(`${s.name || "Special session"} ${day(s.date)} ${s.open}–${s.close}`, "mid",
        `GIFT Nifty for the target ${s.gift_target_at}, the open trade out at ${s.exit_at}, signals read ${s.scan_start}–${s.scan_end}`)).join("")
    + chip("Telegram " + (h.reader || "–"), h.reader === "up" ? "ok" : (h.reader ? "bad" : ""), "the signal channel reader")
    + chip("Angel " + (a.last_error ? "error" : (a.logged_in_at ? "logged in " + tm(a.logged_in_at) : "–")), a.last_error ? "bad" : (a.logged_in_at ? "ok" : ""), a.last_error || "")
    + chip("Websocket " + (p.websocket ? "connected" : (p.symbol ? "off" : "idle")), p.websocket ? "ok" : (p.symbol && d.market === "open" ? "bad" : ""), p.symbol || "runs while a trade is open in market hours")
    + (lp ? chip(lp + " warning/error" + (lp > 1 ? "s" : "") + " today", "mid") : "")
    + ((d.capital || []).filter(c => c.mode === d.mode).map(c => `<span class="chip" title="${esc(c.mode)} capital: the principal ${rsp(c.principal)} plus every closed trade's net">Capital <b class="${cls(c.net)}">${rsp(c.capital)}</b> ${pc(c.pct)}</span>`)[0] || "");
  const z = d.zerohero, zb = document.getElementById("zhbtn");
  if (z && zb){
    const sc = Object.entries(z.scores || {}).map(([i, s]) => `${i} CE ${s.CE} / PE ${s.PE}`).join(" · ");
    zb.innerHTML = "⚡ Zero Hero" + (z.heroes ? ` <b class="up">· ${z.heroes} HERO</b>` : (z.phase === "scanning" ? `<span class="zdot"></span>` : ""));
    zb.title = `Zero Hero: ${z.note || z.phase}` + (sc ? ` · score ${sc} (of 8)` : "") + " - alerts only, no orders";
  }
  const now = d.now || "";
  document.getElementById("sub").innerHTML = `${day(now)}, ${esc(now.slice(11, 19))} IST · signals read ${esc(d.window)} IST · ${esc(d.note)}`;
  const liveTrade = d.open_job && d.open_job.mode === "live";
  const tip = live ? (liveTrade ? "a live trade is open: you will be asked to sell it at market first, or cancel" : "back to paper trading")
    : (d.open_job ? "real orders with real money; the open paper trade is saved (parked) and resumes on PAPER" : "real orders with real money");
  const ej = d.open_job && d.open_job.status === "open" ? d.open_job : null;
  document.getElementById("ctl").innerHTML =
    `<button class="btn ${off ? "on" : "danger"}" ${TOGGLING ? "disabled" : ""} onclick="toggleDesk()"
       title="${off ? "turn the desk back ON: signals read, the open trade managed" : "pause the whole desk: no signal read or traded, the open trade left as it is"}">${TOGGLING ? "…" : off ? "▶ Turn desk ON" : "⏸ Turn desk OFF"}</button>`
    + `<button class="btn danger" ${!ej || EXITING || BUSY ? "disabled" : ""} onclick="exitTrade()"
       title="${esc(ej ? `cancel the target, then sell ${(ej.contract || {}).symbol} x${(ej.position || {}).qty} at market` : "no trade open")}">${EXITING ? "Exiting…" : "Exit trade"}</button>`
    + `<button class="btn ${live ? "" : "danger"}" ${BUSY ? "disabled" : ""} title="${esc(tip)}"
       onclick="switchMode('${live ? "paper" : "live"}')">${BUSY ? "Switching…" : "Switch to " + (live ? "PAPER" : "LIVE")}</button>`;
  document.getElementById("logbtn").innerHTML = "View logs" + (lp ? ` <span class="warn">(${lp})</span>` : "");
}

function bar(avg, now, target, low, tr, nowLabel){
  if (!num(avg) || !num(target) || target <= avg) return "";
  const lo = Math.min(avg * 0.5, num(low) ? low : avg, num(now) ? now : avg), hi = Math.max(target, num(now) ? now : 0);
  const at = x => Math.max(0, Math.min(100, 100 * (x - lo) / (hi - lo)));
  const a = at(avg), n = num(now) ? at(now) : a;
  const fill = n >= a ? `<b style="left:${a}%;width:${n - a}%;background:var(--up)"></b>` : `<b style="left:${n}%;width:${a - n}%;background:var(--down)"></b>`;
  const edge = x => at(x) > 88 ? "transform:translateX(-100%)" : (at(x) < 12 ? "transform:none" : "");
  const mark = (x, label, cl) => `<span class="tick" style="left:${at(x)}%"></span><span class="mk ${cl || ""}" style="left:${at(x)}%;${edge(x)}">${label}</span>`;
  const floor = tr && num(tr.floor) ? `<span class="lab" style="left:${at(tr.floor)}%;transform:translateX(-50%)">floor ${n2(tr.floor)}</span>` : "";
  return `<div class="bar">${fill}${mark(avg, "avg " + n2(avg))}${mark(target, "target " + n2(target), "up")}`
    + (num(now) ? `<span class="mk ${now >= avg ? "up" : "down"}" style="left:${n}%;top:14px;${edge(now)}">${nowLabel || "now"} ${n2(now)}</span>` : "") + floor + `</div>`;
}

function plan(d, j, p){
  const R = d.rules || {}, base = p.entry_price, t = j.target_price, first = (p.entry_price || 0) * (p.entry_qty || 0);
  // the option's expiry day as the next session: ONE limit buy, 100% at -87%; filled, the target the average + 5% (owner, 26 Nov 2026)
  const xd = (j.contract || {}).expiry_date, xp = !!xd && xd === (j.decision ? String(j.decision.at).slice(0, 10) : d.next_session);
  const xl = R.expiry_topup_loss_pct, xq = R.expiry_topup_pct;
  const l1 = xp ? xl : R.topup_first_loss_pct, l2 = xp ? xl : R.topup_second_loss_pct;
  const half = R.topup_first_pct, cut = R.target_cut_pct, fl = xp ? R.expiry_target_pct : R.floor_target_pct, lp = xp ? 0 : R.limit_topup_loss_pct;
  const xRow = xp ? `<tr><td>Expiry day</td><td>${esc((j.contract || {}).symbol || "")} expires ${day(xd)}: one LIMIT BUY at the open - ${xq}% of the first amount at ${n2(base * (1 - xl / 100))} (-${xl}%); filled → the target = the new average + ${fl}% (no cut, no trailing); the target filled first, it is cancelled; refused → bought at market at -${xl}%</td></tr>` : "";
  const hg = j.hedge, hc = (hg || {}).contract || {}, hp = (hg || {}).position || {};
  const hedgeRow = !hg ? "" : `<tr><td>Expiry hedge</td><td>${hg.status === "open" || hg.status === "closed"
    ? `${esc(hc.symbol)} x${n0(hp.qty)} @ ${n2(hp.avg_price)} (${rsp(hp.invested)}) · target ${n2(hg.target_price)} (${hg.target_mult}×) · ${hg.status === "open" ? `now ${n2(hg.last_ltp)} · ${(hg.target_order || {}).ok && !(hg.target_order || {}).final ? "target at Angel" : "target refused - tried again every " + n0((R.hedge_target_retry_sec || 300) / 60) + " min"}` : "closed " + esc(EXIT[(hg.result || {}).exit_reason] || (hg.result || {}).exit_reason || "")}`
    : `${esc(hg.status)} - ${esc(hg.reason || "")}`}</td></tr>`;
  const tol = R.topup_tolerance_pct || 0, lots = x => `${rsp(x)}: the most lots within ${rsp(x * (1 + tol / 100))}, at least 1`;
  const gift = j.gift_check || j.gift_close;
  const giftRow = gift ? `<tr><td>GIFT Nifty</td><td>${n2(gift.price)}${num(gift.move) ? ` · ${gift.move > 0 ? "+" : ""}${n0(gift.move)} points ${esc(gift.measured || "")} · <b class="${gift.verdict === "against" ? "down" : (gift.verdict === "with" ? "up" : "")}">${esc(gift.verdict)}</b> our ${esc((j.signal || {}).side)}` : " · the close (baseline)"} · ${tm(gift.at)} (information only)</td></tr>` : "";
  const gt = j.gift_target, side = esc((j.signal || {}).side), gmin = R.gift_target_min_points;
  const gtRow = !gt ? `<tr><td>GIFT ${esc(R.gift_target_at)}</td><td>${gmin}+ points for our ${side} since GIFT's ${esc(R.gift_base_at)} open on the entry day${j.gift_base ? " (" + n2(j.gift_base.price) + ")" : ""}: target = min(${R.gift_target_max_mult}, ${j.target_mult || 2} + (points − 100)/100 − ${R.gift_target_deduct}) × the signal's price; 0 to ${R.gift_target_small_points} points: target = ${R.gift_target_small_mult}× the signal's price${num((j.signal || {}).price) ? " (" + n2(Math.ceil(j.signal.price * R.gift_target_small_mult * 20 - 1e-6) / 20) + ")" : ""}; against us, ${R.gift_target_small_points}–${gmin}, or not read by ${esc(R.gift_target_until)}, it stays</td></tr>`
    : `<tr><td>GIFT ${tms(gt.at)}</td><td>${num(gt.favour) ? `${gt.favour > 0 ? "+" : ""}${n0(gt.favour)} points ${esc(gt.measured || "")} for our ${side} · ` : ""}${
      gt.action === "raise" || gt.action === "lower" ? `<b class="${gt.action === "raise" ? "up" : "down"}">target ${n2(gt.target_before)} → ${n2(gt.target)}</b> (${gt.mult}× the signal's price)${gt.applied ? "" : " · being put in"}`
      : gt.action === "unread" ? "not read in time - the target stayed"
      : gt.action === "dropped" ? `the change to ${n2(gt.target)} came after a top-up - not used`
      : `${giftWhy(gt, R)} - the target stays ${n2(gt.target_before)}`}</td></tr>`;
  const gr = j.gift_reversal;
  const grRow = R.gift_reversal_enabled === false ? "" : `<tr><td>GIFT turn</td><td>${gr ? `${tms(gr.first_at)}: GIFT ${n2(gr.gift)}, ${n0(gr.against)} points against our ${side} since ${n2(gr.ref)} · the trade ${pc(gr.pnl_pct)} · <b class="${gr.action === "sold" ? "down" : ""}">${gr.action === "sold" ? "sold at market" : `held (-${R.gift_reversal_max_loss_pct}% or worse) - sold once better than -${R.gift_reversal_max_loss_pct}%`}</b>`
    : `from ${esc(R.gift_reversal_from)}: GIFT ${R.gift_reversal_points}+ points against our ${side} from its ${esc(R.gift_target_at)} price${gt && num(gt.price) ? " (" + n2(gt.price) + ")" : ""} → sold at market at once if the trade is in profit or down less than ${R.gift_reversal_max_loss_pct}%; checked on every GIFT price`}</td></tr>`;
  if (j.decision){
    const dec = j.decision, tr = j.trail, ups = j.topups || [], lt = j.limit_topup, lim = !!(lt && lt.ok), done = j.topped_pct || 0;
    const lim2 = !!(j.limit_topup2 && j.limit_topup2.ok);
    const limRow = [lt, j.limit_topup2].filter(x => x).map(x => `<tr><td>Limit BUY ${tms(x.at)}</td><td>${x.ok ? `${n0(x.qty)} @ ${n2(x.price)} (-${x.loss_pct}%) · ${esc(x.status || "open")}${x.booked ? ` · filled ${n0(x.booked)}` : ""} — ${xp ? `filled → target = the new average + ${fl}%; cancelled if the target fills first` : `instead of the -${l2}% buy; filled → the target keeps trailing 1 point per point, floor the new average + ${fl}%`}`
      : `not placed (${esc(x.error || "")}) — ${xp ? `bought at market at -${x.loss_pct}% instead` : `the -${l2}% buy stands`}`}</td></tr>`).join("");
    const nextRow = done >= 100 || (lim && done > 0) || (xp && (lim || lim2)) ? ""
      : xp ? `<tr><td>At ${n2(base * (1 - xl / 100))}</td><td>(-${xl}%) add ${xq}% at market (${lots(first * xq / 100)}) → target = new average + ${fl}%</td></tr>`
      : `<tr><td>At ${n2(base * (1 - (done ? l2 : l1) / 100))}</td><td>${done ? `(-${l2}%) add the other ${n0(100 - done)}% (${lots(first * (100 - done) / 100)}) → target = new average + ${fl}%`
      : `(-${l1}%) add ${half}% (${lots(first * half / 100)}) → ${xp ? `target = new average + ${fl}%` : `${cut ? `target cut ${cut}%, then` : "target not cut,"} -1 per point, floor average + ${fl}%`}${lim ? "" : `; at ${n2(base * (1 - l2 / 100))} (-${l2}%) the other ${100 - half}%`}`}</td></tr>`;
    return `<div class="plan"><div class="k">Today's plan — live from ${esc(R.market_open)}</div><table>
      ${xRow}<tr><td>Open ${tms(dec.at)}</td><td>${n2(dec.ltp)} = ${pc(dec.pnl_pct)} vs the buy ${n2(base)}</td></tr>
      ${ups.map(u => `<tr><td>Top-up ${tms(u.at)}</td><td>${n0(u.pct)}% at ${pc(-u.loss_pct)}: +${n0(u.qty)} @ ${n2(u.price)} (${rsp(u.amount)})</td></tr>`).join("")}
      ${limRow}${nextRow}
      ${tr ? `<tr><td>Trailing</td><td>${tr.active ? "on" : "stopped"}: from ${n2(tr.initial)}, 1 point per point below ${n2(tr.ref)} (lowest ${n2(tr.low)}), floor ${n2(tr.floor)} · ${(tr.steps || []).length} step(s)${tr.stop_reason ? " · " + esc(tr.stop_reason) : ""}</td></tr>` : ""}
      <tr><td>Target</td><td>${n2(t)} — sells the whole position (${n0(p.qty)}) when reached</td></tr>
      <tr><td>Exit</td><td>at market at ${esc(R.exit_at)} if the target is not hit</td></tr>${hedgeRow}${giftRow}${gtRow}${grRow}</table></div>`;
  }
  if (xp) return `<div class="plan"><div class="k">Next-day plan — ${day(d.next_session)}, the option's expiry day, tracked live from ${esc(R.market_open)}</div><table>
    ${xRow}<tr><td>Above ${n2(base * (1 - xl / 100))}</td><td>keep the target ${n2(t)} - no other top-up, no trailing</td></tr>
    <tr><td>Exit</td><td>at market at ${esc(R.exit_at)} that day if the target is not hit</td></tr>${hedgeRow}${giftRow}${gtRow}${grRow}</table></div>`;
  return `<div class="plan"><div class="k">Next-day plan — ${day(d.next_session)}, tracked live from ${esc(R.market_open)}</div><table>
    ${xRow}<tr><td>Above ${n2(base * (1 - l1 / 100))}</td><td>(down < ${l1}%) keep the target ${n2(t)}${lp > 0 ? `; opened at ${n2(base * (1 - l1 / 100))} or above, a LIMIT BUY for the other ${100 - half}% goes in at once at ${n2(base * (1 - lp / 100))} (-${lp}%; ${lots(first * (100 - half) / 100)} at that price) instead of the -${l2}% buy; filled → the target keeps trailing 1 point per point, floor the new average + ${fl}%` : ""}</td></tr>
    <tr><td>At ${n2(base * (1 - l1 / 100))}</td><td>(-${l1}%) add ${half}% (${lots(first * half / 100)}); ${xp ? `target = the new average + ${fl}%` : `${cut ? `target cut ${cut}% (≈${n2(t * (1 - cut / 100))}); then` : `the target (${n2(t)}) not cut;`} 1 point lower per point below that buy, never under the new average + ${fl}%`}</td></tr>
    <tr><td>At ${n2(base * (1 - l2 / 100))}</td><td>(-${l2}%) add the other ${100 - half}% (${lots(first * (100 - half) / 100)}); target = the new average + ${fl}%${lp > 0 ? ` - only if it opened below -${l1}% (else the limit buy)` : ""}</td></tr>
    <tr><td>Opens ≤ ${n2(base * (1 - l2 / 100))}</td><td>(already -${l2}%) add 100% (${lots(first)}) at once; target = the new average + ${fl}%</td></tr>
    <tr><td>Exit</td><td>at market at ${esc(R.exit_at)} that day if the target is not hit</td></tr>${giftRow}${gtRow}${grRow}</table></div>`;
}

const CHARTS = {}, CHART_AT = {};
function loadChart(id, force){
  const c = CHARTS[id], now = Date.now();
  const live = !c || !c.recording || c.recording.status === "recording";
  if (!force && CHART_AT[id] && (!live || now - CHART_AT[id] < 15000)) return;
  CHART_AT[id] = now;
  fetch("/api/chart?job=" + encodeURIComponent(id)).then(r => r.json()).then(d => { CHARTS[id] = d; if (LAST){ drawOpen(LAST); drawTrades(LAST); } if (HIST.open) drawHistory(); }).catch(() => {});
}
const CHART_SCALE = {};
function chartHover(evt, id){
  const d = CHARTS[id], svg = evt.currentTarget; if (!d || !d.bars.length) return;
  const r = svg.getBoundingClientRect(), x = (evt.clientX - r.left) / r.width * 1000;
  const sc = CHART_SCALE[id];
  if (sc){                                       // the horizontal line at the pointer, with its value
    const y = (evt.clientY - r.top) / r.height * sc.H, h = svg.querySelector(".curh"), lab = svg.querySelector(".curl"), bg = svg.querySelector(".curbg");
    let txt = null;
    if (y >= sc.T && y <= sc.T + sc.PH) txt = n2(sc.hi - (y - sc.T) / sc.PH * (sc.hi - sc.lo));
    else if (y >= sc.P0 && y <= sc.P0 + sc.QH) txt = rs(sc.phi - (y - sc.P0) / sc.QH * (sc.phi - sc.plo));
    if (h && lab && bg){
      const show = txt !== null ? "" : "none";
      h.setAttribute("y1", y); h.setAttribute("y2", y); h.style.display = show;
      lab.setAttribute("y", y + 4); lab.textContent = txt || ""; lab.style.display = show;
      bg.setAttribute("y", y - 7); bg.style.display = show;
    }
  }
  const n = d.bars.length, i = Math.max(0, Math.min(n - 1, Math.round((x - 56) / (1000 - 56 - 56) * (n - 1))));
  const b = d.bars[i], out = svg.parentNode.querySelector(".readout"), t = new Date(b.t);
  const hh = t.toLocaleString("en-GB", {timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false});
  if (out) out.innerHTML = `${esc(hh)} · price <b>${n2(b.c)}</b> (h ${n2(b.h)} l ${n2(b.l)})${b.target ? " · target " + n2(b.target) : ""} · avg ${n2(b.avg)} x${n0(b.qty)} · `
    + (b.open ? `P&L <b class="${cls(b.pnl)}">${rs(b.pnl)}</b>` : `closed: <b class="${cls(b.pnl)}">${rs(b.pnl)}</b> · if held <span class="${cls(b.hold_pnl)}">${rs(b.hold_pnl)}</span>`)
    + (b.src === "candle" ? " · from Angel's candle" : "");
  const cur = svg.querySelector(".cur"); if (cur){ const xx = 56 + i / Math.max(1, n - 1) * (1000 - 112); cur.setAttribute("x1", xx); cur.setAttribute("x2", xx); cur.style.display = ""; }
}
function chartSvg(d, id){
  if (!d) return `<div class="chartbox"><p class="empty">Loading the chart…</p></div>`;
  if (d.error) return `<div class="chartbox"><p class="empty">${esc(d.error)}</p></div>`;
  const B = d.bars || [];
  const rec = d.recording || {};
  const head = `<div class="legend"><span><b style="color:var(--ink)">—</b> price</span><span><b style="color:var(--up)">- -</b> target (steps = trailing)</span><span><b>- -</b> average</span>
    <span style="color:#3366cc">▲ buy</span><span style="color:#d97706">▲ top-up</span><span style="color:var(--up)">● trail step</span><span>▼ exit</span><span>· · if held (after the exit)</span>
    <span style="margin-left:auto">${rec.status === "saved" ? "saved in MongoDB · " + n0(rec.count) + " prices" : (rec.status === "recording" ? "recording until " + tm(rec.until) : "")}</span></div>`;
  if (B.length < 2) return `<div class="chartbox">${head}<p class="empty">${rec.status ? `No prices recorded yet — the recording runs from the buy to ${esc(tm(rec.until))}.` : "No price recording for this trade (recordings started on 26 Oct 2026)."}</p></div>`;
  const W = 1000, L = 56, R = 56, T = 12, PH = 200, GAP = 26, QH = 100, BOT = 22, H = T + PH + GAP + QH + BOT;
  const n = B.length, X = i => L + i / (n - 1) * (W - L - R);
  const lows = B.map(b => b.l), highs = B.map(b => b.h), avgs = B.map(b => b.avg).filter(num);
  let lo = Math.min(...lows, ...avgs), hi = Math.max(...highs, ...avgs);
  const tg = B.map(b => b.target).filter(num), lv = (d.levels || []).map(x => x.price).filter(num);
  if (tg.length) hi = Math.max(hi, ...tg);                 // the target always on the chart
  if (lv.length) lo = Math.min(lo, ...lv);                 // and the top-up levels
  const pad = (hi - lo) * 0.06 || 1; lo -= pad; hi += pad;
  const Y = v => T + (hi - Math.min(hi, Math.max(lo, v))) / (hi - lo) * PH;
  const pts = (vals) => vals.map((v, i) => num(v) ? `${X(i).toFixed(1)},${Y(v).toFixed(1)}` : null);
  const line = (vals, style) => { const segs = []; let cur = []; pts(vals).forEach(p => { if (p) cur.push(p); else if (cur.length){ segs.push(cur); cur = []; } }); if (cur.length) segs.push(cur);
    return segs.map(sg => `<polyline fill="none" ${style} points="${sg.join(" ")}"/>`).join(""); };
  let svg = `<svg viewBox="0 0 ${W} ${H}" onmousemove="chartHover(evt,'${esc(id)}')" role="img" aria-label="price and P&L chart">`;
  // sessions and hours
  let prevDay = "";
  B.forEach((b, i) => { const t = new Date(b.t), dd = t.toLocaleDateString("en-GB", {timeZone: "Asia/Kolkata"}), hm = t.toLocaleTimeString("en-GB", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false});
    if (dd !== prevDay){ prevDay = dd; const lab = t.toLocaleString("en-GB", {timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short"}) + " " + hm;
      svg += `<line x1="${X(i)}" x2="${X(i)}" y1="${T}" y2="${T + PH + GAP + QH}" stroke="var(--hair)" stroke-dasharray="3 3"/><text x="${X(i) + 3}" y="${H - 6}">${esc(lab)}</text>`; }
    else if (hm.endsWith(":00")) svg += `<text x="${X(i)}" y="${H - 6}" text-anchor="middle">${hm}</text>`; });
  // price panel
  [lo + pad, (lo + hi) / 2, hi - pad].forEach(v => { svg += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--track)"/><text x="${L - 4}" y="${Y(v) + 3}" text-anchor="end">${n2(v)}</text>`; });
  svg += line(B.map(b => b.avg), `stroke="var(--dim)" stroke-width="1" stroke-dasharray="4 3"`);
  svg += line(B.map(b => num(b.target) && b.target <= hi ? b.target : null), `stroke="var(--up)" stroke-width="1.4" stroke-dasharray="6 3"`);
  (d.levels || []).forEach(x => { svg += `<line x1="${L}" x2="${W - R}" y1="${Y(x.price)}" y2="${Y(x.price)}" stroke="#d97706" stroke-width="1" stroke-dasharray="2 4"/>`
    + `<text x="${W - R - 2}" y="${Y(x.price) - 3}" text-anchor="end" style="fill:#d97706">${esc(x.label)} ${n2(x.price)}</text>`; });
  const lastT = [...B].reverse().find(b => num(b.target));
  if (lastT) svg += `<text x="${W - R - 2}" y="${Y(lastT.target) - 3}" text-anchor="end" style="fill:var(--up)">target ${n2(lastT.target)}</text>`;
  svg += line(B.map(b => b.c), `stroke="var(--ink)" stroke-width="1.5"`);
  // events
  const at = t => { let k = B.findIndex(b => b.t + 59999 >= t); return k < 0 ? n - 1 : k; };
  const t0 = B[0].t - 60000, t1 = B[n - 1].t + 120000, outside = (d.events || []).filter(e => e.t < t0 || e.t > t1);
  (d.events || []).filter(e => e.t >= t0 && e.t <= t1).forEach(e => { const i = at(e.t), x = X(i), p = num(e.price) ? e.price : B[i].c, y = Y(p), tip = `<title>${esc(new Date(e.t).toLocaleString("en-GB", {timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false}))} - ${esc(e.label)}</title>`;
    if (e.kind === "buy") svg += `<path d="M${x},${y - 9} l6,10 h-12z" fill="#3366cc">${tip}</path>`;
    else if (e.kind === "topup") svg += `<path d="M${x},${y - 9} l6,10 h-12z" fill="#d97706">${tip}</path>`;
    else if (e.kind === "trail") svg += `<circle cx="${x}" cy="${Math.max(T + 3, y)}" r="3.2" fill="var(--up)">${tip}</circle>`;
    else if (e.kind === "exit") svg += `<path d="M${x},${y + 9} l6,-10 h-12z" fill="${(e.pnl || 0) >= 0 ? "var(--up)" : "var(--down)"}" stroke="var(--ink)" stroke-width=".6">${tip}</path>`;
    else svg += `<rect x="${x - 3}" y="${Math.max(T, y) - 3}" width="6" height="6" transform="rotate(45 ${x} ${Math.max(T, y)})" fill="none" stroke="var(--up)">${tip}</rect>`; });
  // P&L panel
  const P0 = T + PH + GAP, pv = B.map(b => b.pnl).concat(B.map(b => b.hold_pnl)).filter(num);
  let plo = Math.min(0, ...pv), phi = Math.max(0, ...pv); if (plo === phi){ plo -= 1; phi += 1; }
  const PY = v => P0 + (phi - v) / (phi - plo) * QH;
  svg += `<line x1="${L}" x2="${W - R}" y1="${PY(0)}" y2="${PY(0)}" stroke="var(--rule)"/><text x="${L - 4}" y="${PY(0) + 3}" text-anchor="end">₹0</text>`
    + (Math.abs(PY(phi) - PY(0)) > 12 ? `<text x="${L - 4}" y="${P0 + 8}" text-anchor="end">${rs(phi)}</text>` : "")
    + (Math.abs(PY(plo) - PY(0)) > 12 ? `<text x="${L - 4}" y="${P0 + QH}" text-anchor="end">${rs(plo)}</text>` : "");
  const ppts = (key, onlyClosed) => B.map((b, i) => num(b[key]) && (!onlyClosed || !b.open) ? `${X(i).toFixed(1)},${PY(b[key]).toFixed(1)}` : null);
  const pl = (arr, style) => { const segs = []; let cur = []; arr.forEach(p => { if (p) cur.push(p); else if (cur.length){ segs.push(cur); cur = []; } }); if (cur.length) segs.push(cur); return segs.map(sg => `<polyline fill="none" ${style} points="${sg.join(" ")}"/>`).join(""); };
  svg += pl(ppts("hold_pnl", true), `stroke="var(--dim)" stroke-width="1" stroke-dasharray="2 3"`);
  const lastP = B[n - 1].pnl;
  svg += pl(ppts("pnl"), `stroke="${(lastP || 0) >= 0 ? "var(--up)" : "var(--down)"}" stroke-width="1.6"`);
  svg += `<text x="${W - R + 4}" y="${PY(lastP || 0) + 3}" style="fill:${(lastP || 0) >= 0 ? "var(--up)" : "var(--down)"}">${rs(lastP)}</text>`;
  svg += `<text x="${L}" y="${P0 - 6}">P&amp;L (₹)</text>`;
  svg += `<line class="cur" x1="0" x2="0" y1="${T}" y2="${P0 + QH}" stroke="var(--link)" stroke-width="1" style="display:none"/>`
    + `<line class="curh" x1="${L}" x2="${W - R}" y1="0" y2="0" stroke="var(--link)" stroke-width="1" stroke-dasharray="3 2" style="display:none"/>`
    + `<rect class="curbg" x="${W - R + 2}" y="0" width="${R - 2}" height="14" fill="var(--link)" style="display:none"/>`
    + `<text class="curl" x="${W - R + 4}" y="0" style="fill:#fff;display:none"></text></svg>`;
  CHART_SCALE[id] = {T, PH, P0, QH, H, lo, hi, plo, phi};
  const when = t => new Date(t).toLocaleString("en-GB", {timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false});
  const off = outside.length ? `<div class="n">Outside the recorded minutes: ${outside.map(e => esc(when(e.t) + " " + e.label)).join(" · ")}${rec.status === "recording" ? " (Angel's 1-minute candles fill the gaps when the recording is saved)" : ""}</div>` : "";
  return `<div class="chartbox">${head}${svg}<div class="readout n">Hover the chart for the price, target and P&amp;L at that minute.</div>${off}</div>`;
}
const STEP = {first: "first (50%)", second: "second (50%)", full: "full (100%)", missed: "missed (price back)", limit: "limit buy (the other 50%)"};
function topupTable(list, withTrade){
  if (!list.length) return "";
  return `<table><tr><th>Time</th>${withTrade ? "<th>Trade</th>" : ""}<th>Step</th><th>Down</th><th>Bought</th><th>Amount</th>
      <th>Qty before → after</th><th>Avg before → after</th><th>Target before → after</th><th>Floor</th><th>Order</th></tr>` +
    list.map(u => `<tr><td>${tms(u.at)}</td>${withTrade ? `<td class="l"><b>${esc(u._sym || "")}</b><span class="n">${esc(u._mode || u.mode || "")} · ${esc(u._job || "")}</span></td>` : ""}
      <td class="l">${esc(STEP[u.step] || u.step)}${u.missed ? ' <span class="tag rej" title="the price crossed the level while the desk was down or between two looks; topped up when seen">missed</span>' : ""}</td>
      <td class="down">${pc(-(u.loss_pct || 0))}${u.missed && num(u.low) ? `<span class="n">low ${n2(u.low)}${u.low_at ? " at " + esc(String(u.low_at).slice(11, 16)) : ""}</span>` : ""}</td>
      <td>${u.step === "missed" ? `<span class="warn">no buy</span><span class="n">back at ${n2(u.ltp)}</span>` : `${n0(u.qty)} @ ${n2(u.price)}${num(u.ltp) && u.ltp !== u.price ? `<span class="n">LTP ${n2(u.ltp)}</span>` : ""}`}</td><td>${u.step === "missed" ? (u.action === "safe_target" ? "safe target" : "–") : rsp(u.amount)}</td>
      <td>${n0(u.qty_before)} → <b>${n0(u.qty_after)}</b></td><td>${n2(u.avg_before)} → <b>${n2(u.avg_after)}</b></td>
      <td>${n2(u.target_before)} → <b>${n2(u.target_after)}</b></td><td>${n2(u.floor)}</td><td class="l">${esc(u.order_id || "")}</td></tr>`).join("") + `</table>`;
}
function drawTopups(d){
  const all = [];
  (d.days || []).forEach(r => (r.topups || []).concat(r.missed_topups || []).forEach(u => all.push(Object.assign({_sym: r.signal || r.symbol, _mode: r.mode, _job: r.job_id}, u))));
  all.sort((a, b) => String(b.at).localeCompare(String(a.at)));
  document.getElementById("topups").innerHTML = all.length ? topupTable(all, true)
    : `<p class="empty">No top-up yet. A trade adds 50% when it first falls ${n0((d.rules || {}).topup_first_loss_pct)}% below the buy price, and the rest at -50% (100% at once if it opens 50% down; opened above -${n0((d.rules || {}).topup_first_loss_pct)}%, the rest is a limit buy at -${n0((d.rules || {}).limit_topup_loss_pct)}%) - each time the most lots within that amount + ${n0((d.rules || {}).topup_tolerance_pct)}%, at least 1.</p>`;
}
// ── the expiry hedge (owner, 26 Nov 2026) ─────────────────────────────────
const HSTATUS = h => h.status === "open" ? `<span class="tag open">open</span>`
  : h.status === "closed" ? `<span class="tag ${(h.result || {}).net_pnl > 0 ? "win" : "loss"}">${(h.result || {}).net_pnl > 0 ? "win" : "loss"}</span> ${esc(EXIT[(h.result || {}).exit_reason] || (h.result || {}).exit_reason || "")}`
  : `<span class="tag rej">${esc(h.status === "skipped" ? "not bought" : h.status)}</span>`;
function drawPair(d){
  const p = d.pair, el = document.getElementById("pair");
  if (!p){ el.innerHTML = ""; return; }
  const b = p.btst || {}, h = p.hedge || {}, r = h.result || {};
  const box = (k, v, n) => `<div class="box"><div class="k">${k}</div><div class="v">${v}</div><div class="n">${n || ""}</div></div>`;
  const hNote = !h.symbol ? esc(h.reason || h.status || "")
    : `${esc(h.symbol)} · ${n0(h.qty)} @ ${n2(h.avg_price)} (${rsp(h.invested)}) · ` + (h.status === "open"
      ? `now ${n2(h.last_ltp)} · target ${n2(h.target_price)} (${h.target_mult}×, ${esc(h.target_status || "")})`
      : `${esc(EXIT[r.exit_reason] || r.exit_reason || h.status)} @ ${n2(r.exit_price)}${num(r.times) ? " = " + r.times + "×" : ""} · net`);
  const bNote = `${esc(b.symbol)} · ${n0(b.qty)} @ ${n2(b.avg_price)} (${rsp(b.invested)}) · ` + (b.net ? `closed @ ${n2(b.exit_price)} · net` : `now ${n2(b.last_ltp)} · target ${n2(b.target_price)}`);
  el.innerHTML = `<h2>${p.expiry_today ? "Expiry day" : "BTST + expiry hedge"} — both trades</h2><div class="card">
    <div class="cardhead"><div><div class="sym">BTST <span class="chip ${b.side === "CE" ? "ce" : "pe"}">${esc(b.side)}</span> + hedge <span class="chip ${h.side === "CE" ? "ce" : "pe"}">${esc(h.side)}</span></div>
      <div class="n">${esc(b.symbol)} expires ${day(p.expiry_date)}${p.expiry_today ? " (today)" : ""} · ${esc(p.job_id)}</div></div>
      <div class="hero"><div class="pnl ${cls(p.total)}">${rs(p.total)}</div><div class="n">both together · on ${rsp(p.invested)}</div></div></div>
    <div class="grid">
      ${box(`BTST ${esc(b.side)}`, `<b class="${cls(b.pnl)}">${rs(b.pnl)}</b>`, bNote)}
      ${box(`Expiry hedge ${esc(h.side)} ${HSTATUS(h)}`, h.symbol ? `<b class="${cls(h.pnl)}">${rs(h.pnl)}</b>` : "–", hNote)}
      ${box("Total", `<b class="${cls(p.total)}">${rs(p.total)}</b>`, "the BTST and its hedge")}
    </div></div>`;
}
function drawHedges(d){
  const hs = d.hedges || [], el = document.getElementById("hedges"), R = d.rules || {}, band = R.hedge_price_range || {};
  if (!hs.length){ el.innerHTML = `<p class="empty">No expiry hedge yet. When a BTST's option expires the next session, the cheapest option of the other side priced ₹${(band.SENSEX || [4, 12]).join("–")} (SENSEX, BANKNIFTY) or ₹${(band.default || [2.5, 10]).join("–")} (the rest; none there: the top raised ${n0(R.hedge_range_extend)}) is bought right after it - the most lots within ${n0(R.hedge_amount_pct)}–${n2(R.hedge_amount_pct + R.hedge_amount_extra_pct)}% of the BTST's amount; target ${n0(R.hedge_target_mult)}×, out at ${esc(R.exit_at)} on the expiry day.</p>`; return; }
  el.innerHTML = `<table><tr><th>Date</th><th>BTST</th><th>Hedge</th><th>Band · pick</th><th>Bought</th><th>Target</th><th>Now / exit</th><th>P&amp;L</th><th>Status</th></tr>` +
    hs.map(h => { const r = h.result || {}, open = h.status === "open", b = h.budget || {};
      const pnl = open ? h.live_pnl : r.net_pnl, pct = open ? h.live_pct : r.pnl_pct, bd = h.band_used || h.band;
      return `<tr><td>${day(h.trade_date)}<span class="n">${esc(h.mode)} · expiry ${day(h.expiry_date)}</span></td>
        <td class="l">${esc(h.btst_symbol || "")}<span class="n">${esc(h.btst_side || "")} · ${rsp(h.btst_invested)}</span></td>
        <td class="l"><b>${esc(h.symbol || ((h.index || "") + " " + (h.side || "")))}</b><span class="n">${num(h.strike) ? "strike " + n0(h.strike) + " · lot " + n0(h.lot_size) : ""}</span></td>
        <td>${bd ? "₹" + bd[0] + "–" + bd[1] : "–"}${h.extended ? ' <span class="tag rej" title="none in the band - its top raised">raised</span>' : ""}<span class="n">${num(h.ltp_at_pick) ? "picked @ " + n2(h.ltp_at_pick) : ""}${(h.in_band || []).length ? " · " + h.in_band.length + " priced in" : ""}</span></td>
        <td>${h.qty ? n0(h.qty) + " @ " + n2(h.avg_price) : "–"}<span class="n">${h.qty ? rsp(h.invested) + (b.cap ? " (cap " + rsp(b.cap) + ")" : "") + " · " + tm(h.entry_at) : ""}</span></td>
        <td>${n2(h.target_price)}<span class="n">${num(h.target_mult) ? h.target_mult + "× · " : ""}${esc(h.target_status || "")}${h.target_tries > 1 ? " · " + h.target_tries + " tries" : ""}</span></td>
        <td>${open ? n2(h.last_ltp) : n2(r.exit_price)}<span class="n">${open ? tm(h.last_ltp_at) + (num(h.ltp_high) ? " · high " + n2(h.ltp_high) : "") : tm(r.closed_at) + (num(r.times) ? " · " + r.times + "×" : "")}</span></td>
        <td class="${cls(pnl)}">${rs(pnl)}<span class="n ${cls(pct)}">${pc(pct)}${!open && num(pnl) ? " · net" : ""}</span></td>
        <td class="l">${HSTATUS(h)}${h.reason ? `<div class="n" style="white-space:normal">${esc(h.reason)}</div>` : ""}</td></tr>`; }).join("") + `</table>`;
}
function parkedHtml(d){
  const ps = d.parked || [];
  if (!ps.length) return "";
  return ps.map(j => { const k = j.parked || {}, p = j.position || {};
    return `<div class="phase" style="border-left-color:var(--warn);margin-top:10px"><b>Parked ${esc(j.mode)} trade</b> — ${esc((j.contract || {}).symbol)} x${n0(p.qty)} @ ${n2(p.avg_price)}, target ${n2(j.target_price)}
      · saved ${tm(k.at)} at ${n2(k.last_ltp)}: <span class="${cls(k.pnl)}">${rs(k.pnl)} (${pc(k.pnl_pct)})</span>
      · resumes when you switch back to ${esc((j.mode || "").toUpperCase())}</div>`; }).join("");
}
function resultBox(j, r){
  const x = j.result || {}, e = r.extremes || {};
  if (!j.result) return "";
  const row = (k, v) => `<tr><td>${k}</td><td>${v}</td></tr>`;
  return `<div class="plan"><div class="k">Result</div><table>
    ${row("Exit", `${esc(EXIT[x.exit_reason] || x.exit_reason)} at ${tms(x.closed_at)} @ ${n2(x.exit_price)} · ${n0(x.qty)} qty`)}
    ${row("Net P&L", `<b class="${cls(x.net_pnl)}">${rs(x.net_pnl)}</b> (${pc(x.pnl_pct)} of ${rsp(x.invested)}) · gross ${rs(x.gross_pnl)} · charges ${rsp(x.charges)}`)}
    ${row("Next day", `${esc(SCEN[x.scenario] || x.scenario || "")}${num(x.open_pnl_pct_next_day) ? " · opened " + pc(x.open_pnl_pct_next_day) : ""}${x.topups ? " · " + x.topups + " top-up(s)" : ""}${x.trailed ? " · trailed " + x.trail_steps + " step(s)" : ""}`)}
    ${row("Range while held", `high ${n2(x.max_ltp)} (${pc(x.mfe_pct)}) · low ${n2(x.min_ltp)} (${pc(x.mae_pct)}) · held ${n2(x.held_hours)} h`)}
    ${e.max_profit != null ? row("Best / worst possible", `<span class="${cls(e.max_profit)}">${rs(e.max_profit)}</span> @ ${n2(e.max_profit_price)} ${e.max_profit_at ? esc(String(e.max_profit_at).slice(11, 16)) : ""}${e.max_profit_after_exit ? " (after exit)" : ""} · <span class="${cls(e.max_loss)}">${rs(e.max_loss)}</span> @ ${n2(e.max_loss_price)} ${e.max_loss_at ? esc(String(e.max_loss_at).slice(11, 16)) : ""}${e.max_loss_after_exit ? " (after exit)" : ""} <span class="n" style="display:inline">${esc(e.basis || "")}</span>`) : ""}
    ${row("Signal vs fill", `signal ${n2(x.signal_price)} · bought ${n2(x.entry_price)} (${pc(x.entry_slippage_pct)})`)}</table></div>`;
}
function tradeCard(d, j, r){
  r = r || {};
  const p = j.position || {}, c = j.contract || {}, s = j.signal || {}, res = j.result || {};
  if (!j.position){                                      // a signal that was not traded
    return `<div class="card"><div class="sym">${esc(s.indices)} ${esc(s.strike_price)} <span class="chip ${s.side === "CE" ? "ce" : "pe"}">${esc(s.side)}</span> @ ${esc(s.price)}
      <span class="tag rej">${esc(j.status)}</span></div><div class="n">${esc(j.job_id)} · posted ${tm((j.message || {}).date)} · read by ${esc(s.parsed_by)}</div>
      <div class="phase" style="border-left-color:var(--warn)">${esc(j.reject_reason || "not traded")}</div></div>`;
  }
  const R = d.rules || {}, open = j.status === "open", closed = /closed/.test(j.last_ltp_source || ""), today = (d.now || "").slice(0, 10);
  const tKind = j.soft_target ? "watched (order refused)" : (j.target_order && j.target_order.kind === "amo_target" ? "AMO at Angel" : "limit order at Angel");
  const nowPx = open ? r.now_price : res.exit_price;
  const away = open && num(nowPx) && num(j.target_price) ? 100 * (j.target_price - nowPx) / nowPx : null;
  const phaseTxt = !open
    ? (j.status === "closed" ? `Closed — ${esc(EXIT[res.exit_reason] || res.exit_reason)} at ${tms(res.closed_at)} @ ${n2(res.exit_price)}: net <b class="${cls(res.net_pnl)}">${rs(res.net_pnl)}</b> (${pc(res.pnl_pct)})`
      : `${esc(j.status)}${j.parked ? " — saved " + tm(j.parked.at) : ""}${j.reject_reason ? " — " + esc(j.reject_reason) : ""}`)
    : j.trade_date === today && !j.decision
      ? `Entry day — the target is at Angel until ${esc(R.market_close)}` + (j.mode === "live" ? `; it goes back in as an AMO at ${esc(R.amo_at)}` : "")
      : (!j.decision ? `Waiting for the next session — ${day(j.next_session || d.next_session)}, tracked live from ${esc(R.market_open)}` : `${esc(SCEN[j.decision.scenario] || j.decision.scenario)} — out at ${esc(R.exit_at)} if the target is not hit`);
  const box = (k, v, n) => `<div class="box"><div class="k">${k}</div><div class="v">${v}</div><div class="n">${n || ""}</div></div>`;
  const amoTxt = j.amo ? `${esc(j.amo.order_id)} · ${n2(j.amo.price)} x${n0(j.amo.qty)}` : "–";
  const amoNote = j.amo ? `placed ${tm(j.amo.placed_at)}${(j.amo_history || []).length ? " · last check " + esc(j.amo_history.slice(-1)[0].slot) + " " + esc(j.amo_history.slice(-1)[0].action) : ""}${j.target_order && j.target_order.kind !== "amo_target" ? " · replaced since" : ""}`
    : (j.mode === "live" ? `placed at ${esc(R.amo_at)} while the trade waits` : "live trades only");
  const heroPnl = open ? r.live_pnl : res.net_pnl, heroPct = open ? r.live_pct : res.pnl_pct;
  return `<div class="card">
    <div class="cardhead">
      <div>
        <div class="sym">${esc(s.indices)} ${esc(s.strike_price)} <span class="chip ${s.side === "CE" ? "ce" : "pe"}">${esc(s.side)}</span>
          <span class="chip ${j.mode === "live" ? "live" : "paper"}">${esc((j.mode || "").toUpperCase())}</span>${j.role ? ` <span class="tag">${esc(j.role)}</span>` : ""}</div>
        <div class="n">${esc(c.symbol)} · ${esc(c.exchange)} · expiry ${esc(c.expiry)} · lot ${esc(c.lot_size)} · ${esc(j.job_id)}</div>
      </div>
      <div class="hero"><div class="pnl ${cls(heroPnl)}">${rs(heroPnl)}</div>
        <div class="n ${cls(heroPct)}">${pc(heroPct)} on ${rsp(p.invested)}${open ? "" : " · net"}</div>
        <div class="n">${open ? `${closed ? "last traded" : "now"} ${n2(r.now_price)} · ${closed ? "market closed · " : ""}${tm(j.last_ltp_at)}` : `exit ${n2(res.exit_price)} · ${tm(res.closed_at)}`}</div></div>
    </div>
    <div class="phase">${phaseTxt}</div>
    ${bar(p.avg_price, nowPx, j.target_price, j.ltp_low, open && j.trail && j.trail.active ? j.trail : null, open ? "now" : "exit")}
    <div class="grid">
      ${box("Bought", `${n0(p.entry_qty)} @ ${n2(p.entry_price)}`, `${tm(p.entry_at)} · ${n0(j.lots)} lot(s) = ${rsp(p.entry_qty * p.entry_price)}${capOf(j) ? " (cap " + rsp(capOf(j)) + ")" : ""}`)}
      ${box("Average · invested", `${n2(p.avg_price)} · ${rsp(p.invested)}`, p.added_qty ? `+${n0(p.added_qty)} @ ${n2(p.added_price)} ${tm(p.added_at)} → ${n0(p.qty)} qty` : `${n0(p.qty)} qty`)}
      ${box("Target", n2(j.target_price), `${tKind} · ${esc(j.target_last_status || "–")}${num(away) ? " · " + pc(away) + " away" : ""}`)}
      ${box("Signal", `@ ${esc(s.price)}`, `posted ${tm((j.message || {}).date)} · read by ${esc(s.parsed_by)}`)}
      ${(() => { const x = r.extremes || {}, rec = num(x.high) && num(x.low), hi = rec ? Math.max(x.high, j.ltp_high || 0) : j.ltp_high, lo = rec ? Math.min(x.low, j.ltp_low || x.low) : j.ltp_low;
        return box("High / low since entry", `${n2(hi)} / ${n2(lo)}`, `${pc(p.avg_price ? 100 * (hi - p.avg_price) / p.avg_price : null)} / ${pc(p.avg_price ? 100 * (lo - p.avg_price) / p.avg_price : null)}`
          + (rec ? ` · recorded${x.candle_minutes ? ", " + n0(x.candle_minutes) + " min from Angel's candles" : ""}` : "")); })()}
      ${j.mode === "live" ? box("AMO", amoTxt, amoNote) : ""}
      ${(j.gift_check || j.gift_close) ? box("GIFT Nifty", n2((j.gift_check || j.gift_close).price), j.gift_check ? `${num(j.gift_check.move) ? (j.gift_check.move > 0 ? "+" : "") + n0(j.gift_check.move) + " pts " : ""}${esc(j.gift_check.verdict)} our ${esc((j.signal || {}).side)} · ${tm(j.gift_check.at)}` : `at the close ${tm(j.gift_close.at)} · checked again at ${esc(R.gift_check_at)}`) : ""}
    </div>
    ${(j.topups || []).length || (j.missed_topups || []).length ? `<div class="plan"><div class="k">Top-ups</div>${topupTable((j.topups || []).concat(j.missed_topups || []).sort((a, b) => String(a.at).localeCompare(String(b.at))), false)}</div>` : ""}
    ${open ? plan(Object.assign({}, d, {next_session: j.next_session || d.next_session}), j, p) : resultBox(j, r)}
    ${chartSvg(CHARTS[j.job_id], j.job_id)}${giftChart(CHARTS[j.job_id], j.job_id)}
  </div>`;
}
function drawOpen(d){
  const j = d.open_job, el = document.getElementById("open");
  if (!j){ el.innerHTML = `<p class="empty">No trade open. Signals are read ${esc(d.window)} IST.</p>` + parkedHtml(d); return; }
  const r = (d.days || []).find(x => x.job_id === j.job_id) || {};
  el.innerHTML = tradeCard(d, j, r) + parkedHtml(d);
  loadChart(j.job_id);
}

// ── History: any day's trades ──────────────────────────────────────────────
const HIST = {open: false, day: null, data: null};
function isoDay(dt){ return dt.toISOString().slice(0, 10); }
function toggleHistory(){
  HIST.open = !HIST.open;
  document.getElementById("history").hidden = !HIST.open;
  document.getElementById("histbtn").classList.toggle("on", HIST.open);
  if (HIST.open){ if (!HIST.day) HIST.day = ((LAST && LAST.now) || new Date().toISOString()).slice(0, 10); loadDay(); }
  paintFab();
}
// Home: History closed, back to the top; the floating one shows while History is open or the page is scrolled
function goHome(){ if (HIST.open) toggleHistory(); window.scrollTo({top: 0, behavior: "smooth"}); }
function paintFab(){ document.getElementById("fab").hidden = !(HIST.open || window.scrollY > 400); }
window.addEventListener("scroll", paintFab, {passive: true});
function shiftDay(n){ const t = new Date(HIST.day + "T12:00:00Z"); t.setUTCDate(t.getUTCDate() + n); HIST.day = isoDay(t); loadDay(); }
function pickDay(v){ if (v){ HIST.day = v; loadDay(); } }
async function loadDay(){
  document.getElementById("hday").value = HIST.day;
  document.getElementById("histlog").href = "/logs?day=" + encodeURIComponent(HIST.day);
  document.getElementById("histbody").innerHTML = `<p class="empty">Loading ${esc(day(HIST.day))}…</p>`;
  try{ HIST.data = await (await fetch("/api/day?date=" + encodeURIComponent(HIST.day))).json(); }
  catch(e){ HIST.data = {error: String(e)}; }
  drawHistory();
}
function drawHistory(){
  const h = HIST.data, el = document.getElementById("histbody");
  if (!h || !HIST.open) return;
  if (h.error){ el.innerHTML = `<p class="empty">${esc(h.error)}</p>`; return; }
  const ctx = Object.assign({}, LAST || {}), rows = {};
  (h.rows || []).forEach(r => rows[r.job_id] = r);
  const sigs = (h.messages || []).filter(m => m.is_signal).length;
  let html = `<p class="sub"><b>${esc(day(h.date))}</b> · ${h.trading_day ? "trading day" : esc(h.phase)} · ${(h.messages || []).length} message(s) read, ${sigs} signal(s) · ${(h.jobs || []).length} trade(s)</p>`;
  html += giftDay(h.gift || []);
  if (h.no_signal) html += `<div class="phase" style="border-left-color:var(--dim)">No signal — ${n0(h.no_signal.messages_read)} message(s) read in the scan window, no trade</div>`;
  if (!(h.jobs || []).length && !h.no_signal) html += `<p class="empty">No trade ${h.trading_day ? "on this day" : "(the market was closed)"}.</p>`;
  (h.jobs || []).forEach(j => {
    const r = rows[j.job_id] || {};
    html += tradeCard(ctx, j, r) + (r.timeline ? `<details class="msgs" style="margin:6px 0 16px"><summary>Timeline, target history, AMO checks and orders</summary>${detail(r)}</details>` : "");
    if (j.position) loadChart(j.job_id);
  });
  const ms = h.messages || [];
  if (ms.length) html += `<details class="msgs"><summary>Channel messages read that day (${ms.length})</summary><div class="tbl"><table><tr><th>Posted</th><th>Signal?</th><th>Why</th><th>Message</th></tr>` +
    ms.map(m => `<tr><td>${tms(m.date)}</td><td class="l ${m.is_signal ? "up" : "dim"}">${m.is_signal ? "yes (" + esc(m.parsed_by) + ")" : "no"}</td><td class="l">${esc(m.reason)}</td><td class="l"><pre>${esc((m.text || "").slice(0, 300))}</pre></td></tr>`).join("") + `</table></div></details>`;
  el.innerHTML = html;
}

function detail(r){
  const t = r.timeline; if (!t) return `<p class="empty">Older trade — see the log.</p>`;
  const tbl = (head, rows) => rows.length ? `<table><tr>${head.map(h => `<th>${h}</th>`).join("")}</tr>${rows.join("")}</table>` : `<p class="empty">none</p>`;
  return ((r.topups || []).length ? `<h4>Top-ups</h4>` + topupTable(r.topups, false) : "")
    + `<h4>Timeline</h4>` + tbl(["Time", "What happened"], t.events.map(e => `<tr><td>${tms(e.at)}</td><td class="l">${esc(e.text)}</td></tr>`))
    + `<h4>Target history</h4>` + tbl(["Time", "Kind", "Price", "From", "Order", "Status", "Why"], t.targets.map(h => `<tr><td>${tms(h.at)}</td><td class="l">${esc(h.kind)}</td><td>${n2(h.price)}</td><td>${n2(h.previous)}</td><td class="l">${esc(h.order_id || (h.watched ? "watched" : ""))}</td><td class="l">${esc(h.status || (h.ok === false ? "refused" : ""))}</td><td class="l">${esc(h.why || h.error || "")}</td></tr>`))
    + `<h4>GIFT Nifty reads</h4>` + tbl(["Time", "Read", "Price", "Day change", "Previous close", "Expiry"], (t.gift || []).map(g => `<tr><td>${tms(g.at)}</td><td class="l">${esc({close: "entry day's close", base: "16:35 open (the target's baseline)", night: "night (information)", morning: "morning (target)"}[g.kind] || g.kind || "")}</td><td>${n2(g.price)}</td><td>${num(g.day_change) ? (g.day_change > 0 ? "+" : "") + n2(g.day_change) : ""}</td><td>${n2(g.prev_close)}</td><td class="l">${esc(g.expiry || "")}</td></tr>`))
    + `<h4>AMO checks</h4>` + tbl(["Time", "For", "Action", "Order", "Status", "Why / error"], t.amo.map(a => `<tr><td>${tms(a.at)}</td><td class="l">${esc(a.slot)}</td><td class="l">${esc(a.action)}</td><td class="l">${esc(a.order_id || "")}</td><td class="l">${esc(a.status || "")}</td><td class="l">${esc(a.why || a.error || "")}</td></tr>`))
    + `<h4>Orders</h4>` + tbl(["Time", "Kind", "Side", "Qty", "Price", "Filled", "Status", "Order", "Error"], t.orders.map(o => `<tr><td>${tms(o.at)}</td><td class="l">${esc(o.kind)}${o.variety === "AMO" ? ' <span class="tag">AMO</span>' : ""}</td><td class="l">${esc(o.side || "")}</td><td>${n0(o.qty)}</td><td>${n2(o.price_sent)}</td><td>${o.filled ? n0(o.filled) + " @ " + n2(o.avg_price) : ""}</td><td class="l">${esc(o.status || "")}</td><td class="l">${esc(o.order_id || "")}</td><td class="l">${esc(o.error || "")}</td></tr>`));
}

function drawTrades(d){
  const rows = d.days || [], COLS = 13, GR = d.rules || {};
  const pts = x => num(x) ? `${x > 0 ? "+" : ""}${n0(x)} pts` : "";
  const giftCell = g => { if (!g) return `<span class="n">–</span>`;
    let h = "";
    if (num(g.morning)) h = `${n2(g.morning)}<span class="n">${tm(g.morning_at)}${num(g.move) ? " · " + pts(g.move) : ""}</span><span class="n">${
      g.action === "raise" || g.action === "lower" ? `<b class="${g.action === "raise" ? "up" : "down"}">target ${n2(g.target_before)} → ${n2(g.target)}</b> · ${g.mult}×${g.applied ? "" : " · being put in"}`
      : g.action === "dropped" ? "change not used - a top-up came first"
      : `${giftWhy({favour: g.points, mult: g.mult}, GR)} · target stays`}</span>`;
    else if (g.action === "unread") h = `<span class="n">not read by ${esc(GR.gift_target_until || "")}${g.tries ? " (" + n0(g.tries) + " tries)" : ""} · target stays</span>`;
    else if (num(g.night)) h = `${n2(g.night)}<span class="n">${tm(g.night_at)}${num(g.night_move) ? " · " + pts(g.night_move) : ""} · information only</span>`;
    if (num(g.base)) h += `<span class="n">${esc(GR.gift_base_at || "")} open ${n2(g.base)}</span>`;
    if (num(g.close)) h += `<span class="n">close ${n2(g.close)}</span>`;
    return h || `<span class="n">–</span>`; };
  // GIFT Nifty's morning move against how far the option went the next day - a multiple of the signal's price,
  // after the exit too (a recording saved before day2_high existed: its overall high, when that was the next day)
  const vsCell = r => { const g = r.gift || {}, x = r.extremes || {}, sp = r.signal_price;
    const morning = num(g.morning), mv = morning ? g.move : g.night_move;
    let hi = x.day2_high, at = x.day2_high_at;
    if (!num(hi) && num(x.high) && String(x.high_at || "").slice(0, 10) > (r.date || "")) { hi = x.high; at = x.high_at; }
    if (!num(mv) && !num(hi)) return `<span class="n">–</span>`;
    const mx = num(hi) && sp ? hi / sp : null, tm_ = r.target_mult, avgd = !!r.added_qty, buy = avgd ? r.avg_price : r.entry_price;
    const raised = (g.action === "raise" || g.action === "lower") && g.applied;
    return `${num(mv) ? pts(mv) : "–"}<span class="n">GIFT ${morning ? tm(g.morning_at) : (num(g.night) ? tm(g.night_at) + " (night)" : "")}</span>`
      + (num(hi) ? `<span class="n">max ${n2(hi)}${mx ? ` = <b>${mx.toFixed(2)}×</b>` : ""}${num(buy) ? ` · <span class="${hi >= buy ? "up" : "down"}">${pc(100 * (hi - buy) / buy)}</span> profit vs the ${avgd ? "average" : "buy"} ${n2(buy)}` : ""}${num(sp) && sp > 0 ? ` · <span class="${hi >= sp ? "up" : "down"}">${pc(100 * (hi - sp) / sp)}</span> vs the signal ${n2(sp)}` : ""}${at ? " · " + tm(at) : ""}</span>` : `<span class="n">max –</span>`)
      + (num(tm_) ? `<span class="n">that day's target <b>${tm_}×</b> · ${raised ? (g.action === "raise" ? "raised" : "lowered") + " from " + (g.mult_before || 2) + "×" : "not updated"}${mx ? ` · <b class="${mx >= tm_ ? "up" : "down"}">${mx >= tm_ ? "reached" : "not reached"}</b>` : ""}</span>` : ""); };
  const ext = x => { if (!x) return `<span class="n">–</span>`;
    const hm = s => s ? s.slice(11, 16) + " " + day(s).replace(/^\w+ /, "") : "";
    const tag = a => a ? ` <span class="tag" title="after the trade was closed">after exit</span>` : "";
    return `<span class="${cls(x.max_profit)}">${rs(x.max_profit)}</span> <span class="n" style="display:inline">${pc(x.max_profit_pct)}</span>${tag(x.max_profit_after_exit)}`
      + `<span class="n">@ ${n2(x.max_profit_price)}${x.max_profit_at ? " · " + hm(x.max_profit_at) : ""}</span>`
      + `<span class="${cls(x.max_loss)}">${rs(x.max_loss)}</span> <span class="n" style="display:inline">${pc(x.max_loss_pct)}</span>${tag(x.max_loss_after_exit)}`
      + `<span class="n">@ ${n2(x.max_loss_price)}${x.max_loss_at ? " · " + hm(x.max_loss_at) : ""}</span>`
      + `<span class="n" title="${esc((x.basis || "") + (x.candle_minutes ? " - " + x.candle_minutes + " minute(s) from Angel's 1-minute candles (the desk down or the socket silent)" : ""))}" style="font-style:italic">${/recorded/.test(x.basis || "") ? (/so far/.test(x.basis) ? "recording…" : "buy → next close") : "while open"}${x.candle_minutes ? " · " + n0(x.candle_minutes) + " min candles" : ""}</span>`; };
  if (!rows.length){ document.getElementById("days").innerHTML = `<p class="empty">No BTST yet.</p>`; return; }
  document.getElementById("days").innerHTML = `<table><tr><th>Date</th><th>Trade</th><th>Bought</th><th>Avg · invested</th>
      <th>Now / exit</th><th>P&amp;L</th><th title="the best and the worst the position could have shown, from the buy to the next session's close - after the exit too">Max profit / loss</th><th>Target</th><th title="GIFT Nifty in the morning (gift_target_at - gift_target_until): it can raise the target, measured from its 16:35 open on the entry day; that and the entry day's close below">GIFT Nifty</th><th title="GIFT Nifty's morning move (the 01:00 one for older trades) against the next day's high - a multiple of the signal's price, after the exit too">GIFT vs max target</th><th>Next day</th><th>Result</th><th></th></tr>` +
    rows.map(r => {
      if (!r.job_id) return `<tr class="quiet"><td>${day(r.date)}</td><td class="l" colspan="${COLS - 1}">No signal — ${n0(r.messages_read)} message(s) read in the scan window · no trade</td></tr>`;
      const open = r.status === "open", parkedRow = r.status === "parked", rej = !open && !parkedRow && r.status !== "closed";
      const result = open ? `<span class="tag open">open</span>` : parkedRow ? `<span class="tag rej">parked</span><div class="n">resumes on ${esc((r.mode || "").toUpperCase())}</div>`
        : rej ? `<span class="tag rej">${esc(r.status)}</span><div class="n" style="white-space:normal">${esc(r.reason)}</div>`
        : `<span class="tag ${r.net_pnl > 0 ? "win" : "loss"}">${r.net_pnl > 0 ? "win" : "loss"}</span> ${esc(EXIT[r.exit_reason] || r.exit_reason || "")}`;
      const nowNote = open ? (/closed/.test(r.now_source || "") ? "last traded · " + tm(r.now_at) : "live") : tm(r.exit_at);
      const main = `<tr><td>${day(r.date)}<span class="n">${esc(r.mode)}</span></td>
        <td class="l"><b>${esc(r.signal || "–")}</b><span class="n">${esc(r.symbol || "")}${r.signal_at ? " · signal " + tm(r.signal_at) : ""}</span></td>
        <td>${r.qty ? n0(r.entry_qty || r.qty) + " @ " + n2(r.entry_price) : "–"}<span class="n">${tm(r.buy_at)}</span></td>
        <td>${n2(r.avg_price)}<span class="n">${rsp(r.invested)}${r.added_qty ? " · +" + n0(r.added_qty) + " @ " + n2(r.added_price) : ""}</span></td>
        <td>${n2(r.now_price)}<span class="n">${nowNote}</span></td>
        <td class="${cls(r.live_pnl)}">${rs(r.live_pnl)}<span class="n ${cls(r.live_pct)}">${pc(r.live_pct)}</span>${r.hedge ? `<span class="n" title="the expiry hedge ${esc(r.hedge.symbol || "")} (${esc(r.hedge.status)})">hedge ${r.hedge.symbol ? `<b class="${cls(r.hedge.pnl)}">${rs(r.hedge.pnl)}</b>` : esc(r.hedge.status)}</span>` : ""}</td>
        <td class="l">${ext(r.extremes)}</td>
        <td>${n2(r.target)}<span class="n">${r.target_kind === "amo_target" ? "AMO" : (r.watched ? "watched" : (r.target ? "limit" : ""))}${r.trail ? " · trail " + r.trail.steps : ""}</span></td>
        <td class="l">${giftCell(r.gift)}</td>
        <td class="l">${vsCell(r)}</td>
        <td class="l">${esc(SCEN[r.scenario] || r.scenario || (open ? "pending" : ""))}${num(r.opened_pct) ? `<span class="n">opened ${pc(r.opened_pct)}</span>` : ""}</td>
        <td class="l">${result}</td>
        <td><button class="linkbtn" onclick="toggle('${esc(r.job_id)}')">${OPEN_ROWS.has(r.job_id) ? "hide" : "details"}</button><span class="n"><a href="/logs?day=${encodeURIComponent(r.date || "")}" target="_blank" rel="noopener">log</a></span></td></tr>`;
      if (OPEN_ROWS.has(r.job_id)) loadChart(r.job_id);
      return main + (OPEN_ROWS.has(r.job_id) ? `<tr class="det"><td colspan="${COLS}">${chartSvg(CHARTS[r.job_id], r.job_id)}${giftChart(CHARTS[r.job_id], r.job_id)}${detail(r)}</td></tr>` : "");
    }).join("") + `</table>`;
}

function capChart(cp){
  const pts = [{capital: cp.principal, at: null}].concat(cp.curve || []);
  if (pts.length < 2) return `<p class="empty">No closed trade yet — the capital starts at ${rsp(cp.principal)}.</p>`;
  const W = 560, H = 190, L = 66, R = 66, T = 14, B = 24, n = pts.length;    // drawn at about its real size: readable text
  const vals = pts.map(p => p.capital), lo0 = Math.min(...vals, cp.principal), hi0 = Math.max(...vals, cp.principal);
  const pad = (hi0 - lo0) * 0.12 || cp.principal * 0.01, lo = lo0 - pad, hi = hi0 + pad;
  const X = i => L + i / (n - 1) * (W - L - R), Y = v => T + (hi - v) / (hi - lo) * (H - T - B);
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="capital after each trade">`;
  svg += `<line x1="${L}" x2="${W - R}" y1="${Y(cp.principal)}" y2="${Y(cp.principal)}" stroke="var(--dim)" stroke-dasharray="4 3"/>`
    + `<text x="${L - 4}" y="${Y(cp.principal) + 3}" text-anchor="end">${rsp(cp.principal)}</text>`
    + `<text x="${L - 4}" y="${T + 8}" text-anchor="end">${rsp(hi)}</text><text x="${L - 4}" y="${H - B}" text-anchor="end">${rsp(lo)}</text>`;
  let path = `M${X(0)},${Y(pts[0].capital)}`;
  pts.forEach((p, i) => { if (i) path += ` H${X(i)} V${Y(p.capital)}`; });
  svg += `<path d="${path}" fill="none" stroke="var(--ink)" stroke-width="1.6"/>`;
  pts.forEach((p, i) => { if (!i) return; const up = p.net_pnl >= 0;
    svg += `<circle cx="${X(i)}" cy="${Y(p.capital)}" r="4" fill="${up ? "var(--up)" : "var(--down)"}"><title>${esc(p.date)} ${esc(p.trade)}: ${rs(p.net_pnl)} (${pc(p.pnl_pct)}) → capital ${rsp(p.capital)}</title></circle>`;
    if (n <= 24) svg += `<text x="${X(i)}" y="${H - 8}" text-anchor="middle">${esc((p.date || "").slice(5))}</text>`; });
  const last = pts[n - 1];
  svg += `<text x="${W - R + 4}" y="${Y(last.capital) + 3}" style="fill:${last.capital >= cp.principal ? "var(--up)" : "var(--down)"}">${rsp(last.capital)}</text></svg>`;
  return `<div class="chartbox">${svg}</div>`;
}
// the cap a trade was sized with - the principal may have changed since
const capOf = j => { const m = /always below Rs ([\d,]+)/.exec(j.sizing || ""); return m ? Number(m[1].replace(/,/g, "")) : null; };
function capNote(){
  const R = (LAST || {}).rules || {}, inp = document.getElementById("capin"), typed = Number(inp.value);
  if (document.activeElement !== inp && !inp.value) inp.placeholder = R.principal ? String(Math.round(R.principal)) : "";
  const pr = inp.value ? typed : R.principal, per = pr * (R.trade_pct || 0) / 100, cap = per * (1 + (R.amount_tolerance_pct || 0) / 100);
  document.getElementById("capnote").textContent = !(pr > 0) ? "" :
    `${inp.value ? "would be" : "now"}: ${n0(R.trade_pct)}% = ${rsp(per)} a trade ± ${n0(R.amount_tolerance_pct)}%, the most lots below ${rsp(cap)}`;
  document.getElementById("capbtn").disabled = BUSY;
}
async function setPrincipal(){
  const d = LAST || {}, R = d.rules || {}, inp = document.getElementById("capin"), v = Math.round(Number(inp.value));
  if (!(v >= 1000)){ alert("Enter the principal in rupees (at least ₹1,000)."); return; }
  const per = v * (R.trade_pct || 0) / 100, cap = per * (1 + (R.amount_tolerance_pct || 0) / 100), j = d.open_job;
  if (!confirm(`Set the BTST principal to ${rsp(v)} (now ${rsp(R.principal)})?\n\n`
      + `Each new trade invests ${n0(R.trade_pct)}% = ${rsp(per)} ± ${n0(R.amount_tolerance_pct)}% (the most lots below ${rsp(cap)}), from the next signal.`
      + (d.mode === "live" ? "\n\nLIVE: real orders with real money." : "")
      + (j ? `\n\nThe open trade (${(j.contract || {}).symbol}) keeps its size: its top-ups add up to its own first amount.` : "")
      + `\n\nThe capital (live and paper) then starts from ${rsp(v)}, every closed trade's net added.`)) return;
  BUSY = true; capNote();
  const r = await (await fetch(`/api/principal?amount=${v}`, {method: "POST"})).json().catch(e => ({ok: false, error: String(e)}));
  BUSY = false;
  if (r.ok) inp.value = "";
  alert(r.ok ? `Principal set: ${rsp(r.principal)} - each new trade ${rsp(r.trade_amount)}.` + (r.note ? `\n\n${r.note}` : "") : "Not set: " + r.error);
  tick();
}
function drawCapital(d){
  capNote();
  const el = document.getElementById("capital"), caps = (d.capital || []).slice();
  if (!caps.length){ el.innerHTML = `<p class="empty">Set the principal above to follow the capital.</p>`; return; }
  caps.sort((a, b) => (b.mode === d.mode) - (a.mode === d.mode));
  const R = d.rules || {};
  el.innerHTML = `<div class="modes">` + caps.map(cp => {
    const k = (label, v, c2) => `<div>${label}<b class="${c2 || ""}">${v}</b></div>`;
    return `<div class="box mode"><h3>${esc(cp.mode.toUpperCase())}${cp.mode === d.mode ? ' <span class="tag open">current mode</span>' : ""}</h3>
      <div class="kpis">${k("Capital now", rsp(cp.capital), cls(cp.net))}${k("Net since start", `${rs(cp.net)} (${pc(cp.pct)})`, cls(cp.net))}${k("Principal", rsp(cp.principal))}
        ${k("Per trade", `${rsp(R.trade_amount)} ± ${n0(R.amount_tolerance_pct)}%`)}${k("Peak / low", `${rsp(cp.peak)} / ${rsp(cp.low)}`)}${k("Max drawdown", `${rsp(cp.max_drawdown)} (${n2(cp.max_drawdown_pct)}%)`)}</div>
      ${capChart(cp)}
      ${(cp.curve || []).length ? `<details class="msgs"><summary>Every closed trade (${cp.trades})</summary><div class="tbl"><table><tr><th>#</th><th>Closed</th><th>Trade</th><th>Invested</th><th>Net</th><th>Exit</th><th>Capital after</th><th>vs principal</th></tr>`
        + cp.curve.map((c, i) => `<tr><td>${i + 1}</td><td>${tm(c.at)}</td><td class="l">${esc(c.trade)}<span class="n">${esc(c.symbol || "")}</span></td><td>${rsp(c.invested)}</td>
          <td class="${cls(c.net_pnl)}">${rs(c.net_pnl)}<span class="n">${pc(c.pnl_pct)}</span></td><td class="l">${esc(EXIT[c.exit_reason] || c.exit_reason || "")}</td>
          <td><b>${rsp(c.capital)}</b></td><td class="${cls(c.change_pct)}">${pc(c.change_pct)}</td></tr>`).reverse().join("") + `</table></div></details>` : ""}
    </div>`; }).join("") + `</div><p class="sub">Each trade invests ${n0(R.trade_pct)}% of the starting principal (${rsp(R.trade_amount)} ± ${n0(R.amount_tolerance_pct)}%, always below ${rsp(R.trade_amount * (1 + (R.amount_tolerance_pct || 0) / 100))}); a top-up adds up to as much again. No compounding: the size stays the same as the capital moves. The principal is set above (kept over config/btst.json); trade_pct in config/btst.json.</p>`;
}
function drawStats(d){
  const mode = s => {
    if (!s.trades) return `<div class="box mode"><h3>${esc(s.mode.toUpperCase())}</h3><p class="empty">No closed trades yet${s.open_or_failed ? ` · ${s.open_or_failed} open / not traded` : ""}.</p></div>`;
    const k = (label, v, c) => `<div>${label}<b class="${c || ""}">${v}</b></div>`;
    return `<div class="box mode"><h3>${esc(s.mode.toUpperCase())} · ${s.trades} closed trade(s)</h3><div class="kpis">
      ${k("Net P&L", rs(s.net_pnl), cls(s.net_pnl))}${k("Win rate", n2(s.win_rate) + "%")}${k("Wins / losses", s.wins + " / " + s.losses)}
      ${k("Avg per trade", rs(s.avg_pnl), cls(s.avg_pnl))}${k("Avg % of invested", pc(s.avg_pct), cls(s.avg_pct))}${k("Profit factor", s.profit_factor == null ? "–" : n2(s.profit_factor))}
      ${k("Best / worst", rs(s.best) + " / " + rs(s.worst))}${k("Max drawdown", rsp(s.max_drawdown))}${k("Charges", rsp(s.charges))}
      ${k("Target / timed exit", s.target_hits + " / " + s.time_exits)}${k("Averaged / trailed", s.averaged + " / " + (s.trailed || 0))}${k("Invested (sum)", rsp(s.invested_total))}
      ${s.hedges || s.hedge_skipped ? k("Expiry hedges", s.hedges + " closed · " + s.hedge_target_hits + " hit 20×" + (s.hedge_skipped ? " · " + s.hedge_skipped + " not bought" : ""))
        + k("Hedges net", rs(s.hedge_net), cls(s.hedge_net)) + k("BTST + hedges", rs(s.with_hedges_net), cls(s.with_hedges_net)) : ""}
    </div></div>`;
  };
  document.getElementById("stats").innerHTML = `<div class="modes">${(d.stats || []).map(mode).join("")}</div>
    <p class="sub">Trading days with no signal: ${d.no_signal_days || 0}</p>`;
}

function drawSys(d){
  const h = d.health || {}, a = h.angel || {}, p = h.price || d.price || {}, ho = h.holidays || {}, R = d.rules || {};
  const box = (k, v, n) => `<div class="box"><div class="k">${k}</div><div class="v" style="font-size:15px">${v}</div><div class="n">${n || ""}</div></div>`;
  document.getElementById("sys").innerHTML = `<div class="grid">
    ${box("Angel session", a.logged_in_at ? "logged in " + tm(a.logged_in_at) : "–", `${a.logins || 0} login(s) · fresh login daily at ${esc(R.session_refresh_at || "–")}${a.auth_refreshes ? " · " + a.auth_refreshes + " token re-login(s)" : ""}${a.last_error ? " · last error: " + esc(a.last_error) : ""}`)}
    ${box("Live price", p.websocket ? "websocket" : (p.symbol ? "LTP call" : "idle"), p.symbol ? `${esc(p.symbol)} · ${n0(p.ticks)} ticks · ${n0(p.ltp_calls)} LTP calls${p.ws_restarts ? " · " + p.ws_restarts + " restart(s)" : ""}` : "the websocket runs while a trade is open in market hours")}
    ${box("Telegram reader", h.reader || "–", "reads the signal channel (set in .angel.env)")}
    ${box("Holidays", `${ho.known_this_year ?? "–"} this year`, `${esc(ho.source || "")}${(ho.next || []).length ? " · next " + ho.next.map(day).join(", ") : ""}${ho.error ? " · fetch error: " + esc(ho.error) : ""}`)}
    ${box("Sizing", R.trade_amount ? rsp(R.trade_amount) + " ± " + n0(R.amount_tolerance_pct) + "%" : "fixed lots", R.trade_amount ? (R.principal ? n0(R.trade_pct) + "% of the principal " + rsp(R.principal) + " · " : "") + "the most lots below " + rsp(R.trade_amount * (1 + (R.amount_tolerance_pct || 0) / 100)) + " · no compounding" : "")}
  </div>`;
}

function drawMsgs(d){
  const ms = d.messages || [], prev = document.querySelector("details.msgs");
  const wasOpen = prev ? prev.open : true;
  document.getElementById("msgs").innerHTML = !ms.length ? `<p class="empty">Nothing read yet.</p>` :
    `<details class="msgs" ${wasOpen ? "open" : ""}><summary>The last ${ms.length} messages read (${esc(d.window)} IST), newest first</summary><div class="tbl"><table><tr><th>Posted</th><th>Signal?</th><th>Why</th><th>Message</th></tr>` +
    ms.map(m => `<tr><td>${tms(m.date)}</td>
      <td class="l ${m.is_signal ? "up" : "dim"}">${m.is_signal ? "yes (" + esc(m.parsed_by) + ")" : "no"}</td>
      <td class="l">${esc(m.reason)}</td><td class="l"><pre>${esc((m.text || "").slice(0, 300))}</pre></td></tr>`).join("") + `</table></div></details>`;
}

// ── GIFT Nifty, session by session (btst/giftrec.py) ───────────────────────
const hmOf = s => s ? String(s).slice(11, 16) : "–";
const pts = x => !num(x) ? "–" : (x > 0 ? "+" : "") + n2(x) + " pts";
function drawGift(d){
  const g = d.gift_live, el = document.getElementById("giftlive");
  if (!el) return;
  if (!g){ el.innerHTML = ""; return; }
  let h = `<span class="k">GIFT Nifty</span>`;
  if (g.status === "recording")
    h += `<b class="big">${n2(g.last)}</b><b class="${cls(g.change)}">${pts(g.change)}</b>`
      + `<span class="n">session ${g.session} (${hmOf(g.start)}–${hmOf(g.end)}) · since ${n2(g.base)}, ${esc(g.base_from || "")} · high ${n2(g.high)} · low ${n2(g.low)} · price of ${tms(g.at)}, read ${tms(g.read_at)} · ${esc(g.expiry || "")} · ${n0(g.ticks)} prices kept</span>`;
  else if (g.status === "closed")
    h += (num(g.last) ? `<b class="big">${n2(g.last)}</b><b class="${cls(g.change)}">${pts(g.change)}</b><span class="n">session ${g.session} closed at ${hmOf(g.end)}</span>` : `<span class="n">no session on now</span>`)
      + (g.next_open ? `<span class="n">next: session ${g.next_session} at ${tm(g.next_open)}</span>` : "");
  else if (g.status === "no_trading") h += `<span class="n">no trading in session ${g.session} (${hmOf(g.start)}–${hmOf(g.end)}) - the last quote is from ${tms(g.quote_time)}</span>`;
  else if (g.status === "error") h += `<span class="n down">not read: ${esc(g.error || "")} (${tms(g.at)})</span>`;
  else h += `<span class="n">starting…</span>`;
  el.innerHTML = `<div class="gift">${h}</div>`;
}
function giftDay(gs){
  if (!gs.length) return `<p class="empty">GIFT Nifty: no session recorded on this day (recorded from 20 Nov 2026).</p>`;
  return `<div class="tbl"><table><tr><th>GIFT Nifty</th><th>Hours</th><th>Base</th><th>First</th><th>High</th><th>Low</th><th>Last</th><th>Change</th><th>Minutes</th></tr>`
    + gs.map(s => `<tr><td class="l">Session ${s.session}${s.closed ? "" : " · on"}</td><td class="l">${hmOf(s.start)} – ${hmOf(s.end)}</td><td title="${esc(s.base_from || "")}">${n2(s.base)}<span class="n" style="display:block">${esc(s.base_from || "")}</span></td><td>${n2(s.first)}</td><td>${n2(s.high)}</td><td>${n2(s.low)}</td><td>${n2(s.last)}</td><td class="${cls(s.change)}">${pts(s.change)}</td><td>${n0(s.n)}</td></tr>`).join("")
    + `</table></div>`;
}
const GIFT_SCALE = {};
function giftChart(d, id){
  if (!d || d.error) return "";
  const g = d.gift, B = d.bars || [];
  if (!g || !(g.points || []).length) return B.length ? `<div class="chartbox"><p class="empty">GIFT Nifty: nothing recorded over this trade (GIFT is recorded from 20 Nov 2026).</p></div>` : "";
  let P = g.points;
  const lv = LAST && LAST.gift_live;            // the price read every 3 s, between the chart's reloads
  if (lv && lv.status === "recording" && lv.at && (d.recording || {}).status === "recording"){
    const t = Date.parse(lv.at); if (t > P[P.length - 1].t) P = P.concat([{t, p: lv.last, chg: lv.change, s: lv.session}]); }
  const W = 1000, L = 56, R = 56, T = 12, GH = 130, GAP = 24, QH = 110, BOT = 22, H = T + GH + GAP + QH + BOT;
  const t0 = Math.min(P[0].t, B.length ? B[0].t : P[0].t), t1 = Math.max(P[P.length - 1].t, B.length ? B[B.length - 1].t : P[P.length - 1].t);
  const X = t => L + (t - t0) / Math.max(1, t1 - t0) * (W - L - R);
  GIFT_SCALE[id] = {t0, t1, L, R, W};
  const gm = Math.max(10, ...P.map(p => Math.abs(p.chg))) * 1.08;
  const GY = v => T + (gm - v) / (2 * gm) * GH;
  const P0 = T + GH + GAP, pnl = b => b.open ? b.pnl : b.hold_pnl;
  const pv = B.map(pnl).filter(num);
  let plo = Math.min(0, ...pv), phi = Math.max(0, ...pv); if (plo === phi){ plo -= 1; phi += 1; }
  const PY = v => P0 + (phi - v) / (phi - plo) * QH;
  const segs = (arr, key, brk) => { const out = []; let cur = [];
    arr.forEach((a, i) => { if (i && brk(arr[i - 1], a) && cur.length){ out.push(cur); cur = []; } cur.push(a); }); if (cur.length) out.push(cur); return out; };
  const poly = (pts_, style) => `<polyline fill="none" ${style} points="${pts_.join(" ")}"/>`;
  let svg = `<svg viewBox="0 0 ${W} ${H}" onmousemove="giftHover(evt,'${esc(id)}')" role="img" aria-label="GIFT Nifty points since each session's base, and the trade's P&L">`;
  (g.sessions || []).forEach(s => { const a = Math.max(t0, Date.parse(s.start)), b = Math.min(t1, Date.parse(s.end));
    if (b > a) svg += `<rect x="${X(a).toFixed(1)}" y="${T}" width="${(X(b) - X(a)).toFixed(1)}" height="${GH}" fill="var(--track)" opacity=".45"/>`
      + (X(b) - X(a) > 170 ? `<text x="${(X(a) + 3).toFixed(1)}" y="${T + 10}">S${s.session} ${hmOf(s.start)}–${hmOf(s.end)} · from ${n2(s.base)}</text>`
         : `<title>session ${s.session} ${hmOf(s.start)}–${hmOf(s.end)} · from ${n2(s.base)}</title>`); });
  // the time axis: a label at each day's first point, the hours every 3
  const dayOf = t => new Date(t).toLocaleDateString("en-GB", {timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short"});
  let prevDay = dayOf(t0);
  svg += `<text x="${L}" y="${H - 6}">${esc(prevDay)}</text>`;
  const IST_MS = 19800000, ticks = [];       // whole IST hours (a whole UTC hour is half past in India)
  for (let t = Math.ceil((t0 + IST_MS) / 3600000) * 3600000 - IST_MS; t <= t1; t += 3600000) if (X(t) - L > 70) ticks.push(t);
  ticks.forEach(t => { const dt = new Date(t), hh = +dt.toLocaleString("en-GB", {timeZone: "Asia/Kolkata", hour: "2-digit", hour12: false});
    const dd = dt.toLocaleDateString("en-GB", {timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short"});
    if (dd !== prevDay && hh < 3){ prevDay = dd; svg += `<line x1="${X(t)}" x2="${X(t)}" y1="${T}" y2="${P0 + QH}" stroke="var(--hair)" stroke-dasharray="3 3"/><text x="${X(t) + 3}" y="${H - 6}">${esc(dd)}</text>`; }
    else if (hh % 3 === 0) svg += `<text x="${X(t)}" y="${H - 6}" text-anchor="middle">${String(hh).padStart(2, "0")}:00</text>`; });
  // GIFT panel
  svg += `<line x1="${L}" x2="${W - R}" y1="${GY(0)}" y2="${GY(0)}" stroke="var(--rule)"/><text x="${L - 4}" y="${GY(0) + 3}" text-anchor="end">0</text>`
    + `<text x="${L - 4}" y="${GY(gm / 1.08) + 3}" text-anchor="end">+${n0(gm / 1.08)}</text><text x="${L - 4}" y="${GY(-gm / 1.08) + 3}" text-anchor="end">−${n0(gm / 1.08)}</text>`;
  segs(P, "chg", (a, b) => a.s !== b.s || b.t - a.t > 5 * 60000).forEach(sg => { svg += poly(sg.map(p => `${X(p.t).toFixed(1)},${GY(p.chg).toFixed(1)}`), `stroke="#3366cc" stroke-width="1.5"`); });
  const lp = P[P.length - 1];
  svg += `<text x="${W - R + 4}" y="${GY(lp.chg) + 3}" style="fill:#3366cc">${lp.chg > 0 ? "+" : ""}${n0(lp.chg)}</text>`;
  // P&L panel: while open, then what holding on would have made
  svg += `<line x1="${L}" x2="${W - R}" y1="${PY(0)}" y2="${PY(0)}" stroke="var(--rule)"/><text x="${L - 4}" y="${PY(0) + 3}" text-anchor="end">₹0</text>`
    + (Math.abs(PY(phi) - PY(0)) > 12 ? `<text x="${L - 4}" y="${P0 + 8}" text-anchor="end">${rs(phi)}</text>` : "")
    + (Math.abs(PY(plo) - PY(0)) > 12 ? `<text x="${L - 4}" y="${P0 + QH}" text-anchor="end">${rs(plo)}</text>` : "");
  const Bv = B.filter(b => num(pnl(b)));
  segs(Bv, "pnl", (a, b) => b.t - a.t > 5 * 60000 || a.open !== b.open).forEach(sg => {
    svg += poly(sg.map(b => `${X(b.t + 30000).toFixed(1)},${PY(pnl(b)).toFixed(1)}`), sg[0].open ? `stroke="var(--ink)" stroke-width="1.4"` : `stroke="var(--dim)" stroke-width="1.2" stroke-dasharray="2 3"`); });
  if (d.exit && d.exit.t) svg += `<line x1="${X(d.exit.t)}" x2="${X(d.exit.t)}" y1="${P0}" y2="${P0 + QH}" stroke="var(--dim)" stroke-dasharray="4 3"/><text x="${X(d.exit.t) + 3}" y="${P0 + 10}">exit ${rs(d.exit.net_pnl)}</text>`;
  svg += `<line class="gcur" x1="0" x2="0" y1="${T}" y2="${P0 + QH}" stroke="var(--dim)" style="display:none"/></svg>`;
  return `<div class="chartbox"><div class="legend"><span><b style="color:#3366cc">—</b> GIFT Nifty, points since its session's base (Moneycontrol's previous close)</span><span><b style="color:var(--ink)">—</b> P&L while open</span><span>· · if held, after the exit</span>${num(g.at_buy) ? `<span style="margin-left:auto">GIFT at the buy ${n2(g.at_buy)}</span>` : ""}</div>${P[0].t - t0 > 3 * 3600000 ? `<p class="sub" style="margin:0 0 4px">GIFT Nifty recorded from ${esc(tm(new Date(P[0].t + 19800000).toISOString().slice(0, 16)))} only (the recording began on 20 Nov 2026, 13:45) - the line starts there.</p>` : ""}${svg}<div class="readout gread"></div></div>`;
}
function giftHover(evt, id){
  const d = CHARTS[id], sc = GIFT_SCALE[id], svg = evt.currentTarget; if (!d || !sc || !d.gift) return;
  const r = svg.getBoundingClientRect(), x = (evt.clientX - r.left) / r.width * sc.W;
  const t = Math.max(sc.t0, Math.min(sc.t1, sc.t0 + (x - sc.L) / (sc.W - sc.L - sc.R) * (sc.t1 - sc.t0)));
  const P = d.gift.points; let p = null; for (const q of P){ if (q.t <= t) p = q; else break; }
  let b = null; for (const q of d.bars || []){ if (q.t <= t) b = q; else break; }
  const out = svg.parentNode.querySelector(".gread"), when = new Date(t).toLocaleString("en-GB", {timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false});
  const sinceBuy = p && num(d.gift.at_buy) ? p.p - d.gift.at_buy : null, v = b ? (b.open ? b.pnl : b.hold_pnl) : null;
  if (out) out.innerHTML = `${esc(when)}` + (p ? ` · GIFT <b>${n2(p.p)}</b> <b class="${cls(p.chg)}">${pts(p.chg)}</b> in session ${p.s}` + (num(sinceBuy) ? ` · <span class="${cls(sinceBuy)}">${pts(sinceBuy)}</span> since the buy` : "") : "")
    + (b ? ` · ${b.open ? "P&L" : "if held"} <b class="${cls(v)}">${rs(v)}</b> (option ${n2(b.c)})` : "");
  const cx = sc.L + (t - sc.t0) / Math.max(1, sc.t1 - sc.t0) * (sc.W - sc.L - sc.R);
  const cur = svg.querySelector(".gcur"); if (cur){ cur.setAttribute("x1", cx); cur.setAttribute("x2", cx); cur.style.display = ""; }
}

async function tick(){
  try{
    const d = await (await fetch("/api/state")).json();
    LAST = d;
    if (HIST.open && HIST.data) (HIST.data.jobs || []).forEach(j => { if (j.position) loadChart(j.job_id); });
    drawHead(d); drawGift(d); drawPair(d); drawOpen(d); drawCapital(d); drawTrades(d); drawTopups(d); drawHedges(d); drawStats(d); drawSys(d); drawMsgs(d);
  }catch(e){ document.getElementById("chips").innerHTML = `<span class="chip bad"><i></i>disconnected</span>`; }
}
tick(); setInterval(tick, 3000);
// GIFT Nifty every second: the tile, and the price the next redraw puts at the end of a trade's GIFT line
async function giftTick(){
  if (document.hidden || !LAST) return;
  try{ const g = await (await fetch("/api/gift")).json(); if (g && g.status){ LAST.gift_live = g; drawGift(LAST); } }catch(e){}
}
setInterval(giftTick, 1000);
</script>
"""


LOGS_PAGE = r"""<!DOCTYPE html>
<meta charset="utf-8">
<title>BTST Log</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root{--ink:#202122;--dim:#54595d;--rule:#a2a9b1;--hair:#c8ccd1;--bg:#fff;--panel:#f8f9fa;--up:#14866d;--down:#d33;--warn:#b07d00;--trade:#3366cc}
  @media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--ink:#e8e6e3;--dim:#9aa0a6;--rule:#3a3f44;--hair:#33383d;--bg:#14181c;--panel:#1b2025;--up:#3ecf9c;--down:#ff6b6b;--warn:#f0c24a;--trade:#7aa7ff}}
  :root[data-theme="dark"]{--ink:#e8e6e3;--dim:#9aa0a6;--rule:#3a3f44;--hair:#33383d;--bg:#14181c;--panel:#1b2025;--up:#3ecf9c;--down:#ff6b6b;--warn:#f0c24a;--trade:#7aa7ff}
  *{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 -apple-system,"Segoe UI",Roboto,sans-serif}
  .wrap{max-width:1280px;margin:0 auto;padding:18px 16px 60px}
  h1{font-family:Georgia,serif;font-weight:400;font-size:26px;margin:0}
  .head{display:flex;justify-content:space-between;align-items:flex-end;gap:10px;flex-wrap:wrap;border-bottom:1px solid var(--rule);padding-bottom:6px}
  .sub{color:var(--dim);font-size:13px;margin:6px 0}
  .bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0;position:sticky;top:0;background:var(--bg);padding:6px 0;border-bottom:1px solid var(--hair)}
  .btn,input,select{border:1px solid var(--hair);background:var(--panel);color:var(--ink);padding:5px 10px;font:inherit;font-size:13px}
  .btn{cursor:pointer;text-decoration:none} .btn.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
  input[type=search]{min-width:200px;flex:1}
  .row{display:grid;grid-template-columns:150px 54px 78px 1fr;gap:8px;padding:3px 4px;border-bottom:1px solid var(--hair);font:12.5px/1.45 ui-monospace,Menlo,monospace}
  .row:hover{background:var(--panel)} .t{color:var(--dim)} .a{color:var(--dim);overflow:hidden;text-overflow:ellipsis}
  .x{white-space:pre-wrap;word-break:break-word}
  .ERROR .lv,.ERROR .x{color:var(--down)} .WARN .lv{color:var(--warn)} .TRADE .lv{color:var(--trade)} .INFO .lv{color:var(--dim)}
  .ERROR{background:color-mix(in srgb,var(--down) 7%,transparent)} .TRADE .x{font-weight:600}
  .empty{color:var(--dim);padding:20px 0}
  .fab{position:fixed;right:16px;bottom:16px;z-index:20;padding:10px 16px;font-size:14px;box-shadow:0 2px 10px rgba(0,0,0,.25)}
  .fab[hidden]{display:none}
  @media (max-width:640px){.row{grid-template-columns:1fr;gap:0;padding:6px 4px}.row .t:after{content:""}}
</style>
<div class="wrap">
  <div class="head"><h1>BTST Log</h1><a class="btn" href="/" title="back to the BTST Desk">🏠 Home</a></div>
  <a class="btn fab" id="fab" href="/" title="back to the BTST Desk" hidden>🏠 Home</a>
  <p class="sub">Every step of the desk, newest first. <b>No trade today?</b> Pick <i>Signals</i>: each channel message
  read in the scan window and why it was or was not a signal, then why a signal was not traded. <i>Problems</i> shows the warnings
  and errors (Telegram reader down, Angel login, refused orders).</p>
  <div class="bar">
    <span id="groups"></span>
    <input type="search" id="q" placeholder="search (job id, symbol, word…)">
    <input type="date" id="day" title="only this day">
    <select id="limit"><option>200</option><option selected>500</option><option>1000</option><option>3000</option></select>
    <label class="sub"><input type="checkbox" id="auto" checked> auto-refresh</label>
    <button class="btn" onclick="load()">Refresh</button>
  </div>
  <p class="sub" id="meta">loading…</p>
  <div id="rows"></div>
</div>
<script>
const esc = s => String(s ?? "").replace(/[<>&]/g, c => ({"<":"&lt;",">":"&gt;","&":"&amp;"}[c]));
const GROUPS = [["", "All"], ["errors", "Problems"], ["signals", "Signals"], ["trades", "Trades"], ["ai", "AI"]];
const P = new URLSearchParams(location.search);
let group = P.get("group") || "";
document.getElementById("q").value = P.get("q") || "";
document.getElementById("day").value = P.get("day") || "";
if (P.get("limit")) document.getElementById("limit").value = P.get("limit");
function drawGroups(){
  document.getElementById("groups").innerHTML = GROUPS.map(([g, label]) =>
    `<button class="btn ${g === group ? "on" : ""}" onclick="group='${g}';load()">${label}</button>`).join(" ");
}
let seq = 0;
async function load(){
  drawGroups();
  const q = document.getElementById("q").value.trim(), day = document.getElementById("day").value,
        limit = document.getElementById("limit").value;
  const u = new URLSearchParams();
  if (group) u.set("group", group); if (q) u.set("q", q); if (day) u.set("day", day); u.set("limit", limit);
  history.replaceState(null, "", "/logs?" + u.toString());
  const my = ++seq;
  try{
    const d = await (await fetch("/api/logs?" + u.toString())).json();
    if (my !== seq) return;
    if (d.error) throw new Error(d.error);
    const c = d.counts || {};
    document.getElementById("meta").textContent = `${d.lines.length} line(s) from ${d.source}` +
      (day ? ` on ${day}` : "") + ` · in view: ${c.ERROR || 0} error(s), ${c.WARN || 0} warning(s), ${c.TRADE || 0} trade line(s) · ${d.now} IST`;
    document.getElementById("rows").innerHTML = !d.lines.length ? `<p class="empty">Nothing logged for this filter.</p>` :
      d.lines.map(r => `<div class="row ${esc(r.level)}"><span class="t">${esc(r.at || "–")}</span><span class="lv">${esc(r.level)}</span>
        <span class="a" title="${esc(r.area)}">${esc(r.area)}</span><span class="x">${esc(r.text)}</span></div>`).join("");
  }catch(e){ document.getElementById("meta").textContent = "could not load the log: " + e; }
}
let typing;
document.getElementById("q").addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(load, 300); });
for (const id of ["day", "limit"]) document.getElementById(id).addEventListener("change", load);
setInterval(() => { if (document.getElementById("auto").checked && !getSelection().toString()) load(); }, 5000);
window.addEventListener("scroll", () => { document.getElementById("fab").hidden = window.scrollY < 200; }, {passive: true});
load();
</script>
"""


ZH_PAGE = r"""<!DOCTYPE html>
<meta charset="utf-8">
<title>Zero Hero</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root{--ink:#202122;--dim:#54595d;--rule:#a2a9b1;--hair:#c8ccd1;--bg:#fff;--panel:#f8f9fa;--surface:#fff;--track:#eaecf0;
        --link:#3366cc;--up:#14866d;--down:#d33;--warn:#b07d00;--upbg:#e8f5f0;--downbg:#fdecec;--warnbg:#fff6dd}
  @media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--ink:#e8e6e3;--dim:#9aa0a6;--rule:#3a3f44;--hair:#33383d;--bg:#14181c;--panel:#1b2025;--surface:#20262b;--track:#2a2f35;--link:#8ab4f8;--up:#3ecf9c;--down:#ff6b6b;--warn:#f0c24a;--upbg:#14302a;--downbg:#2a1616;--warnbg:#2c2614}}
  :root[data-theme="dark"]{--ink:#e8e6e3;--dim:#9aa0a6;--rule:#3a3f44;--hair:#33383d;--bg:#14181c;--panel:#1b2025;--surface:#20262b;--track:#2a2f35;--link:#8ab4f8;--up:#3ecf9c;--down:#ff6b6b;--warn:#f0c24a;--upbg:#14302a;--downbg:#2a1616;--warnbg:#2c2614}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 -apple-system,"Segoe UI",Roboto,"Helvetica Neue",sans-serif;font-variant-numeric:tabular-nums}
  .wrap{max-width:1100px;margin:0 auto;padding:22px 16px 60px}
  h1{font-family:Georgia,"Times New Roman",serif;font-weight:400;font-size:28px;margin:0}
  h2{font-family:Georgia,"Times New Roman",serif;font-weight:400;font-size:20px;margin:28px 0 10px;padding-bottom:4px;border-bottom:1px solid var(--rule)}
  h3{margin:0;font-size:15px;font-weight:600}
  .head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;border-bottom:1px solid var(--rule);padding-bottom:8px}
  .head .right{display:flex;gap:8px;align-items:center}
  .btn{border:1px solid var(--hair);background:var(--surface);color:var(--ink);padding:6px 12px;font:inherit;font-size:13px;cursor:pointer;border-radius:2px;text-decoration:none;display:inline-block}
  .btn:hover{background:var(--panel)}
  .sub{color:var(--dim);font-size:13px;margin:6px 0}
  .chips{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 2px;align-items:center}
  .chip{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--hair);background:var(--surface);padding:1px 9px;font-size:12px;border-radius:12px;white-space:nowrap}
  .chip i{width:7px;height:7px;border-radius:50%;background:var(--dim);display:inline-block}
  .chip.ok i{background:var(--up)} .chip.bad i{background:var(--down)} .chip.mid i{background:var(--warn)}
  .note{margin:10px 0 0;padding:8px 11px;background:var(--panel);border-left:3px solid var(--link);font-size:14px}
  .note.bad{border-left-color:var(--down);background:var(--downbg)}
  .grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
  .box{border:1px solid var(--hair);background:var(--surface);padding:9px 11px;min-width:0}
  .k{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:var(--dim)}
  .v{font-size:18px;margin-top:2px;overflow-wrap:anywhere}
  .n{font-size:12px;color:var(--dim)}
  .sides{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr));margin-top:12px}
  .side{border:1px solid var(--hair);background:var(--panel);padding:12px 14px;min-width:0}
  .side.lit{border-color:var(--warn)} .side.hero{border-color:var(--up);box-shadow:0 0 0 1px var(--up) inset}
  .sidehead{display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap}
  .score{font-size:30px;font-weight:600;line-height:1.1}
  .score small{font-size:14px;color:var(--dim);font-weight:400}
  .lvl{font-size:12px;font-weight:600;padding:1px 8px;border-radius:9px;border:1px solid var(--hair);color:var(--dim);background:var(--surface)}
  .lvl.watch{color:var(--warn);border-color:var(--warn);background:var(--warnbg)} .lvl.hero{color:var(--up);border-color:var(--up);background:var(--upbg)}
  .meter{position:relative;height:10px;background:var(--track);border:1px solid var(--hair);margin:10px 0 20px}
  .meter>b{position:absolute;top:0;bottom:0;left:0;background:var(--dim)}
  .meter>b.watch{background:var(--warn)} .meter>b.hero{background:var(--up)}
  .meter .mk{position:absolute;top:-3px;bottom:-3px;width:2px;background:var(--ink)}
  .meter .ml{position:absolute;top:12px;font-size:10px;color:var(--dim);transform:translateX(-50%);white-space:nowrap}
  .trig{list-style:none;margin:0;padding:0;font-size:13px}
  .trig li{display:flex;gap:8px;align-items:baseline;padding:2px 0;color:var(--dim)}
  .trig li i{flex:none;width:9px;height:9px;border-radius:50%;border:1px solid var(--dim);display:inline-block;transform:translateY(1px)}
  .trig li.on{color:var(--ink);font-weight:600} .trig li.on i{background:var(--up);border-color:var(--up)}
  .trig .pts{margin-left:auto;font-size:11px;color:var(--dim);font-weight:400}
  .tbl{overflow-x:auto;margin-top:8px}
  table{border-collapse:collapse;width:100%;font-size:13px}
  th,td{border:1px solid var(--hair);padding:5px 8px;text-align:right;white-space:nowrap}
  th{background:var(--surface);text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim);font-weight:600}
  td:first-child,th:first-child{text-align:left} td.l{text-align:left}
  .up{color:var(--up)} .down{color:var(--down)} .warn{color:var(--warn)} .dim{color:var(--dim)}
  .pos{margin-top:12px;border:1px solid var(--up);background:var(--upbg);padding:9px 12px;font-size:14px}
  .alerts{border-top:1px solid var(--hair)}
  .al{display:grid;grid-template-columns:62px 96px 1fr;gap:8px;padding:6px 4px;border-bottom:1px solid var(--hair);font-size:13px}
  .al .t{color:var(--dim)} .al .x{overflow-wrap:anywhere}
  .tag{display:inline-block;font-size:11px;padding:0 7px;border-radius:9px;border:1px solid var(--hair);color:var(--dim);white-space:nowrap;font-weight:600}
  .tag.hero{color:var(--up);border-color:var(--up);background:var(--upbg)} .tag.watch{color:var(--warn);border-color:var(--warn);background:var(--warnbg)}
  .tag.exit{color:var(--down);border-color:var(--down);background:var(--downbg)}
  .empty{color:var(--dim);font-style:italic;padding:6px 0}
  details{margin-top:24px;border:1px solid var(--hair);background:var(--panel);padding:8px 12px}
  details summary{cursor:pointer;font-weight:600}
  details li{margin:3px 0}
  @media (max-width:640px){.al{grid-template-columns:52px 1fr}.al .x{grid-column:1 / -1}.score{font-size:26px}
    .side{padding:10px}th,td{padding:4px 5px}th{letter-spacing:0}}
</style>
<script>
(function(){
  var KEY = "btst-theme";
  function dark(){ var t = document.documentElement.getAttribute("data-theme");
    return t === "dark" || (t !== "light" && matchMedia("(prefers-color-scheme: dark)").matches); }
  var saved = null; try{ saved = localStorage.getItem(KEY); }catch(e){}
  if (saved === "dark" || saved === "light") document.documentElement.setAttribute("data-theme", saved);
  window.toggleTheme = function(){ var next = dark() ? "light" : "dark";
    try{ localStorage.setItem(KEY, next); }catch(e){}
    document.documentElement.setAttribute("data-theme", next); paintTheme(); };
  window.paintTheme = function(){ var b = document.getElementById("themeBtn"); if (b) b.textContent = dark() ? "☀️" : "🌙"; };
  window.addEventListener("DOMContentLoaded", paintTheme);
})();
</script>
<div class="wrap">
  <div class="head">
    <h1>⚡ Zero Hero</h1>
    <div class="right"><a class="btn" href="/" title="back to the BTST Desk">🏠 Desk</a>
      <button class="btn" id="themeBtn" onclick="toggleTheme()" title="Dark / light">🌙</button></div>
  </div>
  <p class="sub">On expiry day it watches the option chain of the index that expires (NIFTY or SENSEX) and calls out a
  cheap far-out option that can run many times over. <b>Alerts only - it never buys or sells.</b></p>
  <div class="chips" id="chips"><span class="chip">loading…</span></div>
  <div id="note"></div>
  <div id="runs"></div>
  <h2>Next expiries</h2>
  <div class="tbl" id="next"></div>
  <details>
    <summary>How to read it</summary>
    <ul>
      <li>Every look scores both sides out of <b>8</b>: <b>CE</b> (calls) for a sharp move up, <b>PE</b> (puts) for a sharp move down.</li>
      <li><b>T1 Move beats the straddle</b> (2): the index has moved 1.5× what the ATM straddle priced since 09:20 / 12:00 (or 2× in the last 30 min).</li>
      <li><b>T2 OI wall broken</b> (1): the index went past the strike with the most open interest and stayed there.</li>
      <li><b>T3 Writers covering</b> (1): that wall's open interest fell 7% from its high - option sellers running.</li>
      <li><b>T4 Cheap strike igniting</b> (2): a cheap OTM option doubled off its 20-minute low on a volume burst.</li>
      <li><b>T5 Buyers on the book</b> (1): 1.5× more quantity bid than offered on the suggested strike.</li>
      <li><b>T6 Volatility expanding</b> (1): the straddle is pricing more movement than at the anchor, or the index moves more than priced.</li>
      <li><b class="warn">WATCH</b> at 4+ with T1 or T2. <b class="up">HERO ALERT</b> at 5+ only with T1 and T6 and (T2 or T4), between <span id="hwin">10:30 and 14:55</span>.</li>
      <li>After a HERO ALERT it follows the first suggested strike on paper: <i>book half</i> at 3×, <i>trail exit</i> when it falls to half its peak (after 2×), <i>time stop</i> at 15:10, <i>move failing</i> when the index is back inside the wall.</li>
      <li>Suggested strikes: the one nearest the target premium (₹2.5 NIFTY, ₹4 SENSEX), the first past the OI wall, and the one igniting. <i>ITM chance</i> is the model's chance it ends in the money.</li>
      <li>From 7 Dec 2026 expiring index options stop at 15:30 and settle on the 15:00-15:30 average, so nothing new is alerted after 14:55.</li>
    </ul>
  </details>
</div>
<script>
const esc = s => String(s ?? "").replace(/[<>&"]/g, c => ({"<":"&lt;",">":"&gt;","&":"&amp;",'"':"&quot;"}[c]));
const num = x => x != null && x !== "" && !isNaN(x);
const n0 = x => !num(x) ? "–" : Number(x).toLocaleString("en-IN", {maximumFractionDigits: 0});
const n2 = x => !num(x) ? "–" : Number(x).toLocaleString("en-IN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const sg = x => !num(x) ? "–" : (x > 0 ? "+" : "") + Number(x).toFixed(2);
const MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
const DOW = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
const day = s => { if (!s) return "–"; const d = new Date(s.slice(0, 10) + "T12:00:00Z"); return `${DOW[d.getUTCDay()]} ${d.getUTCDate()} ${MON[d.getUTCMonth()]}`; };
const PHASE = {scanning: ["Scanning", "ok"], waiting: ["Waiting", "mid"], no_expiry: ["No expiry today", ""],
  done: ["Done for the day", ""], off: ["Off", "bad"], error: ["Error", "bad"], starting: ["Starting", "mid"]};
const TRIG = [["T1", "Move beats the straddle", 2], ["T2", "OI wall broken", 1], ["T3", "Writers covering", 1],
  ["T4", "Cheap strike igniting", 2], ["T5", "Buyers on the book", 1], ["T6", "Volatility expanding", 1]];
const chip = (txt, st, title) => `<span class="chip ${st || ""}" title="${esc(title || "")}"><i></i>${esc(txt)}</span>`;

function sideCard(side, s, R){
  const sc = s.score || 0, lvl = sc >= R.hero ? "hero" : (sc >= R.watch ? "watch" : "");
  const pct = x => (100 * x / R.max_score).toFixed(1) + "%";
  const wall = s.broken ? `Broken OI wall <b>${n0(s.broken[0])}</b> at ${esc(String(s.broken[1]).slice(0, 5))}` : (num(s.wall) ? `OI wall at <b>${n0(s.wall)}</b>` : "No OI wall in range");
  const cands = (s.cands || []).map(c => `<tr><td><b>${n0(c.strike)} ${side}</b></td><td>₹${n2(c.ltp)}</td><td>₹${n2(c.low20)}</td>
    <td>${Number(c.dist_straddles).toFixed(1)}×</td><td>${(100 * c.p_itm).toFixed(0)}%</td><td>₹${n0(c.lot_cost)}</td></tr>`).join("");
  return `<div class="side ${lvl === "hero" ? "hero" : (lvl ? "lit" : "")}">
    <div class="sidehead"><h3>${side === "CE" ? "CALLS (CE) · a move up" : "PUTS (PE) · a move down"}</h3>
      <span class="lvl ${lvl}">${lvl === "hero" ? "HERO level" : (lvl === "watch" ? "WATCH level" : "quiet")}</span></div>
    <div class="score">${sc}<small> / ${R.max_score}</small></div>
    <div class="meter"><b class="${lvl}" style="width:${pct(Math.min(sc, R.max_score))}"></b>
      <span class="mk" style="left:${pct(R.watch)}"></span><span class="ml" style="left:${pct(R.watch)}">watch ${R.watch}</span>
      <span class="mk" style="left:${pct(R.hero)}"></span><span class="ml" style="left:${pct(R.hero)}">hero ${R.hero}</span></div>
    <ul class="trig">${TRIG.map(([k, name, p]) => `<li class="${(s.trig || {})[k] ? "on" : ""}"><i></i>${k} ${name}<span class="pts">${p} pt${p > 1 ? "s" : ""}</span></li>`).join("")}</ul>
    <p class="sub">${wall} · move vs straddle this way ${sg(s.r_side)}</p>
    <div class="k" style="margin-top:6px">Suggested strikes</div>
    ${cands ? `<div class="tbl"><table><tr><th>Strike</th><th>LTP</th><th title="its lowest price in the last 20 minutes">20m low</th><th title="how far from the index, in ATM straddles">Away</th><th title="the model's chance it ends in the money">ITM</th><th>1 lot</th></tr>${cands}</table></div>`
            : `<p class="empty">No OTM strike priced yet.</p>`}
  </div>`;
}

function runCard(r, R){
  const nw = r.now, a = r.anchors || {};
  const anc = Object.keys(a).map(k => `${k.slice(0, 5)} ${n0(a[k].spot)}`).join(" · ");
  let h = `<h2>${esc(r.index)} · expiry ${esc(day(r.date))}</h2>`;
  h += `<div class="grid">
    <div class="box"><div class="k">${esc(r.index)} now</div><div class="v">${nw ? n2(nw.spot) : "–"}</div><div class="n">${nw ? "at " + esc(nw.t) : "no look yet"}</div></div>
    <div class="box"><div class="k">ATM straddle</div><div class="v">${nw ? "₹" + n2(nw.straddle) : "–"}</div><div class="n">the move the market prices to the close</div></div>
    <div class="box"><div class="k">Move vs straddle</div><div class="v">${nw ? sg(nw.r_anchor) : "–"}</div><div class="n">last 30 min ${nw ? sg(nw.r30) : "–"} · anchors ${esc(anc || "09:20, 12:00")}</div></div>
    <div class="box"><div class="k">Volatility</div><div class="v">${nw ? "IV ×" + Number(nw.iv_ratio).toFixed(2) : "–"}</div><div class="n">realised ×${nw ? Number(nw.rv_ratio).toFixed(2) : "–"} of priced (30 min)</div></div>
    <div class="box"><div class="k">Looks</div><div class="v">${n0(r.looks)}</div><div class="n">${r.last_at ? "last " + esc(r.last_at.slice(11, 19)) : "none yet"}${r.replayed ? ` · ${n0(r.replayed)} played back after a restart` : ""}</div></div>
    <div class="box"><div class="k">Strikes watched</div><div class="v">${r.strikes ? n0(r.strikes[0]) + "–" + n0(r.strikes[1]) : "–"}</div><div class="n">${n0(r.legs)} options · lot ${n0(r.lot)}</div></div>
  </div>`;
  if (r.errors) h += `<div class="note bad">${n0(r.errors)} look(s) failed - last: ${esc(r.last_error)}</div>`;
  if (r.sides) h += `<div class="sides">${sideCard("CE", r.sides.CE, R)}${sideCard("PE", r.sides.PE, R)}</div>`;
  else h += `<p class="empty">The scores appear after the first look at 09:15.</p>`;
  const p = r.position;
  if (p){
    const st = p.done ? "closed" : (p.half ? "half booked, the rest running" : "running");
    h += `<div class="pos"><b>Followed on paper after the HERO ALERT:</b> ${n0(p.strike)} ${esc(p.side)} · alert price ₹${n2(p.entry)} · peak ₹${n2(p.peak)} (${num(p.entry) && p.entry > 0 ? (p.peak / p.entry).toFixed(1) + "×" : "–"}) · ${st}${p.time_stop ? " · time stop said" : ""}</div>`;
  }
  const al = r.alerts || [];
  h += `<h2>Alerts</h2>` + (!al.length ? `<p class="empty">No alert yet${r.looks ? " - a WATCH needs a score of " + R.watch + "+ with T1 or T2" : ""}.</p>` :
    `<div class="alerts">${al.map(x => {
      const c = x.level === "HERO ALERT" ? "hero" : (x.level === "WATCH" ? "watch" : (x.level === "EXIT" ? "exit" : ""));
      return `<div class="al"><span class="t">${esc((x.at || "").slice(11, 16))}</span><span><span class="tag ${c}">${esc(x.level)}</span></span><span class="x">${esc(x.text)}</span></div>`;
    }).join("")}</div>`);
  return h;
}

async function load(){
  let d;
  try{ d = await (await fetch("/api/zerohero")).json(); }
  catch(e){ document.getElementById("chips").innerHTML = chip("disconnected", "bad"); return; }
  const R = d.rules || {watch: 4, hero: 5, max_score: 8, hero_after: "10:30", hero_until: "14:55"};
  const ph = PHASE[d.phase] || [d.phase || "–", ""];
  document.getElementById("hwin").textContent = `${R.hero_after} and ${R.hero_until}`;
  document.getElementById("chips").innerHTML = chip(ph[0], ph[1], d.note)
    + (d.interval ? chip(`a look every ${d.interval} s`, "") : "")
    + (d.band_pct ? chip(`strikes within ±${d.band_pct}% of the index`, "") : "")
    + chip("Telegram " + (d.telegram ? "on" : "off"), d.telegram ? "ok" : "", d.telegram ? "HERO and EXIT go to the alert channel" : "alerts on this page and in the desk's log only")
    + chip(`${day(d.now)} ${(d.now || "").slice(11, 19)} IST`, "");
  document.getElementById("note").innerHTML = (d.note ? `<div class="note">${esc(d.note)}</div>` : "")
    + (d.error ? `<div class="note bad">${esc(d.error)}</div>` : "");
  document.getElementById("runs").innerHTML = (d.runs || []).map(r => runCard(r, R)).join("");
  const nx = d.next || [];
  document.getElementById("next").innerHTML = !nx.length ? `<p class="empty">${d.phase === "waiting" ? "Read at 09:00." : "–"}</p>` :
    `<table><tr><th>Index</th><th>Expiry</th><th>Lot</th><th>Scan</th></tr>${nx.map(x =>
      `<tr><td><b>${esc(x.index)}</b></td><td class="l">${esc(day(x.date))}${x.today ? ' <b class="up">today</b>' : ""}</td><td>${n0(x.lot)}</td>
       <td class="l">${x.today ? "today 09:15–15:30" : "that day 09:15–15:30, by itself"}</td></tr>`).join("")}</table>`;
}
load(); setInterval(() => { if (!document.hidden) load(); }, 5000);
</script>
"""


def state(strategy, store, book=None):
    s = strategy.status()
    jobs = store.recent_jobs(1000)
    s["stats"] = [stats.summary(jobs, "live"), stats.summary(jobs, "paper")]
    quiet = store.recent_days()
    s["days"] = stats.by_day(jobs, quiet)
    by_id = {j.get("job_id"): j for j in jobs}
    for row in s["days"]:                           # a recording still running: max profit / loss so far
        j = by_id.get(row.get("job_id"))
        if j and (j.get("recording") or {}).get("status") == "recording" and hasattr(strategy, "extremes"):
            try:
                row["extremes"] = strategy.extremes(j) or row.get("extremes")
            except Exception:
                pass
    s["no_signal_days"] = sum(1 for r in s["days"] if not r.get("job_id"))
    zh = getattr(strategy, "zero_hero", None)
    if zh is not None:
        try:
            s["zerohero"] = zh.summary()
        except Exception as e:
            s["zerohero"] = {"phase": "error", "note": repr(e)[:120]}
    principal = float((s.get("rules") or {}).get("principal") or 0)
    s["capital"] = [stats.capital(jobs, principal, "live"), stats.capital(jobs, principal, "paper")] if principal else []
    if book is not None:
        try:
            s["log_problems_today"] = len(book.lines(limit=500, group="errors", scan=4000,
                                                     day=now_ist().date().isoformat())[0])
        except Exception:
            s["log_problems_today"] = None
    return s


def logs(book, query):
    """/api/logs: the log after the page's filters, newest first."""
    one = lambda k, d="": (query.get(k) or [d])[0].strip()
    try:
        limit = max(1, min(5000, int(one("limit", "500"))))
    except ValueError:
        limit = 500
    group = one("group")
    rows, source = book.lines(limit=limit, group=group if group in GROUPS else None,
                              q=one("q") or None, day=one("day") or None)
    counts = {}
    for r in rows:
        counts[r["level"]] = counts.get(r["level"], 0) + 1
    return {"now": now_ist().isoformat(timespec="seconds"), "source": source, "counts": counts, "lines": rows}


def make_handler(strategy, store, switch_mode, book=None, set_principal=None, exit_now=None, set_enabled=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype="application/json", code=200):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            try:
                path = urlparse(self.path).path
                if path in ("/", "/index.html"):
                    self._send(PAGE, "text/html; charset=utf-8")
                elif path == "/api/state":
                    self._send(json.dumps(state(strategy, store, book), default=str))
                elif path == "/api/day":
                    day = (parse_qs(urlparse(self.path).query).get("date") or [""])[0]
                    try:
                        out = strategy.day_view(day)
                    except ValueError:
                        out = {"error": f"not a date: {day!r}"}
                    self._send(json.dumps(out, default=str))
                elif path == "/api/gift":
                    rec = getattr(strategy, "gift_rec", None)
                    self._send(json.dumps(dict(rec.live) if rec is not None else {}, default=str))
                elif path == "/api/chart":
                    jid = (parse_qs(urlparse(self.path).query).get("job") or [""])[0]
                    self._send(json.dumps(strategy.chart(jid), default=str))
                elif path == "/logs":
                    self._send(LOGS_PAGE, "text/html; charset=utf-8")
                elif path == "/zerohero":
                    self._send(ZH_PAGE, "text/html; charset=utf-8")
                elif path == "/api/zerohero":
                    zh = getattr(strategy, "zero_hero", None)
                    self._send(json.dumps(zh.state() if zh is not None else
                                          {"phase": "off", "note": "not running on this desk (zero_hero in "
                                                                   "config/btst.json, then a restart)"}, default=str))
                elif path == "/api/logs":
                    if book is None:
                        self._send(json.dumps({"error": "no log on this desk"}), code=404)
                    else:
                        self._send(json.dumps(logs(book, parse_qs(urlparse(self.path).query)), default=str))
                else:
                    self._send("{}", code=404)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                self._send(json.dumps({"error": repr(e)[:200]}), code=500)

        def do_POST(self):
            try:
                u = urlparse(self.path)
                if u.path == "/api/mode":
                    q = parse_qs(u.query)
                    to = (q.get("to") or [""])[0]
                    exit_trade = (q.get("exit") or ["0"])[0] in ("1", "true", "yes")
                    self._send(json.dumps(switch_mode(to, exit_trade=exit_trade), default=str))
                elif u.path == "/api/principal" and set_principal is not None:
                    amount = (parse_qs(u.query).get("amount") or [""])[0]
                    self._send(json.dumps(set_principal(amount), default=str))
                elif u.path == "/api/exit" and exit_now is not None:
                    self._send(json.dumps(exit_now(), default=str))
                elif u.path == "/api/enabled" and set_enabled is not None:
                    on = (parse_qs(u.query).get("on") or [""])[0].lower()
                    if on not in ("1", "0", "true", "false", "on", "off"):
                        self._send(json.dumps({"ok": False, "error": "on=1 or on=0"}), code=400)
                    else:
                        self._send(json.dumps(set_enabled(on in ("1", "true", "on")), default=str))
                else:
                    self._send("{}", code=404)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                self._send(json.dumps({"ok": False, "error": repr(e)[:200]}))
    return Handler


class _Server(ThreadingHTTPServer):
    """A client that hangs up mid-request - often an internet scanner probing
    the port - is not an error: no traceback (it used to fill the log as a
    "crash"). Anything else is one line in the desk's log."""
    daemon_threads = True
    book = None

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError)):
            return
        if self.book is not None:
            self.book.log(fmt("WARN", "web", f"request from {client_address[0]} failed: {exc!r}"))
        else:
            super().handle_error(request, client_address)


def serve(strategy, store, switch_mode, port=9000, host="0.0.0.0", book=None, set_principal=None, exit_now=None,
          set_enabled=None):
    httpd = _Server((host, int(port)), make_handler(strategy, store, switch_mode, book, set_principal, exit_now,
                                                    set_enabled))
    httpd.book = book
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="btst-web", daemon=True).start()
    return httpd
