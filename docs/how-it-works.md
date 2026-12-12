# 📈 How prices move

## The market

- Every drink has a **normal price** (from Zettle), a **minimum** (−25%) and a **maximum** (+35%).
- Each sale pushes that drink's price up a little (~3% per unit). The other drinks get a bit cheaper
  together (zero-sum), so the average stays around normal.
- Unsold drinks slowly drift back to their normal price.
- Prices only move because of **real sales**: no random noise.
- The price you pay is fixed per **round** (2 minutes), so the TV, the till and the card reader always agree.
  The thin line on the charts shows where the next round is heading.

## Crashes 💥

- Everything drops to **15% below normal** (never under the minimum or the purchase price) for **90 seconds**.
- Afterwards prices return to where they were before the crash.
- Random crashes come every 25–50 minutes; the **Crash** button in admin starts one right away.
- **Profit guard**: when takings are more than 5% below what the same drinks would have cost at normal
  prices, random crashes switch off by themselves. Tick *Random crashes* to turn them back on.
- Fixed prices (e.g. a free keg at €0) ignore crashes.

## Settings (admin → ⚙️ Settings)

| Setting | Default | |
|---|---|---|
| Price round | 120 s | How often the pay price changes |
| Crash depth | 15 % | 100 % = all the way down to the minimum |
| Crash length | 90 s | |
| Profit guard | −5 % | Empty = off |
| Cash on the till | off | |

Per item (admin table): on/off, folder, **Fixed €**, **Min €**, **Max €**, **Cost €**, and the order (drag ⋮⋮ or ▲▼).
Saved in `data/items.json` and `data/settings.json`.

## How the bar sells (admin → ⚙️ Settings)

Tick any combination; the tablet till and the Zettle app can be used side by side.

| Option | What happens | API key needs |
|---|---|---|
| **💳 Tablet till** | Bartenders sell on the BOSS Beurs Kassa app at the live price. Switches at once. | READ:PURCHASE, READ:PRODUCT |
| **📲 Update prices in Zettle** | Prices are pushed into Zettle every round, so the normal Zettle app sells at beurs prices too. The Zettle app needs a **manual refresh** to show them. Only while the market is closed. | + WRITE:PRODUCT |
| **🎲 Demo** | Made-up drinks and fake sales, no Zettle. The program restarts when you switch it. | - |

Sales made in the normal Zettle app are always read from Zettle. Saved in `data/settings.json` (older
setups with `BEURS_MODE` in `.env` are picked up automatically).

With *Update prices in Zettle* the full product library is backed up first (`data/backups`), only beurs items get
new prices, and closing the market puts the originals back and checks them. If the laptop dies mid-borrel,
the next start still knows the true originals.

Items come straight from the Zettle library: every **variant with a fixed price** becomes an item.
Products with "price at checkout" can't be on the beurs (they're listed in admin).

## Alcoholwet ⚖️

Some municipalities restrict alcohol price promotions in bars (e.g. happy-hour bans). The defaults keep
discounts at 25% or less, and admin warns above that. Check the APV of the gemeente and present the
night as a game, not as cheap drinks. The bar keeps checking ID (NIX18) as always.
