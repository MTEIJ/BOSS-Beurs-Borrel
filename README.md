<p align="center"><img src="beurs/static/logo.png" alt="BOSS" height="90"></p>

<h1 align="center">BOSS Beurs Borrel</h1>

<p align="center">Stock-exchange borrel for BOSS: drink prices follow demand and the market crashes now and then.</p>

<p align="center">
  <a href="https://github.com/MTEIJ/BOSS-Beurs-Borrel/releases/latest"><img alt="Download the laptop program" src="https://img.shields.io/badge/Windows-laptop_program-7b1f2d?style=flat-square"></a>
  <a href="https://github.com/MTEIJ/BOSS-Beurs-Borrel/releases/download/kassa-latest/BOSS-Beurs-Kassa.apk"><img alt="Download the Kassa app" src="https://img.shields.io/badge/Android-Kassa_app-4a1019?style=flat-square"></a>
  <img alt="Laptop program version" src="https://img.shields.io/github/v/release/MTEIJ/BOSS-Beurs-Borrel?filter=beurs-v*&label=laptop&style=flat-square&color=555">
  <img alt="Kassa app version" src="https://img.shields.io/github/v/release/MTEIJ/BOSS-Beurs-Borrel?filter=kassa-v*&label=kassa&style=flat-square&color=555">
</p>

## What it does

- Prices of drinks that sell go up, the rest go down. Prices change once per round (2 minutes by default).
- Random or manual **crashes**: everything 15% off for 90 seconds.
- **TV screen** with charts and a ticker; guests can follow it on their phone via a QR code.
- **Kassa app** on the Android tablet: bartenders sell at the live price with the Zettle card reader.
  Alternatively the prices are written into Zettle so the normal Zettle app can be used.
- Afterwards: CSV files with every sale and the result compared with normal prices.

## Running a borrel

1. Download `BOSS-Beurs-<version>.exe` from the latest release and put it in its own folder.
2. Start it. The BOSS Beurs window opens; keep it open during the borrel. The first time, the setup page
   asks for the Zettle API key and creates the PINs.
3. In admin: **Open market**. Put the TV screen full screen (F11) and click *Sound* once.
4. Bartenders open the *BOSS Beurs Kassa* app on the tablet and log in with the Kassa PIN.
5. At the end: **Close market**, then **Exit BOSS Beurs** in the window. Normal prices go back into Zettle.

The exe and the Kassa app update themselves from the GitHub releases.

## Files

```
BOSS-Beurs-*.exe the program (an update replaces it with the new version's file)
.env             Zettle key, PINs, Cloudflare settings (private, never commit)
data/            drinks, settings, CSV exports, Zettle backups, log
```

## Documentation

| | |
|---|---|
| [Getting started](docs/getting-started.md) | Setup and a borrel from start to finish |
| [Online links](docs/online-links.md) | Cloudflare tunnel and domain, also for setting it up again on a new domain |
| [Tablet app](docs/tablet-app.md) | Installing and building the Kassa app |
| [How prices move](docs/how-it-works.md) | Market engine, crashes, target result, noise, settings |
| [Security](docs/SECURITY.md) | What is protected and what the board should do |
| [Development](docs/development.md) | Source, tests, releases, maintenance, handing over |
