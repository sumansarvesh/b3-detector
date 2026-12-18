# S9 Pivot Confluence Blast — Option Scanner (Upstox → Telegram)

Har 15 minute (9:30 se 15:30 IST, Mon–Fri) SABHI F&O stocks + NIFTY/SENSEX ke ATM CE aur ATM PE charts scan karta hai aur S9 setup
banne pe Telegram pe chhota alert (3 line + 1 remark line) bhejta hai.

## Files

| File | Kaam |
|---|---|
| `scanner.py` | Main file. `--once` = ek scan (GitHub Actions), bina flag = loop (VPS/PC) |
| `s9_logic.py` | S9 ke saare rules: BB, pivots, squeeze/flat, stars, gate, spot check, alert text |
| `universe.py` | Kaun se charts: sabhi F&O stocks + NIFTY/SENSEX, ATM CE + ATM PE |
| `upstox_client.py` | Upstox se candles, quotes, instrument list |
| `config.py` | Saari settings (numbers yahin badlein) |
| `test_s9.py` | Nakli data pe 102 test — `python test_s9.py` |
| `.github/workflows/s9_scan.yml` | GitHub Actions ka 15-min schedule |

## S9 rules (aapka final setup, 18 Dec)

**Mandatory (sirf ye):**
1. **Signal candle 15 minute ki**: green, body poori candle (high − low) ke 75% se zyada.
2. **15M pe daily PP** (kal ka H+L+C/3) BB(20,2) ke andar.
3. **Base**: signal candle se pehle 15M BB **squeeze YA flat** (dono ho to "SQUEEZE+FLAT").
   - Squeeze = pichhli candle ki BB width, pichhli 20 candle ki average width ke 0.7 guna se kam.
   - Flat = pichhli 8 candle me upper, middle, lower teeno band 0.2% se kam hile.
4. **Volume**: signal candle ka volume pichhli 10 candle ke sabse bade volume se zyada **ya** unke
   average se zyada (koi ek kaafi), aur kam se kam 100.
5. **Type** (ek candle pe kai banein to sirf sabse strong: PERFECT > BLAST > SIMPLE):
   - **S9 SIMPLE**: daily PP line aur 20 SMA dono candle ke low aur high ke beech.
   - **S9 BLAST**: close BB upper ke upar (pichhli candle band ke andar thi), 20 SMA cross ya uske upar close,
     aur PP candle ke andar ya candle ke low ke neeche (candle ke upar ho to nahi).
   - **S9 PERFECT**: isi candle ne R2 ya R3 cross kiya aur close uske upar (R2 ke upar khuli candle nahi ginti).
   SIMPLE alert ke baad usi option pe BLAST/PERFECT bane to naya alert aata hai.
6. **Gate**: 9:15 wali pehli 15M candle STRICT — high > kal ka high (PDH). Baad me: high > din ka ab tak ka high
   (kal ka volume < 100 ho to bypass).

**Sirf remark (alert rokta nahi):**
- Squeeze % aur Flat % (base kitna tight/flat tha).
- PP BB ke andar hai ya nahi: 5M, 30M, 1H, Daily (✅/❌).
- Spot check: CE me stock/index ke spot chart pe bhi wahi upar wala S9 bana? PE me spot pe ulta
  (LBB neeche break, PP neeche cross, S2/S3 neeche) bana? Spot ka data sirf signal aane par mangta hai.
  Index ke spot me volume nahi hota, to wahan volume wala rule chhod diya jata hai. Spot pe squeeze/flat aur gate nahi dekhte.
- Stars: > PP = ⭐⭐, > R1 = ⭐⭐⭐, > R2 = ⭐⭐⭐⭐, > R3 = ⭐⭐⭐⭐⭐, weekly PP ke upar = +1 (max 6). R3 = PP + 2×(H−L) (Kite).
  Stars sirf pehle alert me aate hain. Star badhne wala **UPGRADE** alert aapke kehne par band hai.
  Alert ke baad option daily R3 ke upar band ho to us option ka us din alert band.

**Alert ka order**: ek scan me kai alert hon to pehle jiska squeeze zyada, barabar ho to jo zyada flat.

**Band (config se wapas chalu ho sakte hain)**: star UPGRADE alert (`S9_UPGRADE=1`), JACKPOT (`S9_JACKPOT=1`), pichhle hafte ke data ka block
(`S9_BLOCK_IF_NO_WEEKLY=1`). Ladder abhi bana hi nahi.

Sirf upside (buying-only). Stock options monthly, expiry se 4 trading din pehle next month.
Har ghante ATM strike refresh (spot badla to naya ATM).

Alert:
```
🚀 S9 BLAST ⭐⭐⭐⭐
📊 RELIANCE 1560 CE 30 DEC 26
Buy@12.35 time-11:15
📝 Base: SQUEEZE+FLAT | Squeeze 42% | Flat 0.12% | PP-BB 5M✅ 30M✅ 1H❌ D✅ | Spot ⬆️ ✅ BLAST PP-BB✅
```
(time = 15M candle close ka waqt). Squeeze % minus me ho to matlab band average se chaude hain.

## GitHub Actions setup (laptop/VPS nahi chahiye)

1. Ye folder repo me `s9_option_scanner/` naam se rakhna hai (workflow isi folder me chalta hai),
   aur workflow file repo ki jad (root) me `.github/workflows/s9_scan.yml` pe. Folder ka naam badlein
   to workflow file me jahan bhi `s9_option_scanner` likha hai, wahan badalna hoga.
2. Repo → **Settings → Secrets and variables → Actions → New repository secret** — teen secret:
   - `UPSTOX_ACCESS_TOKEN`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
3. **Telegram test:** **Actions** tab → "S9 Option Scanner" → **Run workflow** → `mode` me
   **telegram_test** chuniye → Run. Telegram pe "✅ S9 scanner test message" aana chahiye.
   Na aaye to run laal (fail) hoga aur log me wajah likhi hogi (bot token / chat id).
4. Phir **Run workflow** → `mode` = **scan** se ek baar scan haath se chala ke dekhiye.
5. Bas. Mon–Fri 9:30 se 15:30 tak har 15 min apne aap scan chalega (schedule wale run hamesha scan hi karte hain).

**Kaun sa Upstox token:** roz wala login token nahi, balki Upstox ka **Analytics Token** use kijiye.
Ye 1 saal chalta hai, sirf data padh sakta hai (order nahi laga sakta), aur market data ke liye
static IP nahi chahiye. Banane ka tarika: Upstox Developer Apps page → **Analytics** tab → token generate.
Wahi token `UPSTOX_ACCESS_TOKEN` secret ki value me daaliye — roz update karne ki zaroorat nahi.
(Upstox ke Analytics Token page pe intraday candle wala endpoint alag se naam se likha nahi hai,
isliye pehla run hi confirm karega ki chal raha hai — sure nahi, verify karna.)
Token kabhi expire ya galat hua to bot Telegram pe din me ek baar "⚠️ token expire" message bhejega.

**Dhyan rahe:**
- GitHub ka schedule kabhi 5–15 min late chalta hai. Scanner pichhli saari band candles dekhta hai,
  isliye alert chhootta nahi, bas der se aa sakta hai (alert me candle ka asli time hota hai).
- Public repo me GitHub scheduled workflow ko 60 din bina kisi commit ke band kar deta hai —
  tab Actions tab me dobara "Enable" dabana hoga.
- Token / chat id kabhi code ya `.env` file me likh ke push mat kijiye — sirf Secrets me.
  `.gitignore` me `.env` pehle se hai, to laptop wali `.env` galti se push nahi hogi.

## Signals CSV log (backtest ke liye)

- Har alert jo Telegram pe gaya, `state/signals.csv` me ek line ban jaati hai. Telegram fail hua to line nahi banti.
- Columns: date, time, symbol, underlying, CE_PE, strike, expiry, type (SIMPLE / BLAST / PERFECT),
  stars, buy_price, squeeze_pct, flat_pct, base (SQUEEZE / FLAT / SQUEEZE+FLAT), pp_bb (jaise `5M:Y 30M:Y 1H:N D:Y`),
  spot (jaise `Spot UP:Y BLAST PP-BB:Y`), volume_rule (`MAX` = pichhli 10 candle ke max se upar, `AVG` = sirf average se upar),
  r3_pp (daily R3 − daily PP, points me), r3_pp_pct (wahi doori PP ke % me).
- UPGRADE alert band hai, isliye log me uski line nahi banti. (`S9_UPGRADE=1` karein to `type = UPGRADE` se aayegi.)
- Sirf pichhle **5 trading din** (aaj samet) ki lines rehti hain, purani apne aap hat jaati hain.
- Roz **15:30 wale aakhri scan** ke baad ye file Telegram pe document ban ke aati hai (din me ek baar).
  Excel / Google Sheets me seedhi khul jaati hai.
- Kabhi bhi chahiye to: **Actions** → "S9 Option Scanner" → **Run workflow** → `mode` = **send_log**.

**Dhyan rahe:** state aur CSV dono GitHub Actions ke **cache** me rehte hain. GitHub kabhi kabhi purana
cache mita deta hai (7 din use na ho ya repo ka cache 10 GB se bada ho jaye), tab log khaali se
shuru hoga aur us din pehla scan thoda lamba chalega. Zaroori record ke liye roz shaam wali CSV file
Telegram se save kar lijiye. (send_log mode cache ko badalta nahi, sirf padhta hai.)

## API limit ka hisaab

Upstox limit (har user ke liye): 500 call/min aur 2000 call/30 min.
Lagbhag 220 F&O stocks × 2 + index = ~444 charts.
- Din ka pehla scan (9:30): har chart ke 3 call (purana 5M + daily + aaj ka 5M) ≈ 1,330 call, ~3 min.
  Purana data file me save hota hai, isliye din me dobara nahi aata.
- Baaki har scan: har chart ka 1 call ≈ 445 call, ~1 min.
- 9:30 + 9:45 milakar ~1,780 — limit ke andar. 10:00 wala scan kabhi 2–3 min ruk kar poora hota hai.
- Code khud 1,900/30 min pe rukta hai, isliye limit kabhi paar nahi hogi.
- Same Upstox account se koi doosra scanner (jaise purana Railway wala) bhi chal raha ho to limit dono me bant jayegi.

## VPS / PC pe (optional)

```bash
pip install -r requirements.txt
export UPSTOX_ACCESS_TOKEN=...  TELEGRAM_BOT_TOKEN=...  TELEGRAM_CHAT_ID=...
python test_s9.py                 # sab PASS aana chahiye
python scanner.py --test-telegram # Telegram pe test message
python scanner.py                 # loop mode
```
VPS pe token file se bhi de sakte hain: `UPSTOX_TOKEN_FILE=/home/you/token.txt` — file badlo,
restart ki zaroorat nahi.

## Settings badalna (env var)

`S9_TOP_STOCKS` (0 = sabhi), `S9_INDEXES` (NIFTY,SENSEX), `S9_OTM_STEPS` (0 = ATM), `S9_SIGNAL_TF` (15), `S9_VOL_LOOKBACK` (10),
`S9_MIN_VOLUME` (100), `S9_MIN_BODY_PCT` (0.75), `S9_SQUEEZE_RATIO` (0.7), `S9_SQUEEZE_LOOKBACK` (20),
`S9_FLAT_PCT` (0.2), `S9_FLAT_LOOKBACK` (8), `S9_REQUIRE_BASE` (1), `S9_SPOT_CHECK` (1), `S9_TAG_TFS` (5M,30M,1H,D),
`S9_JACKPOT` (0), `S9_UPGRADE` (0), `S9_DRY_RUN` (1 = sirf print), `S9_HOLIDAYS` (extra chhutti, YYYY-MM-DD).
Weekend aur jis din NIFTY ka candle na aaye, us din apne aap skip.
