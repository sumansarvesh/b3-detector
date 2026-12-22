# TPS Breakout Scanner (INDEX, F&O Stocks) — GitHub Pages, live

Developed by - Suman Kumar. Market time me har 15 min naye data ke saath GitHub Pages par chalta hai.

- `update_dashboard.py`  Yahoo Finance se NIFTY, BANKNIFTY, SENSEX (spot) aur `fo_list.txt` ke F&O stocks ka data laata hai
  (koi key nahi): 60 din ka 15-min (volume ke saath), 21 din ka 5-min aur daily. `--intraday` me aaj ki sirf band ho
  chuki candles rakhta hai. `data.json`, `data5.json`, `meta.json`, `index.html` banata hai.
- `template.html`  page (Home, Options, Backtest, How to use). Isi ko badlein.
- `fo_list.txt`    F&O symbols ki list.
- Workflow: `.github/workflows/bb_scanner_pages.yml`.

Page khula ho to har 2 min `meta.json` dekhta hai, aur naya data aate hi khud refresh ho jaata hai.

## Ek baar ki setting
1. Ye pull request merge karein.
2. Repo → Settings → Pages → "Build and deployment" → Source: **GitHub Actions** chunein.
3. Actions tab → "TPS Breakout Scanner Live (Pages)" → **Run workflow** (pehli baar haath se).
4. Link: `https://sumansarvesh.github.io/b3-detector/bbscanner/`

## Dhyan rakhein
- Repo public hai, isliye Pages ka link bhi public hai (sirf market data hai, koi secret nahi).
- GitHub ka schedule 5–15 min late chal sakta hai, kabhi ek run chhoot bhi sakta hai.
- Index ke current month future Yahoo par nahi milte; uske liye broker API (jaise Upstox) aur GitHub Secret me token chahiye.
- Index spot par volume nahi hota, isliye unka S9 bina VWAP ke "S9*" dikhta hai.
