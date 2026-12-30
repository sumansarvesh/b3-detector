# TPS breakout scanner: updates (relay steps)

Page: artifact slug `980334a0-d58e-4342-9238-e71f80b08f30` (link https://claude.ai/artifact/KmjAT3bHk4M5dYWxu7YTxT).
Title on the page: "TPS breakout scanner (INDEX, F&O Stocks and Commodity)". The artifact is FOUR files, all in this folder:
`index.html`, `data.json`, `data5.json`, `meta.json`.

Files here:
- `update_dashboard.py`  builds everything from Yahoo (stdlib only, curl). Each run rebuilds from scratch: 60 sessions of
  15-min OHLC + volume, last 21 sessions of 5-min closes, daily H/L/C, for NIFTY, BANKNIFTY, SENSEX (spot) and the
  218 F&O stocks in `fo_list.txt`. No state between runs. Takes ~30 s.
- `template.html`  the page. EDIT THIS, not index.html: every run copies it to `index.html`.
- `fo_list.txt`    F&O symbol list (add or remove symbols here).

## Commands
- Daily, after close (weekdays 4:15 PM IST):
  `python3 -I /mnt/project-files/trading-setup/dashboard/update_dashboard.py`
- During market hours (if an hourly routine runs): same command with `--intraday`. Adds today as a "live" day
  with only the closed 15-min/5-min candles; the page shows "Live: <date>, till HH:MM".
Both print one JSON line: `updated, latest, stocks, indices, failed, mode, live_till?, verify_url?, sessions`.
A line with "error" means too many Yahoo failures: nothing was written; don't republish, try again later.

## Daily run: check closes
Fetch `verify_url` with Exa `web_fetch_exa` (maxCharacters 40000; NSE posts it in the evening, so it may not exist
right at 4:15 PM). Save the text to e.g. `/tmp/bhav.txt`, then
`python3 -I /mnt/project-files/trading-setup/dashboard/update_dashboard.py --verify /tmp/bhav.txt`
It prints `{"date","checked","mismatches"}`. If the file isn't there yet, say closes weren't checked this time.

## Publish to the same artifact
- `get_artifact` with the slug to read the live `version` and `read`.
- `publish_files` with `slug`, `base_version` = that version, files:
  `[{as:"index.html",path:".../dashboard/index.html"},{as:"data.json",path:".../dashboard/data.json"},`
  ` {as:"data5.json",path:".../dashboard/data5.json"},{as:"meta.json",path:".../dashboard/meta.json"}]`
  (paths under /mnt/project-files/trading-setup/dashboard/). Leave title and icon out. `downloads` is already declared.
- While `get_artifact` shows `read: public`, pass `shared_live: "public"` and `artifact_title` = the title it shows.

## Post to the user
Short Hinglish: the link and the data date (latest), any failed symbols or bhavcopy mismatches. Signals only.

## How the page works (for later edits)
- Tabs: Home (scanner), Options (CE/PE side + approx ATM strike + PP, R3/S3 levels for Home's signals),
  Backtest (Home settings over a date range, first signal per symbol per day, entry = signal close, exit = day close),
  How to use (Hinglish help).
- Candle N = picked 15-min candle (09:30 = 09:15-09:30 bar). "Whole day" = each symbol's first matching candle.
- 5M / 15M / 1H squeeze and flat on continuous series. 5M at candle N = the 5-min candle ending at N's end time.
- S9 (15-min): low <= 20 SMA <= high and low <= PP <= high; bullish = close > open and close > VWAP; bearish = close < open
  and close < VWAP. VWAP = cumulative typical price x volume from the day's first 15-min candle. Index spot has no
  volume, so its S9 skips the VWAP check and shows "S9*".
- S9 BREAKOUT (22 Dec 8 PM, user confirmed) = breakout candle (green, close above upper band / red, close below lower band) whose close is also beyond 20 SMA, PP and VWAP. No cross of 20 SMA or PP needed (user 8:04 PM: "Dono ko mandatory se hata do").
- S9 PERFECT (fixed 24 Dec, user: "Bullish matlab closes above R3") = S9 BREAKOUT plus bull close ABOVE R3 / bear close BELOW S3 (bear side = our mirror reading).
- S9 TRAP (label) = the day's first S9 is later followed by an S9 on the opposite side (up to candle N, whole day = full day).
- Gap filter (off by default): hides symbols whose day open vs previous close exceeds the gap % box.
- PP-SMA distance box for 5M, 15M and 1H; blank = off. No PDF button (user asked to remove it on 22 Dec).
- 5-min candles 09:20..10:00 (v5, 22 Dec): data5.json carries OHLC ("e") and volume ("ev") for the first 9 5-min candles
  of each day. On those candles the page checks S9 / breakout / squeeze on the 5-min candle and 5-min BB; 15M and 1H
  use the running candle with the 5-min close. Whole day = 5-min 09:20..10:00 plus every 15-min candle, in time order.
  Yahoo gives the 09:15-09:20 candle zero volume (also left out of the first 15-min candle), so at 09:20 the page uses
  the average typical price as VWAP. --intraday also counts a day as live once 5-min candles close (partial.till5).
  On GitHub, see "Live on GitHub with Upstox" below.
- v6 (22 Dec): Home has two boxes, "Setup" (#setupbox: mode, side, pre-breakout, at-N ticks, reset) and "Settings and
  filters" (#setbox: 5M/15M/1H values + gap filter). 5-min chips have a light blue background. Default sort (hidden key "pri"): candle N
  length (high-low, % of close) smallest first; equal length to 0.01%, least wick first; sort is not restored from localStorage. No Size/Candle/Wick columns
  (user asked to hide them). localStorage tpsscan.v5.
- Gap % and VWAP % columns removed (filter and S9 VWAP check still work). 5M/15M/1H columns (grp:1) hidden by default;
  button #gcols "Show 5M–1H columns" toggles them all (not saved between visits).
- Breakout up = close above upper band AND green candle (close > open); down = close below lower band AND red candle (user, 22 Dec 5:45 PM). Same on 5-min.
- Theme is light graphite (v4, 22 Dec). Time picker is a row of small boxes, not a dropdown.
- PP, R3, S3 from the previous session's daily H/L/C. Index rows (k:"idx") are pinned on top and shaded yellow.
- Index current-month futures are NOT included: Yahoo has no NSE futures data. Needs a broker API (e.g. Upstox) with a
  token kept in GitHub Secrets.
- The page polls meta.json every 2 minutes and reloads when `updated` changes.

## Live on GitHub with Upstox (22 Dec 2026)

- `live_upstox.py`: one long run per half day. History once at start (Upstox: 15-min 3 months, 5-min 1 month,
  daily ~6 months; 5 requests per symbol), then today's 5-min candles for every symbol (1 request each) 40 s after
  each candle closes: 09:20..10:00 every 5 min, 10:15..15:30 every 15 min, final full day at 16:20. Today's 15-min
  candles are made from the 5-min ones; after 15:45 it also reads today's daily candle for the official close.
  Rate limiter keeps under Upstox's 500/min and 2000/30 min. Stops at 09:45 if there are no candles (holiday).
- Token: GitHub Secret `UPSTOX_ANALYTICS_TOKEN` (Upstox Developer Apps > Analytics > Generate Token, valid 1 year,
  read-only). Missing or refused token: the run says so in its summary and uses Yahoo instead.
  Instrument keys come from Upstox's public NSE/BSE instrument file; indices use NSE_INDEX|Nifty 50,
  NSE_INDEX|Nifty Bank, BSE_INDEX|SENSEX. A symbol Upstox doesn't map falls back to Yahoo.
- `publish.sh`: pushes `_site` to branch `scanner-site` as one fresh commit (skips if data unchanged) and starts
  `bb_scanner_pages.yml` (deploy to Pages).
- Workflows: `bb_scanner_live.yml` (08:50 IST run until 14:20; 14:15 IST run waits, then until 16:25; Run workflow
  anytime) and `bb_scanner_pages.yml` (deploy only).
- Not tested against the real Upstox API from Claude's side (Upstox hosts are blocked there); tested with Upstox-shaped
  data built from Yahoo: output identical to the Yahoo build.
- Ladder (22 Dec 8:22 PM, replaces Whole day on Home; TM "lad", default): the chosen Show setup must pass on the 5-min
  09:15-09:20, 10-min 09:15-09:25 and 15-min 09:15-09:30 candles, same direction; shown in the 09:30 slot. 10-min series
  built in prep5 from 5-min closes on the 09:15 grid (b10, i10). 10-min N-1 = previous day's close state. Backtest still
  uses the internal "all" scan (first signal of the day).
- Time column replaced by "Candle %" (high-low of candle N / close, 22 Dec 8:34 PM user); default order = that column ascending (pri, wick on exact ties). Ladder rows use the 15-min candle for Candle %.
- "Back to default page" button (#reset2) in Settings and filters; same resetAll() as Setup reset: settings, filters, setup, sort, search, 5M-1H columns hidden, Ladder 09:30.
- Show dropdown no longer has S9 / S9 BREAKOUT / S9 PERFECT (user 22 Dec 9 PM); use Show "All stocks" + tick under "Also needed at candle N". Old saved mode values are ignored on restore.
- TRAPBOOM label (24 Dec, user confirmed side): first 15-min candle red with open=high (tol = min(2 points, 0.1% of open)) and later, up to candle N, a bullish S9 or S9 BREAKOUT (5-min from 09:35, 15-min from 09:45) -> green tag; mirror (green, open=low, then bearish) -> red tag.
- S9 TRAP (24 Dec): always checked up to candle N only (backtest too, no look-ahead). On a candle showing S9 TRAP, an S9 BREAKOUT/PERFECT on the side of the day's first S9 is dropped (label and filter); one on the opposite side stays (user 24 Dec: "Sirf pehli side").
- S9 TRAP per timeframe (24 Dec, INDHOTEL complaint): a 15-min row checks only 15-min S9s; a 5-min (and 10-min ladder) row only the 5-min S9s 09:20-10:00. Label shows from the candle where the opposite S9 formed, up to N.
- Rule (user 24 Dec: "15 min wali candle me 5 min wali mat ghusawo"): a 15-min row never uses 5-min candles for S9, S9 BREAKOUT, S9 PERFECT, S9 TRAP, TRAPBOOM or Candle %. TRAPBOOM on a 15-min row checks later 15-min candles only; on a 5-min row later 5-min candles only (first 15-min candle still sets the side). Only the 5M settings ticks/columns (S5, F5, 5M PP~SMA), when the user picks them, read 5-min bands.
- 1-hour boxes (user 24 Dec 11:43 PM): Ladder box now small, text "5·10·15" (no word Ladder). Next to it light-yellow boxes 10:15..15:15 (h0..h5 = 09:15-10:15 .. 14:15-15:15; the 15:15-15:30 stub has no box). evalAtH: only 1-hour candles (hourly OHLC from 15-min bars, bands on hourly closes, day VWAP at hour end). PP/R3/S3 = previous calendar week H/L/C (WEEKPREV). Pre ticks: any squeeze tick -> 1H squeeze, any flat tick -> 1H flatness at N-1 (1H settings); PP-SMA filters use hourly distance. S9 TRAP and TRAPBOOM on hourly rows use hourly candles only. Time column tag "1h".
- 24 Dec 11:51 PM user: (1) hourly row opens a 1-hour chart with previous day + this day hourly candles (weekly PP line, no VWAP line). (2) column group now "Show 1H and Day columns": 5M/15M columns removed; Day Sq/BBW/Flat = daily BB(20,2) on earlier days closes + close of candle N, squeeze vs 20-day avg (green >30%), flat over 8 days (green <0.2%), needs 39 days. (3) 5-min boxes only 09:20 and 09:25, inside the 15-min row (light blue); Backtest 5-min candles only 09:20/09:25. (4) "Vwap hata do": no VWAP check on 1-hour S9/S9 BREAKOUT/PERFECT; 15-min and 5-min keep VWAP.
- VWAP rule confirmed by user 24 Dec 12:09 AM ("Sirf hourly theek"): no VWAP check only on 1-hour boxes; 15-min and 5-min keep it.
- 30 Dec user: labels renamed. PC (pivot confluence) = old S9 candle; BREAKOUT = old S9 BREAKOUT; PC+BREAKOUT when the same candle is both. PERFECT (new, replaces R3/S3 rule): body of candle N (open to close) crosses the 1-hour 20 SMA and daily 20 SMA together, or the 1-hour and daily upper bands (green) / lower bands (red) together; 1-hour and daily BB(20,2) from finished candles plus close of N (perfAt). Filter ticks show PC / BREAKOUT / PERFECT (ids m_s9/m_s9b/m_s9p kept). S9 TRAP label name kept.
- 30 Dec colours: BREAKOUT light green/light red (class bou/bod), PC+BREAKOUT dark green/dark red (s9bu/s9bd), PERFECT dark green/dark red with black border (s9p/s9pd).
- 30 Dec user "Sirf close se": PERFECT by closes only: previous candle (same timeframe) closed on the other side of both levels, candle N closes beyond both (1-hour + daily 20 SMA, or 1-hour + daily UBB up / LBB down). No candle-colour or open check. 29 Dec 09:30 PERFECT 7.
- 30 Dec user confirmed "Pichhli shart rakho": PERFECT keeps the previous-close condition.
