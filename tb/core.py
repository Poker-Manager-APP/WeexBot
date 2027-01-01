"""The bot: one loop that (1) runs commands from the control app, (2) finishes any cash-out in progress,
(3) checks the goal and the floor, (4) enforces the size caps, (5) lets each strategy enter or exit.

Money rules
  goal    equity >= base x goal_multiple        -> close everything, bank everything above the base stake
  floor   (when floor_on) once the account's high >= base x floor_arm_multiple, a fall of floor_trail_pct from that high
          -> close everything, bank whatever is above the base stake, pause entries for the cooldown
  caps    total position size <= max_account_leverage x equity, any one position <= max_position_leverage x equity
          -> the largest position is cut back to the limit (or only reported, per `foreign_positions`)

Everything under "settings" (stake, rules, bank destination, strategies) can be changed from the control app
while the bot runs. `lock_hours` is optional: when above zero, changes that loosen the money rules wait that long.
"""
import copy
import json
import math
import os
import queue
import re
import secrets
import threading
import time
import tomllib

from . import ai as aimod
from . import market as mkt
from . import strategy as strat
from .exchange import ReadOnly

# One flat record per strategy. `trade` False = watch only: the signal is scored but no order is sent.
STRATEGY = {"id": "", "name": "BTC trend", "enabled": True, "trade": True, "symbol": "BTC/USDT:USDT", "kind": "ema_trend",
            "timeframe": "1d", "fast": 10, "slow": 30, "breakout_entry": 55, "breakout_exit": 20,
            "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "rsi_period": 14, "rsi_low": 30.0, "rsi_exit": 50.0,
            "bb_period": 20, "bb_width": 2.0, "signals": "ema_trend,macd,rsi", "agree": 2,
            "drop_pct": 0.05, "drop_minutes": 60, "hold_minutes": 240, "cooldown_minutes": 1440,
            "ai_model": "claude-fable-5-2", "ai_minutes": 240, "ai_min_confidence": 0.6,
            "min_volume_ratio": 0.0, "long_only": True, "leverage": 1.5, "exchange_leverage": 2, "refresh_seconds": 60,
            "outage_stop_pct": 0.25, "size_mode": "fixed", "risk_pct": 0.05, "room_mult": 24.0, "min_buy_pct": 0.0, "flow_window": "1h",
            "ladder_tp": 0.02, "ladder_step": 0.02, "ladder_adds": 2, "ladder_mult": 1.0, "ladder_hours": 72,
            "fast_agree": 5, "vol_target": 4.0, "vol_step": 4.0, "same_dir_wait": 60,
            "flip_on": False, "flip_min_usdt": 10.0,
            "dca_one": True,                                    # only the next DCA order rests on the exchange; the one after it goes out when that fills
            "dca_candle": True,                                 # one buy per 15-minute candle: after a buy, the next DCA order waits for the next candle
            "tp_auto": False, "vol_target_min": 1.0,
            "fixed_pct": False, "tp_pct": 0.0075, "dca_pct": 0.01,  # on: TP and DCA step as a fixed % of price instead of units
            "range_filter": 0.0,                                # no long in the top this-share of the 24 h range, no short in the bottom
            "max_loss_pct": 0.0,                                # close a trade once its loss after fees reaches this share of its margin budget
            "rr_zone": 0.2, "rr_rsi": 35.0,                     # range reversal: how near the bottom / top of the day, and the RSI level
            "grid_mode": "neutral", "grid_auto": True, "grid_hours": 48, "grid_low": 0.0, "grid_high": 0.0, "grid_count": 20,
            "grid_spacing": "geometric", "grid_exit": "pause", "grid_trend_pause": True}        # the TP slides between this and vol_target with the day's volatility       # reverse an open trade when the signals turn, once it is this far in profit after fees
# What the control app shows for each strategy type. "tested" is the result of my own tests, stated plainly.
KIND_INFO = {
    "ema_trend": {"label": "Trend (EMA cross)", "fields": ["timeframe", "fast", "slow"],
                  "about": "Long while the fast EMA is above the slow EMA, flat otherwise.",
                  "tested": "BTC daily 10/30 in 2025-26: -9% while holding BTC lost 36%. Its whole value is being out during falls.",
                  "presets_title": "Speed",
                  "presets_note": "Speed presets. Numbers are my test of this rule on BTC; 1 bp = 0.01%. Tap one to fill the form.",
                  "presets": [{"label": "Fast: 5m, 9 / 21", "fields": {'timeframe': '5m', 'fast': 9, 'slow': 21, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 14 trades a day. Average per trade before fees -1.8 / +0.4 / -0.4 bp; after a 15 bp round trip -16.8 / -14.6 / -15.4 bp."},
                                {"label": "Medium: 15m, 9 / 21", "fields": {'timeframe': '15m', 'fast': 9, 'slow': 21, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 5 trades a day. Average per trade before fees -1.7 / +2.1 / +1.6 bp; after a 15 bp round trip -16.7 / -12.9 / -13.4 bp."},
                                {"label": "Slow: 1d, 10 / 30, long only", "fields": {'timeframe': '1d', 'fast': 10, 'slow': 30, 'long_only': True}, "tested": "A few trades a year. BTC in 2025-26: -9% while holding BTC lost 36%."}]},
    "breakout": {"label": "Breakout (channel)", "fields": ["timeframe", "breakout_entry", "breakout_exit"],
                 "about": "Opens long after a close above the highest close of the entry window. Closes after a close below the lowest close of the exit window.",
                 "tested": "Did not beat the plain trend rule in my tests.",
                  "presets_title": "Speed",
                  "presets_note": "Speed presets. Numbers are my test of this rule on BTC; 1 bp = 0.01%. Tap one to fill the form.",
                  "presets": [{"label": "Fast: 5m, 1-hour range", "fields": {'timeframe': '5m', 'breakout_entry': 12, 'breakout_exit': 6, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 22 trades a day. Average per trade before fees -3.0 / -0.1 / -0.7 bp; after a 15 bp round trip -18.0 / -15.1 / -15.7 bp."},
                                {"label": "Medium: 15m, 6-hour range", "fields": {'timeframe': '15m', 'breakout_entry': 24, 'breakout_exit': 8, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 4 trades a day. Average per trade before fees -5.0 / +2.4 / -0.1 bp; after a 15 bp round trip -20.0 / -12.6 / -15.1 bp."},
                                {"label": "Slow: 1d, 55 / 20, long only", "fields": {'timeframe': '1d', 'breakout_entry': 55, 'breakout_exit': 20, 'long_only': True}, "tested": "A few trades a year. Did not beat the plain trend rule in my tests."}]},
    "macd": {"label": "MACD", "fields": ["timeframe", "macd_fast", "macd_slow", "macd_signal"],
             "about": "Long while the MACD line is above its signal line.",
             "tested": "Not tested on its own. It is a moving-average cross in another form.",
                  "presets_title": "Speed",
                  "presets_note": "Speed presets. Numbers are my test of this rule on BTC; 1 bp = 0.01%. Tap one to fill the form.",
                  "presets": [{"label": "Fast: 5m", "fields": {'timeframe': '5m', 'macd_fast': 12, 'macd_slow': 26, 'macd_signal': 9, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 23 trades a day. Average per trade before fees -1.8 / +0.5 / -0.3 bp; after a 15 bp round trip -16.8 / -14.5 / -15.3 bp."},
                                {"label": "Medium: 15m", "fields": {'timeframe': '15m', 'macd_fast': 12, 'macd_slow': 26, 'macd_signal': 9, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 8 trades a day. Average per trade before fees -1.7 / +0.2 / -0.3 bp; after a 15 bp round trip -16.7 / -14.8 / -15.3 bp."}]},
    "rsi": {"label": "RSI (oversold)", "fields": ["timeframe", "rsi_period", "rsi_low", "rsi_exit"],
            "about": "Opens long after RSI drops below the entry level. Closes when RSI rises above the exit level.",
            "tested": "Indicator rules of this kind did not survive fees in my tests.",
                  "presets_title": "Speed",
                  "presets_note": "Speed presets. Numbers are my test of this rule on BTC; 1 bp = 0.01%. Tap one to fill the form.",
                  "presets": [{"label": "Fast: 5m", "fields": {'timeframe': '5m', 'rsi_period': 14, 'rsi_low': 30, 'rsi_exit': 50, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 4 trades a day. Average per trade before fees +5.7 / +1.5 / +0.7 bp; after a 15 bp round trip -9.3 / -13.5 / -14.3 bp."},
                                {"label": "Medium: 15m", "fields": {'timeframe': '15m', 'rsi_period': 14, 'rsi_low': 30, 'rsi_exit': 50, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 1.3 trades a day. Average per trade before fees +0.8 / -10.2 / +1.7 bp; after a 15 bp round trip -14.2 / -25.2 / -13.3 bp."}]},
    "bollinger": {"label": "Bollinger Bands (BOLL)", "fields": ["timeframe", "bb_period", "bb_width"],
                  "about": "Opens long after a close below the lower band. Closes at the middle band.",
                  "tested": "Indicator rules of this kind did not survive fees in my tests.",
                  "presets_title": "Speed",
                  "presets_note": "Speed presets. Numbers are my test of this rule on BTC; 1 bp = 0.01%. Tap one to fill the form.",
                  "presets": [{"label": "Fast: 5m", "fields": {'timeframe': '5m', 'bb_period': 20, 'bb_width': 2.0, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 11 trades a day. Average per trade before fees +4.3 / +0.8 / +0.7 bp; after a 15 bp round trip -10.7 / -14.2 / -14.3 bp."},
                                {"label": "Medium: 15m", "fields": {'timeframe': '15m', 'bb_period': 20, 'bb_width': 2.0, 'long_only': False}, "tested": "BTC, long and short, 2020-22 / 2023-24 / 2025-26: about 4 trades a day. Average per trade before fees +4.5 / -2.4 / +1.2 bp; after a 15 bp round trip -10.5 / -17.4 / -13.8 bp."}]},
    "confluence": {"label": "Confluence (several signals agree)", "fields": ["timeframe", "signals", "agree", "fast", "slow", "breakout_entry",
                                                                             "breakout_exit", "macd_fast", "macd_slow", "macd_signal",
                                                                             "rsi_period", "rsi_low", "rsi_exit", "bb_period", "bb_width"],
                   "about": "Opens only when at least the chosen number of the listed signals point the same way.",
                   "tested": "Not tested. Signals built from the same price data mostly repeat each other; the scoreboard will show.",
                  "presets_title": "Speed",
                  "presets_note": "Speed presets. Numbers are my test of this rule on BTC; 1 bp = 0.01%. Tap one to fill the form.",
                  "presets": [{"label": "Fast: 5m, 2 of trend, MACD, breakout", "fields": {'timeframe': '5m', 'signals': 'ema_trend,macd,breakout', 'agree': 2, 'fast': 9, 'slow': 21, 'breakout_entry': 12, 'breakout_exit': 6, 'long_only': False}, "tested": "Not tested as a combination. Each part on its own lost about 15 bp a trade after fees at this speed."},
                                {"label": "Medium: 15m, 2 of trend, MACD, breakout", "fields": {'timeframe': '15m', 'signals': 'ema_trend,macd,breakout', 'agree': 2, 'fast': 9, 'slow': 21, 'breakout_entry': 24, 'breakout_exit': 8, 'long_only': False}, "tested": "Not tested as a combination. Each part on its own lost 13 to 20 bp a trade after fees at this speed."}]},
    "drop_reversal": {"label": "Drop reversal", "fields": ["drop_pct", "drop_minutes", "hold_minutes", "cooldown_minutes"],
                      "about": "Opens long after a fast drop of the set size, holds for a fixed time, then closes. One trade per cooldown.",
                      "tested": "BTC, 3% in 60 min: +44 and +47 bp per trade before fees in 2014-22 and 2023-24, then -32 bp in 2025-26."},
    "ladder": {"label": "Ladder (DCA: buy the drop, TP on the bounce)",
               "fields": ["drop_pct", "drop_minutes", "ladder_tp", "ladder_step", "ladder_adds", "ladder_mult", "ladder_hours", "cooldown_minutes"],
               "common": ["name", "symbol", "risk_pct", "exchange_leverage", "min_buy_pct", "flow_window"],
               "about": "Buys after a fast drop and places a TP limit order above the avg. entry price right away. If the price keeps falling it adds DCA orders "
                        "in fixed steps, a fixed number of times, and moves the TP down with the avg. entry price. Closes at the TP or at the max holding time.",
               "tested": "BTC, 3% in 60 min, sale +2%, 2 re-buys, 72 h, 3x: won 90% / 93% / 85% of ladders in 2014-22 / 2023-24 / 2025-26, "
                         "average +0.7% / +1.7% / +2.1% of the ladder's money, none liquidated. Against random entries with the same exits it led in all three periods.",
               "presets": [
                   {"label": "Balanced", "fields": {"drop_pct": 0.03, "drop_minutes": 60, "ladder_tp": 0.02, "ladder_step": 0.02, "ladder_adds": 2, "ladder_mult": 1.0, "ladder_hours": 72, "exchange_leverage": 3},
                    "tested": "3x, 2014-22 / 2023-24 / 2025-26: won 90 / 93 / 85% · average +0.7 / +1.7 / +2.1% of the ladder's money · 0% liquidated"},
                   {"label": "Quick TP", "fields": {"drop_pct": 0.03, "drop_minutes": 60, "ladder_tp": 0.01, "ladder_step": 0.02, "ladder_adds": 2, "ladder_mult": 1.0, "ladder_hours": 72, "exchange_leverage": 3},
                    "tested": "3x, 2014-22 / 2023-24 / 2025-26: won 96 / 98 / 94% · average +0.3 / +0.6 / +1.2% · 0% liquidated"},
                   {"label": "No DCA orders", "fields": {"drop_pct": 0.03, "drop_minutes": 60, "ladder_tp": 0.02, "ladder_step": 0.02, "ladder_adds": 0, "ladder_mult": 1.0, "ladder_hours": 72, "exchange_leverage": 3},
                    "tested": "3x, 2014-22 / 2023-24 / 2025-26: won 83 / 86 / 79% · average +0.8 / +2.7 / +1.5% · 0% liquidated"},
                   {"label": "Deep ladder", "fields": {"drop_pct": 0.03, "drop_minutes": 60, "ladder_tp": 0.02, "ladder_step": 0.02, "ladder_adds": 4, "ladder_mult": 1.0, "ladder_hours": 72, "exchange_leverage": 3},
                    "tested": "3x, 2014-22 / 2023-24 / 2025-26: won 92 / 93 / 85% · average +0.5 / +0.9 / +1.4% · 0% liquidated"},
                   {"label": "Small steps, 3x: buy a 0.5% drop, DCA every 0.5%, TP +0.5%",
                    "fields": {"drop_pct": 0.005, "drop_minutes": 15, "ladder_tp": 0.005, "ladder_step": 0.005, "ladder_adds": 4, "ladder_mult": 1.0, "ladder_hours": 720,
                               "cooldown_minutes": 15, "exchange_leverage": 3},
                    "tested": "3x, held up to 30 days, 2020-22 / 2023-24 / 2025-26: won 99.4 / 99.0 / 98.4% · average +0.09 / +0.24 / -0.18% · "
                              "liquidated 0.3 / 0 / 0.2% · about 2 / 1 / 0.7 ladders a day"},
                   {"label": "Small steps, 10x: the same at 10x",
                    "fields": {"drop_pct": 0.005, "drop_minutes": 15, "ladder_tp": 0.005, "ladder_step": 0.005, "ladder_adds": 4, "ladder_mult": 1.0, "ladder_hours": 720,
                               "cooldown_minutes": 15, "exchange_leverage": 10},
                    "tested": "10x, held up to 30 days, 2020-22 / 2023-24 / 2025-26: won 98.2 / 98.4 / 97.6% · average -0.14 / +0.07 / -0.67% · "
                              "liquidated 1.8 / 1.5 / 2.4%. A win is about 1 to 4% of the ladder's money; a liquidation is all of it"}],
               "presets_note": "Win rate and average result per ladder on BTC, on the money set aside for the ladder, after fees. Tap one to fill the form.",
               "hints": {"risk_pct": ["Margin budget per trade", "Share of your account set aside for one trade, all its orders together. It is the most that trade can lose"],
                         "exchange_leverage": ["Leverage", "1 to 20. Higher leverage puts the liq. price closer to your avg. entry price"],
                         "cooldown_minutes": ["Cooldown", "Minutes between trades, counted from the first order"]},
               "leverage_note": "Balanced ladder by leverage (liquidated in 2014-22 · average 2014-22 / 2023-24 / 2025-26): 3x 0% · +0.7 / +1.7 / +2.1%.  "
                                "5x 2% · +0.2 / +2.1 / +3.4%.  10x 7% · 0.0 / +3.3 / +6.9%.  20x 16% · -0.9 / +9.5 / +0.9%."},
    "signal_ladder": {"label": "Signal ladder (DCA, long or short)",
                      "fields": ["fast_agree", "fixed_pct", "tp_pct", "dca_pct", "vol_target", "tp_auto", "vol_target_min", "vol_step", "ladder_adds", "ladder_mult", "dca_one", "dca_candle", "ladder_hours", "same_dir_wait", "flip_on", "flip_min_usdt",
                                 "range_filter", "max_loss_pct"],
                      "common": ["name", "symbol", "risk_pct", "exchange_leverage", "long_only", "min_buy_pct", "flow_window"],
                      "about": "Watches seven fast signals (EMA trend on 5m, 15m and 1h; MACD, breakout, RSI and BOLL on 15m). "
                               "When enough of them point the same way it opens that side at market price, places the TP order and the next DCA order "
                               "on the exchange as limit orders (or all DCA orders at once, your choice), and moves the TP with the avg. entry price after each DCA fill. TP distance and DCA step "
                               "are sized by the pair's own volatility: one unit is its average 15-minute move over the last 24 hours.",
                      "tested": "BTC at 10x, 5 of 7 agree, target and spacing 4 units, 4 re-entries, held until target or liquidation, 2020-22 / 2023-24 / 2025-26: "
                                "reached the target 96.0 / 97.5 / 97.7% · liquidated 4.0 / 2.3 / 2.3% · average +0.01 / +0.24 / +0.29% of the ladder's money · "
                                "1.8 / 1.5 / 1.1 ladders a day. The averages are too small to tell apart from zero; entries at random moments reached the target as often.",
                      "presets": [
                          {"label": "Standard: 5 of 7 agree, TP 4 units, 4 DCA orders, 10x",
                           "fields": {"fast_agree": 5, "vol_target": 4.0, "vol_step": 4.0, "ladder_adds": 4, "ladder_mult": 1.0, "ladder_hours": 720, "same_dir_wait": 60,
                                      "exchange_leverage": 10, "risk_pct": 0.05, "long_only": False},
                           "tested": "10x, 2020-22 / 2023-24 / 2025-26: target reached 96.0 / 97.5 / 97.7% · liquidated 4.0 / 2.3 / 2.3% · average +0.01 / +0.24 / +0.29% · about 1.5 ladders a day per coin"},
                          {"label": "Same at 5x",
                           "fields": {"fast_agree": 5, "vol_target": 4.0, "vol_step": 4.0, "ladder_adds": 4, "ladder_mult": 1.0, "ladder_hours": 720, "same_dir_wait": 60,
                                      "exchange_leverage": 5, "risk_pct": 0.05, "long_only": False},
                           "tested": "5x: target reached 97.9 / 98.8 / 98.0% · liquidated 1.7 / 0.6 / 1.1% · average +0.26 / +0.61 / -0.14% · about 1.1 ladders a day per coin"},
                          {"label": "Looser: 4 of 7 agree, 10x",
                           "fields": {"fast_agree": 4, "vol_target": 4.0, "vol_step": 4.0, "ladder_adds": 4, "ladder_mult": 1.0, "ladder_hours": 720, "same_dir_wait": 60,
                                      "exchange_leverage": 10, "risk_pct": 0.05, "long_only": False},
                           "tested": "10x: target reached 95.3 / 97.2 / 96.4% · liquidated 4.7 / 2.1 / 3.3% · average -0.46 / +0.37 / -1.06% · about 1.5 ladders a day per coin"},
                          {"label": "Half-size TP: 2 units, 4 of 7, 10x",
                           "fields": {"fast_agree": 4, "vol_target": 2.0, "vol_step": 4.0, "ladder_adds": 4, "ladder_mult": 1.0, "ladder_hours": 720, "same_dir_wait": 60,
                                      "exchange_leverage": 10, "risk_pct": 0.05, "long_only": False},
                           "tested": "10x: target reached 98.0 / 97.7 / 98.5% · liquidated 1.9 / 1.1 / 1.4% · average -0.39 / -0.25 / -0.55% · 4.3 / 3.3 / 2.6 ladders a day"}],
                      "presets_note": "Results per ladder on BTC, on the money set aside for the ladder, after fees. Each sets 5% of the account per ladder, "
                                      "so four coins at 10x fill the 2x account cap. Tap one to fill the form.",
                      "hints": {"risk_pct": ["Margin budget per trade", "Share of your account set aside for one trade: the first order and all its DCA orders together. It is the most that trade can lose. "
                                                                          "This x leverage x the number of pairs has to fit under the max size of all positions in Settings"],
                                "exchange_leverage": ["Max leverage", "1 to 20. Higher = a bigger position from the same margin, and a liq. price closer to your entry. On a jumpy pair the bot uses less: only as much as lets every DCA order fill before the liq. price"],
                                "cooldown_minutes": ["Cooldown", "Minutes after a trade starts before the next may start"],
                                "ladder_adds": ["Max DCA orders", "How many times the bot may add to a trade that is going against you. 0 = it never adds"],
                                "ladder_mult": ["DCA size multiplier", "Size of each DCA order compared with the one before. 1 = same size, 2 = double each time"],
                                "ladder_hours": ["Max holding time", "Hours. A trade still open after this is closed at market price. 720 = 30 days"],
                                "long_only": ["Long only", "on = it only opens longs. Off = it also opens shorts when the signals point down"]}},
    "range_reversal": {"label": "Range reversal (buy low, sell high in a range)",
                       "fields": ["rr_zone", "rr_rsi", "fixed_pct", "tp_pct", "dca_pct", "vol_target", "tp_auto", "vol_target_min", "vol_step", "ladder_adds", "ladder_mult", "dca_one", "dca_candle", "ladder_hours",
                                  "same_dir_wait", "flip_on", "flip_min_usdt", "max_loss_pct"],
                       "common": ["name", "symbol", "risk_pct", "exchange_leverage", "long_only", "min_buy_pct", "flow_window"],
                       "about": "For a market moving sideways. Opens a long when three things agree: the price is near the bottom of its last 24 hours, "
                                "RSI on the 15-minute chart says it has fallen hard (oversold), and the last 15-minute candle closed at or below the lower "
                                "Bollinger Band. A short is the mirror image at the top. After that it trades exactly like the Signal ladder: TP and DCA "
                                "orders on the exchange, sized by the pair's own volatility.",
                       "tested": "Not tested over years like the other types. Use Backtest on its card to see how it did on the last 7 to 30 days.",
                       "presets": [
                           {"label": "Standard: bottom/top 20% of the day, RSI 35/65, TP 4 units, 4 DCA orders, 5x",
                            "fields": {"rr_zone": 0.2, "rr_rsi": 35.0, "vol_target": 4.0, "vol_step": 4.0, "ladder_adds": 4, "ladder_mult": 1.0, "ladder_hours": 720,
                                       "same_dir_wait": 60, "exchange_leverage": 5, "risk_pct": 0.05, "long_only": False}},
                           {"label": "Pickier: bottom/top 10%, RSI 30/70, TP 4 units, 4 DCA orders, 5x",
                            "fields": {"rr_zone": 0.1, "rr_rsi": 30.0, "vol_target": 4.0, "vol_step": 4.0, "ladder_adds": 4, "ladder_mult": 1.0, "ladder_hours": 720,
                                       "same_dir_wait": 60, "exchange_leverage": 5, "risk_pct": 0.05, "long_only": False}},
                           {"label": "Quick TP: bottom/top 20%, RSI 35/65, TP 2 units, 3 DCA orders, 5x",
                            "fields": {"rr_zone": 0.2, "rr_rsi": 35.0, "vol_target": 2.0, "vol_step": 4.0, "ladder_adds": 3, "ladder_mult": 1.0, "ladder_hours": 720,
                                       "same_dir_wait": 30, "exchange_leverage": 5, "risk_pct": 0.05, "long_only": False}}],
                       "presets_note": "Starting points, not tested results. Tap one to fill the form, then Backtest it.",
                       "hints": {"risk_pct": ["Margin budget per trade", "Share of your account set aside for one trade: the first order and all its DCA orders together. It is the most that trade can lose. "
                                                                          "This x leverage x the number of pairs has to fit under the max size of all positions in Settings"],
                                "exchange_leverage": ["Max leverage", "1 to 20. Higher = a bigger position from the same margin, and a liq. price closer to your entry. On a jumpy pair the bot uses less: only as much as lets every DCA order fill before the liq. price"],
                                "ladder_adds": ["Max DCA orders", "How many times the bot may add to a trade that is going against you. 0 = it never adds"],
                                "ladder_mult": ["DCA size multiplier", "Size of each DCA order compared with the one before. 1 = same size, 2 = double each time"],
                                "ladder_hours": ["Max holding time", "Hours. A trade still open after this is closed at market price. 720 = 30 days"],
                                "long_only": ["Long only", "on = it only opens longs. Off = it also opens shorts"]}},
    "grid": {"label": "Grid (sideways markets)",
             "fields": ["grid_mode", "grid_auto", "grid_hours", "grid_low", "grid_high", "grid_count", "grid_spacing", "grid_exit", "grid_trend_pause", "cooldown_minutes"],
             "common": ["name", "symbol", "risk_pct", "exchange_leverage"],
             "about": "Splits a price range into steps (grids) and keeps a limit order on each step: buy orders below the price and sell orders "
                      "above it. Each time the price drops one step and comes back up, a buy and a sell fill and the grid earns that step, less "
                      "the maker fees. It earns while the price goes up and down inside the range; if the price leaves the range it stops "
                      "earning, and holds what it bought (or sold short) on the way.",
             "tested": "Not tested over years like the other types. Use Backtest on its card to see how it did on the last 7 to 30 days.",
             "presets": [
                 {"label": "Neutral grid, auto range from the last 48 h, 20 grids, 3x",
                  "fields": {"grid_mode": "neutral", "grid_auto": True, "grid_hours": 48, "grid_count": 20, "grid_spacing": "geometric", "grid_exit": "close",
                             "grid_trend_pause": False, "cooldown_minutes": 60, "exchange_leverage": 3, "risk_pct": 0.1}},
                 {"label": "Grid that pauses in a trend: neutral, 48 h, 20 grids, 3x",
                  "fields": {"grid_mode": "neutral", "grid_auto": True, "grid_hours": 48, "grid_count": 20, "grid_spacing": "geometric", "grid_exit": "pause",
                             "grid_trend_pause": True, "cooldown_minutes": 60, "exchange_leverage": 3, "risk_pct": 0.1}},
                 {"label": "Long grid for a range that leans up: 72 h, 15 grids, 2x",
                  "fields": {"grid_mode": "long", "grid_auto": True, "grid_hours": 72, "grid_count": 15, "grid_spacing": "geometric", "grid_exit": "pause",
                             "grid_trend_pause": True, "cooldown_minutes": 60, "exchange_leverage": 2, "risk_pct": 0.1}}],
             "presets_note": "Starting points, not tested results. Tap one to fill the form, then Backtest it.",
             "hints": {"risk_pct": ["Margin budget for the grid", "Share of your account set aside for the whole grid, all its orders together. It is the most the grid can lose"],
                       "exchange_leverage": ["Max leverage", "1 to 20. Higher = bigger orders from the same margin, and a liq. price closer. The bot uses less "
                                                             "if needed, so a grid that has bought all the way down (or sold all the way up) is not liquidated before the end of its range"],
                       "cooldown_minutes": ["Wait before a new range", "Minutes. After the grid closes because the price left the range, an auto-range grid waits this long, then starts on a new range"]}},
    "ai": {"label": "AI decision (Claude)", "fields": ["ai_model", "ai_minutes", "ai_min_confidence"],
           "about": "Sends recent market data to the Claude API at each interval and holds the position it answers with.",
           "tested": "Cannot be backtested: the model has already seen past prices. The scoreboard is its only evidence."},
}
COMMON_FIELDS = ["name", "symbol", "size_mode", "leverage", "exchange_leverage", "risk_pct", "room_mult", "long_only", "outage_stop_pct",
                 "min_volume_ratio", "min_buy_pct", "flow_window"]
SIZE_MODES = ("fixed", "auto")
MMR = 0.005            # maintenance margin used to place liquidation: an isolated position at L x is liquidated about 1/L - 0.5% away
MAX_LEVERAGE = 20
FIELD_INFO = {                                       # label, type, and one plain sentence on what the setting does
    "name": ("Name", "text", "Any name you like. It shows on the strategy's card and in the history"),
    "symbol": ("Pair", "text", "The coin it trades, written like BTC/USDT:USDT (a USDT perpetual)"),
    "timeframe": ("Candle size", "choice", "How much time one candle covers. Smaller = faster signals and more trades"),
    "fast": ("Fast average (EMA)", "int", "Candles. The short-term average of the price"),
    "slow": ("Slow average (EMA)", "int", "Candles. The long-term average. Use a larger number than the fast one"),
    "breakout_entry": ("Entry window", "int", "Candles. It opens when the price closes above the highest close of this many candles"),
    "breakout_exit": ("Exit window", "int", "Candles. It closes when the price closes below the lowest close of this many candles"),
    "macd_fast": ("MACD fast", "int", "Candles. 12 is the usual setting"), "macd_slow": ("MACD slow", "int", "Candles. 26 is the usual setting"),
    "macd_signal": ("MACD signal", "int", "Candles. 9 is the usual setting"),
    "rsi_period": ("RSI period", "int", "Candles. 14 is the usual setting"),
    "rsi_low": ("RSI entry level (oversold)", "num", "It opens after RSI falls below this. 30 is the usual setting"),
    "rsi_exit": ("RSI exit level", "num", "It closes when RSI rises above this"),
    "bb_period": ("BOLL period", "int", "Candles. 20 is the usual setting"),
    "bb_width": ("BOLL width", "num", "How wide the bands are, in standard deviations. 2 is the usual setting"),
    "signals": ("Signals to combine", "text", "Any of: " + ", ".join(strat.SIGNALS)),
    "agree": ("Signals that must agree", "int", "How many of the listed signals must point the same way before it opens"),
    "drop_pct": ("Drop size", "pct", "How far the price must fall to open a trade"),
    "drop_minutes": ("Measured over", "int", "Minutes. The drop has to happen within this time"),
    "hold_minutes": ("Holding time", "int", "Minutes the trade stays open before it is closed"),
    "cooldown_minutes": ("Cooldown", "int", "Minutes to wait between trades"),
    "ai_model": ("Model", "choice", "Which Claude model is asked"), "ai_minutes": ("Ask every", "int", "Minutes between questions to the model"),
    "ai_min_confidence": ("Min. confidence", "pct", "Answers the model is less sure of than this count as no trade"),
    "min_volume_ratio": ("Volume filter", "num", "0 = off. 1.5 = open only on a candle with 1.5 times the usual volume"),
    "ladder_tp": ("Take profit (TP)", "pct", "How far above your avg. entry price the trade closes with profit"),
    "ladder_step": ("DCA step", "pct", "How far the price must fall from the last buy before the bot buys more"),
    "ladder_adds": ("Max DCA orders", "int", "How many times the bot may add to a trade that is going against you. 0 = it never adds. This fixes the most one trade can use"),
    "ladder_mult": ("DCA size multiplier", "num", "Size of each DCA order compared with the one before. 1 = same size, 2 = double each time"),
    "ladder_hours": ("Max holding time", "int", "Hours. A trade still open after this is closed at market price"),
    "fast_agree": ("Signals that must agree", "int", "The bot watches 7 signals. This many must point the same way before it opens a trade. 3 to 7. Lower = more trades, higher = pickier"),
    "same_dir_wait": ("Cooldown for the same side", "int", "Minutes to wait after a position closes before opening the same side (long or short) again. The other side can open right away. 0 = no wait"),
    "dca_one": ("One DCA order at a time", "bool", "on = only the next DCA order waits on the exchange, so the others do not hold your available balance. "
                                                   "The bot places the one after it when that one fills. Off = all DCA orders wait on the exchange from the start"),
    "dca_candle": ("One buy per 15-minute candle", "bool", "on = the bot never buys twice in the same 15-minute candle. After the first entry or a DCA fill, "
                                                         "the next DCA order goes out only when the next 15-minute candle starts (on the :00, :15, :30, :45). "
                                                         "If the price has already gone past that DCA price by then, it buys at the price then. Off = DCA orders can fill back to back"),
    "range_filter": ("Range filter", "pct", "0 = off. 20 = no long while the price is in the top 20% of its last 24 hours, and no short while it is in the bottom 20%. "
                                            "The 24-hour range runs from the lowest to the highest 15-minute close"),
    "max_loss_pct": ("Max loss per trade", "pct", "0 = off. 50 = close the trade at market price once its loss after fees reaches 50% of its margin budget. "
                                                  "Counted on the whole trade, DCA orders included"),
    "rr_zone": ("Buy and sell zone", "pct", "How near the bottom of its last 24 hours the price must be for a long (or the top, for a short). "
                                          "20 = the bottom or top 20% of the day's range"),
    "rr_rsi": ("RSI level", "num", "RSI (Relative Strength Index) shows how hard the price has moved lately, from 0 to 100. Below about 30-35 it has fallen hard "
                                   "(oversold); above about 65-70 it has risen hard (overbought). A long needs RSI at or below this number, a short at or above "
                                   "100 minus it. 35 = long at 35 or less, short at 65 or more"),
    "grid_mode": ("Direction", "choice", "Neutral = buy orders below the price and sell (short) orders above it, so it earns both ways in a range. "
                                         "Long = it only buys, and sells each buy one step higher; it starts by buying the part of the range above the price. "
                                         "Short = the mirror: it only sells short, and buys each back one step lower"),
    "grid_auto": ("Auto range", "bool", "on = the bot sets the lowest and highest price from the last hours set below, and sets a new range each time the grid "
                                        "starts again. Off = you set the two prices yourself"),
    "grid_hours": ("Auto range from the last", "int", "Hours. The range runs from the lowest to the highest 15-minute close in this time. 48 = the last two days"),
    "grid_low": ("Lowest price", "num", "The bottom of the range: the lowest buy order. Used when Auto range is off"),
    "grid_high": ("Highest price", "num", "The top of the range: the highest sell order. Used when Auto range is off"),
    "grid_count": ("Number of grids", "int", "How many steps the range is split into, 2 to 100. More grids = smaller steps: more trades, each earning less. "
                                             "Each step has to be wider than the fees: the card shows what one step earns after fees"),
    "grid_spacing": ("Spacing", "choice", "Arithmetic = the same price gap between every step (for example every 100 USDT). Geometric = the same % gap between every step "
                                          "(for example every 0.5%), so the steps are wider in price at the top of the range. Geometric suits a wide range; on a narrow one "
                                          "the two are almost the same"),
    "grid_exit": ("If the price leaves the range", "choice", "Pause = cancel the grid's orders, keep what it holds, and start again when the price comes back into the range. "
                                                             "Close = cancel the orders and close what it holds at market price; with Auto range a new grid starts on a new range "
                                                             "after the wait below. Keep = leave the orders and the position as they are"),
    "grid_trend_pause": ("Pause in a trend", "bool", "on = no new buy (or short) orders while the price breaks out of its Bollinger Bands on the 15-minute chart, "
                                                     "which is how a strong move usually starts. Orders that take profit stay on the exchange. It starts again when the price "
                                                     "settles back inside the bands"),
    "flip_on": ("Reverse when the signals turn", "bool", "on = when the signals turn the other way and the open trade is in profit, the bot closes it "
                                                         "at market price and opens the other side with the first order's amount"),
    "flip_min_usdt": ("Min. profit to reverse (USDT)", "num", "The trade's profit after fees must be above this. Fees counted: what was paid to open it and the taker fee to close it"),
    "fixed_pct": ("Set TP and DCA as a fixed %", "bool", "on = the TP and the DCA step are a fixed % of the price, the same on every coin and every day. "
                                                       "off = they are set in units (the pair's usual 15-minute move), so they are wider on a volatile coin and narrower on a calm one"),
    "tp_pct": ("TP %", "pct", "How far the price must move in your favor from the avg. entry price to close with profit. 0.75 = 0.75%. "
                              "Each DCA fill lowers (long) or raises (short) the avg. entry price, and the TP moves with it"),
    "dca_pct": ("DCA step %", "pct", "How far the price must move against you before each DCA order fills, counted from the first entry price. "
                                     "1 = DCA orders 1%, 2%, 3%, 4% away from it"),
    "vol_target": ("Take profit (TP)", "num", "How far the price must move in your favor to close with profit, counted in the pair's usual 15-minute moves. "
                                             "4 = four such moves. The strategy's card shows it as a %"),
    "tp_auto": ("TP follows the day's volatility", "bool", "on = a smaller TP on a slow day, so trades close sooner, and the full TP above on a volatile day"),
    "vol_target_min": ("TP on a slow day", "num", "Same unit as the TP. Used when the pair is moving half as much as it usually does, or less. The full TP is used at "
                                                  "one and a half times its usual, or more. In between, the TP slides between the two"),
    "vol_step": ("DCA step", "num", "How far the price must move against you before the next DCA order adds to the trade. Same unit as the TP"),
    "min_buy_pct": ("Buy-pressure filter", "pct", "0 = off. 52 = open a long only while buyers make up at least 52% of the market-order volume on spot exchanges "
                                                 "(for a short: sellers). Needs the market feed"),
    "flow_window": ("Buy pressure measured over", "choice", ""),
    "long_only": ("Long only", "bool", "on = it only opens longs. Off = it may also open shorts"),
    "size_mode": ("Leverage mode", "choice", ""),
    "leverage": ("Position size", "num", "As a multiple of your account's equity. 1.5 = a position worth 1.5 times your account. When the bot picks the leverage, this is the largest trade it may open"),
    "exchange_leverage": ("Leverage", "int", "Isolated margin, 1 to 20. Higher = less margin tied up and a liq. price closer to your entry. When the bot picks the leverage, this is the highest it may use"),
    "risk_pct": ("Margin per trade", "pct", "Share of your account put up as margin for one trade. It is what you lose if that trade is liquidated. Used when the bot picks the leverage"),
    "room_mult": ("Distance to liq. price", "num", "How far away the liq. price is kept, in the pair's usual 15-minute moves. Bigger = lower leverage. "
                                                  "Used when the bot picks the leverage. AI strategies choose it themselves"),
    "outage_stop_pct": ("Stop loss (SL)", "pct", "A stop-loss order kept on the exchange this far from your entry price, so it works even if the bot is offline. 0 = none. "
                                                "Used when you set the leverage yourself"),
}
CANDLE_KINDS = strat.SIGNALS + ("confluence",)
SLAD = ("signal_ladder", "range_reversal")            # run by the signal ladder engine: one trade at a time, TP and DCA orders
LADDERS = ("ladder",) + SLAD + ("grid",)              # sized as money for a whole trade (or grid) x leverage, not as x the account
NO_RESET = {"name", "enabled", "trade", "leverage", "exchange_leverage", "outage_stop_pct", "refresh_seconds", "cooldown_minutes", "same_dir_wait", "flip_on", "flip_min_usdt", "tp_auto", "vol_target_min", "dca_one", "dca_candle", "range_filter", "max_loss_pct",
            "fixed_pct", "tp_pct", "dca_pct"}         # a trade already open keeps its TP and DCA orders; the next one uses the new numbers
DEFAULTS = {
    "mode": "paper",                     # paper | dry_run | live
    "poll_seconds": 30,
    "account": {"base_stake_usdt": 1500.0, "wallet_includes_upnl": False},
    "strategy": STRATEGY,                # used when no [[strategies]] list is given
    "strategies": [],
    "guard": {"goal_multiple": 1.5, "floor_on": True, "floor_arm_multiple": 1.2, "floor_trail_pct": 0.20, "floor_cooldown_hours": 24,
              "max_account_leverage": 2.0, "max_position_leverage": 2.0, "foreign_positions": "cap"},
    "bank": {"destination": "spot", "coin": "USDC", "network": "SOL", "address": "", "min_withdraw": 20.0, "min_bank_usdt": 10.0},
    "lock_hours": 0,
    "dashboard": {"host": "127.0.0.1", "port": 8787, "key": "", "password": "", "session_hours": 168},
    "alerts": {"ntfy_topic": "", "heartbeat_url": "", "app_url": "", "daily_report": "21:00"},
    "fees": {"taker": 0.0005, "maker": 0.0002, "slippage": 0.0002, "funding_per_day": 0.0003},   # used by paper mode and the scoreboard
}
KINDS = tuple(KIND_INFO)
GRID_MODES, GRID_EXITS = ("neutral", "long", "short"), ("pause", "close", "keep")
TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h", "1d")


def _pair(sym):
    """BTC/USDT:USDT -> BTCUSDT, the way exchanges write a pair."""
    return str(sym or "").split(":")[0].replace("/", "")


# how a trade ended and why the account was closed out, in the words the app and the alerts use
HOW_WORDS = {"max loss": "max loss per trade", "grid": "grid stopped", "reversed": "signals turned, reversing", "target": "TP", "sale": "TP", "stop": "SL", "liquidated": "liquidation", "time limit": "max holding time", "closed by hand": "manual close",
             "closed outside the bot": "closed on the exchange", "closed outside the ladder": "closed on the exchange", "closed at the goal": "account TP",
             "closed at the floor": "trailing stop", "closed at the cash-out": "take profit now"}
WHY_WORDS = {"goal": "account TP", "floor": "trailing stop", "manual": "manual"}


def meta():
    """Form description for the control app."""
    fields = {}
    for k, (label, typ, hint) in FIELD_INFO.items():
        fields[k] = {"label": label, "type": typ, "hint": hint, "default": STRATEGY[k]}
    fields["timeframe"]["choices"] = list(TIMEFRAMES)
    fields["size_mode"]["choices"] = list(SIZE_MODES)
    fields["flow_window"]["choices"] = list(mkt.WINDOWS)
    fields["ai_model"]["choices"] = list(aimod.MODELS)
    fields["grid_mode"].update(choices=list(GRID_MODES), labels={"neutral": "Neutral (both ways)", "long": "Long (buy low, sell higher)", "short": "Short (sell high, buy back lower)"})
    fields["grid_spacing"].update(choices=["geometric", "arithmetic"], labels={"geometric": "Geometric (same % gap)", "arithmetic": "Arithmetic (same price gap)"})
    fields["grid_exit"].update(choices=list(GRID_EXITS), labels={"pause": "Pause until it comes back", "close": "Close and start a new range", "keep": "Keep everything as it is"})
    return {"kinds": KIND_INFO, "common": COMMON_FIELDS, "fields": fields}
TOP_N, TOP_EVERY = 10, 600      # the top-volume list: how many coins, and how often it is refreshed (seconds)
SETTLE = 2.0                    # seconds after a candle closes before it is read: WEEX needs a moment to list it
ORDERS_EVERY = 15               # seconds between reads of the open orders shown in the app
TOL = 1.05            # caps act only once a limit is exceeded by 5%
MIN_ORDER_USDT = 10.0
# direction in which a change makes the money rules looser (+1 = raising it loosens, -1 = lowering it loosens)
LOOSER = {"goal_multiple": 1, "floor_on": -1, "floor_arm_multiple": 1, "floor_trail_pct": 1, "floor_cooldown_hours": -1,
          "max_account_leverage": 1, "max_position_leverage": 1, "base_stake_usdt": 1, "lock_hours": -1}
FOREIGN_RANK = {"cap": 0, "alert": 1, "ignore": 2}
VOL_SLOW, VOL_BUSY = 0.5, 1.5                            # a pair moving this many times its usual: a slow day, a volatile day
# the settings as the app names them, for the line that says what a change did
SET_WORDS = {"base_stake_usdt": "Starting balance", "wallet_includes_upnl": "Wallet balance includes unrealized PNL", "goal_multiple": "Account TP",
             "floor_on": "Account trailing stop", "floor_arm_multiple": "Trailing stop starts at", "floor_trail_pct": "Trailing stop closes after a fall of",
             "floor_cooldown_hours": "Wait after the trailing stop", "max_account_leverage": "Max size of all positions",
             "max_position_leverage": "Max size of one pair", "foreign_positions": "A manual position over the limits",
             "lock_hours": "Wait before a riskier change", "destination": "Send profit to", "coin": "Coin", "network": "Network",
             "address": "Withdrawal address", "min_withdraw": "Smallest withdrawal", "min_bank_usdt": "Smallest profit to take out"}
FOREIGN_WORDS = {"cap": "reduce it to the limit", "alert": "only alert me", "ignore": "leave it alone"}


def _set_word(v, k=""):
    """A setting's value the way the app's form shows it."""
    if isinstance(v, bool):
        return "On" if v else "Off"
    if k in ("goal_multiple", "floor_arm_multiple"):
        return f"{(v - 1) * 100:+.6g}%"
    if k == "floor_trail_pct":
        return f"{100 * v:.6g}%"
    if k in ("max_account_leverage", "max_position_leverage"):
        return f"{v:g}x account"
    if k in ("floor_cooldown_hours", "lock_hours"):
        return f"{v:g} h"
    if k == "foreign_positions":
        return FOREIGN_WORDS.get(v, str(v))
    return f"{v:g}" if isinstance(v, float) else str(v)


def _field_word(kind, k, v):
    """One changed strategy setting as the app's form names it: 'Max leverage: 5', 'Margin budget per trade: 5%'."""
    info, hint = FIELD_INFO.get(k), (KIND_INFO.get(kind, {}).get("hints") or {}).get(k)
    label = hint[0] if hint else info[0] if info else {"enabled": "Strategy", "trade": "Auto-trading"}.get(k, k)
    if isinstance(v, bool):
        val = "On" if v else "Off"
    elif info and info[1] == "pct" and isinstance(v, (int, float)):
        val = f"{100 * v:.6g}%"
    else:
        val = f"{v:g}" if isinstance(v, float) else str(v)
    return f"{label}: {val}"


def merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path):
    with open(path, "rb") as f:
        return validate(merge(DEFAULTS, tomllib.load(f)))


def initial_settings(cfg):
    out = []
    for i, s in enumerate(cfg.get("strategies") or [cfg["strategy"]]):
        d = merge(STRATEGY, s)
        d["id"] = d.get("id") or f"s{i + 1}"
        out.append(d)
    return {"account": dict(cfg["account"]), "guard": dict(cfg["guard"]), "bank": dict(cfg["bank"]), "strategies": out,
            "lock_hours": float(cfg.get("lock_hours", 0)), "paused": False, "off": False, "advisor": False}


def validate_settings(S):
    g, b, problems = S["guard"], S["bank"], []
    if S["account"]["base_stake_usdt"] <= 0:
        problems.append("starting balance must be positive")
    if g["goal_multiple"] <= 1:
        problems.append("the account TP must be a profit above 0%")
    if g["floor_on"] and not 0 < g["floor_trail_pct"] < 1:
        problems.append("the fall that sets off the trailing stop must be between 0% and 100%")
    if g["floor_on"] and not 1 < g["floor_arm_multiple"] < g["goal_multiple"]:
        problems.append("the trailing stop must start at a profit above 0% and below the account TP")
    if g["floor_cooldown_hours"] < 0 or S["lock_hours"] < 0:
        problems.append("hours cannot be negative")
    if not 0 < min(g["max_account_leverage"], g["max_position_leverage"]) <= max(g["max_account_leverage"], g["max_position_leverage"]) <= MAX_LEVERAGE:
        problems.append(f"position size limits must be above 0 and at most {MAX_LEVERAGE}x the account")
    if g["foreign_positions"] not in FOREIGN_RANK:
        problems.append("manual positions setting must be cap, alert or ignore")
    if b["destination"] not in ("spot", "external"):
        problems.append("transfer destination must be spot or external")
    if b["destination"] == "external" and not str(b["address"]).strip():
        problems.append("an external destination needs a withdrawal address")
    live = [s for s in S["strategies"] if s["enabled"] and s["trade"]]
    for s in S["strategies"]:
        n = s.get("name") or s["id"]
        if not str(s.get("name", "")).strip() or len(s["name"]) > 40:
            problems.append("a strategy needs a name of up to 40 characters")
        if s["kind"] not in KINDS:
            problems.append(f"{n}: unknown strategy type")
            continue
        uses = set(KIND_INFO[s["kind"]]["fields"])
        picked = strat.parse_signals(s["signals"]) if s["kind"] == "confluence" else [s["kind"]]
        if "timeframe" in uses and s["timeframe"] not in TIMEFRAMES:
            problems.append(f"{n}: timeframe must be one of {', '.join(TIMEFRAMES)}")
        if s["kind"] == "confluence":
            if len(picked) < 2 or len(set(picked)) != len(picked) or any(k not in strat.SIGNALS for k in picked):
                problems.append(f"{n}: list two or more different signals from: {', '.join(strat.SIGNALS)}")
                picked = []
            elif not 1 <= s["agree"] <= len(picked):
                problems.append(f"{n}: 'signals that must agree' must be between 1 and {len(picked)}")
        if "ema_trend" in picked and not 1 <= s["fast"] < s["slow"] <= 250:
            problems.append(f"{n}: fast EMA must be shorter than slow EMA (max 250)")
        if "breakout" in picked and not 1 <= s["breakout_exit"] < s["breakout_entry"] <= 250:
            problems.append(f"{n}: exit window must be shorter than entry window (max 250)")
        if "macd" in picked and not (1 <= s["macd_fast"] < s["macd_slow"] <= 200 and 1 <= s["macd_signal"] <= 50):
            problems.append(f"{n}: MACD fast must be shorter than slow (max 200), signal 1-50")
        if "rsi" in picked and not (2 <= s["rsi_period"] <= 60 and 0 < s["rsi_low"] < s["rsi_exit"] < 100):
            problems.append(f"{n}: RSI period 2-60, and the entry level must be below the exit level")
        if "bollinger" in picked and not (5 <= s["bb_period"] <= 200 and 0 < s["bb_width"] <= 5):
            problems.append(f"{n}: BOLL period 5-200, width up to 5")
        if s["kind"] == "ladder":
            if not (0.002 <= s["ladder_tp"] <= 0.2 and 0.002 <= s["ladder_step"] <= 0.2):
                problems.append(f"{n}: TP and DCA step must each be between 0.2% and 20%")
            if not (0 <= s["ladder_adds"] <= 8 and 1 <= s["ladder_mult"] <= 3 and 1 <= s["ladder_hours"] <= 720):
                problems.append(f"{n}: 0 to 8 DCA orders, size multiplier 1x to 3x, max holding time 1 to 720 hours")
            if s["risk_pct"] * s["exchange_leverage"] > g["max_position_leverage"] + 1e-9:
                problems.append(f"{n}: the whole trade would be {s['risk_pct'] * s['exchange_leverage']:.2f}x equity, above the max position size per pair")
        if s["kind"] in SLAD:
            if not 0 <= s["same_dir_wait"] <= 10080:
                problems.append(f"{n}: the cooldown for the same side is 0 to 10080 minutes")
            if s["flip_min_usdt"] < 0:
                problems.append(f"{n}: the min. profit to reverse cannot be below 0")
            if s["fixed_pct"] and not (0.001 <= s["tp_pct"] <= 0.2 and 0.001 <= s["dca_pct"] <= 0.2):
                problems.append(f"{n}: the TP % and the DCA step % are 0.1% to 20%")
            if s["tp_auto"] and not 0.25 <= s["vol_target_min"] <= s["vol_target"]:
                problems.append(f"{n}: the TP on a slow day is 0.25 units or more, and not above the TP itself")
            if not (3 <= s["fast_agree"] <= 7 and 0.5 <= s["vol_target"] <= 40 and 0.5 <= s["vol_step"] <= 40):
                problems.append(f"{n}: 3 to 7 signals must agree; TP and DCA step 0.5 to 40 units")
            if not (0 <= s["ladder_adds"] <= 8 and 1 <= s["ladder_mult"] <= 3 and 1 <= s["ladder_hours"] <= 720 and s["cooldown_minutes"] >= 1):
                problems.append(f"{n}: 0 to 8 DCA orders, size multiplier 1x to 3x, max holding time 1 to 720 hours, cooldown at least 1 minute")
            if s["risk_pct"] * s["exchange_leverage"] > g["max_position_leverage"] + 1e-9:
                problems.append(f"{n}: the whole trade would be {s['risk_pct'] * s['exchange_leverage']:.2f}x equity, above the max position size per pair")
        if s["kind"] in SLAD and not (0 <= s["range_filter"] <= 0.45 and 0 <= s["max_loss_pct"] <= 1):
            problems.append(f"{n}: the range filter is 0% to 45%, the max loss per trade 0% to 100%")
        if s["kind"] == "range_reversal" and not (0.02 <= s["rr_zone"] <= 0.45 and 5 <= s["rr_rsi"] <= 45):
            problems.append(f"{n}: the buy and sell zone is 2% to 45%, the RSI level 5 to 45")
        if s["kind"] == "grid":
            if s["grid_mode"] not in GRID_MODES or s["grid_spacing"] not in ("geometric", "arithmetic") or s["grid_exit"] not in GRID_EXITS:
                problems.append(f"{n}: direction, spacing or what to do outside the range is not one of the choices")
            if not 2 <= int(s["grid_count"]) <= 100:
                problems.append(f"{n}: 2 to 100 grids")
            if s["grid_auto"] and not 6 <= s["grid_hours"] <= 168:
                problems.append(f"{n}: the auto range is taken from the last 6 to 168 hours")
            if not s["grid_auto"] and not 0 < s["grid_low"] < s["grid_high"]:
                problems.append(f"{n}: set a lowest price above 0 and a highest price above it (or turn on Auto range)")
            if s["cooldown_minutes"] < 0:
                problems.append(f"{n}: the wait before a new range cannot be negative")
            if s["risk_pct"] * s["exchange_leverage"] > g["max_position_leverage"] + 1e-9:
                problems.append(f"{n}: the whole grid would be {s['risk_pct'] * s['exchange_leverage']:.2f}x equity, above the max position size per pair")
        if s["kind"] in ("drop_reversal", "ladder"):
            if not 0.002 <= s["drop_pct"] < 0.9:
                problems.append(f"{n}: drop size must be between 0.2% and 90%")
            if not 1 <= s["drop_minutes"] <= 720:
                problems.append(f"{n}: the drop is measured over 1 to 720 minutes")
            if s["kind"] == "ladder":                         # a ladder has no fixed hold: it ends at its sale price or time limit
                if s["cooldown_minutes"] < 1:
                    problems.append(f"{n}: cooldown at least 1 minute")
            elif s["hold_minutes"] < 1 or s["cooldown_minutes"] < s["hold_minutes"]:
                problems.append(f"{n}: the cooldown cannot be shorter than the holding time")
        if s["kind"] == "ai":
            if s["ai_model"] not in aimod.MODELS:
                problems.append(f"{n}: model must be one of {', '.join(aimod.MODELS)}")
            if not 15 <= s["ai_minutes"] <= 1440:
                problems.append(f"{n}: ask every 15 to 1440 minutes")
            if not 0 <= s["ai_min_confidence"] <= 1:
                problems.append(f"{n}: min. confidence must be between 0% and 100%")
        if not 0 <= s["min_volume_ratio"] <= 20:
            problems.append(f"{n}: volume filter must be between 0 and 20")
        if s["min_buy_pct"] != 0 and not 0.3 <= s["min_buy_pct"] <= 0.9:
            problems.append(f"{n}: buy-pressure filter must be 0 (off) or between 30% and 90%")
        if s["flow_window"] not in mkt.WINDOWS:
            problems.append(f"{n}: buy pressure is measured over one of {', '.join(mkt.WINDOWS)}")
        if s["refresh_seconds"] < 0:
            problems.append(f"{n}: refresh cannot be negative")
        if s["leverage"] <= 0:
            problems.append(f"{n}: position size must be positive")
        if s["kind"] not in LADDERS and s["leverage"] > g["max_position_leverage"]:
            problems.append(f"{n}: position size {s['leverage']}x is above the max position size per pair")
        if s["size_mode"] not in SIZE_MODES:
            problems.append(f"{n}: leverage mode must be fixed or auto")
        if not 1 <= s["exchange_leverage"] <= MAX_LEVERAGE:
            problems.append(f"{n}: leverage must be between 1 and {MAX_LEVERAGE}")
        elif s["size_mode"] == "fixed" and s["kind"] not in LADDERS and s["exchange_leverage"] <= s["leverage"]:
            problems.append(f"{n}: leverage must be above the position size (the margin has to fit in the account)")
        if not 0.001 <= s["risk_pct"] <= 1:
            problems.append(f"{n}: margin per trade must be between 0.1% and 100% of equity")
        if not 1 <= s["room_mult"] <= 500:
            problems.append(f"{n}: distance to liq. price must be between 1 and 500")
        if not 0 <= s["outage_stop_pct"] < 1:
            problems.append(f"{n}: SL must be between 0% and 100%")
        if "/" not in s["symbol"]:
            problems.append(f"{n}: pair should look like BTC/USDT:USDT")
    if len({s["symbol"] for s in live}) != len(live):
        problems.append("two auto-trading strategies cannot use the same pair (set one of them to signals only)")
    if len(S["strategies"]) > 30:
        problems.append("30 strategies at most")
    if len({s["id"] for s in S["strategies"]}) != len(S["strategies"]):
        problems.append("strategy ids must be unique")
    if problems:
        raise ValueError("settings problems:\n  - " + "\n  - ".join(problems))
    return S


def validate(c):
    if c["mode"] not in ("paper", "dry_run", "live"):
        raise ValueError("settings problems:\n  - mode must be paper, dry_run or live")
    odd = [k for k in c if k not in DEFAULTS]
    odd += [f"{sec}.{k}" for sec, d in DEFAULTS.items() if isinstance(d, dict) and sec != "strategy" for k in c[sec] if k not in d]
    odd += [f"strategy.{k}" for s in [c["strategy"]] + list(c["strategies"]) for k in s if k not in STRATEGY]
    if odd:
        raise ValueError("settings problems:\n  - unknown setting(s): " + ", ".join(sorted(set(odd))) + " (check spelling and which [section] they sit under)")
    if not all(0 <= float(v) < 0.01 for v in c["fees"].values()):
        raise ValueError("settings problems:\n  - fees are fractions: 0.05% is written 0.0005")
    validate_settings(initial_settings(c))
    return c


def floor2(x):
    return math.floor(x * 100 + 1e-9) / 100.0


def mask(addr):
    return addr if len(addr) <= 10 else f"{addr[:4]}...{addr[-4:]}"


def live_view(status, feed):
    """The status the app gets, with the prices as they are this moment instead of at the bot's last check: last price, and the
    size, unrealized PNL and equity that go with it ("mark" holds the last price: the bot values a position at the last price).
    For the screen only: nothing the bot decides reads this. Returns the changed fields."""
    if not feed or feed.age() > feed.FRESH or "positions" not in status:
        return {}
    out, d_upnl, total = [], 0.0, 0.0
    for p in status["positions"]:
        at = feed.price(p["symbol"])
        if not at or not p["mark"]:
            out.append(dict(p))
            total += p["notional"]
            continue
        qty, d = p["notional"] / p["mark"], 1 if p["side"] == "long" else -1
        upnl = d * qty * (at - p["entry"]) if p["entry"] else p["upnl"]
        d_upnl += upnl - p["upnl"]
        total += qty * at
        out.append({**p, "mark": at, "notional": qty * at, "upnl": upnl})
    equity = status["equity"] + d_upnl
    for p in out:
        p["x_equity"] = p["notional"] / equity if equity > 0 else None
    prices = {s: feed.price(s) or v for s, v in status["prices"].items()}
    top = []
    for r in status.get("top") or []:
        last, was = feed.price(r["symbol"]), r.get("last")
        chg = r.get("change")
        if last and was and chg is not None and chg > -1:
            chg = last / (was / (1 + chg)) - 1                    # the 24-hour change moves with the price
        top.append({**r, "last": last or was, "change": chg})
    return {"positions": out, "upnl": status["upnl"] + d_upnl, "equity": equity, "account_leverage": total / equity if equity > 0 else None,
            "prices": prices, "top": top, "price_age": round(feed.age(), 1)}


class Bot:
    def __init__(self, cfg, ex, state_path=None, notify=None, clock=time.time, ask=None, ai_async=False, market=None):
        """`ask` is the Claude API caller from ai.make_ask(); None means AI strategies stay flat.
        `ai_async` runs that call on a side thread so a slow answer never delays the guard or a command."""
        self.cfg, self.ex, self.path, self.notify, self.clock, self.ask = cfg, ex, state_path, notify, clock, ask
        self.ai_async, self._ai_jobs = ai_async, {}
        self.market = market                                  # market.Market or None: the cross-exchange picture
        self.dry = cfg["mode"] == "dry_run"
        self.exn = getattr(ex, "NAME", "WEEX")              # the exchange's name, for messages
        self.can_bank = getattr(ex, "CAN_BANK", True)         # False: the bot cannot move money out of the futures wallet there
        f = cfg["fees"]
        self.cost_side, self.fund_day = f["taker"] + f["slippage"], f["funding_per_day"]     # scoreboard costs
        self.control = bool(cfg["dashboard"].get("password"))
        self.st = self._load()
        self.status, self._q = {}, queue.Queue()
        self.poke, self.nudge = threading.Event(), False      # wakes the program's loop: a command came in, or (nudge) a position changed on the exchange
        self.on_signal = None                                 # set by the program: each signal goes to the scorecard (tb/score.py)
        self._slow = {}                                       # the 15-minute and hourly signals, kept until one of their candles closes
        self.top, self._top_at, self._top_try = [], 0.0, -1e18    # top coins by 24-hour volume on this exchange
        self.orders, self._orders_at, self._orders_err, self._orders_for = [], None, None, ()    # orders resting on the exchange, for the app
        self._orders_stale = False
        self._plan_cache = {}                                 # the DCA + TP plan last shown for each manual position
        self._vd = {}                                         # how lively each pair is today next to its usual, kept for a few minutes

    # ------------------------------------------------------------ state
    def _load(self):
        if self.path and os.path.exists(self.path):
            with open(self.path) as f:
                st = json.load(f)
        else:
            st = {}
        S = st.get("settings") or initial_settings(self.cfg)
        S["strategies"] = [merge(STRATEGY, s) for s in S["strategies"]]      # fields added by a newer version get defaults
        for sec in ("account", "guard", "bank"):
            S[sec] = merge(DEFAULTS[sec], S.get(sec) or {})
        base = S["account"]["base_stake_usdt"]
        if "trades" not in st:                                    # first run of v2.9: the ladders the scoreboards still list become trade records
            old = []
            for x in S["strategies"]:
                for q in ((st.get("strat") or {}).get(x["id"], {}).get("lstat") or {}).get("recent", []):
                    old.append({"id": f"{int(q['t1'] * 1000)}{x['id']}", "t0": q["t0"], "t1": q["t1"], "symbol": x["symbol"], "rule": x["name"], "dir": q.get("dir", 1),
                                "live": bool(q.get("live")), "how": q["how"], "usdt": q["usdt"], "result": q["result"], "budget": None, "L": q.get("L"),
                                "entries": q["rungs"], "fills": [], "first": q.get("first"), "avg": q.get("avg"), "out": q.get("out"), "fees": None, "old": True})
            st["trades"] = sorted(old, key=lambda q: q["t1"])
        for k, v in {"settings": S, "hwm": base, "banked": [], "banked_total_usdt": 0.0, "cooldown_until": 0.0, "bank_job": None,
                     "events": [], "latch": {}, "pending": {}, "strat": {}, "changes": [], "started": self.clock(),
                     "paper": None, "secret": secrets.token_hex(32), "hand": {}, "hand_wait": {}, "watch": {}, "exits": {}, "mlad": {}, "palerts": []}.items():
            st.setdefault(k, v)
        return st

    @property
    def S(self):
        return self.st["settings"]

    def save(self):
        if not self.path:
            return
        if hasattr(self.ex, "s"):
            self.st["paper"] = self.ex.s
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.st, f, indent=1)
        os.replace(tmp, self.path)

    def log(self, kind, msg, alert=False, actions=None):
        """Files a line in the log; with alert, also sends it to the phone. `actions`: buttons on the phone alert, as
        (label, what the app opens) pairs, shown when the app's address is set in Settings."""
        self.st["events"].append({"t": self.clock(), "kind": kind, "msg": msg})
        del self.st["events"][:-300]
        if alert and self.notify:
            try:
                if actions:
                    try:
                        self.notify(kind, msg, actions)
                        return
                    except TypeError:                         # a sender that takes no buttons
                        pass
                self.notify(kind, msg)
            except Exception:
                pass

    # ------------------------------------------------------------ price alerts: "tell me when"
    def _c_palert_add(self, a):
        """args: {"kind": "price", "symbol", "value"} or {"kind": "pnl", "symbol" ("" = all positions), "side", "value"}. Sent once, then gone."""
        kind, sym = a.get("kind"), str(a.get("symbol") or "")
        try:
            v = float(a.get("value"))
        except (TypeError, ValueError):
            raise ValueError("type a number")
        if not math.isfinite(v) or kind not in ("price", "pnl"):
            raise ValueError("type a number")
        al = self.st.setdefault("palerts", [])
        if len(al) >= 30:
            raise ValueError("there are 30 alerts already: remove one first")
        row = {"id": secrets.token_hex(4), "kind": kind, "symbol": sym, "value": v, "t": self.clock()}
        if kind == "price":
            if v <= 0:
                raise ValueError("the price must be above 0")
            if not self.ex.has_symbol(sym):
                raise ValueError(f"{self.exn} has no {_pair(sym) or 'such'} futures pair")
            at = self.ex.last_price(sym)
            if v == at:
                raise ValueError(f"{_pair(sym)} is at {at:,.6g} right now")
            row["up"] = v > at
            what = f"{_pair(sym)} {'rises to' if row['up'] else 'falls to'} {v:,.6g} (now {at:,.6g})"
        else:
            row["side"] = str(a.get("side") or "")
            at = self._palert_pnl(row, self.ex.snapshot())
            if at is None:
                raise ValueError("no position is open there" if sym else "no position is open")
            row["up"] = v > at
            what = f"{self._palert_name(row)} {'rises to' if row['up'] else 'falls to'} {v:+,.2f} USDT (now {at:+,.2f})"
        if any(x["kind"] == kind and x["symbol"] == sym and x["value"] == v and x.get("side") == row.get("side") for x in al):
            raise ValueError("that alert is set already")
        al.append(row)
        return f"You will get a message when {what}" + ("" if self.notify else ". Phone alerts are off: set them up in Settings, or it only shows in the log")

    def _c_palert_del(self, a):
        al = self.st.setdefault("palerts", [])
        row = next((x for x in al if x["id"] == a.get("id")), None)
        if not row:
            raise ValueError("that alert is gone already")
        al.remove(row)
        return "alert removed"

    @staticmethod
    def _palert_name(a):
        return f"the PNL of your {_pair(a['symbol'])} {a['side']}" if a["symbol"] else "the PNL of all your positions"

    @staticmethod
    def _palert_pnl(a, snap):
        mine = [p for p in snap.positions if not a["symbol"] or (p.symbol == a["symbol"] and p.side == a["side"])]
        return sum(p.upnl for p in mine) if mine else None

    def _palert_check(self, snap, now):
        """Sends the alerts whose price or PNL was reached since the last check, each once. It reads; it places nothing."""
        al, was, self._pa_at = self.st.get("palerts") or [], getattr(self, "_pa_at", now), now
        for a in list(al):
            if a["kind"] == "price":
                sym = a["symbol"]
                try:
                    at = self.ex.last_price(sym)
                except Exception:
                    continue
                f = getattr(self.ex, "price_since", None)         # the lowest and highest live price between two checks
                lo, hi = (f(sym, max(was, a["t"])) if f else None) or (at, at)
                lo, hi = min(lo, at), max(hi, at)
                if (hi if a["up"] else -lo) < (a["value"] if a["up"] else -a["value"]):
                    continue
                al.remove(a)
                self.log("alert", f"{_pair(sym)} {'rose to' if a['up'] else 'fell to'} {a['value']:,.6g}. Price now: {at:,.6g}.", alert=True,
                         actions=[("Open long", f"order={sym}&side=long"), ("Open short", f"order={sym}&side=short"), ("Open the app", "")])
            else:
                at = self._palert_pnl(a, snap)
                if at is None:                                    # the position is closed: nothing left to measure
                    a["gone"] = a.get("gone") or now
                    if now - a["gone"] > 120:
                        al.remove(a)
                        self.log("alert", f"The alert on {self._palert_name(a)} was removed: the position is closed.")
                    continue
                a.pop("gone", None)
                if at >= a["value"] if a["up"] else at <= a["value"]:
                    al.remove(a)
                    self.log("alert", f"{self._palert_name(a)[0].upper() + self._palert_name(a)[1:]} {'rose' if a['up'] else 'fell'} to {at:+,.2f} USDT (your alert: {a['value']:+,.2f}).",
                             alert=True, actions=[("Open the app", "")])

    def _daily(self, snap, now):
        """The daily P&L report, sent to the phone once a day at the time set in Settings (alerts.daily_report, "HH:MM" on
        this computer's clock; empty = off)."""
        at = str((self.cfg.get("alerts") or {}).get("daily_report") or "")
        if not re.fullmatch(r"\d{1,2}:\d{2}", at):
            return
        lt = time.localtime(now)
        h, m = (int(x) for x in at.split(":"))
        day = time.strftime("%Y-%m-%d", lt)
        if (lt.tm_hour, lt.tm_min) < (h, m) or self.st.get("report_day") == day:
            return
        first = self.st.get("report_day") is None
        self.st["report_day"] = day
        if first and lt.tm_hour * 60 + lt.tm_min - (h * 60 + m) > 30:          # first start well after the time: count from now
            self.st["report_eq"], self.st["report_t"] = snap.equity, now
            return
        self.log("report", self.daily_report(snap, now), alert=True)
        self.st["report_eq"], self.st["report_t"] = snap.equity, now

    def daily_report(self, snap, now):
        """The day in a few lines: balance and its change since the last report, closed trades and their result after fees
        per strategy, open positions, running grids, Advisor signals."""
        since = self.st.get("report_t") or now - 86400
        prev = self.st.get("report_eq")
        done = [t for t in self.st.get("trades", []) if t.get("live") and t.get("t1", 0) > since]
        won = sum(1 for t in done if t["usdt"] > 0)
        total = sum(t["usdt"] for t in done)
        lines = [f"Daily report, {time.strftime('%a %b %d', time.localtime(now))}",
                 f"Balance {snap.equity:,.2f} USDT" + (f" ({snap.equity - prev:+,.2f} since the last report)" if prev else ""),
                 f"Closed: {len(done)} trade(s), {won} won, {total:+,.2f} USDT after fees" if done else "Closed: no trades"]
        by = {}
        for t in done:
            k = t.get("rule") or "Manual"
            n, u = by.get(k, (0, 0.0))
            by[k] = (n + 1, u + t["usdt"])
        lines += [f"- {k}: {n}, {u:+,.2f}" for k, (n, u) in sorted(by.items(), key=lambda kv: kv[1][1], reverse=True)]
        if snap.positions:
            lines.append(f"Open: {len(snap.positions)} position(s), unrealized {sum(p.upnl for p in snap.positions):+,.2f} USDT")
        for s in self.S["strategies"]:
            gr = (self.st["strat"].get(s["id"]) or {}).get("grid")
            if s["kind"] == "grid" and gr and gr.get("live") and gr.get("status") != "stopped":
                hc = self._grid_card(gr, self.ex.last_price(s["symbol"]))
                up = sum(h["upnl"] for h in hc["held"])
                lines.append(f"Grid {_pair(s['symbol'])}: {gr['rounds']} round trips, {gr['profit'] - gr['fees']:+,.2f} USDT since it started"
                             + (f", open steps {up:+,.2f}" if hc["held"] else "") + ("" if gr["status"] == "running" else " (paused)"))
        n = sum(1 for t in self.st.get("sig_times", []) if t > since)
        if n or self.S.get("advisor"):
            lines.append(f"Advisor signals: {n}")
        return "\n".join(lines)

    def _once(self, key, seconds):
        """True at most once per `seconds` for a given key (stops dry-run and alert messages repeating)."""
        now = self.clock()
        if now - self.st["latch"].get(key, -1e18) < seconds:
            return False
        self.st["latch"][key] = now
        return True

    # ------------------------------------------------------------ main loop body
    def step(self):
        """One check. How long it took, and where the time went, is kept in self.took (Settings > Program, and the review page)."""
        t0, self._laps = time.perf_counter(), []
        try:
            return self._check()
        finally:
            self._lap("rest")
            total, parts = time.perf_counter() - t0, {}
            for k, v in self._laps:
                parts[k] = round(parts.get(k, 0.0) + v, 3)
            self.took = {"s": round(total, 2), "parts": parts, "worst": round(max(total, (getattr(self, "took", None) or {}).get("worst", 0.0) * 0.98), 2)}

    def _lap(self, name):
        """Books the time since the last mark of this check under `name`."""
        laps, now = getattr(self, "_laps", None), time.perf_counter()
        if laps is not None:
            laps.append((name, now - getattr(self, "_lap_at", now)))
        self._lap_at = now

    def _check(self):
        self._lap_at = time.perf_counter()
        now, st = self.clock(), self.st
        self.yielded = False
        if self.S.get("off") or self.S.get("advisor"):            # turned off in the app: nothing is placed, moved, cancelled or closed.
            snap = self.ex.snapshot()                             # The account is only read, so the app still shows it and can turn the bot on
            self._lap("account")
            try:                                                  # Advisor: the same, and each signal ladder's signals are read and sent to your phone
                self._top_refresh(now)
            except Exception:
                pass
            if self.S.get("advisor") and not self.S.get("off"):
                for s in self.S["strategies"]:
                    if s["enabled"] and s["kind"] in SLAD:
                        try:
                            self._advise(s, now)
                        except Exception as e:
                            if self._once(f"advise:{s['id']}", 3600):
                                self.log("error", f"{s['name']}: could not read the signals for {_pair(s['symbol'])}: {type(e).__name__}: {str(e)[:160]}")
            self._lap("signals")
            self._orders_refresh(snap, now)
            self._lap("orders")
            self._palert_check(snap, now)
            self._daily(snap, now)
            self._publish(snap, now)
            self.save()
            return self.status
        self._apply_due(now)
        if self.market:
            self.market.set_coins([mkt.coin_of(s["symbol"]) for s in self.S["strategies"] if s["enabled"]])
        g, base = self.S["guard"], self.S["account"]["base_stake_usdt"]
        snap = self.ex.snapshot()
        self._lap("account")
        for sym in sorted(getattr(self.ex, "separated", None) or ()):
            if self._once(f"separated:{sym}", 6 * 3600):
                self.log("error", f"{self.exn} holds {_pair(sym)} as separated positions (isolated margin, separated mode): every fill is its own "
                                  f"position there, so the TP order and other close orders for the whole size are refused. In the {self.exn} app set "
                                  f"{_pair(sym)} to isolated margin, combined mode. The bot already asks for combined when it sets up a pair.", alert=True)
        self._palert_check(snap, now)
        self._daily(snap, now)
        try:
            self._hand_gone(snap, now)                          # before any strategy looks at the pair
        except ReadOnly:
            raise
        except Exception as e:
            if self._once("handerr", 900):
                self.log("error", f"tracking manual positions failed: {type(e).__name__}: {str(e)[:160]}")
        if st["bank_job"]:
            self._bank_step(snap, now)
        else:
            if st.get("hold") and not self.S["paused"]:           # resumed: the goal and floor measure from the bankroll as it is now
                st["hold"], st["hwm"] = None, snap.equity
            if st.pop("floor_fresh", None):                       # the trailing stop was just turned on: it measures from the equity as it is now
                st["hwm"] = snap.equity
            st["hwm"] = max(st["hwm"], snap.equity)
            goal = base * g["goal_multiple"]
            armed = g["floor_on"] and st["hwm"] >= base * g["floor_arm_multiple"]
            floor = st["hwm"] * (1 - g["floor_trail_pct"])
            if st.get("hold"):
                pass                                            # positions are closed and the bot is paused until Resume
            elif snap.equity >= goal:
                self._trigger("goal", snap, now, f"Account TP: equity {snap.equity:,.2f} reached {goal:,.2f}")
            elif armed and snap.equity <= floor:
                self._trigger("floor", snap, now, f"Trailing stop: equity {snap.equity:,.2f} fell to {floor:,.2f} (peak {st['hwm']:,.2f})")
            else:
                self._caps(snap, now)
                for s in self.S["strategies"]:
                    if not self._q.empty():                     # a command from the app is waiting: stop here, run it, and check again right after
                        self.yielded = True
                        break
                    try:
                        if not s["enabled"]:
                            self._idle(s, now)
                        elif self._strategy(s, snap, now, act=not self.S["paused"]):
                            snap = self.ex.snapshot()          # an order went out: refresh before the next strategy sizes
                            self._orders_stale = True          # and re-read the open orders shown in the app
                    except ReadOnly:                            # a write attempted in dry-run is a bug: never hide it
                        raise
                    except Exception as e:                      # one strategy failing must not stop the others or the guard
                        st["strat"].setdefault(s["id"], {})["err"] = {"t": now, "msg": f"{type(e).__name__}: {str(e)[:160]}"}     # shown in red on its card
                        if self._once(f"sterr:{s['id']}", 900):
                            self.log("error", f"{s['name']}: {type(e).__name__}: {str(e)[:200]}", alert=True)
                    if self.on_signal and s["enabled"] and s["kind"] in SLAD:
                        try:                                    # its signals go on the scorecard, traded or not
                            self._advise(s, now, send=False)
                        except Exception:
                            pass
                if not self.yielded:
                    snap = self._mlad_step(snap, now, not self.S["paused"])
                self._lap("strategies")
        if not self.yielded:
            try:
                self._hand_step(snap, now)
            except ReadOnly:
                raise
            except Exception as e:
                if self._once("handerr", 900):
                    self.log("error", f"tracking manual positions failed: {type(e).__name__}: {str(e)[:160]}")
            try:
                self._board(now)
            except Exception:
                pass
            self._lap("signals board")
            try:
                self._top_refresh(now)
            except Exception:
                pass
            self._orders_refresh(snap, now)
            self._lap("orders")
        self._publish(self.ex.snapshot() if st["bank_job"] else snap, now)
        self.save()
        return self.status

    # ------------------------------------------------------------ goal / floor / manual -> cash-out job
    def _dest(self):
        b = self.S["bank"]
        if not self.can_bank:
            return f"not transferred automatically on {self.exn}: the bot closes all positions, pauses and tells you"
        return f"{b['coin']} on {b['network']} to {mask(b['address'])}" if b["destination"] == "external" else f"{b['coin']} in the spot wallet"

    def _trigger(self, reason, snap, now, why):
        above = max(0.0, snap.equity - self.S["account"]["base_stake_usdt"])
        if self.dry:
            if reason == "manual" or self._once(f"dry:{reason}", 6 * 3600):
                then = f"transfer about {above:,.2f} USDT as {self._dest()}" if self.can_bank else f"pause, leaving about {above:,.2f} USDT above the starting balance for you to transfer"
                self.log(reason, f"[read-only] {why}. Would close {len(snap.positions)} position(s) and {then}.", alert=True)
            return
        self.st["bank_job"] = {"reason": reason, "stage": "flatten", "started": now, "amount": None, "last_try": 0.0, "errors": 0}
        if reason == "floor":
            self.st["cooldown_until"] = now + self.S["guard"]["floor_cooldown_hours"] * 3600
        then = f"transferring what is above the starting balance as {self._dest()}" if self.can_bank else "pausing so you can transfer what is above the starting balance"
        self.log(reason, f"{why}. Closing {len(snap.positions)} position(s), then {then}.", alert=True)
        self._bank_step(snap, now)

    def _bank_step(self, snap, now):
        job, b, st = self.st["bank_job"], self.S["bank"], self.st
        try:
            if job["stage"] == "flatten":
                if snap.positions:
                    if now - job["last_try"] >= 20:
                        job["last_try"] = now
                        self._flatten(snap.positions, "closed at the " + ("goal" if job["reason"] == "goal" else "floor" if job["reason"] == "floor" else "cash-out"))
                        snap = self.ex.snapshot()
                    if snap.positions:
                        return
                amount = floor2(min(snap.available, snap.wallet - self.S["account"]["base_stake_usdt"]))
                if amount < b["min_bank_usdt"]:
                    return self._bank_done(job, 0.0, "nothing above the base stake to bank")
                if not self.can_bank:
                    return self._bank_hold(job, amount, now)
                job["amount"], job["stage"] = amount, "transfer"
                self.save()
            if job["stage"] == "transfer":
                self.ex.transfer_to_spot(job["amount"])
                job["stage"] = "convert" if b["coin"] != "USDT" else "withdraw"
                self.log("bank", f"transferred {job['amount']:,.2f} USDT from futures to spot")
                self.save()
            if job["stage"] == "convert":
                self.ex.convert(job["amount"], b["coin"])
                job["stage"], job["convert_at"] = "withdraw", now
                self.log("bank", f"converted {job['amount']:,.2f} USDT to {b['coin']}")
                self.save()
            if job["stage"] == "withdraw":
                if b["destination"] != "external":
                    return self._bank_done(job, job["amount"], f"held as {b['coin']} in the spot wallet")
                free = floor2(self.ex.spot_free(b["coin"]))
                if free <= 0 and now - job.get("convert_at", now) < 120:
                    return                                   # conversion still settling
                info = self.ex.network_info(b["coin"], b["network"]) or {}
                need = max(b["min_withdraw"], info.get("min") or 0.0)
                if free < need:
                    return self._bank_done(job, job["amount"], f"{free:,.2f} {b['coin']} is under the {need:,.2f} withdrawal minimum; left in the spot wallet")
                r = self.ex.withdraw(b["coin"], free, b["address"], b["network"]) or {}
                return self._bank_done(job, job["amount"], f"withdrew {free:,.2f} {b['coin']} on {b['network']} to {mask(b['address'])}",
                                       withdrawn=free, tx=str(r.get("id") or ""))
        except Exception as e:
            job["errors"] += 1
            if self._once(f"bankerr:{job['stage']}", 300):
                self.log("error", f"take profit stuck at '{job['stage']}': {e}. Will keep retrying.", alert=True)

    def _bank_done(self, job, amount, note, withdrawn=0.0, tx=""):
        st = self.st
        if amount > 0:
            st["banked"].append({"t": self.clock(), "reason": job["reason"], "usdt": amount, "coin": self.S["bank"]["coin"],
                                 "withdrawn": withdrawn, "tx": tx, "note": note})
            st["banked_total_usdt"] += amount
        after = self.ex.snapshot().equity
        st["hwm"] = after                       # the floor and goal now measure from the reset bankroll
        st["bank_job"] = None
        self.log("bank", f"take profit finished ({WHY_WORDS.get(job['reason'], job['reason'])}): {amount:,.2f} USDT taken out; {note}. Equity is now {after:,.2f}.", alert=True)

    def _bank_hold(self, job, amount, now):
        """Where the bot cannot move money: positions are closed, trading pauses, and the user is told what to move."""
        st = self.st
        after = self.ex.snapshot().equity
        st["hwm"], st["bank_job"] = after, None
        st["hold"] = {"t": now, "reason": job["reason"], "usdt": amount}
        self.S["paused"] = True
        self.log("bank", f"take profit ({WHY_WORDS.get(job['reason'], job['reason'])}): all positions are closed and {amount:,.2f} USDT is above the starting balance. "
                         f"This version cannot transfer funds on {self.exn}, so the bot is paused. Transfer it yourself in the {self.exn} app (or raise the "
                         f"starting balance in Settings), then press Resume.", alert=True)

    def _flatten(self, positions, why="closed by hand"):
        self._orders_stale = True
        self.ex.cancel_all_orders(sorted({p.symbol for p in positions}))
        for p in positions:
            self.ex.reduce_position(p, p.contracts)
            rec = self.st.get("hand", {}).pop(f"{p.symbol}|{p.side}", None)
            if rec:                                           # a position placed by hand: filed now, at the price it was closed at
                rec.update(avg=p.entry, qty=p.contracts * p.contract_size)
                self._hand_end(rec, self.clock(), why, p.mark)
        gone = {p.symbol: p for p in positions}
        for s in self._strats():                              # closed by the bot itself: not a stop-out
            ss = self.st["strat"].get(s["id"])
            if s["symbol"] in gone and ss is not None:
                ss["live"] = 0
                lad = ss.get("lad")
                if lad and lad.get("live") and "tpf" in lad:  # a signal ladder closed this way is filed now, at the price it was closed at
                    self._ladder_end(s, ss, lad, self.clock(), why, gone[s["symbol"]].mark, self.cost_side)
                gr = ss.get("grid")
                if gr and gr.get("live") and gr.get("status") != "stopped":     # a grid whose position was closed this way stops, filed now
                    held = [p for p in positions if p.symbol == s["symbol"] and p.side in gr.get("sides", ())]
                    self._grid_stop(s, ss, gr, self.clock(), why, closed=held, restart=False)

    # ------------------------------------------------------------ size caps
    def _caps(self, snap, now):
        g = self.S["guard"]
        mode = g["foreign_positions"]
        if mode == "ignore" or not snap.positions or snap.equity <= 0:
            return
        lim_acct, lim_pos = g["max_account_leverage"] * snap.equity, g["max_position_leverage"] * snap.equity
        total = sum(p.notional for p in snap.positions)
        big = max(snap.positions, key=lambda p: p.notional)
        excess = 0.0
        if total > lim_acct * TOL:
            excess = total - lim_acct
        if big.notional > lim_pos * TOL:
            excess = max(excess, big.notional - lim_pos)
        if excess <= 0 or self.st["pending"].get(big.symbol, 0) > now:
            return
        contracts = min(big.contracts, math.ceil(big.contracts * excess / big.notional))
        what = (f"Position limit: {_pair(big.symbol)} {big.side} size is {big.notional:,.0f} USDT, total position size {total:,.0f}; limits are "
                f"{lim_pos:,.0f} per pair and {lim_acct:,.0f} in total. Reducing by {contracts:g} of {big.contracts:g} contracts")
        if self.dry or mode == "alert":
            if self._once(f"cap:{big.symbol}", 3600):
                self.log("cap", ("[read-only] " if self.dry else "[alert only] ") + what + " would bring it within the limit.", alert=True)
            return
        self.ex.reduce_position(big, contracts)
        self.st["pending"][big.symbol] = now + 45
        self.log("cap", what + ".", alert=True)

    # ------------------------------------------------------------ strategies
    def _flow_ok(self, s, ss, direction):
        """Buy-pressure filter for a new entry: spot taker buying across exchanges must lead (or selling, for a short)."""
        if s["min_buy_pct"] <= 0:
            return True
        pic = self.market.picture(mkt.coin_of(s["symbol"])) if self.market else None
        share = ((pic or {}).get("spot") or {}).get("buy_pct", {}).get(s["flow_window"])
        ss["flow"] = share
        if share is None:
            if self._once(f"flow:{s['id']}", 6 * 3600):
                self.log("strategy", f"{s['name']}: no fresh market data for its buy-pressure filter, so new positions wait. "
                                     + ("(The market feed has no spot numbers for this coin right now.)" if self.market
                                        else "(The feed needs COINALYZE_API_KEY in the .env file.)"))
            return False
        return share >= s["min_buy_pct"] if direction > 0 else share <= 1 - s["min_buy_pct"]

    def _ss(self, s):
        return self.st["strat"].setdefault(s["id"], {"candle": None, "target": 0, "checked": 0.0, "ready": False})

    def _idle(self, s, now):
        """A switched-off strategy: its scoreboard closes any open paper signal so the record stays honest."""
        ss = self.st["strat"].get(s["id"])
        if ss and (ss.get("book") or {}).get("pos"):
            ss["target"] = 0
            self._score(s, ss, now)

    def _due(self, s, ss, now, every, snap=None):
        """Is it time for this strategy to look again? Every `every` seconds, and besides that at once when a 5-minute candle has
        closed since the last look (signals come from closed candles) or its position on the exchange has changed (a fill)."""
        mark = None if snap is None else sorted([p.side, round(p.contracts, 8)] for p in snap.positions if p.symbol == s["symbol"])
        changed = mark is not None and mark != ss.get("posmark", mark)
        if mark is not None:
            ss["posmark"] = mark
        return (not ss["ready"] or changed or now - ss["checked"] >= every or int((now - SETTLE) // 300) > int((ss["checked"] - SETTLE) // 300)
                or bool(ss.pop("again", None)))

    def _signal(self, s, ss, now):
        """Refreshes ss['target'] when due. Returns False while the strategy has no usable data yet."""
        if not self._due(s, ss, now, s["refresh_seconds"]):
            return True
        ss["checked"] = now
        if s["kind"] == "drop_reversal":
            ok = self._sig_drop(s, ss, now)
        elif s["kind"] == "ai":
            ok = self._sig_ai(s, ss, now)
        else:
            ok = self._sig_candles(s, ss, now)
        ss["ready"] = ss["ready"] or ok
        return ss["ready"]

    def _sig_candles(self, s, ss, now):
        sym = s["symbol"]
        candles = self.ex.closed_candles(sym, s["timeframe"], 300)
        need = strat.candles_needed(s["kind"], s)
        if len(candles) < need:
            if self._once(f"candles:{s['id']}", 6 * 3600):
                self.log("strategy", f"{s['name']}: only {len(candles)} closed {s['timeframe']} candles for {sym}; need {need}. Waiting.")
            return False
        closes = [c[1] for c in candles]
        raw, prev = strat.target(s["kind"], closes, s), ss.get("target", 0)
        if s["kind"] == "confluence" and raw:                 # how many of its signals agree scales the margin in auto mode
            votes = [strat.signal(k, closes, s) for k in strat.parse_signals(s["signals"])]
            ss["strength"] = votes.count(raw) / len(votes)
        if s["min_volume_ratio"] > 0 and raw != 0 and raw != prev:
            vols = [c[2] for c in candles if len(c) > 2]
            vr = strat.volume_ratio(vols, 20) if len(vols) == len(candles) else None
            ss["volume_ratio"] = vr
            if vr is None or vr < s["min_volume_ratio"]:
                raw = 0                                      # a new entry waits for a closed candle with enough volume
        if raw != 0 and raw != prev and not self._flow_ok(s, ss, raw):
            raw = 0                                          # ... and for buy pressure on the right side, when that filter is on
        ss.update(candle=candles[-1][0], target=raw, last_close=closes[-1])
        return True

    def _sig_drop(self, s, ss, now):
        """Long after a fast fall (short after a fast rise when long_only is off), held `hold_minutes`, one per cooldown."""
        candles = self.ex.closed_candles(s["symbol"], "1m", s["drop_minutes"] + 5)
        closes = [c[1] for c in candles]
        move = strat.drop_move(closes, s["drop_minutes"])
        if move is None:
            if self._once(f"candles:{s['id']}", 6 * 3600):
                self.log("strategy", f"{s['name']}: only {len(candles)} one-minute candles for {s['symbol']}; need {s['drop_minutes'] + 1}. Waiting.")
            return False
        fresh = now * 1000 - (candles[-1][0] + 60_000) < 5 * 60_000
        tgt = ss.get("target", 0)
        if tgt != 0 and now >= ss.get("until", 0):
            tgt = 0
        if tgt == 0 and fresh and now >= ss.get("cool_until", 0):
            if move <= -s["drop_pct"]:
                tgt = 1
            elif move >= s["drop_pct"] and not s["long_only"]:
                tgt = -1
            if tgt and not self._flow_ok(s, ss, tgt):
                tgt = 0
            if tgt:
                ss["until"], ss["cool_until"] = now + s["hold_minutes"] * 60, now + s["cooldown_minutes"] * 60
                self.log("strategy", f"{s['name']}: {_pair(s['symbol'])} moved {move:+.1%} in {s['drop_minutes']} min; signal {'long' if tgt > 0 else 'short'} "
                                     f"for {s['hold_minutes']} min")
        ss.update(candle=candles[-1][0], target=tgt, last_close=closes[-1], move=move)
        return True

    def _sig_ai(self, s, ss, now):
        """Asks the Claude API at each interval. A failed call keeps the last answer for two intervals, then flat."""
        every = s["ai_minutes"] * 60
        if self.ask is None:
            if self._once(f"aikey:{s['id']}", 6 * 3600):
                self.log("strategy", f"{s['name']}: no ANTHROPIC_API_KEY in the .env file, so this strategy stays flat.")
            ss["target"] = 0
            return True
        job = self._ai_jobs.get(s["id"])
        if job is None and now - ss.get("ai_ok", -1e18) >= every and now - ss.get("ai_try", -1e18) >= min(every, 300):
            ss["ai_try"] = now
            job = self._ai_jobs[s["id"]] = {"done": False}
            try:                                             # market reads stay on the bot's own thread
                sym = s["symbol"]
                frames = {tf: self.ex.closed_candles(sym, tf, n) for tf, n in aimod.FRAMES}
                job["px"] = self.ex.last_price(sym)
                fund = getattr(self.ex, "funding_rate", lambda _s: None)(sym)
                book = ss.get("book") or {}
                packet = aimod.build_packet(s, now, frames, job["px"], fund, book.get("pos", 0), book, ss.get("ai_log"),
                                            max_leverage=s["exchange_leverage"] if s["size_mode"] == "auto" else None,
                                            market=self.market.picture(mkt.coin_of(sym)) if self.market else None)
            except Exception as e:
                job.update(err=e, done=True)
            else:
                def work(job=job, s=dict(s), packet=packet):
                    try:
                        job["d"] = aimod.decide(self.ask, s, packet, round_trip=2 * self.cost_side, fund_day=self.fund_day)
                    except Exception as e:
                        job["err"] = e
                    job["done"] = True
                if self.ai_async:                            # the API call can take a while: it must not hold up the guard or the app
                    threading.Thread(target=work, daemon=True).start()
                else:
                    work()
        if job and job["done"]:
            self._ai_jobs.pop(s["id"], None)
            if "d" in job:
                d, px = job["d"], job["px"]
                tgt = {"long": 1, "short": -1, "flat": 0}[d["action"]]
                if d["confidence"] < s["ai_min_confidence"] or (tgt < 0 and s["long_only"]):
                    tgt = 0
                ss.update(ai_ok=now, target=tgt, last_close=px, candle=int(now * 1000), ai={**d, "t": now, "acted": tgt},
                          strength=d["confidence"])
                ss.setdefault("ai_log", []).append({"t": now, "action": d["action"], "confidence": d["confidence"], "price": px})
                del ss["ai_log"][:-20]
                acted = {1: "long", -1: "short", 0: "flat"}[tgt]
                lev = f" at {d['leverage']}x" if tgt and d.get("leverage") and s["size_mode"] == "auto" else ""
                self.log("ai", f"{s['name']}: {d['action']}{lev}, {d['confidence']:.0%} confidence -> holding {acted}. {d['reason']}")
            elif self._once(f"aierr:{s['id']}", 3600):
                e = job["err"]
                self.log("error", f"{s['name']}: the AI call failed ({type(e).__name__}: {str(e)[:160]}). Keeping the last answer for now.", alert=True)
        if now - ss.get("ai_ok", -1e18) > 2 * every and ss.get("target", 0) != 0:
            ss["target"] = 0
            self.log("strategy", f"{s['name']}: no AI answer for two intervals; signal set to flat.", alert=True)
        return "ai_ok" in ss

    def _leverage(self, s, ss):
        """The exchange leverage this strategy uses for the signal in ss. Fixed mode: the setting as given.
        Auto mode: the AI's choice if it made one, otherwise from how much the market has been moving:
        liquidation is placed `room_mult` average 15-minute moves away. Always between 1 and the strategy's maximum."""
        top = int(s["exchange_leverage"])
        if s["size_mode"] != "auto":
            return top, None
        pick = (ss.get("ai") or {}).get("leverage") if s["kind"] == "ai" else None
        if pick:
            L = max(1, min(top, int(pick)))
            return L, f"{L}x chosen by the AI"
        closes = [c[1] for c in self.ex.closed_candles(s["symbol"], "15m", 25)][-21:]
        if len(closes) < 6:
            return 1, "1x: too little price history to judge the market's movement"
        avg = sum(abs(b / a - 1) for a, b in zip(closes, closes[1:])) / (len(closes) - 1)
        room = s["room_mult"] * avg
        L = max(1, min(top, int(1 / (room + MMR))))
        return L, f"{L}x: average 15-min move {avg:.2%}, room {room:.1%}"

    def _score(self, s, ss, now):
        """Scoreboard: every signal is booked as a paper trade at the price when it appeared, net of fees, slippage
        and funding. Kept twice: at 1x (how good the signal is) and at the leverage the bot picked for it, where a
        move to the liquidation price loses the whole margin. Runs for trading and watch-only strategies alike."""
        b = ss.setdefault("book", {"pos": 0, "n": 0, "wins": 0, "sum": 0.0, "eq": 1.0, "best": 0.0, "worst": 0.0, "trades": [], "since": now})
        for k, v in (("msum", 0.0), ("liqs", 0), ("levsum", 0.0)):
            b.setdefault(k, v)
        tgt = ss.get("target", 0)
        if b["pos"] and b.get("liq") and not b.get("dead"):   # did price reach this paper trade's liquidation level?
            px = self.ex.last_price(s["symbol"])
            if (b["pos"] > 0 and px <= b["liq"]) or (b["pos"] < 0 and px >= b["liq"]):
                b["dead"] = True
        if tgt == b["pos"]:
            return
        px = self.ex.last_price(s["symbol"])
        if b["pos"] != 0:
            r = b["pos"] * (px / b["entry"] - 1) - 2 * self.cost_side - (self.fund_day * (now - b["t"]) / 86400 if b["pos"] > 0 else 0.0)
            L = b.get("lev", 1)
            m = -1.0 if b.get("dead") else max(-1.0, L * r)
            b["n"], b["wins"], b["sum"], b["eq"] = b["n"] + 1, b["wins"] + (r > 0), b["sum"] + r, b["eq"] * (1 + r)
            b["best"], b["worst"] = max(b["best"], r), min(b["worst"], r)
            b["msum"], b["liqs"], b["levsum"] = b["msum"] + m, b["liqs"] + bool(b.get("dead")), b["levsum"] + L
            b["trades"].append({"t0": b["t"], "t1": now, "side": b["pos"], "entry": b["entry"], "exit": px, "ret": r, "lev": L, "on_margin": m})
            del b["trades"][:-30]
        b["pos"] = tgt
        if tgt:
            L, why = self._leverage(s, ss)
            ss["lev"], ss["lev_why"] = L, why
            dist = 1 / L - MMR
            b.update(entry=px, t=now, lev=L, dead=False, liq=(px * (1 - tgt * dist) if L > 1 else None))

    # ------------------------------------------------------------ ladder: buy the drop, sell the bounce, re-buy lower in steps
    def _ladder(self, s, snap, now, act):
        """One ladder per market at a time. The ladder keeps its own books at the prices the bot saw, after fees, so a
        watch-only ladder is scored exactly like a trading one. When it trades, the same steps are sent as orders and
        a sale order for the whole position rests on the exchange. Returns True when an order was sent."""
        st, sym, ss = self.st, s["symbol"], self._ss(s)
        if ss["ready"] and now - ss["checked"] < min(max(s["refresh_seconds"], 0), 30):
            return False
        ss["checked"] = now
        px = self.ex.last_price(sym)
        ss["last_close"] = px
        f = self.cfg["fees"]
        L, tp, step, adds = int(s["exchange_leverage"]), s["ladder_tp"], s["ladder_step"], int(s["ladder_adds"])
        w = [s["ladder_mult"] ** k for k in range(adds + 1)]
        mine = [p for p in snap.positions if p.symbol == sym and p.side == "long"]
        trading = act and s["trade"] and not self.dry and now >= st["cooldown_until"]
        waiting = st["pending"].get(sym, 0) > now
        lad, sent = ss.get("lad"), False

        if lad is None:                                           # ---- looking for the first buy
            candles = self.ex.closed_candles(sym, "1m", s["drop_minutes"] + 5)
            move = strat.drop_move([c[1] for c in candles], s["drop_minutes"])
            ss.update(move=move, target=0)
            if move is None:
                if self._once(f"candles:{s['id']}", 6 * 3600):
                    self.log("strategy", f"{s['name']}: too few one-minute candles for {sym} yet. Waiting.")
                return False
            ss["ready"] = True
            fresh = now * 1000 - (candles[-1][0] + 60_000) < 5 * 60_000
            if not fresh or now < ss.get("cool_until", 0) or move > -s["drop_pct"] or not self._flow_ok(s, ss, 1):
                return False
            budget = s["risk_pct"] * snap.equity                  # margin set aside for the whole ladder
            sizes = [x / sum(w) * budget * L for x in w]          # position size of each buy, in USDT
            lad = {"t0": now, "rungs": 1, "last": px, "qty": sizes[0] / px, "spent": sizes[0], "cost": sizes[0] * (1 + self.cost_side),
                   "budget": budget, "L": L, "sizes": sizes, "live": False}
            ss.update(lad=lad, cool_until=now + s["cooldown_minutes"] * 60, target=1)
            self._ladder_levels(lad, tp)
            self.log("strategy", f"{s['name']}: {_pair(sym)} dropped {move:.1%} in {s['drop_minutes']} min. Open long {sizes[0]:,.0f} USDT @ {px:,.6g} · "
                                 f"TP {lad['tp']:,.6g} · up to {adds} DCA order(s) · margin budget {budget:,.0f} USDT · {L}x.", alert=s["trade"])
            g = self.S["guard"]
            room = g["max_account_leverage"] * snap.equity - sum(p.notional for p in snap.positions)
            if trading and sum(sizes) > room + 1e-6:
                self.log("strategy", f"{s['name']}: the whole trade ({sum(sizes):,.0f} USDT) does not fit under the max total position size right now, "
                                     f"so this one runs as signals only, no orders.", alert=True)
            elif trading and not mine and not waiting and sizes[0] >= MIN_ORDER_USDT and not (sym in st.get("watch", {}) and any(o["symbol"] == sym for o in self.orders)):
                self.ex.prepare_symbol(sym, L)
                self.ex.open_position(sym, "long", sizes[0], 0.0)
                lad["live"], st["pending"][sym], sent = True, now + 20, True
            return sent

        ss["target"], ss["ready"] = 1, True                       # ---- a ladder is open
        if lad["live"] and waiting:
            return False
        if lad["live"] and not mine:                              # the exchange position is gone: sold at the sale order, or closed elsewhere
            how = "sale" if px >= lad["tp"] * 0.997 else ("liquidated" if L > 1 and px <= lad["liq"] * 1.003 else "closed outside the ladder")
            self._ladder_end(s, ss, lad, now, how, lad["tp"] if how == "sale" else px, f["maker"] if how == "sale" else self.cost_side)
            self.ex.cancel_all_orders([sym]) if not self.dry else None
            return False
        if lad["live"] and mine:                                  # keep the sale order on the exchange in step with the position
            p = mine[0]
            want = p.entry * (1 + tp)
            mark = [round(p.contracts, 8), round(want, 8)]
            if lad.get("order") != mark:
                self.ex.cancel_all_orders([sym], keep_stops=True)     # only the old sale order goes
                self.ex.set_take_profit(p, want)
                qty = p.contracts * p.contract_size               # book what the exchange actually filled
                lad.update(order=mark, avg=p.entry, tp=want, qty=qty, spent=qty * p.entry, cost=qty * p.entry * (1 + f["taker"]))
                lad["liq"] = p.entry * (1 - 1 / L + MMR) if L > 1 else 0.0
            if not act:
                return False                                  # paused: the sale order stays on the exchange, nothing else is done
        if px >= lad["tp"]:
            end = ("sale", lad["tp"], f["maker"])
        elif L > 1 and px <= lad["liq"]:
            end = ("liquidated", px, 0.0)
        elif now - lad["t0"] >= s["ladder_hours"] * 3600:
            end = ("time limit", px, self.cost_side)
        else:
            end = None
        if end:
            if lad["live"] and mine and end[0] != "liquidated":
                self.ex.cancel_all_orders([sym])
                self.ex.reduce_position(mine[0], mine[0].contracts)
                st["pending"][sym], sent = now + 20, True
            self._ladder_end(s, ss, lad, now, *end)
            return sent
        if lad["rungs"] <= adds and px <= lad["last"] * (1 - step):          # ---- re-buy one step lower
            size = lad["sizes"][lad["rungs"]]
            lad.update(rungs=lad["rungs"] + 1, last=px, qty=lad["qty"] + size / px, spent=lad["spent"] + size, cost=lad["cost"] + size * (1 + self.cost_side))
            self._ladder_levels(lad, tp)
            self.log("strategy", f"{s['name']}: DCA order {lad['rungs'] - 1}/{adds} filled on {_pair(sym)}: {size:,.0f} USDT @ {px:,.6g}. "
                                 f"Avg. entry price {lad['avg']:,.6g} · TP {lad['tp']:,.6g}.", alert=s["trade"])
            if lad["live"] and mine and trading and size >= MIN_ORDER_USDT:
                self.ex.open_position(sym, "long", size, 0.0)
                st["pending"][sym], sent = now + 20, True
        return sent

    @staticmethod
    def _ladder_levels(lad, tp):
        lad["avg"] = lad["spent"] / lad["qty"]
        lad["tp"] = lad["avg"] * (1 + tp)
        lad["liq"] = lad["avg"] * (1 - 1 / lad["L"] + MMR) if lad["L"] > 1 else 0.0

    @staticmethod
    def _ls_split(ls):
        """Ladders that sent orders are counted apart from ladders kept on the bot's books only. A scoreboard from before
        v2.8 has no such split: it is rebuilt from the ladders the scoreboard still lists (the last 30)."""
        if ls is not None and "real" not in ls:
            ls["real"], ls["book"] = ({"n": 0, "won": 0, "liq": 0, "usdt": 0.0} for _ in range(2))
            for q in ls.get("recent", []):
                b = ls["real" if q.get("live") else "book"]
                b["n"], b["won"], b["liq"], b["usdt"] = b["n"] + 1, b["won"] + (q["result"] > 0), b["liq"] + (q["how"] == "liquidated"), b["usdt"] + q["usdt"]
        return ls

    def _ladder_end(self, s, ss, lad, now, how, price, fee_out):
        margin_used = lad["spent"] / lad["L"]
        if lad.get("dir", 1) > 0:
            pnl = -margin_used if how == "liquidated" else max(-margin_used, lad["qty"] * price * (1 - fee_out) - lad["cost"])
        else:                                                     # short: sold at the average, bought back at `price`; cost - spent = fees paid going in
            pnl = -margin_used if how == "liquidated" else max(-margin_used, lad["qty"] * (lad["avg"] - price) - (lad["cost"] - lad["spent"]) - lad["qty"] * price * fee_out)
        pnl += lad.get("banked", 0.0)                             # part of the position closed by hand along the way
        r = pnl / lad["budget"]                                   # result on the money set aside for the whole ladder
        ls = ss.setdefault("lstat", {"n": 0, "won": 0, "sum": 0.0, "sale": 0, "time": 0, "liq": 0, "other": 0, "recent": []})
        self._ls_split(ls)
        b = ls["real" if lad["live"] else "book"]                 # with orders, or on the bot's books only
        b["n"], b["won"], b["liq"], b["usdt"] = b["n"] + 1, b["won"] + (r > 0), b["liq"] + (how == "liquidated"), b["usdt"] + pnl
        ls["n"], ls["won"], ls["sum"] = ls["n"] + 1, ls["won"] + (r > 0), ls["sum"] + r
        ls[{"sale": "sale", "target": "sale", "time limit": "time", "liquidated": "liq"}.get(how, "other")] += 1
        rec = {"t0": lad["t0"], "t1": now, "rungs": lad["rungs"], "how": how, "result": r, "usdt": pnl, "live": lad["live"], "dir": lad.get("dir", 1)}
        if "tpf" in lad:                                          # signal ladder: what it saw and where it traded
            rec.update(votes=lad.get("votes"), unit=lad["unit"], tpf=lad["tpf"], stepf=lad["stepf"], first=lad.get("p0"), avg=lad["avg"], out=price, L=lad["L"])
        ls["recent"].append(rec)
        del ls["recent"][:-30]
        ss.update(lad=None, target=0, last_exit={"dir": lad.get("dir", 1), "t": now})
        if lad["live"]:
            self._exit_mark(s["symbol"], lad.get("dir", 1), now)
        fee_in = lad["cost"] - lad["spent"]
        fee_exit = 0.0 if how == "liquidated" else lad["qty"] * price * fee_out
        fills = lad.get("fills") or []
        if len(fills) != lad["rungs"]:                            # a ladder that was already open when v2.9 was installed: its earlier fills were not kept
            fills = []
        self.st.setdefault("trades", []).append({
            "id": f"{int(now * 1000)}{s['id']}", "t0": lad["t0"], "t1": now, "symbol": s["symbol"], "rule": s["name"], "dir": lad.get("dir", 1),
            "live": lad["live"], "how": how, "usdt": pnl, "result": r, "budget": lad["budget"], "L": lad["L"], "entries": lad["rungs"],
            "fills": fills, "first": lad.get("p0"), "avg": lad.get("avg"), "out": price, "fees": fee_in + fee_exit})
        del self.st["trades"][:-500]
        what = "long" if lad.get("dir", 1) > 0 else "short"
        self.log("strategy", f"{s['name']}: {_pair(s['symbol'])} {what} closed ({HOW_WORDS.get(how, how)}) after {lad['rungs']} order(s) and {(now - lad['t0']) / 3600:.1f} h. "
                             f"Realized PNL {pnl:+,.2f} USDT · ROI {r:+.2%} on the {lad['budget']:,.0f} USDT margin budget{'' if lad['live'] else ' (signals only, no orders)'}.", alert=lad["live"])

    # ------------------------------------------------------------ signal ladder: enter when the fast signals agree, long or short
    def _fast(self, sym, now):
        """The seven fast signals for one market, its volatility unit, and whether the data is current.
        Unit = the average 15-minute move over the last 24 hours, as a fraction of price."""
        m5 = self.ex.closed_candles(sym, "5m", 120)
        q = self.ex.closed_candles(sym, "15m", 300)
        h = self.ex.closed_candles(sym, "1h", 120)
        if len(m5) < 30 or len(q) < 100 or len(h) < 35:
            return None
        mark, kept = (q[0], q[-1], h[0], h[-1]), self._slow.get(sym)
        if not kept or kept[0] != mark:                       # only when a 15-minute or hourly candle has closed since
            cq, ch = [x[1] for x in q], [x[1] for x in h]
            w = cq[-97:]
            kept = self._slow[sym] = (mark, [
                ("Trend, 15 min", strat.ema_trend(cq, 9, 21, False)), ("MACD, 15 min", strat.macd(cq, 12, 26, 9, False)),
                ("Breakout, 15 min", strat.breakout(cq, 24, 8, False)), ("RSI, 15 min", strat.rsi(cq, 14, 30.0, 50.0, False)),
                ("Bollinger, 15 min", strat.bollinger(cq, 20, 2.0, False)), ("Trend, 1 h", strat.ema_trend(ch, 10, 30, False))],
                sum(abs(b / a - 1) for a, b in zip(w, w[1:])) / max(1, len(w) - 1), min(w), max(w))
        rows = [("Trend, 5 min", strat.ema_trend([x[1] for x in m5], 9, 21, False))] + kept[1]
        unit = kept[2]
        fresh = now * 1000 - (q[-1][0] + 900_000) < 20 * 60_000 and now * 1000 - (m5[-1][0] + 300_000) < 10 * 60_000
        late = m5[-1][0] + 300_000 < int(now // 300) * 300_000 and now % 300 < 30
        return {"rows": rows, "up": sum(v > 0 for _, v in rows), "down": sum(v < 0 for _, v in rows), "unit": unit, "fresh": fresh, "late": late,
                "lo": kept[3], "hi": kept[4]}

    def _entry(self, s, sym, fs, px):
        """Which way a signal-ladder-type strategy would open now. Signal ladder: the seven fast signals. Range reversal: the
        price near the bottom (top) of its 24 h range with RSI oversold (overbought) and the last 15-minute close at or beyond
        the lower (upper) Bollinger Band. Returns {d, rows, up, down, votes, what}; d is 0 when it would not open."""
        if s["kind"] != "range_reversal":
            need = int(s["fast_agree"])
            d = 1 if fs["up"] >= need else (-1 if fs["down"] >= need and not s["long_only"] else 0)
            return {"d": d, "rows": fs["rows"], "up": fs["up"], "down": fs["down"], "votes": fs["up"] if d > 0 else fs["down"],
                    "what": f"{fs['up'] if d > 0 else fs['down']}/7 signals {'up' if d > 0 else 'down'}"}
        q = [x[1] for x in self.ex.closed_candles(sym, "15m", 300)]
        if len(q) < 100:
            return {"d": 0, "rows": [], "up": 0, "down": 0, "votes": 0, "what": "too few candles"}
        w = q[-96:] + [px]
        lo, hi = min(w), max(w)
        at = (px - lo) / (hi - lo) if hi > lo else 0.5
        r = strat.rsi_series(q, 14)[-1]
        m = sum(q[-20:]) / 20
        sd = (sum((x - m) ** 2 for x in q[-20:]) / 20) ** 0.5
        low_b, up_b = m - 2 * sd, m + 2 * sd
        zone, lvl = float(s["rr_zone"]), float(s["rr_rsi"])
        rows = [("Near the bottom / top of 24 h", 1 if at <= zone else (-1 if at >= 1 - zone else 0)),
                ("RSI, 15 min", 1 if r <= lvl else (-1 if r >= 100 - lvl else 0)),
                ("Bollinger, 15 min", 1 if q[-1] <= low_b else (-1 if q[-1] >= up_b else 0))]
        up, dn = sum(v > 0 for _, v in rows), sum(v < 0 for _, v in rows)
        d = 1 if up == 3 else (-1 if dn == 3 and not s["long_only"] else 0)
        return {"d": d, "rows": rows, "up": up, "down": dn, "votes": 3 if d else max(up, dn), "at": at, "rsi": r,
                "what": f"price at {at:.0%} of its 24 h range, RSI {r:.0f}, {'below the lower' if d > 0 else 'above the upper'} Bollinger Band"}

    def _range_ok(self, s, ss, fs, px, d):
        """The range filter on a signal ladder: no long while the price is in the top `range_filter` share of its 24 h
        range, no short in the bottom share. Returns d, or 0 when the filter holds the trade back (said on the card)."""
        rf = float(s.get("range_filter") or 0)
        ss.pop("rangef", None)
        if not rf or not d or s["kind"] != "signal_ladder" or fs.get("lo") is None:
            return d
        lo, hi = min(fs["lo"], px), max(fs["hi"], px)
        at = (px - lo) / (hi - lo) if hi > lo else 0.5
        if (d > 0 and at >= 1 - rf) or (d < 0 and at <= rf):
            ss["rangef"] = {"dir": d, "at": at, "t": self.clock()}
            return 0
        return d

    @staticmethod
    def _sl_levels(lad):
        d = lad["dir"]
        lad["avg"] = lad["spent"] / lad["qty"]
        lad["tp"] = lad["avg"] * (1 + d * lad["tpf"])
        lad["liq"] = lad["avg"] * (1 - d * (1 / lad["L"] - MMR)) if lad["L"] > 1 else 0.0

    @staticmethod
    def _sl_filled(lad, value):
        """How many of a ladder's entries a position of this value (at its average price) holds. An entry counts once half of it is in."""
        cum, filled = 0.0, 1
        for k, sz in enumerate(lad["sizes"]):
            cum += sz
            if value >= cum - 0.5 * sz:
                filled = k + 1
        return filled

    @staticmethod
    def _sl_leverage(L_set, stepf, weights):
        """The highest leverage at which every re-entry can still fill before the position is liquidated, with one more
        step of room after the last one. Wider spacing (a more volatile coin) gives lower leverage. Never above the setting."""
        need, spent, qty = 0.0, 0.0, 0.0
        for k, w in enumerate(weights):                           # entries at 1, 1-s, 1-2s, ... (a long; a short mirrors it)
            price = 1 - k * stepf
            if price <= 0:
                return 1
            spent, qty = spent + w, qty + w / price
            avg, nxt = spent / qty, 1 - (k + 1) * stepf           # the next re-entry, or one more step after the last
            gap = (avg - nxt) / avg
            need = max(need, gap * (1.1 if k < len(weights) - 1 else 1.0))
        return max(1, min(int(L_set), int(1 / (need + MMR))))

    def _sl_tp(self, p, want, lad=None):
        """Sends a ladder's TP order. None when the exchange took it, else what it answered. A refusal is not raised: the
        DCA orders, and the close at market once the price is past the TP, must not depend on this one order. With `lad`,
        the order's id is kept as the ladder's own, so only it is ever cancelled by the ladder."""
        try:
            r = self.ex.set_take_profit(p, want)
            if lad is not None:
                lad["tp_id"] = self._own(lad, r)
                lad["tp_ids"] = [str(i) for i in (r or {}).get("ids") or []] if isinstance(r, dict) and (r or {}).get("ids") else ([lad["tp_id"]] if lad["tp_id"] else [])
            return None
        except ReadOnly:
            raise
        except Exception as e:
            return f"{type(e).__name__}: {str(e)[:160]}"

    @staticmethod
    def _own(lad, r):
        """Keeps the id of an order the ladder placed. Orders without a known id are left to the price match in _sl_cancel."""
        oid = str((r or {}).get("id") or "") if isinstance(r, dict) else ""
        lad.setdefault("ids", [])
        if oid:
            lad["ids"] += [str(i) for i in r.get("ids") or [oid]]  # an order sent in parts (over the max order size): every part
        else:
            lad["ids_partial"] = True                         # its own orders are then also recognised by price
        return oid or None

    def _sl_cancel(self, sym, lad, d):
        """Takes the ladder's own resting orders (its TP and DCA orders) off the exchange, and nothing else: close orders and
        other orders you placed yourself on the pair stay. Its own orders are known by id; a trade from before ids were kept,
        or an order whose id the exchange did not give back, is recognised by side and price (the TP price, a DCA price)."""
        ids = set(lad.get("ids") or [])
        try:
            rows = self.ex.open_orders([sym])
        except Exception:
            rows = None
        if rows is None:                                      # the order list could not be read: cancel the known ids blindly
            targets = [(i, False) for i in ids]
        else:
            close = "sell" if d > 0 else "buy"
            near = lambda a, b: a and b and abs(a / b - 1) < 1e-6
            known = "ids" in lad and not lad.get("ids_partial")
            targets = []
            for o in rows:
                oid = str(o.get("id") or "")
                if oid in ids:
                    targets.append((oid, bool(o.get("algo"))))
                elif not known and o.get("price") and not o.get("algo") and (
                        (o["side"] == close and near(o["price"], lad.get("tp")))
                        or (o["side"] != close and any(near(o["price"], x) for x in lad.get("levels", [])))):
                    targets.append((oid, False))
        for oid, algo in targets:
            try:
                self.ex.cancel_order(sym, oid, algo)
            except ReadOnly:
                raise
            except Exception:
                pass                                          # filled or gone meanwhile
        if rows is not None and targets:                      # still there: try again at the next check rather than place a second copy
            try:
                left = {str(o.get("id") or "") for o in self.ex.open_orders([sym])} & {t[0] for t in targets}
            except Exception:
                left = set()
            if left:
                raise RuntimeError(f"{self.exn} did not cancel {len(left)} of the ladder's own orders on {_pair(sym)}; trying again at the next check")
        lad["ids"], lad["tp_id"], lad["tp_ids"] = [], None, []
        lad.pop("ids_partial", None)

    def _sl_gap(self, s, lad, p, want, tp_err, missing, dca_err, now):
        """Records which of a ladder's orders are not on the exchange and why, says so (with the exact order, so the cause can
        be found), and sets when they are tried again. Clears the record when nothing is missing."""
        sym, side = s["symbol"], p.side
        if not tp_err and not missing:
            for k in ("tp_missing", "dca_missing", "retry_at"):
                lad.pop(k, None)
            return
        qty = p.contracts * p.contract_size
        lad["tp_missing"] = {"t": now, "why": tp_err, "price": want, "qty": qty} if tp_err else None
        lad["dca_missing"] = missing
        lad["retry_at"] = now + 120
        if self._once(f"gap:{s['id']}:{bool(tp_err)}:{len(missing)}", 900):
            parts = []
            if tp_err:
                parts.append(f"the TP order (close {side} {qty:g} at {want:,.6g}, reduce-only limit): {tp_err}")
            if missing:
                parts.append("DCA order " + ", ".join(f"{k} at {lad['levels'][k - 1]:,.6g}" for k in missing) + f": {dca_err}")
            self.log("error", f"{s['name']}: {self.exn} did not take " + "; ".join(parts) + f" on {_pair(sym)}. The other orders are placed. "
                     + ("Until the TP order is accepted, the bot closes this trade at market price when the price reaches the TP, while it is running. " if tp_err else "")
                     + "It tries again every 2 minutes.", alert=True)

    @staticmethod
    def _sl_pnl(lad, price, fee_out):
        """What an open trade comes to if all of it is closed at `price`: after the fees paid going in (they are in its cost)
        and `fee_out` on the way out. The same sum `_ladder_end` files, so the History shows what was estimated here."""
        margin_used = lad["spent"] / lad["L"]
        if lad.get("dir", 1) > 0:
            pnl = max(-margin_used, lad["qty"] * price * (1 - fee_out) - lad["cost"])
        else:
            pnl = max(-margin_used, lad["qty"] * (lad["avg"] - price) - (lad["cost"] - lad["spent"]) - lad["qty"] * price * fee_out)
        return pnl + lad.get("banked", 0.0)

    def _sl_maxloss(self, s, lad, px):
        """True once the trade, closed now at market price, would lose at least `max_loss_pct` of its margin budget after fees."""
        m = float(s.get("max_loss_pct") or 0)
        return m > 0 and self._sl_pnl(lad, px, self.cost_side) <= -m * lad["budget"]

    def _sl_flip(self, s, ss, lad, snap, now, px, trading):
        """Reverse when the signals turn. True when the open trade is to be closed at market so the other side can open.
        All of these must hold: (1) enough fast signals now agree on the other side; (2) closed now at the market price, the
        trade's profit after fees is above the strategy's minimum; (3) the bot would open that side were the pair flat: current
        data, no same-side cooldown on it, the buy-pressure filter, the size and leverage checks, room under the position
        limits, nothing else on the pair. What it found is kept in ss["flip"] for the strategy's card."""
        st, sym, d = self.st, s["symbol"], lad["dir"]
        ss.pop("flip", None)
        fs = self._fast(sym, now)
        if fs is None or fs["unit"] <= 0:
            return False
        en = self._entry(s, sym, fs, px)
        nd = en["d"]
        if nd != -d:
            return False                                          # the signals do not agree on the other side (or shorts are off)
        side, new = ("long" if d > 0 else "short"), ("long" if nd > 0 else "short")
        pnl, least = self._sl_pnl(lad, px, self.cost_side), float(s["flip_min_usdt"])
        info = ss["flip"] = {"dir": nd, "votes": en["votes"], "what": en["what"], "pnl": pnl, "min": least, "why": None}
        le, ex = ss.get("last_exit"), st.get("exits", {}).get(sym)
        if ex and (not le or ex["t"] > le["t"]):
            le = ex
        until = le["t"] + s["same_dir_wait"] * 60 if le else 0
        why = None
        if pnl <= least:
            why = f"its profit after fees is {pnl:+,.2f} USDT, not above {least:,.2f}"
        elif not fs["fresh"]:
            why = "the market data is not current"
        elif le and le["dir"] == nd and now < until:
            why = f"a new {new} is in its cooldown for {math.ceil((until - now) / 60)} more min"
        elif lad["live"] and not trading:
            why = "the bot is not opening new positions right now"
        elif not self._flow_ok(s, ss, nd):
            why = f"the buy-pressure filter does not allow a {new}"
        else:
            plan = self._sl_plan(s, px, fs["unit"], snap.equity, self._tp_units(s, sym, now)[0])
            if plan["why"]:
                why = plan["why"][0].lower() + plan["why"][1:].rstrip(".")
            elif lad["live"]:
                others = [p for p in snap.positions if not (p.symbol == sym and p.side == side)]
                resting = sum(max(0.0, sum(o["sizes"]) - o["spent"]) for o in (x.get("lad") for k, x in st["strat"].items() if k != s["id"])
                              if o and o.get("live") and "sizes" in o)
                room = self.S["guard"]["max_account_leverage"] * snap.equity - sum(p.notional for p in others) - resting
                if sum(plan["sizes"]) > room + 1e-6:
                    why = f"the new trade ({sum(plan['sizes']):,.0f} USDT) does not fit under the max size of all positions"
                elif any(p.symbol == sym for p in others):
                    why = f"another position is open on {_pair(sym)}"
                elif sym in st.get("watch", {}):
                    why = f"a manual order is open on {_pair(sym)}"
        info["why"] = why
        return why is None

    def _vol_day(self, sym, now):
        """How lively the pair has been over the last 24 hours next to its own usual: the average size of its hourly moves
        over the last 24 closed hours, divided by the same average over the days before that (up to 11 more, as many as the
        exchange gives). 1.0 = a usual day. None when there is too little history or the candles are not current."""
        c = self._vd.get(sym)
        if c and 0 <= now - c["t"] < 600:
            return c["v"]
        v = None
        try:
            rows = self.ex.closed_candles(sym, "1h", 300)
            closes = [r[1] for r in rows]
            moves = [abs(b / a - 1) for a, b in zip(closes, closes[1:]) if a > 0]
            if len(moves) >= 72 and now - rows[-1][0] / 1000 <= 3 * 3600:
                today, before = moves[-24:], moves[:-24]
                usual = sum(before) / len(before)
                if usual > 0:
                    v = {"ratio": (sum(today) / 24) / usual, "days": round(len(before) / 24, 1)}
        except Exception:
            v = None
        self._vd[sym] = {"t": now, "v": v}
        return v

    def _tp_units(self, s, sym, now):
        """The TP distance, in units, for a trade on `sym` now, and the day's volatility it rests on (None when the strategy's
        TP does not follow volatility, or when there is no measure: then it is the strategy's full TP, as before).
        A slow day (VOL_SLOW x the usual or less) gives the strategy's slow-day TP, a volatile day (VOL_BUSY x or more) its
        full TP, and in between a straight line, in steps of a quarter unit."""
        hi = float(s["vol_target"])
        if not s.get("tp_auto") or s.get("fixed_pct"):
            return hi, None
        lo = min(float(s["vol_target_min"]), hi)
        v = self._vol_day(sym, now)
        if not v:
            return hi, None
        f = min(1.0, max(0.0, (v["ratio"] - VOL_SLOW) / (VOL_BUSY - VOL_SLOW)))
        return max(lo, min(hi, round((lo + (hi - lo) * f) * 4) / 4)), v

    @staticmethod
    def _dists(s, unit, units=None):
        """The TP distance and the DCA step, as fractions of price: the strategy's fixed % when it has them on, else its
        units times the pair's usual 15-minute move (never under 0.2%)."""
        if s.get("fixed_pct"):
            return float(s["tp_pct"]), float(s["dca_pct"])
        return max(0.002, (s["vol_target"] if units is None else units) * unit), max(0.002, s["vol_step"] * unit)

    def _sl_plan(self, s, px, unit, equity, units=None):
        """What a ladder started now would look like: distances, the leverage it may use, entry sizes, and whether the
        exchange accepts orders that small. `why` is None when it can trade. `units` is the TP distance when it is not the
        strategy's own number (a TP that follows the day's volatility)."""
        adds, L_set = int(s["ladder_adds"]), int(s["exchange_leverage"])
        tpf, stepf = self._dists(s, unit, units)
        w = [s["ladder_mult"] ** k for k in range(adds + 1)]
        L = self._sl_leverage(L_set, stepf, w)
        budget = s["risk_pct"] * equity
        sizes = [x / sum(w) * budget * L for x in w]
        f = getattr(self.ex, "min_usdt", None)
        top = px * (1 + stepf * adds)                             # the highest price an entry can sit at (a short's last re-entry)
        low = max(MIN_ORDER_USDT, f(s["symbol"], top) if f else 0.0)
        why = None
        if min(sizes) < low:
            pct = math.ceil(1000 * low * sum(w) / min(w) / L / equity) / 10 if equity > 0 else 0      # rounded up, so the figure given is enough
            why = (f"Min. order size for {_pair(s['symbol'])} on {self.exn} is {low:,.0f} USDT; this strategy's orders are {min(sizes):,.0f} USDT. "
                   f"It needs a margin budget of {pct:g}% of equity per trade at {L}x (now {s['risk_pct']:.1%}).")
        return {"L": L, "L_set": L_set, "tpf": tpf, "stepf": stepf, "budget": budget, "sizes": sizes, "min": low, "why": why}

    def _sl_block(self, s, ss, why):
        """A trading rule that cannot send its orders says so once (and on its card). Nothing is started on the books instead."""
        ss["block"] = why
        if self._once(f"block:{s['id']}:{why[:40]}", 6 * 3600):
            self.log("strategy", f"{s['name']}: NOT TRADING. {why}", alert=True)
        return False

    def _sladder(self, s, snap, now, act):
        """One ladder per market at a time, long or short. Entry at the market price when enough fast signals agree; the
        target order and the next re-entry (or every re-entry, per `dca_one`) rest on the exchange as limit orders; the target follows the average price.
        A watch-only ladder keeps the same books at the prices the bot saw, so it is scored the same way. True = order sent."""
        st, sym, ss = self.st, s["symbol"], self._ss(s)
        if not self._due(s, ss, now, 0 if (ss.get("lad") or {}).get("live") else min(max(s["refresh_seconds"], 0), 30), snap):
            return False                                          # a trade with orders out is looked at on every check
        ss["checked"] = now
        px = self.ex.last_price(sym)
        ss["last_close"] = px
        f = self.cfg["fees"]
        adds = int(s["ladder_adds"])
        trading = act and s["trade"] and not self.dry and now >= st["cooldown_until"]
        waiting = st["pending"].get(sym, 0) > now
        lad, sent = ss.get("lad"), False

        if lad is None:                                           # ---- waiting for the signals to agree
            fs = self._fast(sym, now)
            if fs and fs.get("late"):
                ss["again"] = True                                # the candle that just closed is not on the exchange's list yet: look again at the next check
            if fs is None:
                if self._once(f"candles:{s['id']}", 6 * 3600):
                    self.log("strategy", f"{s['name']}: too few candles for {sym} yet. Waiting.")
                return False
            en = self._entry(s, sym, fs, px)
            d = en["d"]
            ss.update(fast={"rows": en["rows"], "up": en["up"], "down": en["down"], "unit": fs["unit"]}, target=0, ready=True)
            if fs["unit"] <= 0:
                return False
            d = self._range_ok(s, ss, fs, px, d)
            units, vd = self._tp_units(s, sym, now)
            ss["tpu"] = {"units": units, "ratio": vd["ratio"], "days": vd["days"]} if vd else None
            plan = self._sl_plan(s, px, fs["unit"], snap.equity, units)
            ss["plan"] = {k: plan[k] for k in ("L", "L_set", "tpf", "stepf", "min", "why")} | {"entry": min(plan["sizes"])}
            ss["block"] = plan["why"] if s["trade"] else None     # shown on the card before any signal, not only when one arrives
            le, hold = ss.get("last_exit"), None                  # no new ladder the same way for a set time after one closed
            ex = st.get("exits", {}).get(sym)                     # ... whoever held the position that closed: this strategy, a released trade, or you
            if ex and (not le or ex["t"] > le["t"]):
                le = ex
            if le and now < le["t"] + s["same_dir_wait"] * 60:
                hold = {"dir": le["dir"], "until": le["t"] + s["same_dir_wait"] * 60}
            ss["wait"] = hold
            if d == 0 or not fs["fresh"] or (hold and d == hold["dir"]) or not self._flow_ok(s, ss, d):
                return False
            watch = not s["trade"] or self.dry                    # watch only (or dry run): the ladder is kept on the bot's books
            if not watch and not trading:
                return False                                      # paused, or cooling down after the floor: nothing starts, on the books or otherwise
            tpf, stepf, L = plan["tpf"], plan["stepf"], plan["L"]
            budget, sizes = plan["budget"], plan["sizes"]         # margin set aside for the whole ladder; position size of each entry, in USDT
            levels = [px * (1 - d * stepf * k) for k in range(1, adds + 1)]      # re-entry prices, fixed when the ladder starts
            side = "long" if d > 0 else "short"
            if not watch:                                         # a trading rule either sends its entry or says why it cannot
                g = self.S["guard"]
                resting = sum(max(0.0, sum(o["sizes"]) - o["spent"]) for o in (x.get("lad") for k, x in st["strat"].items() if k != s["id"])
                              if o and o.get("live") and "sizes" in o)    # re-entries other ladders still have on the exchange
                room = g["max_account_leverage"] * snap.equity - sum(p.notional for p in snap.positions) - resting
                if waiting:
                    return False                                  # an earlier order on this coin is still settling: try again at the next check
                if plan["why"]:
                    return self._sl_block(s, ss, plan["why"])
                if sum(sizes) > room + 1e-6:
                    return self._sl_block(s, ss, f"The whole trade ({sum(sizes):,.0f} USDT) does not fit under the max total position size right now ({max(room, 0):,.0f} USDT left).")
                if [p for p in snap.positions if p.symbol == sym]:
                    return self._sl_block(s, ss, f"A position is already open on {_pair(sym)}. A new trade starts after it is closed.")
                if sym in st.get("watch", {}) and any(o["symbol"] == sym for o in self.orders):      # the ladder would remove it when it places its own orders
                    return self._sl_block(s, ss, f"A manual order is open on {_pair(sym)}. A new trade starts after it fills or is cancelled.")
                try:
                    self.ex.prepare_symbol(sym, L)
                    self.ex.open_position(sym, side, sizes[0], 0.0)
                except ValueError as e:                           # the exchange's own size rules said no: nothing was sent
                    return self._sl_block(s, ss, f"The opening order was rejected: {e}.")
                st["pending"][sym], sent, ss["block"] = now + 20, True, None
            lad = {"t0": now, "buy_slot": int(now // 900), "dir": d, "rungs": 1, "last": px, "qty": sizes[0] / px, "spent": sizes[0], "cost": sizes[0] * (1 + self.cost_side),
                   "budget": budget, "L": L, "sizes": sizes, "levels": levels, "tpf": tpf, "stepf": stepf, "unit": fs["unit"], "tpu": units,
                   "fixed": bool(s.get("fixed_pct")),
                   "votes": en["votes"], "p0": px, "signals": en["rows"], "live": not watch,
                   "fills": [{"t": now, "price": px, "usdt": sizes[0]}]}
            self._sl_levels(lad)
            ss.update(lad=lad, target=d)
            self.log("strategy", f"{s['name']}: {en['what']} on {_pair(sym)}. Open {side} "
                                 f"{sizes[0]:,.0f} USDT @ {px:,.6g} · TP {lad['tp']:,.6g} ({tpf:.2%}) · {adds} DCA order(s), step {stepf:.2%}"
                                 f"{', placed one at a time' if adds > 1 and s.get('dca_one', True) and lad['live'] else ''} · "
                                 f"margin budget {budget:,.0f} USDT · {L}x"
                                 + (f" (lowered from {plan['L_set']}x so every DCA order fills before the liq. price)." if L < plan["L_set"] else ".")
                                 + ("" if lad["live"] else " Signals only, no orders."), alert=lad["live"])
            return sent

        if not lad["live"] and s["trade"] and not self.dry:       # a trading rule keeps no ladder that has no orders (one left by an earlier
            ss.update(lad=None, target=0)                         # version, or by a switch from watch only): it starts clean at the next signal
            return False
        d, L = lad["dir"], lad["L"]                                # ---- a ladder is open
        if s.get("tp_auto") and not s.get("fixed_pct") and lad.get("unit") and not lad.get("fixed"):   # the TP follows the day's volatility while the trade is open as well
            units, vd = self._tp_units(s, sym, now)
            cur = lad.get("tpu") or round(lad["tpf"] / lad["unit"], 2)
            if vd and abs(units - cur) >= 0.5 - 1e-9 and act:      # in steps of half a unit or more, so the orders are not redone for nothing
                was = lad.get("tp")
                lad["tpu"], lad["tpf"] = units, max(0.002, units * lad["unit"])
                self._sl_levels(lad)
                cur = units
                self.log("strategy", f"{s['name']}: {_pair(sym)} is moving {vd['ratio']:.2f}x its usual, so the TP goes from "
                                     f"{was:,.6g} to {lad['tp']:,.6g} ({units:g} units, {lad['tpf']:.2%} from the avg. entry price).")
            ss["tpu"] = {"units": cur, "ratio": vd["ratio"], "days": vd["days"]} if vd else None
        adds = len(lad["sizes"]) - 1                              # its own re-entries plus any add made by hand
        tags = lad.get("tags") or []
        side = "long" if d > 0 else "short"
        ss["target"], ss["ready"] = d, True
        mine = [p for p in snap.positions if p.symbol == sym and p.side == side]
        if lad["live"] and waiting and not mine:                  # just sent and not on the exchange's list yet; once it is, its TP goes out at once
            return False
        beyond_tp = d * (px - lad["tp"])                          # > 0: price is past the target
        beyond_liq = -d * (px - lad["liq"]) if L > 1 else -1.0    # > 0: price is past the liquidation price
        if lad["live"] and not mine and not lad.get("gone"):     # missing once: look again before treating the trade as over
            try:
                again = [q for q in self.ex.snapshot().positions if q.symbol == sym and q.side == side]
            except Exception:
                again = None
            tp_ids = set(lad.get("tp_ids") or ([lad["tp_id"]] if lad.get("tp_id") else []))
            try:
                tp_rests = bool(tp_ids & {str(o.get("id") or "") for o in self.ex.open_orders([sym])})
            except Exception:
                tp_rests = False
            if again or again is None or tp_rests:              # back, unreadable, or its TP order still waits: not closed, or not sure yet
                if not again:
                    lad["gone"] = now
                    self.log("strategy", f"{s['name']}: {self.exn} did not list the {_pair(sym)} {side} just now"
                                         + (", but its TP order is still there" if tp_rests else "") + ". Nothing is cancelled; the bot looks again at the next check.")
                    return False
                mine = again
        if mine:
            lad.pop("gone", None)
        if lad["live"] and not mine:                              # the position is gone: target filled, liquidated, or closed elsewhere
            best = worst = px                                     # judged by where the price went since the bot last saw the position, not
            try:                                                  # by where it is now: the target order may have filled a while ago
                rng = getattr(self.ex, "price_range", lambda *a: None)(sym, lad.get("seen", lad["t0"]))
            except Exception:
                rng = None
            if rng:
                best, worst = (max(px, rng[1]), min(px, rng[0])) if d > 0 else (min(px, rng[0]), max(px, rng[1]))
            tol = 0.0005 if rng else 0.003
            if d * (best - lad["tp"]) >= -tol * lad["tp"]:
                how = "target"
            elif L > 1 and -d * (worst - lad["liq"]) >= -0.003 * lad["liq"]:
                how = "liquidated"
            else:
                how = "closed outside the bot"
            self._ladder_end(s, ss, lad, now, how, lad["tp"] if how == "target" else (lad["liq"] if how == "liquidated" else px), f["maker"] if how == "target" else self.cost_side)
            if not self.dry:
                self.ex.cancel_all_orders([sym])                  # re-entries that never filled must not open a new position
            return False
        if lad["live"] and mine:                                  # keep the resting orders in step with the position
            p = mine[0]
            lad["seen"] = now
            want = p.entry * (1 + d * lad["tpf"])
            gate = bool(s.get("dca_candle", True))                # one buy per 15-minute candle
            one = bool(s.get("dca_one", True)) or gate            # only the next DCA order rests on the exchange
            slot = int(now // 900)                                # the 15-minute candle now
            if lad.get("dca_wait") and now >= lad["dca_wait"]:   # a new candle: the DCA order that waited for it goes out now
                lad.pop("dca_wait")
                lad["order"] = None
            mark = [round(p.contracts, 8), round(want, 8), int(one)]
            if lad.get("order") != mark:
                value = p.contracts * p.contract_size * p.entry
                filled = self._sl_filled(lad, value)              # how many of the planned entries the position holds
                if filled > lad.get("rungs", 1):
                    lad["buy_slot"] = slot                        # a DCA filled since the last look: that was this candle's buy
                waiting = gate and lad.get("buy_slot") == slot    # bought in this candle already: the next DCA order waits for the next one
                if waiting and filled <= adds:
                    lad["dca_wait"] = (slot + 1) * 900 + 1
                self._sl_cancel(sym, lad, d)                      # its own TP and DCA orders only: your own orders on the pair stay
                tp_err = self._sl_tp(p, want, lad)                # None, or what the exchange answered when it would not take the TP order
                refused, missing, dca_err, held = [], [], None, False
                for k in range(filled, adds + 1):                 # the entries still to come: all of them, or only the next one
                    tag = tags[k] if k < len(tags) else ""
                    if tag == "hand":
                        continue                                  # a market add made by hand that the exchange has not shown yet: never sent again
                    if one and held and tag != "limit":
                        continue                                  # waits its turn: it goes out once the one before it has filled.
                                                                  # (A limit order you placed yourself on this pair is yours: always on the exchange.)
                    if waiting and tag != "limit":
                        held = True
                        continue                                  # one buy per 15-minute candle: it goes out when the next candle starts
                    size = lad["sizes"][k] if k > filled else min(lad["sizes"][k], sum(lad["sizes"][:k + 1]) - value)    # a part-filled one: only the rest
                    if gate and tag != "limit" and d * (px - lad["levels"][k - 1]) < 0:
                        lad["levels"][k - 1] = px                 # past its price already (after a candle's wait): it buys at the price now
                    if size >= MIN_ORDER_USDT:
                        try:
                            self._own(lad, self.ex.place_limit(sym, side, size, lad["levels"][k - 1]))
                        except ValueError as e:                   # too small for this market at that price: say so, do not retry every check
                            refused.append(f"DCA order {k} ({e})")
                            continue                              # and the one after it becomes the next
                        except ReadOnly:
                            raise
                        except Exception as e:                    # the exchange would not take it, or did not answer: the other orders still go out
                            missing.append(k)
                            dca_err = f"{type(e).__name__}: {str(e)[:160]}"
                        held = held or tag != "limit"             # the next DCA order is out (or is being retried by itself)
                self._sl_gap(s, lad, p, want, tp_err, missing, dca_err, now)
                if refused:
                    self._sl_block(s, ss, "Not every DCA order could be placed: " + "; ".join(refused) + ".")
                qty = p.contracts * p.contract_size               # book what the exchange actually filled
                fills = lad.setdefault("fills", [])
                if "order" not in lad and filled == 1 and fills:
                    fills[0]["price"] = p.entry                   # the price the exchange gave the entry, not the last price the bot saw
                byhand = False
                for k in range(max(lad["rungs"], 1), filled):     # each entry that filled since the last look, at its own order price
                    mine_k = k < len(tags) and bool(tags[k])
                    byhand |= mine_k
                    fills.append({"t": now, "price": lad["levels"][k - 1], "usdt": lad["sizes"][k], **({"hand": True} if mine_k else {})})
                if filled > lad["rungs"]:
                    what = "your manual order joined the trade" if byhand else f"DCA order {filled - 1}/{adds} filled"
                    self.log("strategy", f"{s['name']}: {what} on {_pair(sym)}. Avg. entry price {p.entry:,.6g} · TP {want:,.6g}.", alert=True)
                spent = qty * p.entry
                lad.update(order=mark, rungs=filled, last=lad["levels"][filled - 2] if filled >= 2 else lad["last"], avg=p.entry, tp=want, qty=qty, spent=spent,
                           cost=spent + lad["sizes"][0] * self.cost_side + max(0.0, spent - lad["sizes"][0]) * f["maker"] + lad.get("extra_fee", 0.0))
                lad["liq"] = p.entry * (1 - d * (1 / L - MMR)) if L > 1 else 0.0
                beyond_tp = d * (px - lad["tp"])                  # against the TP as it now stands, from the entry price the exchange gave
                sent = True
            elif (lad.get("tp_missing") or lad.get("dca_missing")) and now >= lad.get("retry_at", 0):
                value = p.contracts * p.contract_size * p.entry   # an order that did not go out is tried again by itself: nothing else is cancelled or redone
                filled = self._sl_filled(lad, value)
                had_tp = bool(lad.get("tp_missing"))
                tp_err = self._sl_tp(p, want, lad) if had_tp else None
                missing, dca_err = [], None
                for k in lad.get("dca_missing") or []:
                    if not filled <= k <= adds:
                        continue
                    if s.get("dca_candle", True) and lad.get("buy_slot") == int(now // 900):
                        missing.append(k)
                        continue                                  # one buy per 15-minute candle: tried again after it
                    size = lad["sizes"][k] if k > filled else min(lad["sizes"][k], sum(lad["sizes"][:k + 1]) - value)
                    if size >= MIN_ORDER_USDT:
                        try:
                            self._own(lad, self.ex.place_limit(sym, side, size, lad["levels"][k - 1]))
                        except ValueError:
                            pass
                        except ReadOnly:
                            raise
                        except Exception as e:
                            missing.append(k)
                            dca_err = f"{type(e).__name__}: {str(e)[:160]}"
                if had_tp and not tp_err:
                    self.log("strategy", f"{s['name']}: the TP order for {_pair(sym)} is on {self.exn} now, at {want:,.6g}.", alert=True)
                self._sl_gap(s, lad, p, want, tp_err, missing, dca_err, now)
                sent = True
            if not act:
                return sent                                   # paused: the resting orders stay on the exchange, nothing else is done
            if beyond_tp >= 0 or now - lad["t0"] >= s["ladder_hours"] * 3600:      # past the target with a remainder left, or out of time
                how = "target" if beyond_tp >= 0 else "time limit"
                self.ex.cancel_all_orders([sym])
                self.ex.reduce_position(p, p.contracts)
                st["pending"][sym] = now + 20
                self._ladder_end(s, ss, lad, now, how, lad["tp"] if how == "target" else px, f["maker"] if how == "target" else self.cost_side)
                return True
            if self._sl_maxloss(s, lad, px):                       # the loss after fees reached the strategy's max loss per trade
                self.ex.cancel_all_orders([sym])
                self.ex.reduce_position(p, p.contracts)
                st["pending"][sym] = now + 20
                self._ladder_end(s, ss, lad, now, "max loss", px, self.cost_side)
                return True
            if s.get("flip_on") and self._sl_flip(s, ss, lad, snap, now, px, trading):      # the signals turned and the trade is far enough in profit
                fl = ss.pop("flip")
                self.log("strategy", f"{s['name']}: the signals turned ({fl['what']}) on {_pair(sym)} and the {side} is "
                                     f"{fl['pnl']:+,.2f} USDT in profit after fees (min. {fl['min']:,.2f}). Closing it at market price; "
                                     f"the {'long' if fl['dir'] > 0 else 'short'} opens next if the signals still agree.", alert=True)
                self.ex.cancel_all_orders([sym])
                self.ex.reduce_position(p, p.contracts)
                st["pending"][sym] = now + 20
                self._ladder_end(s, ss, lad, now, "reversed", px, self.cost_side)
                return True
            return sent
        # ---- watch only (or no order could be sent): the same ladder on the bot's own books
        while lad["rungs"] <= adds and d * (px - lad["levels"][lad["rungs"] - 1]) <= 0:
            k = lad["rungs"]
            size, level = lad["sizes"][k], lad["levels"][k - 1]
            lad.update(rungs=k + 1, last=level, qty=lad["qty"] + size / level, spent=lad["spent"] + size, cost=lad["cost"] + size * (1 + f["maker"]))
            lad.setdefault("fills", []).append({"t": now, "price": level, "usdt": size})
            self._sl_levels(lad)
            self.log("strategy", f"{s['name']}: DCA order {k}/{adds} filled on {_pair(sym)}: {size:,.0f} USDT @ {level:,.6g}. Avg. entry price {lad['avg']:,.6g} · TP {lad['tp']:,.6g}.")
        beyond_tp = d * (px - lad["tp"])
        beyond_liq = -d * (px - lad["liq"]) if L > 1 else -1.0
        if beyond_liq >= 0:
            self._ladder_end(s, ss, lad, now, "liquidated", px, 0.0)
        elif beyond_tp >= 0:
            self._ladder_end(s, ss, lad, now, "target", lad["tp"], f["maker"])
        elif now - lad["t0"] >= s["ladder_hours"] * 3600:
            self._ladder_end(s, ss, lad, now, "time limit", px, self.cost_side)
        elif self._sl_maxloss(s, lad, px):
            self._ladder_end(s, ss, lad, now, "max loss", px, self.cost_side)
        elif s.get("flip_on") and act and self._sl_flip(s, ss, lad, snap, now, px, trading):
            ss.pop("flip", None)
            self._ladder_end(s, ss, lad, now, "reversed", px, self.cost_side)
        return False


    # ------------------------------------------------------------ grid: limit orders on every step of a price range
    def _grid_range(self, s, sym, px):
        """The grid's lowest and highest price: set by hand, or the lowest to highest close of the last grid_hours (15-minute
        candles up to 75 hours, hourly ones beyond that), with the price now included."""
        if not s["grid_auto"]:
            return float(s["grid_low"]), float(s["grid_high"])
        h = float(s["grid_hours"])
        if h * 4 <= 300:
            q = [x[1] for x in self.ex.closed_candles(sym, "15m", 300)][-int(h * 4):]
        else:
            q = [x[1] for x in self.ex.closed_candles(sym, "1h", 300)][-int(h):]
        if len(q) < min(24, h):
            return None
        return min(q + [px]), max(q + [px])

    @staticmethod
    def _grid_levels(lo, hi, n, spacing):
        if spacing == "arithmetic":
            return [lo + (hi - lo) * i / n for i in range(n + 1)]
        r = (hi / lo) ** (1 / n)
        return [lo * r ** i for i in range(n + 1)]

    def _grid_cs(self, sym):
        f = getattr(self.ex, "contract_size", None)
        return float(f(sym)) if f else 1.0

    def _grid_plan(self, s, sym, px, equity):
        """What a grid started now would be: its steps, which step holds which order, the leverage it may use, the amount per
        step, and why it cannot start (None when it can)."""
        rng = self._grid_range(s, sym, px)
        if not rng:
            return {"why": f"too few candles for {_pair(sym)} yet to set the auto range"}
        lo, hi = rng
        n = int(s["grid_count"])
        if not 0 < lo < hi:
            return {"why": "the range has no width"}
        lv = self._grid_levels(lo, hi, n, s["grid_spacing"])
        mode, cells = s["grid_mode"], []
        for i in range(n):
            b, a = lv[i], lv[i + 1]
            if mode == "long":
                side, full = "long", b >= px                      # wholly above the price: bought at the start, sold one step up
            elif mode == "short":
                side, full = "short", a <= px                     # wholly below: sold short at the start, bought back one step down
            elif a <= px:
                side, full = "long", False
            elif b >= px:
                side, full = "short", False
            else:
                continue                                          # neutral: the step the price is in has no order
            cells.append({"i": i, "side": side, "full": full, "c": 0, "oid": None, "op": px if full else None})
        if not cells:
            return {"why": "the price is outside the range"}
        gap_b, gap_t = lv[1] / lv[0] - 1, lv[-1] / lv[-2] - 1
        L_set = int(s["exchange_leverage"])
        L = L_set
        for side in ("long", "short"):                            # the leverage at which a grid filled all the way down (up) is still not liquidated
            mine = [c for c in cells if c["side"] == side]
            if not mine:
                continue
            prices = [px if c["full"] else (lv[c["i"]] if side == "long" else lv[c["i"] + 1]) for c in mine]
            avg = len(prices) / sum(1 / x for x in prices)
            need = (1 - lv[0] * (1 - gap_b) / avg) if side == "long" else (lv[-1] * (1 + gap_t) / avg - 1)
            L = min(L, int(1 / (max(need, 0.0) + MMR)))
        L = max(1, L)
        budget = s["risk_pct"] * equity
        per = budget * L / len(cells)
        cs = self._grid_cs(sym)
        for c in cells:
            op = px if c["full"] else (lv[c["i"]] if c["side"] == "long" else lv[c["i"] + 1])
            c["c"] = math.floor(per / (op * cs) + 1e-9)
        f = getattr(self.ex, "min_usdt", None)
        low = max(MIN_ORDER_USDT, f(sym, hi) if f else 0.0)
        step = (hi / lo) ** (1 / n) - 1 if s["grid_spacing"] == "geometric" else (hi - lo) / n / hi
        fee = 2 * self.cfg["fees"]["maker"]
        why = None
        if per < low or min(c["c"] for c in cells) <= 0:
            pct = math.ceil(1000 * low * len(cells) / L / equity) / 10 if equity > 0 else 0
            why = (f"Each grid order would be {per:,.0f} USDT; the min. order size for {_pair(sym)} on {self.exn} is {low:,.0f} USDT. "
                   f"Use fewer grids, or a margin budget of at least {pct:g}% at {L}x.")
        elif step <= fee:
            why = f"Each step ({step:.3%}) is not wider than the two maker fees ({fee:.3%}): use fewer grids or a wider range."
        return {"lo": lo, "hi": hi, "levels": lv, "cells": cells, "L": L, "L_set": L_set, "budget": budget, "per": per, "step": step,
                "net": step - fee, "why": why}

    def _grid_order(self, sym, c, lv, cs):
        """Places the order a step needs now: an empty step waits to open (long: buy at its lower price; short: sell at its upper
        price), a full one waits to close one step further (long: sell at the upper price; short: buy back at the lower)."""
        long = c["side"] == "long"
        price = (lv[c["i"] + 1] if long else lv[c["i"]]) if c["full"] else (lv[c["i"]] if long else lv[c["i"] + 1])
        usdt = c["c"] * cs * price * (1 + 1e-6)
        if c["full"]:
            r = self.ex.place_order(sym, c["side"], usdt, "limit", price, reduce=True, max_contracts=c["c"])
        else:
            r = self.ex.place_limit(sym, c["side"], usdt, price)
        c["oid"], c["at"] = str((r or {}).get("id") or ""), price
        return price

    def _grid_filled(self, sym, oid):
        f = getattr(self.ex, "order_filled", None)
        if not f:
            return None
        try:
            return f(sym, oid)
        except Exception:
            return None

    def _grid_trend(self, sym):
        """True while the last two 15-minute closes are both outside their Bollinger Bands (20, 2) on the same side."""
        q = [x[1] for x in self.ex.closed_candles(sym, "15m", 60)]
        if len(q) < 22:
            return False
        out = []
        for k in (len(q) - 1, len(q) - 2):
            w = q[k - 19:k + 1]
            m = sum(w) / 20
            sd = (sum((x - m) ** 2 for x in w) / 20) ** 0.5
            out.append(1 if q[k] > m + 2 * sd else (-1 if q[k] < m - 2 * sd else 0))
        return out[0] != 0 and out[0] == out[1]

    def _grid_book(self, gr, px, maker):
        """The grid on the bot's books (signals only, or read-only): a step fills when the price crosses its order."""
        lv, moved = gr["levels"], True
        while moved:
            moved = False
            for c in gr["cells"]:
                long, b, a = c["side"] == "long", lv[c["i"]], lv[c["i"] + 1]
                if not c["full"] and ((long and px <= b) or (not long and px >= a)):
                    c["full"], c["op"], moved = True, (b if long else a), True
                elif c["full"] and ((long and px >= a) or (not long and px <= b)):
                    c["full"], moved = False, True
                    q, op = c["c"] * gr["cs"], c.get("op") or (b if long else a)
                    gr["rounds"] += 1
                    gr["profit"] += q * ((a - op) if long else (op - b))
                    gr["fees"] += q * ((a if long else b) + op) * maker

    def _grid(self, s, snap, now, act):
        """One grid per strategy. Started when the strategy trades and its pair is free; then each check: steps whose order
        filled get the next order, the grid pauses or closes outside its range (per grid_exit) and in a trend (grid_trend_pause),
        and it stops if the position no longer matches the steps it holds. True = an order went out."""
        st, sym, ss = self.st, s["symbol"], self._ss(s)
        if ss["ready"] and now - ss["checked"] < min(max(s["refresh_seconds"], 0), 30):
            return False
        ss["checked"], ss["ready"] = now, True
        px = self.ex.last_price(sym)
        ss["last_close"] = px
        maker = self.cfg["fees"]["maker"]
        gr = ss.get("grid")
        if gr and gr.get("status") == "stopped":
            if gr.get("restart_at") and now >= gr["restart_at"]:
                ss.pop("grid", None)                          # an auto-range grid starts again on a new range
                gr = None
            else:
                return False
        trading = act and s["trade"] and not self.dry and now >= st["cooldown_until"]
        watch = not s["trade"] or self.dry
        if gr is None:                                        # ---- start a grid
            if not watch and not trading:
                return False
            plan = self._grid_plan(s, sym, px, snap.equity)
            ss["plan"] = {k: plan.get(k) for k in ("lo", "hi", "L", "L_set", "per", "step", "net", "why")}
            if plan["why"]:
                return self._sl_block(s, ss, plan["why"]) if not watch else False
            cs = self._grid_cs(sym)
            sides = sorted({c["side"] for c in plan["cells"]})
            first = {side: sum(c["c"] for c in plan["cells"] if c["side"] == side and c["full"]) for side in sides}
            if not watch:
                g = self.S["guard"]
                room = g["max_account_leverage"] * snap.equity - sum(p.notional for p in snap.positions)
                if st["pending"].get(sym, 0) > now:
                    return False
                if plan["budget"] * plan["L"] > room + 1e-6:
                    return self._sl_block(s, ss, f"The whole grid ({plan['budget'] * plan['L']:,.0f} USDT) does not fit under the max total position size right now ({max(room, 0):,.0f} USDT left).")
                if [p for p in snap.positions if p.symbol == sym]:
                    return self._sl_block(s, ss, f"A position is already open on {_pair(sym)}. The grid starts after it is closed.")
                if sym in st.get("watch", {}) and any(o["symbol"] == sym for o in self.orders):
                    return self._sl_block(s, ss, f"A manual order is open on {_pair(sym)}. The grid starts after it fills or is cancelled.")
                try:
                    self.ex.prepare_symbol(sym, plan["L"])
                    for side, k in first.items():
                        if k > 0:                                 # long (short) grid: the steps above (below) the price are bought (sold) now
                            self.ex.open_position(sym, side, k * cs * px * (1 + 2e-6), 0.0)
                except ValueError as e:
                    return self._sl_block(s, ss, f"The grid's first order was rejected: {e}.")
                st["pending"][sym] = now + 5
                ss["block"] = None
            gr = ss["grid"] = {"live": not watch, "t0": now, "levels": plan["levels"], "cells": plan["cells"], "L": plan["L"], "budget": plan["budget"],
                               "per": plan["per"], "cs": cs, "sides": sides, "step": plan["step"], "net": plan["net"], "p0": px, "status": "running",
                               "rounds": 0, "profit": 0.0, "fees": sum(first.values()) * cs * px * self.cost_side, "mism": 0, "mode": s["grid_mode"]}
            self.log("strategy", f"{s['name']}: grid started on {_pair(sym)}: {plan['lo']:,.6g} to {plan['hi']:,.6g}, {int(s['grid_count'])} grids "
                                 f"({s['grid_spacing']}, {plan['step']:.2%} a step, {plan['net']:.2%} after fees), {plan['per']:,.0f} USDT an order at {plan['L']}x, "
                                 f"{s['grid_mode']}" + (f" (lowered from {plan['L_set']}x so a grid filled to its end is not liquidated)" if plan["L"] < plan["L_set"] else "")
                                 + ("." if gr["live"] else ". Signals only, no orders."), alert=gr["live"])
            if not gr["live"]:
                return False
            return True
        lv, cs = gr["levels"], gr["cs"]
        gap_b, gap_t = lv[1] / lv[0] - 1, lv[-1] / lv[-2] - 1
        out = px < lv[0] * (1 - 0.5 * gap_b) or px > lv[-1] * (1 + 0.5 * gap_t)
        inside = lv[0] <= px <= lv[-1]
        if not gr["live"]:                                    # ---- on the books
            if gr["status"] == "running":
                self._grid_book(gr, px, maker)
            if out and s["grid_exit"] != "keep" and gr["status"] == "running":
                if s["grid_exit"] == "close":
                    self._grid_stop(s, ss, gr, now, "left its range", closed=[], restart=bool(s["grid_auto"]))
                else:
                    gr["status"] = "paused-range"
            elif inside and gr["status"] == "paused-range":
                gr["status"] = "running"
            return False
        if st["pending"].get(sym, 0) > now:
            return False
        sent = False                                          # ---- live: fills first
        try:
            open_ids = {str(o.get("id")) for o in self.ex.open_orders([sym])}
        except Exception:
            return False
        def settle(c, done):
            if done:
                b, a = lv[c["i"]], lv[c["i"] + 1]
                long = c["side"] == "long"
                if c["full"]:                                 # a step closed: one round trip earned
                    q, op = c["c"] * cs, c.get("op") or (b if long else a)
                    gr["rounds"] += 1
                    gr["profit"] += q * ((a - op) if long else (op - b))
                    gr["fees"] += q * ((a if long else b) + op) * maker
                else:
                    c["op"] = b if long else a
                c["full"] = not c["full"]
            c["oid"] = None                                   # filled: the next order goes out; cancelled elsewhere: placed again
            c.pop("gone", None)

        unknown = []
        for c in gr["cells"]:
            if not c.get("oid") or c["oid"] in open_ids:
                c.pop("gone", None)
                continue
            done = self._grid_filled(sym, c["oid"])
            if done is None:                                  # not known yet: after 3 checks the position decides (below)
                c["gone"] = c.get("gone", 0) + 1
                if c["gone"] >= 3:
                    unknown.append(c)
                continue
            settle(c, done)
        mine = {p.side: p for p in snap.positions if p.symbol == sym}
        for side in gr["sides"]:                              # an order gone with no answer from the exchange: filled if the position moved by it
            want = sum(c["c"] for c in gr["cells"] if c["side"] == side and c["full"]) * cs
            have = mine[side].contracts * mine[side].contract_size if side in mine else 0.0
            for c in [u for u in unknown if u["side"] == side]:
                q = c["c"] * cs
                if not c["full"] and have - want >= 0.5 * q:
                    settle(c, True)
                    want += q
                elif c["full"] and want - have >= 0.5 * q:
                    settle(c, True)
                    want -= q
                else:
                    settle(c, False)
        off = 0.0                                             # does the position match the steps the grid holds?
        for side in gr["sides"]:
            want = sum(c["c"] for c in gr["cells"] if c["side"] == side and c["full"]) * cs
            have = mine[side].contracts * mine[side].contract_size if side in mine else 0.0
            off = max(off, abs(have - want) / max(min(c["c"] for c in gr["cells"]) * cs, 1e-12))
        waiting = any(c.get("gone") for c in gr["cells"])   # an order whose fate is not known yet explains a gap for now
        gr["mism"] = (gr["mism"] + (not waiting)) if off > 0.5 else 0
        if gr["mism"] >= 3:
            self._grid_cancel(sym, gr)
            self._grid_stop(s, ss, gr, now, "out of step", closed=[], restart=False, held=list(mine.values()))
            self.log("error", f"{s['name']}: the {_pair(sym)} position no longer matches the steps the grid holds (closed or changed outside the grid). "
                              f"The grid's orders are cancelled and the grid is stopped; the position stays open. Edit the strategy to start a new grid.", alert=True)
            return True
        if out and s["grid_exit"] != "keep":                  # ---- outside the range
            if s["grid_exit"] == "close":
                self._grid_cancel(sym, gr)
                held = [p for p in mine.values()]
                for p in held:
                    self.ex.reduce_position(p, p.contracts)
                st["pending"][sym] = now + 20
                self._grid_stop(s, ss, gr, now, "left its range", closed=held, restart=bool(s["grid_auto"]))
                return True
            if gr["status"] != "paused-range":
                self._grid_cancel(sym, gr)
                gr["status"] = "paused-range"
                self.log("strategy", f"{s['name']}: {_pair(sym)} left the grid's range ({lv[0]:,.6g} to {lv[-1]:,.6g}) at {px:,.6g}. Orders cancelled, "
                                     f"the position stays; the grid starts again when the price is back in the range.", alert=True)
            return True
        if gr["status"] == "paused-range":
            if not inside:
                return False
            gr["status"] = "running"
            self.log("strategy", f"{s['name']}: {_pair(sym)} is back in the grid's range at {px:,.6g}. Its orders are placed again.", alert=True)
        trend = bool(s["grid_trend_pause"]) and self._grid_trend(sym)
        if trend and gr["status"] == "running":               # ---- a trend: opening orders come off, closing orders stay
            for c in gr["cells"]:
                if not c["full"] and c.get("oid"):
                    try:
                        self.ex.cancel_order(sym, c["oid"])
                        c["oid"] = None
                    except Exception:
                        pass                                  # filled meanwhile: seen as a fill next check
            gr["status"] = "paused-trend"
            self.log("strategy", f"{s['name']}: {_pair(sym)} broke out of its Bollinger Bands: no new grid orders until it settles. Take-profit orders stay.")
            sent = True
        elif not trend and gr["status"] == "paused-trend":
            gr["status"] = "running"
            self.log("strategy", f"{s['name']}: {_pair(sym)} settled back inside its Bollinger Bands: the grid's orders are placed again.")
        errs = []
        for c in gr["cells"]:                                 # ---- every step without an order gets one
            if c.get("oid"):
                continue
            if not c["full"] and gr["status"] != "running":
                continue                                      # opening orders wait out a trend
            if c["full"] and c["side"] not in mine:
                continue                                      # its position is not visible yet
            try:
                self._grid_order(sym, c, lv, cs)
                sent = True
            except ReadOnly:
                raise
            except Exception as e:
                errs.append(f"{type(e).__name__}: {str(e)[:120]}")
        if errs and self._once(f"griderr:{s['id']}", 900):
            self.log("error", f"{s['name']}: {self.exn} did not take {len(errs)} grid order(s) on {_pair(sym)}: {errs[0]}. They are tried again at the next check.", alert=True)
        return sent

    def _grid_stop(self, s, ss, gr, now, why, closed, restart, held=None):
        """A grid ends: what it earned on finished steps, less fees, plus what closing its position made (closed = the positions
        closed just now, before closing). Filed in the history as one entry. `held` = positions it leaves open: they are
        followed like a manual position, and when they close, that result is added to this same entry."""
        maker = self.cfg["fees"]["maker"]
        held = [p for p in (held or []) if gr["live"]]
        pnl = gr["profit"] - gr["fees"]
        for p in closed:
            pnl += p.upnl - p.notional * self.cost_side
        if not gr["live"]:                                    # on the books: what its open steps come to at the price now
            px = self.ex.last_price(s["symbol"])
            for c in gr["cells"]:
                if c["full"] and c.get("op"):
                    q = c["c"] * gr["cs"]
                    pnl += q * ((px - c["op"]) if c["side"] == "long" else (c["op"] - px)) - q * px * self.cost_side
        gr.update(status="stopped", restart_at=(now + max(0.0, float(s["cooldown_minutes"])) * 60) if restart else None, result=pnl, t1=now)
        for c in gr["cells"]:
            c["oid"] = None
        self.st.setdefault("trades", []).append({
            "id": f"{int(now * 1000)}{s['id']}", "t0": gr["t0"], "t1": now, "symbol": s["symbol"], "rule": s["name"], "dir": 0, "live": gr["live"],
            "how": "grid", "usdt": pnl, "result": pnl / gr["budget"] if gr["budget"] else 0.0, "budget": gr["budget"], "L": gr["L"],
            "entries": gr["rounds"], "fills": [], "first": gr.get("p0"), "avg": None, "out": None, "fees": gr["fees"] + sum(p.notional * self.cost_side for p in closed),
            "grid": {"rounds": gr["rounds"], "lo": gr["levels"][0], "hi": gr["levels"][-1], "why": why, "steps": gr["profit"] - gr["fees"],
                     "closed": sum(p.upnl - p.notional * self.cost_side for p in closed),
                     "held": [{"side": p.side, "usdt": p.notional, "upnl": p.upnl} for p in held] or None}})
        tid = self.st["trades"][-1]["id"]
        del self.st["trades"][:-500]
        hand = self.st.setdefault("hand", {})
        for p in held:                                        # what it leaves open: followed until it closes, then added to this entry
            hand[f"{p.symbol}|{p.side}"] = {"t0": gr["t0"], "symbol": p.symbol, "side": p.side, "first": p.entry, "fills": [], "banked": 0.0, "n": 1,
                                            "known": False, "tp": None, "sl": None, "qty": p.contracts * p.contract_size, "avg": p.entry,
                                            "L": p.leverage or gr["L"], "margin": p.margin, "seen": now, "grid_trade": tid, "rule": s["name"],
                                            "sid": s["id"], "fee_in_rate": maker}
        ls = ss.setdefault("lstat", {"n": 0, "won": 0, "sum": 0.0, "sale": 0, "time": 0, "liq": 0, "other": 0, "recent": []})
        self._ls_split(ls)
        b = ls["real" if gr["live"] else "book"]
        b["n"], b["won"], b["usdt"] = b["n"] + 1, b["won"] + (pnl > 0), b["usdt"] + pnl
        ls["n"], ls["won"] = ls["n"] + 1, ls["won"] + (pnl > 0)
        if gr["live"]:
            self._exit_mark(s["symbol"], 0, now)
        then = (f" A new grid starts on a new range in {float(s['cooldown_minutes']):g} min." if restart else
                " Edit the strategy to start a new grid." if why in ("left its range", "out of step") else "")
        hold = "".join(f" It still holds a {p.side} of {p.notional:,.0f} USDT ({p.upnl:+,.2f} USDT at the price now, not in the result yet): "
                       f"it stays open as your position, and when it is closed its result is added to this grid's." for p in held)
        self.log("strategy", f"{s['name']}: grid on {_pair(s['symbol'])} stopped ({why}) after {gr['rounds']} round trip(s) and {(now - gr['t0']) / 3600:.1f} h. "
                             f"Result {pnl:+,.2f} USDT after fees{'' if gr['live'] else ' (signals only, no orders)'}.{hold}{then}", alert=gr["live"])

    @staticmethod
    def _grid_card(gr, px):
        """What the strategy's card shows of its grid."""
        if not gr:
            return None
        lv, cells = gr["levels"], gr["cells"]
        full = [c for c in cells if c["full"]]
        buys = [lv[c["i"]] for c in cells if (c["side"] == "long") != c["full"]]
        sells = [lv[c["i"] + 1] for c in cells if (c["side"] == "long") == c["full"]]
        nb = max([x for x in buys if px is None or x <= px * 1.000001] or [None], key=lambda x: -1e18 if x is None else x)
        ns = min([x for x in sells if px is None or x >= px * 0.999999] or [None], key=lambda x: 1e18 if x is None else x)
        held = {}
        for c in full:                                        # the open steps: their size and what they come to at the price now
            q, op = c["c"] * gr["cs"], c.get("op") or lv[c["i"]]
            h = held.setdefault(c["side"], {"side": c["side"], "usdt": 0.0, "upnl": 0.0})
            h["usdt"] += q * op
            if px:
                h["upnl"] += q * ((px - op) if c["side"] == "long" else (op - px))
        return {"held": list(held.values()), "live": gr["live"], "status": gr["status"], "lo": lv[0], "hi": lv[-1], "n": len(lv) - 1, "cells": len(cells), "full": len(full),
                "per": gr["per"], "L": gr["L"], "budget": gr["budget"], "step": gr["step"], "net": gr["net"], "rounds": gr["rounds"],
                "profit": gr["profit"], "fees": gr["fees"], "t0": gr["t0"], "mode": gr.get("mode"), "next_buy": nb, "next_sell": ns,
                "restart_at": gr.get("restart_at"), "result": gr.get("result")}

    def _grid_release(self, s):
        """A grid whose rule is changed, switched off or deleted: its orders come off; what it holds stays as your position."""
        ss = self.st["strat"].get(s["id"]) or {}
        gr = ss.get("grid")
        if not gr or not gr.get("live") or gr.get("status") == "stopped" or self.dry:
            ss.pop("grid", None)
            return ""
        self._grid_cancel(s["symbol"], gr)
        held = [p for p in self.ex.snapshot().positions if p.symbol == s["symbol"] and p.side in gr.get("sides", ())]
        self._grid_stop(s, ss, gr, self.clock(), "changed or switched off", closed=[], restart=False, held=held)
        ss.pop("grid", None)
        return "; its grid orders were cancelled" + ("; the position it holds stays open until you close it, and closing it is added to the grid's result" if held else "")

    def _grid_cancel(self, sym, gr):
        """The grid's own resting orders off the exchange, by id; orders you placed yourself on the pair stay."""
        for c in gr["cells"]:
            if c.get("oid"):
                try:
                    self.ex.cancel_order(sym, c["oid"])
                except ReadOnly:
                    raise
                except Exception:
                    pass                                      # filled or gone meanwhile
                c["oid"] = None

    # ------------------------------------------------------------ signals board: which standard signals are on, per market
    def _board(self, now):
        syms = list(dict.fromkeys(s["symbol"] for s in self.S["strategies"] if s["enabled"]))
        self.board = {k: v for k, v in getattr(self, "board", {}).items() if k in syms}
        for sym in syms:
            if not self._q.empty():                           # a command is waiting: the rest of the board can wait for the next check
                self.yielded = True
                return
            if now - self.board.get(sym, {}).get("t", 0) < 300:
                continue
            try:
                d, h4, h1 = (([c[1] for c in self.ex.closed_candles(sym, tf, 120)]) for tf in ("1d", "4h", "1h"))
                m1 = [c[1] for c in self.ex.closed_candles(sym, "1m", 65)]
                P = {"long_only": False}
                move = strat.drop_move(m1, 60)
                rows = [("Trend, daily", strat.ema_trend(d, 10, 30, False)), ("Trend, 4 h", strat.ema_trend(h4, 10, 30, False)),
                        ("MACD, 4 h", strat.macd(h4, 12, 26, 9, False)), ("Breakout, 4 h", strat.breakout(h4, 55, 20, False)),
                        ("RSI swing, 1 h", strat.rsi(h1, 14, 30.0, 50.0, False)), ("Bollinger, 1 h", strat.bollinger(h1, 20, 2.0, False)),
                        ("Bounce after a 3% fall", 1 if move is not None and move <= -0.03 else 0)]
                pic = self.market.picture(mkt.coin_of(sym)) if self.market else None
                share = ((pic or {}).get("spot") or {}).get("buy_pct", {}).get("1h")
                if share is not None:
                    rows.append(("Spot buyers, 1 h", 1 if share >= 0.52 else (-1 if share <= 0.48 else 0)))
                self.board[sym] = {"t": now, "symbol": sym, "rows": rows, "up": sum(v > 0 for _, v in rows), "down": sum(v < 0 for _, v in rows),
                                   "price": m1[-1] if m1 else None, "move": move}
            except Exception as e:
                self.board[sym] = {"t": now, "symbol": sym, "rows": [], "up": 0, "down": 0, "error": f"{type(e).__name__}: {str(e)[:80]}"}

    def _strategy(self, s, snap, now, act=True):
        """Updates the signal and its scoreboard. Sends an order when `act` and the strategy trades. True = order sent."""
        if s["kind"] == "ladder":
            return self._ladder(s, snap, now, act)
        if s["kind"] in SLAD:
            return self._sladder(s, snap, now, act)
        if s["kind"] == "grid":
            return self._grid(s, snap, now, act)
        st, sym = self.st, s["symbol"]
        ss = self._ss(s)
        if not self._signal(s, ss, now):
            return False
        self._score(s, ss, now)
        if not act or not s["trade"] or st["pending"].get(sym, 0) > now:
            return False
        tgt = 0 if now < st["cooldown_until"] else ss["target"]
        mine = [p for p in snap.positions if p.symbol == sym]
        sides = {p.side for p in mine}
        if len(sides) > 1:
            if self._once(f"conflict:{sym}", 3600):
                self.log("strategy", f"{_pair(sym)} has both a long and a short open; {s['name']} stands aside until one is closed.", alert=True)
            return False
        cur = 0 if not mine else (1 if "long" in sides else -1)
        if mine and not ss.get("live") and not self.dry:      # a position this rule did not open is yours (placed by hand): the rule leaves it alone
            if self._once(f"aside:{s['id']}", 6 * 3600):
                self.log("strategy", f"{s['name']}: {_pair(sym)} has a manual position. The strategy stands aside until it is closed.")
            return False
        if ss.get("live") and cur == 0:                       # the bot opened it and it is gone without the bot closing it
            self.log("strategy", f"{s['name']}: its {_pair(sym)} position is closed (SL, liquidation, or closed on the exchange). "
                                 f"Waiting for the next signal before opening again.", alert=True)
            ss["blocked"], ss["live"] = ss["live"], 0
        if ss.get("blocked") and ss["blocked"] != ss["target"]:
            ss["blocked"] = 0                                 # the signal has changed: the next entry is a new trade
        if mine and ss.get("want_lev") and mine[0].leverage and abs(mine[0].leverage - ss["want_lev"]) >= 1 and self._once(f"lev:{sym}", 6 * 3600):
            self.log("strategy", f"{s['name']}: {self.exn} shows the {_pair(sym)} position at {mine[0].leverage:g}x but the bot set {ss['want_lev']}x. "
                                 f"Set the leverage for this pair in the {self.exn} app while it has no position.", alert=True)
        if cur == tgt:
            return False
        if cur != 0:
            p = mine[0]
            msg = f"{s['name']}: exit signal on {_pair(sym)}. Close {p.side} {p.notional:,.0f} USDT at market price"
            if self.dry:
                if self._once(f"dry:exit:{s['id']}:{ss['candle']}", 6 * 3600):
                    self.log("strategy", "[read-only] " + msg)
                return False
            self.ex.reduce_position(p, p.contracts)
            self.ex.cancel_all_orders([sym])                  # clears the stop that was attached to it
            st["pending"][sym], ss["live"] = now + 45, 0
            self.log("strategy", msg, alert=True)
            return True
        if ss.get("blocked") == tgt:
            return False
        g = self.S["guard"]
        used = sum(p.notional for p in snap.positions)
        room = min(g["max_account_leverage"] * snap.equity - used, g["max_position_leverage"] * snap.equity)
        if s["size_mode"] == "auto":
            L = ss.get("lev") or self._leverage(s, ss)[0]
            strength = max(0.0, min(1.0, ss.get("strength", 1.0)))
            margin = min(s["risk_pct"] * strength * snap.equity, 0.9 * snap.available)
            size = min(L * margin, s["leverage"] * snap.equity, room)
            stop = 0.85 * (1 / L - MMR) if L > 1 else s["outage_stop_pct"]      # closes just before the liquidation price
            how = f"{L}x, margin {size / L:,.0f} USDT ({size / L / snap.equity:.1%} of equity)"
        else:
            L, stop = int(s["exchange_leverage"]), s["outage_stop_pct"]
            size = min(s["leverage"] * snap.equity, room, 0.95 * L * snap.available)
            how = f"{size / snap.equity:.2f}x equity"
        if size < MIN_ORDER_USDT:
            return False
        side = "long" if tgt > 0 else "short"
        msg = f"{s['name']}: entry signal on {_pair(sym)}. Open {side} {size:,.0f} USDT, {how}"
        if stop > 0:
            msg += f", SL {stop:.1%} from entry"
        if self.dry:
            if self._once(f"dry:entry:{s['id']}:{ss['candle']}", 6 * 3600):
                self.log("strategy", "[read-only] " + msg)
            return False
        self.ex.prepare_symbol(sym, L)
        self.ex.open_position(sym, side, size, stop)
        st["pending"][sym] = now + 45
        ss.update(live=tgt, want_lev=L)
        self.log("strategy", msg, alert=True)
        return True

    # ------------------------------------------------------------ commands from the control app
    def submit(self, name, args, wait=20.0):
        """Called from the web thread. The command runs on the bot's own thread, which gives way to it between two rules.
        If it still has not run when the wait is over, it stays queued and the app is told exactly that."""
        box = {"done": threading.Event(), "late": False,
               "result": {"ok": True, "queued": True, "msg": "Sent. The bot is busy and will apply it in a few seconds."}}
        self._q.put((name, args or {}, box))
        self.poke.set()
        if not box["done"].wait(wait):
            box["late"] = True
        return box["result"]

    def drain(self):
        ran = 0
        while True:
            try:
                name, args, box = self._q.get_nowait()
            except queue.Empty:
                return ran
            box["result"] = self.command(name, args)
            if box.get("late") and not box["result"].get("ok"):   # nobody is waiting for the answer any more: put the failure where it is seen
                self.log("error", f"A change sent from the app could not be applied: {box['result'].get('msg', '')[:200]}")
            box["done"].set()
            ran += 1

    def command(self, name, args):
        fn = getattr(self, "_c_" + name, None)
        if fn is None:
            return {"ok": False, "msg": f"unknown command: {name}"}
        try:
            msg = fn(args or {})
            if msg and name == "order" and self.S.get("off"):
                msg += ". The bot is off: it does nothing further with this until it is turned on"
            elif msg and name == "order" and self.S.get("advisor"):
                msg += ". Advisor is on: the bot does nothing further with this until Advisor is turned off"
            if msg:
                self.log("control", msg)
            ok = True
        except Exception as e:
            ok, msg = False, str(e).replace("settings problems:\n  - ", "").replace("\n  - ", "; ")
        try:
            self._publish(self.ex.snapshot(), self.clock())
        except Exception:
            pass
        self.save()
        return {"ok": ok, "msg": msg}

    def _writes(self):
        if self.dry:
            raise ValueError("read-only mode: no orders are placed")

    def _c_note(self, a):
        """Internal (not reachable from the app's command list): lets the web thread write to the log safely."""
        self.log("security", str(a.get("msg", ""))[:200], alert=bool(a.get("alert")))

    def _on(self):
        if self.S.get("off"):
            raise ValueError("the bot is off. Turn it on first (Turn the bot on, at the top of the app)")
        if self.S.get("advisor"):
            raise ValueError("Advisor is on: the bot places no orders. Turn Advisor off first")

    SIG_GAP = 30 * 60          # Advisor: the same side is not sent again for one strategy within 30 minutes

    def _advise(self, s, now, send=True):
        """Advisor: read the strategy's seven fast signals and send a message each time they come to agree on a side
        (long or short, whatever the strategy trades). The same side again only after the agreement broke and at least
        SIG_GAP later; the other side at once. Nothing is placed. With send=False (Advisor off) the signal only goes on the
        scorecard: no message, and nothing on the strategy's card changes. A signal the strategy's range filter holds back is not
        sent either (it is, later, if the signals still agree once the price is back inside the range); the scorecard follows it
        apart from the others, so it shows whether the filter helps."""
        sym, ss = s["symbol"], self._ss(s)
        was = ss.get("adv_t", -1e18)
        if now - was < 30 and int((now - SETTLE) // 300) <= int((was - SETTLE) // 300):       # every 30 seconds, and right after a 5-minute candle closes
            return
        ss["adv_t"] = now
        fs = self._fast(sym, now)
        if not fs:
            return
        if fs.get("late"):
            ss.pop("adv_t")                                       # the new candle is not there yet: look again at the next check
            return
        rows = fs["rows"]
        if send:
            ss.update(fast={"rows": fs["rows"], "up": fs["up"], "down": fs["down"], "unit": fs["unit"]}, ready=True)
        if not fs["fresh"]:
            return
        px = self.ex.last_price(sym)
        if s["kind"] == "range_reversal":
            en = self._entry({**s, "long_only": False}, sym, fs, px)
            rows = en["rows"]
            if send:
                ss["fast"].update(rows=en["rows"], up=en["up"], down=en["down"])
            d = en["d"]
        else:
            need = int(s["fast_agree"])
            d = 1 if fs["up"] >= need else (-1 if fs["down"] >= need else 0)
        held = self._range_ok(s, ss if send else {}, fs, px, d) != d
        sa = ss.setdefault("salert" if send else "strack", {"on": 0, "dir": 0, "t": -1e18})
        back = ss.setdefault("sheld", {"on": 0, "dir": 0, "t": -1e18})
        if held:
            if sa["on"] == d:
                return                                            # the same agreement gave its signal before the price got here
            sa["on"], sa, send = 0, back, False                   # once the price is back inside the range with the signals still agreeing, it is a signal
        elif back["on"] != d:
            back["on"] = 0
        was, sa["on"] = sa["on"], d
        if d == 0 or d == was or (d == sa["dir"] and now - sa["t"] < self.SIG_GAP):
            return
        sa.update(dir=d, t=now, px=px)
        if send:
            sg = self.st.setdefault("sig_times", [])
            sg.append(now)
            del sg[:-500]
        q = [x[1] for x in self.ex.closed_candles(sym, "15m", 300)][-96:] + [px]
        lo, hi = min(q), max(q)
        at = (px - lo) / (hi - lo) if hi > lo else 0.5
        where = "near the top" if at >= 0.8 else "near the bottom" if at <= 0.2 else "mid-range"
        votes = sum(1 for _, v in rows if v and (v > 0) == (d > 0))
        if self.on_signal:                                        # the scorecard follows it from here
            try:
                self.on_signal(t=now, symbol=sym, d=d, px=px, name=s["name"], kind=s["kind"], votes=votes, of=len(rows), at=round(at, 4), sent=send, held=bool(held))
            except Exception:
                pass
        if not send:
            return
        against = [n for n, v in rows if v and (v > 0) != (d > 0)]
        flat = [n for n, v in rows if not v]
        what = (f"range reversal ({votes} of 3 agree)" if s["kind"] == "range_reversal" else f"{votes} of 7 signals agree")
        side = "long" if d > 0 else "short"
        self.log("signal", f"{_pair(sym)} {side.upper()}: {what}. Price {px:,.6g}. "
                           f"24 h range {lo:,.6g} to {hi:,.6g}: price at {at:.0%} of it, {where}."
                           + (f" Against: {', '.join(against)}." if against else "") + (f" Neutral: {', '.join(flat)}." if flat else "")
                           + f" ({s['name']}. Advisor: no order placed.)", alert=True,
                 actions=[(f"Open {side}", f"order={sym}&side={side}"), ("Open the app", "")])

    def _c_advisor_on(self, a):
        """Advisor: the bot reads only. No strategy trades, no order is placed, moved or cancelled, and the account TP, the
        trailing stop and the position limits do not act; each signal ladder's signals go to your phone. Kept across restarts."""
        if self.S.get("advisor"):
            raise ValueError("Advisor is already on")
        self.S["advisor"] = True
        for s in self.S["strategies"]:
            self._ss(s).pop("salert", None)                       # signals already agreeing now are sent at the first check
            self._ss(s).pop("adv_t", None)
        if self.notify:
            try:
                self.notify("control", "Advisor is ON: the bot sends the signals and places no orders.")
            except Exception:
                pass
        return "Advisor is ON: the bot reads the signals and messages you each time a strategy's signals agree. It places, moves and cancels no orders"

    def _c_advisor_off(self, a):
        if not self.S.get("advisor"):
            raise ValueError("Advisor is already off")
        self.S["advisor"] = False
        self.st["floor_fresh"] = True
        if self.notify:
            try:
                self.notify("control", "Advisor is OFF: the bot trades again.")
            except Exception:
                pass
        return ("Advisor is OFF: the bot trades again from its next check" + (". Strategies are still paused until you press Resume" if self.S["paused"] else "")
                + (". The bot itself is still off" if self.S.get("off") else ""))

    def _c_bot_off(self, a):
        """The master switch. Off: the bot's checks only read the account. No strategy runs, no order is placed, moved or
        cancelled, and the account TP, the trailing stop and the position limits do not act. Kept across restarts."""
        if self.S.get("off"):
            raise ValueError("the bot is already off")
        self.S["off"] = True
        msg = "the bot is OFF: it places, moves and cancels nothing until you turn it on"
        if self.notify:
            try:
                self.notify("control", "The bot was turned OFF from the app. It does nothing until it is turned on again.")
            except Exception:
                pass
        return msg

    def _c_bot_on(self, a):
        if not self.S.get("off"):
            raise ValueError("the bot is already on")
        self.S["off"] = False
        self.st["floor_fresh"] = True                             # the trailing stop measures from the equity as it is now, not from a peak before the break
        if self.notify:
            try:
                self.notify("control", "The bot was turned ON from the app.")
            except Exception:
                pass
        return ("the bot is ON: it picks up at its next check, a few seconds from now" + (". Strategies are still paused until you press Resume" if self.S["paused"] else "")
                + (". The trailing stop measures from your equity as it is now" if self.S["guard"]["floor_on"] else ""))

    def _c_pause(self, a):
        self.S["paused"] = True
        return ("paused: strategies will not open or close positions; the account TP" + (", trailing stop" if self.S["guard"]["floor_on"] else "")
                + " and position limits stay active")

    def _c_resume(self, a):
        self.S["paused"] = False
        if self.st.get("hold"):                               # money may have been moved out meanwhile: start the high from what is there now
            self.st["hold"], self.st["hwm"] = None, self.ex.snapshot().equity
        return "resumed"

    def _c_close(self, a):
        self._writes()
        hit = [p for p in self.ex.snapshot().positions if p.symbol == a.get("symbol") and p.side == a.get("side")]
        if not hit:
            raise ValueError("that position is not open")
        own = self._owner(hit[0].symbol, hit[0].side)
        self._flatten(hit)
        self.st["pending"][hit[0].symbol] = self.clock() + 45
        owners = [s for s in self.S["strategies"] if own and s["id"] == own[1]["id"] and s["enabled"] and s["trade"]]
        for s in owners:                                      # otherwise the strategy would reopen what was just closed
            s["trade"] = False
        note = f"; auto-trade is now off for '{owners[0]['name']}' so it does not reopen it" if owners else ""
        return f"Close {hit[0].side} {_pair(hit[0].symbol)}: {hit[0].notional:,.0f} USDT closed at market price{note}"

    def _c_paper_reset(self, a):
        """Practice only: the balance goes back to the base stake and every position, order, open ladder, scoreboard and
        trade record is cleared. The rules, the coins that are on and the money rules stay as they are."""
        if self.cfg["mode"] != "paper" or not hasattr(self.ex, "reset"):
            raise ValueError("only the demo account can be reset this way")
        base = self.S["account"]["base_stake_usdt"]
        self.ex.reset(base)
        st = self.st
        st.update(strat={}, trades=[], hwm=base, pending={}, cooldown_until=0.0, bank_job=None, banked=[], banked_total_usdt=0.0, hold=None, latch={},
                  hand={}, hand_wait={}, watch={}, exits={}, mlad={})
        self.orders, self._orders_at, self._orders_stale = [], None, True
        return (f"demo account reset: balance {base:,.0f} USDT, no positions, position history and stats cleared. Your strategies and settings are unchanged"
                + ("; the bot is paused, press Resume to trade" if self.S["paused"] else ""))

    def _c_close_all(self, a):
        self._writes()
        pos = self.ex.snapshot().positions
        if not pos:
            raise ValueError("nothing is open")
        self._flatten(pos)
        for p in pos:
            self.st["pending"][p.symbol] = self.clock() + 45
        self.S["paused"] = True                               # otherwise the strategies would reopen them
        return f"closed all {len(pos)} position(s) at market price; strategies are paused until you press Resume"

    # ---- orders placed by hand from the app
    def _owner(self, sym, side):
        """The rule that manages this position: ("ladder", rule, state) for a running ladder, ("rule", rule, state) for a
        signal rule that opened it. None = no rule: the position is yours, placed by hand."""
        for s in self._strats():
            if s["symbol"] != sym:
                continue
            ss = self.st["strat"].get(s["id"]) or {}
            lad = ss.get("lad")
            if s["kind"] == "grid":
                gr = ss.get("grid")
                if gr and gr.get("live") and gr.get("status") != "stopped" and side in gr.get("sides", ()):
                    return "grid", s, ss
            elif s["kind"] in LADDERS:
                if lad and lad.get("live") and ("long" if lad.get("dir", 1) > 0 else "short") == side:
                    return "ladder", s, ss
            elif s["enabled"] and s["trade"] and ss.get("live") and (ss["live"] > 0) == (side == "long"):
                return "rule", s, ss
        return None

    # ------------------------------------------------------------ DCA + TP orders on a manual position
    def _strats(self):
        """Every set of rules the bot runs: the strategies on the Strategies tab, and the DCA + TP plans attached to manual positions."""
        return list(self.S["strategies"]) + list(self.st.get("mlad", {}).values())

    def _exit_mark(self, sym, d, now):
        """A position on this pair has closed. A signal ladder's same-side cooldown on the pair counts from here, whoever held the
        position. Kept apart from the strategy's own state, so editing the strategy does not clear it."""
        self.st.setdefault("exits", {})[sym] = {"dir": d, "t": now}

    def _plan_source(self, sym):
        """The signal ladder whose TP and DCA settings a manual position on this pair uses: the one on the pair, else the one
        chosen for pairs you switch on, else the first one, else the standard settings."""
        lads = [s for s in self.S["strategies"] if s["kind"] == "signal_ladder"]
        for s in lads:
            if s["symbol"] == sym:
                return s, s["name"]
        tpl = self._coin_template()
        if tpl and tpl["kind"] == "signal_ladder":
            return tpl, tpl["name"]
        if lads:
            return lads[0], lads[0]["name"]
        return {**STRATEGY, **KIND_INFO["signal_ladder"]["presets"][0]["fields"]}, "the standard Signal ladder settings"

    def _hand_plan(self, p, snap, now):
        """The TP order and the DCA orders a signal ladder would put on this manual position, at the leverage the position has.
        Fewer DCA orders than the strategy's own number when the liq. price, the min. order size, the position limits or the
        available balance leave room for fewer; `why` then says which. None while there is too little market data."""
        sym, d, L = p.symbol, (1 if p.side == "long" else -1), int(round(p.leverage or 0))
        fs = self._fast(sym, now)
        if L < 1 or not fs or fs["unit"] <= 0 or p.entry <= 0:
            return None
        src, name = self._plan_source(sym)
        unit, g = fs["unit"], self.S["guard"]
        tpf, stepf = self._dists(src, unit, self._tp_units(src, sym, now)[0])
        qty = p.contracts * p.contract_size
        value = qty * p.entry
        tp, mark = p.entry * (1 + d * tpf), p.mark or p.entry
        if d * (mark - tp) >= 0:
            return None                                           # already past that TP: placing it would close the position at once
        behind = d * (mark - p.entry) < -0.25 * stepf * p.entry   # the price is well on the losing side of the entry price
        base = mark if behind else p.entry                        # the DCA orders then start a full step beyond the price as it is now
        want, mult = int(src["ladder_adds"]), float(src["ladder_mult"])
        low_fn = getattr(self.ex, "min_usdt", None)
        room = min(g["max_position_leverage"] * snap.equity - p.notional,
                   g["max_account_leverage"] * snap.equity - sum(q.notional for q in snap.positions) - self._resting())
        spent, q, used, dca, why = value, qty, 0.0, [], None
        for k in range(1, want + 1):
            level, size, avg = base * (1 - d * stepf * k), value * mult ** k, spent / q
            liq = avg * (1 - d * (1 / L - MMR)) if L > 1 else None
            low = max(MIN_ORDER_USDT, low_fn(sym, level) if low_fn else 0.0)
            if level <= 0 or (liq is not None and d * (level - liq) <= 0.1 * abs(avg - liq)):
                why = f"at {L}x the liq. price comes before the next DCA order"
            elif size < low:
                why = f"the next DCA order would be under the min. order size ({low:,.0f} USDT)"
            elif g["foreign_positions"] == "cap" and used + size > room + 1e-6:
                why = "your position limits leave room for no more"
            elif (used + size) / L > snap.available * 0.98:
                why = "the available balance covers no more"
            if why:
                break
            dca.append({"price": level, "usdt": size})
            spent, q, used = spent + size, q + size / level, used + size
        avg = spent / q
        return {"from": name, "unit": unit, "tpf": tpf, "stepf": stepf, "tp": tp, "dca": dca, "L": L, "want": want, "why": why, "anchor": "mark" if behind else "entry",
                "one": bool(src.get("dca_one", True)), "candle": bool(src.get("dca_candle", True)),
                "value": value, "total": spent, "margin": used / L, "avg": avg, "liq": avg * (1 - d * (1 / L - MMR)) if L > 1 else None,
                "key": [sym, p.side, round(p.contracts, 8), round(p.entry, 10)]}

    def _plan_for(self, p, snap, now):
        """The plan shown in the app for a manual position. Worked out once per state of the position and kept, so the orders
        placed on Yes are the ones that were shown; made again when the position changes, when the price reaches one of its
        orders, or after 15 minutes. None when there is none to offer; a failure here never holds up the status."""
        key = (p.symbol, p.side)
        try:
            c = self._plan_cache.get(key)
            if c and self._same_pos(c["k"], p) and now - c["t"] < (900 if c["plan"] else 30) and not self._plan_reached(c["plan"], p):
                return c["plan"]
            plan = self._hand_plan(p, snap, now)
        except ReadOnly:
            raise
        except Exception:
            plan = None
        self._plan_cache[key] = {"k": [p.symbol, p.side, round(p.contracts, 8), round(p.entry, 10)], "t": now, "plan": plan}
        return plan

    @staticmethod
    def _same_pos(k, p):
        """True when the position is the one a plan was made for: same pair and side, same quantity, same entry price."""
        return (bool(k) and len(k) == 4 and k[0] == p.symbol and k[1] == p.side and p.entry > 0
                and abs(float(k[2]) - p.contracts) <= 1e-9 * max(1.0, abs(p.contracts)) and abs(float(k[3]) / p.entry - 1) <= 1e-7)

    @staticmethod
    def _plan_reached(plan, p):
        """True when the mark price has reached the plan's TP or its first DCA order: placed now, that order would fill at once."""
        if not plan:
            return False
        d, mark = (1 if p.side == "long" else -1), p.mark or p.entry
        return d * (mark - plan["tp"]) >= 0 or bool(plan["dca"] and d * (mark - plan["dca"][0]["price"]) <= 0)

    def _c_hand_ladder(self, a):
        """Yes to "Add DCA and TP orders?": the manual position gets the TP order and the DCA orders that were shown, and they
        are kept in step with the position the way a signal ladder's are (the TP follows the avg. entry price after each DCA fill)."""
        self._writes()
        self._on()
        st, now = self.st, self.clock()
        if st["bank_job"]:
            raise ValueError("a take profit (close all) is running; orders can be placed again once it has finished")
        sym, side = str(a.get("symbol", "")), str(a.get("side", ""))
        snap = self.ex.snapshot()
        hit = [p for p in snap.positions if p.symbol == sym and p.side == side]
        if not hit:
            raise ValueError(f"no open {side} on {_pair(sym)}")
        p, d = hit[0], (1 if side == "long" else -1)
        own = self._owner(sym, side)
        if own:
            raise ValueError(f"'{own[1]['name']}' already manages this position")
        if [q for q in snap.positions if q.symbol == sym and q.side != side]:
            raise ValueError(f"{_pair(sym)} has both a long and a short open. Close one first")
        if sym in st.get("mlad", {}):
            raise ValueError(f"the last DCA + TP trade on {_pair(sym)} is still being filed. Try again in a few seconds")
        c = self._plan_cache.get((sym, side))
        plan = c["plan"] if c and self._same_pos(c["k"], p) else None
        shown, key = a.get("tp"), a.get("key")                 # what the app had on the screen when Yes was tapped
        try:
            stale = (shown is not None and abs(float(shown) / plan["tp"] - 1) > 1e-6) or (key is not None and not self._same_pos(list(key), p)) if plan else True
        except (TypeError, ValueError, ZeroDivisionError):
            stale = True
        if stale:
            self._plan_cache.pop((sym, side), None)
            raise ValueError("the position or the market data changed since the plan was shown. Nothing was placed. Open DCA + TP again to see the current orders")
        if self._plan_reached(plan, p):
            self._plan_cache.pop((sym, side), None)
            raise ValueError("the price has reached one of these orders since the plan was shown, so it would fill at once. Nothing was placed. Open DCA + TP again to see the current orders")
        qty = p.contracts * p.contract_size
        value = qty * p.entry
        rec = st.get("hand", {}).pop(f"{sym}|{side}", None) or {}
        lad = {"t0": rec.get("t0", now), "dir": d, "rungs": 1, "last": p.entry, "qty": qty, "spent": value, "cost": value * (1 + self.cfg["fees"]["taker"]),
               "budget": plan["total"] / plan["L"], "L": plan["L"], "sizes": [value] + [x["usdt"] for x in plan["dca"]],
               "levels": [x["price"] for x in plan["dca"]], "tpf": plan["tpf"], "stepf": plan["stepf"], "unit": plan["unit"], "votes": None,
               "p0": rec.get("first", p.entry), "signals": [], "live": True, "manual": True, "banked": rec.get("banked", 0.0),
               "extra_fee": value * (self.cfg["fees"]["taker"] - self.cost_side),     # the entry price is the real fill: its fee only, no slippage on top
               "fills": [{"t": rec.get("t0", now), "price": p.entry, "usdt": value, "hand": True}]}
        self._sl_levels(lad)
        sid = "m" + secrets.token_hex(3)
        st.setdefault("mlad", {})[sym] = {**copy.deepcopy(STRATEGY), "id": sid, "name": "Manual + DCA", "symbol": sym, "kind": "signal_ladder", "enabled": True,
                                          "trade": True, "long_only": False, "ladder_adds": len(plan["dca"]), "ladder_hours": 10 ** 7, "refresh_seconds": 0,
                                          "dca_one": bool(plan.get("one", True)), "dca_candle": bool(plan.get("candle", True)), "plan_from": plan["from"]}
        st["strat"][sid] = {"candle": None, "target": d, "checked": 0.0, "ready": True, "lad": lad}
        self._plan_cache.pop((sym, side), None)
        self._orders_stale = True
        n = len(plan["dca"])
        if n > 1 and plan.get("one", True):
            return (f"DCA + TP added to your {_pair(sym)} {side}: TP {plan['tp']:,.6g} and {n} DCA orders, one at a time. The TP and the first DCA order "
                    f"are placed on {self.exn} at the bot's next check, a few seconds from now; each next one when the one before it fills")
        return (f"DCA + TP added to your {_pair(sym)} {side}: TP {plan['tp']:,.6g}" + (f" and {n} DCA order{'s' if n > 1 else ''}" if n else "")
                + f". They are placed on {self.exn} at the bot's next check, a few seconds from now")

    def _mlad_step(self, snap, now, act):
        """Keeps the TP and DCA orders of manual positions in step, through the signal ladder's own order handling. A plan
        whose position has closed is dropped (the trade itself was filed when it closed). Returns the snapshot to go on with."""
        st = self.st
        for sym, s in list(st.get("mlad", {}).items()):
            ss = st["strat"].get(s["id"])
            if ss and ss.get("lad"):
                try:
                    if self._sladder(s, snap, now, act):
                        snap = self.ex.snapshot()
                        self._orders_stale = True
                except ReadOnly:
                    raise
                except Exception as e:
                    ss["err"] = {"t": now, "msg": f"{type(e).__name__}: {str(e)[:160]}"}
                    if self._once(f"sterr:{s['id']}", 900):
                        self.log("error", f"{s['name']} on {_pair(sym)}: {type(e).__name__}: {str(e)[:200]}", alert=True)
            if not ss or not ss.get("lad"):
                st["mlad"].pop(sym, None)
                st["strat"].pop(s["id"], None)
        return snap

    @staticmethod
    def _num(a, k, label):
        v = a.get(k)
        if v in (None, ""):
            return None
        try:
            x = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{label} must be a number")
        if not math.isfinite(x) or x <= 0:
            raise ValueError(f"{label} must be above zero")
        return x

    def _adopt(self, lad, value_before, usdt, price, tag):
        """A running signal ladder takes in an entry made by hand. tag "hand": already bought or sold at the market, so it sits
        right after the entries the position holds. tag "limit": a resting order, so it sits among the re-entries by price.
        The ladder's own steps then treat it like any other entry: the target follows the average that includes it."""
        d = lad["dir"]
        tags = lad.setdefault("tags", [""] * len(lad["sizes"]))
        j = self._sl_filled(lad, value_before)
        if tag == "limit":
            while j < len(lad["sizes"]) and d * (lad["levels"][j - 1] - price) > 0:      # entries nearer the price come first
                j += 1
        lad["sizes"].insert(j, usdt)
        lad["levels"].insert(j - 1, price)
        tags.insert(j, tag)
        lad["budget"] += usdt / lad["L"]

    def _c_order(self, a):
        """One order placed by hand: market, limit or trigger, long or short, or a reduce of an open position.
        args: symbol, side (the position's side), type, margin, leverage, price, trigger, tif, post_only, tp, sl, reduce, size."""
        self._writes()
        st, now, g = self.st, self.clock(), self.S["guard"]
        if st["bank_job"]:
            raise ValueError("a take profit (close all) is running; orders can be placed again once it has finished")
        place = getattr(self.ex, "place_order", None)
        if not place:
            raise ValueError("this exchange connection cannot place manual orders")
        sym, side, kind = str(a.get("symbol", "")), str(a.get("side", "")), str(a.get("type") or "market")
        if side not in ("long", "short"):
            raise ValueError("choose long or short")
        if kind not in ("market", "limit", "trigger"):
            raise ValueError("choose Limit, Market or Trigger")
        self._check_symbol(sym)
        opts = getattr(self.ex, "ORDER_OPTIONS", {})
        price, trig = self._num(a, "price", "the price"), self._num(a, "trigger", "the trigger price")
        tp, sl = self._num(a, "tp", "the take-profit price"), self._num(a, "sl", "the stop-loss price")
        tif, post_only, reduce = str(a.get("tif") or "GTC").upper(), bool(a.get("post_only")), bool(a.get("reduce"))
        if kind == "limit" and not price:
            raise ValueError("a limit order needs a price")
        if kind == "trigger" and not trig:
            raise ValueError("a trigger order needs a trigger price")
        if kind == "trigger" and not opts.get("trigger"):
            raise ValueError(f"trigger orders are not available on {self.exn} through this connection")
        if kind != "limit":
            tif, post_only, price = "GTC", False, None
        if kind != "trigger":
            trig = None
        if tif not in opts.get("tif", ("GTC",)):
            raise ValueError(f"{tif} is not available on {self.exn} through this connection")
        if post_only and not opts.get("post_only"):
            raise ValueError(f"Post only is not available on {self.exn} through this connection")
        if (tp or sl) and not opts.get("tp_sl"):
            raise ValueError(f"TP/SL with an order is not available on {self.exn} through this connection")
        coin, d = sym.split("/")[0], 1 if side == "long" else -1
        snap = self.ex.snapshot()
        px = self.ex.last_price(sym)
        ref = price if kind == "limit" else (trig if kind == "trigger" else px)
        same = [p for p in snap.positions if p.symbol == sym and p.side == side]
        other = [p for p in snap.positions if p.symbol == sym and p.side != side]
        if kind == "trigger" and not reduce and d * (trig - px) <= 0:    # a trigger entry follows the move; the other side is what a limit order is for
            raise ValueError(f"the trigger price to open a {side} must be {'above' if d > 0 else 'below'} the last price ({px:,.6g}). "
                             f"To {'buy lower' if d > 0 else 'sell higher'}, use a limit order.")
        own = self._owner(sym, side) if same else None
        lad = own[2].get("lad") if own and own[0] == "ladder" else None
        key = f"{sym}|{side}"
        if reduce:
            return self._order_reduce(a, sym, side, kind, price, tif, post_only, same, own, lad, px, now)
        if other:
            raise ValueError(f"{_pair(sym)} has an open {other[0].side}. Close it first: the bot holds one side per pair (one-way mode).")
        L = int(round(same[0].leverage)) if same and same[0].leverage else int(self._num(a, "leverage", "the leverage") or 0)
        if not 1 <= L <= MAX_LEVERAGE:
            raise ValueError(f"leverage must be between 1 and {MAX_LEVERAGE}")
        margin = self._num(a, "margin", "the amount")
        if not margin:
            raise ValueError("enter the amount")
        size = margin * L
        f = getattr(self.ex, "min_usdt", None)
        low = max(MIN_ORDER_USDT, f(sym, ref) if f else 0.0)
        if size < low:
            raise ValueError(f"min. order size for {_pair(sym)} on {self.exn} is {low:,.0f} USDT. This order is {size:,.0f} USDT ({margin:,.2f} USDT margin at {L}x).")
        if margin > snap.available + 1e-9:
            raise ValueError(f"insufficient available balance: this needs {margin:,.2f} USDT margin and {snap.available:,.2f} is available")
        if g["foreign_positions"] == "cap" and snap.equity > 0:   # the same size caps the bot enforces: an order over them would be cut back at once
            held = same[0].notional if same else 0.0
            total = sum(p.notional for p in snap.positions) + self._resting() + size
            if held + size > g["max_position_leverage"] * snap.equity:
                raise ValueError(f"that would make the {_pair(sym)} position size {(held + size) / snap.equity:.2f}x equity. Your max position size per pair is "
                                 f"{g['max_position_leverage']:g}x (Settings > Risk control).")
            if total > g["max_account_leverage"] * snap.equity:
                raise ValueError(f"that would put the total position size, open DCA orders included, at {total / snap.equity:.2f}x equity. "
                                 f"Your max total position size is {g['max_account_leverage']:g}x (Settings > Risk control).")
        if tp and d * (tp - ref) <= 0:
            raise ValueError(f"TP must be {'above' if d > 0 else 'below'} the entry price for a {side}")
        if sl and d * (sl - ref) >= 0:
            raise ValueError(f"SL must be {'below' if d > 0 else 'above'} the entry price for a {side}")
        marketable = kind == "market" or (kind == "limit" and d * (price - px) >= 0)
        how = f"margin {margin:,.2f} USDT · {L}x"
        word = f"Open {side} {_pair(sym)}"
        value_before = same[0].contracts * same[0].contract_size * same[0].entry if same else 0.0
        if lad is not None:                                       # a ladder runs on this coin
            if tp or sl or kind == "trigger":
                raise ValueError(f"'{own[1]['name']}' is running on {_pair(sym)} and sets the TP itself. Add with a Market or Limit order, without TP/SL.")
            if kind == "limit" and not marketable and (tif != "GTC" or post_only):
                raise ValueError("on a pair with a running strategy a limit order must be GTC, without Post only")
            if "tpf" not in lad and not marketable:
                raise ValueError(f"'{own[1]['name']}' places its own orders on {_pair(sym)} and would cancel this one. Add with a Market order instead.")
            if not marketable:                                    # a waiting limit becomes one of the ladder's re-entries
                if lad["L"] > 1 and d * (price - lad["liq"]) <= 0:
                    raise ValueError(f"that price is beyond the position's liq. price ({lad['liq']:,.6g})")
                self._adopt(lad, value_before, size, price, "limit")
                lad["order"] = None                               # the ladder puts its resting orders on the exchange again, this one included
                return (f"{word}: limit order {size:,.0f} USDT @ {price:,.6g} ({how}) added to '{own[1]['name']}' as a DCA order. "
                        f"It is placed on {self.exn} at the bot's next check, a few seconds from now")
        if not same:
            self.ex.prepare_symbol(sym, L)
        c1, e1 = (same[0].contracts, same[0].entry) if same else (0.0, 0.0)
        place(sym, side, size, kind, price=price, trigger=trig, tif=tif, reduce=False, tp=tp, sl=sl, post_only=post_only)
        st["pending"][sym] = now + 20                             # the rules keep off this coin while the order settles
        self._orders_stale = True
        after = [p for p in self.ex.snapshot().positions if p.symbol == sym and p.side == side]
        c2 = after[0].contracts if after else 0.0
        extra = "".join(f" · {n} {v:,.6g}" for n, v in (("TP", tp), ("SL", sl)) if v)
        if c2 > c1 * (1 + 1e-9) + 1e-12:                          # the position shows the fill
            p2 = after[0]
            fpx = (p2.entry * c2 - e1 * c1) / (c2 - c1)
            fusdt = (c2 - c1) * p2.contract_size * fpx
            note = self._hand_fill(own, lad, key, p2, value_before, fpx, fusdt, L, tp, sl, now)
            return f"{word} filled: {fusdt:,.0f} USDT @ {fpx:,.6g} ({how}{extra}){note}"
        if kind == "limit" and tif in ("IOC", "FOK"):
            return f"{word}: {tif} limit order @ {price:,.6g} not filled; {self.exn} cancels what does not fill immediately"
        if kind == "trigger" or (kind == "limit" and not marketable) or post_only:
            st["watch"][sym] = now                                # its order list is read even while no position is open
            if not own:
                st["hand_wait"][key] = {"tp": tp, "sl": sl, "t": now}
            what = (f"trigger order placed, {size:,.0f} USDT at market price once the price reaches {trig:,.6g}" if kind == "trigger"
                    else f"limit order placed, {size:,.0f} USDT @ {price:,.6g}")
            return f"{word}: {what} ({how}{extra})"
        if lad is not None and "tpf" in lad:                      # sent, but the exchange has not shown it yet: the ladder expects it
            self._adopt(lad, value_before, size, ref, "hand")
            lad["extra_fee"] = lad.get("extra_fee", 0.0) + size * (self.cost_side - self.cfg["fees"]["maker"])
        elif not own:
            st["hand_wait"][key] = {"tp": tp, "sl": sl, "t": now}
        return f"{word}: order sent, {size:,.0f} USDT ({how}{extra}); the position updates in a moment"

    def _resting(self):
        """USDT of the running ladders' re-entries that have not filled yet: they count toward the all-positions cap for a hand order."""
        return sum(max(0.0, sum(o["sizes"]) - o["spent"]) for o in (x.get("lad") for x in self.st["strat"].values()) if o and o.get("live") and "sizes" in o)

    def _hand_fill(self, own, lad, key, p2, value_before, fpx, fusdt, L, tp, sl, now):
        """Books a fill of a hand-placed order: into the ladder that runs on the coin, or into the record of your own position."""
        if lad is not None and "tpf" in lad:
            self._adopt(lad, value_before, fusdt, fpx, "hand")
            lad["extra_fee"] = lad.get("extra_fee", 0.0) + fusdt * (self.cost_side - self.cfg["fees"]["maker"])
            return f". It joined '{own[1]['name']}': its TP moves to the new avg. entry price at the bot's next check"
        if lad is not None:
            lad["budget"] += fusdt / lad["L"]
            return f". '{own[1]['name']}' counts it in: its TP follows the new avg. entry price"
        if own:
            return f". '{own[1]['name']}' manages this position and closes all of it on its exit signal"
        hand = self.st["hand"]
        rec = hand.get(key)
        if rec is None:
            rec = hand[key] = {"t0": now, "symbol": p2.symbol, "side": p2.side, "first": fpx, "fills": [], "banked": 0.0, "n": 0, "known": True, "tp": None, "sl": None}
        rec["fills"].append({"t": now, "price": fpx, "usdt": fusdt})
        rec["n"] += 1
        rec.update(avg=p2.entry, qty=p2.contracts * p2.contract_size, L=p2.leverage or L, margin=max(rec.get("margin", 0.0), p2.margin), seen=now,
                   tp=tp or rec.get("tp"), sl=sl or rec.get("sl"))
        return ""

    def _order_reduce(self, a, sym, side, kind, price, tif, post_only, same, own, lad, px, now):
        """Closes part of an open position by hand, at the market price or with a limit order that waits."""
        st, coin, d = self.st, sym.split("/")[0], 1 if side == "long" else -1
        if not same:
            raise ValueError(f"no open {side} on {_pair(sym)}")
        if kind == "trigger":
            raise ValueError("close with a Market or Limit order")
        p = same[0]
        size = self._num(a, "size", "the size to close")
        whole = bool(a.get("all")) or not size or size >= p.notional * 0.999
        if kind == "market" and whole:
            return self._c_close({"symbol": sym, "side": side})
        if kind == "limit" and d * (price - px) <= 0 and post_only:
            raise ValueError("a Post only order must rest in the order book; at this price it would fill immediately")
        contracts = p.contracts if whole else p.contracts * size / p.notional
        ref = price if kind == "limit" else px
        self.ex.place_order(sym, side, contracts * p.contract_size * ref * 1.000001, kind, price=price, tif=tif, reduce=True, post_only=post_only, max_contracts=contracts)
        st["pending"][sym] = now + 20
        self._orders_stale = True
        after = [q for q in self.ex.snapshot().positions if q.symbol == sym and q.side == side]
        c2 = after[0].contracts if after else 0.0
        closed = p.contracts - c2
        resting = kind == "limit" and d * (price - px) > 0        # a limit on the profit side of the price waits
        if closed <= 1e-12 and resting:
            st["watch"][sym] = now
            return f"Close {side} {_pair(sym)}: limit order placed, {contracts * p.contract_size * price:,.0f} USDT @ {price:,.6g}"
        if closed <= 1e-12:
            if kind != "market":
                return f"Close {side} {_pair(sym)}: {tif} limit order not filled; {self.exn} cancels what does not fill immediately"
            closed = min(p.contracts, contracts)                  # a market order: sent, the exchange will show it in a moment
        out = px if kind == "market" else (max(px, price) if d > 0 else min(px, price))
        qty = closed * p.contract_size
        realized = d * qty * (out - p.entry) - qty * out * self.cost_side
        frac = closed / p.contracts
        if lad is not None:                                       # the ladder goes on with the smaller position
            for k in range(self._sl_filled(lad, p.contracts * p.contract_size * p.entry)):
                lad["sizes"][k] *= 1 - frac
            lad["banked"] = lad.get("banked", 0.0) + realized
        elif not own:
            rec = st["hand"].get(f"{sym}|{side}")
            if rec:
                rec["banked"] = rec.get("banked", 0.0) + realized
                rec["fee_parts"] = rec.get("fee_parts", 0.0) + qty * out * self.cost_side
                rec["qty"] = (p.contracts - closed) * p.contract_size
                if c2 <= 1e-12 and not after:
                    rec.update(avg=p.entry, qty=0.0)
                    self._hand_end(st["hand"].pop(f"{sym}|{side}"), now, "closed by hand", out)
        left = p.notional * (1 - frac)
        return (f"Close {side} {_pair(sym)} filled: {qty * out:,.0f} USDT @ {out:,.6g} · Realized PNL {realized:+,.2f} USDT"
                + (f" · {left:,.0f} USDT still open" if left > 1 else ""))

    def _c_order_cancel(self, a):
        """Takes one resting order off the exchange. A ladder's own target cannot be cancelled this way; one of its re-entries can,
        and is then also taken out of the ladder's plan so it is not placed again."""
        self._writes()
        cancel = getattr(self.ex, "cancel_order", None)
        if not cancel:
            raise ValueError("this exchange connection cannot cancel single orders")
        sym, oid = str(a.get("symbol", "")), str(a.get("id", ""))
        row = next((o for o in self.orders if oid and o["symbol"] == sym and str(o.get("id") or "") == oid), None)
        if not row:
            raise ValueError("that order is no longer open")
        coin = sym.split("/")[0]
        pos = [p for p in self.ex.snapshot().positions if p.symbol == sym]
        own = self._owner(sym, pos[0].side) if pos else None
        lad = own[2].get("lad") if own and own[0] == "ladder" else None
        closing = bool(pos) and row["side"] == ("sell" if pos[0].side == "long" else "buy")
        if lad is not None and closing and row.get("price"):
            tid = set(lad.get("tp_ids") or ([lad["tp_id"]] if lad.get("tp_id") else []))
            if (str(row.get("id") or "") in tid) if ("ids" in lad and tid) else abs(row["price"] / lad["tp"] - 1) < 1e-6:
                raise ValueError(f"that is the strategy's own TP order on {_pair(sym)}; the strategy keeps it in place. To exit the position, use Close.")
        if lad is not None and "tpf" in lad and not closing and row.get("price"):
            filled = self._sl_filled(lad, pos[0].contracts * pos[0].contract_size * pos[0].entry)
            near = sorted((abs(lad["levels"][k - 1] / row["price"] - 1), k) for k in range(filled, len(lad["sizes"])))
            if near and near[0][0] < 0.002:
                k = near[0][1]
                tags = lad.setdefault("tags", [""] * len(lad["sizes"]))
                gone, _, tag = lad["sizes"].pop(k), lad["levels"].pop(k - 1), tags.pop(k)
                if tag:
                    lad["budget"] = max(lad["budget"] - gone / lad["L"], 1e-9)
                if own[1].get("dca_one", True):
                    lad["order"] = None                           # one at a time: the DCA order after the cancelled one is placed at the next check
        cancel(sym, oid, bool(row.get("algo")))
        self._orders_stale = True
        self.orders = [o for o in self.orders if o is not row]
        return f"Cancelled: {'limit' if row.get('price') else 'trigger'} order on {_pair(sym)} @ {(row.get('price') or row.get('trigger')):,.6g}"

    def _hand_step(self, snap, now):
        """Positions no rule manages are yours: opened with the app's Long and Short buttons, or on the exchange itself.
        Each is followed while it is open so that, once it closes, the Log shows it like any other trade."""
        hand, wait = self.st.setdefault("hand", {}), self.st.setdefault("hand_wait", {})
        seen = set()
        for p in snap.positions:
            key = f"{p.symbol}|{p.side}"
            if self._owner(p.symbol, p.side):
                hand.pop(key, None)
                continue
            seen.add(key)
            qty, d = p.contracts * p.contract_size, 1 if p.side == "long" else -1
            rec = hand.get(key)
            if rec is None:
                w = wait.pop(key, None) or {}
                rec = hand[key] = {"t0": now, "symbol": p.symbol, "side": p.side, "first": p.entry, "fills": [], "banked": 0.0, "n": 1,
                                   "known": False, "tp": w.get("tp"), "sl": w.get("sl"), "qty": qty}
            elif qty < rec.get("qty", qty) * (1 - 1e-9):          # part of it was closed since the last look: booked at the price now
                cut = rec["qty"] - qty
                rec["banked"] = rec.get("banked", 0.0) + d * cut * (p.mark - rec.get("avg", p.entry)) - cut * p.mark * self.cost_side
                rec["fee_parts"] = rec.get("fee_parts", 0.0) + cut * p.mark * self.cost_side
            elif qty > rec.get("qty", qty) * (1 + 1e-9) and not rec.get("known"):
                rec["n"] = rec.get("n", 1) + 1                    # an add the bot did not place itself
            rec.update(avg=p.entry, qty=qty, L=p.leverage or rec.get("L") or 1, margin=max(rec.get("margin", 0.0), p.margin), seen=now)
            close = "sell" if d > 0 else "buy"                    # where its own orders would close it, for the record of how it ended
            rows = [o for o in self.orders if o["symbol"] == p.symbol and o["side"] == close]
            lim, trg = [o["price"] for o in rows if o.get("price")], [o["trigger"] for o in rows if o.get("trigger") and not o.get("price")]
            if self._orders_at is not None and not self._orders_stale:
                rec["tp"] = (min(lim) if d > 0 else max(lim)) if lim else None
                tps, sls = [t for t in trg if d * (t - p.entry) > 0], [t for t in trg if d * (t - p.entry) <= 0]
                if tps and not lim:
                    rec["tp"] = min(tps) if d > 0 else max(tps)
                rec["sl"] = (max(sls) if d > 0 else min(sls)) if sls else None
        for key in [k for k in hand if k not in seen]:
            rec = hand[key]
            if self.st["pending"].get(rec["symbol"], 0) > now:
                continue                                          # an order on this coin is still settling
            del hand[key]
            self._hand_end(rec, now, None, None)
        for key in [k for k, w in wait.items() if now - w.get("t", now) > 7 * 86400]:
            del wait[key]

    def _hand_gone(self, snap, now):
        """Manual positions that are no longer on the exchange are filed first thing in a check, before the strategies look at
        the pair: the same-side cooldown then counts from that close, and a strategy cannot reopen the pair in the same check."""
        hand = self.st.setdefault("hand", {})
        held = {f"{p.symbol}|{p.side}" for p in snap.positions}
        for key in [k for k in hand if k not in held]:
            rec = hand[key]
            if self.st["pending"].get(rec["symbol"], 0) > now:
                continue                                          # an order on this pair is still settling
            del hand[key]
            self._hand_end(rec, now, None, None)

    def _hand_end(self, rec, now, how, out):
        """Files a position placed by hand as a finished trade. With no `how` it was not closed by the bot: it is judged by where
        the price went since the bot last saw it (its take-profit, its stop, its liquidation price, or none of those)."""
        sym, d = rec["symbol"], 1 if rec["side"] == "long" else -1
        self._exit_mark(sym, d, now)
        L, avg, qty = rec.get("L") or 1, rec.get("avg") or rec.get("first") or 0.0, rec.get("qty") or 0.0
        if qty <= 0 and how is None:
            how = "closed by hand"
        if how is None:
            px = self.ex.last_price(sym)
            best = worst = px
            try:
                rng = getattr(self.ex, "price_range", lambda *x: None)(sym, rec.get("seen", rec["t0"]))
            except Exception:
                rng = None
            if rng:
                best, worst = (max(px, rng[1]), min(px, rng[0])) if d > 0 else (min(px, rng[0]), max(px, rng[1]))
            tol = 0.0005 if rng else 0.003
            tp, sl, liq = rec.get("tp"), rec.get("sl"), (avg * (1 - d * (1 / L - MMR)) if L > 1 else None)
            if tp and d * (best - tp) >= -tol * tp:
                how, out = "target", tp
            elif sl and -d * (worst - sl) >= -tol * sl:
                how, out = "stop", sl
            elif liq and -d * (worst - liq) >= -0.003 * liq:
                how, out = "liquidated", liq
            else:
                how, out = "closed outside the bot", px
        fills = rec.get("fills") or []
        known = bool(rec.get("known")) and bool(fills)
        fee_in = (sum(f["usdt"] for f in fills) if known else qty * avg) * rec.get("fee_in_rate", self.cfg["fees"]["taker"])   # entry prices are the real fills: fee only, no slippage on top
        fee_out = 0.0 if how == "liquidated" else qty * out * self.cost_side
        margin = max(rec.get("margin") or 0.0, qty * avg / L, 1e-9)
        last = -(qty * avg / L) if how == "liquidated" else d * qty * (out - avg) - fee_out
        pnl = last + rec.get("banked", 0.0) - fee_in
        if rec.get("grid_trade"):                                 # what a grid left open: its close belongs to that grid's result
            t = next((t for t in self.st.get("trades", []) if t["id"] == rec["grid_trade"]), None)
            if t is not None:
                before = t["usdt"]
                t["usdt"] += pnl
                t["fees"] = (t.get("fees") or 0.0) + fee_in + fee_out + rec.get("fee_parts", 0.0)
                t["result"] = t["usdt"] / t["budget"] if t.get("budget") else 0.0
                t["t1"] = now
                g = t.setdefault("grid", {})
                g["left"] = (g.get("left") or 0.0) + pnl
                g["left_how"] = how
                g["held"] = [h for h in (g.get("held") or []) if h["side"] != rec["side"]] or None
                ss = self.st["strat"].get(rec.get("sid") or "")
                ls = self._ls_split(ss.get("lstat")) if ss else None
                if ls:
                    flip = (t["usdt"] > 0) - (before > 0)
                    ls["real"]["usdt"] += pnl
                    ls["real"]["won"] += flip
                    ls["won"] += flip
                self.log("strategy", f"{rec.get('rule') or 'Grid'}: the {_pair(sym)} {rec['side']} the grid left open was closed ({HOW_WORDS.get(how, how)}): "
                                     f"{pnl:+,.2f} USDT. Grid result now {t['usdt']:+,.2f} USDT after fees.", alert=True)
                return
        coin = sym.split("/")[0]
        self.st.setdefault("trades", []).append({
            "id": f"{int(now * 1000)}h{coin}", "t0": rec["t0"], "t1": now, "symbol": sym, "rule": "Manual", "dir": d, "live": True,
            "how": how, "usdt": pnl, "result": pnl / margin, "budget": margin, "L": L, "entries": len(fills) if known else rec.get("n", 1),
            "fills": fills if known else [], "first": rec.get("first"), "avg": avg, "out": out, "fees": fee_in + fee_out + rec.get("fee_parts", 0.0), "hand": True})
        del self.st["trades"][:-500]
        self.log("strategy", f"Manual: {_pair(sym)} {rec['side']} closed ({HOW_WORDS.get(how, how)}). Realized PNL {pnl:+,.2f} USDT.", alert=True)

    def _c_cash_out(self, a):
        self._on()
        if self.st["bank_job"]:
            raise ValueError("a take profit (close all) is already running")
        snap = self.ex.snapshot()
        self._trigger("manual", snap, self.clock(), f"Take profit now requested at equity {snap.equity:,.2f}")
        return "take profit started: closing all positions" if not self.dry else "read-only: take profit reported, no orders placed"

    # ---- the top-volume list: one button per coin
    def _top_refresh(self, now):
        if (self.top and now - self._top_at < TOP_EVERY) or now - self._top_try < 60:
            return
        self._top_try = now
        f = getattr(self.ex, "top_markets", None)
        rows = f(TOP_N) if f else []
        if rows:
            self.top, self._top_at = rows, now

    def _orders_refresh(self, snap, now):
        """Reads the orders resting on the exchange for every market with a position or a trading ladder rule, so the app
        can show where each position closes. Read-only, so it also runs in dry-run. A failed read keeps the last list."""
        f = getattr(self.ex, "open_orders", None)
        if not f:
            return
        watch = self.st.setdefault("watch", {})               # markets where an order placed by hand waits without a position
        syms = tuple(sorted({p.symbol for p in snap.positions} | {s["symbol"] for s in self.S["strategies"] if s["enabled"] and s["trade"] and s["kind"] in LADDERS} | set(watch)))
        if self._orders_at is not None and syms == self._orders_for and now - self._orders_at < ORDERS_EVERY and not self._orders_stale:
            return
        self._orders_stale = False
        try:
            self.orders, self._orders_at, self._orders_err, self._orders_for = (f(list(syms)) if syms else []), now, None, syms
            busy = {o["symbol"] for o in self.orders} | {p.symbol for p in snap.positions}
            for k in [k for k, t in watch.items() if k not in busy and now - t > 120]:
                del watch[k]
        except Exception as e:
            self._orders_err = f"{type(e).__name__}: {str(e)[:120]}"

    def _orders_of(self, snap):
        """(orders by position, orders on markets without a position). Each row gets a role: target, stop, re-entry or open."""
        held = {}
        for p in snap.positions:
            held.setdefault(p.symbol, p)
        by, other = {}, []
        ladders, own_tp = {}, {}
        for o in self.orders:
            p = held.get(o["symbol"])
            if not p:
                other.append({**o, "role": "open", "can_cancel": bool(o.get("id"))})
                continue
            if p.symbol not in ladders:
                own = self._owner(p.symbol, p.side)
                ladders[p.symbol] = bool(own and own[0] == "ladder")
                lad = (own[2].get("lad") or {}) if ladders[p.symbol] else {}
                own_tp[p.symbol] = (set(lad.get("tp_ids") or ([lad["tp_id"]] if lad.get("tp_id") else [])), lad.get("tp"), "ids" in lad)
            closing = o["side"] == ("sell" if p.side == "long" else "buy")
            role = ("target" if o["price"] else "stop") if closing else ("re-entry" if ladders[p.symbol] else "add")
            if ladders[p.symbol] and role == "target":            # the ladder's own TP, or a close order you placed yourself
                tid, tpx, known = own_tp[p.symbol]
                mine_tp = (str(o.get("id") or "") in tid) if (known and tid) else bool(tpx and abs(o["price"] / tpx - 1) < 1e-6)
                role = "target" if mine_tp else "close"
            can = bool(o.get("id")) and not (ladders[p.symbol] and role == "target")     # a ladder keeps its own target in place
            by.setdefault((p.symbol, p.side), []).append({**o, "role": role, "can_cancel": can})
        for (sym, _side), rows in by.items():                 # target first, then the entries nearest the price first, then stops
            rows.sort(key=lambda o: ({"target": 0, "close": 0.5, "re-entry": 1, "add": 1, "stop": 2}[o["role"]], abs((o["price"] or o["trigger"] or 0) - held[sym].mark)))
        return by, other

    def _coin_template(self):
        """The rule a coin gets when it is turned on: the one chosen in the app, else the first trading rule, else the first rule."""
        S = self.S["strategies"]
        pick = [s for s in S if s["id"] == self.st.get("coin_rule")]
        if pick:
            return pick[0]
        return ([s for s in S if s["enabled"] and s["trade"]] or S or [None])[0]

    def _c_coin_rule(self, a):
        hit = [s for s in self.S["strategies"] if s["id"] == a.get("id")]
        if not hit:
            raise ValueError("no such strategy")
        self.st["coin_rule"] = hit[0]["id"]
        return f"pairs you switch on will use the strategy '{hit[0]['name']}'"

    def _c_coin_on(self, a):
        sym = str(a.get("symbol", ""))
        if sym not in {r["symbol"] for r in self.top}:
            raise ValueError("that pair is not in the top-volume list right now")
        self._check_symbol(sym)
        S, coin = copy.deepcopy(self.S), sym.split("/")[0]
        live = [s for s in S["strategies"] if s["symbol"] == sym and s["enabled"] and s["trade"]]
        if live:
            raise ValueError(f"{coin}USDT is already on: '{live[0]['name']}' trades it")
        tpl = self._coin_template()
        if not tpl:
            raise ValueError("add a strategy first: it is what a pair uses when you switch it on")
        same = [s for s in S["strategies"] if s["symbol"] == sym and s["kind"] == tpl["kind"]]
        if same:                                              # this coin already has that type of rule: switch it on as it is
            new = same[0]
            new["enabled"], new["trade"] = True, True
            self._go_live(new)
        else:
            coin0 = tpl["symbol"].split("/")[0]
            name = tpl["name"].replace(coin0, coin) if coin0 in tpl["name"] else f"{tpl['name']} {coin}"
            new = {**copy.deepcopy(tpl), "id": "s" + secrets.token_hex(3), "symbol": sym, "name": name[:40], "enabled": True, "trade": True}
            S["strategies"].append(new)
        self.st["settings"] = validate_settings(S)
        return f"{coin}USDT: auto-trade on with '{new['name']}'" + (" (read-only mode: it only reports)" if self.dry else "")

    def _c_coin_off(self, a):
        sym = str(a.get("symbol", ""))
        S, coin = copy.deepcopy(self.S), sym.split("/")[0]
        live = [s for s in S["strategies"] if s["symbol"] == sym and s["enabled"] and s["trade"]]
        if not live:
            raise ValueError(f"{coin + 'USDT' if coin else 'that pair'} is not on")
        pos = [] if self.dry else [p for p in self.ex.snapshot().positions if p.symbol == sym]
        for s in live:                                        # off = no new trades. A position that is open stays, with its orders
            s["trade"] = False
        self.st["settings"] = validate_settings(S)
        if pos and any(s["kind"] in LADDERS for s in live):
            return (f"{coin} is off: no new trades. Its open position ({sum(p.notional for p in pos):,.0f} USDT) stays, with its orders, "
                    f"until it closes or you close it on the Overview")
        if pos:                                               # a signal rule that no longer trades does not exit its position either
            return (f"{coin} is off: no new trades. Its open position ({sum(p.notional for p in pos):,.0f} USDT) stays open until you close it on the Overview; "
                    f"'{live[0]['name']}' no longer exits it")
        return f"{coin}USDT: auto-trade off, no new positions"

    def _top_rows(self, snap):
        held = {}
        for p in snap.positions:
            held.setdefault(p.symbol, p)
        out = []
        for r in self.top:
            live = [s for s in self.S["strategies"] if s["symbol"] == r["symbol"] and s["enabled"] and s["trade"]]
            p = held.get(r["symbol"])
            out.append({**r, "on": bool(live), "rule": live[0]["name"] if live else None, "side": p.side if p else None, "notional": p.notional if p else None})
        listed = {r["symbol"] for r in self.top}
        for sym, p in held.items():                           # a coin that was turned off with a position still open stays listed until it closes
            if self.top and sym not in listed:
                listed.add(sym)
                live = [s for s in self.S["strategies"] if s["symbol"] == sym and s["enabled"] and s["trade"]]
                out.append({"symbol": sym, "coin": sym.split("/")[0], "volume": None, "last": None, "change": None, "outside": True,
                            "on": bool(live), "rule": live[0]["name"] if live else None, "side": p.side, "notional": p.notional})
        for s in self.S["strategies"]:                        # a coin that is on stays listed after it drops out of the top
            if self.top and s["enabled"] and s["trade"] and s["symbol"] not in listed:
                listed.add(s["symbol"])
                p = held.get(s["symbol"])
                out.append({"symbol": s["symbol"], "coin": s["symbol"].split("/")[0], "volume": None, "last": None, "change": None, "outside": True,
                            "on": True, "rule": s["name"], "side": p.side if p else None, "notional": p.notional if p else None})
        return out

    def _check_symbol(self, sym):
        has = getattr(self.ex, "has_symbol", None)
        if has and not has(sym):
            raise ValueError(f"{self.exn} lists no pair called {sym}")

    def _go_live(self, s):
        """A ladder rule switched from watch only to trading while a ladder runs on the bot's books only: that ladder is
        dropped (it never had orders), so the next agreeing signal starts one that trades instead of waiting it out."""
        ss = self.st["strat"].get(s["id"]) or {}
        lad = ss.get("lad")
        if s["kind"] in LADDERS and lad and not lad.get("live"):
            ss.update(lad=None, target=0, cool_until=0)
            return "; the signals-only trade it was tracking is dropped, the next signal places orders"
        if s["kind"] == "grid" and ss.get("grid") and not ss["grid"].get("live"):
            ss.pop("grid", None)
            return "; the grid it was tracking on its books is dropped, and a grid with real orders starts at the next check"
        return ""

    def _release(self, s):
        """A signal ladder whose rule is switched off, rebuilt or deleted while it is on the exchange: its re-entry orders come
        off, so nothing adds to a position the bot no longer manages. The position and its target order stay."""
        ss = self.st["strat"].get(s["id"]) or {}
        lad = ss.get("lad")
        if s["kind"] == "grid":
            return self._grid_release(s)
        if s["kind"] not in SLAD or not lad or not lad.get("live") or self.dry:
            return ""
        side = "long" if lad["dir"] > 0 else "short"
        try:
            self._sl_cancel(s["symbol"], lad, lad["dir"])
        except RuntimeError:
            pass
        for p in self.ex.snapshot().positions:
            if p.symbol == s["symbol"] and p.side == side:
                self.ex.set_take_profit(p, p.entry * (1 + lad["dir"] * lad["tpf"]))
        ss["lad"] = None
        self.log("strategy", f"{s['name']}: its open trade on {_pair(s['symbol'])} was released. DCA orders cancelled; the position keeps its TP order.")
        return "; its DCA orders were cancelled and the position keeps its TP order"

    def _c_strategy_set(self, a):
        S = copy.deepcopy(self.S)
        hit = [s for s in S["strategies"] if s["id"] == a.get("id")]
        if not hit:
            raise ValueError("no such strategy")
        f = self._clean_strategy(a.get("fields") or {})
        f.pop("kind", None)                                   # an existing strategy keeps its type
        changed = {k: v for k, v in f.items() if hit[0].get(k) != v}
        if not changed:
            raise ValueError("nothing to change")
        if "symbol" in changed:
            self._check_symbol(changed["symbol"])
        before = dict(hit[0])
        hit[0].update(changed)
        S = validate_settings(S)
        note = self._release(before) if set(changed) - NO_RESET or changed.get("enabled") is False else ""
        self.st["settings"] = S
        if set(changed) - NO_RESET:
            self.st["strat"].pop(hit[0]["id"], None)          # the rule itself changed: its signal and scoreboard start over
            self._ai_jobs.pop(hit[0]["id"], None)             # an answer still on its way belonged to the old rule
            note += "; its stats start over"
        if changed.get("trade") is True and not set(changed) - NO_RESET:
            note += self._go_live(hit[0])
        if hit[0]["kind"] in LADDERS and changed.get("trade") is False and changed.get("enabled") is not False:
            note += "; a ladder already running finishes on its own"
        elif changed.get("trade") is False or changed.get("enabled") is False:
            note += "; any position it has stays open until you close it"
        return f"strategy '{hit[0]['name']}' updated: " + ", ".join(_field_word(hit[0]["kind"], k, v) for k, v in changed.items()) + note

    def _c_strategy_add(self, a):
        S = copy.deepcopy(self.S)
        f = self._clean_strategy(a.get("fields") or {})
        if f.get("kind") not in KINDS:
            raise ValueError("pick a strategy type")
        new = merge(STRATEGY, {"trade": False, **f})          # new strategies start as watch only
        self._check_symbol(new["symbol"])
        if "name" not in f:
            new["name"] = f"{KIND_INFO[new['kind']]['label'].split(' (')[0]} {new['symbol'].split('/')[0]}"
        new["id"] = "s" + secrets.token_hex(3)
        S["strategies"].append(new)
        self.st["settings"] = validate_settings(S)
        return f"strategy '{new['name']}' added on {_pair(new['symbol'])} ({'auto-trading' if new['trade'] else 'signals only'})"

    def _c_strategy_copy(self, a):
        """Same rule on other markets. 'ETH, SOL' is read as ETH/USDT:USDT, SOL/USDT:USDT. Copies start as watch only."""
        S = copy.deepcopy(self.S)
        src = [s for s in S["strategies"] if s["id"] == a.get("id")]
        if not src:
            raise ValueError("no such strategy")
        names = [x.strip().upper() for x in str(a.get("symbols", "")).replace(";", ",").split(",") if x.strip()]
        syms = [n if "/" in n else f"{n}/USDT:USDT" for n in names]
        if not syms:
            raise ValueError("list at least one pair, for example: ETH, SOL")
        have = {(s["kind"], s["symbol"]) for s in S["strategies"]}
        made, coin0 = [], src[0]["symbol"].split("/")[0]
        for sym in dict.fromkeys(syms):
            self._check_symbol(sym)
            if (src[0]["kind"], sym) in have:
                continue
            coin = sym.split("/")[0]
            name = src[0]["name"].replace(coin0, coin) if coin0 in src[0]["name"] else f"{src[0]['name']} {coin}"
            S["strategies"].append({**src[0], "id": "s" + secrets.token_hex(3), "symbol": sym, "name": name[:40], "trade": False})
            made.append(coin)
        if not made:
            raise ValueError("those pairs already have this type of strategy")
        self.st["settings"] = validate_settings(S)
        return f"'{src[0]['name']}' copied to {', '.join(made)} as signals only"

    def _c_strategy_reset_score(self, a):
        hit = [s for s in self.S["strategies"] if s["id"] == a.get("id")]
        if not hit:
            raise ValueError("no such strategy")
        self.st["strat"].get(hit[0]["id"], {}).pop("book", None)
        return f"stats of '{hit[0]['name']}' reset"

    def _c_logout_all(self, a):
        self.st["secret"] = secrets.token_hex(32)
        return "every device was signed out"

    def _c_strategy_delete(self, a):
        S = copy.deepcopy(self.S)
        keep = [s for s in S["strategies"] if s["id"] != a.get("id")]
        if len(keep) == len(S["strategies"]):
            raise ValueError("no such strategy")
        gone = [s for s in S["strategies"] if s["id"] == a.get("id")][0]
        S["strategies"] = keep
        S = validate_settings(S)
        note = self._release(gone)
        self.st["settings"] = S
        self.st["strat"].pop(gone["id"], None)
        self._ai_jobs.pop(gone["id"], None)
        return f"strategy '{gone['name']}' deleted; any position it had stays open until you close it{note}"

    @staticmethod
    def _clean_strategy(f):
        out = {}
        for k, v in f.items():
            if k not in STRATEGY or k == "id":
                continue
            t = type(STRATEGY[k])
            if t is bool:
                if not isinstance(v, bool):
                    raise ValueError(f"{k} must be on or off")
                out[k] = v
            elif t is str:
                out[k] = str(v).strip()[:120]
            else:
                try:
                    x = float(v)
                except (TypeError, ValueError):
                    raise ValueError(f"{FIELD_INFO.get(k, (k,))[0]} must be a number")
                if not math.isfinite(x) or (t is int and x != int(x)):
                    raise ValueError(f"{FIELD_INFO.get(k, (k,))[0]} must be a {'whole ' if t is int else ''}number")
                out[k] = int(x) if t is int else x
        if "signals" in out:
            out["signals"] = ",".join(strat.parse_signals(out["signals"].lower()))
        return out

    def _c_settings_set(self, a):
        """args: {"account": {...}, "guard": {...}, "bank": {...}, "lock_hours": n}. Tightening applies now;
        loosening waits `lock_hours` when the lock is on."""
        S, lock, now = copy.deepcopy(self.S), self.S["lock_hours"], self.clock()
        later, applied = {}, []
        for sec in ("account", "guard", "bank"):
            for k, v in (a.get(sec) or {}).items():
                if k not in S[sec]:
                    continue
                old = S[sec][k]
                if isinstance(DEFAULTS[sec][k], bool):
                    v = v.strip().lower() in ("1", "true", "on", "yes") if isinstance(v, str) else bool(v)
                else:
                    v = type(DEFAULTS[sec][k])(v) if not isinstance(DEFAULTS[sec][k], str) else str(v).strip()
                if v == old or (isinstance(v, float) and not isinstance(old, bool) and abs(v - old) <= 1e-9 * max(1.0, abs(old))):
                    continue                                      # unchanged (a % typed in the form can come back a hair off the stored number)
                if lock > 0 and self._loosens(sec, k, old, v):
                    later.setdefault(sec, {})[k] = v
                else:
                    S[sec][k] = v
                    applied.append(f"{SET_WORDS.get(k, k)}: {_set_word(old, k)} -> {_set_word(v, k)}")
        if "lock_hours" in a and float(a["lock_hours"]) != lock:
            v = float(a["lock_hours"])
            if lock > 0 and v < lock:
                later["lock_hours"] = v
            else:
                S["lock_hours"] = v
                applied.append(f"{SET_WORDS['lock_hours']}: {lock:g} h -> {v:g} h")
        fresh = S["guard"]["floor_on"] and not self.S["guard"]["floor_on"]
        self.st["settings"] = validate_settings(S)
        if hasattr(self.ex, "wallet_includes_upnl"):              # how the exchange's wallet number is read can be switched while running
            self.ex.wallet_includes_upnl = bool(S["account"].get("wallet_includes_upnl", False))
        msg = ("applied now: " + ", ".join(applied)) if applied else "nothing applied now"
        if fresh:
            self.st["floor_fresh"] = True                         # turned on: the peak is taken afresh at the next check
            msg += ". The trailing stop measures from your equity as it is now"
        if later:
            test = copy.deepcopy(S)
            self._merge_change(test, later)
            validate_settings(test)
            self.st["changes"].append({"id": secrets.token_hex(3), "at": now + lock * 3600, "change": later, "made": now})
            flat = [f"{SET_WORDS.get(k, k)} = {_set_word(v, k)}" for sec, d in later.items() for k, v in (d.items() if isinstance(d, dict) else [(sec, d)])]
            msg += f"; applies after the {lock:g} h delay: " + ", ".join(flat)
        return msg

    @staticmethod
    def _loosens(sec, k, old, new):
        if sec == "bank":
            return k in ("destination", "coin", "network", "address")
        if k == "foreign_positions":
            return FOREIGN_RANK.get(new, 0) > FOREIGN_RANK.get(old, 0)
        d = LOOSER.get(k)
        return bool(d) and (new - old) * d > 0

    @staticmethod
    def _merge_change(S, ch):
        for sec, d in ch.items():
            if sec == "lock_hours":
                S["lock_hours"] = d
            else:
                S[sec].update(d)

    def _c_change_cancel(self, a):
        n = len(self.st["changes"])
        self.st["changes"] = [c for c in self.st["changes"] if c["id"] != a.get("id")]
        if len(self.st["changes"]) == n:
            raise ValueError("no such pending change")
        return "pending change cancelled"

    def _apply_due(self, now):
        due = [c for c in self.st["changes"] if c["at"] <= now]
        for c in due:
            S = copy.deepcopy(self.S)
            self._merge_change(S, c["change"])
            try:
                self.st["settings"] = validate_settings(S)
                self.log("control", f"pending change applied after the delay: {json.dumps(c['change'])}", alert=True)
            except ValueError as e:
                self.log("control", f"pending change dropped, it no longer fits the other settings: {e}", alert=True)
        if due:
            self.st["changes"] = [c for c in self.st["changes"] if c["at"] > now]

    def report(self):
        """Everything needed to review what the bot has been doing: the status the app shows, plus the full log it keeps
        (300 lines), every rule's own state and trade list, the fee settings and the banked history. Read-only; no keys."""
        r = copy.deepcopy(self.status)
        r["events"] = copy.deepcopy(self.st["events"])
        r["rules"] = [{**copy.deepcopy(s), "state": copy.deepcopy(self.st["strat"].get(s["id"], {}))} for s in self.S["strategies"]]
        r["fees"], r["banked"], r["started"] = dict(self.cfg["fees"]), copy.deepcopy(self.st["banked"]), self.st.get("started")
        r["hand"] = copy.deepcopy(self.st.get("hand", {}))        # positions placed by hand that are open now
        r["took"] = copy.deepcopy(getattr(self, "took", None))    # how long the last check took, and where the time went
        return r

    # ------------------------------------------------------------ status for the app
    def _publish(self, snap, now):
        st, S = self.st, self.S
        g, b, base = S["guard"], S["bank"], S["account"]["base_stake_usdt"]
        armed = g["floor_on"] and st["hwm"] >= base * g["floor_arm_multiple"]
        total = sum(p.notional for p in snap.positions)
        strategies = []
        for s in S["strategies"]:
            ss = st["strat"].get(s["id"], {})
            bk, last = ss.get("book") or {}, ss.get("last_close")
            book = {k: bk.get(k, 0) for k in ("pos", "n", "wins", "sum", "eq", "best", "worst", "msum", "liqs", "levsum")}
            book["lev"] = bk.get("lev") if bk.get("pos") else None
            book.update(since=bk.get("since"), trades=bk.get("trades", [])[-8:], entry=bk.get("entry") if bk.get("pos") else None,
                        open=(bk["pos"] * (last / bk["entry"] - 1)) if bk.get("pos") and last else None)
            strategies.append({**s, "target": ss.get("target", 0), "ready": ss.get("ready", False), "candle": ss.get("candle"),
                               "last_close": last, "move": ss.get("move"), "until": ss.get("until"), "ai": ss.get("ai"),
                               "volume_ratio": ss.get("volume_ratio"), "lev_why": ss.get("lev_why") if ss.get("target") else None,
                               "blocked": bool(ss.get("blocked")), "flow": ss.get("flow"), "book": book,
                               "lad": ss.get("lad"), "lstat": self._ls_split(ss.get("lstat")), "cool_until": ss.get("cool_until"), "fastsig": ss.get("fast"),
                               "plan": ss.get("plan"), "block": ss.get("block") if s["enabled"] and s["trade"] else None,
                               "wait": ss.get("wait") if (ss.get("wait") or {}).get("until", 0) > now and not ss.get("lad") else None,
                               "flip": ss.get("flip") if s.get("flip_on") and ss.get("lad") else None,
                               "tpu": ss.get("tpu") if s.get("tp_auto") else None,
                               "salert": ss.get("salert") if self.S.get("advisor") else None,
                               "rangef": ss.get("rangef") if now - (ss.get("rangef") or {}).get("t", -1e18) < 900 else None,
                               "grid": self._grid_card(ss.get("grid"), last) if s["kind"] == "grid" else None,
                               "err": ss.get("err") if now - (ss.get("err") or {}).get("t", -1e18) < 900 else None})
        orders_by, orders_other = self._orders_of(snap)
        owners = {(p.symbol, p.side): self._owner(p.symbol, p.side) for p in snap.positions}
        peek, prices = getattr(self.ex, "peek_price", None), {}
        for sym in dict.fromkeys([r["symbol"] for r in self.top] + [s["symbol"] for s in S["strategies"]]):
            try:
                v = peek(sym) if peek else None
            except Exception:
                v = None
            if v:
                prices[sym] = v
        self.status = {
            "time": now, "mode": self.cfg["mode"], "control": self.control, "paused": S["paused"], "off": bool(S.get("off")), "advisor": bool(S.get("advisor")),
            "exchange": self.exn, "can_bank": self.can_bank, "hold": st.get("hold"),
            "equity": snap.equity, "wallet": snap.wallet, "upnl": snap.upnl, "available": snap.available,
            "margin_used": sum(p.margin for p in snap.positions),
            "prices": prices, "order_options": {k: (list(v) if isinstance(v, tuple) else v) for k, v in getattr(self.ex, "ORDER_OPTIONS", {}).items()},
            "can_order": hasattr(self.ex, "place_order") and not self.dry, "max_leverage": MAX_LEVERAGE, "min_order_usdt": MIN_ORDER_USDT,
            "max_position_leverage": g["max_position_leverage"], "caps_on": g["foreign_positions"] == "cap", "resting_usdt": self._resting(),
            "base": base, "goal": base * g["goal_multiple"], "high": st["hwm"],
            "floor_on": g["floor_on"], "floor": st["hwm"] * (1 - g["floor_trail_pct"]) if armed else None, "floor_arms_at": base * g["floor_arm_multiple"],
            "account_leverage": total / snap.equity if snap.equity > 0 else None, "max_account_leverage": g["max_account_leverage"],
            "positions": [{"symbol": p.symbol, "side": p.side, "contracts": p.contracts, "notional": p.notional, "margin": p.margin,
                           "leverage": p.leverage, "upnl": p.upnl, "entry": p.entry, "mark": p.mark,
                           "x_equity": p.notional / snap.equity if snap.equity > 0 else None,
                           "owner": (owners[(p.symbol, p.side)] or (None, {}))[1].get("name"), "managed": (owners[(p.symbol, p.side)] or (None,))[0],
                           "liq": (p.entry * (1 - (1 if p.side == "long" else -1) * (1 / p.leverage - MMR)) if p.leverage and p.leverage > 1 else None),
                           "plan": self._plan_for(p, snap, now) if owners[(p.symbol, p.side)] is None and not self.dry and not S.get("off") and not S.get("advisor") else None,
                           "since": (st.get("hand", {}).get(f"{p.symbol}|{p.side}") or {}).get("t0"),
                           "orders": orders_by.get((p.symbol, p.side), [])} for p in snap.positions],
            "other_orders": orders_other, "orders_at": self._orders_at, "orders_error": self._orders_err,
            "trades": [t for t in self.st.get("trades", []) if t.get("live")][-200:],      # finished trades that had orders, for the Log
            "can_reset_practice": self.cfg["mode"] == "paper" and hasattr(self.ex, "reset"),
            "strategies": strategies,
            "cooldown_until": st["cooldown_until"] if st["cooldown_until"] > now else None,
            "bank_job": st["bank_job"], "banked_total": st["banked_total_usdt"], "banked": st["banked"][-20:],
            "bank_to": self._dest(), "lock_hours": S["lock_hours"],
            "changes": [{"id": c["id"], "at": c["at"], "change": c["change"]} for c in st["changes"]],
            "events": st["events"][-60:], "palerts": [dict(a) for a in st.get("palerts") or []],
            "market": self.market.status() if self.market else None,
            "board": list(getattr(self, "board", {}).values()),
            "top": self._top_rows(snap), "top_at": self._top_at or None,
            "coin_rule": (self._coin_template() or {}).get("id"),
        }
        if self.control:                                     # full settings only travel to a logged-in control session
            self.status["settings"] = {"account": S["account"], "guard": g, "bank": b, "lock_hours": S["lock_hours"]}
