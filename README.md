<p align="center"><img src="beurs/static/logo.png" alt="BOSS" height="90"></p>

<h1 align="center">BOSS Beurs Borrel 📈🍺</h1>

<p align="center"><b>The stock-exchange borrel of the Borrelcommissie S.A. Astatine.</b><br>
Drink prices move with demand. Buy low, drink high. Watch out for the crash.</p>

<p align="center">
  <a href="https://github.com/MTEIJ/BOSS-Beurs-Borrel/releases/latest/download/BOSS-Beurs.exe"><img alt="Download for Windows" src="https://img.shields.io/badge/Download-BOSS--Beurs.exe-7b1f2d?style=for-the-badge&logo=windows&logoColor=white"></a>
  &nbsp;
  <a href="https://github.com/MTEIJ/BOSS-Beurs-Borrel/releases?q=kassa&expanded=true"><img alt="Tablet app" src="https://img.shields.io/badge/Tablet%20app-BOSS%20Beurs%20Kassa-3ddc84?style=for-the-badge&logo=android&logoColor=white"></a>
</p>
<p align="center">
  <img alt="Latest version" src="https://img.shields.io/github/v/release/MTEIJ/BOSS-Beurs-Borrel?filter=beurs-v*&label=laptop%20program&color=f3c969">
  <img alt="Latest tablet app" src="https://img.shields.io/github/v/release/MTEIJ/BOSS-Beurs-Borrel?filter=kassa-v*&label=tablet%20app&color=3ddc84">
</p>

---

## How it works (the 20-second version)

- 🍺 **Everyone wants Weizen?** Its price climbs. Nobody touches the Radler? It gets cheaper.
- 💥 **Every now and then the market crashes.** Everything is 15% off for 90 seconds. Sirens. Chaos. Queues.
- 📺 **The TV** shows it all like a real trading floor: charts, gainers, best deals and a ticker tape.
- 📱 **Guests** scan the QR code and follow the market on their phone.
- 💳 **Bartenders** sell on the tablet with the Zettle card reader, always at the live price.
- 🧾 **Afterwards** you get a CSV with every sale and the profit/loss compared with normal prices.

## For drafters: running a beurs

1. **Download** `BOSS-Beurs.exe` with the button above and put it in its own folder.
2. **Double-click** it. Your browser opens and a 🍺 BOSS icon appears next to the clock. The first time you get the setup page: pick how you sell, paste the Zettle key, write down the PINs. Done.
3. **Open the market** in the admin screen, put the 📺 TV ticker full screen (F11) and click *Sound* once.
4. **Bartenders** open *BOSS Beurs Kassa* on the tablet and log in with the till PIN.
5. **Close the market** at the end, then **Stop BOSS Beurs** via the icon next to the clock. Prices go back to normal and the evening's numbers are saved.

The program updates itself: every time you start it, it fetches the newest version first.
Stuck? 👉 [docs/getting-started.md](docs/getting-started.md)

## Where things live

```
BOSS-Beurs.exe     the program
.env               keys, PINs and links (setup page)        - keep private!
data/              item layout, settings, CSV exports, backups (admin page)
```

## More docs

| | |
|---|---|
| 🚀 [Getting started](docs/getting-started.md) | Setup, a borrel from start to finish, after the borrel |
| 🌐 [Online links](docs/online-links.md) | Screens on phones and the till over eduroam (Cloudflare) |
| 📱 [Tablet app](docs/tablet-app.md) | Installing and building BOSS Beurs Kassa |
| 📈 [How prices move](docs/how-it-works.md) | The market engine, crashes, settings and the Alcoholwet |
| 🔒 [Security & privacy](docs/SECURITY.md) | What's protected, and what the board should do |
| 🛠️ [Development](docs/development.md) | Running from source, tests, releases, yearly maintenance |

<p align="center"><sub>Made with ❤️ and a lot of Weizen by the BoCo · Proost! 🍻</sub></p>
