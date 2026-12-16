"""AI decision strategy: the bot sends a packet of market data to the Claude API and gets back long / short / flat.

The answer only chooses a direction for one strategy. Position size, the caps, the goal and the floor stay in
the bot's own code, and nothing in the answer can change them. If the API cannot be reached the strategy keeps
its last answer for two intervals and then goes flat.

The API key is read from ANTHROPIC_API_KEY in the .env file. It is never written to config, state or logs.
"""
import json
import time
import urllib.request

from . import strategy as strat

API_URL = "https://api.anthropic.com/v1/messages"
MODELS = ("claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")
FRAMES = (("1d", 60), ("4h", 60), ("1h", 48), ("15m", 32))

SYSTEM = """You are the decision step of an automated crypto futures trading bot that one person runs on his own \
exchange account. Every few hours the bot sends you a packet of data for one perpetual-futures market, and you answer \
with the position to hold until the next packet: long, short or flat. You choose direction only. Position size, \
leverage limits, profit banking and the loss floor are fixed in the bot's code and are not part of your decision.

What to weigh:
- A round trip costs about {round_trip} (taker fees plus slippage), and a long pays about {fund_day} a day in funding. A change of \
position has to be worth more than that, so holding the current position is often better than flipping it.
- Research the owner commissioned on 2014-2026 data found that fast signals built from candles, volume and indicators \
had no edge after fees; that a slow daily trend rule (long while the 10-day EMA is above the 30-day EMA, otherwise \
flat) lost less than holding during falling markets; that buying a 3% drop in an hour and selling 4 hours later paid before 2025 and lost in 2025-26, while the same \
entry sold at 2% above the average price (or after 72 hours) was positive in every period tested; \
and that shorting did not pay. Flat is a full answer, and it is the right one whenever the data does not clearly \
favour a side.
- When the packet has "across_exchanges", it shows what the coin is doing beyond this one market: the share of spot and \
of perpetual taker volume that was buying over several windows (0.5 is balanced), the perpetual's premium over spot, \
open interest and its change, funding, the long/short account ratio, and recent liquidations of longs and of shorts in \
dollars. None of these inputs was in the owner's test data, so treat them as context, not as proven signals.
- Every call is independent. You remember nothing from earlier calls, so the packet carries your recent answers and \
the running score of how this strategy's past signals turned out. Use that record to judge how much to trust \
yourself here.

- When the packet has "you_choose_leverage", also choose the leverage for the trade, as a whole number inside the range it \
gives. The trade uses isolated margin: at leverage L it is closed with its margin lost when price moves about \
(100/L - 0.5)% against it, so 20x is closed by a 4.5% move and 10x by a 9.5% move. For scale, on Bitcoin from 2014 to \
2026, one long in ten taken after a 3% drop in an hour fell a further 5.4% within four hours; at 20x those entries were \
liquidated 17% of the time in 2014-22 and averaged a loss per trade, while at 10x they averaged a gain. Pick the leverage \
whose liquidation distance sits outside the adverse move you think is plausible before the next packet.

Answer with one JSON object and nothing else:
{{"action": "long" | "short" | "flat", "confidence": <number from 0 to 1>, "reason": "<one or two plain sentences>"}}
and, only when the packet asks you to choose it, one more field: "leverage": <whole number>

"confidence" is your probability that the position makes money after costs over the next interval. The bot treats \
any answer below the owner's threshold as flat, so report the number you actually believe."""


def make_ask(api_key, timeout=90, url=API_URL, opener=None):
    """Returns ask(system, user, model, max_tokens) -> the model's text. Raises on any HTTP or network error."""
    def ask(system, user, model, max_tokens=500):
        body = json.dumps({"model": model, "max_tokens": max_tokens, "system": system,
                           "messages": [{"role": "user", "content": user}]}).encode()
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
            data = json.loads(r.read())
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    return ask


def parse(text):
    """Strict reading of the model's answer. Anything that is not a clean decision raises ValueError."""
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("the answer held no JSON object")
    try:
        d = json.loads(text[a:b + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"the answer was not valid JSON: {e}")
    action = str(d.get("action", "")).strip().lower()
    if action not in ("long", "short", "flat"):
        raise ValueError(f"unknown action: {action!r}")
    try:
        conf = float(d.get("confidence"))
    except (TypeError, ValueError):
        raise ValueError("confidence was not a number")
    if not 0.0 <= conf <= 1.0:
        raise ValueError(f"confidence out of range: {conf}")
    out = {"action": action, "confidence": conf, "reason": " ".join(str(d.get("reason", "")).split())[:400]}
    try:                                             # optional; the bot clamps it to the owner's range and ignores anything unusable
        lev = float(d.get("leverage"))
        if lev == lev and 1 <= lev <= 1000:
            out["leverage"] = int(lev)
    except (TypeError, ValueError):
        pass
    return out


def _sig(x):
    return float(f"{x:.6g}")


def build_packet(s, now, frames, last_price, funding=None, position=0, book=None, history=None, max_leverage=None, market=None):
    """frames: {timeframe: [(open_time_ms, close, volume?), ...]} closed candles, oldest first."""
    out = {"market": s["symbol"], "time_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(now)), "last_price": _sig(last_price),
           "next_decision_in_minutes": s["ai_minutes"], "shorts_allowed": not s["long_only"],
           "current_position": {1: "long", -1: "short"}.get(position, "flat"), "frames": {}}
    if funding is not None:
        out["funding_rate_8h"] = _sig(funding)
    if max_leverage:
        out["you_choose_leverage"] = {"min": 1, "max": int(max_leverage)}
    if market:                                       # the cross-exchange picture, when the market feed is on
        rnd = lambda d: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in (d or {}).items()}
        sp, pp = market.get("spot") or {}, market.get("perp") or {}
        out["across_exchanges"] = {
            "age_seconds": int(now - market["t"]),
            "spot_taker_buy_share": rnd(sp.get("buy_pct")), "spot_venues": sp.get("venues"),
            "perp_taker_buy_share": rnd(pp.get("buy_pct")), "perp_venues": pp.get("venues"),
            "perp_premium_over_spot": pp.get("premium"), "open_interest_usd": pp.get("oi_usd"),
            "open_interest_change": rnd(pp.get("oi_chg")), "funding_rate_as_reported": pp.get("funding"),
            "long_short_account_ratio": pp.get("long_short"), "liquidations_usd": pp.get("liq_usd")}
    for tf, rows in frames.items():
        closes = [r[1] for r in rows]
        if len(closes) < 5:
            continue
        f = {"closes_oldest_first": [_sig(c) for c in closes], "change_over_window_pct": round(100 * (closes[-1] / closes[0] - 1), 2)}
        r = strat.rsi_series(closes, 14)[-1]
        if r is not None:
            f["rsi14"] = round(r, 1)
        if len(closes) > 30:
            f["ema10_above_ema30"] = strat.ema_series(closes, 10)[-1] > strat.ema_series(closes, 30)[-1]
        vols = [r[2] for r in rows if len(r) > 2]
        if len(vols) == len(rows):
            vr = strat.volume_ratio(vols, 20)
            if vr is not None:
                f["last_volume_vs_20_avg"] = round(vr, 2)
        out["frames"][tf] = f
    b = book or {}
    out["strategy_score"] = {"closed_signals": b.get("n", 0), "won": b.get("wins", 0),
                             "sum_of_net_returns_pct": round(100 * b.get("sum", 0.0), 2)}
    out["your_recent_answers"] = [{"time_utc": time.strftime("%m-%d %H:%M", time.gmtime(h["t"])), "action": h["action"],
                                   "confidence": h["confidence"], "price_then": _sig(h["price"])} for h in (history or [])[-8:]]
    return json.dumps(out, separators=(",", ":"))


def decide(ask, s, packet, round_trip=0.0014, fund_day=0.0003):
    if s["ai_model"] not in MODELS:
        raise ValueError(f"unknown model: {s['ai_model']}")
    system = SYSTEM.format(round_trip=f"{round_trip:.2%}", fund_day=f"{fund_day:.2%}")
    return parse(ask(system, packet, s["ai_model"]))
