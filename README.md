# BOSS Beurs Borrel

A stock-exchange borrel for **BOSS – Borrelcommissie S.A. Astatine**. Drink prices move with demand: popular drinks get more expensive, ignored drinks get cheaper, and every so often the market **crashes** and everything drops to its floor price.

- **TV ticker** – a trading-floor screen: BOSS INDEX, a board with every item (pages automatically when there are many), a big rotating chart with smooth curves, top gainers / best deals / most traded, a ticker tape, a market-crash screen with siren, and a QR code. Works on phones too.
- **Admin panel** – open/close the market, crash button, random crashes, sales and margin per drink
- **Till app (BOSS Beurs Kassa)** – Android app for the bar tablet: tap drinks, pay with the Zettle card reader at the live beurs price (Zettle Payments SDK), or book cash
- **Zettle** – reads sales automatically and can push the prices into your Zettle till, with a backup and automatic restore
- **Public link** – the screens (and only the screens) can be shared through Cloudflare Tunnel (or wormhole.bar, Pinggy, Tailscale)

```
 Zettle  ──sales──▶  laptop at the bar (python run.py)  ──▶  TV  /ticker
   ▲                  market engine                     ──▶  tablet app  /pos  (card reader via Zettle SDK)
   └──prices (opt.)── backup + restore                  ──▶  you  /admin   (local network + PIN)
                                                        ──▶  public link  (read-only: /ticker)
```

## Quick start - one double-click

**Windows:** double-click **`start.bat`**. (macOS/Linux: `./start.sh`.)

The first time, it:
1. downloads a portable Python and `cloudflared` into the `tools` folder - nothing is installed on the PC, delete the folder to remove everything;
2. asks a few questions: admin PIN, Zettle API key (or Enter for demo mode), whether the app may set prices in Zettle, which Zettle category, and your Cloudflare tunnel token (or Enter for a temporary public link);
3. starts, and opens the TV ticker and the admin page in your browser.

Every next time it just starts. Click **Open market** in admin, put the ticker full screen (F11) on the TV and click **Sound** once.

Your answers are saved in `config.yaml`, `zettle_api_key.txt` and `cloudflare_token.txt` (all git-ignored). Delete `config.yaml` to run the questions again.

## How prices move

| Setting (`config.yaml`) | What it does |
|---|---|
| `base`, `floor`, `ceiling` | Normal price and the hard limits per drink |
| `step` | Price rise for every unit sold |
| `cross_effect` | When one drink is bought, the others together get cheaper by this share of its rise (1.0 = zero-sum, the average price stays around normal) |
| `jitter` | Small live movement of the *indicative* price on the charts, so the market always looks alive |
| `decay_minutes` | Unsold drinks drift back to their base price |
| `round_seconds` | Prices are fixed per round (default 2 min), so the screen and the till always agree |
| `crash.*` | Crash length, random crashes, and where prices restart after a crash |

The charts show the **indicative** price (moves continuously); the price you pay is fixed per round and shown as the white tag and on the board. During a crash every drink sits at its floor. Afterwards prices restart halfway between floor and base.

**Alcoholwet:** some municipalities restrict alcohol price promotions in bars (e.g. Amsterdam bans happy hours). The app warns you if a floor is more than 25% below base. Check the APV of your gemeente, and present the night as a game, not as cheap drinks.

## Till app for the tablet (BOSS Beurs Kassa)

Bartenders use an Android app on the tablet with the card reader. It shows the till page of the laptop
(`/pos`): tap drinks, the order uses the live beurs prices, **Pay by card** starts the payment on the
Zettle card reader for exactly that amount (Zettle Payments SDK), **Cash** books a cash sale. The money goes
to your normal Zettle account. Sales go straight into the market, so prices never have to be pushed to
the Zettle app - run the beurs in `zettle-read` mode.

**One-time setup**
1. developer.zettle.com → sign in with the BOSS Zettle account → create an app of type
   **Payments SDK for Android**, redirect URL `bossbeurs://zettle/callback` → you get a **Client ID**.
2. github.com → Settings → Developer settings → Personal access tokens → **Tokens (classic)** → new token
   with only **`read:packages`** (Zettle publishes the SDK on GitHub Packages, which needs a token).
3. This repo → Settings → Secrets and variables → Actions → add secrets `ZETTLE_CLIENT_ID` and `ZETTLE_PACKAGES_TOKEN`.
4. Actions tab → **Android app (BOSS Beurs Kassa)** → Run workflow (it also runs on every change in `android/`).
   Download the APK from the run's *Artifacts*, copy it to the tablet and install it
   (allow "install unknown apps" for the file manager / browser once).
5. Open the app → type the laptop address shown in the black start window (e.g. `http://192.168.0.124:8000`)
   → PIN → tap **Log in to Zettle** → in ⋮ *Card reader settings* pair the card reader.

After that the app updates itself from the GitHub releases (same signing key, kept in GitHub Secrets) and keeps the login.
Card payments only work in the app; in a normal browser `/pos` can still book cash (handy for testing).
If the laptop can't be reached right after a card payment, the app keeps the payment and books it as soon as
the connection is back - never charge twice.

## Connecting Zettle

### 1. Which items are on the beurs
The items come **straight from your Zettle product library** - you don't list them in the config:
- `zettle.category: ""` → every product with a fixed price. `zettle.category: "Drinks"` → only that Zettle category (recommended, so merch or deposits stay off the screen).
- Every **variant** with a fixed price becomes its own item (e.g. *Wijn Rood*, *Wijn Wit*). Products with "price at checkout" are skipped and listed in /admin.
- `zettle.exclude` leaves products out; `overrides` lets you hide an item or set its ticker symbol, floor, ceiling, step or cost.
- Each item's Zettle price is its opening price; floor/ceiling/step come from `market.defaults` (−25% / +35% / 3% per sale).
- Changed something in Zettle? Press **Reload items** in /admin (while the market is closed).

In `zettle-write` mode **only these beurs items** get dynamic prices; everything else in Zettle is never written.

### 2. API key
On my.zettle.com, go to *Apps → API keys* and create a key:

| Mode | Tick |
|---|---|
| `zettle-read` – sales only, bartenders type the price | **READ:PURCHASE, READ:PRODUCT** |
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

Only the read-only screen server (`public_port`, default 8001) is shared. It serves `/ticker` and prices, never `/admin`, `/pos` or revenue. Set `tunnel.provider` in `config.yaml`:

| Provider | Link | Notes |
|---|---|---|
| `cloudflare` + token | `https://beurs.yourdomain.nl` (fixed) | **Recommended.** Free, no time limit, works on Windows. Needs a domain on Cloudflare - setup below. |
| `cloudflare`, no token | `https://<random>.trycloudflare.com` | Free quick tunnel, no time limit, but a new link every time the app starts. Good for testing. |
| `wormhole` | `https://boss-beurs.wormhole.bar` (fixed) | Free. Install the [wormhole CLI](https://wormhole.bar), run `wormhole login` once (GitHub) to claim the subdomain. Windows build is "coming soon" on their site; `go install github.com/MuhammadHananAsghar/wormhole/cmd/wormhole@latest` or WSL may work. |
| `pinggy` | fixed with a **Pinggy Pro** token | Uses the built-in `ssh`. Without a token: works, but the link changes every 60 minutes. |
| `tailscale` | `https://<laptop>.<tailnet>.ts.net` (fixed) | Free. Install Tailscale, log in, allow Funnel for your tailnet once. |
| `none` | – | Screens only on the local Wi-Fi |

The current link and its QR code appear in /admin and on the TV ticker.

### Cloudflare Tunnel setup (once)
1. Install `cloudflared` on the bar laptop. Windows: `winget install --id Cloudflare.cloudflared`; macOS: `brew install cloudflared`.
2. You need a domain whose DNS is managed by Cloudflare (a free Cloudflare account is enough).
3. In the Cloudflare dashboard (Zero Trust → Networks → Tunnels): create a tunnel of type *Cloudflared*, give it a name like `boss-beurs`, and copy the **token** from the install command it shows. You don't need to run that command - the app runs `cloudflared` itself.
4. Add a **public hostname** to the tunnel, e.g. `beurs` on `yourdomain.nl`, with service `HTTP` → `localhost:8001` (the `public_port`).
5. In `config.yaml`: `provider: cloudflare`, `cloudflare_hostname: beurs.yourdomain.nl`, and put the token in the `CLOUDFLARE_TUNNEL_TOKEN` environment variable (or `cloudflare_token`, but then never commit that file).

Point the hostname at port **8001**, never at 8000 - that one has /admin.

## Development

```bash
pip install -r requirements-dev.txt
pytest            # market engine + Zettle bridge against a fake Zettle API
python run.py     # uses config.yaml
```

Code: `beurs/market.py` (price engine), `beurs/zettle.py` (API client), `beurs/sync.py` (Zettle bridge with backup/restore, demo simulator), `beurs/tunnel.py` (public link), `beurs/app.py` (web server), `beurs/static/` (pages).
