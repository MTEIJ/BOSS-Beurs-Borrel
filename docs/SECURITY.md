# BOSS Beurs Borrel – security & privacy check

Checked: December 2026. Scope: the laptop app (`beurs/`), the public screen link, the Kassa app on the tablet
(`android/`), stored files, and the GitHub repository/build.

## Summary

- **No member data is processed.** Sales are recorded per drink (time, item, price, cash/card, Zettle
  payment reference) and are not linked to people. Card details are **not** stored or passed on.
- The weakest point is the **local network**: the admin page and the Kassa talk to the laptop over plain
  HTTP. Run the beurs on its **own network** (see "What the board must do").
- Problems found during the check have been fixed in the code (table below).

## Fixed in this check

| # | Finding | Risk | Fix |
|---|---|---|---|
| 1 | admin and Kassa used one 4-digit PIN; no limit on attempts | Anyone on the Wi-Fi could guess it and e.g. make everything free or crash the market | Separate **Kassa PIN** (can only sell) and **admin PIN** (everything); setup suggests random 6-digit PINs; **lockout** after 5 wrong attempts per device (5 min); constant-time PIN check; wrong attempts are logged |
| 2 | Revenue, margin, profit and hidden items readable on the network without a PIN (`/api/state`) | Financial figures visible to anyone on the Wi-Fi | Only with the admin PIN; everyone else (TV, Kassa, phones) gets the public view |
| 3 | PIN in the URL for CSV downloads | PIN ends up in browser history / logs | PIN only in a request header; download via the page |
| 4 | Automatic API documentation (`/docs`) listed every admin endpoint | Makes attacks easier | Switched off |
| 5 | Item names / categories / messages inserted into the pages without escaping | A crafted name (in Zettle or typed in admin) could run code in the admin page or on the public screen | Everything escaped; symbols limited to letters/digits; control characters stripped |
| 6 | CSV export could contain Excel formulas from item names | Formula runs when the treasurer opens the CSV | Text cells starting with `= + - @` are neutralised |
| 7 | Tablet app passed card payment details (masked card number, card type, …) to the laptop | Unnecessary processing of payment data | Only amount, status and payment reference are passed on; nothing card-related is stored |
| 8 | Payment bridge in the tablet app was available to any page shown in the app | A foreign page could start a payment on the reader | Bridge only works for the configured laptop address; the app refuses to open other sites |
| 9 | Product-photo proxy accepted any host ending in `zettle.com` (e.g. `evilzettle.com`) | Laptop could be made to fetch from other hosts | Only `zettle.com` / `izettle.com` and their subdomains |
| 10 | No browser security headers | Clickjacking / content sniffing | `X-Frame-Options`, `nosniff`, `Referrer-Policy`, `no-store` on the API |
| 11 | The web server took the visitor address from Cloudflare's forwarding header | Requests through the tunnel looked local: the app's own Cloudflare Access check was skipped (Cloudflare Access itself sKassa applied) | Forwarding headers are ignored; tunnel requests are always recognised and must carry a valid Access login |

Tests for these are in `tests/test_security.py`.

## What the board must do

1. **Everything on eduroam: use the private link.** Eduroam is shared with thousands of students and
   usually blocks devices from reaching each other, so the tablet can't talk to the laptop directly.
   Instead, admin and Kassa go through the Cloudflare tunnel on a **private link** (HTTPS), behind a
   **Cloudflare Access** login. Port 8000 is then only open on the laptop itself. Set-up, once, *in this
   order* (see "Private link on eduroam" below).
2. **PINs.** A separate admin PIN, only for the BOSS members running the beurs. Bartenders get the
   **Kassa PIN** only. Change both after a borrel if someone outside BOSS saw them. Lock the tablet
   (⋮ → Lock) and the laptop when unattended.
3. **Zettle API key:** with the Kassa app, use a key with only **READ:PURCHASE + READ:PRODUCT**
   (and leave *Update prices in Zettle* off). Revoke keys with WRITE:PRODUCT on my.zettle.com if they're no longer needed.
   The key lives only in `.env` on the bar laptop.
4. **Cloudflare tunnel token:** it was shared in a chat during setup – **rotate it** (Cloudflare →
   Tunnels → boss-beurs → Rotate token) and paste the new one in the setup page.
5. **GitHub:** the repository can be public: it contains no secrets. The app's signing key lives only in
   the GitHub Secrets `KASSA_KEYSTORE_B64` / `KASSA_KEYSTORE_PASSWORD` (and in the board's password manager);
   the tablet app only accepts updates signed with it. The GitHub token for the Zettle SDK has only
   `read:packages` and an expiry date. Only BOSS members get write access to the repository.
6. **Bar laptop:** Windows account with a password, screen lock, disk encryption (BitLocker) if available.
7. **Reconcile** card payments: after the borrel, compare the "card" total in the CSV export with the
   Zettle report for that evening.

## Private link on eduroam

Step by step in [online-links.md](online-links.md). The app checks the Cloudflare Access login itself too:
anything that arrives through the tunnel without a valid Access token is refused, also when Access is
forgotten or misconfigured.

## Where secrets live

| What | Where |
|---|---|
| Zettle API key, Cloudflare tunnel token, admin + Kassa PIN | `.env` next to the program (git-ignored, written by the setup page) |
| Item layout, settings, exports, backups | `data/` next to the program (git-ignored) |
| Tablet app signing key | GitHub Secrets + the board's password manager |

The setup page only works on the laptop itself (never through the tunnel) and needs the admin PIN once one is set.

## Privacy (AVG/GDPR)

| Data | Where | Personal data? |
|---|---|---|
| Sales (time, item, price, cash/card, payment reference) | Memory + CSV in `data/exports/` on the laptop | No – not linked to a person |
| Card payments | Zettle/PayPal (your existing payment provider) | Yes, but processed by Zettle as before; the beurs system stores no card data |
| Product library backup (`data/backups/`) | Laptop | No |
| Public screen (`/ticker`) | Via Cloudflare | Shows no personal data; Cloudflare sees visitors' IP addresses as part of its service |
| Admin/Kassa PIN attempts | Laptop log (console) | IP address of the device, not stored to file |
| Cloudflare Access login | Cloudflare | E-mail address of BOSS members / bar account (login log at Cloudflare) |

No new processing of member data, so no change to the association's processing register is needed for the
beurs itself. If you use the public link, mention Cloudflare (hosting of the public screen) where your
privacy statement lists service providers. Keep the CSV exports like other bar administration.

## Remaining risks (accepted / for later)

- Without the private link (LAN mode), the PINs travel as plain HTTP on the local network; only use LAN
  mode on a network of your own. With the private link everything is HTTPS.
- If the internet or Cloudflare is down during a borrel, the Kassa can't reach the laptop (card payments
  wouldn't work then either).
- Cash is off by default (admin → settings), so the Kassa can't book cash sales. If you switch it on,
  someone with the Kassa PIN could book fake cash sales; that only affects the statistics, not money.
  Card payments always go through Zettle and can be reconciled.
- `BOSS-Beurs.exe` isn't code-signed (Windows shows a SmartScreen warning the first time). It and its
  self-updates come only from this repository's GitHub releases over HTTPS. `cloudflared` is downloaded
  from Cloudflare's GitHub releases. Only BOSS members should have write access to the repository.
- The beurs does not check age: the bar keeps checking ID (NIX18) as usual. Crashes encourage buying
  quickly – keep them short and in line with the association's alcohol policy (see [how-it-works.md](how-it-works.md)).
