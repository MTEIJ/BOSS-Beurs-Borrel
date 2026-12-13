# Getting started

## What you need

- The **bar laptop** (Windows 10 or 11) with internet.
- The **TV**, connected to the laptop (HDMI) or showing the public link.
- The **Android tablet** with the Zettle card reader and the *BOSS Beurs Kassa* app ([tablet app](tablet-app.md)).
- The **Zettle API key** of BOSS (ask the treasurer or the previous BOSS board).

## First time on a laptop

1. Download **`BOSS-Beurs-<version>.exe`** from the [latest release](https://github.com/MTEIJ/BOSS-Beurs-Borrel/releases/latest).
2. Make a folder, e.g. `Documents\BOSS Beurs`, and put the exe in it. Everything the program saves stays in that folder.
3. Double-click it. Windows may say *"Windows protected your PC"* → **More info → Run anyway** (the program isn't code-signed).
4. A small **BOSS Beurs window** opens: that's the beurs running. Keep it open; it has *Admin*, *TV screen*,
   *Setup* and **Exit BOSS Beurs**. Closing it asks first. Your browser opens the **setup page**:
   - **Zettle API key**: paste it. The page checks it with Zettle right away. No key yet? Leave it empty to
     try the beurs in demo (made-up drinks, simulated sales).
   - **PINs**: made up for you. The **admin PIN** is for the committee, the **Kassa PIN** for the bartenders. Write them down.
   - **Online links** (optional): see [online links](online-links.md).
5. **Save & start**. The admin screen opens in your browser. Closed the browser by accident? The beurs keeps
   running; open `http://127.0.0.1:8000/admin` again.
6. In admin, open **Settings → How the bar sells** and tick what you use:
   - **Kassa app** (on by default): bartenders sell on the BOSS Beurs Kassa app.
   - **Update prices in Zettle**: the beurs prices go into your Zettle products, so the normal Zettle app
     can sell too. The Zettle app does **not** refresh by itself: refresh it by hand after every price round.
   - Both at once is fine. **Demo** is for trying things out with your own drinks: simulated sales, no card payments, DEMO on every screen (the program restarts when you switch it).

Moving to another laptop? Copy the whole folder (with `.env` and `data`) and you're set.

## A borrel, start to finish

| When | What |
|---|---|
| Before | Start the exe. Check the **Drinks** tab in admin: tick off what you don't sell tonight, drag them in the order you like (the Kassa uses the same order and folders). |
| Before | Free keg? Type `0` in **Fixed €** for that drink. |
| Doors open | **Open market**. Open the TV screen, press F11, click **Sound** once (for the crash siren). |
| During | Prices change every 2 minutes. Random crashes happen by themselves; the **Crash** button starts one right away. |
| During | The tablet shows the same prices as the TV. A changed price during an order? The Kassa asks before charging. |
| End | **Close market**, then **Exit BOSS Beurs** (in the BOSS Beurs window, or Settings in admin). Prices go back to normal; the evening is saved as CSV in `data/exports`. |
| Oops | Laptop crashed mid-borrel? Start the program again: it puts the normal Zettle prices back first. Double-clicking the exe while it's running just opens admin. |

## After the borrel

- `data/exports/…-sales.csv`: every sale (time, item, price, card/cash, Zettle payment reference).
- `data/exports/…-summary.csv`: per item: sold, takings, takings at normal prices, margin.
- Compare the **card** total with the Zettle report of that evening.

## Changing things later

- **Admin → Settings**: how the bar sells (Kassa app / Zettle app / demo), price round, crash depth and
  length, target result (e.g. −50 to give away €50), cash on the Kassa.
- **Admin → Setup**: Zettle key, PINs, Cloudflare links (only on the laptop itself).
- Forgot the admin PIN? It's in the `.env` file in the program folder (`ADMIN_PIN=`).

## Something's wrong

| Problem | Fix |
|---|---|
| Setup says Zettle doesn't accept the key | Make a new key on my.zettle.com → API keys (see the setup page for the boxes to tick). |
| The tablet can't connect | Admin → Settings → **Connect** shows the address to type in the Kassa app. Same Wi-Fi as the laptop? Or use the private link ([online links](online-links.md)). |
| The public link doesn't work | See the status in admin; check the Cloudflare routes ([online links](online-links.md)). |
| Starting takes a few seconds longer than usual | It is installing a new version - that only happens at start-up, never during a borrel. |
| The program closed by itself / no BOSS Beurs window | Look in `data/beurs.log` in the program folder, or ask the IT person of BOSS. |
