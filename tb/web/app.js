"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const n = (x, d = 2) => x == null ? "-" : Number(x).toLocaleString(undefined, {minimumFractionDigits: d, maximumFractionDigits: d});
const px = x => x == null ? "-" : Number(x).toLocaleString(undefined, {maximumSignificantDigits: 6});
const pct = (x, d = 1) => x == null ? "-" : (x >= 0 ? "+" : "") + (100 * x).toFixed(d) + "%";
const tm = t => new Date(t * 1000).toLocaleString(undefined, {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});
const key = new URLSearchParams(location.search).get("key") || "";
const MODES = {paper: "Demo", dry_run: "Read-only", live: "LIVE"};
const sym = s => String(s || "").split(":")[0].replace("/", "");            // BTC/USDT:USDT -> BTCUSDT, the way exchanges write a pair
const SIZE_FIELDS = ["size_mode", "leverage", "exchange_leverage", "risk_pct", "room_mult", "outage_stop_pct"];
const FILTER_FIELDS = ["long_only", "min_volume_ratio", "min_buy_pct", "flow_window"];
// Settings in plain words. Profit levels are typed as a % gain on the starting balance (kept by the bot as a multiple of it);
// `calc` adds the figure in USDT under the field while you type.
const baseOf = v => isFinite(v.base_stake_usdt) && v.base_stake_usdt > 0 ? v.base_stake_usdt : (S && S.base) || 0;
const usdt0 = x => isFinite(x) ? n(x, x >= 1000 ? 0 : 2) + " USDT" : "";
const RULES = {
  base_stake_usdt: {label: "Starting balance (USDT)", type: "num", hint: "The money you trade with. The profit levels below are counted from it."},
  goal_multiple: {label: "Account TP: take profit when the account is up", type: "gain",
                  hint: "At this profit the bot closes every position and takes the profit out, then starts again from the starting balance.",
                  calc: v => isFinite(v.goal_multiple) ? "That is at " + usdt0(baseOf(v) * v.goal_multiple) + "." : ""},
  floor_on: {label: "Account trailing stop", type: "bool", hint: "protects gains: closes every position if the account falls back from its highest point"},
  floor_arm_multiple: {label: "Start protecting when the account is up", type: "gain",
                       hint: "The trailing stop does nothing until the account has reached this profit.",
                       calc: v => isFinite(v.floor_arm_multiple) ? "That is at " + usdt0(baseOf(v) * v.floor_arm_multiple) + "." : ""},
  floor_trail_pct: {label: "Then close everything after a fall of", type: "pct",
                    hint: "Measured from the account's highest point. Exchanges call this the callback rate.",
                    calc: v => isFinite(v.floor_trail_pct) && isFinite(v.floor_arm_multiple)
                      ? `Example: highest point ${usdt0(baseOf(v) * v.floor_arm_multiple)}, closes at ${usdt0(baseOf(v) * v.floor_arm_multiple * (1 - v.floor_trail_pct))}.` : ""},
  floor_cooldown_hours: {label: "After it closes everything, wait", type: "num", unit: "hours", hint: "No new positions open for this long."},
  max_account_leverage: {label: "Max size of all positions together", type: "num", unit: "x account",
                         hint: "All open positions added up, as a multiple of your account's equity. 2 = up to twice your account.",
                         calc: v => S && isFinite(v.max_account_leverage) ? "Right now: up to " + usdt0(S.equity * v.max_account_leverage) + "." : ""},
  max_position_leverage: {label: "Max size of one pair's position", type: "num", unit: "x account",
                          hint: "The most a single pair may hold, as a multiple of your account's equity.",
                          calc: v => S && isFinite(v.max_position_leverage) ? "Right now: up to " + usdt0(S.equity * v.max_position_leverage) + "." : ""},
  foreign_positions: {label: "If a manual position is over these limits", type: "choice", hint: "", choices: ["cap", "alert", "ignore"]},
  lock_hours: {label: "Wait before a riskier change applies", type: "num", unit: "hours",
               hint: "0 = right away. With a number here, changes that raise risk (higher limits, a wider or switched-off trailing stop) wait this long. Safer changes always apply at once."},
  destination: {label: "Send profit to", type: "choice", hint: "", choices: ["spot", "external"]},
  coin: {label: "Coin", type: "text", hint: "The coin the profit is sent as, for example USDC."},
  network: {label: "Network", type: "text", hint: "As the exchange names it, for example SOL."},
  address: {label: "Withdrawal address", type: "text", hint: "Your own wallet address. It must also be saved in the exchange's withdrawal address book."},
  min_withdraw: {label: "Smallest withdrawal", type: "num", hint: "Smaller amounts wait in the spot wallet."},
  min_bank_usdt: {label: "Smallest profit to take out (USDT)", type: "num", hint: "Less than this above the starting balance stays in the account."},
  wallet_includes_upnl: {label: "Wallet balance already includes unrealized PNL", type: "bool", hint: "leave off. Turn on only if the equity shown here differs from the exchange's own app by exactly your unrealized PNL"},
};
// what each choice means, shown in the list instead of the stored word
const CHOICE_LABELS = {
  foreign_positions: {cap: "Reduce it to the limit", alert: "Only alert me", ignore: "Leave it alone"},
  destination: {spot: "The exchange's spot wallet", external: "My own wallet (withdraw)"},
  size_mode: {fixed: "I set the size and leverage", auto: "The bot picks the leverage for each trade"},
};
const gainTxt = m => (m >= 1 ? "+" : "") + +((m - 1) * 100).toFixed(4) + "%";
function setVal(k, v) {                              // a setting's value the way the form shows it
  const f = RULES[k] || {};
  if (typeof v === "boolean") return v ? "On" : "Off";
  if (f.type === "gain") return gainTxt(v);
  if (f.type === "pct") return +(100 * v).toFixed(4) + "%";
  if (f.type === "choice") return (CHOICE_LABELS[k] || {})[v] || v;
  return v + (f.unit ? " " + f.unit : "");
}
const PROGRAM = {
  taker: {label: "Taker fee", type: "pct", hint: "What the exchange charges you on a market order. Used for Demo mode and for the bot's profit figures."},
  maker: {label: "Maker fee", type: "pct", hint: "What it charges on a limit order that waits in the order book."},
  slippage: {label: "Slippage", type: "pct", hint: "The small price difference a market order usually loses. Used for the bot's profit figures only."},
  funding_per_day: {label: "Funding rate per day", type: "pct", hint: "Used in the strategy statistics only."},
  poll_seconds: {label: "Check the market every", type: "num", unit: "seconds", hint: "How often the bot checks positions, orders and signals and acts on them. 5 to 600. Prices and PNL on the screen do not wait for this: they update every 2 seconds."},
  session_hours: {label: "Stay signed in for", type: "num", unit: "hours", hint: "After this the app asks for the password again."},
  heartbeat_url: {label: "Outside monitor address (optional)", type: "text", hint: "A ping address from a service such as healthchecks.io. It alerts you if the bot itself stops."},
  ntfy_topic: {label: "Alert name", type: "text", hint: "12 or more letters and digits. It works like a password: anyone who knows it can read your alerts."},
  daily_report: {label: "Daily report at", type: "text", hint: "A time like 21:00 (24-hour clock, this computer's time). Once a day the bot sends your balance, the day's closed trades and their result after fees, open positions and running grids. Leave empty for off."},
  home_network: {label: "Also allow devices on my home network", type: "bool", hint: "plain http: fine at home. Keys and mode stay locked from there"},
  port: {label: "Port", type: "num", hint: "The number in the app's address. Leave 8787 unless another program uses it."},
};
const LOCAL = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);   // the app opened on the bot's own computer
let UPD = null, S = null, META = null, KEYS = null, APPSET = null, tab = "overview", loginShown = false, okFn = null, toastTimer = 0, busy = false;
const curEx = () => KEYS && KEYS.exchanges ? KEYS.exchanges.find(e => e.current) : null;
const EXN = () => (S && S.exchange) || (curEx() || {}).name || "the exchange";
function showEx() { const e = $("exch"), name = (S && S.exchange) || (curEx() || {}).name; e.hidden = !name; e.textContent = name || ""; }

// ---------------------------------------------------------------- talking to the bot
async function post(path, body) {
  try {
    const r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json", "X-TB": "1"},
                                 body: JSON.stringify(body || {}), cache: "no-store", credentials: "same-origin"});
    let j = {};
    try { j = await r.json(); } catch (e) { /* empty body */ }
    return {status: r.status, body: j};
  } catch (e) {
    return {status: 0, body: {error: "no connection to the bot"}};
  }
}

async function cmd(name, args, password, fail) {
  if (busy) { toast("Still sending the last change. Try again in a moment."); return false; }
  busy = true;
  closeSheet();                                   // the window closes at once; the answer arrives as a message
  toast("Sending...", false, true);
  let r;
  try { r = await post("api/cmd", {name, args: args || {}, password}); } finally { busy = false; }
  if (r.status === 403 && r.body.need_password) {
    $("toast").hidden = true;
    passwordSheet(r.body.error, pw => cmd(name, args, pw, fail));
    return false;
  }
  if (r.status === 401) { showLogin(r.body); return false; }
  const ok = r.status === 200 && r.body.ok;
  toast(ok ? (r.body.msg || "Done.") : (fail || "Not saved: ") + (r.body.msg || r.body.error || "no answer from the bot"), !ok);
  await tick();
  return ok;
}

async function call(path, body) {
  if (busy) { toast("Still sending the last change. Try again in a moment."); return false; }
  busy = true;
  closeSheet();
  toast("Sending...", false, true);
  let r;
  try { r = await post(path, body); } finally { busy = false; }
  if (r.status === 401) { showLogin(r.body); return false; }
  const ok = r.status === 200 && r.body.ok;
  toast(ok ? (r.body.msg || "Done.") : "Not saved: " + (r.body.msg || r.body.error || "no answer from the bot"), !ok);
  await tick();
  return ok;
}

const PAGE = document.documentElement.dataset.page || "";
function freshen() {                              // the bot was updated and now serves a newer page than this one: reload, once, but not in the
  if (!PAGE || !S.page || S.page === PAGE) return false;                            // middle of an order form or while something is typed
  if (!$("sheet").hidden || busy || /^(INPUT|SELECT|TEXTAREA)$/.test((document.activeElement || {}).tagName || "")) return false;
  try {
    if (sessionStorage.getItem("fresh") === S.page) return false;                    // reloaded for this one already
    sessionStorage.setItem("fresh", S.page);
    sessionStorage.setItem("back", tab);
  } catch (e) { return false; }
  location.reload();
  return true;
}

let polling = false, fullAt = 0;
async function poll() {                           // every 2 seconds: the small live answer, and everything only when the bot has finished a check
  if (polling || document.hidden) return;
  polling = true;
  try {
    const due = Date.now() - fullAt >= 5000;
    if (!S || S.starting || loginShown || !S.positions) { if (due || (S && S.starting)) await tick(); return; }
    let r = null;
    try { r = await fetch("api/live", {cache: "no-store", credentials: "same-origin"}); } catch (e) { return age("no connection", true); }
    if (!r.ok) { if (due) await tick(); return; }
    const L = await r.json();
    S.page = L.page;
    if (freshen()) return;
    if (!L.time || L.time !== S.time || !L.positions || L.positions.length !== S.positions.length || !!L.fail !== !!S.fail) return await tick();
    for (const k of ["upnl", "equity", "account_leverage", "prices", "price_age"]) if (L[k] !== undefined) S[k] = L[k];
    for (const [mine, now] of [[S.positions, L.positions], [S.top || [], L.top || []]])
      for (const x of now) { const o = mine.find(y => y.symbol === x.symbol && y.side === (x.side === undefined ? y.side : x.side)); if (o) Object.assign(o, x); }
    render();
  } finally { polling = false; }
}

async function tick() {
  fullAt = Date.now();
  let r;
  try {
    r = await fetch("api/status" + (key ? "?key=" + encodeURIComponent(key) : ""), {cache: "no-store", credentials: "same-origin"});
  } catch (e) { return age("no connection", true); }
  if (r.status === 401) { return showLogin(await r.json().catch(() => ({}))); }
  if (!r.ok) return age("no connection", true);
  S = await r.json();
  loginShown = false;
  if (freshen()) return;
  if (!META) {
    const m = await fetch("api/meta", {cache: "no-store", credentials: "same-origin"}).catch(() => null);
    if (m && m.ok) META = await m.json();
  }
  if (S.starting || tab === "rules" || !KEYS) {
    const k = await fetch("api/keys", {cache: "no-store", credentials: "same-origin"}).catch(() => null);
    if (k && k.ok) KEYS = await k.json();
    const a = await fetch("api/app", {cache: "no-store", credentials: "same-origin"}).catch(() => null);
    if (a && a.ok) APPSET = await a.json();
  }
  if (S.starting) return renderStarting();
  render();
  fromAlert();
  maybePlan();
}

function fromAlert() {                            // an alert's Open long / Open short button: #order=BTC%2FUSDT%3AUSDT&side=long
  const q = new URLSearchParams(location.hash.slice(1)), symbol = q.get("order"), side = q.get("side");
  if (!symbol) return;
  history.replaceState(null, "", location.pathname + location.search);
  if (!/^[A-Z0-9]+\/USDT:USDT$/.test(symbol) || !["long", "short"].includes(side)) return;
  if (!$("sheet").hidden) closeSheet();
  orderSheet(symbol, side);
}

function age(text, bad) { $("age").textContent = text; $("age").className = "tag" + (bad ? " stale" : ""); }

function toast(msg, err, stay) {
  const t = $("toast");
  t.textContent = msg + (err ? "  (tap to close)" : ""); t.className = err ? "err" : ""; t.hidden = false;
  t.onclick = () => { t.hidden = true; };
  clearTimeout(toastTimer);
  if (!err && !stay) toastTimer = setTimeout(() => { t.hidden = true; }, 4000);      // an error stays until it is tapped
  else if (stay) toastTimer = setTimeout(() => { t.hidden = true; }, 25000);
}

// ---------------------------------------------------------------- sign-in
function showLogin(j) {
  $("tabs").hidden = true; age(j.needs_setup ? "first run" : "signed out"); $("mode").textContent = ""; $("exch").hidden = true;
  if (loginShown) return;
  loginShown = true;
  if (j.needs_setup && !j.local) {
    $("main").innerHTML = `<div class="card"><h2>First run</h2><div class="empty">The app has no password yet. Create it on the computer that runs the bot:
      open http://localhost:8787 there. After that you can sign in from here.</div></div>`;
    return;
  }
  if (j.needs_setup) {
    $("main").innerHTML = `<div class="card"><h2>Welcome. Create your app password</h2>
      <p class="sub">It protects everything this app can do: orders, transfers, API keys. At least 10 characters. If you ever forget it, right-click the bot's icon
      by the clock on this computer and choose "Forgot the app password".</p>
      <label class="f">Password<input type="password" id="np1" autocomplete="new-password"></label>
      <label class="f">Password again<input type="password" id="np2" autocomplete="new-password"></label>
      <div class="acts"><button class="pri" data-act="setup">Create password</button></div><p class="sub" id="loginmsg"></p></div>`;
    $("np1").focus();
    return;
  }
  $("main").innerHTML = `<div class="card"><h2>Sign in</h2>
    <label class="f">Password<input type="password" id="pw" autocomplete="current-password"></label>
    <div class="acts"><button class="pri" data-act="login">Sign in</button></div>
    <p class="sub" id="loginmsg">${j.locked ? "Too many wrong passwords. Sign-in is locked for " + (Math.floor(j.locked / 60) + 1) + " min." : ""}</p></div>`;
  $("pw").focus();
}

async function setup() {
  if ($("np1").value !== $("np2").value) { $("loginmsg").textContent = "The two passwords are not the same."; return; }
  const r = await post("api/setup", {password: $("np1").value});
  if (r.status === 200) { loginShown = false; $("main").innerHTML = ""; return tick(); }
  $("loginmsg").textContent = r.body.error || "could not create the password";
}

async function login() {
  const r = await post("api/login", {password: $("pw").value});
  if (r.status === 200) { loginShown = false; $("main").innerHTML = ""; return tick(); }
  $("loginmsg").textContent = r.body.error || "sign-in failed";
  $("pw").value = "";
}

// ---------------------------------------------------------------- sheets (dialogs and forms)
function openSheet(html, onOk) {
  $("sheetbox").innerHTML = html; $("sheet").hidden = false; $("sheetbox").scrollTop = 0; okFn = onOk || null;
  const f = $("sheetbox").querySelector("input,select");
  if (f) f.focus();
}
function closeSheet() { $("sheet").hidden = true; $("sheetbox").innerHTML = ""; okFn = null; }
const acts = (ok, danger) => `<div class="acts"><button data-act="cancel">Cancel</button><button class="${danger ? "danger" : "pri"}" data-act="ok">${esc(ok)}</button></div>`;

function confirmSheet(title, text, ok, fn, danger) {
  openSheet(`<h3>${esc(title)}</h3><p>${esc(text)}</p>${acts(ok, danger)}`, fn);
}
function passwordSheet(why, fn) {
  openSheet(`<h3>Password</h3><p>${esc(why)}</p><label class="f">Password<input type="password" id="pw2" autocomplete="current-password"></label>${acts("Confirm")}`,
            () => fn($("pw2").value));
}

function field(k, v, f) {
  if (k[0] === "#") return `<h4 class="grp">${esc(k.slice(1))}</h4>`;
  if (!f) return "";
  return `<div data-f="${k}">${fieldInner(k, v, f)}</div>`;
}

function fieldInner(k, v, f) {
  const at = `id="f_${k}" data-k="${k}"`;
  if (f.type === "bool") {
    return `<label class="c"><input type="checkbox" ${at} data-t="bool"${v ? " checked" : ""}><span>${esc(f.label)}${f.hint ? ` <span class="sub">(${esc(f.hint)})</span>` : ""}</span></label>`;
  }
  let input;
  if (f.type === "choice") {
    const lab = f.labels || CHOICE_LABELS[k] || {};
    input = `<select ${at} data-t="text">${f.choices.map(c => `<option value="${esc(c)}"${c === v ? " selected" : ""}>${esc(lab[c] || c)}</option>`).join("")}</select>`;
  } else if (f.type === "gain") {                     // a multiple of the starting balance, typed as the % gain it stands for
    input = `<div class="unit"><input type="number" inputmode="decimal" step="any" ${at} data-t="gain" data-l="${esc(f.label)}" value="${+((v - 1) * 100).toFixed(6)}"><i>%</i></div>`;
  } else if (f.type === "pct") {
    input = `<div class="unit"><input type="number" inputmode="decimal" step="any" ${at} data-t="pct" data-l="${esc(f.label)}" value="${+(v * 100).toFixed(6)}"><i>%</i></div>`;
  } else if (f.type === "text") {
    input = `<input type="text" ${at} data-t="text" value="${esc(v)}" autocapitalize="off" autocomplete="off" spellcheck="false">`;
  } else {
    input = `<input type="number" inputmode="decimal" step="any" ${at} data-t="num" data-l="${esc(f.label)}" value="${esc(v)}">`;
    if (f.unit) input = `<div class="unit">${input}<i>${esc(f.unit)}</i></div>`;
  }
  const hint = f.hint || "", dot = f.calc && hint && !/[.!?]$/.test(hint) ? "." : "";
  return `<label class="f">${esc(f.label)}${input}${hint || f.calc ? `<span class="h">${esc(hint + dot)}${f.calc ? ` <b data-calc="${k}"></b>` : ""}</span>` : ""}</label>`;
}

function readForm() {
  const out = {};
  for (const el of $("sheetbox").querySelectorAll("[data-k]")) {
    const t = el.dataset.t;
    if (t === "bool") out[el.dataset.k] = el.checked;
    else if (t === "text") out[el.dataset.k] = el.value.trim();
    else {
      const x = Number(el.value);
      if (el.value.trim() === "" || !isFinite(x)) throw new Error(el.dataset.l + " needs a number");
      out[el.dataset.k] = t === "pct" ? x / 100 : t === "gain" ? 1 + x / 100 : x;
    }
  }
  return out;
}

let FORM_DESCS = null;                               // the descriptions of the form that is open, for the live figures

function syncCalc() {                                // the figure in USDT under a field, redone as you type
  const box = $("sheetbox"), marks = box.querySelectorAll("[data-calc]");
  if (!marks.length || !FORM_DESCS) return;
  const v = {};
  for (const el of box.querySelectorAll("[data-k]")) {
    const t = el.dataset.t, x = el.value.trim() === "" ? NaN : Number(el.value);
    v[el.dataset.k] = t === "bool" ? el.checked : t === "text" ? el.value : t === "pct" ? x / 100 : t === "gain" ? 1 + x / 100 : x;
  }
  for (const m of marks) {
    const f = FORM_DESCS[m.dataset.calc];
    let text = "";
    try { text = f && f.calc ? f.calc(v) : ""; } catch (e) { text = ""; }
    m.textContent = text;
  }
}

const FLOOR_FIELDS = ["floor_arm_multiple", "floor_trail_pct", "floor_cooldown_hours"];

function syncForm() {
  const m = $("f_size_mode"), show = (k, on) => { const el = $("sheetbox").querySelector(`[data-f="${k}"]`); if (el) el.hidden = !on; };
  const ta = $("f_tp_auto"), fx = $("f_fixed_pct");  // fixed %: TP % and DCA step %; else units, the slow-day TP only while the TP follows volatility
  if (fx) { for (const k of ["tp_pct", "dca_pct"]) show(k, fx.checked); for (const k of ["vol_target", "vol_step", "tp_auto"]) show(k, !fx.checked); }
  if (ta) show("vol_target_min", ta.checked && !(fx && fx.checked));
  const ga = $("f_grid_auto");                       // auto range: hours back; set by hand: lowest and highest price
  if (ga) { show("grid_hours", ga.checked); show("grid_low", !ga.checked); show("grid_high", !ga.checked); }
  const rv = $("f_flip_on");                         // the min. profit shows only while reversing is on
  if (rv) show("flip_min_usdt", rv.checked);
  const fl = $("f_floor_on");                        // the trailing stop's own settings show only while it is on
  if (fl) for (const k of FLOOR_FIELDS) {
    show(k, fl.checked);
    if (!fl.checked && $("f_" + k)) $("f_" + k).value = $("f_" + k).defaultValue;       // hidden again: back to the saved value
  }
  syncCalc();
  if (!m) return;
  show("risk_pct", m.value === "auto"); show("room_mult", m.value === "auto");
  show("leverage", true); show("outage_stop_pct", m.value !== "auto");
}

function strategyKeys(id) {
  const k = META.kinds[id], common = k.common || META.common;
  const size = common.filter(c => SIZE_FIELDS.includes(c)), filt = common.filter(c => FILTER_FIELDS.includes(c));
  return ["#Strategy", "name", "symbol"].concat(k.fields, ["#Size and leverage"], size, filt.length ? ["#Filters (optional)"] : [], filt);
}

function descsFor(id, x) {
  const d = Object.assign({}, META.fields), h = META.kinds[id].hints || {};
  for (const [k, v] of Object.entries(h)) d[k] = Object.assign({}, d[k], {label: v[0], hint: v[1]});
  const add = (k, calc) => { if (d[k]) d[k] = Object.assign({}, d[k], {calc}); };
  if (SLAD.includes(id) || id === "ladder" || id === "grid") {    // what the numbers come to on your account right now
    add("risk_pct", v => S && isFinite(v.risk_pct) ? `Right now: ${usdt0(S.equity * v.risk_pct)} of margin`
      + (isFinite(v.exchange_leverage) && v.exchange_leverage >= 1 ? `, a position of up to ${usdt0(S.equity * v.risk_pct * v.exchange_leverage)} at ${v.exchange_leverage}x.` : ".") : "");
  }
  const u = x && ((x.fastsig && x.fastsig.unit) || (x.lad && x.lad.unit));     // the pair's usual 15-minute move, as the bot last measured it
  if (SLAD.includes(id) && u > 0) {
    const now = k => v => isFinite(v[k]) ? `On ${sym(x.symbol)} right now: about ${(100 * Math.max(0.002, v[k] * u)).toFixed(2)}%.` : "";
    add("vol_target", now("vol_target")); add("vol_step", now("vol_step")); add("vol_target_min", now("vol_target_min"));
  }
  return d;
}

function presetsHtml(id) {
  const k = META.kinds[id];
  if (!k.presets) return "";
  let h = `<h4 class="grp">Presets</h4><p class="sub">Tap one to fill the form.</p>`;
  k.presets.forEach((p, i) => { h += `<button class="pick" data-act="preset" data-kind="${esc(id)}" data-i="${i}"><b>${esc(p.label)}</b></button>`; });
  return h;
}

function applyPreset(id, i) {
  const p = META.kinds[id].presets[i];
  for (const [k, v] of Object.entries(p.fields)) {
    const el = $("f_" + k);
    if (el && el.type === "checkbox") el.checked = !!v;
    else if (el) el.value = el.dataset.t === "pct" ? +(v * 100).toFixed(6) : v;
  }
  syncCalc();
  toast(p.label + " filled in. Review and save.");
}

function formSheet(title, intro, keys, values, descs, ok, fn) {
  const body = keys.map(k => field(k, values[k], descs[k])).join("");
  FORM_DESCS = descs;
  openSheet(`<h3>${esc(title)}</h3>${intro}${body}${acts(ok)}`, () => {
    let v;
    try { v = readForm(); } catch (e) { return toast(e.message, true); }
    fn(v);
  });
  syncForm();
}

// ---------------------------------------------------------------- panes
let posView = "positions";
const pnlc = v => v >= 0 ? "good" : "bad";
const signed = (v, d = 2) => (v >= 0 ? "+" : "-") + n(Math.abs(v), d);
const cap1 = t => t[0].toUpperCase() + t.slice(1);
const cell = (k, v, cls) => `<div${cls ? ` class="${cls}"` : ""}><div class="k">${k}</div><div class="v">${v}</div></div>`;
const dist = (to, from) => (Math.abs(to / from - 1) * 100).toFixed(2) + "% " + (to >= from ? "above" : "below") + " mark";
const oAt = x => x.price || x.trigger;
const levx = p => p.leverage ? (Math.round(p.leverage * 10) / 10) + "x" : "";
const WHY = {goal: "Account TP", floor: "Trailing stop", manual: "Manual"};
const guards = () => S && S.floor_on === false ? "The account TP and the position limits" : "The account TP, the trailing stop and the position limits";
const ordersNote = s => s.orders_at == null ? (s.orders_error ? "Open orders could not be read: " + esc(s.orders_error) : "Loading open orders.") : "";

function splitBoard(ls) {
  // trades that placed orders are the account's results; signals-only ones never touched the account
  const line = b => `${b.n} trade${b.n === 1 ? "" : "s"} · ${b.won} won · ${b.liq} liquidated · PNL ${money(b.usdt)}`;
  if (!ls.real) return `${ls.n} closed · ${ls.won} won`;
  return (ls.real.n ? line(ls.real) : "No trades with orders yet.") + (ls.book.n ? `<br><span class="sub">Signals only, no orders: ${line(ls.book)}</span>` : "");
}

function orderRow(x, p) {                        // one open order, listed the way an exchange lists it
  const closing = x.role === "target" || x.role === "close" || x.role === "stop" || !!x.reduce;
  const long = p ? p.side === "long" : closing ? x.side === "sell" : x.side === "buy";
  const type = x.role === "stop" ? "SL" : x.role === "target" ? (x.price ? "TP · Limit" : "TP") : x.price ? "Limit" : "Trigger";
  const tag = p && p.managed === "ladder" && x.role === "re-entry" ? " · DCA order" : "";
  return `<div class="item"><div class="l"><div class="t">${esc(sym(x.symbol || (p && p.symbol)))} <span class="${long !== closing ? "good" : "bad"}">${closing ? "Close" : "Open"} ${long ? "long" : "short"}</span></div>
      <div class="sub">${type} · ${x.usdt == null ? "Entire position" : n(x.usdt, 0) + " USDT"}${tag}</div></div>
    <div class="r"><div><b>${px(oAt(x))}</b></div>${p ? `<div class="sub">${dist(oAt(x), p.mark)}</div>` : ""}
      ${x.can_cancel ? `<button class="small danger ctl" data-act="o-cancel" data-symbol="${esc(x.symbol)}" data-id="${esc(x.id)}">Cancel</button>` : ""}</div></div>`;
}

function ordersSheet(symbol, side) {
  const p = (S.positions || []).find(x => x.symbol === symbol && x.side === side);
  if (!p) return;
  const o = p.orders || [];
  let h = `<h3>${esc(sym(symbol))} · Open orders</h3>
    <p>${cap1(p.side)}${p.leverage ? " " + levx(p) : ""} · Size ${n(p.notional, 0)} USDT · Entry price ${px(p.entry)} · Last price ${px(p.mark)} · Unrealized PNL <span class="${pnlc(p.upnl)}">${signed(p.upnl)} USDT</span></p>`;
  if (S.orders_at == null) h += `<div class="empty">${ordersNote(S)}</div>`;
  else if (!o.length) h += `<div class="empty">No open orders.</div>`;
  h += o.map(x => orderRow(x, p)).join("");
  if (S.orders_at != null) h += `<p class="sub">${S.mode === "paper" ? "Demo account" : esc(EXN())} · updated ${new Date(S.orders_at * 1000).toLocaleTimeString()}${S.orders_error ? " · last update failed: " + esc(S.orders_error) : ""}</p>`;
  openSheet(h + `<div class="acts"><button data-act="cancel">Close</button></div>`);
}

function posCard(p, s) {                         // a position, with the fields an exchange shows for it
  const o = p.orders || [], tp = o.find(x => x.role === "target"), sl = o.find(x => x.role === "stop");
  const adds = o.filter(x => x.role === "re-entry" || x.role === "add"), roi = p.margin > 0 ? p.upnl / p.margin : null;
  let extra = ordersNote(s);
  if (!extra && adds.length) {
    const next = adds.reduce((a, b) => Math.abs(oAt(b) - p.mark) < Math.abs(oAt(a) - p.mark) ? b : a);
    extra = `${adds.length} ${p.managed === "ladder" ? "DCA" : "add"} order${adds.length > 1 ? "s" : ""} open · next at ${px(oAt(next))}`;
  }
  return `<div class="pcard">
    <div class="phead"><div><b>${esc(sym(p.symbol))}</b> <span class="chip ${p.side === "long" ? "long" : "short"}">${cap1(p.side)}</span>${p.leverage ? ` <span class="chip">${levx(p)}</span>` : ""} ${chartBtn(p.symbol)}</div>
      <span class="sub">${p.owner ? esc(p.owner) : "Manual"}</span></div>
    <div class="pgrid two"><div><div class="k">Unrealized PNL (USDT)</div><div class="v2 ${pnlc(p.upnl)}">${signed(p.upnl)}</div></div>
      <div class="ra"><div class="k">ROI</div><div class="v2 ${pnlc(p.upnl)}">${roi == null ? "-" : pct(roi, 2)}</div></div></div>
    <div class="pgrid">${cell("Size (USDT)", n(p.notional, 0))}${cell("Margin (USDT)", n(p.margin))}${cell("Est. liq. price", p.liq ? px(p.liq) : "--", "ra")}
      ${cell("Entry price", px(p.entry))}${cell("Last price", px(p.mark))}${cell("TP / SL", (tp ? px(oAt(tp)) : "--") + " / " + (sl ? px(oAt(sl)) : "--"), "ra")}</div>
    ${extra ? `<div class="sub" style="margin-top:8px">${extra}</div>` : ""}
    <div class="pbtns ctl"><button class="small" data-act="of-open" data-sym="${esc(p.symbol)}" data-side="${esc(p.side)}">Add</button>
      <button class="small" data-act="of-open" data-sym="${esc(p.symbol)}" data-side="${p.side === "long" ? "short" : "long"}">Close</button>
      <button class="small" data-act="orders" data-symbol="${esc(p.symbol)}" data-side="${esc(p.side)}">Orders${o.length ? " (" + o.length + ")" : ""}</button>
      ${!p.owner && p.plan ? `<button class="small" data-act="plan" data-symbol="${esc(p.symbol)}" data-side="${esc(p.side)}">DCA + TP</button>` : ""}</div></div>`;
}

function overview(s) {
  const lo = Math.min(s.base * 0.8, s.equity * 0.95, s.floor || Infinity), hi = Math.max(s.goal * 1.05, s.equity * 1.02);
  const at = x => Math.max(0, Math.min(100, 100 * (x - lo) / (hi - lo))).toFixed(1);
  const up = s.upnl || 0, pos = s.positions || [], other = s.other_orders || [];
  const nOrders = pos.reduce((a, p) => a + (p.orders || []).length, 0) + other.length;
  const used = s.margin_used || 0, tot = used + Math.max(s.available || 0, 0);
  let h = "";
  if (s.hold) h += `<div class="card note"><h2>Profit is ready to transfer</h2>All positions are closed and <b>${n(s.hold.usdt)} USDT</b> is above the starting balance (${esc(WHY[s.hold.reason] || s.hold.reason)}, ${tm(s.hold.t)}).
    This version does not transfer funds on ${esc(EXN())}. Transfer it yourself in the ${esc(EXN())} app, or raise the starting balance in Settings. Then press Resume: the account TP and the trailing stop restart from the current balance.
    <div class="row ctl"><button class="pri" data-act="resume">Resume</button></div></div>`;
  else if (s.paused) h += `<div class="card note"><b>Strategies paused.</b> They are not opening or closing positions. ${guards()} stay active.
    <div class="row ctl"><button class="pri" data-act="resume">Resume</button></div></div>`;
  if (s.cooldown_until) h += `<div class="card note">No new positions until ${tm(s.cooldown_until)} (cooldown after the trailing stop).</div>`;
  if (s.bank_job) {
    const j = s.bank_job;
    h += `<div class="card note"><h2>Take profit in progress</h2>Step: <b>${esc(j.stage)}</b>${j.amount ? " · " + n(j.amount) + " USDT" : ""} · started ${tm(j.started)}${j.errors ? ` · <span class="bad">${j.errors} failed tries, still retrying</span>` : ""}</div>`;
  }
  h += `<div class="card"><div class="k">Total equity (USDT)</div><div class="big">${n(s.equity)}</div>
    <div class="sub">Unrealized PNL <span class="${pnlc(up)}">${signed(up)}</span></div>
    <div class="pgrid" style="margin-top:12px">${cell("Wallet balance", n(s.wallet))}${cell("Available", n(s.available))}${cell("Used margin", n(used), "ra")}</div>
    <div class="mbar" title="share of the margin that is in use"><i style="width:${tot > 0 ? Math.min(100, 100 * used / tot).toFixed(1) : 0}%"></i></div>
    ${s.off ? "" : `<div class="onoff ctl"><span class="sub">Bot is <b class="good">on</b></span><button class="small danger" data-act="bot-off">Turn the bot off</button></div>`}
    ${s.off ? "" : `<div class="onoff ctl"><span class="sub">Advisor <b class="${s.advisor ? "good" : ""}">${s.advisor ? "on" : "off"}</b></span><span class="nowrap"><button class="small" data-act="sc-open">Scorecard</button> <button class="small" data-act="${s.advisor ? "adv-off" : "adv-on"}">${s.advisor ? "Turn off" : "Turn on"}</button></span></div>`}</div>`;
  h += `<div class="card"><div class="stabs"><button class="${posView === "positions" ? "on" : ""}" data-act="pos-view" data-view="positions">Positions (${pos.length})</button>
    <button class="${posView === "orders" ? "on" : ""}" data-act="pos-view" data-view="orders">Open orders (${nOrders})</button></div>`;
  if (posView === "positions") {
    if (!pos.length) h += `<div class="empty">No open positions.</div>`;
    h += pos.map(p => posCard(p, s)).join("");
    if (pos.length > 1) h += `<div class="row ctl"><button class="danger" data-act="closeall">Close all</button></div>`;
  } else {
    const note = ordersNote(s);
    if (note) h += `<div class="empty">${note}</div>`;
    else if (!nOrders) h += `<div class="empty">No open orders.</div>`;
    for (const p of pos) h += (p.orders || []).map(x => orderRow(x, p)).join("");
    h += other.map(x => orderRow(x, null)).join("");
  }
  h += `</div>` + alertsCard(s) + `<div class="card"><h2>Account TP &amp; trailing stop</h2>
    <div class="track"><div class="fill" style="width:${at(s.equity)}%"></div>
      <div class="mark" style="left:${at(s.base)}%"><span>start</span></div>
      ${s.floor ? `<div class="mark up" style="left:${at(s.floor)}%"><span>stop</span></div>` : ""}
      <div class="mark" style="left:${at(s.goal)}%"><span>TP</span></div></div>
    <div class="grid">${cell("Starting balance", n(s.base))}${cell("Account TP", n(s.goal))}
      ${cell("Equity peak", n(s.high))}${cell("Trailing stop", s.floor_on === false ? "Off" : s.floor ? "closes at " + n(s.floor) : "starts at " + n(s.floor_arms_at))}
      ${cell("Total position size", (s.account_leverage == null ? "-" : s.account_leverage.toFixed(2) + "x") + ` <span class="sub">/ max ${s.max_account_leverage}x</span>`)}
      ${cell("Profit taken out", `<span class="good">${n(s.banked_total)}</span>`)}</div>
    <div class="sub" style="margin-top:10px">Profit transfer: ${esc(s.bank_to)}</div>
    <div class="row ctl">${s.paused || s.off ? "" : `<button data-act="pause">Pause strategies</button>`}${s.off ? "" : `<button data-act="cashout">Take profit now</button>`}</div></div>`;
  if (s.banked.length) {
    h += `<div class="card"><h2>Profit taken out</h2>`;
    for (const b of s.banked.slice().reverse()) {
      h += `<div class="item"><div class="l"><div class="t">${n(b.usdt)} USDT <span class="sub">${esc(WHY[b.reason] || b.reason)}</span></div><div class="sub">${tm(b.t)} · ${esc(b.note)}</div></div></div>`;
    }
    h += `</div>`;
  }
  return h;
}

function score(b) {
  if (!b || (!b.n && !b.pos)) return "No signals yet.";
  let t = b.n ? `${b.n} closed · ${b.wins} won (${Math.round(100 * b.wins / b.n)}%) · avg. PNL <b>${pct(b.sum / b.n, 2)}</b> · total <b>${pct(b.eq - 1)}</b>`
              : "No closed signals yet.";
  if (b.n) t += `<br>At the strategy's leverage (avg. ${(b.levsum / b.n).toFixed(1)}x): avg. ROI <b>${pct(b.msum / b.n, 1)}</b> per trade · ${b.liqs} liquidated`;
  if (b.pos) t += `<br>Open now: ${b.pos > 0 ? "long" : "short"} from ${px(b.entry)}${b.lev ? " at " + b.lev + "x" : ""} · PNL ${pct(b.open, 2)} before fees`;
  return t;
}

const SLAD = ["signal_ladder", "range_reversal"];
const isLad = x => x.kind === "ladder" || SLAD.includes(x.kind);
const CAN_BT = ["signal_ladder", "range_reversal", "grid", "ladder", "ema_trend", "breakout", "macd", "rsi", "bollinger", "confluence"];
const sizeText = x => isLad(x) || x.kind === "grid" ? `${(100 * x.risk_pct).toFixed(0)}% of equity as margin, ${x.exchange_leverage}x`
  : x.size_mode === "auto" ? `${(100 * x.risk_pct).toFixed(1)}% of equity as margin, auto leverage up to ${x.exchange_leverage}x` : `${x.leverage}x equity`;
const ruleLabel = x => { const k = META ? META.kinds[x.kind] : null; return (k ? k.label.split(" (")[0] : x.kind) + (k && k.fields.includes("timeframe") ? ", " + x.timeframe : ""); };

function coinsPanel(s) {
  const top = s.top || [], rule = s.strategies.find(x => x.id === s.coin_rule);
  const vol = v => v == null ? "" : v >= 1e9 ? "$" + (v / 1e9).toFixed(2) + "B" : v >= 1e6 ? "$" + (v / 1e6).toFixed(0) + "M" : "$" + Math.round(v / 1e3) + "K";
  let h = `<div class="card"><h2>Top 10 by 24h volume · ${esc(EXN())} USDT-M futures</h2>`;
  if (!top.length) return h + `<div class="empty">Loading. The list ranks every ${esc(EXN())} futures pair by 24h volume and updates every 10 minutes.</div></div>`;
  h += `<div class="sub">Auto On: the strategy below trades that pair. Off: no new positions there; an open position stays until it closes or you close it. Open long / Open short place your own order.</div>
    <div class="kv" style="margin-top:8px"><span>Strategy for pairs you switch on</span><b>${rule ? esc(rule.name) : "none yet"}</b></div>
    ${rule ? `<div class="sub">${esc(ruleLabel(rule))} · ${rule.long_only ? "long only" : "long &amp; short"} · ${esc(sizeText(rule))} per pair</div>` : ""}
    <div class="row ctl" style="margin-top:8px"><button class="small" data-act="coin-rule">Change strategy</button></div>`;
  const manual = r => (s.positions || []).some(p => p.symbol === r.symbol && !p.owner);
  top.forEach((r, i) => {
    const held = r.side ? `${cap1(r.side)} ${n(r.notional, 0)} USDT` : "";
    const state = r.on ? `<span class="good">Auto On</span> · ${esc(r.rule)} · ${held || "no position"}`
                       : "Auto Off" + (r.side ? ` · ${held}${manual(r) ? " (manual)" : " still open"}` : "");
    h += `<div class="item"><div class="l"><div class="t">${r.outside ? "" : (i + 1) + ". "}${esc(sym(r.symbol))}${r.last ? ` ${px(r.last)}` : ""} <span class="sub">${r.outside ? (r.volume == null && !r.on ? "position still open" : "no longer in the top 10") : vol(r.volume) + (r.change == null ? "" : ` · <span class="${pnlc(r.change)}">${pct(r.change, 1)}</span>`)}</span></div>
      <div class="sub">${state}</div>
      <div class="row ctl tradebtns">${r.side
        ? `<button class="small" data-act="of-open" data-sym="${esc(r.symbol)}" data-side="${esc(r.side)}">Add</button>
           <button class="small" data-act="of-open" data-sym="${esc(r.symbol)}" data-side="${r.side === "long" ? "short" : "long"}">Close</button>`
        : `<button class="small long" data-act="of-open" data-sym="${esc(r.symbol)}" data-side="long">Open long</button>
           <button class="small short" data-act="of-open" data-sym="${esc(r.symbol)}" data-side="short">Open short</button>`}
        <button class="small" data-act="chart" data-sym="${esc(r.symbol)}">Chart</button></div></div>
      <div class="r ctl"><div class="k">Auto</div><button class="small sw${r.on ? " pri" : ""}" data-act="coin" data-sym="${esc(r.symbol)}">${r.on ? "On" : "Off"}</button></div></div>`;
  });
  return h + `<div class="sub" style="margin-top:8px">24h volume in USDT${s.top_at ? ", updated " + tm(s.top_at) : ""}. Total position size is capped at ${s.max_account_leverage}x equity (Settings &gt; Risk control); past that, new orders are smaller or skipped.</div></div>`;
}

function strategies(s) {
  return `<div class="split"><div class="side">${coinsPanel(s)}</div><div class="main2">${strategyCards(s)}</div></div>`;
}

function strategyCards(s) {
  let h = `<div class="row ctl" style="margin:0 0 12px"><button class="pri" data-act="s-add">Add strategy</button></div>`;
  for (const x of s.strategies) {
    const kind = META ? META.kinds[x.kind] : null, now = Date.now() / 1000;
    const sig = x.target > 0 ? `<span class="chip long">LONG</span>` : x.target < 0 ? `<span class="chip short">SHORT</span>` : `<span class="chip">FLAT</span>`;
    let info = "";
    if (!x.enabled) info = "Off.";
    else if (!x.ready) info = "Loading market data.";
    else if (x.kind === "drop_reversal") {
      info = `Change over the last ${x.drop_minutes} min: <b>${pct(x.move, 2)}</b> (opens at ${pct(-x.drop_pct, 1)})` + (x.until && x.until > now && x.target ? ` · holding until ${tm(x.until)}` : "");
    } else if (x.kind === "ladder") {
      const l = x.lad;
      info = l ? `<b>Long open</b> · ${l.rungs} order${l.rungs > 1 ? "s" : ""} filled · Avg. entry price ${px(l.avg)}<br>TP <b>${px(l.tp)}</b>`
                 + (l.rungs <= x.ladder_adds ? ` · next DCA order ${px(l.last * (1 - x.ladder_step))}` : " · no DCA orders left") + ` · max holding time ends ${tm(l.t0 + x.ladder_hours * 3600)}`
               : `Waiting for a ${(100 * x.drop_pct).toFixed(1)}% drop within ${x.drop_minutes} min. Now: <b>${pct(x.move, 2)}</b>.`
                 + (x.cool_until && x.cool_until > now ? ` Next trade allowed after ${tm(x.cool_until)}.` : "");
    } else if (x.kind === "grid") {
      const g = x.grid, word = {running: "running", "paused-range": "paused: price outside the range", "paused-trend": "paused: trending (TP orders stay)", stopped: "stopped"};
      if (g && g.status !== "stopped") {
        info = `<b>Grid ${esc(word[g.status] || g.status)}${g.live ? "" : " (signals only, no orders)"}</b> · ${px(g.lo)} to ${px(g.hi)} · ${g.n} grids (${(100 * g.step).toFixed(2)}% a step, ${(100 * g.net).toFixed(2)}% after fees) · ${n(g.per, 0)} USDT an order · ${g.L}x`
             + `<br>${g.full} of ${g.cells} steps hold a position` + (g.next_buy ? ` · next buy ${px(g.next_buy)}` : "") + (g.next_sell ? ` · next sell ${px(g.next_sell)}` : "")
             + `<br>Grid profit: <b class="${pnlc(g.profit - g.fees)}">${signed(g.profit - g.fees)} USDT</b> after fees from ${g.rounds} round trip${g.rounds === 1 ? "" : "s"} since ${tm(g.t0)}`;
        const hu = (g.held || []).reduce((a, h) => a + h.upnl, 0);
        if ((g.held || []).length) info += `<br>Open steps: ${g.held.map(h => `${h.side} ${n(h.usdt, 0)} USDT`).join(", ")} · <span class="${pnlc(hu)}">${signed(hu)} USDT</span> at the price now`
          + ` · <b>total if closed now ${signed(g.profit - g.fees + hu)} USDT</b>`;
      } else if (g && g.restart_at) info = `Last grid stopped (${signed(g.result || 0)} USDT). A new one starts on a new range after ${tm(g.restart_at)}.`;
      else if (g) info = `Grid stopped (${signed(g.result || 0)} USDT). Edit the strategy, or turn it off and on, to start a new grid.`;
      else info = x.trade ? "Starting a grid at the next check." : "The grid runs on the bot's books (signals only) from the next check.";
      if (x.plan && !g) info += `<br>Next grid: ${px(x.plan.lo)} to ${px(x.plan.hi)} · ${x.plan.L}x · ${n(x.plan.per, 0)} USDT an order`;
      if (x.block) info += `<br><span class="bad"><b>Not trading.</b> ${esc(x.block)}</span>`;
    } else if (SLAD.includes(x.kind)) {
      const l = x.lad, fs = x.fastsig, lo = v => (100 * v).toFixed(2) + "%", word = d => d > 0 ? "long" : "short";
      const tu = x.tpu, day = tu ? (tu.ratio <= 0.5 ? "a slow day" : tu.ratio >= 1.5 ? "a volatile day" : "between slow and volatile") : "";
      const tpNote = x.fixed_pct ? " (fixed %)" : x.tp_auto ? (tu ? ` (${tu.units} of ${x.vol_target} units: ${esc(sym(x.symbol))} is moving ${tu.ratio.toFixed(2)}x its usual, ${day})`
                                     : ` (${x.vol_target} units: no volatility reading yet)`) : "";
      if (l) {
        const all = (l.sizes || []).length || x.ladder_adds + 1, byHand = (l.tags || []).filter(t => t).length;
        info = `<b>${l.dir > 0 ? "Long" : "Short"} open${l.live ? "" : " (signals only, no orders)"}</b> · ${l.rungs}/${all} orders filled${byHand ? " (" + byHand + " manual)" : ""} · Avg. entry price ${px(l.avg)} · ${l.L}x`
             + `<br>TP <b>${px(l.tp)}</b>${tpNote}` + (l.rungs < all ? ` · next DCA order ${px(l.levels[l.rungs - 1])}` : " · no DCA orders left") + (l.L > 1 ? ` · Liq. price ${px(l.liq)}` : "");
        if (!!l.fixed !== !!x.fixed_pct || (x.fixed_pct && (Math.abs(l.tpf - x.tp_pct) > 1e-9 || Math.abs(l.stepf - x.dca_pct) > 1e-9)))
          info += `<br>This trade keeps the TP and DCA step it opened with (${lo(l.tpf)} / ${lo(l.stepf)}). The next trade uses ${x.fixed_pct ? `TP ${lo(x.tp_pct)} / DCA step ${lo(x.dca_pct)}` : "units"}.`;
        if (l.live && l.dca_wait && x.dca_candle !== false) info += `<br>One buy per 15-minute candle: the next DCA order goes out at ${tm(l.dca_wait)}.`;
        if (l.live && x.dca_one !== false && all - l.rungs > 1) info += `<br>One DCA order at a time: the next one is on ${esc(EXN())}, the other ${all - l.rungs - 1} ${all - l.rungs - 1 > 1 ? "are" : "is"} placed as each one fills.`;
        if (l.tp_missing) info += `<br><span class="bad"><b>The TP order is not on ${esc(EXN())}.</b> It was refused: ${esc(l.tp_missing.why || "")}. The bot closes this trade at market price when the price reaches ${px(l.tp)}, while it is running, and tries the order again every 2 minutes.</span>`;
        if ((l.dca_missing || []).length) info += `<br><span class="bad"><b>DCA order ${l.dca_missing.join(", ")} is not on ${esc(EXN())}.</b> The bot tries again every 2 minutes.</span>`;
      } else if (fs) {
        info = (x.kind === "range_reversal" ? `Range reversal: <b>${fs.up} up · ${fs.down} down</b> of 3 · opens when all 3 agree`
                                             : `Signals: <b>${fs.up} up · ${fs.down} down</b> of 7 · opens at ${x.fast_agree}${x.long_only ? " up" : ""}`)
             + (x.plan ? `<br>Next trade: TP ${lo(x.plan.tpf)}${tpNote} · DCA step ${lo(x.plan.stepf)} · ${x.plan.L}x${x.plan.L < x.plan.L_set ? " (lowered from " + x.plan.L_set + "x for this pair)" : ""} · ${n(x.plan.entry, 0)} USDT per order` : "");
        if (x.wait) info += `<br>No new ${word(x.wait.dir)} until ${tm(x.wait.until)}. A ${word(-x.wait.dir)} can open right away.`;
        if (x.rangef) info += `<br>Range filter: <b>no ${word(x.rangef.dir)}</b> while the price is at ${(100 * x.rangef.at).toFixed(0)}% of its 24 h range (${x.rangef.dir > 0 ? "top" : "bottom"} ${(100 * x.range_filter).toFixed(0)}% is off limits).`;
      } else info = "Loading market data.";
      if (l && x.max_loss_pct > 0) info += `<br>Max loss per trade: closes at market if the loss after fees reaches ${(100 * x.max_loss_pct).toFixed(0)}% of its margin budget.`;
      if (x.flip_on && (l || fs)) info += `<br>Reverses when the signals turn and the trade is more than ${n(x.flip_min_usdt)} USDT in profit after fees.`
        + (x.flip ? ` Signals now point ${word(x.flip.dir)} (${x.flip.votes}/7). No reversal yet: ${esc(x.flip.why || "")}.` : "");
      if (S.advisor && x.rangef) info += " You get no message for it.";
      if (S.advisor) info += `<br>Advisor · last message: ` + (x.salert && x.salert.dir ? `<b>${x.salert.dir > 0 ? "LONG" : "SHORT"}</b> at ${px(x.salert.px)}, ${tm(x.salert.t)}` : "none yet");
      if (x.block && !S.advisor) info += `<br><span class="bad"><b>Not trading.</b> ${esc(x.block)}</span>`;
    } else if (x.kind === "ai") {
      info = x.ai ? `Last answer ${tm(x.ai.t)}: <b>${esc(x.ai.action)}</b> at ${Math.round(100 * x.ai.confidence)}% confidence. ${esc(x.ai.reason)}` : "No answer yet.";
    } else {
      info = `Last closed ${esc(x.timeframe)} candle: ${px(x.last_close)}` + (x.min_volume_ratio > 0 && x.volume_ratio != null ? ` · volume ${x.volume_ratio.toFixed(2)}x average` : "");
    }
    if (x.enabled && x.min_buy_pct > 0) info += `<br>Buy-pressure filter: spot taker buy ratio ${x.flow == null ? "unknown" : (100 * x.flow).toFixed(1) + "%"} over ${esc(x.flow_window)} (needs ${(100 * x.min_buy_pct).toFixed(0)}%)`;
    if (x.enabled && x.lev_why) info += `<br>Leverage for this signal: ${esc(x.lev_why)}`;
    if (x.enabled && x.blocked) info += `<br><span class="warn">Its position was closed by SL, liquidation or on the exchange. Waiting for the next signal.</span>`;
    if (x.enabled && x.err) info += `<br><span class="bad"><b>Error ${tm(x.err.t)}.</b> ${esc(x.err.msg)}</span>`;
    const sizing = SLAD.includes(x.kind) || x.kind === "grid" ? `${(100 * x.risk_pct).toFixed(0)}% of equity · up to ${x.exchange_leverage}x`
                 : isLad(x) ? `${(100 * x.risk_pct).toFixed(0)}% of equity · ${x.exchange_leverage}x`
                 : x.size_mode === "auto" ? `auto leverage, up to ${x.exchange_leverage}x` : `${x.leverage}x equity · ${x.exchange_leverage}x leverage`;
    const ls = x.lstat, board = isLad(x) || x.kind === "grid"
      ? `<div class="k">Closed trades</div>` + (ls && ls.n ? splitBoard(ls) : "None yet.")
      : `<div class="k">Signal stats · every signal counted as a demo trade, after fees</div>${score(x.book)}`;
    h += `<div class="card"><div class="shead"><div><div class="t">${esc(x.name)}</div>
      <div class="sub">${esc(kind ? kind.label : x.kind)} · ${esc(sym(x.symbol))}${kind && kind.fields.includes("timeframe") ? " · " + esc(x.timeframe) : ""}</div></div>${x.enabled ? sig : ""}</div>
      <div class="chips"><span class="chip ${x.enabled ? "on" : "off"}">${x.enabled ? "ON" : "OFF"}</span>
        <span class="chip ${x.block ? "stop" : x.trade ? "trade" : ""}">${x.block ? "NOT TRADING" : x.trade ? "AUTO-TRADING" : "SIGNALS ONLY"}</span><span class="chip">${esc(sizing)}</span><span class="chip">${x.long_only ? "Long only" : "Long &amp; short"}</span></div>
      <div class="sub">${info}</div>
      <div class="score">${board}</div>
      <div class="row ctl"><button class="small" data-act="s-edit" data-id="${esc(x.id)}">Edit</button>
        <button class="small" data-act="s-toggle" data-id="${esc(x.id)}">${x.enabled ? "Turn off" : "Turn on"}</button>
        <button class="small" data-act="s-trade" data-id="${esc(x.id)}">${x.trade ? "Stop auto-trade" : "Start auto-trade"}</button>
        <button class="small" data-act="chart" data-sym="${esc(x.symbol)}">Chart</button>
        <button class="small" data-act="s-copy" data-id="${esc(x.id)}">Copy to other pairs</button>
        ${CAN_BT.includes(x.kind) ? `<button class="small" data-act="bt" data-id="${esc(x.id)}">Backtest</button>` : ""}
        ${SLAD.includes(x.kind) ? `<button class="small" data-act="fi" data-id="${esc(x.id)}">Find settings</button>` : ""}
        <button class="small" data-act="s-reset" data-id="${esc(x.id)}">Reset stats</button>
        <button class="small danger" data-act="s-del" data-id="${esc(x.id)}">Delete</button></div></div>`;
  }
  if (!s.strategies.length) h += `<div class="card empty">No strategies yet. ${guards()} still watch the account.</div>`;
  return h + `<div class="row ctl"><button data-act="s-add">Add strategy</button></div>`;
}

function rules(s) {
  const kv = (k, v) => `<div class="kv"><span>${esc(k)}</span><b>${v}</b></div>`;
  if (!s.settings) {
    return `<div class="card"><h2>Risk control</h2>${kv("Starting balance", n(s.base))}${kv("Account TP: take profit at", n(s.goal))}${s.floor_on === false ? kv("Account trailing stop", "Off") : kv("Trailing stop starts protecting at", n(s.floor_arms_at))}
      ${kv("Max size, all positions together", s.max_account_leverage + "x account")}${kv("Profit transfer", esc(s.bank_to))}</div>
      <div class="card empty">Read-only page. To control the bot from here, put DASHBOARD_PASSWORD in the .env file and restart it.</div>`;
  }
  const g = s.settings.guard, a = s.settings.account, b = s.settings.bank, FP = CHOICE_LABELS.foreign_positions;
  const cut = +(100 * g.floor_trail_pct).toFixed(2) + "%";
  let h = `<div class="card"><h2>Risk control</h2>
    ${kv("Starting balance", n(a.base_stake_usdt) + " USDT")}
    ${kv("Account TP", gainTxt(g.goal_multiple) + " = " + usdt0(s.goal))}
    ${kv("Account trailing stop", g.floor_on ? "On" : "Off")}
    ${g.floor_on ? kv("Starts protecting at", gainTxt(g.floor_arm_multiple) + " = " + usdt0(s.floor_arms_at))
      + kv("Closes after a fall of", cut + " from the peak")
      + kv("Then waits", g.floor_cooldown_hours + " h") : ""}
    ${kv("Max size, all positions", g.max_account_leverage + "x account = " + usdt0(s.equity * g.max_account_leverage))}
    ${kv("Max size, one pair", g.max_position_leverage + "x account = " + usdt0(s.equity * g.max_position_leverage))}
    ${kv("Manual position over a limit", esc(FP[g.foreign_positions] || g.foreign_positions))}
    ${kv("Wait before a riskier change", s.lock_hours ? s.lock_hours + " h" : "none")}
    <div class="row"><button data-act="r-edit">Edit</button></div></div>
    ${s.can_bank === false ? `<div class="card"><h2>Profit transfer</h2><div class="sub">This version does not transfer funds on ${esc(EXN())}. At the account TP or the trailing stop the bot closes
    all positions, pauses and tells you how much is above the starting balance. You transfer it in the ${esc(EXN())} app and press Resume.</div>${kv("Smallest profit to report", n(b.min_bank_usdt) + " USDT")}</div>`
    : `<div class="card"><h2>Profit transfer</h2>
    ${kv("Send profit to", b.destination === "external" ? "my own wallet (withdraw)" : esc(EXN()) + " spot wallet")}${kv("Coin", esc(b.coin))}
    ${b.destination === "external" ? kv("Network", esc(b.network)) + kv("Withdrawal address", esc(b.address)) + kv("Smallest withdrawal", n(b.min_withdraw)) : ""}
    <div class="row"><button data-act="b-edit">Edit</button></div></div>`}`;
  if (s.changes.length) {
    h += `<div class="card note"><h2>Pending changes</h2>`;
    for (const c of s.changes) {
      const parts = [];
      for (const [sec, d] of Object.entries(c.change)) {
        if (d && typeof d === "object") for (const [k, v] of Object.entries(d)) parts.push(`${(RULES[k] || {}).label || k}: ${setVal(k, v)}`); else parts.push(`${(RULES[sec] || {}).label || sec}: ${setVal(sec, d)}`);
      }
      h += `<div class="item"><div class="l"><div class="t">${esc(parts.join(", "))}</div><div class="sub">applies ${tm(c.at)}</div></div>
        <div class="r"><button class="small" data-act="c-cancel" data-id="${esc(c.id)}">Cancel</button></div></div>`;
    }
    h += `</div>`;
  }
  return h + programCards() + keysCard() + modeCard() + `<div class="card"><h2>This device</h2>
    <div class="row"><button data-act="logout">Sign out</button><button data-act="logout-all">Sign out every device</button><button data-act="pw-change">Change password</button></div></div>`;
}

function keysCard() {
  if (!KEYS) return "";
  const exs = KEYS.exchanges || [], cur = curEx(), other = new Set(exs.filter(e => !e.current).flatMap(e => e.keys)), mine = new Set(cur ? cur.keys : []);
  const row = k => `<div class="item"><div class="l"><div class="t">${esc(k.label)}</div><div class="sub">${esc(k.what)} · ${k.set ? `<span class="good">set</span>${k.tail ? " · ends in " + esc(k.tail) : ""}${k.where === ".env file" ? " · from the .env file" : ""}` : "not set"}</div></div>
      <div class="r">${KEYS.can_edit ? `<button class="small" data-act="k-set" data-id="${esc(k.id)}">${k.set ? "Replace" : "Set"}</button>${k.where === "app" ? ` <button class="small danger" data-act="k-del" data-id="${esc(k.id)}">Remove</button>` : ""}` : ""}</div></div>`;
  let h = `<div class="card"><h2>API keys</h2><div class="sub">Kept on the bot's computer${KEYS.encrypted ? ", encrypted by Windows" : ""}.
    After a key is saved the app shows only its last four characters.</div>`;
  if (cur) h += `<div class="k" style="margin-top:10px">${esc(cur.name)}</div>`;
  h += KEYS.keys.filter(k => mine.has(k.id)).map(row).join("");
  if (cur) h += `<div class="k" style="margin-top:10px">Other services</div>`;
  h += KEYS.keys.filter(k => !mine.has(k.id) && !other.has(k.id)).map(row).join("");
  for (const e of exs.filter(e => !e.current)) {
    h += `<div class="k" style="margin-top:10px">${esc(e.name)} (not in use)</div>` + KEYS.keys.filter(k => e.keys.includes(k.id)).map(row).join("");
  }
  if (!KEYS.can_edit) h += `<div class="sub" style="margin-top:8px">To change keys, open the app on the computer that runs the bot or through its https address. Plain http is not accepted for keys.</div>`;
  return h + `</div>`;
}

function modeCard() {
  if (!KEYS) return "";
  const cur = (S && S.mode) || KEYS.mode, about = {paper: "demo trading: simulated account, live prices", dry_run: "reads your real account, places no orders", live: "real orders, real funds"};
  let h = `<div class="card"><h2>Trading mode</h2><div class="sub">Now: <b>${esc(MODES[cur] || cur)}</b>. Each mode keeps its own strategies, risk settings and history.</div><div class="row">`;
  for (const m of ["paper", "dry_run", "live"]) {
    h += `<button class="${m === "live" ? "danger" : ""}" data-act="m-set" data-mode="${m}"${m === cur || !KEYS.can_edit ? " disabled" : ""}>${esc(MODES[m])}<br><small class="sub">${about[m]}</small></button>`;
  }
  h += `</div>`;
  if (S && S.can_reset_practice) h += `<div class="row"><button data-act="p-reset">Reset demo balance to ${n(S.base, 0)} USDT</button></div>
    <div class="sub">Closes every demo position and order and clears the position history and stats. Your strategies, pairs and settings stay.</div>`;
  return h + `<div class="row"><button class="small" data-act="m-reset"${KEYS.can_edit ? "" : " disabled"}>Erase everything in ${esc(MODES[cur] || cur)}, strategies included</button></div></div>`;
}

function programCards() {
  if (!APPSET || APPSET.error) return APPSET && APPSET.error ? `<div class="card note">Program settings could not be read: ${esc(APPSET.error)}</div>` : "";
  const kv = (k, v) => `<div class="kv"><span>${esc(k)}</span><b>${v}</b></div>`, a = APPSET, f = a.fees, p2 = x => (100 * x).toFixed(3).replace(/0+$/, "").replace(/\.$/, "") + "%";
  const t = a.alerts.ntfy_topic;
  return `<div class="card"><h2>Phone alerts</h2>
    <div class="sub">${t ? `<span class="good">On.</span> Alert name ends in ${esc(t.slice(-4))}. The bot pushes opened and closed positions, account TP and trailing-stop events and errors to the ntfy app.` : "Off. The bot can push opened and closed positions, account events and errors to your phone through the free ntfy app."}</div>
    ${t ? kv("Daily report", a.alerts.daily_report ? "at " + esc(a.alerts.daily_report) : "off") + kv("Alert buttons open", a.alerts.app_url ? esc(a.alerts.app_url) : "not set yet") : ""}
    ${t && !a.alerts.app_url ? `<div class="sub">Open the app once through your tunnel address (https://...) and the bot fills this in by itself. Then a tap on an alert opens the app, and Advisor alerts get Open long / Open short buttons.</div>` : ""}
    <div class="row"><button data-act="a-setup">${t ? "Change" : "Set up"}</button>${t ? `<button data-act="a-test">Send a test alert</button><button data-act="a-report">Daily report</button>
      <button data-act="a-url"${a.can_edit_access ? "" : " disabled"}>Button address</button><button class="danger" data-act="a-off">Turn off</button>` : ""}</div></div>
  <div class="card"><h2>Fees and timing</h2>
    ${kv("Taker / maker fee", p2(f.taker) + " / " + p2(f.maker))}${kv("Slippage", p2(f.slippage))}${kv("Funding rate per day (signal stats)", p2(f.funding_per_day))}
    ${kv("Checks the market every", a.poll_seconds + " s")}${a.took ? kv("Last check took", a.took.s.toFixed(1) + " s") : ""}${a.prices ? kv("Live prices", a.prices.err ? `<span class="bad">${esc(a.prices.err)}</span>` : a.prices.age < 10 ? "on, every " + a.prices.every + " s" : Math.round(a.prices.age) + " s old") : ""}${kv("Stays signed in for", a.session_hours + " h")}${kv("Outside monitor", a.alerts.heartbeat_url ? "on" : "off")}
    <div class="row"><button data-act="p-edit">Edit</button></div></div>
  <div class="card"><h2>Who can open the app</h2>
    <div class="sub">${a.home_network ? "This computer and devices on your home network (plain http)." : "This computer only."} Away from home it is reached through the secure tunnel. Address on this computer: http://localhost:${a.port}/</div>
    <div class="row"><button data-act="n-edit"${a.can_edit_access ? "" : " disabled"}>Change</button></div></div>
  ${a.can_boot ? `<div class="card"><h2>When this computer restarts</h2>
    ${kv("Start when Windows starts", a.boot_start ? '<span class="good">On</span>' : "Off")}${kv("Keep this computer awake", a.keep_awake ? '<span class="good">On</span>' : "Off")}
    <div class="sub"><b>Start when Windows starts:</b> after a restart (a Windows update, a power cut) the bot starts by itself about a minute after Windows does, before anyone signs in. Turning it on opens a window on this computer where Windows asks for your Windows password: a program that runs before sign-in needs it, Windows keeps it, and the bot never sees it. If the bot stops with an error, Windows starts it again a minute later. With it on, there is no icon by the clock: open the app at http://localhost:${a.port}/.<br>
      <b>Keep this computer awake:</b> Windows does not go to sleep while the bot runs (the screen can still turn off).</div>
    <div class="row">${a.boot_start ? `<button data-act="boot-off">Turn off start with Windows</button>` : `<button class="pri" data-act="boot-on"${LOCAL ? "" : " disabled"}>Turn on start with Windows</button>`}
      <button data-act="appset-refresh">Check again</button><button data-act="awake-${a.keep_awake ? "off" : "on"}">${a.keep_awake ? "Let it sleep" : "Keep awake"}</button></div>
    ${!a.boot_start && !LOCAL ? `<div class="sub">Turn this on at the computer itself.</div>` : ""}</div>` : ""}
  <div class="card"><h2>${a.cloud ? "Move in from another computer" : "Move to a cloud server"}</h2>
    <div class="sub">${a.cloud ? "This bot runs on a cloud server. To bring over the strategies, settings, open trades and history of your other bot, download its move file there (Settings, same place) and load it here."
      : "On a cloud server the bot keeps running when this computer is off, restarts or loses its connection. Set the server up first (the guide is in the update source, folder cloud). Then download the move file here and load it there: strategies, settings, open trades and history come along, keys and the password do not."}</div>
    <div class="row"><button data-act="mv-out"${a.can_edit_access ? "" : " disabled"}>Download the move file</button><button data-act="mv-in"${a.can_edit_access ? "" : " disabled"}>Load a move file</button></div></div>
  <div class="card"><h2>Program version</h2>
    ${kv("Version", "v" + esc(a.version || "?"))}${kv("Update source", a.update_repo ? esc(a.update_repo) : "not set")}
    ${UPD ? (UPD.error ? `<div class="sub bad">${esc(UPD.error)}</div>` : UPD.newer
      ? `<div class="sub"><b class="good">v${esc(UPD.latest)} is available.</b>${UPD.notes ? "<br>" + esc(UPD.notes).replace(/\n/g, "<br>") : ""}</div>`
      : `<div class="sub">You have the latest version (v${esc(UPD.latest)} is the newest).</div>`) : ""}
    <div class="sub">${a.cloud ? "Install downloads the new version to the server, checks it, tries it out and restarts the bot with it (about half a minute). Orders on the exchange stay where they are." : a.can_update ? "Install downloads the new WeexBot.exe, checks it, and restarts the bot with it (about half a minute). Orders on the exchange stay where they are."
      : "Run with Python: updates are installed by unzipping the new version."}</div>
    <div class="row"><button data-act="u-check">Check for update</button>${UPD && UPD.newer && a.can_update ? `<button class="pri" data-act="u-install"${a.can_edit_access ? "" : " disabled"}>Install v${esc(UPD.latest)}</button>` : ""}
      <button data-act="u-repo"${a.can_edit_access ? "" : " disabled"}>Update source</button></div></div>`;
}

function renderStarting() {
  age("not running", true); $("mode").textContent = MODES[S.mode] || S.mode; $("tabs").hidden = true; showEx();
  document.body.classList.remove("ro");
  $("main").innerHTML = `<div class="card note"><h2>The bot is not running yet</h2>${esc(S.note)}<div class="sub" style="margin-top:6px">It keeps trying by itself. Nothing needs to be restarted once the cause is fixed.</div></div>` + keysCard() + modeCard()
    + `<div class="card"><div class="row"><button data-act="logout">Sign out</button></div></div>`;
}

let logView = "trades";
const money = v => `<b class="${pnlc(v)}">${signed(v)} USDT</b>`;
const coinOf = s => s.split("/")[0];
const HOW = {"max loss": "Max loss per trade", grid: "Grid stopped", reversed: "Reversed (signals turned)", target: "TP", sale: "TP", stop: "SL", liquidated: "Liquidation", "time limit": "Max holding time", "closed by hand": "Manual close",
             "closed outside the bot": "Closed on the exchange", "closed outside the ladder": "Closed on the exchange", "closed at the goal": "Account TP",
             "closed at the floor": "Trailing stop", "closed at the cash-out": "Take profit now"};
const KIND = {alert: "price alert", floor: "trailing stop", goal: "account TP", bank: "transfer", cap: "limit"};

function log(s) {
  const tr = (s.trades || []).slice().reverse();
  let h = `<div class="card"><div class="stabs"><button class="${logView === "trades" ? "on" : ""}" data-act="log-view" data-view="trades">Position history</button>
    <button class="${logView === "signals" ? "on" : ""}" data-act="log-view" data-view="signals">Signals</button>
    <button class="${logView === "system" ? "on" : ""}" data-act="log-view" data-view="system">System log</button></div>`;
  if (logView === "signals") return h + scoreView() + `</div>`;
  if (logView === "system") {
    if (!s.events.length) h += `<div class="empty">Nothing yet.</div>`;
    for (const e of s.events.slice().reverse()) {
      const c = e.kind === "error" || e.kind === "floor" || e.kind === "security" ? "bad" : e.kind === "bank" || e.kind === "goal" ? "good" : e.kind === "cap" ? "warn" : "";
      h += `<div class="ev"><time>${tm(e.t)}</time><div><b class="${c}">${esc(KIND[e.kind] || e.kind)}</b> ${esc(e.msg)}</div></div>`;
    }
    return h + `</div>`;
  }
  if (!tr.length) return h + `<div class="empty">No closed positions yet.</div></div>`;
  h += `<div class="sub" style="margin:8px 0 2px">${tr.length} closed · Realized PNL ${money(tr.reduce((a, t) => a + t.usdt, 0))}</div>`;
  for (const t of tr) {
    h += `<button class="trade" data-act="trade" data-id="${esc(t.id)}"><span class="l"><span><b>${esc(sym(t.symbol))}</b> <span class="${t.dir > 0 ? "good" : t.dir < 0 ? "bad" : ""}">${t.dir > 0 ? "Long" : t.dir < 0 ? "Short" : "Grid"}</span></span><small>${tm(t.t1)} · ${HOW[t.how] || "Closed"}</small></span>
      <span class="r">${money(t.usdt)}<small>${t.result == null ? "" : "ROI " + pct(t.result, 2)}</small></span></button>`;
  }
  return h + `</div>`;
}

function tradeSheet(id) {
  const t = (S.trades || []).find(x => x.id === id);
  if (!t) return;
  if (t.how === "grid") {
    const g = t.grid || {};
    return openSheet(`<h3>${esc(sym(t.symbol))} grid · ${money(t.usdt)}</h3>
      <div class="kv"><span>Ran</span><b>${tm(t.t0)} to ${tm(t.t1)}</b></div><div class="kv"><span>Range</span><b>${px(g.lo)} to ${px(g.hi)}</b></div>
      <div class="kv"><span>Round trips</span><b>${g.rounds || 0}</b></div><div class="kv"><span>Why it stopped</span><b>${esc(g.why || "")}</b></div>
      ${g.steps !== undefined ? `<div class="kv"><span>From its round trips</span><b>${money(g.steps)}</b></div>` : ""}
      ${g.closed ? `<div class="kv"><span>Closing what it held when it stopped</span><b>${money(g.closed)}</b></div>` : ""}
      ${g.left !== undefined ? `<div class="kv"><span>Closing what it left open</span><b>${money(g.left)}</b></div>` : ""}
      ${(g.held || []).length ? `<div class="kv"><span>Still open</span><b>${g.held.map(h => `${h.side} ${n(h.usdt, 0)} USDT`).join(", ")}</b></div>` : ""}
      <div class="kv"><span>Fees</span><b>${n(t.fees || 0)} USDT</b></div><div class="kv"><span>Result after fees</span><b>${money(t.usdt)}</b></div>
      <p class="sub">${esc(t.rule)}.${(g.held || []).length ? " What it still holds stays open as your position; when it closes, its result is added here." : ""}</p><div class="acts"><button data-act="cancel">Close</button></div>`);
  }
  const side = t.dir > 0 ? "long" : "short";
  const row = (a, b, c) => `<div class="item"><div class="l"><div class="t">${a}</div><div class="sub">${b}</div></div><div class="r"><div><b>${c}</b></div></div></div>`;
  let h = `<h3>${esc(sym(t.symbol))} ${cap1(side)} · ${money(t.usdt)}</h3>`;
  if (t.fills && t.fills.length) {
    let k = 0;
    t.fills.forEach((f, i) => { h += row(!i ? "Open " + side : f.hand || t.hand ? "Add (manual)" : "DCA order " + (++k), `${tm(f.t)} · ${n(f.usdt, 0)} USDT`, px(f.price)); });
  } else {
    h += row("Open " + side, tm(t.t0), t.first == null ? "-" : px(t.first));
    if (t.entries > 1) h += row(`${t.entries - 1} more order${t.entries > 2 ? "s" : ""}`, t.hand ? "placed on the exchange: prices not recorded" : "prices not recorded: opened under an earlier version", "");
  }
  if (t.avg != null && t.entries > 1) h += row("Avg. entry price", `${t.entries} orders`, px(t.avg));
  h += row(`Close ${side} · ${HOW[t.how] || "Closed"}`, tm(t.t1) + (String(t.how).startsWith("closed outside") ? " · price when detected" : ["target", "sale", "liquidated", "stop"].includes(t.how) ? "" : " · market price"), t.out == null ? "-" : px(t.out));
  if (t.fees != null) h += row("Fees", t.hand ? "estimated at your fee rates" : "all orders of this trade", n(t.fees) + " USDT");
  h += row("Realized PNL", (t.budget ? `ROI ${pct(t.result, 2)} on ${n(t.budget, 0)} USDT ${t.hand ? "margin" : "margin budget"}` : "ROI " + pct(t.result, 2)) + (t.L ? ` · ${t.L}x` : ""), money(t.usdt));
  openSheet(h + `<p class="sub">${esc(t.hand ? "Manual" : t.rule)}</p><div class="acts"><button data-act="cancel">Close</button></div>`);
}

const usd = x => x == null ? "-" : "$" + (x >= 1e9 ? (x / 1e9).toFixed(2) + "B" : x >= 1e6 ? (x / 1e6).toFixed(1) + "M" : x >= 1e3 ? (x / 1e3).toFixed(0) + "K" : x.toFixed(0));
const share = x => x == null ? `<b>-</b>` : `<b class="${x > 0.505 ? "good" : x < 0.495 ? "bad" : ""}">${(100 * x).toFixed(1)}%</b>`;

function market(s) {
  const kv = (k, v) => `<div class="kv"><span>${esc(k)}</span><b>${v}</b></div>`;
  let h = "";
  if ((s.board || []).length) {
    h += `<div class="card"><h2>Signals right now</h2><div class="sub">How many of the 7 standard signals point up or down on each pair. A count, not a tested edge.</div>`;
    for (const b of s.board.slice().sort((a, c) => (c.up + c.down) - (a.up + a.down))) {
      h += `<div class="item" style="display:block"><div class="shead"><div class="t">${esc(sym(b.symbol))} <span class="sub">${px(b.price)}</span></div>
        <div><span class="chip ${b.up ? "long" : ""}">${b.up} up</span> <span class="chip ${b.down ? "short" : ""}">${b.down} down</span></div></div>
        <div class="chips">${b.error ? `<span class="sub">no data: ${esc(b.error)}</span>` : b.rows.map(r => `<span class="chip ${r[1] > 0 ? "on" : r[1] < 0 ? "trade" : ""}">${r[1] > 0 ? "▲" : r[1] < 0 ? "▼" : "·"} ${esc(r[0])}</span>`).join("")}</div></div>`;
    }
    h += `</div>`;
  }
  if (!s.market) {
    return h + `<div class="card"><h2>Across exchanges</h2><div class="empty">Off. Paste a free Coinalyze key under Settings > API keys and this fills in at once:
      taker buy ratio on spot and perps, open interest, funding rate, long/short ratio and liquidations.</div></div>`;
  }
  const m = s.market, coins = Object.values(m.coins || {}), W = ["15m", "1h", "4h", "24h"];
  h += m.note && m.note !== "ok" ? `<div class="card note">Market feed: ${esc(m.note)}</div>` : "";
  if (!coins.length) h += `<div class="card empty">Loading. Pairs come from the strategies that are on.</div>`;
  for (const c of coins) {
    const p = c.perp || {}, sp = c.spot || {}, age = Math.max(0, Math.round(Date.now() / 1000 - c.t)), lq = p.liq_usd || {}, ch = p.oi_chg || {};
    h += `<div class="card"><div class="shead"><div><div class="t">${esc(c.coin)} <span class="sub">${px(c.price)}</span></div>
      <div class="sub">across exchanges · updated ${age < 90 ? age + " s" : Math.round(age / 60) + " min"} ago</div></div>${age > 600 ? `<span class="chip trade">OLD</span>` : ""}</div>
      <div class="k" style="margin-top:10px">Taker buy ratio (50% = balanced)</div>
      <div class="mx"><span class="hd"></span>${W.map(w => `<span class="hd">${w}</span>`).join("")}
        <span>Spot</span>${W.map(w => share((sp.buy_pct || {})[w])).join("")}
        <span>Perps</span>${W.map(w => share((p.buy_pct || {})[w])).join("")}</div>
      ${kv("Premium (perp vs spot)", pct(p.premium, 3))}
      ${kv("Open interest", usd(p.oi_usd) + ` <span class="sub">1h ${pct(ch["1h"], 2)} · 24h ${pct(ch["24h"], 2)}</span>`)}
      ${kv("Funding rate (Coinalyze)", p.funding == null ? "-" : Number(p.funding).toFixed(4))}
      ${kv("Long/short ratio (accounts)", p.long_short == null ? "-" : Number(p.long_short).toFixed(2))}
      ${kv("Liquidations, last 2 h", lq["2h"] ? `longs ${usd(lq["2h"].long)} · shorts ${usd(lq["2h"].short)}` : "-")}
      ${kv("Liquidations, 24h", lq["24h"] ? `longs ${usd(lq["24h"].long)} · shorts ${usd(lq["24h"].short)}` : "-")}
      <div class="tested">Spot: ${esc((sp.venues || []).join(", ") || "none")} · Perps: ${esc((p.venues || []).join(", ") || "none")} · data from Coinalyze. These inputs are untested as signals.</div></div>`;
  }
  return h;
}

// ---------------------------------------------------------------- manual orders
let OF = null, lastLev = 5;
const ofVal = id => { const el = $(id); return el && el.value.trim() !== "" ? Number(el.value) : null; };
const ofLev = () => ofVal("of_lev") || 1;
const ofRef = () => OF.type === "limit" ? ofVal("of_price") : OF.type === "trigger" ? ofVal("of_trigger") : OF.price;
const numIn = (id, val, ph) => `<input type="number" inputmode="decimal" step="any" id="${id}" class="of"${val == null || val === "" ? "" : ` value="${val}"`}${ph ? ` placeholder="${ph}"` : ""}>`;

function orderSheet(symbol, side) {
  if (!S.can_order) return toast(S.mode === "dry_run" ? "Read-only mode: orders can't be placed. Switch to Demo or LIVE in Settings." : "Orders can't be placed right now.", true);
  const pos = (S.positions || []).find(p => p.symbol === symbol), opt = S.order_options || {};
  const close = !!pos && pos.side !== side, ladder = !!pos && pos.managed === "ladder", live = S.mode === "live";
  const last = pos ? pos.mark : (S.prices || {})[symbol] || ((S.top || []).find(r => r.symbol === symbol) || {}).last || null;
  OF = {symbol, name: sym(symbol), coin: symbol.split("/")[0], side: close ? pos.side : side, reduce: close, add: !!pos && !close, ladder, pos, price: last, type: "market", all: close};
  const types = close ? ["limit", "market"] : ["limit", "market"].concat(opt.trigger && !ladder ? ["trigger"] : []);
  const tabs = `<div class="otabs">${types.map(t => `<button class="${t === "market" ? "on" : ""}" data-act="of-type" data-type="${t}">${cap1(t)}</button>`).join("")}</div>`;
  const head = `<div class="ohead"><h3>${esc(OF.name)} <span class="sub">Perpetual</span></h3><span class="tag${live ? " live" : ""}">${live ? "LIVE" : "Demo"}</span></div>`;
  const quick = `<div class="quick">${[25, 50, 75, 100].map(q => `<button class="small" data-act="of-pct" data-q="${q}">${q}%</button>`).join("")}</div>`;
  let h;
  if (close) {
    h = head + `<p>Close ${OF.side} · Size ${n(pos.notional, 0)} USDT · Entry price ${px(pos.entry)} · Last price ${px(pos.mark)} · Unrealized PNL <span class="${pnlc(pos.upnl)}">${signed(pos.upnl)} USDT</span></p>
      ${ladder ? `<p>${esc(pos.owner)} is running on this pair. A limit close is your own order: the bot leaves it on ${esc(EXN())} when it moves its TP and DCA orders. After a partial close it carries on with the smaller position and keeps its own TP order.</p>` : ""}${tabs}
      <label class="f" data-of="limit" hidden>Price (USDT)${numIn("of_price", last)}</label>
      <label class="f">Amount (USDT)${numIn("of_amount", +pos.notional.toFixed(2))}</label>${quick}`;
  } else {
    const fixed = pos && pos.leverage ? Math.round(pos.leverage) : null, lv = fixed || lastLev, up = side === "long";
    h = head + `<p>${pos ? "Mark" : "Last"} price ${px(last)}${OF.add ? ` · adding to your ${OF.side} (${n(pos.notional, 0)} USDT)` : ""}</p>
      ${ladder ? `<p>${esc(pos.owner)} is running on this pair. Your order joins it, and its TP moves to the new avg. entry price.</p>` : pos && pos.owner ? `<p>${esc(pos.owner)} manages this position and closes all of it on its exit signal.</p>` : ""}
      <label class="f">Leverage · Isolated${fixed ? `<input type="text" value="${fixed}x (position leverage)" disabled><input type="hidden" id="of_lev" value="${fixed}">`
        : `<select id="of_lev" class="of">${Array.from({length: S.max_leverage || 20}, (_, i) => `<option value="${i + 1}"${i + 1 === lv ? " selected" : ""}>${i + 1}x</option>`).join("")}</select>`}</label>${tabs}
      <label class="f" data-of="limit" hidden>Price (USDT)${numIn("of_price", last)}</label>
      <label class="f" data-of="trigger" hidden>Trigger price (USDT)${numIn("of_trigger")}
        <span class="h">Places a market order once the price ${up ? "rises" : "falls"} to this. Set it ${up ? "above" : "below"} the last price. To ${up ? "buy lower" : "sell higher"}, use Limit.</span></label>
      <label class="f">Amount (USDT)${numIn("of_amount", null, "0")}</label>${quick}
      <div class="okv"><span>Available <b id="of_av"></b></span><span>Max open <b id="of_max"></b></span></div>
      ${ladder || !opt.tp_sl ? "" : `<label class="c"><input type="checkbox" id="of_tpsl" class="of"><span>TP/SL</span></label>
        <div id="of_tpslbox" hidden><label class="f">TP trigger price${numIn("of_tp")}</label><label class="f">SL trigger price${numIn("of_sl")}
          <span class="h">Each closes the position at market price when the price reaches it.</span></label></div>`}
      ${ladder ? "" : `<div data-of="limit" hidden><label class="f">Time in force<select id="of_tif">${(opt.tif || ["GTC"]).map(t => `<option value="${t}">${{GTC: "GTC · good till cancelled", IOC: "IOC · immediate or cancel", FOK: "FOK · fill or kill"}[t] || t}</option>`).join("")}</select></label>
        ${opt.post_only ? `<label class="c"><input type="checkbox" id="of_post"><span>Post only</span></label>` : ""}</div>`}`;
  }
  h += `<div class="score" id="of_sum"></div><div class="acts"><button data-act="cancel">Cancel</button>
    <button class="${(OF.side === "long") !== close ? "long" : "short"} solid" data-act="ok">${close ? "Close" : "Open"} ${OF.side}</button></div>`;
  openSheet(h, orderSend);
  ofSync();
}

function ofCap() {            // the most margin one more order can use: the available balance, and what the position limits leave
  const L = ofLev(), held = OF.pos ? OF.pos.notional : 0, tot = (S.positions || []).reduce((a, p) => a + p.notional, 0);
  let m = Math.max(0, (S.available || 0) * 0.985);
  if (S.caps_on && S.equity > 0) m = Math.min(m, Math.max(0, S.max_position_leverage * S.equity - held) / L, Math.max(0, S.max_account_leverage * S.equity - tot - (S.resting_usdt || 0)) / L);
  return m;
}

function ofSync() {
  if (!OF || $("sheet").hidden) return;
  for (const el of $("sheetbox").querySelectorAll("[data-of]")) el.hidden = el.dataset.of !== OF.type;
  for (const b of $("sheetbox").querySelectorAll("[data-act='of-type']")) b.classList.toggle("on", b.dataset.type === OF.type);
  if ($("of_tpslbox")) $("of_tpslbox").hidden = !$("of_tpsl").checked;
  const box = $("of_sum"), ref = ofRef(), p = OF.pos, d = OF.side === "long" ? 1 : -1;
  if (!box) return;
  if (OF.reduce) {
    const amt = Math.min(ofVal("of_amount") || 0, p.notional), part = p.notional > 0 ? amt / p.notional : 0;
    const at = OF.type === "limit" && ref ? ref : p.mark, gain = d * (amt / p.mark) * (at - p.entry);
    box.innerHTML = amt > 0 ? `Closes <b>${Math.round(100 * part)}%</b> of the position · Est. PNL <b class="${pnlc(gain)}">${signed(gain)} USDT</b> before fees`
      + (OF.all && OF.type === "market" && p.owner ? `<br>Closing the entire position also stops auto-trade for ${esc(p.owner)}, so it is not reopened.` : "") : "Enter the amount to close.";
    return;
  }
  const L = ofLev(), max = ofCap() * L, amt = ofVal("of_amount") || 0, m = amt / L;
  if ($("of_av")) { $("of_av").textContent = n(S.available) + " USDT"; $("of_max").textContent = n(max, 0) + " USDT"; }
  if (!(amt > 0)) { box.innerHTML = "Amount = order size in USDT. Margin = amount / leverage."; return; }
  let t = `Margin <b>${n(m)} USDT</b>${ref ? ` · Qty <b>${px(amt / ref)} ${esc(OF.coin)}</b>` : ""}`;
  if (ref) {
    const q0 = p ? p.notional / p.mark : 0, avg = p ? (q0 * p.entry + amt) / (q0 + amt / ref) : ref;
    if (p) t += `<br>New avg. entry price ≈ ${px(avg)}`;
    if (L > 1) { const liq = avg * (1 - d * (1 / L - 0.005)); t += `${p ? " · " : "<br>"}Est. liq. price ${px(liq)} (${(100 * Math.abs(liq / ref - 1)).toFixed(1)}% ${d > 0 ? "below" : "above"})`; }
  }
  if (m > (S.available || 0)) t += `<br><span class="bad">Insufficient balance: needs ${n(m)} USDT margin, ${n(S.available)} available.</span>`;
  else if (amt < (S.min_order_usdt || 0)) t += `<br><span class="bad">Below the minimum order size (${n(S.min_order_usdt, 0)} USDT).</span>`;
  else if (amt > max + 0.5) t += `<br><span class="bad">Above your position limit (Settings &gt; Risk control). Max open: ${n(max, 0)} USDT.</span>`;
  box.innerHTML = t;
}

function orderSend() {
  const bad = x => x != null && !(isFinite(x) && x > 0), fail = "Order failed: ";
  const a = {symbol: OF.symbol, side: OF.side, type: OF.type}, amt = ofVal("of_amount");
  if (OF.type === "limit") { a.price = ofVal("of_price"); if (!a.price || bad(a.price)) return toast("Enter the price.", true); a.tif = $("of_tif") ? $("of_tif").value : "GTC"; a.post_only = !!($("of_post") && $("of_post").checked); }
  if (OF.type === "trigger") { a.trigger = ofVal("of_trigger"); if (!a.trigger || bad(a.trigger)) return toast("Enter the trigger price.", true); }
  if (!amt || bad(amt)) return toast("Enter the amount.", true);
  if (OF.reduce) {
    a.reduce = true; a.size = amt;
    if (OF.all) a.all = true;
  } else {
    a.leverage = ofLev(); a.margin = amt / a.leverage;
    if ($("of_tpsl") && $("of_tpsl").checked) {
      a.tp = ofVal("of_tp"); a.sl = ofVal("of_sl");
      if (bad(a.tp) || bad(a.sl)) return toast("TP and SL need a price above zero, or leave them empty.", true);
    }
    if (!OF.pos) lastLev = a.leverage || lastLev;
  }
  const send = () => cmd("order", a, undefined, fail);
  if (S.mode !== "live") return send();
  const word = (OF.reduce ? "Close " : "Open ") + OF.side;           // real funds: one more look before it goes out
  const text = `${word} ${OF.name} · ${cap1(a.type)}`
    + (a.type === "limit" ? ` @ ${px(a.price)}${a.tif && a.tif !== "GTC" ? " " + a.tif : ""}${a.post_only ? " · Post only" : ""}` : a.type === "trigger" ? ` · trigger ${px(a.trigger)}` : "")
    + ` · Amount ${n(amt, 0)} USDT` + (OF.reduce ? "" : ` · Margin ${n(a.margin)} USDT · ${a.leverage}x`)
    + (a.tp ? ` · TP ${px(a.tp)}` : "") + (a.sl ? ` · SL ${px(a.sl)}` : "") + `. Real order on ${EXN()}.`;
  confirmSheet("Confirm order", text, cap1(word), send, true);
}

// ---------------------------------------------------------------- DCA + TP orders for a manual position
// Each new manual position is asked about once on this device, wherever it was opened (here or on the exchange itself).
// After No, the DCA + TP button on its card opens the same question again.
let ASKED = null;
function asked() {
  if (!ASKED) {
    ASKED = {};
    try { ASKED = JSON.parse(localStorage.getItem("plan_asked") || "{}") || {}; } catch (e) { ASKED = {}; }
  }
  return ASKED;
}
function askedSet(k) {
  const a = asked(), old = Date.now() - 45 * 86400e3;
  a[k] = Date.now();
  for (const x of Object.keys(a)) if (a[x] < old) delete a[x];
  try { localStorage.setItem("plan_asked", JSON.stringify(a)); } catch (e) { /* kept for this visit only */ }
}
const askKey = p => [S.exchange || "", S.mode, p.symbol, p.side, p.since || 0].join("|");

function planSheet(symbol, side) {
  const p = (S.positions || []).find(x => x.symbol === symbol && x.side === side);
  if (!p) return;
  const pl = p.plan;
  if (!pl) return toast("No DCA + TP plan for this position right now.", true);
  askedSet(askKey(p));
  const long = side === "long", n1 = pl.dca.length, live = S.mode === "live";
  const lim = (p.orders || []).filter(o => o.price).length, trg = (p.orders || []).filter(o => !o.price && o.trigger).length;
  const row = (a, b, c, d) => `<div class="item"><div class="l"><div class="t">${a}</div><div class="sub">${b}</div></div><div class="r"><div><b>${c}</b></div><div class="sub">${d}</div></div></div>`;
  let h = `<div class="ohead"><h3>Add DCA and TP orders?</h3><span class="tag${live ? " live" : ""}">${esc(MODES[S.mode] || S.mode)}</span></div>
    <p><b>${esc(sym(symbol))}</b> · <span class="${long ? "good" : "bad"}">${cap1(side)}</span>${p.leverage ? " " + levx(p) : ""} · Size ${n(p.notional, 0)} USDT · Entry price ${px(p.entry)}</p>
    <p class="sub">The orders ${esc(pl.from)} would place: TP ${(100 * pl.tpf).toFixed(2)}% from the entry price, DCA orders ${(100 * pl.stepf).toFixed(2)}% apart${pl.anchor === "mark" ? ", counted from the last price because the position is behind its entry price" : ""}.</p>`;
  h += row(`TP · <span class="${long ? "bad" : "good"}">Close ${side}</span>`, "Limit · entire position", px(pl.tp), dist(pl.tp, p.mark));
  pl.dca.forEach((x, i) => { h += row(`DCA order ${i + 1} · <span class="${long ? "good" : "bad"}">Open ${side}</span>`, `Limit · ${n(x.usdt, 0)} USDT`, px(x.price), dist(x.price, p.mark)); });
  if (n1 > 1 && pl.one) h += `<p class="sub">One at a time: only DCA order 1 is placed now. Each next one is placed when the one before it fills, so the rest do not hold your available balance.</p>`;
  if (!n1) h += `<p class="sub">No DCA orders: ${esc(pl.why || "none fit")}.</p>`;
  else if (pl.why) h += `<p class="sub">${n1} of ${pl.want} DCA orders: ${esc(pl.why)}.</p>`;
  h += `<div class="score">${n1 ? `If every DCA order fills: Size <b>${n(pl.total, 0)} USDT</b> · Margin <b>+${n(pl.margin)} USDT</b> · Avg. entry price ${px(pl.avg)}${pl.liq ? " · Est. liq. price " + px(pl.liq) : ""}<br>` : ""}
    The TP moves to the new avg. entry price after each DCA fill.${lim ? ` The ${lim} limit order${lim > 1 ? "s" : ""} already open on this pair ${lim > 1 ? "are" : "is"} cancelled and replaced by these.` : ""}${trg ? " Your TP/SL trigger orders stay." : ""}</div>
    <div class="acts"><button data-act="cancel">No</button><button class="pri" data-act="ok">Yes</button></div>`;
  openSheet(h, () => cmd("hand_ladder", {symbol, side, tp: pl.tp, key: pl.key}, undefined, "Not placed: "));
}

function maybePlan() {
  if (!S || S.starting || !S.control || !S.positions || !$("sheet").hidden || busy) return;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test((document.activeElement || {}).tagName || "")) return;      // not while something is being typed
  const p = S.positions.find(x => !x.owner && x.plan && x.since && !asked()[askKey(x)]);
  if (p) planSheet(p.symbol, p.side);
}

const PANES = {overview, strategies, market, rules, log};

const doing = x => x.nodeType === 1 && x.dataset.act ? JSON.stringify(x.dataset) : "";
function morph(a, b) {                            // makes a's content the same as b's by changing only what differs, so a tap or a scroll in
  const A = [...a.childNodes], B = [...b.childNodes];        // progress is not lost when the prices move
  for (let i = 0; i < Math.max(A.length, B.length); i++) {
    const x = A[i], y = B[i];
    if (!y) x.remove();
    else if (!x) a.appendChild(y);
    else if (x.nodeType !== y.nodeType || x.nodeName !== y.nodeName || doing(x) !== doing(y)) a.replaceChild(y, x);      // a button that now does something else is a new button
    else if (x.nodeType !== 1) { if (x.nodeValue !== y.nodeValue) x.nodeValue = y.nodeValue; }
    else {
      for (const t of [...x.attributes]) if (!y.hasAttribute(t.name)) x.removeAttribute(t.name);
      for (const t of [...y.attributes]) if (x.getAttribute(t.name) !== t.value) x.setAttribute(t.name, t.value);
      morph(x, y);
    }
  }
}
let drawn = "";
function draw(html) {
  const m = $("main");
  if (drawn !== tab || !m.firstChild) { drawn = tab; m.innerHTML = html; return; }
  const t = document.createElement("template");
  t.innerHTML = html;
  morph(m, t.content);
}

function render() {
  const a = Date.now() / 1000 - S.time, pa = S.price_age;
  age(a >= 120 ? "last update " + Math.round(a / 60) + " min ago" : pa === undefined ? "connected" : pa > 15 ? "prices " + Math.round(pa) + " s old" : "live", a >= 120);
  $("mode").textContent = (MODES[S.mode] || S.mode) + (S.off ? " · OFF" : S.advisor ? " · ADVISOR" : "");
  $("mode").className = "tag" + (S.mode === "live" ? " live" : "");
  showEx();
  document.body.classList.toggle("ro", !S.control);
  $("tabs").hidden = false;
  for (const b of $("tabs").children) b.classList.toggle("on", b.dataset.tab === tab);
  document.body.classList.toggle("wide", tab === "strategies");
  const f = S.fail;                                  // the bot's checks are failing: said here, with the reason, not only in bot.log
  const off = S.off ? `<div class="card offc"><h2>The bot is off</h2>It is not placing, moving or cancelling any orders. ${guards()} are not acting.
    Positions stay open, and orders already on the exchange can still fill.
    <div class="row ctl"><button class="pri" data-act="bot-on">Turn the bot on</button></div></div>`
    : S.advisor ? `<div class="card offc"><h2>Advisor is on</h2>The bot reads the signals and sends you a message each time a strategy's signals agree on long or short.
    It places, moves and cancels no orders. ${guards()} are not acting. Positions stay open, and orders already on the exchange can still fill.
    <div class="row ctl"><button class="pri" data-act="adv-off">Turn Advisor off</button></div></div>` : "";
  draw(off + (f ? `<div class="card note"><b>The bot's last ${f.n} checks failed.</b> ${esc(f.msg)}
    <div class="sub" style="margin-top:6px">What you see below is from the last check that worked. Positions and orders are not being watched until this clears. It keeps trying by itself.</div></div>` : "") + PANES[tab](S));
}

// ---------------------------------------------------------------- actions
const strat = id => S.strategies.find(x => x.id === id);
const orders = () => S.mode === "live" ? "real orders on " + EXN() : S.mode === "paper" ? "demo orders" : "no orders (read-only mode only reports)";

function editStrategy(x) {
  const k = META.kinds[x.kind];
  formSheet("Edit " + x.name, `<p>${esc(k.about)} Changing the strategy's own settings resets its stats.</p>` + presetsHtml(x.kind), strategyKeys(x.kind), x, descsFor(x.kind, x), "Save",
            v => cmd("strategy_set", {id: x.id, fields: v}));
}

// ---------------------------------------------------------------- price chart
let CH = null, chartTf = "15m", chartTimer = 0;
const TFS = {"5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1D"};
const livePrice = s => { const p = (S.positions || []).find(x => x.symbol === s), t = (S.top || []).find(x => x.symbol === s); return (S.prices || {})[s] || (p && p.mark) || (t && t.last) || null; };
function chartLines(s) {                          // every price of yours on this pair: [name, price, colour, dashes]
  const out = [], add = (k, v, c, dash) => { if (v > 0) out.push({k, v, c, dash}); };
  const ps = (S.positions || []).filter(p => p.symbol === s), two = ps.length > 1;
  for (const p of ps) {
    const w = two ? " " + p.side : "";
    add("Entry" + w, p.entry, "--ink", "");
    for (const o of p.orders || []) add((o.role === "target" ? "TP" : o.role === "stop" ? "SL" : o.role === "close" ? "Close" : "DCA") + w, oAt(o), o.role === "target" || o.role === "close" ? "--good" : o.role === "stop" ? "--bad" : "--warn", "5 4");
    add("Liq." + w, p.liq, "--bad", "2 3");
  }
  for (const o of S.other_orders || []) if (o.symbol === s) add("Order", oAt(o), "--warn", "5 4");
  if (!ps.length) for (const x of S.strategies || []) {
    const l = x.lad;
    if (x.symbol === s && l && !l.live) { add("Entry*", l.avg, "--ink", ""); add("TP*", l.tp, "--good", "5 4"); if (l.levels && l.levels[l.rungs - 1]) add("DCA*", l.levels[l.rungs - 1], "--warn", "5 4"); }
  }
  for (const a of S.palerts || []) if (a.kind === "price" && a.symbol === s) add("Alert", a.value, "--bar", "1 4");
  return out;
}
function chartOpen(symbol, tf) {
  if (tf) chartTf = tf;
  CH = {symbol, tf: chartTf, rows: CH && CH.symbol === symbol && CH.tf === chartTf ? CH.rows : null, at: 0, pick: null, err: null};
  openSheet(`<div class="ohead"><h3 style="margin:0">${esc(sym(symbol))}</h3><b id="chlast"></b></div>
    <div class="lvls" style="margin-top:10px">${Object.entries(TFS).map(([k, v]) => `<button class="small${k === chartTf ? " pri" : ""}" data-act="ch-tf" data-tf="${k}">${v}</button>`).join("")}</div>
    <div class="sub" id="chread" style="min-height:20px;margin-top:8px"></div><div id="chart" tabindex="0" role="img" aria-label="Price chart of ${esc(sym(symbol))}"></div><div id="chlist"></div>
    <div class="unit ctl" style="margin-top:12px"><input type="number" inputmode="decimal" step="any" id="ch_alert" placeholder="Price" aria-label="Alert price"><button class="small" data-act="ch-alert">Alert me at this price</button></div>
    <div class="acts"><button data-act="cancel">Close</button></div>`);
  if (document.activeElement) document.activeElement.blur();
  const c = $("chart"), at = e => { const r = c.getBoundingClientRect(); chartPick(e.clientX - r.left); };
  c.addEventListener("pointerdown", at);
  c.addEventListener("pointermove", at);
  c.addEventListener("pointerleave", () => { if (CH) { CH.pick = null; chartDraw(); } });
  c.addEventListener("keydown", e => { if (CH && CH.show && (e.key === "ArrowLeft" || e.key === "ArrowRight")) { e.preventDefault(); const n_ = CH.show.length, i = CH.pick == null ? n_ : CH.pick; CH.pick = Math.max(0, Math.min(n_ - 1, i + (e.key === "ArrowLeft" ? -1 : 1))); chartDraw(); } });
  chartDraw();
  chartLoad();
  clearInterval(chartTimer);
  chartTimer = setInterval(chartBeat, 1000);
}
const chartUp = () => CH && !$("sheet").hidden && $("chart");
function chartBeat() {                            // the last candle follows the live price; the candles are read again every 20 seconds and when a new one starts
  if (!chartUp()) { clearInterval(chartTimer); CH = null; return; }
  if (document.hidden) return;
  const r = CH.rows, last = r && r[r.length - 1], now = Date.now();
  if (last && livePrice(CH.symbol)) {
    const p = livePrice(CH.symbol);
    if (now < last[0] + CH.secs * 1000) { last[4] = p; last[2] = Math.max(last[2], p); last[3] = Math.min(last[3], p); }
    chartDraw();
  }
  if (now - CH.at > (last && now > last[0] + CH.secs * 1000 + 1500 ? 3000 : 20000)) chartLoad();
}
async function chartLoad() {
  const me = CH;
  me.at = Date.now();
  try {
    const r = await fetch(`api/candles?symbol=${encodeURIComponent(me.symbol)}&tf=${me.tf}`, {cache: "no-store", credentials: "same-origin"}), j = await r.json();
    if (CH !== me) return;
    if (r.status === 200) { me.rows = j.rows; me.secs = j.secs; me.err = null; } else me.err = j.error || "no candles";
  } catch (e) { if (CH === me) me.err = "no connection to the bot"; }
  if (chartUp()) chartDraw();
}
function chartPick(x) {
  if (!CH || !CH.show) return;
  CH.pick = Math.max(0, Math.min(CH.show.length - 1, Math.floor((x - 2) / CH.step)));
  chartDraw();
}
function niceTicks(lo, hi, k) {
  const raw = (hi - lo) / k, mag = Math.pow(10, Math.floor(Math.log10(raw))), st = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw), out = [];
  for (let v = Math.ceil(lo / st) * st; v <= hi; v += st) out.push(v);
  return out;
}
function chartDraw() {
  const box = $("chart");
  if (!box || !CH) return;
  if (!CH.rows || !CH.rows.length) { box.innerHTML = `<div class="empty" style="height:280px;padding-top:120px;text-align:center">${esc(CH.err || "Loading candles.")}</div>`; return; }
  const W = Math.max(280, box.clientWidth), H = 290, R = 64, B = 20, T = 8, pw = W - R, ph = H - T - B;
  const show = CH.show = CH.rows.slice(-Math.min(CH.rows.length, Math.floor(pw / 4))), step = CH.step = (pw - 4) / show.length, bw = Math.max(1.5, Math.min(9, step - 1.5));
  const now = livePrice(CH.symbol) || show[show.length - 1][4], lines = chartLines(CH.symbol);
  let lo = Math.min(now, ...show.map(r => r[3])), hi = Math.max(now, ...show.map(r => r[2]));
  const span = Math.max(hi - lo, now * 0.002), l0 = lo, h0 = hi;
  for (const l of lines) if (l.v >= l0 - 0.6 * span && l.v <= h0 + 0.6 * span) { lo = Math.min(lo, l.v); hi = Math.max(hi, l.v); }
  const pad = 0.05 * (hi - lo || now * 0.002);
  lo -= pad; hi += pad;
  const y = v => T + (hi - v) / (hi - lo) * ph, x = i => 2 + step * (i + 0.5), f = v => v.toFixed(1);
  let wu = "", wd = "", bu = "", bd = "";
  show.forEach((r, i) => {
    const up = r[4] >= r[1], a = y(Math.max(r[1], r[4])), h_ = Math.max(1, Math.abs(y(r[1]) - y(r[4]))), w = `M${f(x(i))} ${f(y(r[2]))}V${f(y(r[3]))}`, b = `M${f(x(i) - bw / 2)} ${f(a)}h${f(bw)}v${f(h_)}h-${f(bw)}z`;
    if (up) { wu += w; bu += b; } else { wd += w; bd += b; }
  });
  const day = CH.secs >= 14400, tl = t => new Date(t).toLocaleString(undefined, day ? {month: "short", day: "numeric"} : {hour: "2-digit", minute: "2-digit"});
  let s = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" style="display:block">`;
  const tags = [{v: now, t: px(now), now: 1}], inside = lines.filter(l => l.v >= lo && l.v <= hi);
  for (const t of niceTicks(lo, hi, 5)) s += `<line x1="0" x2="${pw}" y1="${f(y(t))}" y2="${f(y(t))}" stroke="var(--line)"/>` + (Math.abs(y(t) - y(now)) > 13 ? `<text x="${pw + 6}" y="${f(y(t) + 4)}" class="cht">${px(t)}</text>` : "");
  [0.12, 0.5, 0.88].forEach(q => { const i = Math.floor(q * show.length); s += `<text x="${f(x(i))}" y="${H - 5}" text-anchor="middle" class="cht">${esc(tl(show[i][0]))}</text>`; });
  s += `<path d="${wu}" stroke="var(--good)" fill="none"/><path d="${bu}" fill="var(--good)"/><path d="${wd}" stroke="var(--bad)" fill="none"/><path d="${bd}" fill="var(--bad)"/>`;
  const many = inside.length > 7, seen = [];                // a grid has an order on every step: thin lines, names in the list below
  for (const l of inside.sort((a, b) => b.v - a.v)) {
    s += `<line x1="0" x2="${pw}" y1="${f(y(l.v))}" y2="${f(y(l.v))}" stroke="var(${l.c})" stroke-width="${many ? 1 : 1.5}"${l.dash ? ` stroke-dasharray="${l.dash}"` : ""}/>`;
    if (many) continue;
    let ty = Math.max(T + 9, y(l.v) - 4);
    while (seen.some(q => Math.abs(q - ty) < 13)) ty += 13;
    seen.push(ty);
    const wd_ = l.k.length * 6.6 + 8;
    s += `<rect x="2" y="${f(ty - 10)}" width="${f(wd_)}" height="13" rx="3" fill="var(--card)" opacity=".85"/><text x="6" y="${f(ty)}" class="chl">${esc(l.k)}</text>`;
  }
  s += `<line x1="0" x2="${pw}" y1="${f(y(now))}" y2="${f(y(now))}" stroke="var(--mute)" stroke-dasharray="1 3"/><rect x="${pw + 1}" y="${f(y(now) - 9)}" width="${R - 1}" height="18" rx="3" fill="var(--ink)"/><text x="${pw + 6}" y="${f(y(now) + 4)}" class="cht" style="fill:var(--bg);font-weight:600">${px(now)}</text>`;
  const pk = CH.pick == null ? null : Math.min(CH.pick, show.length - 1), r = show[pk == null ? show.length - 1 : pk];
  if (pk != null) s += `<line x1="${f(x(pk))}" x2="${f(x(pk))}" y1="${T}" y2="${T + ph}" stroke="var(--ink)" opacity=".6"/>`;
  box.innerHTML = s + "</svg>";
  $("chread").innerHTML = (pk == null ? "" : `<b style="color:var(--ink)">${esc(new Date(r[0]).toLocaleString(undefined, {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"}))}</b> `)
    + `O ${px(r[1])} · H ${px(r[2])} · L ${px(r[3])} · C ${px(r[4])} · <span class="${pnlc(r[4] - r[1])}">${pct(r[4] / r[1] - 1, 2)}</span>`;
  $("chlast").textContent = px(now);
  const list = [], n_ = {};
  for (const l of lines) { n_[l.k] = (n_[l.k] || 0) + 1; if (n_[l.k] <= 4) list.push(l); }
  const rest = lines.length - list.length;
  $("chlist").innerHTML = list.sort((a, b) => b.v - a.v).map(l => `<div class="kv"><span><i class="lk" style="border-top:2px ${l.dash ? "dashed" : "solid"} var(${l.c})"></i>${esc(l.k)}</span><b>${px(l.v)} <span class="sub">${pct(l.v / now - 1, 2)}</span></b></div>`).join("")
    + (rest > 0 ? `<div class="sub">and ${rest} more orders.</div>` : "") + (lines.some(l => l.k.endsWith("*")) ? `<div class="sub">* signals only: these orders are not on ${esc(EXN())}.</div>` : "") + (CH.err ? `<div class="sub bad">${esc(CH.err)}</div>` : "");
}
const chartBtn = s => `<button class="chip cbtn" data-act="chart" data-sym="${esc(s)}">Chart</button>`;

// ---------------------------------------------------------------- price alerts
const alertText = a => a.kind === "price" ? `${esc(sym(a.symbol))} ${a.up ? "rises to" : "falls to"} <b>${px(a.value)}</b>`
  : `PNL of ${a.symbol ? `${esc(sym(a.symbol))} ${esc(a.side)}` : "all positions"} ${a.up ? "rises to" : "falls to"} <b>${signed(a.value)}</b>`;
function alertsCard(s) {
  const al = s.palerts || [];
  let h = `<div class="card"><h2>Price alerts</h2>`;
  for (const a of al) {
    const at = a.kind === "price" ? livePrice(a.symbol) : (s.positions || []).filter(p => !a.symbol || (p.symbol === a.symbol && p.side === a.side)).reduce((t, p) => t + p.upnl, 0);
    h += `<div class="item"><div class="l"><div>${alertText(a)}</div><div class="sub">${at == null ? "" : a.kind === "price" ? `now ${px(at)} · ${(100 * Math.abs(a.value / at - 1)).toFixed(2)}% away` : `now ${signed(at)} USDT`}</div></div>
      <div class="r ctl"><button class="small" data-act="pa-del" data-id="${esc(a.id)}">Remove</button></div></div>`;
  }
  if (!al.length) h += `<div class="empty">None set. You get one message on your phone when a price or a PNL is reached.</div>`;
  return h + `<div class="row ctl"><button class="small" data-act="pa-new">Add alert</button></div></div>`;
}
function alertSheet() {
  const syms = [...new Set([...(S.positions || []).map(p => p.symbol), ...(S.strategies || []).map(x => x.symbol), ...(S.top || []).map(r => r.symbol)])];
  const opt = [...(S.positions || []).map(p => [`pnl|${p.symbol}|${p.side}`, `PNL of ${sym(p.symbol)} ${p.side} (now ${signed(p.upnl)} USDT)`]),
               ...((S.positions || []).length > 1 ? [["pnl||", `PNL of all positions (now ${signed(S.upnl || 0)} USDT)`]] : []),
               ...syms.map(s => [`price|${s}|`, `Price of ${sym(s)}${livePrice(s) ? ` (now ${px(livePrice(s))})` : ""}`]), ["other||", "Price of another pair"]];
  openSheet(`<h3>Add alert</h3><p>One message when it is reached, up or down, whichever way it is from now. It places no order.</p>
    <label class="f">Watch<select id="pa_what">${opt.map(([v, t]) => `<option value="${esc(v)}">${esc(t)}</option>`).join("")}</select></label>
    <label class="f" id="pa_ol" hidden>Coin<input type="text" id="pa_other" placeholder="DOGE" autocapitalize="characters" autocomplete="off" spellcheck="false"></label>
    <label class="f"><span id="pa_lab"></span><input type="text" inputmode="text" id="pa_val" autocomplete="off"></label>${acts("Add")}`, () => {
      const [kind, s, side] = $("pa_what").value.split("|"), v = Number($("pa_val").value.replace(/[, +]/g, ""));
      const other = $("pa_other").value.trim().toUpperCase().replace(/[/:-]/g, "").replace(/USDT(USDT)?$/, "");
      if ($("pa_val").value.trim() === "" || !isFinite(v)) return toast("Type a number.", true);
      if (kind === "other" && !other) return toast("Type the coin.", true);
      cmd("palert_add", kind === "pnl" ? {kind, symbol: s, side, value: v} : {kind: "price", symbol: kind === "other" ? `${other}/USDT:USDT` : s, value: v});
    });
  const sync = () => { const k = $("pa_what").value.split("|")[0]; $("pa_ol").hidden = k !== "other"; $("pa_lab").textContent = k === "pnl" ? "PNL in USDT (for example 100 or -50)" : "Price"; };
  $("pa_what").addEventListener("change", sync);
  sync();
}

// ---------------------------------------------------------------- settings finder
let FI = null, fiTimer = 0;
const setLine = f => (f.fixed_pct ? `TP ${+(100 * f.tp_pct).toFixed(3)}% · DCA step ${+(100 * f.dca_pct).toFixed(3)}%` : `TP ${f.vol_target} units · DCA step ${f.vol_step} units`)
  + ` · ${f.ladder_adds} DCA order${f.ladder_adds === 1 ? "" : "s"} · ${f.exchange_leverage}x · ${f.long_only ? "long only" : "long &amp; short"}`;
function finderSheet(x, r) {
  const res = r && r.result, run = r && r.running;
  let h = `<h3>Find settings · ${esc(x.name)}</h3><p>Tries hundreds of mixes of TP, DCA step, number of DCA orders, leverage (yours or lower) and long only or both sides on past ${esc(EXN())} candles. It picks the best on the older days, then tests those picks on the newest days, which it has not seen. No orders are placed.</p>`;
  if (run) h += `<p><b>${esc(r.step || "working")}…</b> ${Math.round(100 * (r.progress || 0))}%</p><div class="bar"><i style="width:${Math.round(100 * (r.progress || 0))}%"></i></div><p>You can close this and come back: it keeps going.</p>`;
  if (r && r.error) h += `<p class="bad">${esc(cap1(r.error))}</p>`;
  if (res) {
    const cur = res.current, good = res.picks.filter(p => p.held), ld = Math.round(res.learn_days), cd = Math.round(res.check_days);
    const box = (t, o, best) => `<div class="fopt${best ? " best" : ""}"><b>${t}</b><div class="sub">${setLine(o.fields)}${o.L && o.L < o.fields.exchange_leverage ? ` (runs at ${o.L}x: lowered so every DCA fits)` : ""}</div>
      <div class="pgrid two" style="margin-top:8px"><div><div class="k">Newest ${cd} days (the test)</div><div class="v2 ${pnlc(o.check.pct)}">${pct(o.check.pct, 1)}</div><div class="sub">drop ${pct(-o.check.dd, 1)} · ${o.check.won} of ${o.check.trades} won${o.check.liq ? ` · <span class="bad">${o.check.liq} liquidated</span>` : ""}</div></div>
      <div class="ra"><div class="k">Older ${ld} days</div><div class="v2 ${pnlc(o.learn.pct)}">${pct(o.learn.pct, 1)}</div><div class="sub">drop ${pct(-o.learn.dd, 1)} · ${o.learn.won} of ${o.learn.trades} won${o.learn.liq ? ` · <span class="bad">${o.learn.liq} liquidated</span>` : ""}</div></div></div>
      ${best ? `<div class="row ctl"><button class="pri small" data-act="fi-use" data-id="${esc(x.id)}" data-i="${res.picks.indexOf(o)}">Use these settings</button></div>` : ""}</div>`;
    h += `<h4 class="grp">${esc(sym(res.symbol))} · ${res.tried} different settings tried</h4>`;
    h += good.length ? `<p class="lead"><b class="good">${good.length === 1 ? "One pick" : good.length + " picks"} beat your settings on days ${good.length === 1 ? "it" : "they"} had not seen.</b></p>`
       : res.picks.length ? `<p class="lead"><b>Keep your settings.</b> The best ones from the older days did not beat yours on the newest ${cd} days: they only fitted the past.</p>`
       : `<p class="lead"><b class="bad">No setting made money here.</b> None of the ${res.tried} was profitable on the older days without a liquidation. On this pair the signals are the problem, not the settings.</p>`;
    h += box("Your settings now", cur, false) + res.picks.map((p, i) => box(`Pick ${i + 1}${p.held ? "" : " · did not hold up"}`, p, p.held)).join("");
    h += `<div class="sub">${esc(sym(res.symbol))} itself: ${pct(res.hold.check, 1)} over the newest ${cd} days, ${pct(res.hold.learn, 1)} over the older ${ld}. ${res.profitable} of the ${res.tried} settings made money on the older days. Results are on your balance now, after fees.</div>`;
  }
  h += `<div class="acts"><button data-act="cancel">Close</button>${run ? `<button class="danger" data-act="fi-stop" data-id="${esc(x.id)}">Stop</button>`
    : [30, 60].map(d => `<button class="${d === 30 ? "pri" : ""}" data-act="fi-run" data-id="${esc(x.id)}" data-days="${d}">${d} days</button>`).join("")}</div>`;
  openSheet(h);
  FI = x.id;
  FIR = res;
}
let FIR = null;
async function finderPoll(id) {
  clearTimeout(fiTimer);
  let r;
  try { r = await (await fetch("api/finder", {cache: "no-store", credentials: "same-origin"})).json(); } catch (e) { return toast("no connection to the bot", true); }
  const x = strat(id);
  if (!x || FI !== id || $("sheet").hidden || !$("sheetbox").textContent.startsWith("Find settings")) return;
  if (r.id !== id) return r.running ? toast(`The settings finder is busy with ${r.name}.`) : null;
  const at = $("sheetbox").scrollTop;
  finderSheet(x, r);
  $("sheetbox").scrollTop = at;
  if (r.running) fiTimer = setTimeout(() => finderPoll(id), 1500);
}

// ---------------------------------------------------------------- signal scorecard (History > Signals)
let SCORE = null, scoreAll = false, scoreAt = 0, scoreLv = "0.75";
async function loadScore() {
  scoreAt = Date.now();
  try {
    const r = await fetch("api/score", {cache: "no-store", credentials: "same-origin"});
    if (r.status === 200) { SCORE = await r.json(); if (tab === "log" && logView === "signals") render(); }
  } catch (e) { /* the next look tries again */ }
}
const mins = m => m == null ? "-" : m < 60 ? Math.round(m) + " min" : m < 1440 ? (m / 60).toFixed(m < 600 ? 1 : 0) + " h" : "24 h";
const ofp = (a, b) => b ? Math.round(100 * a / b) + "%" : "-";
function scoreView() {
  if (Date.now() - scoreAt > 30000) loadScore();
  if (!SCORE) return `<div class="empty">Loading the signals.</div>`;
  const c = SCORE, lv = c.levels.includes(scoreLv) ? scoreLv : c.levels[0], d = c.by[lv], a = d.all, dec = r => r.right + r.wrong;
  if (!c.n) return `<div class="empty">No signals yet. Each signal from now on is followed for 24 hours and scored here.</div>`;
  let h = `<div class="sub" style="margin:10px 0 6px">${c.n} signal${c.n === 1 ? "" : "s"} since ${tm(c.since)}${c.open ? ` · ${c.open} still being followed` : ""}. Each one is followed for 24 hours. How far should the price go?</div>
    <div class="lvls">${c.levels.map(l => `<button class="small${l === lv ? " pri" : ""}" data-act="sc-lv" data-lv="${l}">${l}%</button>`).join("")}</div>`;
  const verdict = !dec(a) ? "No signal has moved that far yet." : !a.clear ? "Not clearly different from a coin flip (50%) so far." : a.right > a.wrong ? "Better than a coin flip (50%)." : "Worse than a coin flip (50%).";
  h += `<div class="pgrid two" style="margin-top:14px"><div><div class="k">Right way first</div><div class="v2">${ofp(a.right, dec(a))}</div><div class="sub">${a.right} of ${dec(a)} went +${lv}% before -${lv}%</div></div>
    <div class="ra"><div class="k">Reached +${lv}% within 24 h</div><div class="v2">${ofp(a.hit, a.known)}</div><div class="sub">${a.hit} of ${a.known}</div></div></div>
    <div class="score"><b>${verdict}</b>${a.hit ? ` The ones that got there usually took ${mins(a.mins)} and went ${a.against.toFixed(2)}% against you first (worst: ${a.worst.toFixed(1)}%).` : ""}</div>`;
  const row = (t, r) => `<div class="item"><div class="l"><div class="t">${t}</div><div class="sub">reached ${r.hit} of ${r.known}${r.hit ? ` · ${mins(r.mins)} · ${r.against.toFixed(1)}% against first` : ""}</div></div>
    <div class="r"><b class="${r.clear ? (r.right > r.wrong ? "good" : "bad") : ""}">${ofp(r.right, dec(r))}</b><div class="sub">${r.right} of ${dec(r)}</div></div></div>`;
  const chip = x => `<span class="${x > 0 ? "good" : "bad"}">${x > 0 ? "Long" : "Short"}</span>`;
  h += `<h4 class="grp">By coin · right way first</h4>` + d.coins.map(r => row(`${esc(sym(r.sym))} ${chip(r.dir)}`, r)).join("");
  if (d.held) h += `<h4 class="grp">Held back by the range filter</h4>` + row("Not sent to you, not traded", d.held) + `<div class="sub">Under 50%: the filter is keeping losing signals away from you. Over 50%: it is costing you good ones.</div>`;
  const ZN = {top: "near the top", middle: "mid-range", bottom: "near the bottom"};
  h += `<h4 class="grp">By place in the 24 h range</h4>` + d.zones.map(r => row(`${chip(r.dir)} ${ZN[r.zone]}`, r)).join("");
  h += `<h4 class="grp">Latest signals</h4>`;
  for (const g of c.recent.slice(0, scoreAll ? 40 : 10)) {
    const u = g.up[lv], w = g.dn[lv], ok = u != null && (w == null || u < w), no = w != null && !ok;
    const res = ok ? `<span class="good">+${lv}% after ${mins(u)}</span>` : no ? `<span class="bad">-${lv}% after ${mins(w)}</span>${u != null ? `, then +${lv}% after ${mins(u)}` : ""}` : g.done ? `neither way in 24 h` : `following${g.last == null ? "" : `: ${g.last >= 0 ? "+" : ""}${g.last.toFixed(2)}%`}`;
    h += `<div class="sigrow"><div><span class="t">${esc(sym(g.sym))} ${chip(g.dir)} <span class="sub">${px(g.px)}${g.held ? " · held back" : ""}</span></span><span class="sub">${tm(g.t)}</span></div>
      <div class="sub"><span>${res}</span><span class="nowrap">best +${g.best.toFixed(1)}% · worst -${g.worst.toFixed(1)}%</span></div></div>`;
  }
  if (c.recent.length > 10 && !scoreAll) h += `<div class="row"><button class="small" data-act="sc-all">Show the last ${c.recent.length}</button></div>`;
  return h + `${c.err ? `<div class="sub bad">Last look at the candles failed: ${esc(c.err)}</div>` : ""}<div class="row ctl"><button class="small" data-act="sc-clear">Start again from nothing</button></div>`;
}

let BT = null, btTimer = 0, BT_WHAT = false;
function backtestSheet(x, r) {
  const res = r && r.result, err = r && r.error, run = r && r.running;
  let h = `<h3>Backtest · ${esc(x.name)}</h3><p>Runs this strategy, with its settings as saved now, over past ${esc(EXN())} 5-minute candles on a practice account with your current balance and fees. No orders are placed. The past does not repeat exactly: use it to compare settings, not as a promise.</p>`;
  if (run) h += `<p><b>${esc(r.step || "working")}…</b> ${Math.round(100 * (r.progress || 0))}%</p><div class="bar"><i style="width:${Math.round(100 * (r.progress || 0))}%"></i></div>`;
  if (err) h += `<p class="bad">${esc(err)}</p>`;
  if (res) {
    const kv = (k, v) => `<div class="kv"><span>${esc(k)}</span><b>${v}</b></div>`;
    h += `<h4 class="grp">Last ${res.days} days · ${esc(sym(res.symbol))}</h4>`
      + kv("Result", `${money(res.pnl)} (${pct(res.pct, 1)})`) + kv("Balance", `${n(res.start, 0)} → ${n(res.end, 0)} USDT`)
      + kv("Biggest drop from a high", pct(-res.max_dd, 1))
      + (res.grid ? kv("Grids / round trips", `${res.grid.grids} / ${res.grid.rounds}`) : kv("Trades", `${res.trades} · ${res.won} won · ${res.liquidations} liquidated`))
      + kv("Best / worst", `${signed(res.best)} / ${signed(res.worst)} USDT`) + kv("Fees", n(res.fees) + " USDT")
      + (res.open.length ? kv("Still open at the end", `${res.open.map(o => o.side).join(", ")} · ${signed(res.open_pnl)} USDT unrealized`) : "")
      + kv(`${sym(res.symbol)} itself`, `${px(res.hold_from)} → ${px(res.hold_to)} (${pct(res.hold, 1)})`)
      + (Object.keys(res.hows).length ? `<div class="sub">How trades ended: ${Object.entries(res.hows).map(([k, v]) => `${esc(k)} ${v}`).join(" · ")}</div>` : "")
      + (res.curve.length > 2 ? spark(res.curve.map(c => c[1])) : "");
    const t = res.tested || {};
    if (SLAD.includes(x.kind)) h += `<div class="sub">Tested with ${t.fixed_pct ? `TP ${(100 * t.tp_pct).toFixed(2)}% · DCA step ${(100 * t.dca_pct).toFixed(2)}% (fixed)` : `TP ${t.vol_target} · DCA step ${t.vol_step} units`}${r.what ? " (a what-if: the strategy was not changed)" : ""}.</div>`;
    if ((res.left_out || []).length) h += `<div class="sub">Left out: ${esc(res.left_out.join("; "))}.</div>`;
    if ((res.blocked || []).length) h += `<div class="sub">Signals it did not trade on: ${res.blocked.map(b => `${esc(b[0])} (${b[1]} h)`).join(" · ")}</div>`;
  }
  const alt = SLAD.includes(x.kind) ? `<button data-act="bt-run" data-id="${esc(x.id)}" data-days="30" data-alt="1"${run ? " disabled" : ""}>30 days ${x.fixed_pct ? "with units" : `with ${(100 * x.tp_pct).toFixed(2)}% / ${(100 * x.dca_pct).toFixed(2)}%`}</button>` : "";
  h += `<div class="acts"><button data-act="cancel">Close</button>${alt}${[7, 14, 30].map(dd => `<button class="${dd === 30 ? "pri" : ""}" data-act="bt-run" data-id="${esc(x.id)}" data-days="${dd}"${run ? " disabled" : ""}>${dd} days</button>`).join("")}</div>`;
  openSheet(h);
  BT = x.id;
}
function spark(v) {
  const lo = Math.min(...v), hi = Math.max(...v), w = 300, hgt = 60, sx = i => (i / (v.length - 1)) * w, sy = y => hgt - 4 - (hi > lo ? (y - lo) / (hi - lo) : 0.5) * (hgt - 8);
  return `<svg viewBox="0 0 ${w} ${hgt}" style="width:100%;height:60px;margin-top:8px"><polyline fill="none" stroke="currentColor" stroke-width="1.5" points="${v.map((y, i) => sx(i).toFixed(1) + "," + sy(y).toFixed(1)).join(" ")}"/></svg>`;
}
async function backtestRun(id, days, fields) {
  BT_WHAT = !!fields;
  const r = await post("api/backtest", fields ? {id, days, fields} : {id, days});
  if (r.status === 401) return showLogin(r.body);
  if (r.status !== 200) return toast(r.body.error || "could not start", true);
  backtestPoll(id);
}
async function backtestPoll(id) {
  clearTimeout(btTimer);
  let r;
  try { r = await (await fetch("api/backtest", {cache: "no-store", credentials: "same-origin"})).json(); } catch (e) { return toast("no connection to the bot", true); }
  const x = strat(id);
  if (!x || BT !== id || $("sheet").hidden) return;
  backtestSheet(x, Object.assign(r, {what: BT_WHAT}));
  if (r.running) btTimer = setTimeout(() => backtestPoll(id), 1500);
}

function addStrategy() {
  let h = `<h3>Add strategy</h3><p>Pick the type. On the next screen a preset fills in fast (5m), medium (15m) or slow (1d) settings. A new strategy starts as signals only: its signals are tracked and no orders are placed until you press Start auto-trade or switch a pair on with it.</p>`;
  for (const [id, k] of Object.entries(META.kinds)) {
    h += `<button class="pick" data-act="s-new" data-kind="${esc(id)}"><b>${esc(k.label)}</b><small>${esc(k.about)}</small></button>`;
  }
  openSheet(h + `<div class="acts"><button data-act="cancel">Cancel</button></div>`);
}

function newStrategy(kind) {
  const k = META.kinds[kind], vals = {};
  for (const [f, d] of Object.entries(META.fields)) vals[f] = d.default;
  vals.name = k.label.split(" (")[0] + " BTC";
  if (k.presets && (kind === "ladder" || SLAD.includes(kind) || kind === "grid")) Object.assign(vals, {risk_pct: 0.2}, k.presets[0].fields);
  formSheet(k.label, `<p>${esc(k.about)}</p>` + presetsHtml(kind), strategyKeys(kind), vals, descsFor(kind), "Add (signals only)",
            v => cmd("strategy_add", {fields: Object.assign(v, {kind})}));
}

function editRules() {
  const g = S.settings.guard, vals = Object.assign({base_stake_usdt: S.settings.account.base_stake_usdt, lock_hours: S.lock_hours,
                                                    wallet_includes_upnl: !!S.settings.account.wallet_includes_upnl}, g);
  const keys = ["#Your money", "base_stake_usdt", "#Take profit for the whole account", "goal_multiple",
                "#Trailing stop for the whole account", "floor_on", "floor_arm_multiple", "floor_trail_pct", "floor_cooldown_hours",
                "#Position size limits", "max_account_leverage", "max_position_leverage", "foreign_positions",
                "#Safety", "lock_hours", "wallet_includes_upnl"];
  const intro = S.lock_hours ? `<p>Safer changes apply at once. Changes that raise risk wait ${S.lock_hours} h.</p>` : "";
  const descs = Object.assign({}, RULES);
  if (S.can_bank === false) descs.goal_multiple = Object.assign({}, RULES.goal_multiple,     // no transfers on this exchange: say what happens instead
    {hint: "At this profit the bot closes every position, pauses, and tells you how much is above the starting balance."});
  formSheet("Risk control", intro, keys, vals, descs, "Save", v => {
    const guard = Object.assign({}, v), account = {base_stake_usdt: v.base_stake_usdt, wallet_includes_upnl: v.wallet_includes_upnl}, lock_hours = v.lock_hours;
    delete guard.base_stake_usdt; delete guard.lock_hours; delete guard.wallet_includes_upnl;
    if (!guard.floor_on) for (const k of FLOOR_FIELDS) delete guard[k];        // off: its settings were not shown, and stay as saved
    cmd("settings_set", {account, guard, lock_hours});
  });
}

function editBank() {
  formSheet("Profit transfer", `<p>You will be asked for your password to save this.</p>`, ["destination", "coin", "network", "address", "min_withdraw", "min_bank_usdt"],
            S.settings.bank, RULES, "Save", v => cmd("settings_set", {bank: v}));
}

const ACTIONS = {
  tab: d => { tab = d.tab; render(); window.scrollTo(0, 0); },
  login: () => login(),
  setup: () => setup(),
  "k-set": d => {
    const k = KEYS.keys.find(x => x.id === d.id);
    openSheet(`<h3>${esc(k.label)}</h3><p>${esc(k.what)}. Paste it here; it is saved on the bot's computer and never shown again.</p>
      <label class="f">Key<input type="password" id="kv" autocomplete="off" autocapitalize="off" spellcheck="false"></label>
      <label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Save")}`,
      () => call("api/keys/set", {id: d.id, value: $("kv").value, password: $("kp").value}));
  },
  "k-del": d => openSheet(`<h3>Remove this key?</h3><p>${esc(KEYS.keys.find(x => x.id === d.id).label)} is deleted from the bot's computer.</p>
      <label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Remove", true)}`,
      () => call("api/keys/remove", {id: d.id, password: $("kp").value})),
  "m-set": d => {
    const live = d.mode === "live";
    const can = (curEx() || {}).can_bank !== false;
    const text = {paper: `Demo trading: a simulated account on live prices. No orders go to ${EXN()}.`, dry_run: `Reads your real ${EXN()} account and logs what it would do. No orders are placed.`,
                  live: can ? "Real orders, real funds, real withdrawals to the address set in Settings." : `Real orders and real funds on ${EXN()}.`}[d.mode];
    openSheet(`<h3>Switch to ${esc(MODES[d.mode])}?</h3><p>${esc(text)} The bot restarts in that mode with that mode's own strategies and risk settings.</p>
      ${live ? `<label class="f">Type LIVE to confirm<input type="text" id="mc" autocomplete="off" autocapitalize="characters" spellcheck="false"></label>` : ""}
      <label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Switch", live)}`,
      async () => { if (await call("api/mode", {mode: d.mode, password: $("kp").value, confirm: live ? $("mc").value.trim() : ""})) { META = null; tab = "overview"; } });
  },

  "a-setup": () => {
    const cur = APPSET.alerts.ntfy_topic, rnd = "tradebot-" + Array.from(crypto.getRandomValues(new Uint8Array(12)), b => "abcdefghijkmnpqrstuvwxyz23456789"[b % 32]).join("");
    formSheet("Phone alerts", `<p>1. Install the free app <b>ntfy</b> on your phone.<br>2. In it, tap + and subscribe to the alert name below, typed exactly.<br>3. Save here, then press "Send a test alert".</p>`,
              ["ntfy_topic"], {ntfy_topic: cur || rnd}, PROGRAM, "Save", v => call("api/app", v));
  },
  "a-test": () => call("api/alert-test", {}),
  "boot-on": () => call("api/app", {boot_start: true}),
  "boot-off": () => call("api/app", {boot_start: false}),
  "awake-on": () => call("api/app", {keep_awake: true}),
  "awake-off": () => call("api/app", {keep_awake: false}),
  "appset-refresh": async () => { APPSET = await (await fetch("api/app", {cache: "no-store", credentials: "same-origin"})).json(); render(); },
  "a-report": () => formSheet("Daily report", `<p>One message a day with your balance and how the day went. Empty = off.</p>`, ["daily_report"],
              {daily_report: APPSET.alerts.daily_report || ""}, PROGRAM, "Save", v => call("api/app", {daily_report: v.daily_report || ""})),
  "a-url": () => openSheet(`<h3>Address the alert buttons open</h3><p>The address you open the app at away from home, e.g. https://bot.yoursite.com. A tap on an alert opens it; Advisor alerts get Open long / Open short buttons that open the order form for that pair. You still review and confirm every order in the app.</p>
      <label class="f">App address<input id="au" value="${esc(APPSET.alerts.app_url || "")}" placeholder="https://bot.example.com" autocapitalize="off" spellcheck="false"></label>
      <label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Save")}`,
      () => call("api/app", {app_url: $("au").value, password: $("kp").value})),
  "a-off": () => confirmSheet("Turn phone alerts off?", "The bot stops pushing alerts. The log in the app is not affected.", "Turn off", () => call("api/app", {ntfy_topic: ""}), true),
  "p-edit": () => formSheet("Fees and timing", `<p>Fees are used by Demo mode and by the signal stats. Changing fees or the check interval restarts the bot (a few seconds).</p>`,
              ["taker", "maker", "slippage", "funding_per_day", "poll_seconds", "session_hours", "heartbeat_url"],
              Object.assign({poll_seconds: APPSET.poll_seconds, session_hours: APPSET.session_hours, heartbeat_url: APPSET.alerts.heartbeat_url}, APPSET.fees), PROGRAM, "Save",
              v => { const ch = {}; const f = {taker: v.taker, maker: v.maker, slippage: v.slippage, funding_per_day: v.funding_per_day};
                     if (JSON.stringify(f) !== JSON.stringify(APPSET.fees)) ch.fees = f;
                     if (v.poll_seconds !== APPSET.poll_seconds) ch.poll_seconds = v.poll_seconds;
                     if (v.session_hours !== APPSET.session_hours) ch.session_hours = v.session_hours;
                     if (v.heartbeat_url !== APPSET.alerts.heartbeat_url) ch.heartbeat_url = v.heartbeat_url;
                     if (!Object.keys(ch).length) return toast("Nothing changed."); call("api/app", ch); }),
  "u-check": async () => {
    toast("Checking...", false, true);
    try { const r = await fetch("api/update", {cache: "no-store", credentials: "same-origin"}); UPD = await r.json(); } catch (e) { UPD = {error: "no connection to the bot"}; }
    toast(UPD.error ? UPD.error : UPD.newer ? `v${UPD.latest} is available.` : "You have the latest version.", !!UPD.error); render();
  },
  "u-install": () => openSheet(`<h3>Install v${esc(UPD.latest)}?</h3><p>The bot downloads the new version, checks it against its checksum, closes and starts again with it. That takes about half a minute; orders already on ${esc(EXN())} stay there and can fill meanwhile. This page reloads itself when the bot is back.</p>
      <label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Install")}`,
      () => call("api/update", {password: $("kp").value})),
  "u-repo": () => openSheet(`<h3>Update source</h3><p>The GitHub repository the new versions come from, written as owner/name. Only change this to a repository you control: whatever it publishes runs on this computer.</p>
      <label class="f">Repository<input id="ur" value="${esc(APPSET.update_repo || "")}" placeholder="owner/name"></label>
      <label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Save")}`,
      () => call("api/app", {update_repo: $("ur").value, password: $("kp").value})),
  "n-edit": () => openSheet(`<h3>Who can open the app</h3><p>Changing this restarts the app's own web server. If you change the port, reopen the app at the new address.</p>`
              + field("home_network", APPSET.home_network, PROGRAM.home_network) + field("port", APPSET.port, PROGRAM.port)
              + `<label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Save")}`,
              () => { let v; try { v = readForm(); } catch (e) { return toast(e.message, true); }
                      const ch = {password: $("kp").value}; if (v.home_network !== APPSET.home_network) ch.home_network = v.home_network; if (v.port !== APPSET.port) ch.port = v.port;
                      if (Object.keys(ch).length < 2) return toast("Nothing changed."); call("api/app", ch); }),
  "m-reset": () => openSheet(`<h3>Reset ${esc(MODES[(S && S.mode) || KEYS.mode])} to the built-in defaults?</h3><p>This mode's strategies, risk settings, stats and history are erased and it starts again as new. Open positions on the exchange are not touched. Keys, password and the other modes are kept.</p>
      <label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Reset", true)}`,
      () => call("api/reset-mode", {password: $("kp").value})),
  "pw-change": () => openSheet(`<h3>Change the app password</h3><p>Every other device is signed out.</p>
      <label class="f">Current password<input type="password" id="po" autocomplete="current-password"></label>
      <label class="f">New password (10+ characters)<input type="password" id="pn1" autocomplete="new-password"></label>
      <label class="f">New password again<input type="password" id="pn2" autocomplete="new-password"></label>${acts("Change")}`,
      () => { if ($("pn1").value !== $("pn2").value) return toast("The two new passwords are not the same.", true); call("api/password", {old: $("po").value, new: $("pn1").value}); }),
  cancel: () => closeSheet(),
  "p-reset": () => confirmSheet("Reset the demo balance?", `The demo account goes back to ${n(S.base, 0)} USDT. Its positions and open orders are closed, and the position history and stats are cleared. Your strategies, the pairs that are on and your settings stay as they are.`,
                               "Reset balance", () => cmd("paper_reset"), true),
  trade: d => tradeSheet(d.id),
  "log-view": d => { logView = d.view; render(); },
  ok: () => { if (okFn) okFn(); },
  pause: () => confirmSheet("Pause strategies?", "They stop opening and closing positions. Open positions stay open. " + guards() + " stay active.", "Pause", () => cmd("pause")),
  resume: () => cmd("resume"),
  "bot-off": () => {
    const nO = (S.positions || []).reduce((a, p) => a + (p.orders || []).length, 0) + (S.other_orders || []).length;
    confirmSheet("Turn the bot off?", "The bot stops completely. It places, moves and cancels no orders, and " + guards().replace(/^The/, "the") + " stop acting. Open positions stay open. "
      + (nO ? `The ${nO} order${nO > 1 ? "s" : ""} already on ${EXN()} stay${nO > 1 ? "" : "s"} there and can still fill. ` : "")
      + "Buttons you tap yourself (Close, Add, Cancel) still work. It stays off, also after a restart, until you turn it on here.", "Turn off", () => cmd("bot_off"), true);
  },
  "adv-on": () => {
    const nO = (S.positions || []).reduce((a, p) => a + (p.orders || []).length, 0) + (S.other_orders || []).length;
    confirmSheet("Turn Advisor on?", "The bot stops trading and only reads. Each time a strategy's signals agree on long or short, you get a message with the price and where it sits in the last 24 h range. "
      + "It places, moves and cancels no orders, and " + guards().replace(/^The/, "the") + " stop acting. Open positions stay open"
      + (nO ? `; the ${nO} order${nO > 1 ? "s" : ""} already on ${EXN()} stay${nO > 1 ? "" : "s"} there and can still fill, but a TP is not moved after a DCA fill` : "")
      + ". Buttons you tap yourself (Close, Add, Cancel, orders) still work. It stays on, also after a restart, until you turn it off here.", "Turn on", () => cmd("advisor_on"));
  },
  "adv-off": () => confirmSheet("Turn Advisor off?", "The bot trades again at its next check: " + (S.paused ? "strategies stay paused until you press Resume; " : "strategies, ")
      + guards().replace(/^The/, "the") + " act again.", "Turn off", () => cmd("advisor_off"), S.mode === "live"),
  "bot-on": () => confirmSheet("Turn the bot on?", "It starts working again at its next check: " + (S.paused ? "strategies stay paused until you press Resume; " : "strategies, ")
      + guards().replace(/^The/, "the") + " act again." + (S.floor_on === false ? "" : " The trailing stop measures from your equity as it is now."), "Turn on", () => cmd("bot_on"), S.mode === "live"),
  cashout: () => confirmSheet("Take profit now?", `Closes all positions at market price and takes out everything above the starting balance (${n(S.base)} USDT). Profit transfer: ${S.bank_to}.`, "Take profit", () => cmd("cash_out"), true),
  closeall: () => confirmSheet("Close all positions?", "All positions are closed at market price. Strategies pause until you press Resume.", "Close all", () => cmd("close_all"), true),
  close: d => confirmSheet("Close this position?", `${sym(d.symbol)} ${d.side} is closed at market price.`, "Close", () => cmd("close", {symbol: d.symbol, side: d.side}), true),
  "s-edit": d => editStrategy(strat(d.id)),
  bt: async d => { backtestSheet(strat(d.id)); try { const r = await (await fetch("api/backtest", {cache: "no-store", credentials: "same-origin"})).json(); if (r.id === d.id && (r.running || r.result || r.error)) backtestPoll(d.id); } catch (e) { /* nothing yet */ } },
  chart: d => chartOpen(d.sym),
  "ch-tf": d => chartOpen(CH.symbol, d.tf),
  "ch-alert": () => { const v = $("ch_alert").value, s = CH.symbol; if (v === "") return toast("Type a price first.", true); cmd("palert_add", {kind: "price", symbol: s, value: Number(v)}); },
  "mv-out": () => openSheet(`<h3>Download the move file?</h3><p><b>This turns the bot here off,</b> and it stays off until you turn it on here again: two bots must never trade one account. Open positions stay open, and orders already on ${esc(EXN())} stay there. The file holds no keys and no password.</p>
      <label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Turn off and download", true)}`, async () => {
        const password = $("kp").value;
        closeSheet(); toast("Preparing the file...", false, true);
        const r = await post("api/move/out", {password});
        if (r.status === 401) return showLogin(r.body);
        if (r.status !== 200) return toast(r.body.error || "no answer from the bot", true);
        const u = URL.createObjectURL(new Blob([JSON.stringify(r.body.file)], {type: "application/json"})), l = document.createElement("a");
        l.href = u; l.download = "weexbot-move.json"; document.body.appendChild(l); l.click(); l.remove();
        setTimeout(() => URL.revokeObjectURL(u), 60000);
        toast("Downloaded: weexbot-move.json. The bot here is off."); tick();
      }),
  "mv-in": () => openSheet(`<h3>Load a move file</h3><p>Everything this bot has now (strategies, settings, history) is replaced by what is in the file; a copy of it stays on the computer. The bot restarts switched off. Keys are not in the file: add them under API keys.</p>
      <label class="f">The file<input type="file" id="mvf" accept=".json,application/json"></label>
      <label class="f">Your app password<input type="password" id="kp" autocomplete="current-password"></label>${acts("Load", true)}`, async () => {
        const f = $("mvf").files[0], password = $("kp").value;
        if (!f) return toast("Choose the file first.", true);
        let file; try { file = JSON.parse(await f.text()); } catch (e) { return toast("That is not a move file.", true); }
        if (await call("api/move/in", {file, password})) { META = null; tab = "overview"; }
      }),
  "pa-new": () => alertSheet(),
  "pa-del": d => cmd("palert_del", {id: d.id}),
  fi: d => { finderSheet(strat(d.id)); finderPoll(d.id); },
  "fi-run": async d => {
    const r = await post("api/finder", {id: d.id, days: +d.days});
    if (r.status === 401) return showLogin(r.body);
    if (r.status !== 200) return toast(r.body.error || "could not start", true);
    finderPoll(d.id);
  },
  "fi-stop": async d => { await post("api/finder", {stop: true}); finderPoll(d.id); },
  "fi-use": d => {
    const x = strat(d.id), f = FIR && FIR.picks[+d.i] && FIR.picks[+d.i].fields;
    if (!x || !f) return;
    confirmSheet("Use these settings?", `${x.name} changes to: ${setLine(f).replace(/&amp;/g, "and")}. Now: ${setLine(x).replace(/&amp;/g, "and")}. A trade that is open keeps the TP and DCA step it opened with. Changing settings resets this strategy's stats.`,
                 "Use them", () => cmd("strategy_set", {id: x.id, fields: f}), S.mode === "live" && x.trade);
  },
  "sc-open": () => { tab = "log"; logView = "signals"; scoreAt = 0; render(); window.scrollTo(0, 0); },
  "sc-lv": d => { scoreLv = d.lv; render(); },
  "sc-all": () => { scoreAll = true; render(); },
  "sc-clear": () => confirmSheet("Start the scorecard again?", "The signals recorded so far are erased. New signals are scored from now on.", "Erase", async () => { await call("api/score", {clear: true}); loadScore(); }, true),
  "bt-run": d => backtestRun(d.id, +d.days, d.alt ? {fixed_pct: !strat(d.id).fixed_pct} : null),
  "s-add": () => addStrategy(),
  "s-new": d => newStrategy(d.kind),
  preset: d => applyPreset(d.kind, +d.i),
  "s-toggle": d => { const x = strat(d.id); cmd("strategy_set", {id: x.id, fields: {enabled: !x.enabled}}); },
  "s-trade": d => {
    const x = strat(d.id);
    if (x.trade) return confirmSheet("Stop auto-trade for " + x.name + "?", "It stops placing orders and keeps tracking its signals. A position it already has stays open until you close it.", "Stop auto-trade",
                                     () => cmd("strategy_set", {id: x.id, fields: {trade: false}}));
    confirmSheet("Start auto-trade for " + x.name + "?", `It places ${orders()} on ${sym(x.symbol)} on each signal: ` + (isLad(x)
                   ? `up to ${(100 * x.risk_pct).toFixed(0)}% of equity as margin per trade, at ${x.exchange_leverage}x, with up to ${x.ladder_adds} DCA order(s).` : x.size_mode === "auto"
                   ? `${(100 * x.risk_pct).toFixed(1)}% of equity as margin, auto leverage up to ${x.exchange_leverage}x.`
                   : `position size ${x.leverage}x equity at ${x.exchange_leverage}x leverage.`),
                 "Start auto-trade", () => cmd("strategy_set", {id: x.id, fields: {trade: true}}), S.mode === "live");
  },
  "s-copy": d => openSheet(`<h3>Copy ${esc(strat(d.id).name)} to other pairs</h3><p>Same strategy, one copy per pair, each starting as signals only.</p>
    <label class="f">Pairs<input type="text" id="cp" placeholder="ETH, SOL, XRP" autocapitalize="characters" autocomplete="off" spellcheck="false">
    <span class="h">Coin names separated by commas. USDT perpetuals are assumed.</span></label>${acts("Copy")}`,
    () => cmd("strategy_copy", {id: d.id, symbols: $("cp").value})),
  "coin-rule": () => {
    let h = `<h3>Strategy for pairs you switch on</h3><p>Switching a pair on copies this strategy to it, with its timeframe, size and long/short setting, and starts auto-trade. Pairs that are already on keep the strategy they have.</p>`;
    for (const x of S.strategies) {
      h += `<button class="pick" data-act="coin-rule-set" data-id="${esc(x.id)}"><b>${x.id === S.coin_rule ? "✓ " : ""}${esc(x.name)}</b><small>${esc(ruleLabel(x))} · ${x.long_only ? "long only" : "long &amp; short"} · ${esc(sizeText(x))}</small></button>`;
    }
    openSheet(h + `<div class="acts"><button data-act="cancel">Cancel</button><button data-act="s-add">Add strategy</button></div>`);
  },
  "coin-rule-set": d => cmd("coin_rule", {id: d.id}),
  orders: d => ordersSheet(d.symbol, d.side),
  plan: d => planSheet(d.symbol, d.side),
  "of-open": d => orderSheet(d.sym, d.side),
  "of-type": d => { OF.type = d.type; ofSync(); },
  "of-pct": d => {
    if (OF.reduce) { OF.all = +d.q === 100; $("of_amount").value = OF.all ? +OF.pos.notional.toFixed(2) : Math.floor(OF.pos.notional * d.q / 100); }
    else $("of_amount").value = Math.floor(ofCap() * ofLev() * d.q / 100);
    ofSync();
  },
  "pos-view": d => { posView = d.view; render(); },
  "o-cancel": d => cmd("order_cancel", {symbol: d.symbol, id: d.id}, undefined, "Cancel failed: "),
  coin: d => {
    const r = (S.top || []).find(x => x.symbol === d.sym), rule = S.strategies.find(x => x.id === S.coin_rule);
    if (!r) return;
    if (!r.on) {
      if (!rule) return toast("Add a strategy first: it is what a pair uses when you switch it on.", true);
      return confirmSheet(`Auto-trade ${sym(r.symbol)}?`, `"${rule.name}" (${ruleLabel(rule)}) is copied to ${sym(r.symbol)} and places ${orders()} on each signal, ${rule.long_only ? "long only" : "long or short"}. Size: ${sizeText(rule)}.`,
                          "Turn on", () => cmd("coin_on", {symbol: r.symbol}));
    }
    const own = S.strategies.find(x => x.name === r.rule), lad = own && isLad(own);
    confirmSheet(`Stop auto-trade on ${sym(r.symbol)}?`, !r.side ? `No new positions on ${sym(r.symbol)}.`
                 : lad ? `No new positions on ${sym(r.symbol)}. Its open ${r.side} (${n(r.notional, 0)} USDT) stays, with its TP and DCA orders, until it closes. To close it now, use Close under Positions.`
                       : `No new positions on ${sym(r.symbol)}. Its open ${r.side} (${n(r.notional, 0)} USDT) stays open until you close it under Positions: the strategy will no longer close it.`,
                 "Turn off", () => cmd("coin_off", {symbol: r.symbol}));
  },
  "s-reset": d => confirmSheet("Reset these stats?", "Its record of past signals is erased.", "Reset", () => cmd("strategy_reset_score", {id: d.id}), true),
  "s-del": d => confirmSheet("Delete " + strat(d.id).name + "?", "A position it has stays open until you close it.", "Delete", () => cmd("strategy_delete", {id: d.id}), true),
  "r-edit": () => editRules(),
  "b-edit": () => editBank(),
  "c-cancel": d => cmd("change_cancel", {id: d.id}),
  logout: async () => { await post("api/logout"); loginShown = false; tick(); },
  "logout-all": () => confirmSheet("Sign out every device?", "Every phone and browser, this one included, has to sign in again.", "Sign out all", () => cmd("logout_all")),
};

document.addEventListener("click", e => {
  if (e.target === $("sheet")) return closeSheet();
  const el = e.target.closest("[data-act]");
  if (el && ACTIONS[el.dataset.act]) ACTIONS[el.dataset.act](el.dataset);
});
document.addEventListener("input", e => { if (e.target.dataset && e.target.dataset.k && !$("sheet").hidden) syncCalc(); });
document.addEventListener("change", e => { if (e.target.id === "f_size_mode" || e.target.id === "f_floor_on" || e.target.id === "f_flip_on" || e.target.id === "f_tp_auto" || e.target.id === "f_grid_auto" || e.target.id === "f_fixed_pct") syncForm(); if (e.target.classList && e.target.classList.contains("of")) ofSync(); });
document.addEventListener("input", e => { if (e.target.classList && e.target.classList.contains("of")) { if (e.target.id === "of_amount" && OF) OF.all = false; ofSync(); } });
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && !$("sheet").hidden) return closeSheet();
  if (e.key !== "Enter" || e.target.tagName !== "INPUT") return;
  if (e.target.id === "pw") login(); else if (e.target.id === "np1" || e.target.id === "np2") setup(); else if (okFn) okFn();
});
try {                                             // back from the reload after an update: on the same tab
  const back = sessionStorage.getItem("back");
  sessionStorage.removeItem("back");
  if (back && PANES[back]) { tab = back; toast("The app was updated."); }
} catch (e) { /* no storage: start on the first tab */ }
tick();
setInterval(poll, 2000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { fullAt = 0; if (S) S.time = 0; poll(); } });     // back on the screen: everything at once
