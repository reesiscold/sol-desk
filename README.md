# SOL Desk

A free paper desk for **SOLUSDT**. The phone path is a public GitHub repo: Actions runs the book every five minutes, and GitHub Pages shows it. The Mac app in this same repo is optional.

The default strategy is long-only. **AlphaTrend** (multiplier 1.5, period 14, MFI) must be green, meaning its line is above the value from two closed candles ago. **Trend Surge** must be bullish at the same time. Trend Surge is a reimplementation of [GapAlgo Trend Surge](https://www.tradingview.com/script/cqFw3vs5-GapAlgo-Trend-Surge/) by grahamtrading. The Pine source is not published, so this is not a line-for-line copy. It follows the published description: separation is `(fast EMA − slow EMA) / close × 100`, a trend is confirmed only when that gap is larger than Chop Sensitivity (default 1.0) times its own 100-bar average, and the slow EMA (55) must be rising over 3 bars while the fast EMA (21) is above it. Otherwise the bar is chop. A five-EMA ribbon (8/13/21/34/55) is drawn for context. Exit when AlphaTrend sells. An ATR stop stays on as a safety net. Take-profit is off. Size is £1,500 margin at 10×.

## iPhone-only setup

You can do this in Safari. You do not need a Mac.

1. Install Telegram. Open [@BotFather](https://t.me/BotFather), send `/newbot`, name it, and copy the token. Open your new bot and press **Start**. The chat id comes later; the cloud job only sends messages, it does not take commands.
2. Create a free GitHub account. Create a **public** repository named `sol-desk`. Public is what makes Actions minutes free. The paper trades in `site/data/` will be public too. Never put the Telegram token, chat id, or any exchange key in a file.
3. Put this project into that repository. In Cursor, connect GitHub as your account and push this folder to `reesiscold/sol-desk` (or your own username). If the repository is empty, push the `main` branch.
4. On the phone, open the repository → **Settings** → **Secrets and variables** → **Actions**.
   - Under **Secrets**, add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. To find the chat id, message the bot, then open `https://api.telegram.org/bot<token>/getUpdates` in Safari and read `"chat":{"id": ...}`.
   - Under **Variables**, add `BOT_ENABLED` with the value `true`. Set it to `false` later to pause. You can also edit `bot_enabled` in `config.yaml` with GitHub’s mobile editor.
5. **Settings** → **Actions** → **General** → allow actions. **Settings** → **Pages** → Build and deployment → Source: **GitHub Actions**.
6. Open **Actions** → **tick** → **Run workflow**. The first run only marks the latest candle. Later runs catch up any candles that were missed, including a delayed cron. Cron is every 5 minutes and GitHub can start it late.
7. After **pages** has deployed, open the Pages URL (it looks like `https://<user>.github.io/sol-desk/`). In Safari, Share → **Add to Home Screen**.

Scheduled workflows on a public repo are disabled after 60 days without repository activity. The tick commits `site/data/` on each run, and those commits count as activity, which is what keeps the schedule alive. If GitHub still switches the schedule off, open the Actions tab and turn it back on. Telegram cannot control the bot in real time; there is no always-on server to receive `/start`. Use **Run workflow** and the `BOT_ENABLED` variable.

The chart on the site uses Binance **spot** candles from `data-api.binance.vision`, because US GitHub runners often get HTTP 451 from `fapi.binance.com`. The label on the page says so. This is paper. It is not the futures order book, and it is not financial advice.

Nothing here sends an order to the real Binance exchange. Simulation needs no account. Testnet mode sends orders only to Binance’s paper hosts. There is a hard block on real-money hosts such as `fapi.binance.com`.

This is **not financial advice**. The default size is £1,500 of margin at **10×** leverage, so the position is about £15,000 of SOL. A move of roughly 10% against you can wipe that margin. The ATR stop is there to get out sooner, but stops can be skipped in a fast market. Paper fills and historical backtests are kinder than a live order book. Past results are not a prediction.

Supported Python, only if you also run the optional Mac app: **3.11 or 3.12**.

## Mac (optional)

You need a Mac only if you want the local dashboard as well. An M1, M2, M3, or M4 Mac is fine. The iPhone site does not need it.

### 1. Install Python

Use **3.12** if you can. 3.11 also works. 3.10 is too old for these pins. 3.13 is not the version this project is pinned for.

**From python.org (simplest)**

1. Open [python.org/downloads/macos](https://www.python.org/downloads/macos/).
2. Download the macOS installer for Python 3.12. It includes the Apple Silicon build.
3. Run the installer. Leave the default options ticked.
4. Open **Terminal** (Applications → Utilities → Terminal, or search Spotlight for Terminal).
5. Run `python3 --version`. You want `Python 3.12.…` or `3.11.…`.

If `python3` is an older number, the installer may have left `python3.12` on your PATH. Try `python3.12 --version`.

**From Homebrew**

```bash
brew install python@3.12
python3.12 --version
```

### 2. Put the project on the Mac

If you have a git address for this project:

```bash
git clone <that-address>
cd <the-folder-you-just-cloned>
```

If you downloaded a ZIP: double-click it to unzip, then in Terminal:

```bash
cd ~/Downloads/the-unzipped-folder
```

You should see `start.command`, `config.yaml`, and `requirements.txt` if you run `ls`.

### 3. First launch

Still in that folder:

```bash
chmod +x start.command run.sh
```

Then double-click **start.command** in Finder.

macOS may say it cannot be opened because it is from an unidentified developer, or that the file is damaged. That is Gatekeeper looking at a downloaded file, not a fault in the script.

- Right-click `start.command` → **Open** → **Open**.
- Or, in Terminal, from the project folder:

```bash
xattr -dr com.apple.quarantine .
chmod +x start.command run.sh
open start.command
```

The window will create a `.venv`, install the pinned packages (the first time takes a few minutes), copy `.env.example` to `.env` if you do not have one, and open the dashboard. **Leave the window open.** Closing it stops the bot. The script wraps the process in `caffeinate -dimsu`, so the Mac stays awake until you close that window. Plugging into power is still a good idea.

If double-click is awkward, this is the same launcher:

```bash
./run.sh
```

### 4. Use the dashboard

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) if the browser did not. You are in **simulation**. No API key is required.

Press **Start**. The bot does not trade until you do, and it only decides on a **closed** 5-minute candle, so the first decision can take up to five minutes. The chart should show live SOLUSDT candles before that.

Stop means “no new trades”. An open stop-loss and take-profit stay active. **Close position** exits at the current price.

Check the setup any time, from the project folder with the virtualenv active:

```bash
source .venv/bin/activate
python -m bot.doctor
```

Each line is `PASS`, `WARN`, or `FAIL`.

## What the default strategy does

| Setting | Default | Why |
| --- | --- | --- |
| Candle | 5 minutes | Fewer, cleaner signals than 1-minute charts |
| Cooldown | 3 candles (15 minutes) | Stops a cluster of trades after an exit |
| Stop / target | 1.8 × ATR / 3.2 × ATR | The stop follows current volatility |
| Margin | £1,500 at 10× | Notional is about £15,000 in USDT |
| Shorts | Off | A SELL closes a long. It does not open a short |
| Daily loss limit | £300 | Flattens and blocks new trades until the next London day. Set to 0 to disable |
| Fee | 0.05% taker each side | About 0.10% of notional round trip, roughly 1% of the £1,500 margin, before slippage |
| Slippage | 2 basis points each fill | 1 basis point is 0.01% |

AlphaTrend follows the published Kivanc Ozbilgic idea: an ATR band, MFI (or RSI) decides whether the line may only rise or only fall, and a cross of the value from two bars ago is the signal. Optional EMA and volume filters are off until you turn them on. Every setting lives in `config.yaml` and can be edited on the dashboard. Timeframe stays configurable (`1m`, `3m`, `5m`, `15m`, `30m`, `1h`).

### Fees and overtrading

The trade log shows gross P&L, fees, slippage, and net P&L. A strategy that looks fine on price alone can lose once fees are counted, especially if you shorten the candle and the bot trades all day. The 5-minute default and the 3-candle cooldown are there to keep the trade count down. If you switch to 1-minute candles, raise the cooldown and watch the fees column.

The paper wallet starts at £10,000 so one £1,500 margin trade is not the whole account. Delete `data/sol_desk.sqlite` to reset that paper account. Neither number is a recommendation.

### Prices

`market_data: mainnet` in `config.yaml` reads the public Binance USD-M price stream. That needs no key and is the real SOLUSDT market. It is read-only.

`market_data: testnet` uses the paper exchange’s prices, which can be stale or unlike the real market.

If mainnet prices are blocked (HTTP 451 is common on some networks), the desk says so and falls back to paper-exchange prices. Orders never follow the price setting. Orders only go to `paper_rest_host`, which may only be `testnet.binancefuture.com` or `demo-fapi.binance.com`.

## iPhone on your home Wi-Fi

The dashboard is local. Your iPhone can open it only while it is on the **same Wi-Fi** as the Mac, and only while the Mac is awake and the Terminal window is open. This is not a way to reach the desk from mobile data.

1. In `config.yaml`, set `server.lan_mode` to `true`.
2. In `.env`, set a PIN of at least 4 characters:

   ```
   DASHBOARD_PIN=your-pin
   ```

3. Restart the desk (close the window, start it again).
4. The window prints a LAN address such as `http://192.168.1.20:8000`.
5. On the iPhone, join the same Wi-Fi, open Safari, and type that address. Use `http`, not `https`. Enter the PIN. It is required for the page and for every control.
6. To make it feel like an app: Safari **Share** → **Add to Home Screen**. The icon and the name SOL Desk come from the site. It still only works on this Wi-Fi. A service worker is included for localhost; Safari will not install a service worker on a plain `http://192.168…` address, and that is expected. Do not “fix” that with a public HTTPS tunnel.

**Find the Mac’s address** if the window could not print one:

```bash
ipconfig getifaddr en0
```

Or System Settings → Network → Wi-Fi → Details, and read the IP address.

**Firewall.** If macOS asks whether to allow incoming connections for Python, allow it on **private** networks only. In System Settings → Network → Firewall, do not enable “block all incoming”. You do not need to open the port to the internet. On Windows, if a Defender prompt appears, allow Python on private networks only, not public ones.

Turn `lan_mode` back to `false` when you do not need the phone.

## Telegram (alerts anywhere, free)

Telegram is how you hear about trades when you are not at home. The dashboard itself stays on the LAN.

1. In Telegram, open [@BotFather](https://t.me/BotFather).
2. Send `/newbot`, follow the prompts, and copy the token. It looks like a long number, a colon, and a secret.
3. Paste it into `.env`:

   ```
   TELEGRAM_BOT_TOKEN=paste-the-token
   ```

4. Open your new bot in Telegram and press **Start**. Send any message, for example `hi`.
5. From the project folder, with the virtualenv active:

   ```bash
   python -m bot.telegram_setup
   ```

   That reads the token (it does not print it), finds your **private** chat id, and writes `TELEGRAM_CHAT_ID` into `.env`. Group chats are ignored.
6. Restart the desk.

You then get a message when the bot starts or stops, on every entry (side, price, size in GBP and USDT, stop and target), on every exit (reason, P&L in GBP and USDT, fees), on errors and disconnects (throttled), and when the daily-loss kill switch trips.

From that same private chat only:

| Command | Effect |
| --- | --- |
| `/status` | Price, position, today’s P&L |
| `/pnl` | Realised and unrealised, GBP and USDT |
| `/positions` | The open position, or flat |
| `/start` | Start the strategy |
| `/stop` | Stop new trades |
| `/close` | Close the open position |

Telegram’s **Start** button sends `/start`. If the desk is already running, that starts trading. Run `telegram_setup` before you rely on the bot, and send `/stop` if a Start press turned trading on by accident. Other chats are ignored, even if they know the bot’s name.

`notify.status_minutes` in `config.yaml` repeats a status. `0` is off. `60` is hourly.

## ntfy (optional second phone channel)

[ntfy](https://ntfy.sh) has a free iOS app and needs no account for a public topic.

1. Install **ntfy** from the App Store.
2. Invent a long topic name, for example `sol-desk-` plus random letters. Treat it like a password. Anyone who guesses it can read the messages. The public server is not end-to-end encrypted.
3. In the app, subscribe to that exact topic.
4. In `.env`:

   ```
   NTFY_TOPIC=your-long-random-topic
   NTFY_SERVER=https://ntfy.sh
   ```

5. Restart. The same alerts go to ntfy. Commands stay on Telegram; ntfy is one-way.

## Optional: Binance paper account

Stay in simulation until the dashboard, the chart, and a few candles look right. You do not need a Binance account for that.

The old site `https://testnet.binancefuture.com` now **redirects** to Binance Futures Demo Trading at [demo.binance.com](https://demo.binance.com). Log in there with a **Binance account** (or create one). This is not the Spot Testnet. Spot Testnet uses a GitHub login, and those keys do not work here. Demo trading is paper money. Binance has offered it without identity verification in many places, but availability changes and some regions are blocked. If the site will not let you in, stay in sim mode.

1. After login, open the account menu → **API Management**, or go to [demo.binance.com/en/my/settings/api-management](https://demo.binance.com/en/my/settings/api-management).
2. Create an API key. Copy the key and the secret. The secret is shown once.
3. Put them in `.env`:

   ```
   BINANCE_API_KEY=your-key
   BINANCE_API_SECRET=your-secret
   ```

4. On the demo futures page, check the **USDT balance**. It is fake. If it is empty, look for a claim or reset control on that site. The label moves around. If you cannot find test funds, keep using sim mode.
5. In `config.yaml` set `mode: testnet` and restart. Press Start. The desk sets 10× isolated leverage and places a stop and a target on the paper exchange.
6. If the key is rejected, try the other paper host in `config.yaml`:

   ```yaml
   paper_rest_host: demo-fapi.binance.com
   ```

   The default `testnet.binancefuture.com` is the host this project calls first. Both are paper. `fapi.binance.com` is the real exchange and the code refuses it.

The desk syncs its clock to the paper exchange and uses a 10 second receive window. You should not have to fight timestamp errors. If you still see one, turn on automatic date and time in System Settings → General → Date & Time.

## Backtest

This uses the same signal, size (£1,500 at 10×), stop, target, cooldown, fee, and slippage as the live simulator. It does not place orders.

```bash
source .venv/bin/activate
python backtest.py
```

That asks for about 30 days of SOLUSDT 5-minute futures klines from `https://fapi.binance.com/fapi/v1/klines`. If that host returns HTTP 451 or cannot be reached, the script uses Binance’s public archive at `data.binance.vision` and says so. If neither works, it exits and does not invent numbers.

You get trade count, win rate, net P&L in USDT and GBP, max drawdown, profit factor after fees, and fees paid. Files land in `backtest_results/` (`report.json`, `equity.png`, `equity.html`, `trades.csv`). GBP uses **today’s** rate for the whole window, not the rate on each historical day.

`--days 30` is the default. Example: `python backtest.py --days 14`.

`backtest_results/` in this project is one real run, not a target. On the machine that produced it, `fapi.binance.com` returned HTTP 451, so the candles came from `data.binance.vision` (7 Nov 2026 through 6 Dec 2026, 8,640 bars of SOLUSDT 5m). With the defaults that run was a loss after fees: 151 trades, 31.1% wins, about −3,164 USDT (−£2,437 at 1.2982 USD per GBP), profit factor 0.74, fees about 2,940 USDT. Run it again on your own network. Do not treat that file as a forecast.

## Windows

1. Install Python 3.12 from [python.org/downloads](https://www.python.org/downloads/). On the first screen, tick **Add python.exe to PATH**.
2. Unzip the project. In File Explorer, click the address bar, type `cmd`, and press Enter.
3. Double-click `run.bat`, or:

   ```bat
   py -3.12 -m venv .venv
   .venv\Scripts\activate
   python -m pip install -r requirements.txt
   copy .env.example .env
   python -m bot.main
   ```

4. Open [http://127.0.0.1:8000](http://127.0.0.1:8000).
5. Windows will sleep unless you change it: Settings → System → Power → Screen and sleep → Never while plugged in. A sleeping PC stops the bot.

`python -m bot.doctor` works the same way after you activate `.venv`.

## Linux

Same commands as the Mac terminal path, without `caffeinate`:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python -m bot.main
```

`./run.sh` does this and opens a browser if `xdg-open` exists. If a firewall is on, allow port 8000 from your LAN only when `lan_mode` is true.

## Tests

```bash
source .venv/bin/activate
python -m pytest -q
```

GitHub Actions (`.github/workflows/test.yml`) runs the tests on Ubuntu and on a macOS 14 Apple Silicon runner, plus a simulation smoke boot on Ubuntu. A doctor run on the Mac runner is recorded and is allowed to warn if that runner cannot reach Binance.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| `python3` is missing or is 3.9 | Install 3.12 from python.org or Homebrew. Do not rely on the old “install command line tools” stub. |
| Gatekeeper blocks `start.command` | Right-click → Open, or `xattr -dr com.apple.quarantine .` in the project folder. |
| `port 8000 is already in use` | Quit the other copy, or change `server.port` in `config.yaml`. |
| Invalid API key (`-2015`) | The key is for the real exchange, the Spot testnet, or the wrong paper host. Create it on demo.binance.com. Try `paper_rest_host: demo-fapi.binance.com`. |
| Timestamp / recvWindow | The desk already syncs to exchange time. Turn on automatic date and time. Restart. |
| HTTP 451 or the chart never gets a price | Binance is blocking this network. Simulation falls back to paper prices when it can. `python -m bot.doctor` shows which hosts answered. A VPN is your choice; this project does not require one. |
| Dashboard asks for a PIN at home | `lan_mode` is on. The PIN is `DASHBOARD_PIN` in `.env`. |
| iPhone cannot connect | Same Wi-Fi, `lan_mode: true`, the Mac is awake, you used `http://` and the address printed at startup. The Mac firewall must allow Python on private networks. |
| No trades after Start | Normal. Wait for a closed candle. The status line says why a cross was skipped (cooldown, filter, daily limit). |
| Telegram is silent | Both token and chat id must be set. Run `python -m bot.telegram_setup` after you have messaged the bot. Restart. |

## Folder map

```
config.yaml          settings, including the 5m defaults
.env.example         secrets template (API keys, PIN, Telegram, ntfy)
.env                 your secrets, not committed
start.command        Mac double-click launcher
run.sh               Mac and Linux launcher (caffeinate on Mac)
run.bat              Windows launcher
requirements.txt     pinned packages with Apple Silicon wheels
backtest.py          historical run of the same rules
bot/                 indicator, sizing, simulator, paper client, server, doctor
web/                 dashboard, PWA manifest, icons
tests/               unit tests
data/                SQLite and logs, created on first run
backtest_results/    written by backtest.py
```

Useful commands once `.venv` is active:

```bash
python -m bot.main          # dashboard and bot
python -m bot.doctor        # self-check
python -m bot.telegram_setup
python backtest.py
python -m pytest -q
```

Logs: `data/logs/bot.log`. Trades and the equity curve: `data/sol_desk.sqlite`.
