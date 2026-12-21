# BB Squeeze & Breakout Scanner (GitHub Pages, live)

Ye folder wahi scanner GitHub Pages par chalata hai, market time me har 15 min naye data ke saath.

- `build_live.py`  Yahoo Finance se 218 F&O stocks ka 60 din ka 15-min aur daily data laata hai
  (koi key nahi), aaj ki sirf band ho chuki candles rakhta hai, aur `data.json`, `meta.json`, `index.html` banata hai.
- `bb_data.py`     data format aur helper functions (claude.ai wale dashboard ke updater jaisa).
- `template.html`  page. Isi ko badlein.
- `fo_list.txt`    F&O symbols ki list.
- Workflow: `.github/workflows/bb_scanner_pages.yml`.

Page khula ho to har 2 min `meta.json` dekhta hai, aur naya data aate hi khud refresh ho jaata hai.

## Ek baar ki setting
1. Ye pull request merge karein.
2. Repo → Settings → Pages → "Build and deployment" → Source: **GitHub Actions** chunein.
3. Actions tab → "BB Scanner Live (Pages)" → **Run workflow** (pehli baar haath se).
4. Link: `https://sumansarvesh.github.io/b3-detector/bbscanner/`

## Dhyan rakhein
- Repo public hai, isliye Pages ka link bhi public hai (sirf market data hai, koi secret nahi).
- GitHub ka schedule 5–15 min late chal sakta hai, kabhi ek run chhoot bhi sakta hai.
- Yahoo ka data kabhi kabhi purane din ki koi chhooti candle baad me bhar deta hai, isliye purane din me bahut chhota fark aa sakta hai.
- Agar Yahoo GitHub se request rok de (bahut kam hota hai), us run me site purani hi rahegi; agla run phir koshish karega.
