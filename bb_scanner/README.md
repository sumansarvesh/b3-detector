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
- S9 BREAKOUT = S9 plus close beyond the Bollinger band on the same side (bull above upper, bear below lower).
- S9 PERFECT = S9 BREAKOUT plus bull close below R3 / bear close above S3 (bear side is our reading of the user's ask).
- S9 TRAP (label) = the day's first S9 is later followed by an S9 on the opposite side (up to candle N, whole day = full day).
- Gap filter (off by default): hides symbols whose day open vs previous close exceeds the gap % box.
- PP-SMA distance box for 5M, 15M and 1H; blank = off. No PDF button (user asked to remove it on 22 Dec).
- 5-min candles 09:20..10:00 (v5, 22 Dec): data5.json carries OHLC ("e") and volume ("ev") for the first 9 5-min candles
  of each day. On those candles the page checks S9 / breakout / squeeze on the 5-min candle and 5-min BB; 15M and 1H
  use the running candle with the 5-min close. Whole day = 5-min 09:20..10:00 plus every 15-min candle, in time order.
  Yahoo gives the 09:15-09:20 candle zero volume (also left out of the first 15-min candle), so at 09:20 the page uses
  the average typical price as VWAP. --intraday also counts a day as live once 5-min candles close (partial.till5).
  The GitHub workflow runs every 5 min 09:22..10:02 IST, then every 15 min.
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
