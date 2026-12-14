# Tablet app: BOSS Beurs Kassa

The bartenders' Kassa on the Android tablet. It shows the Kassa page of the beurs laptop (folders, tiles,
order) and charges cards on the **Zettle card reader** at exactly the live beurs price. The money goes to
the normal BOSS Zettle account. Sales go straight into the market.

## Installing (once per tablet)

1. On the tablet, download the [newest Kassa app](https://github.com/MTEIJ/BOSS-Beurs-Borrel/releases/download/kassa-latest/BOSS-Beurs-Kassa.apk)
   and open the `.apk`. Allow "install unknown apps" for the browser once, then **Install**.
2. Open the app → type the laptop address (shown in admin, e.g. `https://kassa.example.nl`) → **Connect**.
3. Enter the **Kassa PIN** → **Log in to Zettle** (BOSS account) → ⋮ **Card reader settings** → pair the reader.

## Updates

The app updates itself: when it starts it installs a newer version if there is one, and while it's open
the ⋮ menu shows **Update app** (never during a payment). Android only accepts an update signed with the
BOSS key, so nobody can slip in a fake version.

## Using it

- Tap a **folder**, tap drinks, **Pay by card**. The reader asks for the card; the sale is booked when it's paid.
- Prices changed while you were ordering? The app shows the new total and asks first.
- Laptop unreachable right after a payment? The app keeps the payment and books it once the connection is back. Never charge twice.
- Cash is off by default (admin → settings → *Cash on the Kassa*).
- Card reader dropped and won't connect again? ⋮ → **Reconnect card reader** (also offered after a failed
  payment). The app restarts itself, keeps the order, and opens the card reader settings. No need to close the app.

## Building the app (maintainers)

GitHub builds it automatically on every change in `android/` (workflow *Android app*). It needs these
repository secrets (Settings → Secrets and variables → Actions):

| Secret | What |
|---|---|
| `ZETTLE_CLIENT_ID` | developer.zettle.com → app of type *Payments SDK for Android*, redirect URL `bossbeurs://zettle/callback` |
| `ZETTLE_PACKAGES_TOKEN` | GitHub token (classic) with only `read:packages`. Zettle publishes its SDK on GitHub Packages. Give it an expiry and renew it when the build says so. |
| `KASSA_KEYSTORE_B64` / `KASSA_KEYSTORE_PASSWORD` | The signing key. Keep a copy in the board's password manager. **Lose it and every tablet needs one manual reinstall.** |

Versions: `1.0.<build number>`, released as `kassa-v1.0.<n>`.
