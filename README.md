# BOSS Beurs Borrel

A stock-exchange borrel for **BOSS – Borrelcommissie S.A. Astatine**. Drink prices move with demand: popular drinks get more expensive, ignored drinks get cheaper, and every so often the market **crashes** and everything drops to its floor price.

- **TV ticker** – live prices, charts, a market-crash screen with a siren, and a QR code to follow along on your phone
- **Admin panel** – open/close the market, crash button, random crashes, sales and margin per drink
- **Bar price list** – a simple phone or tablet view for the bartenders
- **Zettle** – reads sales automatically and can push the prices into your Zettle till, with a backup and automatic restore
- **Public link** – the screens (and only the screens) can be shared through wormhole.bar, Pinggy or Tailscale

```
 Zettle  ──sales──▶  laptop at the bar (python run.py)  ──▶  TV  /ticker
   ▲                  market engine                     ──▶  bartenders  /bar
   └──prices (opt.)── backup + restore                  ──▶  you  /admin   (local network + PIN)
                                                        ──▶  public link  (read-only: /ticker, /bar)
```

## Quick start (demo, no Zettle)

1. Install Python 3.11+.
2. Double-click **`start.bat`** (Windows) or run `./start.sh` (macOS/Linux).
   The first run creates `config.yaml` and opens it so you can edit it. Then start again.
3. The admin page opens. The default PIN is `1234`; change `admin_pin` in `config.yaml`.
4. Click **Open market**. Open `/ticker` on the TV, press F11, and click *Enable sound* once.

In `mode: demo` the app simulates sales, so you can try out crashes and pricing without touching Zettle.

## How prices move

| Setting (`config.yaml`) | What it does |
|---|---|
| `base`, `floor`, `ceiling` | Normal price and the hard limits per drink |
| `step` | Price rise for every unit sold |
| `cross_effect` | When one drink is bought, the others get a little cheaper |
| `decay_minutes` | Unsold drinks drift back to their base price |
| `round_seconds` | Prices are fixed per round (default 2 min), so the screen and the till always agree |
| `crash.*` | Crash length, random crashes, and where prices restart after a crash |

During a crash every drink sits at its floor. Afterwards prices restart halfway between floor and base.

**Alcoholwet:** some municipalities restrict alcohol price promotions in bars (e.g. Amsterdam bans happy hours). The app warns you if a floor is more than 25% below base. Check the APV of your gemeente, and present the night as a game, not as cheap drinks.

## Connecting Zettle

### 1. Create the beurs products (once)
In Zettle, add one product per drink, named exactly like `zettle_name` in the config (`Beurs - Bier`, `Beurs - Wijn`, …), each with **one** variant. Put them in their own category. The app **only ever touches these products**. Your normal products are never written.

### 2. API key
On my.zettle.com, go to *Apps → API keys* and create a key:

| Mode | Tick |
|---|---|
| `zettle-read` – sales only, bartenders type the price | **READ:PURCHASE** |
| `zettle-write` – app also sets the prices in Zettle | **READ:PURCHASE, READ:PRODUCT, WRITE:PRODUCT** |

Save the key in `zettle_api_key.txt` next to `config.yaml` (it's git-ignored), or in the `ZETTLE_API_KEY` environment variable. If the app can't read the client ID from the key, copy it into `zettle.client_id`.

### 3. Safety in `zettle-write` mode
- **Before any change**, the full product library is saved to `backups/products-<time>.json`, and the original beurs prices to `backups/active-beurs.json`. If the products can't be found exactly, the app refuses to start and changes nothing.
- Prices are pushed once per round, and immediately on a crash.
- **Close beurs** (in /admin) and **Ctrl+C** both put the original prices back and then **read them back to check**.
- If the laptop dies mid-borrel, `active-beurs.json` stays behind. The next start uses the true originals from that file, so pressing *Close beurs* restores them correctly.

### 4. Test before the borrel (important)
These were built from Zettle's public API docs and tested against a fake Zettle, not your real account yet:
1. Start in `zettle-read` mode, sell one `Beurs - Bier` (€0.01 custom price is fine, refund it afterwards), and check that it shows up in /admin within ~5 seconds.
2. Switch to `zettle-write` and set `round_seconds: 30`. Check that the new price appears **in the Zettle app on the till**, and how long that takes. If it takes longer than a round, raise `round_seconds`.
3. Click *Close beurs* and check that the prices in Zettle are back to normal.

## Public link for the screens

Only the read-only screen server (`public_port`, default 8001) is shared. It serves `/ticker`, `/bar` and prices, never `/admin` and never revenue. Set `tunnel.provider` in `config.yaml`:

| Provider | Link | Notes |
|---|---|---|
| `wormhole` | `https://boss-beurs.wormhole.bar` (fixed) | Free. Install the [wormhole CLI](https://wormhole.bar), run `wormhole login` once (GitHub) to claim the subdomain. Windows build is "coming soon" on their site; `go install github.com/MuhammadHananAsghar/wormhole/cmd/wormhole@latest` or WSL may work. |
| `pinggy` | fixed with a **Pinggy Pro** token | Uses the built-in `ssh`. Without a token: works, but the link changes every 60 minutes. |
| `tailscale` | `https://<laptop>.<tailnet>.ts.net` (fixed) | Free. Install Tailscale, log in, allow Funnel for your tailnet once. |
| `none` | – | Screens only on the local Wi-Fi |

The current link and its QR code appear in /admin and on the TV ticker.

## Development

```bash
pip install -r requirements-dev.txt
pytest            # market engine + Zettle bridge against a fake Zettle API
python run.py     # uses config.yaml
```

Code: `beurs/market.py` (price engine), `beurs/zettle.py` (API client), `beurs/sync.py` (Zettle bridge with backup/restore, demo simulator), `beurs/tunnel.py` (public link), `beurs/app.py` (web server), `beurs/static/` (pages).
