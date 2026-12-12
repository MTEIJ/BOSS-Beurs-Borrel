# 🌐 Online links (Cloudflare)

Two optional links, both through one free **Cloudflare Tunnel** on your own domain:

| Link | For | Goes to |
|---|---|---|
| **Public**, e.g. `boss-beurs.mteij.nl` | the TV and guests' phones (QR code) | `http://127.0.0.1:8001`: only the read-only screens |
| **Private**, e.g. `boss-kassa.mteij.nl` | admin and the Kassa app, also over eduroam | `http://127.0.0.1:8000`, behind a **Cloudflare Access** login |

Without links everything still works on one Wi-Fi network, as long as devices can reach each other
(eduroam usually blocks that, so use the private link there).

## 1. The tunnel (once)

1. You need a domain whose DNS is on Cloudflare (a free account is fine).
2. dash.cloudflare.com → **Zero Trust → Networks → Tunnels → Create a tunnel** → *Cloudflared* → name it `boss-beurs`.
3. Copy the **token** from the install command it shows (the long text after `service install`). You don't run that command; the beurs runs Cloudflare itself.
4. Paste the token in the **setup page** (Online links).

## 2. The public link

1. In the tunnel: **Published application routes → Add**: `boss-beurs.mteij.nl` → `http://127.0.0.1:8001`.
2. Setup page → **Public link**: `boss-beurs.mteij.nl`.

## 3. The private link (admin + Kassa over eduroam)

Do it **in this order**, so the link is never open without a login:

1. **Login method**: Zero Trust → Settings → Authentication → add **One-time PIN**.
2. **Access application**: Zero Trust → Access → Applications → **Add → Self-hosted**:
   - name `BOSS Kassa`, public hostname `boss-kassa.mteij.nl`, **path empty** (protect everything), session e.g. 7 days;
   - policy **Allow**, include **Emails**: the committee and one bar address for the tablet.
3. Copy the **AUD tag** (application overview) and your **team name** (Settings, `<team>.cloudflareaccess.com`) into the setup page.
4. **Route**: in the `boss-beurs` tunnel add `boss-kassa.mteij.nl` → `http://127.0.0.1:8000`.
5. Setup page → **Private link**: `boss-kassa.mteij.nl`. Save.
6. Tablet: ⋮ → *Change laptop address* → `https://boss-kassa.mteij.nl`, log in with the bar e-mail code, then the Kassa PIN.

The program double-checks the Cloudflare login itself: anything that comes through the tunnel without a
valid login is refused, so forgetting step 2 can't open the Kassa to the internet.

## Checking

- Phone on mobile data → `https://boss-beurs.mteij.nl/ticker` opens directly.
- `https://boss-kassa.mteij.nl` → Cloudflare e-mail code first, then the admin PIN.
- Errors: **1033** = the tunnel isn't running (is the program open? is the route on the `boss-beurs` tunnel?);
  *Not logged in via Cloudflare Access* = the Access application doesn't cover that hostname.
- Use `127.0.0.1`, not `localhost`, in the routes (Windows may send `localhost` to IPv6).
