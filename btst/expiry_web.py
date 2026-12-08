"""The expiry service's pages and JSON (run_expiry.py), on 127.0.0.1:9100 - the BTST desk's page (port 9000)
passes /zerohero, /expiry and their /api/... calls here (btst/web.py expiry_proxy), so there is one port to
open and the desk runs none of this.

    GET /zerohero               Zero Hero: the scanner's scores, triggers, strikes (IV / TV, delta, implied
                                vol), the paper trade and its history
    GET /api/zerohero           the same as JSON;  /api/zerohero/summary  the desk button's few words
    GET /expiry                 the expiry-day recorder: pick an index and an expiry day
    GET /api/expiry/state       the recorder now (phase, websocket, greeks, GCS)
    GET /api/expiry/days        every day recorded
    GET /api/expiry/day?index=&date=            the day: meta, a line a minute (the index, derived figures)
    GET /api/expiry/chain?index=&date=[&t=HH:MM] the chain at a minute (OHLC, volume, OI, IV, delta)
    GET /api/expiry/option?index=&date=&strike=&side=   one option's minutes
    GET /api/expiry/log         the service's log, newest first
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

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
  .head .right{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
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
  .tag.pbuy{color:var(--link);border-color:var(--link)} .tag.psell{color:var(--ink);border-color:var(--ink)}
  .ptrade{margin-top:4px;border:1px solid var(--hair);background:var(--panel);padding:12px 14px}
  .ptrade.open{border-color:var(--link)} .ptrade.win{border-color:var(--up)} .ptrade.loss{border-color:var(--down)}
  .why{margin:8px 0 0;font-size:13px;color:var(--dim)} .why b{color:var(--ink)}
  .hist td{white-space:normal;vertical-align:top;text-align:left} .hist td.nw{white-space:nowrap} .hist td.r{text-align:right}
  .hist td .n{display:block} .hist .ex{margin-bottom:3px}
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
    <div class="right"><a class="btn" href="/" title="back to the BTST Desk">🏠 Desk</a><a class="btn" href="/expiry" title="the expiry day's recorded data">📼 Expiry Data</a>
      <button class="btn" id="themeBtn" onclick="toggleTheme()" title="Dark / light">🌙</button></div>
  </div>
  <p class="sub">On expiry day it watches the option chain of the index that expires (NIFTY or SENSEX) and calls out a
  cheap far-out option that can run many times over. <b>Alerts only - it never buys or sells.</b></p>
  <div class="chips" id="chips"><span class="chip">loading…</span></div>
  <div id="note"></div>
  <div id="runs"></div>
  <h2>Paper trade history <span class="n">· expiry days only</span></h2>
  <div id="hsum"></div>
  <div class="tbl" id="hist"></div>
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
      <li><b>IV</b> in the strike table is the <i>intrinsic value</i> (what the option is worth if it expired now: 0 while out of the money) and <b>TV</b> the <i>time value</i> (LTP − IV). A suggested strike is out of the money, so all its price is TV until the move carries it past the strike. The Volatility box's <i>implied ×</i> is the straddle's implied volatility against the anchor - a different thing.</li>
      <li><b>Δ</b> and <b>Imp. vol</b> are Angel's option greeks (delta, implied volatility), read every second by the expiry recorder - or the model's (Black-Scholes from the price) when Angel has none. The prices come from the recorder's websocket; by REST only while it has none ("by websocket / REST" under Looks).</li>
      <li><b>Paper trade (zero-hero v1)</b>, on the expiry day only, one a day per index: SENSEX from 12:00, NIFTY from 13:30, until 14:55 - the first look with the HERO setup; the scanner's first suggested strike, 2 lots, bought at the ask. If it does not look right, no trade that day. Out: half at 3×, the rest at half its peak after 2×, when the move fails, or at 15:10, sold at the bid. Every expiry day is kept (MongoDB zero_hero_days) with why it was or was not taken, for the history below.</li>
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
  const cands = (s.cands || []).map(c => `<tr><td><b>${n0(c.strike)} ${side}</b></td><td>₹${n2(c.ltp)}</td><td>₹${n2(c.intrinsic)}</td><td>₹${n2(c.time_value)}</td><td title="${esc(c.greeks ? c.greeks.src : "")}">${c.greeks && num(c.greeks.delta) ? Number(c.greeks.delta).toFixed(2) : "–"}</td><td>${c.greeks && num(c.greeks.iv) ? Number(c.greeks.iv).toFixed(1) + "%" : "–"}</td><td>₹${n2(c.low20)}</td>
    <td>${Number(c.dist_straddles).toFixed(1)}×</td><td>${(100 * c.p_itm).toFixed(0)}%</td><td>₹${n0(c.lot_cost)}</td></tr>`).join("");
  return `<div class="side ${lvl === "hero" ? "hero" : (lvl ? "lit" : "")}">
    <div class="sidehead"><h3>${side === "CE" ? "CALLS (CE) · a move up" : "PUTS (PE) · a move down"}</h3>
      <span class="lvl ${lvl}">${s.hero_setup ? "HERO setup" : (lvl === "hero" ? "HERO level" : (lvl === "watch" ? "WATCH level" : "quiet"))}</span></div>
    <div class="score">${sc}<small> / ${R.max_score}</small></div>
    <div class="meter"><b class="${lvl}" style="width:${pct(Math.min(sc, R.max_score))}"></b>
      <span class="mk" style="left:${pct(R.watch)}"></span><span class="ml" style="left:${pct(R.watch)}">watch ${R.watch}</span>
      <span class="mk" style="left:${pct(R.hero)}"></span><span class="ml" style="left:${pct(R.hero)}">hero ${R.hero}</span></div>
    <ul class="trig">${TRIG.map(([k, name, p]) => `<li class="${(s.trig || {})[k] ? "on" : ""}"><i></i>${k} ${name}<span class="pts">${p} pt${p > 1 ? "s" : ""}</span></li>`).join("")}</ul>
    <p class="sub">${wall} · move vs straddle this way ${sg(s.r_side)}</p>
    <div class="k" style="margin-top:6px">Suggested strikes</div>
    ${cands ? `<div class="tbl"><table><tr><th>Strike</th><th>LTP</th><th title="intrinsic value: what it is worth if it expired now (0 while out of the money)">IV</th><th title="time value: the rest of the premium (LTP - IV)">TV</th><th title="delta - Angel's option greeks (or the model's when Angel has none)">Δ</th><th title="implied volatility, % a year - Angel's (or the model's)">Imp. vol</th><th title="its lowest price in the last 20 minutes">20m low</th><th title="how far from the index, in ATM straddles">Away</th><th title="the model's chance it ends in the money">ITM</th><th>1 lot</th></tr>${cands}</table></div>`
            : `<p class="empty">No OTM strike priced yet.</p>`}
  </div>`;
}

function paperCard(p, r){
  if (!p) return "";
  const R = p.rules || {}, tr = p.trade, res = p.result;
  let h = `<h2>Paper trade <span class="n">· ${esc(R.strategy)} · ${esc(r.index)} ${esc(R.from)}–${esc(R.until)} · 1 a day · ${n0(R.lots)} lots (${n0(R.qty)})</span></h2>`;
  if (!tr){
    const d = p.day || {}, wb = d.window_best || {};
    const msg = p.status === "off" ? "Paper trading is off (zero_hero_paper)." : p.status === "no_trade" ? "No trade today - " + p.no_trade
      : `Waiting for the HERO setup from ${R.from} to ${R.until} - taken at the first look that has it. If it does not look right, no trade today.`
        + (d.window_looks ? ` Best score so far in the window: CE ${wb.CE}, PE ${wb.PE}.` : "");
    return h + `<div class="note">${esc(msg)}</div><p class="sub">${esc(R.entry)} · ${esc(R.strike)} · exits: ${esc(R.exits)}</p>`;
  }
  const e = tr.entry, n = tr.now || {}, open = p.status === "open";
  const x = v => num(v) && e.price > 0 ? (v / e.price).toFixed(2) + "×" : "–";
  const realised = (tr.exits || []).reduce((a, s) => a + (s.price - e.price) * s.qty, 0);
  const mark = n.bid > 0 ? n.bid : n.ltp;
  const pnlNow = realised + (open && num(mark) ? (mark - e.price) * tr.qty_open : 0);
  const cl = res ? (res.net > 0 ? "win" : "loss") : "open";
  h += `<div class="ptrade ${cl}">
    <div class="sidehead"><h3>${n0(tr.strike)} ${esc(tr.side)} · ${n0(tr.qty)} qty · bought ₹${n2(e.price)} at ${esc(e.t.slice(0, 5))}</h3>
      <span class="lvl ${res ? (res.net > 0 ? "hero" : "") : "watch"}">${open ? (tr.half ? "half booked" : "open") : "closed"}</span></div>
    <div class="grid" style="margin-top:8px">
      <div class="box"><div class="k">${open ? "Now" : "Last"}</div><div class="v">₹${n2(n.ltp)} <span class="n">${x(n.ltp)}</span></div><div class="n">bid ₹${n2(n.bid)} · ${esc((n.t || "").slice(0, 5))}</div></div>
      <div class="box"><div class="k">IV / TV now</div><div class="v">₹${n2(n.intrinsic)} / ₹${n2(n.time_value)}</div><div class="n">at the buy: ₹${n2(e.intrinsic)} / ₹${n2(e.time_value)}</div></div>
      <div class="box"><div class="k">Peak</div><div class="v">₹${n2(tr.peak.price)} <span class="n">${x(tr.peak.price)}</span></div><div class="n">at ${esc(tr.peak.at.slice(0, 5))} · low ₹${n2(tr.low.price)}</div></div>
      <div class="box"><div class="k">${res ? "Result after charges" : "P&L now (before charges)"}</div>
        <div class="v ${(res ? res.net : pnlNow) > 0 ? "up" : "down"}">${res ? (res.net < 0 ? "−₹" : "+₹") + n0(Math.abs(res.net)) : (pnlNow < 0 ? "−₹" : "+₹") + n0(Math.abs(pnlNow))}</div>
        <div class="n">${res ? `${Number(res.multiple).toFixed(2)}× back · charges ₹${n0(res.charges)} · ${esc(res.exit_reason)}` : `on ₹${n0(e.price * tr.qty)} invested`}</div></div>
    </div>
    <p class="why"><b>Why bought:</b> ${esc(e.why)} · strike ${Number(e.dist_straddles).toFixed(1)} straddles away, model ITM ${(100 * e.p_itm).toFixed(0)}%${e.greeks ? ` · at the buy Δ ${Number(e.greeks.delta).toFixed(2)}, implied vol ${Number(e.greeks.iv).toFixed(1)}% (${esc(e.greeks.src)})` : ""}</p>
    ${(tr.exits || []).length ? `<div class="tbl"><table><tr><th>Sold</th><th>Why</th><th>Qty</th><th>Price</th><th>×</th><th>IV</th><th>TV</th></tr>${tr.exits.map(s =>
      `<tr><td>${esc(s.at.slice(0, 5))}</td><td style="text-align:left;white-space:normal">${esc(s.why)}</td><td>${n0(s.qty)}</td><td>₹${n2(s.price)}</td><td>${x(s.price)}</td><td>₹${n2(s.intrinsic)}</td><td>₹${n2(s.time_value)}</td></tr>`).join("")}</table></div>` : ""}
  </div>
  <p class="sub">${esc(R.entry)} · exits: ${esc(R.exits)}</p>`;
  return h;
}

function histRows(hist){
  return hist.map(d => {
    const tr = d.trade, res = d.result, e = tr ? tr.entry : null;
    const rs = v => !num(v) ? "–" : (v < 0 ? "−₹" : "+₹") + n0(Math.abs(v));
    const trade = tr ? `<b>${n0(tr.strike)} ${esc(tr.side)}</b> ×${n0(tr.qty)}<span class="n">bought ₹${n2(e.price)} at ${esc(e.t.slice(0, 5))}</span>` : `<span class="dim">no trade</span>`;
    const why = tr ? `score ${e.score} [${esc((e.triggers || []).join(","))}]<span class="n">spot ${n0(e.spot)} · IV ₹${n2(e.intrinsic)} TV ₹${n2(e.time_value)}</span>`
      : `<span class="n">${esc(d.no_trade || (d.status === "watching" ? "the day not finished" : ""))}</span>`;
    const exits = tr ? (tr.exits || []).map(s => `<div class="ex">${esc(s.at.slice(0, 5))} ×${n0(s.qty)} ₹${n2(s.price)}<span class="n">${esc(s.why)}</span></div>`).join("") || "open" : "–";
    const dd = d.day || {}, ms = dd.max_score || {};
    return `<tr><td class="nw">${esc(day(d.date))}</td><td>${esc(d.index)}</td><td class="nw">${esc(d.strategy)}</td><td>${trade}</td><td>${why}</td><td>${exits}</td>
      <td class="nw r ${res ? (res.net > 0 ? "up" : "down") : ""}">${res ? rs(res.net) : "–"}</td><td class="r">${res ? Number(res.multiple).toFixed(2) + "×" : "–"}</td>
      <td class="r">${res ? Number(res.peak_multiple).toFixed(1) + "×" : "–"}</td><td class="nw">CE ${ms.CE ?? "–"} / PE ${ms.PE ?? "–"}<span class="n">${dd.heroes || 0} HERO · ${dd.watches || 0} WATCH</span></td></tr>`;
  }).join("");
}

let HIST = [];
function downloadCsv(){
  const cols = ["date", "index", "strategy", "status", "side", "strike", "qty", "entry_time", "entry_price", "score", "triggers",
    "spot", "intrinsic", "time_value", "move_vs_straddle", "implied_x", "realised_x", "why", "exit_times", "exit_prices", "exit_reasons",
    "gross", "charges", "net", "multiple", "peak_multiple", "no_trade", "max_score_ce", "max_score_pe", "heroes", "watches", "day_high", "day_low"];
  const q = v => { const s = String(v ?? ""); return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
  const rows = HIST.map(d => {
    const tr = d.trade || {}, e = tr.entry || {}, r = d.result || {}, dd = d.day || {}, ex = tr.exits || [];
    return [d.date, d.index, d.strategy, d.status, tr.side, tr.strike, tr.qty, e.t, e.price, e.score, (e.triggers || []).join(" "),
      e.spot, e.intrinsic, e.time_value, e.r_side, e.iv_ratio, e.rv_ratio, e.why, ex.map(s => s.at).join(" "), ex.map(s => s.price).join(" "),
      ex.map(s => s.why).join(" | "), r.gross, r.charges, r.net, r.multiple, r.peak_multiple, d.no_trade,
      (dd.max_score || {}).CE, (dd.max_score || {}).PE, dd.heroes, dd.watches, dd.high, dd.low].map(q).join(",");
  });
  const blob = new Blob([cols.join(",") + "\n" + rows.join("\n") + "\n"], {type: "text/csv"});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = "zero_hero_paper_trades.csv"; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function runCard(r, R){
  const nw = r.now, a = r.anchors || {};
  const anc = Object.keys(a).map(k => `${k.slice(0, 5)} ${n0(a[k].spot)}`).join(" · ");
  let h = `<h2>${esc(r.index)} · expiry ${esc(day(r.date))}</h2>`;
  h += `<div class="grid">
    <div class="box"><div class="k">${esc(r.index)} now</div><div class="v">${nw ? n2(nw.spot) : "–"}</div><div class="n">${nw ? "at " + esc(nw.t) : "no look yet"}</div></div>
    <div class="box"><div class="k">ATM straddle</div><div class="v">${nw ? "₹" + n2(nw.straddle) : "–"}</div><div class="n">the move the market prices to the close</div></div>
    <div class="box"><div class="k">Move vs straddle</div><div class="v">${nw ? sg(nw.r_anchor) : "–"}</div><div class="n">last 30 min ${nw ? sg(nw.r30) : "–"} · anchors ${esc(anc || "09:20, 12:00")}</div></div>
    <div class="box"><div class="k">Volatility</div><div class="v">${nw ? "implied ×" + Number(nw.iv_ratio).toFixed(2) : "–"}</div><div class="n">realised ×${nw ? Number(nw.rv_ratio).toFixed(2) : "–"} of priced (30 min)</div></div>
    <div class="box"><div class="k">Looks</div><div class="v">${n0(r.looks)}</div><div class="n">${r.src ? "by " + esc(r.src) + " · " : ""}${r.last_at ? "last " + esc(r.last_at.slice(11, 19)) : "none yet"}${r.replayed ? ` · ${n0(r.replayed)} played back after a restart` : ""}</div></div>
    <div class="box"><div class="k">Strikes watched</div><div class="v">${r.strikes ? n0(r.strikes[0]) + "–" + n0(r.strikes[1]) : "–"}</div><div class="n">${n0(r.legs)} options · lot ${n0(r.lot)}</div></div>
  </div>`;
  if (r.errors) h += `<div class="note bad">${n0(r.errors)} look(s) failed - last: ${esc(r.last_error)}</div>`;
  if (r.sides) h += `<div class="sides">${sideCard("CE", r.sides.CE, R)}${sideCard("PE", r.sides.PE, R)}</div>`;
  else h += `<p class="empty">The scores appear after the first look at 09:15.</p>`;
  h += paperCard(r.paper, r);
  const al = r.alerts || [];
  h += `<h2>Alerts</h2>` + (!al.length ? `<p class="empty">No alert yet${r.looks ? " - a WATCH needs a score of " + R.watch + "+ with T1 or T2" : ""}.</p>` :
    `<div class="alerts">${al.map(x => {
      const c = {"HERO ALERT": "hero", WATCH: "watch", EXIT: "exit", "PAPER BUY": "pbuy", "PAPER SELL": "psell"}[x.level] || "";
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
  HIST = d.history || [];
  const hs = d.history_summary || {};
  document.getElementById("hsum").innerHTML = !HIST.length ? `<p class="empty">No expiry day recorded yet - the first one is written when an expiry day ends (15:30).</p>`
    : `<p class="sub">${n0(hs.days)} expiry day(s) · <b>${n0(hs.trades)} trade(s)</b>: ${n0(hs.wins)} won, ${n0(hs.losses)} lost · ${n0(hs.no_trade)} day(s) with no trade · net after charges
       <b class="${hs.net > 0 ? "up" : (hs.net < 0 ? "down" : "")}">${hs.net < 0 ? "−₹" : "₹"}${n0(Math.abs(hs.net || 0))}</b> on ₹${n0(hs.invested)} · best ${num(hs.best_multiple) ? Number(hs.best_multiple).toFixed(2) + "×" : "–"} back, best peak ${num(hs.best_peak) ? Number(hs.best_peak).toFixed(1) + "×" : "–"}
       <button class="btn" style="margin-left:6px" onclick="downloadCsv()">Download CSV</button></p>`;
  document.getElementById("hist").innerHTML = !HIST.length ? "" : `<table class="hist"><tr><th>Day</th><th>Index</th><th>Strategy</th><th>Trade</th><th>Why</th><th>Sold</th><th>Net</th><th>Back</th><th>Peak</th><th>Day's best score</th></tr>${histRows(HIST)}</table>`;
  const nx = d.next || [];
  document.getElementById("next").innerHTML = !nx.length ? `<p class="empty">${d.phase === "waiting" ? "Read at 09:00." : "–"}</p>` :
    `<table><tr><th>Index</th><th>Expiry</th><th>Lot</th><th>Scan</th></tr>${nx.map(x =>
      `<tr><td><b>${esc(x.index)}</b></td><td class="l">${esc(day(x.date))}${x.today ? ' <b class="up">today</b>' : ""}</td><td>${n0(x.lot)}</td>
       <td class="l">${x.today ? "today 09:15–15:30" : "that day 09:15–15:30, by itself"}</td></tr>`).join("")}</table>`;
}
load(); setInterval(() => { if (!document.hidden) load(); }, 5000);
</script>
"""


EXPIRY_PAGE = r"""<!DOCTYPE html>
<meta charset="utf-8">
<title>Expiry Data</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root{--ink:#202122;--dim:#54595d;--rule:#a2a9b1;--hair:#c8ccd1;--bg:#fff;--panel:#f8f9fa;--surface:#fff;--track:#eaecf0;
        --link:#3366cc;--up:#14866d;--down:#d33;--warn:#b07d00;--upbg:#e8f5f0;--downbg:#fdecec;--warnbg:#fff6dd;
        --ce:#2a78d6;--pe:#eb6834;--flip:#1baf7a;--pain:#6250d6;--grid:#e3e5e8;--itm:#f3f6fb}
  @media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--ink:#e8e6e3;--dim:#9aa0a6;--rule:#3a3f44;--hair:#33383d;--bg:#14181c;--panel:#1b2025;--surface:#20262b;--track:#2a2f35;--link:#8ab4f8;--up:#3ecf9c;--down:#ff6b6b;--warn:#f0c24a;--upbg:#14302a;--downbg:#2a1616;--warnbg:#2c2614;
        --ce:#3987e5;--pe:#d95926;--flip:#199e70;--pain:#9085e9;--grid:#2c3238;--itm:#1d242b}}
  :root[data-theme="dark"]{--ink:#e8e6e3;--dim:#9aa0a6;--rule:#3a3f44;--hair:#33383d;--bg:#14181c;--panel:#1b2025;--surface:#20262b;--track:#2a2f35;--link:#8ab4f8;--up:#3ecf9c;--down:#ff6b6b;--warn:#f0c24a;--upbg:#14302a;--downbg:#2a1616;--warnbg:#2c2614;
        --ce:#3987e5;--pe:#d95926;--flip:#199e70;--pain:#9085e9;--grid:#2c3238;--itm:#1d242b}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 -apple-system,"Segoe UI",Roboto,"Helvetica Neue",sans-serif;font-variant-numeric:tabular-nums}
  .wrap{max-width:1180px;margin:0 auto;padding:22px 16px 60px}
  h1{font-family:Georgia,"Times New Roman",serif;font-weight:400;font-size:28px;margin:0}
  h2{font-family:Georgia,"Times New Roman",serif;font-weight:400;font-size:20px;margin:28px 0 10px;padding-bottom:4px;border-bottom:1px solid var(--rule)}
  .head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;border-bottom:1px solid var(--rule);padding-bottom:8px}
  .head .right{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
  .btn,select{border:1px solid var(--hair);background:var(--surface);color:var(--ink);padding:6px 12px;font:inherit;font-size:13px;cursor:pointer;border-radius:2px;text-decoration:none;display:inline-block}
  .btn:hover{background:var(--panel)} .btn.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
  .sub{color:var(--dim);font-size:13px;margin:6px 0}
  .chips{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 2px;align-items:center}
  .chip{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--hair);background:var(--surface);padding:1px 9px;font-size:12px;border-radius:12px;white-space:nowrap}
  .chip i{width:7px;height:7px;border-radius:50%;background:var(--dim);display:inline-block}
  .chip.ok i{background:var(--up)} .chip.bad i{background:var(--down)} .chip.mid i{background:var(--warn)}
  .bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:14px 0 6px}
  .note{margin:10px 0 0;padding:8px 11px;background:var(--panel);border-left:3px solid var(--link);font-size:14px}
  .note.bad{border-left-color:var(--down);background:var(--downbg)}
  .grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));margin-top:10px}
  .box{border:1px solid var(--hair);background:var(--surface);padding:9px 11px;min-width:0}
  .k{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:var(--dim)}
  .v{font-size:18px;margin-top:2px;overflow-wrap:anywhere}
  .n{font-size:12px;color:var(--dim)}
  .viz{border:1px solid var(--hair);background:var(--surface);padding:8px 10px 4px;margin-top:8px}
  .viz .top{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:baseline}
  .viz .title{font-size:13px;font-weight:600} .viz .ro{font-size:12px;color:var(--ink);min-height:18px}
  .viz .legend{display:flex;gap:12px;flex-wrap:wrap;font-size:11px;color:var(--dim)}
  .viz .legend span{display:inline-flex;align-items:center;gap:5px}
  .viz .legend b{display:inline-block;width:14px;height:2px;border-radius:1px}
  .viz svg{display:block;width:100%;height:auto;touch-action:pan-y}
  .viz text{font:10px -apple-system,"Segoe UI",Roboto,sans-serif;fill:var(--dim)}
  .viz .lbl{font-size:10px;font-weight:600}
  .tbl{overflow-x:auto;margin-top:8px}
  table{border-collapse:collapse;width:100%;font-size:12.5px}
  th,td{border:1px solid var(--hair);padding:4px 7px;text-align:right;white-space:nowrap}
  th{background:var(--panel);font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim);font-weight:600}
  td.k0{text-align:center;font-weight:700;background:var(--panel)}
  tr.atm td{border-top:2px solid var(--ink);border-bottom:2px solid var(--ink)}
  td.itm{background:var(--itm)}
  td.pick{cursor:pointer;color:var(--link);text-decoration:underline dotted}
  .ce{color:var(--ce)} .pe{color:var(--pe)}
  input[type=range]{width:min(420px,100%);vertical-align:middle}
  .empty{color:var(--dim);font-style:italic;padding:6px 0}
  details{margin-top:24px;border:1px solid var(--hair);background:var(--panel);padding:8px 12px}
  details summary{cursor:pointer;font-weight:600} details li{margin:3px 0} code{font-size:12px}
  @media (max-width:640px){th,td{padding:3px 4px}}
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
    document.documentElement.setAttribute("data-theme", next); paintTheme(); if (window.redraw) redraw(); };
  window.paintTheme = function(){ var b = document.getElementById("themeBtn"); if (b) b.textContent = dark() ? "☀️" : "🌙"; };
  window.addEventListener("DOMContentLoaded", paintTheme);
})();
</script>
<div class="wrap">
  <div class="head">
    <h1>📼 Expiry Data</h1>
    <div class="right"><a class="btn" href="/" title="back to the BTST Desk">🏠 Desk</a><a class="btn" href="/zerohero">⚡ Zero Hero</a>
      <button class="btn" id="themeBtn" onclick="toggleTheme()" title="Dark / light">🌙</button></div>
  </div>
  <p class="sub">On the day NIFTY, BANKNIFTY or SENSEX expires, only that index: at 09:15 the ATM and 20 strikes above and below, CE and PE.
  Every tick, and every second the chain with Angel's greeks and the derived figures, are kept; after the close gzipped to Google Cloud Storage.
  Recorded by the expiry service, on the desk's Angel session - it never trades and never touches the BTST desk.</p>
  <div class="chips" id="chips"><span class="chip">loading…</span></div>
  <div id="note"></div>
  <div class="bar">
    <label class="sub" for="idx">Index</label><select id="idx" onchange="pickIndex()"></select>
    <label class="sub" for="day">Expiry day</label><select id="day" onchange="pickDay()"></select>
    <span id="livetag"></span>
  </div>
  <div id="summary"></div>
  <h2>The index and the chain's figures <span class="n">· a minute each</span></h2>
  <p class="ro sub" id="hoverat">Move over a chart: every chart shows that minute.</p>
  <div id="charts"></div>
  <h2>Option chain <span class="n" id="chainat"></span></h2>
  <div class="bar"><input type="range" id="tslider" min="0" max="0" value="0" oninput="slide()"><span id="tlabel" class="sub"></span>
    <button class="btn" onclick="toLatest()">Latest</button></div>
  <div id="oiviz"></div>
  <div class="tbl" id="chain"></div>
  <h2>Option chart</h2>
  <div class="bar"><label class="sub" for="ostrike">Strike</label><select id="ostrike" onchange="loadOpt()"></select>
    <select id="oside" onchange="loadOpt()"><option>CE</option><option>PE</option></select>
    <span class="sub">or pick an LTP in the chain</span></div>
  <div id="optviz"></div>
  <h2>Files</h2>
  <div class="tbl" id="files"></div>
  <details>
    <summary>What is recorded</summary>
    <ul>
      <li><code>ticks.csv</code> - every websocket tick: receive time (ms), exchange time, token, LTP, last qty, average price, day volume, total buy / sell qty, OI, best bid / ask and their qty. <code>meta.json</code> maps each token to its strike and side.</li>
      <li><code>chain_1s.csv</code> - every second, each option: LTP, bid / ask and qty, volume, OI, Angel's IV / delta / gamma / theta / vega (optionGreek), the model's IV / delta / gamma (Black-Scholes from the LTP), and how old the quote is.</li>
      <li><code>derived_1s.csv</code> - every second: the index, synthetic future, ATM straddle and its range, PCR (OI, near ±1.5%, volume), CE / PE OI and volume, call / put walls, max pain, ATM IV (model, Angel), the put-call IV skew, net GEX and the gamma flip (as gamma_blast), Zero Hero's CE / PE scores, the ticks in that second.</li>
      <li><code>minutes.jsonl</code> - a line a minute (what this page draws): the index OHLC, each option's OHLC / volume / OI / IV / delta, the derived figures.</li>
      <li>After 15:50 (the BTST window is over) each file is gzipped and sent to <code>gs://&lt;bucket&gt;/expiry/&lt;INDEX&gt;/&lt;date&gt;/</code>; MongoDB <code>expiry_days</code> keeps the day's summary and the minute file.</li>
    </ul>
  </details>
</div>
<script>
const esc = s => String(s ?? "").replace(/[<>&"]/g, c => ({"<":"&lt;",">":"&gt;","&":"&amp;",'"':"&quot;"}[c]));
const num = x => x != null && x !== "" && !isNaN(x);
const n0 = x => !num(x) ? "–" : Number(x).toLocaleString("en-IN", {maximumFractionDigits: 0});
const n2 = x => !num(x) ? "–" : Number(x).toLocaleString("en-IN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const nf = (x, d) => !num(x) ? "–" : Number(x).toFixed(d);
const MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"], DOW = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
const day = s => { if (!s) return "–"; const d = new Date(s.slice(0, 10) + "T12:00:00Z"); return `${DOW[d.getUTCDay()]} ${d.getUTCDate()} ${MON[d.getUTCMonth()]} ${d.getUTCFullYear()}`; };
const mb = b => !num(b) ? "–" : (b / 1e6).toFixed(1) + " MB";
const chip = (txt, st, title) => `<span class="chip ${st || ""}" title="${esc(title || "")}"><i></i>${esc(txt)}</span>`;
const X0 = 9 * 60 + 15, XN = 375;                  // 09:15 .. 15:30
const xm = t => +t.slice(0, 2) * 60 + +t.slice(3, 5) - X0;
const hm = m => { const a = m + X0; return String(Math.floor(a / 60)).padStart(2, "0") + ":" + String(a % 60).padStart(2, "0"); };
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const oiFmt = (v, mx) => mx >= 1e7 ? (v / 1e7).toFixed(2) + " Cr" : mx >= 1e5 ? (v / 1e5).toFixed(mx >= 1e6 ? 1 : 2) + " L" : (v / 1e3).toFixed(1) + "k";
const P = new URLSearchParams(location.search);
let STATE = null, DAYS = [], IDX = P.get("index") || "", DAY = P.get("date") || "", VIEW = null, CHAIN = null, OPT = null, TIMES = [], CHARTS = [];

// ---- one small chart: lines (and an optional low-high band) over the day's minutes, one y axis
function lineChart(host, o){
  const W = Math.max(300, host.clientWidth - 20), H = o.height || 130, L = 54, R = 54, T = 8, B = 20;
  const xs = o.xs, all = [];
  o.series.forEach(s => { s.values.forEach(v => { if (num(v)) all.push(+v); }); (s.band || []).forEach(b => b.forEach(v => { if (num(v)) all.push(+v); })); });
  if (o.zero) all.push(0);
  if (!all.length){ host.querySelector(".plot").innerHTML = `<p class="empty">No data yet.</p>`; return null; }
  let lo = Math.min(...all), hi = Math.max(...all);
  if (lo === hi){ lo -= 1; hi += 1; }
  const floor0 = Math.min(...all) >= 0;
  const pad = (hi - lo) * 0.06; lo -= pad; hi += pad;
  if (floor0 && lo < 0) lo = 0;
  const X = m => L + (W - L - R) * m / XN, Y = v => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
  let g = "";
  for (let i = 0; i <= 3; i++){ const v = lo + (hi - lo) * i / 3, y = Y(v);
    g += `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="${css("--grid")}" stroke-width="1"/><text x="${L - 6}" y="${y + 3}" text-anchor="end">${esc(o.fmt(v))}</text>`; }
  if (o.zero && lo < 0 && hi > 0) g += `<line x1="${L}" x2="${W - R}" y1="${Y(0)}" y2="${Y(0)}" stroke="${css("--dim")}" stroke-width="1"/>`;
  for (let m = 15; m <= XN; m += 60) g += `<text x="${X(m)}" y="${H - 5}" text-anchor="middle">${hm(m)}</text>`;
  o.series.forEach(s => {
    const col = css(s.color);
    if (s.band){
      let up = "", dn = "";
      xs.forEach((m, i) => { const a = s.band[0][i], b = s.band[1][i]; if (num(a) && num(b)){ up += `${up ? "L" : "M"}${X(m).toFixed(1)},${Y(b).toFixed(1)}`; dn = `L${X(m).toFixed(1)},${Y(a).toFixed(1)}` + dn; } });
      if (up) g += `<path d="${up}${dn}Z" fill="${col}" opacity="0.16"/>`;
    }
    let d = "", last = null;
    xs.forEach((m, i) => { const v = s.values[i]; if (num(v)){ d += `${d && last === i - 1 ? "L" : "M"}${X(m).toFixed(1)},${Y(v).toFixed(1)}`; last = i; } });
    g += `<path d="${d}" fill="none" stroke="${col}" stroke-width="2" stroke-linejoin="round" ${s.dash ? 'stroke-dasharray="5 4"' : ""}/>`;
    const li = s.values.map(num).lastIndexOf(true);
    if (li >= 0 && o.series.length > 1) g += `<text class="lbl" x="${X(xs[li]) + 5}" y="${Y(s.values[li]) + 3}" style="fill:${col}">${esc(s.short || s.name)}</text>`;
  });
  g += `<line class="hair" x1="0" x2="0" y1="${T}" y2="${H - B}" stroke="${css("--ink")}" stroke-width="1" opacity="0"/>`;
  o.series.forEach((s, j) => g += `<circle class="dot${j}" r="4" fill="${css(s.color)}" stroke="${css("--surface")}" stroke-width="2" opacity="0"/>`);
  g += `<rect x="${L}" y="0" width="${W - L - R}" height="${H}" fill="transparent" class="hit"/>`;
  const plot = host.querySelector(".plot");
  plot.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.title)}">${g}</svg>`;
  const svg = plot.querySelector("svg"), c = {o, X, Y, svg, ro: host.querySelector(".ro")};
  const move = e => { const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) * W / r.width;
    const m = (px - L) / (W - L - R) * XN; let best = 0, bd = 1e9; xs.forEach((x, i) => { const dd = Math.abs(x - m); if (dd < bd){ bd = dd; best = i; } });
    hoverAll(xs[best], o.group); };
  svg.querySelector(".hit").addEventListener("pointermove", move);
  svg.querySelector(".hit").addEventListener("pointerleave", () => hoverAll(null, o.group));
  return c;
}
function vizBox(title, legend){
  const d = document.createElement("div"); d.className = "viz";
  d.innerHTML = `<div class="top"><span class="title">${esc(title)}</span><span class="legend">${(legend || []).map(([n, c, dash]) =>
    `<span><b style="background:${dash ? "transparent" : `var(${c})`};${dash ? `border-top:2px dashed var(${c});height:0` : ""}"></b>${esc(n)}</span>`).join("")}</span></div><div class="ro"></div><div class="plot"></div>`;
  return d;
}
function hoverAll(m, group){
  CHARTS.filter(c => c && c.o.group === group).forEach(c => {
    const hair = c.svg.querySelector(".hair");
    if (m == null){ hair.setAttribute("opacity", 0); c.o.series.forEach((s, j) => c.svg.querySelector(".dot" + j).setAttribute("opacity", 0)); c.ro.textContent = ""; return; }
    const i = c.o.xs.indexOf(m);
    hair.setAttribute("x1", c.X(m)); hair.setAttribute("x2", c.X(m)); hair.setAttribute("opacity", 0.5);
    const parts = [];
    c.o.series.forEach((s, j) => { const v = i >= 0 ? s.values[i] : null, dot = c.svg.querySelector(".dot" + j);
      if (num(v)){ dot.setAttribute("cx", c.X(m)); dot.setAttribute("cy", c.Y(v)); dot.setAttribute("opacity", 1); } else dot.setAttribute("opacity", 0);
      parts.push(`${c.o.fmt(v)} ${s.name}`); });
    if (c.o.extra && i >= 0) parts.push(c.o.extra(i));
    c.ro.textContent = `${hm(m)} · ` + parts.join(" · ");
  });
  if (group === "day") document.getElementById("hoverat").textContent = m == null ? "Move over a chart: every chart shows that minute." : `At ${hm(m)}`;
}

// ---- the page
async function getJ(u){ const r = await fetch(u); const j = await r.json(); if (!r.ok && !j.error) j.error = `HTTP ${r.status}`; return j; }
async function load(){
  try{ STATE = await getJ("/api/expiry/state"); }catch(e){ STATE = {phase: "off", error: String(e)}; }
  try{ DAYS = await getJ("/api/expiry/days"); if (!Array.isArray(DAYS)) DAYS = []; }catch(e){ DAYS = []; }
  drawStatus();
  const idxs = ["NIFTY", "BANKNIFTY", "SENSEX"];
  if (!IDX) IDX = (DAYS[0] && DAYS[0].index) || "NIFTY";
  document.getElementById("idx").innerHTML = idxs.map(i => `<option ${i === IDX ? "selected" : ""}>${i}</option>`).join("");
  fillDays();
}
function fillDays(){
  const mine = DAYS.filter(d => d.index === IDX);
  if (!mine.some(d => d.date === DAY)) DAY = mine.length ? mine[0].date : "";
  document.getElementById("day").innerHTML = mine.length ? mine.map(d => `<option value="${esc(d.date)}" ${d.date === DAY ? "selected" : ""}>${esc(day(d.date))}${d.live ? " · live" : ""}</option>`).join("")
    : `<option value="">nothing recorded yet</option>`;
  history.replaceState(null, "", "/expiry" + (DAY ? `?index=${IDX}&date=${DAY}` : ""));
  if (DAY) loadDay(); else noDay();
}
function pickIndex(){ IDX = document.getElementById("idx").value; DAY = ""; fillDays(); }
function pickDay(){ DAY = document.getElementById("day").value; fillDays(); }
function noDay(){
  VIEW = null;
  const nx = ((STATE || {}).next || []).filter(x => x.index === IDX);
  document.getElementById("summary").innerHTML = `<div class="note">Nothing recorded for ${esc(IDX)} yet.${nx.length ? ` Its next expiry: <b>${esc(day(nx[0].date))}</b> - recorded that day from 09:15 by itself.` : ""}</div>`;
  ["charts", "oiviz", "chain", "optviz", "files"].forEach(id => document.getElementById(id).innerHTML = "");
  document.getElementById("livetag").innerHTML = "";
}
function drawStatus(){
  const s = STATE || {}, f = s.feed || {};
  const PH = {recording: ["Recording", "ok"], waiting: ["Waiting", "mid"], no_expiry: ["No expiry today", ""], done: ["Done for the day", ""], off: ["Off", "bad"], error: ["Error", "bad"], starting: ["Starting", "mid"]};
  const ph = PH[s.phase] || [s.phase || "–", ""];
  const g = ((s.days || [])[0] || {}).greeks || {};
  document.getElementById("chips").innerHTML = chip(ph[0], ph[1], s.note)
    + (f.on ? chip(`websocket ${f.connected ? "connected" : "connecting"} · ${n0(f.tokens)} tokens · ${n0(f.ticks)} ticks`, f.connected ? "ok" : "mid", `last tick ${f.last_tick_age ?? "–"} s ago; REST calls ${f.rest_calls}`) : chip("websocket off", ""))
    + ((s.days || []).length ? chip(`greeks: ${g.n ? "Angel every " + g.every + " s" : "model (Angel: " + (g.note || "none yet") + ")"}`, g.n ? "ok" : "mid") : "")
    + chip(s.bucket ? `GCS ${s.bucket}` : "GCS bucket not set", s.bucket ? "ok" : "mid", s.bucket ? "" : "files stay on the VM until expiry_gcs_bucket is set")
    + chip(`${day(s.now)} ${(s.now || "").slice(11, 19)} IST`, "");
  document.getElementById("note").innerHTML = (s.note ? `<div class="note">${esc(s.note)}</div>` : "") + (s.error ? `<div class="note bad">${esc(s.error)}</div>` : "");
}
async function loadDay(){
  try{ VIEW = await getJ(`/api/expiry/day?index=${IDX}&date=${DAY}`); }catch(e){ VIEW = {error: String(e)}; }
  if (VIEW.error){ document.getElementById("summary").innerHTML = `<div class="note bad">${esc(VIEW.error)}</div>`; return; }
  document.getElementById("livetag").innerHTML = VIEW.live ? chip("live - updates every 10 s", "ok") : "";
  drawSummary(); drawDayCharts(); drawFiles();
  const ks = VIEW.strikes || [], m = VIEW.meta || {};
  const os = document.getElementById("ostrike"), keep = os.value;
  os.innerHTML = ks.map(k => `<option value="${k}">${n0(k)}${k === m.atm ? " (ATM 09:15)" : ""}</option>`).join("");
  os.value = ks.includes(+keep) ? keep : String(m.atm ?? ks[Math.floor(ks.length / 2)] ?? "");
  await loadChain(document.getElementById("tslider").dataset.follow === "0" ? CHAIN && CHAIN.t : null);
  loadOpt();
}
function drawSummary(){
  const m = VIEW.meta || {}, mins = VIEW.minutes || [], last = mins[mins.length - 1], first = mins[0];
  const fin = m.finalized || {}, fl = fin.files || m.files || {};
  const ticks = (fl["ticks.csv.gz"] || {}).rows ?? m.ticks;
  document.getElementById("summary").innerHTML = `<div class="grid">
    <div class="box"><div class="k">${esc(m.index)} at ${esc((m.picked_at || "").slice(0, 5))}</div><div class="v">${n2(m.spot)}</div><div class="n">ATM ${n0(m.atm)}${m.late ? " · picked late" : ""}</div></div>
    <div class="box"><div class="k">The day</div><div class="v">${last ? n2(last.spot[3]) : "–"}</div><div class="n">${first && last ? `high ${n2(Math.max(...mins.map(x => x.spot[1])))} · low ${n2(Math.min(...mins.map(x => x.spot[2])))}` : ""}</div></div>
    <div class="box"><div class="k">Strikes</div><div class="v">${(m.strikes || []).length ? n0(m.strikes[0]) + "–" + n0(m.strikes[m.strikes.length - 1]) : "–"}</div><div class="n">${(m.strikes || []).length} × CE + PE (±${m.each_side ?? 20})${(m.extra_strikes || []).length ? ` + ${m.extra_strikes.length} for Zero Hero` : ""}</div></div>
    <div class="box"><div class="k">Expiry</div><div class="v">${esc(m.expiry || "–")}</div><div class="n">lot ${n0(m.lot)} · step ${n0(m.step)}</div></div>
    <div class="box"><div class="k">Kept</div><div class="v">${n0(mins.length)} min</div><div class="n">${num(ticks) ? n0(ticks) + " ticks" : (VIEW.live ? "recording now" : "")}</div></div>
  </div>`;
}
function drawDayCharts(){
  const host = document.getElementById("charts"); host.innerHTML = "";
  CHARTS = CHARTS.filter(c => c && c.o.group !== "day");
  const mins = VIEW.minutes || [], xs = mins.map(x => xm(x.t)), D = k => mins.map(x => x.d[k]);
  const specs = [
    {title: `${IDX} and its gamma flip / max pain`, height: 190, legend: [[IDX, "--ink"], ["gamma flip", "--flip", 1], ["max pain", "--pain", 1]],
     series: [{name: IDX, values: mins.map(x => x.spot[3]), band: [mins.map(x => x.spot[2]), mins.map(x => x.spot[1])], color: "--ink"},
              {name: "gamma flip", short: "flip", values: D("gamma_flip"), color: "--flip", dash: 1},
              {name: "max pain", short: "pain", values: D("max_pain"), color: "--pain", dash: 1}], fmt: v => n0(v)},
    {title: "ATM straddle (₹) - the move the market prices to the close", series: [{name: "straddle", values: D("straddle"), color: "--ink"}], fmt: v => num(v) ? "₹" + nf(v, 1) : "–"},
    {title: "ATM implied volatility (% a year)", legend: [["model", "--ink"], ["Angel", "--pain"]],
     series: [{name: "model", values: D("atm_iv"), color: "--ink"}, {name: "Angel", values: D("atm_iv_angel"), color: "--pain"}], fmt: v => num(v) ? nf(v, 1) + "%" : "–"},
    {title: "PCR - put OI / call OI (the 41 strikes)", legend: [["all", "--ink"], ["near ±1.5%", "--flip"]],
     series: [{name: "all", values: D("pcr_oi"), color: "--ink"}, {name: "near", values: D("pcr_near"), color: "--flip"}], fmt: v => nf(v, 2)},
    {title: "Net GEX (gamma_blast units) - above 0 dealers damp moves, below 0 they push them", zero: true,
     series: [{name: "net GEX", values: D("net_gex"), color: "--ink"}], fmt: v => nf(v, 1)},
    {title: "Call wall / put wall (the most OI above / below the index)", legend: [["call wall", "--ce"], ["put wall", "--pe"]],
     series: [{name: "call wall", values: D("call_wall"), color: "--ce"}, {name: "put wall", values: D("put_wall"), color: "--pe"}], fmt: v => n0(v)},
  ];
  specs.forEach(s => { const box = vizBox(s.title, s.legend); host.appendChild(box);
    CHARTS.push(lineChart(box, Object.assign({xs, group: "day"}, s))); });
  if (!mins.length) host.innerHTML = `<p class="empty">No minute recorded yet${VIEW.live ? " - the first one at 09:16" : ""}.</p>`;
}
async function loadChain(t){
  try{ CHAIN = await getJ(`/api/expiry/chain?index=${IDX}&date=${DAY}` + (t ? `&t=${t}` : "")); }catch(e){ CHAIN = {error: String(e)}; }
  const sl = document.getElementById("tslider");
  if (CHAIN.error){ document.getElementById("chain").innerHTML = `<p class="empty">${esc(CHAIN.error)}</p>`; document.getElementById("oiviz").innerHTML = ""; return; }
  TIMES = CHAIN.times || [];
  sl.max = Math.max(0, TIMES.length - 1); sl.value = Math.max(0, TIMES.indexOf(CHAIN.t));
  drawChain();
}
let slideT;
function slide(){ const sl = document.getElementById("tslider"); sl.dataset.follow = sl.value == sl.max ? "1" : "0";
  document.getElementById("tlabel").textContent = TIMES[sl.value] || ""; clearTimeout(slideT); slideT = setTimeout(() => loadChain(TIMES[sl.value]), 150); }
function toLatest(){ document.getElementById("tslider").dataset.follow = "1"; loadChain(null); }
function drawChain(){
  const c = CHAIN, S = c.spot[3], rows = c.rows || [];
  document.getElementById("chainat").textContent = `· at ${c.t} · ${IDX} ${n2(S)}`;
  document.getElementById("tlabel").textContent = c.t;
  const atm = rows.length ? rows.reduce((a, r) => Math.abs(r.strike - S) < Math.abs(a.strike - S) ? r : a).strike : null;
  // OI by strike: CE and PE bars side by side, the index marked
  const host = document.getElementById("oiviz"); host.innerHTML = "";
  const box = vizBox(`Open interest by strike at ${c.t}`, [["CE", "--ce"], ["PE", "--pe"]]); host.appendChild(box);
  const W = Math.max(300, box.clientWidth - 20), H = 170, L = 54, R = 10, T = 8, B = 22, n = rows.length;
  const mx = Math.max(1, ...rows.map(r => Math.max((r.CE || {}).oi || 0, (r.PE || {}).oi || 0)));
  const slot = (W - L - R) / Math.max(1, n), bw = Math.max(1, (slot - 2) / 2 - 1);
  const Y = v => T + (H - T - B) * (1 - v / mx);
  let g = "";
  for (let i = 0; i <= 3; i++){ const v = mx * i / 3; g += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="${css("--grid")}"/><text x="${L - 6}" y="${Y(v) + 3}" text-anchor="end">${oiFmt(v, mx)}</text>`; }
  rows.forEach((r, i) => { const x0 = L + i * slot + 1;
    [["CE", 0], ["PE", 1]].forEach(([s, j]) => { const v = (r[s] || {}).oi || 0, y = Y(v);
      g += `<rect class="b" data-i="${i}" data-s="${s}" x="${(x0 + j * (bw + 2)).toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(0, H - B - y).toFixed(1)}" rx="1" fill="${css(s === "CE" ? "--ce" : "--pe")}"/>`; });
    if (i % Math.max(1, Math.round(n / 8)) === 0) g += `<text x="${x0 + slot / 2}" y="${H - 6}" text-anchor="middle">${n0(r.strike)}</text>`; });
  if (n){ const k0 = rows[0].strike, k1 = rows[n - 1].strike, xs = L + (W - L - R) * ((S - k0) / Math.max(1, k1 - k0)) * (n - 1) / n + slot / 2;
    g += `<line x1="${xs}" x2="${xs}" y1="${T}" y2="${H - B}" stroke="${css("--ink")}" stroke-dasharray="3 3"/><text x="${xs + 4}" y="${T + 9}" style="fill:${css("--ink")}">${IDX} ${n0(S)}</text>`; }
  box.querySelector(".plot").innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="open interest by strike">${g}</svg>`;
  box.querySelectorAll("rect.b").forEach(b => b.addEventListener("pointerenter", () => { const r = rows[+b.dataset.i], q = r[b.dataset.s] || {};
    box.querySelector(".ro").textContent = `${n0(r.strike)} ${b.dataset.s} · OI ${n0(q.oi)} · volume ${n0(q.vol)} · LTP ₹${n2(q.c)} · IV ${nf(q.iv, 1)}%`; }));
  // the chain table
  const cell = (q, k, d) => q && num(q[k]) ? (d === 0 ? n0(q[k]) : nf(q[k], d)) : "–";
  document.getElementById("chain").innerHTML = !rows.length ? `<p class="empty">No option priced at ${esc(c.t)}.</p>` :
    `<table><tr><th class="ce">OI</th><th class="ce">Volume</th><th class="ce">IV %</th><th class="ce">Δ</th><th class="ce">CE LTP</th><th>Strike</th><th class="pe">PE LTP</th><th class="pe">Δ</th><th class="pe">IV %</th><th class="pe">Volume</th><th class="pe">OI</th></tr>`
    + rows.map(r => { const ce = r.CE, pe = r.PE, ci = r.strike < S ? "itm" : "", pi = r.strike > S ? "itm" : "";
      return `<tr class="${r.strike === atm ? "atm" : ""}"><td class="${ci}">${cell(ce, "oi", 0)}</td><td class="${ci}">${cell(ce, "vol", 0)}</td><td class="${ci}">${cell(ce, "iv", 1)}</td><td class="${ci}">${cell(ce, "delta", 2)}</td>
        <td class="${ci} pick" onclick="pickOpt(${r.strike},'CE')">${ce ? n2(ce.c) : "–"}</td><td class="k0">${n0(r.strike)}</td>
        <td class="${pi} pick" onclick="pickOpt(${r.strike},'PE')">${pe ? n2(pe.c) : "–"}</td><td class="${pi}">${cell(pe, "delta", 2)}</td><td class="${pi}">${cell(pe, "iv", 1)}</td><td class="${pi}">${cell(pe, "vol", 0)}</td><td class="${pi}">${cell(pe, "oi", 0)}</td></tr>`; }).join("") + `</table>`;
}
function pickOpt(k, s){ document.getElementById("ostrike").value = String(k); document.getElementById("oside").value = s; loadOpt();
  document.getElementById("optviz").scrollIntoView({behavior: "smooth", block: "center"}); }
async function loadOpt(){
  const k = document.getElementById("ostrike").value, s = document.getElementById("oside").value;
  if (!k || !DAY) return;
  try{ OPT = await getJ(`/api/expiry/option?index=${IDX}&date=${DAY}&strike=${k}&side=${s}`); }catch(e){ OPT = {error: String(e)}; }
  const host = document.getElementById("optviz"); host.innerHTML = "";
  CHARTS = CHARTS.filter(c => c && c.o.group !== "opt");
  if (OPT.error || !(OPT.rows || []).length){ host.innerHTML = `<p class="empty">${esc(OPT.error || "No price for this option yet.")}</p>`; return; }
  const R = OPT.rows, xs = R.map(r => xm(r[0])), col = s === "CE" ? "--ce" : "--pe", name = `${n0(k)} ${s}`;
  const specs = [
    {title: `${name} - price (₹), a minute's low-high band and close`, height: 180, series: [{name, values: R.map(r => r[4]), band: [R.map(r => r[3]), R.map(r => r[2])], color: col}],
     fmt: v => num(v) ? "₹" + n2(v) : "–", extra: i => `${IDX} ${n2(R[i][9])}`},
    {title: `${name} - implied volatility (% a year)`, series: [{name: "IV", values: R.map(r => r[7]), color: col}], fmt: v => num(v) ? nf(v, 1) + "%" : "–",
     extra: i => `Δ ${nf(R[i][8], 2)}`},
    {title: `${name} - open interest`, series: [{name: "OI", values: R.map(r => r[6]), color: col}], fmt: v => n0(v), extra: i => `volume ${n0(R[i][5])}`},
  ];
  specs.forEach(sp => { const box = vizBox(sp.title); host.appendChild(box); CHARTS.push(lineChart(box, Object.assign({xs, group: "opt"}, sp))); });
}
function drawFiles(){
  const m = VIEW.meta || {}, fin = m.finalized || {}, fl = fin.files || m.files || {}, gcs = fin.gcs || m.gcs || {};
  const names = Object.keys(fl);
  document.getElementById("files").innerHTML = !names.length ? `<p class="empty">${VIEW.live ? "Recording now - gzipped and sent to GCS at 15:50." : "Not gzipped yet."} On the VM: <code>data/expiry/${esc(IDX)}_${esc(DAY)}/</code></p>` :
    `<table><tr><th style="text-align:left">File</th><th>Rows</th><th>Size</th><th>Gzipped</th><th style="text-align:left">Google Cloud Storage</th></tr>` + names.map(n => `<tr><td style="text-align:left"><code>${esc(n)}</code></td>
      <td>${n0(fl[n].rows)}</td><td>${mb(fl[n].bytes)}</td><td>${mb(fl[n].gz_bytes)}</td><td style="text-align:left"><code>${esc(gcs[n] || (fin.gcs_note || "not uploaded yet"))}</code></td></tr>`).join("") + `</table>`;
}
window.redraw = () => { if (VIEW && !VIEW.error){ drawDayCharts(); if (CHAIN && !CHAIN.error) drawChain(); if (OPT && !OPT.error) loadOpt(); } };
let rz; window.addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(window.redraw, 200); });
load();
setInterval(async () => { if (document.hidden) return;
  try{ STATE = await getJ("/api/expiry/state"); drawStatus(); }catch(e){}
  if (VIEW && VIEW.live){ const follow = document.getElementById("tslider").dataset.follow !== "0";
    VIEW = await getJ(`/api/expiry/day?index=${IDX}&date=${DAY}`).catch(() => VIEW);
    if (!VIEW.error){ drawSummary(); drawDayCharts(); if (follow) loadChain(null); } } }, 10000);
</script>
"""


def make_handler(zh, rec, book=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype="application/json", code=200):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, code=200):
            self._send(json.dumps(obj, default=str), code=code)

        def do_GET(self):
            try:
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                p = u.path
                if p == "/zerohero":
                    self._send(ZH_PAGE, "text/html; charset=utf-8")
                elif p == "/expiry":
                    self._send(EXPIRY_PAGE, "text/html; charset=utf-8")
                elif p == "/health":
                    self._json({"ok": True})
                elif p == "/api/zerohero":
                    self._json(zh.state() if zh else {"phase": "off", "note": "Zero Hero is off"})
                elif p == "/api/zerohero/summary":
                    self._json(zh.summary() if zh else {"phase": "off", "note": "Zero Hero is off"})
                elif p == "/api/expiry/state":
                    self._json(rec.state() if rec else {"phase": "off", "note": "the recorder is off"})
                elif p == "/api/expiry/days":
                    self._json(rec.recorded_days() if rec else [])
                elif p == "/api/expiry/day":
                    self._json(rec.day_view(q.get("index", ""), q.get("date", "")))
                elif p == "/api/expiry/chain":
                    self._json(rec.chain_view(q.get("index", ""), q.get("date", ""), q.get("t")))
                elif p == "/api/expiry/option":
                    self._json(rec.option_view(q.get("index", ""), q.get("date", ""), q.get("strike", "0"),
                                               q.get("side", "CE")))
                elif p == "/api/expiry/log" and book is not None:
                    self._json(book.lines(limit=int(q.get("limit", 300)))[0])
                else:
                    self._json({"error": "not found"}, 404)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                try:
                    self._json({"error": repr(e)[:200]}, 500)
                except Exception:
                    pass
    return Handler


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def serve(zh, rec, host="127.0.0.1", port=9100, book=None):
    httpd = _Server((host, int(port)), make_handler(zh, rec, book))
    threading.Thread(target=httpd.serve_forever, name="expiry-web", daemon=True).start()
    return httpd
