# Trading bot v2.41 (WEEX)

A trading bot that runs on your own computer and a control app you open on your phone or desktop.

- **Strategies**: trend, breakout, MACD, RSI, Bollinger, confluence (several signals must agree), drop reversal, and AI decision (Claude API).
- **Signal stats**: every strategy's signals are recorded as 1x trades at the moment they appear, net of your fees. Hit rate and profit sit side by side.
- **Signals only or trading**: each strategy either just scores its signals or sends orders. New strategies start as signals only.
- **Risk control**: account TP (close all positions and take out the profit), trailing stop (close everything after a fall from the high), position limits, profit transfer to the spot wallet or to USDC on Solana.
- **Three modes**: `paper` (simulated account, live prices), `dry_run` (reads your real account, sends nothing), `live`.
- **Exchange**: WEEX. (Toobit was removed in v2.22.) See section 1b.
- **Top 10 coins by volume** with an On/Off button each, and fast (5-minute) settings on every signal strategy. See section 4.
- **Signal ladder** (new in v2.6): enters long or short when the fast signals agree, with the TP and the next DCA order resting on the exchange as limit orders, sized by each coin's volatility. See section 4.
- **Review page** (new in v2.6): one read-only address with everything the bot has done, for a second pair of eyes. See section 8b.
- **New in v2.41**: Advisor respects each strategy's **Range filter**: no message for a long near the top or a short near the bottom of the 24 h range. If the signals still agree once the price is back inside the range, the message comes then. The scorecard follows the held-back signals apart, so it shows whether the filter helps.
- **New in v2.40**: past candles (the scorecard catching up, backtests, Find settings) wait while most of WEEX's request allowance is in use, so live prices and the bot's checks keep their pace.
- **New in v2.39**: **the bot on a cloud server** (guide: [cloud/README.md](cloud/README.md)): one line installs it on a small Ubuntu server, where it starts by itself, starts again if it stops, and updates with the same button. **Move** (Settings): one file carries strategies, settings, open trades, history and the scorecard to another computer, without keys or password. Downloading it turns the bot here off, and it arrives switched off, so two bots never run one account. Connections share one list of pairs (less memory).
- **New in v2.38**: **Faster reactions.** While an order could fill, the bot reads your open positions every second and checks at once when one changes, so after a DCA fill the TP moves about a second later (before: up to 30 seconds), and the TP of a new trade goes out as soon as the position shows on WEEX (before: about 20 seconds). Signals are read 2 to 3 seconds after each 5-minute candle closes (before: up to a minute). Buttons act at once. **Chart** on every position, strategy and pair in the top 10: 5m to 1D candles with your entry, TP, DCA, SL, liquidation price and alerts drawn in; touch it to read a candle. **Price alerts** on the Futures tab: one message when a price or the PNL of a position (or of all positions) is reached. They also work with Advisor on or the bot off.
- **New in v2.37**: **Signal scorecard** (History > Signals, or Scorecard on the Futures tab): every signal is followed for 24 hours on 1-minute candles and scored. For each distance (0.5% to 5%) it shows how often the price went that far the signal's way before going that far against it (50% is a coin flip), how often it got there at all, how long that took and how far it went against you first; per coin and side, and by where the price was in its 24 h range. Signals still in the log from before this version are scored too. **Find settings** on each signal ladder and range reversal: tries hundreds of mixes of TP, DCA step, DCA orders, leverage (never more than yours) and sides on the older two thirds of 30 or 60 days, then runs the best ones on the newest third, which it has not seen. Only a pick that also beats your settings there gets a Use button.
- **New in v2.36**: the app reloads itself after the bot is updated, on every phone and computer that has it open, and stays on the same tab. It waits while a form is open or something is being typed. (A page opened before v2.36 does not know this yet: reload it by hand one last time.)
- **New in v2.35**: faster. **Prices, PNL, ROI and equity on the screen update every 2 seconds**, however long the bot's own check takes: one request reads every pair's last price, next to the checks. **The checks themselves are much shorter**: the library the bot talks to WEEX with waited 4 seconds before each price request, several times per check, five times slower than WEEX asks for. The pace now follows WEEX's published limit (500 weight per 10 seconds), and all open orders are read at once instead of pair by pair once that has proven complete. So the bot also sees TP hits, DCA fills and signals sooner. Settings > Program shows how long the last check took. Position cards say **Last price** (what the number always was), and PNL is counted from it. The pairs list shows the price too.
- **New in v2.34**: **One buy per 15-minute candle** (signal ladder, range reversal, Manual + DCA), on by default. After the first entry or a DCA fill, the next DCA order goes out only when the next 15-minute candle starts (:00, :15, :30, :45). If the price has already gone past that DCA price by then, it buys at the price then. The card shows when the next DCA order goes out. Off = DCA orders can fill back to back, as before.
- **New in v2.33**: Settings > **When this computer restarts**. *Start when Windows starts*: after a restart (Windows update, power cut) the bot starts by itself about a minute after Windows, before anyone signs in, and Windows starts it again a minute after a crash. Turning it on (at the computer itself) opens a window where Windows asks for your Windows password: a program that runs before sign-in needs it, Windows keeps it, the bot never sees it. It replaces "Start with Windows" from the icon (there is no icon by the clock before sign-in; open http://localhost:8787/). *Keep this computer awake*: Windows does not sleep while the bot runs.
- **New in v2.32**: grid results tell the whole story. While a grid runs, its card shows the open steps (e.g. short 5,544 USDT, -48 USDT at the price now) and the total if closed now. When a grid is switched off, edited or deleted while it holds a position, the stop message says what it still holds; that position stays open as yours, and when it is closed (in the app or on WEEX) its result is added to the grid's entry in Position history and its stats, not left out. Turning a grid off cancels only the grid's own orders.
- **New in v2.31**: on **1000PEPE**, an order over WEEX's max order size (10,000,000) goes out in equal parts under it: the TP, closes at market (TP reached, max holding time, max loss, Close), DCA orders, and your own orders from the app. A 17,740,600 TP is sent as 2 x 8,870,300. The bot keeps every part as its own. If WEEX refuses a later part of a limit order, the parts already placed are cancelled and the alert says so. Other pairs are not split.
- **New in v2.30**: the bot cancels only the orders it placed itself. A close order you put on a position the bot manages (a signal ladder, range reversal, or Manual + DCA), in the app or on WEEX, stays when the bot moves its TP and DCA orders after a fill or after your own add. The app now takes a limit close on such a position, shows it as your Close order (you can cancel it), and keeps the bot's own TP as the one you cannot. When WEEX leaves a position out of one answer, the bot looks again before it treats the trade as over (before, one such answer ended the trade and cancelled every order on the pair). Backtests start from your equity now.
- **New in v2.29**: Backtest fixes and a what-if. The buy-pressure filter is left out of a backtest (there is no history of it to replay; before, a strategy with it on made no trades at all), and the result says so. A strategy that could not trade says why. A signal ladder's backtest sheet has a button to run the same 30 days with fixed % instead of units, or the other way round, without changing the strategy.
- **New in v2.28**: the signal ladder and range reversal can set the **TP and the DCA step as a fixed %** instead of units: Edit > "Set TP and DCA as a fixed %" On, then TP % (default 0.75%) and DCA step % (default 1%: DCA orders 1%, 2%, 3%, 4% from the first entry). Off by default. A trade already open when you switch keeps its TP and DCA orders; the next trade uses the new numbers. With it on, "TP follows the day's volatility" is ignored.
- **New in v2.27**: tools for sideways markets and for checking settings before using them. **Grid** strategy (limit orders on every step of a price range), **Range reversal** strategy (buy the bottom / sell the top of a range), a **range filter** and a **max loss per trade** on the signal ladder, a **Backtest** button on each strategy, a **daily P&L report**, and **Open long / Open short buttons** on Advisor alerts. Every new setting has a plain explanation under it in the app. See "Sideways markets" and "Backtest" in section 4, and "Phone alerts" in section 2.
- **New in v2.26**: Install (one-tap update) no longer uses a script or a window. The running WeexBot.exe is renamed WeexBot.exe.old (Windows allows that), the checked new version is copied in under its name and started; it waits for the old one to close (ending it after 30 seconds if it is still there), starts, deletes WeexBot.exe.old and sends a phone alert "updated: the bot is running v...". Every build now tests a real update on Windows before the version is published. (v2.23 to v2.25 could hang on a black "find" window: install v2.26 by hand once.)
- **New in v2.25**: the bot asks WEEX for **isolated margin, combined mode** when it sets up a pair. In separated mode WEEX keeps every fill as its own position, so a TP or close order for the whole size is refused ("-1140 Parameter validation failed"). If WEEX still shows a pair as separated, the bot sends one alert naming the pair (again after 6 hours if it is still separated) and reads the separate positions as one.
- **New in v2.24**: updates come from `Poker-Manager-APP/WeexBot` without setting anything: Settings > Program version > Check for update works out of the box.
- **New in v2.23**: two changes.
  - **Review page without a password, on the bot's computer only.** `http://localhost:8787/review` shows everything the bot knows: positions, orders, every strategy's settings and state, and the full log with the exchange's exact answers. It is read-only and holds no keys. Through the tunnel or from another device it still needs the sign-in. This is the page Claude reads through your Chrome.
  - **One-tap updates.** Settings > Program version > Check for update. When a newer version is published, Install downloads the new WeexBot.exe, checks it against the release's SHA-256 file, closes the bot and starts it again with the new version (about half a minute; orders on WEEX stay where they are). It asks for your app password. The versions come from the GitHub repository set under "Update source"; whatever that repository publishes runs on this computer, so it should be one only you control. Run with Python, updates are still installed by unzipping.
- **New in v2.22**: two changes.
  - **WEEX close orders.** The TP and every close the bot sends (the close at the TP, reversals, Close all, your own Close in the app) now go to WEEX as close orders, the way the WEEX app sends them: Close long = SELL on the LONG side, Close short = BUY on the SHORT side, with no reduce-only flag. Before, they carried a reduce-only flag, and WEEX refused some of them with "-1140 Parameter validation failed". The TP is still a limit order at the TP price. If WEEX refuses a close order, the alert shows exactly what was sent and the last price.
  - **Toobit removed.** The bot runs on WEEX only. The exchange switch is gone from Settings, and Toobit API keys saved by an earlier version are deleted from the key file the first time v2.22 starts. The settings folder keeps its name, `%LOCALAPPDATA%\ToobitBot`, so your settings, keys and history carry over.
- **New in v2.21**: **Advisor**, an on/off switch on the Futures tab under "Turn the bot off". On, the bot only reads: it places, moves and cancels no orders, and each time a signal ladder's signals agree on long or short it sends a message to your phone with the price and where it sits in the last 24 h range. See "Advisor" in section 2.
- **New in v2.20**: **One DCA order at a time**, a switch on the Signal ladder strategy, on for every strategy after the update. Only the next DCA order waits on the exchange; the one after it is placed when that one fills. An exchange holds margin for every open order that adds to a position, so the DCA orders that have not been placed no longer take from your available balance. See "One DCA order at a time" in section 4.
- **New in v2.19**: two fixes.
  1. **An order the exchange refuses no longer stalls the trade.** On Dec 9 WEEX refused a trade's TP order (error -1140). The bot then stopped at that order at every check: the DCA orders were never placed, the trade was not closed when the price passed the TP, and limit orders placed by hand on that pair were cancelled every few seconds. Now a refused TP or DCA order is set aside and the rest goes on: the other orders are placed, the trade is closed at market price once the price reaches the TP (while the bot is running), nothing else on the pair is cancelled or redone, and the one missing order is tried again by itself every 2 minutes. The alert names the exact order (side, quantity, price) and the exchange's answer, and the strategy's card says the TP order is not on the exchange. Why WEEX refused that order is not known yet; the new alert gives what is needed to find out.
  2. **1000PEPE and other "per 1,000" contracts get their buy-pressure numbers from the coin itself.** The market feed has no spot market called 1000PEPE, so the buy-pressure filter had nothing to read and held back every new 1000PEPE position. It now reads PEPE's spot markets (the share of buying is the same for one coin and for a thousand), keeps the futures numbers of the 1000PEPE contract, and scales the spot price so the premium is right. A coin whose own name starts with 1000 and has its own spot market is left as it is.
- **New in v2.18**: **TP follows the day's volatility**, a switch on the Signal ladder strategy with one number, "TP on a slow day". On, the TP shrinks on a slow day so trades close sooner, and goes back out to the strategy's full TP on a volatile day. Off on every strategy until you switch it on. See "TP follows the day's volatility" in section 4.
- **New in v2.17**: **Reverse when the signals turn**, a switch on the Signal ladder strategy with one number, "Min. profit to reverse (USDT)". On, a trade that is more than that far in profit after fees is closed at market when the signals agree on the other side, and the other side then opens the normal way, starting with the first order's amount. Off on every strategy until you switch it on. See "Reverse when the signals turn" in section 4.
- **New in v2.16**: **Turn the bot off / on**, a master switch that works from anywhere you can open the app. Off, the bot does nothing at all on its own; the app stays reachable so you can turn it back on. See "The off switch" in section 2.
- **New in v2.15**: two things.
  1. **The account trailing stop has an on/off switch** (Settings > Risk control > Edit). Its three settings show only while it is on. Off, it never closes anything, and the Futures and Settings tabs say "Off". It is on after the update, as before. See section 6. (This part was sent as v2.14 shortly before; v2.15 includes it.)
  2. **Settings in plain words.** Every setting now says in one sentence what it does, and shows what your number comes to:
     - **Profit levels are typed as a % gain**, not as a multiple of the starting balance. An account TP that was "1.5" is now "50%", with "That is at 15,000 USDT" under it. The bot keeps the same level; only the way it is shown changed.
     - **Position size limits** show the USDT they come to at your equity right now.
     - **Strategy forms** show what "TP" and "DCA step" come to in % on that pair right now, and what the margin budget comes to in USDT.
     - Lists show what each choice does ("Reduce it to the limit", "Only alert me", "Leave it alone") instead of a code word.
     - The line that confirms a change uses the same words as the form ("Account TP: +50% -> +100%").
     - Some settings have new names; the table under "Words used in the app" lists them.
- **New in v2.13**: three things.
  1. **The same-side cooldown now counts from any position that closes on the pair.** Before, only a trade the strategy still held started the clock. A trade that had been released to Manual (by a change to the strategy's settings) or a position you opened yourself did not, and editing the strategy cleared the clock. So a released short could close at its TP and the strategy could open a new short seconds later. Now the clock starts whoever held the position, and it survives edits. See "Wait before re-entering the same direction" in section 4.
  2. **"Add DCA and TP orders?" for a manual position.** When a manual position appears, the app asks once whether to add the TP order and the DCA orders a signal ladder would place on it, and lists each order with its price and amount. Yes places them, No leaves the position as it is. A **DCA + TP** button on the position card opens the same question later. See "DCA and TP orders on a manual position" in section 2.
  3. **Failing checks are shown in the app.** When the bot cannot complete its checks (for example the exchange refuses the API key), the reason is on the screen: on the start screen until a first check has worked, as a notice above the tabs after that. Before, it was only in `bot.log`.
- **New in v2.12**: the program is now built as **WeexBot.exe**. Its settings folder keeps its earlier name, `%LOCALAPPDATA%\ToobitBot`, so your settings, keys and history carry over untouched. Also fixed: on Windows the build could stop at the check "broken and oversized requests are refused" with "An existing connection was forcibly closed by the remote host". The app now reads an oversized request to its end before refusing it, so the refusal reaches the sender.
- **New in v2.11**: the whole app now uses the words WEEX, Binance and most exchanges use, and the screens are laid out like an exchange's: a dark trading screen, Positions and Open orders tabs, position cards with Size, Margin, Entry price, Mark price, Est. liq. price, Unrealized PNL and ROI, and an order form with Limit / Market / Trigger, Amount, TP/SL and Open long / Open short. Nothing about how the bot trades changed. **One thing did change in the order form: Amount is now the size of the order, as on an exchange, not the margin.** See "Words used in the app" right below.
- **New in v2.10**: place orders yourself from the app (Open long and Open short under each pair, Add and Close on each position), Used margin and Available on the Futures tab, a Cancel button on each open order, and a running ladder takes an add you make manually into its own steps. See "Orders you place yourself" in section 2.
- **New in v2.9**: a wait before re-entering the same direction; a Log of finished trades, one line each, tap for the exact prices; coins can be turned off without closing their position; Save closes the window and a failure shows in red; commands run at once; a Demo-balance reset that keeps your strategies; whole positions tinted green or red; no test figures on the screens.
- **Leverage by volatility, minimum-order check, honest stats** (new in v2.8), all on the signal ladder. See "Signal ladder" in section 4.
- **Open orders on the Futures tab** (new in v2.7): under each position, the price its closing limit order sits at; tap the pair for every open order. See section 2.

**Upgrading from an earlier version:** quit the running program first (icon by the clock > Quit), otherwise the build cannot replace it. Unzip this version into a new folder, run `build_windows.bat`, start the new `WeexBot.exe`. Your password, keys, strategies and history are kept: they live in the settings folder, not in the program folder. The program and its folder keep the name ToobitBot so nothing moves.

## Words used in the app (v2.11)

| In the app now | Meaning | Before v2.11 |
|---|---|---|
| Demo / Read-only / LIVE | Simulated account / reads your real account, no orders / real orders | practice / dry run / LIVE |
| Futures tab | Equity, positions, open orders | Overview |
| History tab | Position history and the system log | Log |
| Total equity, Wallet balance, Available, Used margin | The account figures, as an exchange names them | Account equity, Wallet, Margin available, Margin in use |
| Unrealized PNL, Realized PNL, ROI | Open result, closed result, result as % of margin | open P&L, result |
| Size, Margin, Entry price, Last price, Est. liq. price | The position fields | position size, your money, entry, price now, liquidation price |
| Open long / Open short / Add / Close | Order buttons. Close does partial and full closes | Long / Short / Add / Reduce / Close |
| Amount (USDT) | Order size. Margin = amount / leverage | "Your money in this order" (that was the margin) |
| TP, SL | Take profit, stop loss | target or sale price, stop |
| DCA order | An order a ladder adds as the price moves against the position | re-entry, re-buy |
| Avg. entry price | Average price of all filled orders | average price |
| Strategy | A set of trading settings on one pair | rule |
| Auto-trading / Signals only | The strategy places orders / it only tracks its signals | Trading / Watching |
| Signal stats | Results of every signal counted as a demo trade | scoreboard |
| Pair (BTCUSDT) | The market | coin, market, BTC/USDT:USDT |
| Starting balance | Your trading capital | base stake |
| Account TP | The profit on the whole account at which the bot closes all positions. Typed as a % gain since v2.15 | goal |
| Account trailing stop | Closes all positions when the account falls back from its highest point. Can be switched off | floor |
| "Start protecting when the account is up" | The profit at which the trailing stop starts following (v2.14 and before: "Trailing stop: activation") | floor arm |
| "Then close everything after a fall of" | How far the account may fall from its highest point (exchanges call it the callback rate) | floor trail |
| Take profit now | Closes all positions and takes out what is above the starting balance | Cash out now |
| Profit taken out | What was transferred out so far | Banked |
| Risk control (Settings) | Account TP, trailing stop, position limits | Money rules |
| Max size of all positions together / Max size of one pair's position | Position limits, as a multiple of your account's equity (before v2.15: "Max total position size", "Max position size per pair") | size caps |
| "Wait before a riskier change applies" | Hours a change that raises risk waits (before v2.15: "Delay before a looser limit applies") | delay lock |
| Manual | A position or order you placed yourself | Placed by hand |

Positions, orders and history from before the update carry over; only the words on the screen changed. The app is dark at all times now, the way trading screens are. It keeps its own look and name: it is not a copy of the WEEX app.

## 1. Start it

**As a Windows program (recommended)**

1. Install Python once from python.org (tick "Add python.exe to PATH"). It is only needed to build the program.
2. Double-click `build_windows.bat`. It downloads the parts, runs every check on your computer and builds `dist\WeexBot.exe`.
3. Double-click `WeexBot.exe`. An icon appears by the clock and the app opens in your browser.
4. Create your app password on the first screen. The bot is now running in paper mode. No key is needed for paper mode.

The icon's menu: Open the app, Open the settings folder, Start with Windows, Quit.

**With Python instead:** `pip install -r requirements.txt`, then `python run.py`.

**Everything is set in the app** (Settings tab). There is no file to edit.

- **Risk control** and **profit transfer**.
- **Phone alerts**: follow the three steps on the card, then "Send a test alert".
- **Fees and timing**: your fee rates on the exchange in use, how often the bot checks the market, how long a sign-in lasts.
- **Who can open the app**: this computer only, or also devices on your home network.
- **Exchange**: WEEX.
- **API keys**: the exchange in use, Claude, Coinalyze. Paste once. Afterwards the app shows only "set" and the last four characters (nothing at all of the WEEX passphrase).
- **Mode**: Demo, Read-only, LIVE. Read-only and LIVE need the keys of the exchange in use. LIVE asks you to type LIVE. In Demo, **"Reset demo balance"** puts the balance back to the starting balance, closes every Demo position and order, and clears the trades and stats; your strategies, the coins that are on and your settings stay. "Erase everything" also removes the strategies and asks for the password.
- Keys, mode, exchange and access can be changed on the bot's own computer or over https, never over plain http, and always ask for the password again.

**Where things are kept**: the settings folder (`%LOCALAPPDATA%\ToobitBot` for the program, the project folder when run with Python).

| File | What it is |
|---|---|
| `vault.bin` | App password (as a hash) and API keys. On Windows it is encrypted by Windows and readable only by your Windows account |
| `config.toml` | The built-in starting defaults, created automatically. You never need to open it |
| `local.json` | What you chose in the app outside the trading strategies: mode, exchange, alerts, fees, access |
| `state_weex_<mode>.json` | Strategies, risk settings and history for that mode |
| `bot.log` | What the program would print |

Forgot the password: right-click the bot's icon by the clock and choose "Forgot the app password: create a new one". Your keys, strategies and risk settings are kept. (Run with Python: `python run.py --forget-password`.)

**About the Windows warning.** The program is not code-signed. Built on your own computer it does not carry the "downloaded from the internet" mark, so Windows does not show its download warning. A copy downloaded from somewhere shows "Windows protected your PC" once: More info, then Run anyway. If Smart App Control is on in Windows Security, it blocks unsigned programs outright; in that case run it with Python instead.

## 1b. WEEX

- **Fees.** WEEX 0.055% taker / 0.018% maker (VIP 3). Change them under Fees and timing if your tier changes.
- **Profit.** The bot does not move money on WEEX: at the account TP or the trailing stop it closes all positions, pauses and tells you how much is above the starting balance. You transfer it in the WEEX app and press Resume.
- **Keys.** WEEX needs three things under Settings > API keys: the key, the secret, and the passphrase you chose when you made the key.

**Making the WEEX key**

1. In WEEX, create an API key with **Read** and **Futures** ticked. Leave withdrawal off: this version never moves money on WEEX.
2. For the address allow-list, enter this computer's **public IPv4 address** (open `https://api.ipify.org` in a browser on this computer). WEEX does not take IPv6 addresses, so the bot talks to WEEX over IPv4 only.
3. A home address can change after a modem restart or an outage. WEEX then refuses the key until you update the address there; the app shows "WEEX refused the API key" with the reason.
4. A new or changed key can take about 15 minutes to work everywhere on WEEX.

**What is different on WEEX**

- **Profit is not transferred.** At the account TP or the trailing stop the bot closes the positions, pauses, and tells you how much sits above the starting balance (in the app and as a phone alert). You move it out in the WEEX app, or raise the starting balance, and press Resume. On Resume the account high restarts from what is in the account.
- **Sizes.** WEEX counts a position in the coin (0.01 BTC). The app shows it in contracts of the smallest quantity WEEX accepts for that market; the USDT value is what matters and is always shown.
- **Stops.** WEEX keeps stop orders apart from resting orders. When the bot closes a position it cancels both for that market. When a ladder replaces its TP order, stops are left alone.

## 2. The control app

| Tab | What is there |
|---|---|
| Futures | Total equity, Unrealized PNL, Wallet balance, Available, Used margin. **Positions** (each with Size, Margin, Entry price, Last price, Est. liq. price, TP / SL, Unrealized PNL, ROI, and Add / Close / Orders) and **Open orders** (each with a Cancel button). Account TP and trailing stop bar, Pause strategies, Take profit now |
| Strategies | The top-10 pairs by 24h volume with an Auto On/Off switch and Open long / Open short. Each strategy's signal and closed trades; Edit, Turn off, Start / Stop auto-trade, Copy to other pairs, Reset stats, Add strategy |
| Markets | What each pair is doing across exchanges: taker buy ratio on spot and perps, open interest, funding rate, long/short ratio, liquidations |
| Settings | Risk control (account TP, trailing stop, position limits), profit transfer, fees, API keys, trading mode, password |
| History | **Position history**: one line per closed position (pair, side, Realized PNL, ROI, how it closed); tap a line for every order and the close with exact prices, times and fees. **System log**: everything else the bot did and why |

Things worth knowing:

- **Where a position closes.** Each position card shows **TP / SL**: the price of its take-profit order and of its stop-loss, or "--" when there is none. Under it: how many DCA orders (or your own add orders) are open and the nearest one. **Orders** on the card opens the full list: type, side, price, amount and distance from the last price. The list is read from the exchange itself (every 15 seconds, and right after the bot sends or cancels an order), so it shows what is really on the exchange, also in Read-only mode. In Demo mode it shows the simulated orders. Orders on a pair with no position are listed in the Open orders tab.
- For about 20 seconds after a ladder's first entry there is no closing order yet: the bot waits for the exchange to show the position before it places the TP and the DCA orders.
- **Green or red.** Unrealized PNL and ROI are green in profit and red in loss. Buy-side buttons and orders are green, sell-side ones red.
- **Save.** Pressing Save (or any confirm button) closes the window at once. The answer comes as a message: what was done, or in red "Not saved: ..." (for an order: "Order failed: ...") with the reason; a red message stays until you tap it.
- **Commands run at once.** A check that is under way gives way to a command between two strategies, so a change is applied within a second or two. If the bot is still busy when the app stops waiting, the message says the change is queued, and it is applied right after.
- **Close** on a position also switches its strategy to signals only. Otherwise the strategy would reopen it on the next check. It works the same for a coin that is off.
- **Close all** also pauses the strategies until you press Resume.
- **Pause** stops entries and exits. The account TP, the trailing stop and the caps keep acting.
- **Turn the bot off** stops everything, those included. See "The off switch" below.
- Editing a strategy's own settings resets its stats, because the old record belongs to the old settings. Name, leverage, on/off, trading/signals only and the wait between ladders can be changed without that.
- Switching a ladder strategy from signals only to trading drops a ladder it was only watching, so the next agreeing signal sends orders.
- Each mode keeps its own strategies, risk settings and history. Settings > Mode > Reset starts a mode again from the built-in defaults.

### The off switch (v2.16)

**Where.** Futures tab, bottom of the first card: **Turn the bot off**. While it is off, a red card at the top of every tab says so and holds **Turn the bot on**, and the mode tag in the header reads "LIVE · OFF". It works the same on this computer and through the remote address.

**Off means the bot does nothing on its own.** Its checks only read the account, so the app still shows your equity, positions and open orders.

| While off, the bot does not | So |
|---|---|
| run any strategy | no position is opened, added to or closed by a signal |
| place, move or cancel any order | a TP is not moved after a DCA fill; leftover DCA orders are not cancelled after a TP fill |
| act on the account TP, the trailing stop or the position limits | nothing is closed or reduced, whatever the equity does |
| file trades or send trade alerts | the history catches up when it is turned on |

**What still happens.** Orders that are already on the exchange belong to the exchange: a TP, SL or DCA order can still fill while the bot is off. The confirmation says how many there are. Cancel the ones you do not want from Open orders, or close the position.

**Your own taps still work while it is off:** Close, Close all, Add, manual orders, Cancel on an order, and every setting. Two things are refused because they need the bot's checks: Take profit now, and DCA + TP on a manual position.

**It stays off** until you turn it on, also after the program or the computer restarts. Pause is kept apart: strategies that were paused are still paused after you turn the bot on.

**Turning it on.** The bot picks up at its next check. A fill or a close that happened on the exchange meanwhile is counted then (a ladder's TP moves to the new avg. entry price; a closed trade is filed and its leftover DCA orders are cancelled). The trailing stop measures from your equity at that moment, so it does not fire on the spot because of a fall during the break. The account TP and the position limits act on what they find.

A phone alert is sent each time the bot is turned off or on.

### Advisor (v2.21)

Futures tab > **Turn Advisor on**. The header reads LIVE · ADVISOR and a card at the top says Advisor is on.

| | Advisor on |
|---|---|
| New trades | none: no strategy opens a position, on the exchange or on the books |
| Orders | none placed, moved or cancelled. Orders already on the exchange stay and can still fill; a TP is not moved after a DCA fill |
| Account TP, trailing stop, position limits | not acting |
| Your own buttons (order, Close, Add, Cancel) | work as usual; "DCA + TP" on a manual position is not offered |
| Messages | one per signal, for every switched-on Signal ladder strategy |

**The message** (ntfy, title "signal"): `BTCUSDT LONG: 5 of 7 signals agree. Price 92,410. 24 h range 90,100 to 92,600: price at 92% of it, near the top. Against: RSI, 15 min. Neutral: Bollinger, 15 min. (Signal ladder BTC. Advisor: no order placed.)`

- It is sent when the signals come to agree (the strategy's "Signals that must agree" number), long or short, also on a long-only strategy.
- The same side is not sent again while the signals keep agreeing, or within 30 minutes after the last one for that strategy. The other side is sent at once.
- "Near the top" = in the top 20% of the last 24 h of 15-minute closes; "near the bottom" = the bottom 20%.
- The off switch overrides Advisor: off sends nothing. Advisor stays on after a restart until you turn it off.

### Phone alerts: daily report and buttons (v2.27)

- **Daily report**: at 21:00 by default (this computer's clock), one message: balance and its change since the last report, the day's closed trades with their result after fees per strategy, open positions, running grids, Advisor signals. Change the time or turn it off: Settings > Phone alerts > Daily report.
- **Buttons**: once you have opened the app through your tunnel address (https://...), the bot remembers that address. Then a tap on any alert opens the app, and each Advisor alert has **Open long** / **Open short** (opens the order form for that pair; you still review and confirm) and **Open the app**. Change the address: Settings > Phone alerts > Button address (needs your password).

### Manual orders

**Where.** On the Strategies tab every pair in the list has **Open long** and **Open short**. On the Futures tab every position has **Add**, **Close** and **Orders**. With a position open, the pair's buttons on the Strategies tab read Add and Close too.

**The order form** is laid out like an exchange's:

| Field | What it is |
|---|---|
| Leverage · Isolated | 1x to 20x, isolated margin. Adding to a position uses the leverage it already has |
| Limit / Market / Trigger | Order type. Trigger (WEEX only): a market order placed once the price reaches the trigger price; to open a long it sits above the last price, to open a short below it |
| Price (USDT) | Limit price. A buy below the last price (or a sell above it) stays as an open order; priced the other way it fills at once |
| Amount (USDT) | **The size of the order**, as on WEEX and Binance. Margin = amount / leverage and is shown under the field |
| 25% / 50% / 75% / 100% | Share of Max open |
| Available / Max open | Available balance, and the largest order your balance and your position limits allow at the chosen leverage |
| TP/SL | TP trigger price and SL trigger price. Each closes the position at market price when reached |
| Time in force | GTC, IOC or FOK, for limit orders |

The box above the button shows the margin, the quantity in coin, the est. liq. price and, when adding, the new avg. entry price. In LIVE mode a "Confirm order" window repeats the order before it goes out.

**Close.** One button for a partial or a full close. The form opens at 100% of the position at market price; tap 25% / 50% / 75% or type an amount for a partial close, or pick Limit to close at a price.

**Orders.** Lists the position's open orders the way an exchange does: Limit / Trigger / TP / SL, Open long / Close long and so on, price and amount. Each has a Cancel button, except a running strategy's own TP order (the strategy would put it back). The **Open orders** tab on the Futures screen lists every open order on the account.

**Not available through this connection:** Post only, trailing stop, editing an order (cancel it and place a new one), cross margin.

**Who manages a position.** Each position shows a strategy's name or **Manual** at the top right.

- **A position you open on a pair with no position is Manual.** No strategy touches it: none adds a TP or closes it. A strategy on that pair stands aside until it is closed, and a ladder does not open on top of it. It closes at your TP or SL, or when you close it. It is filed in the History tab as Manual.
- **An order on a pair where a signal ladder is running joins the ladder.** A market order counts as one more filled order: at the bot's next check (a few seconds) the TP order moves to the new avg. entry price and covers the whole position. A limit order that stays open becomes one more DCA order of the ladder. TP/SL and trigger orders are rejected there, because the ladder sets the TP.
- **A partial close on a ladder's pair** makes the position smaller; the ladder carries on with the rest and counts the closed part in its realized PNL. A full close also turns auto-trade off for that strategy, so it is not reopened.
- **Adding to an ordinary strategy's position** (trend, breakout and the like) is allowed; the strategy closes all of it on its exit signal, and cancels any open order on that pair when it does.
- **One side per pair** (one-way mode). With a long open, Open short is not offered on that pair: close first.
- **Your position limits apply** (Settings > Risk control: 2x equity per pair and in total unless you changed them, counting a ladder's open DCA orders). An order over them is rejected with the numbers. A limit order that fills later can still put the account over; the bot then reduces the largest position, as it always does.
- **Paused** stops the strategies, not you: manual orders still go through. In Read-only mode no orders can be placed. While a take profit (close all) is running, orders wait.

The realized PNL of a manual trade in the History tab is worked out from the prices the bot saw, at your fee rates. The exchange's own position history is the exact record.

### DCA and TP orders on a manual position (v2.13)

**The question.** When a Manual position appears, the app opens **Add DCA and TP orders?** once. It does so wherever the position was opened: from the app's order form, on the exchange itself, or a strategy's trade that was released to Manual. It lists every order it would place: the TP (a limit order for the entire position) and each DCA order with its price and amount, then the size, extra margin, avg. entry price and est. liq. price if every DCA order fills. **Yes** places them. **No** places nothing, and the app does not ask about that position again on that device. The **DCA + TP** button on the position's card opens the same list at any time while the position is Manual.

**Which orders.** The same ones a signal ladder places, worked out from the pair's current volatility:

| Order | Price | Amount |
|---|---|---|
| TP | the strategy's "Take profit (TP)" setting, counted in the pair's usual 15-minute moves, from the entry price | the entire position |
| DCA order 1, 2, ... up to "Max DCA orders" | one "DCA step" apart, starting one step from the entry price | the size of your position each (with a "DCA size multiplier" other than 1, each is that x the one before) |

The settings come from the signal ladder on that pair; if there is none, from the strategy your Markets list uses, else your first signal ladder, else the standard Signal ladder settings. The sheet names which. The leverage is the position's own.

**Fewer DCA orders than the strategy's number** are offered when the next one would sit at or past the liq. price, be under the exchange's min. order size, put the position over your position limits (Settings > Risk control), or need more margin than is available. The sheet says which.

**A position already behind its entry price** by more than a quarter of a step gets its DCA orders spaced from the last price, so none is placed where the price has already been. **A position already past the TP it would get** is offered no plan, and the button is not shown.

**After Yes** the position's card reads **Manual + DCA**. At the bot's next check (a few seconds) the orders are on the exchange. From then on it is handled the way a signal ladder's trade is: after each DCA fill the TP moves to the new avg. entry price and covers the whole position; when the TP fills, the DCA orders left over are cancelled; Add and Close work as on any ladder; each DCA order has its own Cancel. Limit orders that were already open on the pair are cancelled and replaced by these (the sheet says how many); TP/SL trigger orders you set stay. There is no time limit on such a trade. It is filed in the History tab as Manual + DCA, and it does not appear on the Strategies tab. The pair's own strategy stands aside until it is closed, then waits out its same-side cooldown.

**What Yes refuses,** placing nothing: the position changed since the list was shown, or the price has reached the TP or the first DCA order since then (that order would fill at once). Open DCA + TP again for the current list. Read-only mode places no orders.

## 3. Opening it on your phone

**Away from home (the intended setup):** a Cloudflare Tunnel publishes `http://localhost:8787` on a subdomain of a domain you own, over https, with Cloudflare Access in front so only your Google account gets through. The bot keeps listening on this computer only. Cloudflare's dashboard changes often, so ask me when you are ready and I will look up the current screens and walk you through it (about 10 minutes).

**On home Wi-Fi only:** Settings > Who can open the app > "Also allow devices on my home network", then open `http://<computer's address>:8787/` on the phone. This is plain http: fine on a network you trust. Keys, mode and access stay locked from there.

On the phone, use the browser's "Add to Home screen" and it opens like an app. (From v2.5 this also works full-screen behind Cloudflare Access. If the icon was added with an older version, remove it and add it again.)

## 4. Strategies and what my tests found

| Type | Strategy | Test result |
|---|---|---|
| Trend | Long while the fast average is above the slow one | BTC daily 10/30 in 2025-26: -9% while holding lost 36%. Value = being out during falls |
| Breakout | Long after a new high of the entry window | Did not beat the plain trend strategy |
| MACD | Long while MACD is above its signal line | Not tested on its own; a moving-average cross in another form |
| RSI, Bollinger | Buy weakness, sell the recovery | Indicator strategies of this kind did not survive fees |
| Confluence | Enters when N of the listed signals agree | Not tested; stats will show |
| Ladder | Buy a fast fall, TP order above the avg. entry price, DCA order lower in fixed steps, time limit | See "The ladder" below: positive in all three periods, and ahead of random entries with the same exits |
| Signal ladder | Enters long or short when N of 7 fast signals agree; TP and DCA orders rest on the exchange, sized by volatility | See "Signal ladder" below: reached its TP 96-98% of the time on BTC at 10x; the average per ladder is too small to tell apart from zero |
| Drop reversal | Long after a fast fall, sold after a fixed time | BTC 3%/60 min, sold 4 h later: +44 and +47 bp before fees (2014-22, 2023-24), then -32 bp (2025-26) |
| AI decision | Claude answers long / short / flat at each interval | Cannot be backtested; the stats is its only evidence |

Options on every strategy: market, long only, a volume filter (enter only on a candle with at least N times the average volume), and the leverage mode below. "Copy to other pairs" puts the same strategy on other coins, each copy starting as signals only.

### Small steps: buy a 0.5% drop, DCA every 0.5%, sell 0.5% above the average

Two ladder presets ("Small steps, 3x" and "Small steps, 10x") run this strategy: a ladder starts when BTC falls 0.5% inside 15 minutes, adds a DCA order after each further 0.5% fall (same size), and its TP order sits 0.5% above the avg. entry price. It is held until it sells, up to 30 days.

Tested on BTC minute data, 2020-22 / 2023-24 / 2025-26, isolated margin, one ladder at a time, results on the money set aside for the ladder, after fees (market in, TP order out):

| Leverage, DCA orders | Won | Liquidated | Average per ladder |
|---|---|---|---|
| 3x, 4 DCA orders | 99.4% / 99.0% / 98.4% | 0.3% / 0.0% / 0.2% | +0.09% / +0.24% / -0.18% |
| 5x, 4 DCA orders | 99.2% / 99.0% / 98.5% | 0.7% / 0.4% / 0.9% | +0.06% / +0.17% / -0.34% |
| 10x, 4 DCA orders | 98.2% / 98.4% / 97.6% | 1.8% / 1.5% / 2.4% | -0.14% / +0.07% / -0.67% |
| 3x, 8 DCA orders | 99.6% / 99.5% / 98.8% | 0.2% / 0.0% / 0.1% | +0.01% / +0.21% / -0.29% |
| 5x, 8 DCA orders | 99.4% / 99.5% / 99.0% | 0.5% / 0.1% / 0.7% | -0.04% / +0.32% / -0.27% |
| 10x, 8 DCA orders | 98.8% / 99.0% / 98.4% | 1.2% / 0.9% / 1.6% | -0.14% / +0.10% / -0.53% |

- Almost every ladder sells at a profit: 97.6% to 99.6%.
- A win is about 1% to 4% of the ladder's money. A liquidation is all of it, and so is most of a ladder that never comes back. Those few decide the average.
- At 10x the average was -0.14% / +0.07% / -0.67% per ladder with 4 DCA orders. At 3x it was +0.09% / +0.24% / -0.18%.
- Started at random minutes instead of after a 0.5% drop, the same ladder did slightly worse, so the drop entry adds a little. With a 24-hour time limit instead of holding, every version was negative.

"BTC returns to its 200 EMA", tested: bought when BTC closed 1% or more under the 200 EMA and held until it next closed at or above it.

| Candles | Back at the 200 EMA above the entry price | Average result | Fell 9.5% or more first (a 10x liquidation) |
|---|---|---|---|
| 15 min | 75% / 70% / 68% | +0.00% / +0.14% / -0.12% | 7.7% / 2.7% / 4.0% |
| 1 hour | 77% / 79% / 69% | -0.08% / +0.38% / -0.08% | 15.0% / 9.7% / 7.6% |

Price did come back to the average every time. In 21% to 32% of cases the average had moved down to meet it, below the entry price.

### Top 10 coins: one button per coin

On the Strategies tab (to the right on a wide screen, on top on a phone) is the list of the ten futures coins with the most 24-hour volume on the exchange in use, read from the exchange every 10 minutes. Only crypto USDT perpetuals are listed; gold and stock contracts are left out.

- **On** copies the chosen strategy to that coin, with its speed, size and long/short setting, and starts it trading. "Change strategy" picks which strategy that is; "Add strategy" makes a new one.
- **Off** means no new trades on that coin. A position that is open stays, with its TP and DCA orders, and finishes on its own; the list keeps showing it until it closes. To close it now, use Close on the Futures tab.
- A coin that is on stays listed even after it leaves the top ten, so it can always be turned off.
- All positions together stay under the cap in Risk control. With a strategy sized at 1.5x equity and a 2x cap, the first coin takes 1.5x and the next ones get what is left. For ten coins, lower the strategy's size (for example 0.2x) or raise the cap.

### Signal ladder: enter on agreeing signals, long or short

The strategy for several quick trades a day. It is one of the types under "Add strategy", and it can be the strategy behind the top-10 buttons ("Change strategy").

**Entry.** It reads seven fast signals from closed candles: trend (9/21 averages) on 5-minute, 15-minute and 1-hour candles, and MACD, breakout (24/8), RSI and Bollinger on 15-minute candles. When the number you set (5 by default) point the same way, it enters that way at the market price. Up = long, down = short. The card shows the seven arrows and the count while it waits.

**Sizes by volatility.** One unit is the coin's average 15-minute move over the last 24 hours (BTC: a median of 0.14% in 2025-26, 0.22% in 2020-22). TP and DCA order spacing are set in units, 4 each by default, so on BTC the TP sits about 0.56% from the avg. entry price and a DCA order every 0.56%; a jumpier coin gets wider ones automatically. Neither goes under 0.2%.

**Leverage by volatility.** The leverage in the strategy is the most it may use. Wider spacing needs lower leverage, or the last DCA orders sit beyond the liq. price and can never fill. So for each ladder the bot uses the highest leverage at which every DCA order still fills before liquidation, with one more step of room after the last. With four equal DCA orders that is about 1 / (3 x spacing + 0.5%): a spacing of 0.87% (BTC) keeps 10x, 5.5% gives 5x, 6.5% gives 4x. The money set aside for the ladder stays the same, so at lower leverage the entries are smaller. The card shows the leverage it would use before any signal, and the log says when it was lowered.

**Smallest order.** Every market has a smallest order. If a strategy's entries are below it, the exchange refuses them. The bot checks this before a ladder starts (at the highest price a DCA order can sit at). If the entries are too small, the card shows **NOT TRADING** with the size needed ("needs 10.7% of equity per ladder at 4x"), one alert is sent, and the ladder is kept on the bot's books only. The same tag and reason appear when a ladder does not fit under the max total position size, when another position is open on the coin, or when the exchange refuses a DCA order.

**Orders.** Right after the entry the bot places, as resting limit orders on the exchange: the TP (reduce-only, for the whole position) and the next DCA order at its price (every DCA order at once when "One DCA order at a time" is off, see below). Resting orders fill at the maker fee. When a DCA order fills, the bot moves the TP to the same distance from the new avg. entry price and leaves the other DCA orders where they are. When the TP fills, the DCA orders that never filled are cancelled. A DCA order that fills only in part is topped up for the rest, not doubled.

**Arithmetic at 10x on WEEX VIP 3.** TP 0.56% of price = 5.6% of the entry's margin. Fees: 0.055% in (taker) + 0.018% out (maker) = 0.073% of the position = 0.73% of the margin. A ladder that ends at the TP after its first entry makes about 4.9% on that entry's margin, which is one fifth of the ladder's money: about +1% of the ladder's money. A liquidated ladder loses all of the ladder's money.

**What my test found** (BTC, 1-minute prices, held until TP or liquidation, results on the ladder's money after fees, 2020-22 / 2023-24 / 2025-26):

| Setting | Ladders a day | Reached TP | Liquidated | Average per ladder |
|---|---|---|---|---|
| 5 of 7, TP 4 units, 4 DCA orders, 10x | 1.8 / 1.5 / 1.1 | 96.0 / 97.5 / 97.7% | 4.0 / 2.3 / 2.3% | +0.01 / +0.24 / +0.29% |
| Same at 5x | about 1.1 | 97.9 / 98.8 / 98.0% | 1.7 / 0.6 / 1.1% | +0.26 / +0.61 / -0.14% |
| 4 of 7, 10x | about 1.5 | 95.3 / 97.2 / 96.4% | 4.7 / 2.1 / 3.3% | -0.46 / +0.37 / -1.06% |
| 4 of 7, TP 2 units, 10x | 4.3 / 3.3 / 2.6 | 98.0 / 97.7 / 98.5% | 1.9 / 1.1 / 1.4% | -0.39 / -0.25 / -0.55% |

The averages are too small to tell apart from zero, and entries at random moments reached the TP as often: the ladder, not the signal, produces the high share of wins, and the liquidations take back about what the wins make. One coin gives 1 to 2 ladders a day whatever the entry strategy, because a ladder is busy until it ends. Three or four coins give about five a day. Only BTC was tested.

**What happens at the TP, and what I tested instead** (BTC 2020-2026, 10x, about 3,500 ladders per version, average per ladder on its money after fees; the noise on each figure is about 0.6%):

| At the TP | 5 of 7 | 4 of 7 |
|---|---|---|
| Close; next ladder at market when the signals agree (what the bot does) | +0.19% | -0.29% |
| Signals still agree: move the TP one step out, stop a quarter step behind | -0.03% | -0.51% |
| Same, stop half a step behind | +0.02% | -0.59% |
| Close; re-enter only with a resting order 1 unit back | +0.19% | -0.75% |
| Close; same direction again only on a fresh signal | -0.10% | -0.44% |
| Close; wait 30 minutes | +0.02% | -0.06% |

No version is better than the current one beyond the noise. With "move the TP", the signals still agreed at the TP in 63 to 82% of ladders (they lag the price), and the result was lower than the current behaviour in all four comparisons. A close-and-reopen costs about 0.09% of the entry in fees and slippage. Liquidations decide the result: a liquidated BTC ladder loses about 98% of its money, a won one makes about 3.4%, so the break-even is about 3.4% of ladders liquidated; the test had 3.1% (5 of 7) and 3.7% (4 of 7).

**Wait before re-entering the same direction.** After a position on a pair closes (TP, liquidation, closed manually, closed on the exchange), no new one starts the same way on that pair for the minutes set on the strategy (60 to start with; 0 = no wait). The other direction can start right away if the signals agree. The card shows "No new short until 9:45 PM" while it applies. **Since v2.13 the clock starts from any position that closes on the pair**: the strategy's own trade, a trade it released to Manual, a Manual + DCA position, or a position you opened yourself. It is kept apart from the strategy's own state, so changing the strategy's settings does not clear it. A manual position that has closed is filed at the start of a check, before any strategy looks at the pair, so a strategy cannot reopen the pair in the check that notices the close. A partial close does not start the clock. A signals-only trade on the bot's books does not hold back real positions. The setting can be changed while a trade is open.

**One DCA order at a time (v2.20, on unless you switch it off).** Strategies > the strategy > Edit > "One DCA order at a time".

| | On (the default) | Off |
|---|---|---|
| On the exchange | the TP order and the next DCA order | the TP order and every DCA order |
| Available balance | margin is held for one DCA order | margin is held for all of them from the start |
| When a DCA order fills | the TP moves, and the next DCA order is placed at the bot's next check | the TP moves, the other DCA orders stay |
| Bot off, PC off or no internet | only the DCA order already on the exchange can fill | every DCA order can still fill |

- The plan is the same either way: the same number of DCA orders, prices and amounts. The strategy's card shows the next DCA order and how many are still to be placed.
- **A fast move.** If the price has already passed the next DCA order's price when the bot places it, the exchange fills it at once at the market price (a better price than the order's own) and charges the taker fee for it, where a resting order pays the maker fee.
- **Not enough balance.** If the available balance is in use elsewhere when the next DCA order is due, the exchange refuses it. The bot then says so in an alert (with the order and the exchange's answer), shows it in red on the strategy's card, and tries that one order again every 2 minutes.
- **The bot's own limit is unchanged.** "Max size of all positions" in Settings still counts the DCA orders that have not been placed, so a trade's whole plan keeps fitting under it. Only the exchange's available balance is freed.
- **Your own limit orders** on a pair with a running trade are always on the exchange. **Cancelling** the DCA order that is on the exchange takes it out of the plan, and the one after it is then placed.
- **Changing the switch while a trade is open** keeps the trade: at the next check the bot cancels the extra DCA orders (switched on) or places them all (switched off). A trade that was open before the update gets the same treatment the first time the bot checks it.
- **DCA + TP on a manual position** follows the switch of the strategy the plan comes from; the question's sheet says when only DCA order 1 is placed.

**TP follows the day's volatility (v2.18, off unless you switch it on).** Strategies > the strategy > Edit > "TP follows the day's volatility", right under "Take profit (TP)". Switched on, "TP on a slow day" shows under it (1 unit to start with).

How the TP is set with it on:

| The pair is moving | TP distance |
|---|---|
| half as much as it usually does, or less (a slow day) | "TP on a slow day" (1 unit) |
| one and a half times its usual, or more (a volatile day) | "Take profit (TP)", the strategy's full number (4 units) |
| anything in between | a straight line between the two, to the nearest quarter unit. A usual day (1.0x) is halfway: 2.5 units |

- **How the day is measured.** The average size of the pair's hourly moves over the last 24 closed hours, divided by the same average over the days before that (WEEX gives 300 hourly candles, so about 11 more days). 1.0x means a usual day for that pair. Each pair is compared with itself, so BTC and a meme coin are each judged by their own normal. The reading is redone as each hour closes.
- **A unit is still the pair's usual 15-minute move**, which is itself smaller on a slow day. So the TP in % falls twice over on a slow day: fewer units, of a smaller unit. Example with a 0.70% unit on a usual day: the full TP is 2.80%. On a slow day with a 0.35% unit, 1 unit is 0.35%, where the full TP would have been 1.40%. The TP is never set closer than 0.20%.
- **Open trades follow too.** While a trade is open its TP order is moved when the day's reading changes the distance by half a unit or more (smaller changes are left alone, so the orders are not redone for nothing). The distance is counted from the avg. entry price, in the unit the trade was opened with. If the TP moves in behind the price, the trade is closed at market at once, in profit. The log says each time: "BTCUSDT is moving 0.62x its usual, so the TP goes from 61,212.2 to 60,387.1 (1.25 units, 0.63% from the avg. entry price)."
- **The DCA step is not changed** by this setting.
- **The card shows it:** "Next trade: TP 0.63% (1.25 of 4 units: BTCUSDT is moving 0.62x its usual, between slow and volatile)".
- With no reading (under three days of candles, or the exchange not answering) the full TP is used, as before.
- Switching it on or off, or changing the slow-day number, does not release an open trade or reset the stats. Switched off, an open trade keeps the TP it has.
- DCA + TP on a manual position offers the TP the strategy would use that day. Once you tap Yes, that position's TP stays where you agreed to it.
- A signals-only strategy does the same on the bot's books.

**Reverse when the signals turn (v2.17, off unless you switch it on).** Strategies > the strategy > Edit > "Reverse when the signals turn". Switched on, "Min. profit to reverse (USDT)" shows under it.

What it does: while the strategy has a trade open, it keeps reading the seven signals. The trade is closed at market price, its TP and DCA orders are cancelled, and the other side opens, when all three of these hold:

| # | Condition | Detail |
|---|---|---|
| 1 | The signals agree on the other side | As many as "Signals that must agree", the same count that opens a trade |
| 2 | The trade is in profit by more than your minimum, after fees | Profit if all of it were closed now at the market price, less the fees paid to open it (taker on the first order, maker on filled DCA orders) and the taker fee to close it, with the slippage allowance from Settings > Fees. It is the figure the History then shows as Realized PNL |
| 3 | The bot would open that side if the pair were flat | Current market data; no same-side cooldown running for that side; "Long only" off for a short; the buy-pressure filter, if set; the leverage and size checks; room for the whole new trade under "Max size of all positions"; no other position or manual order on the pair; strategies not paused, the bot on, no cooldown after the trailing stop |

How it goes: the close is one check, the open the next one after the exchange shows the pair flat (about 20 seconds). The new trade is an ordinary one: the first order's amount as the strategy sizes it now (not the size the closed trade had grown to), then its TP and DCA orders. If the signals stop agreeing in those seconds, nothing opens and the strategy waits for its next signal.

- The closed trade is filed in the History as "Reversed (signals turned)", and an alert says so.
- The close starts the same-side cooldown for the side that was closed. So a long reversed into a short cannot flip straight back into a long: the long side waits out "Cooldown for the same side" first, and the short has to be in profit by your minimum.
- With a minimum of 0, any profit after fees reverses.
- The strategy's card says where it stands: "Signals now point short (5/7). No reversal yet: its profit after fees is +4.59 USDT, not above 25.00."
- Changing either setting does not release an open trade or reset the stats.
- Only the strategy's own trades are reversed. Manual and Manual + DCA positions never are.
- A signals-only strategy does the same on the bot's books, so its record shows what the setting would have done.

**Trading strategies keep nothing on the books.** A strategy that trades either sends its entry or shows NOT TRADING with the reason; it does not run a pretend ladder instead. While the bot is paused nothing starts at all. Only a signals-only strategy (or Read-only) keeps ladders on the bot's books, and those are listed apart from real trades and never appear in the History tab.

**How a closed position is filed.** When a position is gone, the bot looks at where the price went since it last saw the position open (one-minute highs and lows), not at where the price is at that moment: reached the TP = TP, at the TP price; reached the liq. price = liquidated; neither = closed outside the bot, at the price when the bot noticed. A position closed from the Futures tab is filed at once as closed manually.

**Signal stats.** Trades that sent orders are counted apart from ladders a signals-only strategy kept on the bot's books. Only the first line is in the account.

**Money and the cap.** "Money for the whole ladder" is the share of equity set aside for all five entries; it is the most one ladder can lose. Its full size is that share x the leverage used: 5% at 10x = 0.5x equity, 5% at 5x = 0.25x. The max total position size (Settings, 2x by default) has to hold every ladder at full size, counting DCA orders still resting, so 5% at 10x fits four coins. A ladder that does not fit is not started; the card shows NOT TRADING and the room left.

**Paused, switched off, deleted.** Paused: nothing new starts; the resting orders of an open trade stay and its TP still follows the average. "Stop auto-trade" on the card, or Off in the top-10 list, in the middle of a trade: that trade finishes on its own, no new one starts. "Turn off", "Delete" or a change to the strategy's settings (other than the same-direction wait) in the middle of a trade: its DCA orders are removed, the position keeps its TP order, and from there it is yours to manage.

### Sideways markets (v2.27)

Words used below:
- **Range**: the lowest to the highest price over a stretch of time, e.g. the last 48 hours.
- **Grid**: limit orders spread over a range, one on each step. Every time the price goes down one step and back up, one buy and one sell fill: one **round trip**, earning one step minus two maker fees.
- **Arithmetic** spacing: the same price gap between steps (100, 105, 110, 115...). Good for a narrow range.
- **Geometric** spacing: the same % gap between steps (100, 105, 110.25, 115.76...). Every step earns the same %, at the bottom as at the top. Good for a wide range or a volatile coin. The default.
- **Neutral** grid: buys below the price, sells short above it; holds nothing at the start. **Long** grid: buys the steps above the price at the start and sells each one step higher; for a range that leans up. **Short** grid: the mirror.
- **Bollinger Bands**: a band 2 standard deviations either side of the 20-candle average. A close outside it means the price is stretched (range reversal) or breaking out (grid trend pause).
- **RSI**: 0 to 100; low (35 and under here) means it fell fast (oversold), high means it rose fast (overbought).

**Grid strategy.** Set the range by hand (lowest and highest price) or let the bot take it from the last 6 to 168 hours ("auto range"). Pick the number of grids (2 to 100), the spacing, and what happens when the price leaves the range:
- *Pause until it comes back* (default): orders come off, what the grid bought stays, everything goes back on when the price is inside again.
- *Close and start a new range*: orders come off, the position is closed at market, the grid is filed in Position history, and with auto range a new grid starts on the new range after the cooldown.
- *Keep everything as it is*: nothing changes.
*Pause in a trend* (optional): when two 15-minute closes in a row are outside the Bollinger Bands, the bot takes the opening orders off and keeps the take-profit orders, then puts them back when the price settles. The margin budget is split evenly over the orders; the bot lowers the leverage if a grid filled all the way to its end could otherwise be liquidated, and refuses to start a grid whose orders are under the exchange's min. order size or whose step is not wider than the two maker fees. The card shows the range, the next buy and sell, the round trips and the profit after fees. Editing a grid takes its orders off; what it holds stays as your position.

**Range reversal strategy.** Opens long only when all three agree: the price is in the bottom 20% of its 24-hour range, the 15-minute RSI is 35 or under, and the last 15-minute close is at or below the lower Bollinger Band (short: the mirror). Then it runs like the signal ladder: TP and DCA orders resting on WEEX, one DCA order at a time.

**Range filter (signal ladder).** 0% = off. At 20%: no long while the price is in the top 20% of its 24-hour range, no short in the bottom 20%. This is the "longs at the top of an obvious range" filter.

**Max loss per trade (signal ladder, range reversal).** 0% = off. At 30%: the trade is closed at market once its loss after fees reaches 30% of its margin budget, DCA orders included.

### Backtest (v2.27)

Each strategy card has **Backtest**: 7, 14 or 30 days. The bot downloads that stretch of WEEX 5-minute candles (plus 4 days before it, so the signals have history) and runs the strategy, with its saved settings, on a practice account with your current balance and fees. The same code that trades decides; inside each 5-minute candle the price visits open, low, high, close (down candle: open, high, low, close). It shows the result and %, the biggest drop from a high, trades won and liquidated (grids: grids and round trips), best and worst trade, fees, what was still open at the end, and the coin's own move over the same days. No orders are placed. Not for Drop reversal (needs 1-minute candles) or AI decisions.

### Speed: fast, medium, slow

Every signal strategy has presets at the top of its form. One tap fills in 5-minute candles (fast), 15-minute candles (medium) or daily candles (slow); fast and medium also switch "Long only" off so the strategy shorts as well.

What my test of the fast and medium settings showed (BTC, Bitstamp minute data, 2020-22 / 2023-24 / 2025-26, entry and exit at the candle close; 1 bp = 0.01%):

| Strategy (long and short) | Candles | Trades a day | Average per trade before fees, bp | After a 15 bp round trip, bp |
|---|---|---|---|---|
| Trend 9/21 | 5 min | 14 | -1.8 / +0.4 / -0.4 | -16.8 / -14.6 / -15.4 |
| Trend 9/21 | 15 min | 5 | -1.7 / +2.1 / +1.6 | -16.7 / -12.9 / -13.4 |
| Breakout, 1-hour range | 5 min | 22 | -3.0 / -0.1 / -0.7 | -18.0 / -15.1 / -15.7 |
| Breakout, 6-hour range | 15 min | 4 | -5.0 / +2.4 / -0.1 | -20.0 / -12.6 / -15.1 |
| MACD 12/26/9 | 5 min | 23 | -1.8 / +0.5 / -0.3 | -16.8 / -14.5 / -15.3 |
| MACD 12/26/9 | 15 min | 8 | -1.7 / +0.2 / -0.3 | -16.7 / -14.8 / -15.3 |
| RSI 14, buy under 30, exit above 50 | 5 min | 4 | +5.7 / +1.5 / +0.7 | -9.3 / -13.5 / -14.3 |
| RSI 14, buy under 30, exit above 50 | 15 min | 1.3 | +0.8 / -10.2 / +1.7 | -14.2 / -25.2 / -13.3 |
| Bollinger 20 / 2 | 5 min | 11 | +4.3 / +0.8 / +0.7 | -10.7 / -14.2 / -14.3 |
| Bollinger 20 / 2 | 15 min | 4 | +4.5 / -2.4 / +1.2 | -10.5 / -17.4 / -13.8 |

- They trade as often as intended. The average move they catch, before any fee, is about zero in every period.
- The cost: market in and market out at WEEX VIP 3 is 2 x 0.055% = 11 bp, plus 4 bp allowed for slippage. With resting limit orders on both sides it would be 2 x 0.018% = 3.6 bp, if every order filled. The bot enters and exits at market; only the ladder's TP order is a resting order.
- After a quick move of 0.3% to 1% inside 5 to 30 minutes, BTC continued in the same direction 42% to 48% of the time over the next 30 to 60 minutes. Following or fading it averaged within a few bp of zero before fees.
- At 10x leverage a 0.5% move is +5.0% or -5.0% of margin and the fee is 1.1% (market) or 0.36% (limit). With wins and losses the same size, break-even is being right 61% (market) or 53.6% (limit) of the time.
- Not tested: other coins, and anything the candles do not contain (order flow, liquidation levels, news). Each strategy's stats shows its own result after fees on your coins in Demo mode.

### The ladder

What it does, in order:

1. Waits for a fast fall (default: 3% inside 60 minutes).
2. Buys, and at once puts a TP order on the exchange above the avg. entry price (default: +2%).
3. If price keeps falling, buys again after each further step (default: every 2%, at most 2 times, same size each time) and moves the TP order down with the average.
4. Ends when the TP order fills, or at the time limit (default: 72 hours, sold at the market price). One ladder per coin per day.

Two numbers set what a ladder can lose: **Money for the whole ladder** (a share of equity, split across all its buys) and **Leverage**. With isolated margin, that money is the most one ladder can lose.

Tested on BTC minute data, 3% fall in 60 min, results on the money set aside for the ladder, after fees:

| Starting point | Won (2014-22 / 2023-24 / 2025-26) | Average per ladder at 3x | Liquidated at 3x |
|---|---|---|---|
| Balanced: sale +2%, 2 DCA orders | 90 / 93 / 85% | +0.7 / +1.7 / +2.1% | 0% |
| Quick sale: sale +1%, 2 DCA orders | 96 / 98 / 94% | +0.3 / +0.6 / +1.2% | 0% |
| No DCA orders: sale +2% | 83 / 86 / 79% | +0.8 / +2.7 / +1.5% | 0% |
| Deep ladder: sale +2%, 4 DCA orders | 92 / 93 / 85% | +0.5 / +0.9 / +1.4% | 0% |

The Balanced ladder by leverage:

| Leverage | Liquidated 2014-22 | Average 2014-22 | 2023-24 | 2025-26 |
|---|---|---|---|---|
| 3x | 0% | +0.7% | +1.7% | +2.1% |
| 5x | 2% | +0.2% | +2.1% | +3.4% |
| 10x | 7% | 0.0% | +3.3% | +6.9% |
| 20x | 16% | -0.9% | +9.5% | +0.9% |

What the tests do and do not show:

- Against random entries using the same TP, DCA orders and time limit, the drop entry was ahead in all three periods: by 0.42%, 0.52% and 0.87% per ladder at 1x.
- Re-buys raise the win rate and shrink the worst loss. They do not raise the average: the entry earns what it earns.
- There were about 70 entries a year in 2014-22, 28 in 2023-24 and 18 in 2025-26.
- 2025-26 holds only 34 entries, and I had already looked at that period before choosing these exits, so it is not a blind test. Other coins are untested with these exits.
- The ladder's books assume the TP order fills at its price. In a fast market the bot checks every 30 seconds, so a DCA order can fill lower than its step.

A signals-only ladder is scored exactly like a trading one, so its record on the Strategies tab builds before any order is sent.

### Signals board

The Markets tab starts with "Signals right now": for each coin a strategy uses, which of the standard signals point up or down (trend daily and 4 h, MACD, breakout, RSI, Bollinger, bounce after a 3% fall, spot buyers when the feed is on). It is a count of strategies agreeing, to show where the action is. It is not a tested edge.

### Leverage: fixed or auto (up to 20x)

- **Fixed**: you give the position size (x equity) and the exchange leverage setting. An outage stop sits on the exchange in case the bot is offline.
- **Auto**: the bot picks the leverage for each trade, between 1x and your maximum (20x is the ceiling).
  - *Margin per trade* is the share of equity put up for one trade. With isolated margin that is what a liquidation costs. Confluence strategies put up less when fewer signals agree; AI strategies scale it by their confidence.
  - The leverage is chosen so that liquidation sits *Room before liquidation* average 15-minute moves away: calm market, higher leverage; wild market, lower. AI strategies pick the number themselves inside your range.
  - A stop is attached at 85% of the way to the liq. price.
- After a stop or liquidation the strategy waits for its next signal. It does not re-enter on the same one.
- To take positions larger than 2x equity, raise the two position limits on the Settings tab (up to 20x).

What the data says about leverage on the drop-reversal entry (BTC, 3% in 60 min, 4-hour hold, result on the margin, after fees):

| Leverage | Liquidated 2014-22 | Avg per trade 2014-22 | 2023-24 | 2025-26 |
|---|---|---|---|---|
| 5x | 0% | +1.2% | +1.7% | -2.3% |
| 10x | 3% | +1.5% | +3.3% | -4.6% |
| 20x | 17% | -1.5% | +2.8% | -9.1% |

Leverage multiplies whatever the entry earns, and past 10x the liquidations took the 2014-22 average from positive to negative. The auto strategy (leverage from recent movement) did not beat a fixed 10x in that test: -0.2% per trade in 2014-22 at room 24, against +1.5%.

### Signal stats

Every signal is booked as a paper trade at the price when it appeared, charged a taker fee and slippage on both sides plus funding on longs (your rates under Settings > Fees and timing). It is kept twice: at 1x, which shows how good the signal is, and at the leverage the bot picked, where a move to the liq. price counts as losing the whole margin. Liquidation on the stats is checked at each poll, so a wick between polls can be missed.

## 4b. Market picture (free)

Trading the perpetual on one exchange, the bot can also watch the coin everywhere else. The feed is the free Coinalyze API, which covers exchanges a US connection cannot read directly.

1. Create a free account at coinalyze.net and generate an API key.
2. Paste it under Settings > API keys > Coinalyze API key. The feed starts at once.

Per coin, for the three largest venues it finds on each side (spot: Binance, Coinbase, OKX; perps: Binance, Bybit, OKX):

- Buyers' share of taker volume over 15 min, 1 h, 4 h and 24 h, spot and perps separately. 50% is balanced.
- The perp's price over spot.
- Open interest in dollars and its change over 1 h and 24 h.
- Funding, the long/short account ratio, and liquidations of longs and of shorts in dollars.

Where it is used:

- The **Market** tab.
- The **AI decision** packet, so Claude sees the wider market and not only one exchange's chart.
- A **buy-pressure filter** on any strategy: for example "go long only while buyers are at least 52% of spot volume over the last hour". It applies to entries only.

Facts about the feed: the free limit is 40 calls a minute and each market counts as one call, so flow numbers refresh each minute and the slower ones every five; with many coins everything refreshes less often. A picture older than 10 minutes is not used for decisions. None of these inputs was in my test data, so as signals they are untested: use them through signals-only strategies first.

## 5. AI decision

1. Create an API key at console.anthropic.com and paste it under Settings > API keys > Claude API key. Usage is billed to that account.
2. Add an "AI decision" strategy in the app. It starts as signals only.

At each interval the bot sends recent candles on four timeframes, RSI, trend state, funding, the strategy's own score and its recent answers. Claude replies with `long`, `short` or `flat`, a confidence and a reason, shown on the strategy card and in the log.

- The answer chooses direction only. Size, caps, account TP and trailing stop are fixed in the bot's code; nothing in an answer can change them.
- Answers under your confidence threshold count as flat.
- If the API cannot be reached, the last answer is kept for two intervals, then the strategy goes flat.
- Each decision is roughly 3,000 tokens in and 150 out.

## 6. Risk control

The Risk control form (Settings > Risk control > Edit) is in five groups. Under each box the app shows what your number comes to in USDT.

| Group | Setting | What it does |
|---|---|---|
| Your money | Starting balance | The money you trade with. The profit levels are counted from it |
| Take profit for the whole account | Account TP: take profit when the account is up ...% | At this profit the bot closes all positions and takes out everything above the starting balance, then continues from the starting balance (on WEEX: closes, pauses and reports, section 1b) |
| Trailing stop for the whole account | Account trailing stop (on/off) | Off: it never fires. On: the three settings below show |
| | Start protecting when the account is up ...% | The trailing stop does nothing until the account has reached this profit |
| | Then close everything after a fall of ...% | Measured from the account's highest point. All positions are closed and what is above the starting balance is taken out |
| | After it closes everything, wait ... hours | No new positions for this long |
| Position size limits | Max size of all positions together | All open positions added up, as a multiple of your equity, manual positions included |
| | Max size of one pair's position | The most a single pair may hold, as a multiple of your equity |
| | If a manual position is over these limits | Reduce it to the limit, only alert me, or leave it alone |
| Safety | Wait before a riskier change applies | 0 = right away. Above 0, any change that raises risk waits that many hours; safer changes apply at once |

Profit levels are typed as a % gain on the starting balance: 50 means the account is up 50%. (The bot stores them as multiples, so `goal_multiple = 1.5` in `config.toml` is the same +50%.)

**The trailing stop's switch.**
  - **Off**: it never fires, whatever the equity does. Its three settings stay saved but are hidden and not checked against the other settings (the account TP may then be set below the saved start level).
  - **Turned on**: it measures from your equity at the bot's next check, not from an older peak. So turning it on never closes positions on the spot. It starts following once the account reaches the start level. If the saved start level no longer fits under the account TP, the app says so and it stays off until you change one of them.
  - With "Wait before a riskier change applies" set, turning it off waits that long, like any riskier change. Turning it on applies at once.
- **Profit**: nothing is moved on WEEX: the bot closes, pauses and reports (section 1b).
- **Wait before a riskier change applies** (0 by default): when above 0 hours, any change that loosens these limits waits that long. Tightening applies at once.

## 7. Going live

1. Run Demo mode until the app and the alerts behave as you expect.
2. Paste the WEEX keys under Settings > API keys (key, secret and passphrase; see section 1b).
3. Settings > Mode > Read-only. The bot reads the real account and logs what it would do. Nothing is sent. Compare the equity on the Futures tab with the exchange's own app. If it differs by exactly your unrealized PNL, turn on "Wallet balance already includes open profit" under Risk control.
4. Before LIVE, look at the Strategies tab in LIVE's own books: a strategy marked AUTO-TRADING will act on its next signal. Set the ones you are not ready for to signals only.
5. Settings > Mode > LIVE.
6. On the first live order, check in the exchange's app: the position size, isolated margin and leverage, and that the stop-loss is attached. After the first exit, check that the position is fully closed and that no stop order or TP order is left behind for that market.

Useful before going live: Settings > Phone alerts, and under Fees and timing an outside monitor address that alerts you if the bot itself stops.

## 8. How the control app is protected

- The password is created on the bot's own computer on first run, and stored only as a salted hash.
- Five wrong tries lock sign-in for 5 minutes, doubling up to an hour. Wrong tries are logged.
- Signed, expiring session cookie that scripts cannot read. "Sign out every device" and a password change end all other sessions.
- Changes are accepted only from the app's own page, never from another website.
- API keys, the mode and the password each ask for the password again.
- Keys are write-only and never leave the bot's computer; on Windows the file holding them is encrypted by Windows.
- Keys and the mode are not accepted over plain http.
- The app can only run a fixed list of commands, each checked the same way as `config.toml`.
- Listens on this computer only unless you allow the home network under Settings.
- A forgotten password can be reset only from the bot's own computer (the icon by the clock).

## 8b. A review page, so Claude can watch the bot

`/api/report` (for example `http://localhost:8787/api/report`) is one read-only page with: the account numbers and positions, every strategy with its settings and its own state (the signals it sees, an open ladder's entries, TP and resting levels), each finished ladder (direction, signals agreeing, unit, entries filled, first price, average, exit, result), the stats, and the last 300 log lines. It holds no keys and no password, changes nothing, and needs the same sign-in as the app.

To have Claude look: Chrome on the bot's computer has to be running with the Claude extension, and already signed in to the control app in that Chrome. Then ask in chat. Claude opens the app and this page in a tab, reads them and reports. Claude does not type your password, so if the app shows its sign-in page, sign in yourself first. Away from home the same works through the outside address, in whichever Chrome has the extension.

## 9. Tests

```
python tests/test_strategy.py     signals against independent pandas versions
python tests/test_bot.py          account TP, trailing stop, caps, banking, restart, Read-only
python tests/test_control.py      commands, stats, signals only, drop reversal, AI, lock
python tests/test_dashboard.py    first run, sign-in, sessions, keys, mode, refused requests
python tests/test_app.py          the whole program: keys put to use, mode switches, starting without internet
python tests/test_weex_calls.py   every request sent to WEEX, checked offline
python tests/test_weex_bot.py     the close, pause and report take profit used where money is not moved
python tests/test_coins.py        the top-10 list and its on/off buttons
python tests/test_signal_ladder.py  the signal ladder: entries, resting orders, DCA orders, TP, liquidation, caps, review page
python tests/test_hand_orders.py  orders placed manually: every order type, limits, cancel, margin figures, a ladder taking in an add
python tests/test_manual_plan.py  the cooldown after any close on the pair; DCA + TP orders on a manual position
python tests/test_bot_off.py      the off switch: nothing is placed, moved, cancelled or closed while off; what happens when it is turned on
python tests/test_reverse.py      reverse when the signals turn: profit after fees, the entry conditions, the cooldown, DCA trades
python tests/test_tp_auto.py      a TP that follows the day's volatility: the units, open trades, the measure itself
python tests/test_refused.py      an order the exchange refuses: the other orders, the close at the TP, the retries, the alert
python tests/test_update.py      one-tap updates: the release check, the checksum, the swap script, the update source
python tests/test_advisor.py     Advisor: the messages, the repeats, nothing placed, what still works
python tests/test_dca_one.py      one DCA order at a time: what rests on the exchange, fills, fast moves, the switch, manual positions
python tests/test_grid.py         the grid: orders on every step, fills, long/short grids, leaving the range, trend pause, edits
python tests/test_range_tools.py  range filter, max loss per trade, range reversal, Open long / Open short on Advisor alerts
python tests/test_extras.py       daily report, alert buttons, the app's address, backtest
python tests/test_own_orders.py   the bot cancels only its own orders; a position missing from one answer
python tests/test_split.py        1000PEPE orders over WEEX's max order size go out in parts
python tests/test_boot.py         the start-with-Windows task and keep awake
python tests/test_dca_candle.py   one buy per 15-minute candle
python tests/test_score.py     the signal scorecard
python tests/test_tune.py      the settings finder against the code that trades
python tests/test_fast.py      the fill watcher, looking right after a candle closes, price alerts, the chart
python tests/test_cloud.py     moving to another computer, updates on a server
python tests/test_live_prices.py  live prices, the pace of requests, open orders in one request, how long a check takes
python tests/test_market.py       the market picture, against Coinalyze's documented answers
```

## 10. Not yet checked against the live exchange

Everything above was tested on a simulated exchange and against the request formats CCXT builds. These need a first live look: the stop-loss attached to an entry order, whether closing a position clears that stop, the funding-rate read, and the transfer / convert / withdraw chain. Section 7 walks through them in order.

**WEEX in particular.** I could not reach WEEX from where I built this, so nothing has run against the real exchange. The requests are the ones CCXT 4.5.94 builds (the version is pinned in `requirements.txt`), checked field by field against WEEX's API reference. Still to be seen live, in this order: the balance and positions read in Read-only; the first market order (quantity and isolated leverage); the attached stop; a reduce-only close; the resting TP order of a ladder; and that cancelling removes stop orders after a close. WEEX's documentation does not say whether its "total balance" already includes open profit, which is why step 3 of section 7 has you compare.

**Open orders list on the real exchange.** The read of open orders is built to the two exchanges' documented answers and tested against those shapes offline. On the first live ladder, compare the list in the app with the exchange's own open-orders page. On Toobit a stop attached to an entry may not appear in the list.

**New in v2.13, on the real exchange.** The cooldown change and the DCA + TP plan were tested on the demo account. The orders Yes places go out through the same calls the signal ladder already uses for its TP and DCA orders. On the first live use, compare the Orders list on the position's card with the exchange's own open-orders page.

**New in v2.10, on the real exchange.** Orders placed manually were tested on the demo account and against the requests CCXT builds for WEEX and Toobit, not against the live exchanges. On the first live day, try each of these once with the smallest size and compare with the exchange's own app: a market order; a limit that waits, then Cancel in the app; a take profit and stop loss sent with an order (they should appear under the position after it fills, and each should cancel); a trigger order on WEEX (that it waits, and that it shows in the list); a partial Close and a 100% Close. Also to watch: changing the leverage on a coin that already has an order waiting may be refused by the exchange (the app then shows its message); the price shown in the form comes from the 24-hour list and can be a few seconds old; cancelling one order on Toobit goes through a call whose answer I could not see live.

**New in v2.9, on the real exchange.** Last prices now come from one request for all coins (the exchange's ticker list), falling back to one request per coin if that fails; candles are fetched again only when a new one can have closed. Both were tested against stand-ins, not against the live exchanges. If prices on the cards look stale after going live, that is where to look.

**Signal ladder on the real exchange.** Tested on the simulated account only. To watch on the first live ladder, in the exchange's app: after the entry, one reduce-only TP order and four DCA orders are listed for that coin; after a DCA order fills, the TP order has moved and the remaining DCA orders are still there; after the TP fills, no order is left for that coin. If the bot is offline when the TP fills, the unfilled DCA orders stay on the exchange until it is back.

Not yet run on Windows by me: the packaged program itself (I built and ran the same recipe on Linux), Windows' encryption of the key file (`build_windows.bat` tests it on your computer before it builds), the icon by the clock, and "Start with Windows".

Also unchecked live: the Claude API call (built to the current API reference, tested with a stand-in) and the Coinalyze feed (built to its documentation, tested against canned answers in the documented shapes). On the first run with a Coinalyze key, compare the Markets tab with coinalyze.net for one coin; the funding number is shown exactly as Coinalyze reports it.
