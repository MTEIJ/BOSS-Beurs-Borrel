# How prices move

## The market

- Every drink has a **normal price** (from Zettle), a **minimum** (−25%) and a **maximum** (+35%).
- Each sale pushes that drink's price up a little (~3% per unit). The other drinks get a bit cheaper
  together (zero-sum), so the average stays around normal.
- Unsold drinks slowly drift back to their normal price.
- Prices only move because of **real sales**: no random noise.
- The price you pay is fixed per **round** (2 minutes), so the TV, the Kassa and the card reader always agree.
  The thin line on the charts shows where the next round is heading.

## Crashes

- Everything drops to **15% below normal** (never under the minimum or the purchase price) for **90 seconds**.
- Afterwards prices return to where they were before the crash.
- Random crashes come every 25–50 minutes; the **Crash** button in admin starts one right away.
- **Target result** (optional): how much the beurs may give away, or should earn, compared with selling the
  same drinks at normal prices. The target is spread over the evening (**Evening**, default 19:30–23:30), so
  halfway through −50 the plan is −25. Prices lean by *target ÷ expected turnover* (−50 on €200 = −25%,
  capped by **Max lean**, default 8%), harder when behind plan and softer when ahead. Random crashes are skipped
  when you are more than €5 ahead of plan or the target is reached. Overview shows target, plan and the limit
  (green within €10 of plan, orange otherwise). Without a target, the old **profit guard** applies: more than
  5% below normal prices switches random crashes off.
- **Hard limit** (optional, e.g. −75): within €10 of it random crashes stop, prices lean the other way, and the
  Crash button asks for a second click.
- **Noise** (Overview): Off / Low / Medium / High. Small random price moves every round (about 1.5%, 3% or 6%)
  and a livelier TV chart in between. Noise never touches fixed prices.
- Fixed prices (e.g. a free keg at €0) ignore crashes.

## Settings (admin → Settings)

| Setting | Default | |
|---|---|---|
| Price round | 120 s | How often the pay price changes |
| Crash depth | 15 % | 100 % = all the way down to the minimum |
| Crash length | 90 s | |
| Target result | off | In euros vs normal prices: −50 = may give away €50, 20 = earn €20 extra |
| Hard limit | off | Never past this, e.g. −75 |
| Evening | 19:30–23:30 | When the target should be reached (a typical Astatine borrel) |
| Expected turnover | €200 | Turnover at normal prices; sets how hard prices lean |
| Max lean | 8 % | Furthest prices sit from normal while steering |
| Cash on the Kassa | off | |

Drinks tab: the folders are listed on the left in Kassa order (drag to reorder, click to open one). Drag a drink to
reorder it or drop it on a folder on the left; *Sort A–Z* / *Most sold* orders a whole folder at once. Click a drink or folder name to rename it (an empty drink
name goes back to the Zettle name). Per drink: on/off, folder, **Fixed €**, **Min €**, **Max €**, **Cost €**.
Saved in `data/items.json` and `data/settings.json`.

## How the bar sells (admin → Settings)

Tick any combination; the Kassa app and the Zettle app can be used side by side.

| Option | What happens | API key needs |
|---|---|---|
| **Kassa app** | Bartenders sell on the BOSS Beurs Kassa app at the live price. Switches at once. | READ:PURCHASE, READ:PRODUCT |
| **Update prices in Zettle** | Prices are pushed into Zettle every round, so the normal Zettle app sells at beurs prices too. The Zettle app needs a **manual refresh** to show them. Only while the market is closed. | + WRITE:PRODUCT |
| **Demo** | Your enabled Zettle drinks (example drinks without a key) with simulated sales; nothing is written to Zettle and the Kassa books without charging a card. Every screen shows DEMO. The program restarts when you switch it. | READ:PRODUCT |

Sales made in the normal Zettle app are always read from Zettle. Saved in `data/settings.json` (older
setups with `BEURS_MODE` in `.env` are picked up automatically).

With *Update prices in Zettle* the full product library is backed up first (`data/backups`), only beurs items get
new prices, and closing the market puts the originals back and checks them. If the laptop dies mid-borrel,
the next start still knows the true originals.

Items come straight from the Zettle library: every **variant with a fixed price** becomes an item.
Products with "price at checkout" can't be on the beurs (they're listed in admin).

## Alcoholwet

Some municipalities restrict alcohol price promotions in bars (e.g. happy-hour bans). The defaults keep
discounts at 25% or less, and admin warns above that. Check the APV of the gemeente and present the
night as a game, not as cheap drinks. The bar keeps checking ID (NIX18) as always.
