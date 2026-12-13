# Online links (Cloudflare)

Two optional links, both through one free **Cloudflare Tunnel** on your own domain:

| Link | For | Goes to |
|---|---|---|
| **Public**, e.g. `beurs.example.nl` | the TV and guests' phones (QR code) | `http://127.0.0.1:8001`: only the read-only screens |
| **Private**, e.g. `kassa.example.nl` | admin and the Kassa app, also over eduroam | `http://127.0.0.1:8000`, behind a **Cloudflare Access** login |

Without links everything still works on one Wi-Fi network, as long as devices can reach each other
(eduroam usually blocks that, so use the private link there).

## 1. The tunnel (once)

1. You need a domain whose DNS is on Cloudflare (a free account is fine).
2. dash.cloudflare.com → **Zero Trust → Networks → Tunnels → Create a tunnel** → *Cloudflared* → name it `boss-beurs`.
3. Copy the **token** from the install command it shows (the long text after `service install`). You don't run that command; the beurs runs Cloudflare itself.
4. Paste the token in the **setup page** (Online links).

## 2. The public link

1. In the tunnel: **Published application routes → Add**: `beurs.example.nl` → `http://127.0.0.1:8001`.
2. Setup page → **Public link**: `beurs.example.nl`.

## 3. The private link (admin + Kassa over eduroam)

Do it **in this order**, so the link is never open without a login:

1. **Login method**: Zero Trust → Settings → Authentication → add **One-time PIN**.
2. **Access application**: Zero Trust → Access → Applications → **Add → Self-hosted**:
   - name `BOSS Kassa`, public hostname `kassa.example.nl`, **path empty** (protect everything), session e.g. 7 days;
   - policy **Allow**, include **Emails**: the committee and one bar address for the tablet.
3. Copy the **AUD tag** (application overview) and your **team name** (Settings, `<team>.cloudflareaccess.com`) into the setup page.
4. **Route**: in the `boss-beurs` tunnel add `kassa.example.nl` → `http://127.0.0.1:8000`.
5. Setup page → **Private link**: `kassa.example.nl`. Save.
6. Tablet: ⋮ → *Change laptop address* → `https://kassa.example.nl`, log in with the bar e-mail code, then the Kassa PIN.

The program double-checks the Cloudflare login itself: anything that comes through the tunnel without a
valid login is refused, so forgetting step 2 can't open the Kassa to the internet.

## Checking

- Phone on mobile data → `https://beurs.example.nl/ticker` opens directly.
- `https://kassa.example.nl` → Cloudflare e-mail code first, then the admin PIN.
- Errors: **1033** = the tunnel isn't running (is the program open? is the route on the `boss-beurs` tunnel?);
  *Not logged in via Cloudflare Access* = the Access application doesn't cover that hostname.
- Use `127.0.0.1`, not `localhost`, in the routes (Windows may send `localhost` to IPv6).

## No domain (fallback)

- Leave the tunnel token empty. The public screens then get a random `https://<name>.trycloudflare.com`
  link, new on every start; admin shows it and the TV shows it as a QR code.
- There is no private link without a domain. Put the laptop and the tablet on one network where they can
  reach each other (a phone hotspot or the bar router; not eduroam) and use `http://<laptop IP>:8000` as the
  laptop address in the Kassa app (laptop IP: run `ipconfig`, see *IPv4 Address*).

## Moving to another domain or Cloudflare account

Everything above lives in **one Cloudflare account** (tunnel, routes, Access application). If that account
or the domain is gone, redo sections 1–3 in a new account; nothing in the code is tied to a domain.

1. Add the new domain to Cloudflare (its DNS must be managed by Cloudflare).
2. Create the tunnel (section 1) and the public and private routes on the new hostnames (sections 2 and 3).
3. Create the Access application and login method for the new private hostname (section 3).
4. Setup page: new **tunnel token**, **public link**, **private link**, **AUD tag** and **team name**. Save; the program restarts.
5. Tablet: ⋮ → *Change laptop address* → the new private link.
6. Check with the list below. The QR code on the TV follows the public link by itself.

Keep the tunnel token, AUD tag and team name in the board's password manager together with `.env`.
