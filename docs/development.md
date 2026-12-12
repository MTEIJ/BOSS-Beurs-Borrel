# 🛠️ Development

## Run from source

```bash
pip install -r requirements-dev.txt
pytest                      # market engine, Zettle (fake API), storage, security
python run.py --headless    # then open http://127.0.0.1:8000
```

On Windows `start.bat` does the same without installing anything (portable Python in `data/tools`).
`BOSS_HOME=/some/folder` keeps `.env` and `data/` somewhere else while testing.

## Code map

| | |
|---|---|
| `beurs/main.py` | Start-up (opens admin in the browser), restarts after setup, clean stop when the window closes, self-update routes |
| `beurs/store.py` | `.env`, `data/settings.json`, `data/items.json`, moving old setups over |
| `beurs/setup.py` + `static/setup.html` | Setup page |
| `beurs/app.py` | Web server: API, admin + Kassa/ticker pages, PINs, Cloudflare Access check |
| `beurs/market.py` | Price engine |
| `beurs/zettle.py`, `beurs/sync.py` | Zettle API client, bridge with backup/restore, demo simulator |
| `beurs/tunnel.py` | Cloudflare Tunnel (downloads and refreshes `cloudflared` itself) |
| `beurs/updater.py` | Self-update of the exe |
| `android/` | Tablet app (Kotlin, Zettle Payments SDK) |

## Releases

Everything is built by GitHub Actions; nobody builds on their own laptop.

| Workflow | When | Result |
|---|---|---|
| *Desktop app* | change in `beurs/`, `tests/`, requirements; **monthly**; or by hand | tests → `BOSS-Beurs.exe` → smoke test → release `beurs-v2.0.<n>` (marked *Latest*) |
| *Android app* | change in `android/`, or by hand | `BOSS-Beurs-Kassa-1.0.<n>.apk` → release `kassa-v1.0.<n>` |

The exe and the tablet app find their own updates in these releases. A failing test means no release, so a
broken build never reaches the bar.

## Keeping it running for years

Mostly automatic. Things to check about **once a year** (e.g. when a new BOSS board starts):

- [ ] Actions tab: are the last *Desktop app* and *Android app* runs green? Run them by hand if unsure.
- [ ] `ZETTLE_PACKAGES_TOKEN` not expired (the Android build fails with 401 when it is).
- [ ] Zettle API key still works (setup page checks it), Cloudflare tunnel healthy.
- [ ] Signing key + `.env` backed up in the board's password manager; repo access only for the current BOSS members.
- [ ] Rotate PINs.

What updates itself: Python packages (monthly exe build), `cloudflared` (downloaded fresh every ~6 weeks),
the exe and the tablet app (self-update). Settings files ignore unknown keys, so old and new versions
can read each other's `data/` folder.

When something external changes:
- **Zettle SDK**: bump `zettleVersion` in `android/app/build.gradle.kts` (see Zettle's GitHub for releases).
- **Android build tools**: bump the Android Gradle Plugin / Gradle versions in `android/` and the workflow.
- **GitHub Actions**: bump the `@v4`/`@v5` action versions when GitHub warns about deprecations.
