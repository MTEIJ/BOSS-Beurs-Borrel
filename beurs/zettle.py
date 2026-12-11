"""Small async client for the Zettle APIs we use.

Docs: https://github.com/iZettle/api-documentation
  * OAuth assertion grant (API key from my.zettle.com) -> access token (2 h)
  * Purchase API  GET  /purchases/v2                       scope READ:PURCHASE
  * Product API   GET  /organizations/self/products/v2     scope READ:PRODUCT
                  PUT  /organizations/self/products/v2/{uuid}  scope WRITE:PRODUCT
    The PUT is a JSON merge patch: only the fields we send change. Arrays are
    replaced whole, so we always send the complete `variants` list as Zettle
    gave it to us, with only the price changed.
"""
from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass

import httpx

OAUTH_URL = "https://oauth.zettle.com"
PURCHASE_URL = "https://purchase.izettle.com"
PRODUCTS_URL = "https://products.izettle.com"


class ZettleError(RuntimeError):
    pass


def client_id_from_key(api_key: str) -> str | None:
    """The API key is a JWT; the client id is usually inside its payload."""
    try:
        payload = api_key.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return None
    for key in ("client_id", "clientId", "cid"):
        if isinstance(data.get(key), str):
            return data[key]
    aud = data.get("aud")
    if isinstance(aud, str):
        return aud
    if isinstance(aud, list) and aud and isinstance(aud[0], str):
        return aud[0]
    return None


@dataclass
class Purchase:
    uuid: str
    timestamp: str
    lines: list[dict]  # raw product lines


class ZettleClient:
    def __init__(self, api_key: str, client_id: str = "", *, http: httpx.AsyncClient | None = None,
                 oauth_url: str = OAUTH_URL, purchase_url: str = PURCHASE_URL, products_url: str = PRODUCTS_URL):
        self.api_key = api_key.strip()
        self.client_id = client_id or client_id_from_key(self.api_key) or ""
        if not self.client_id:
            raise ZettleError("Could not find the client ID in the API key. Fill in zettle.client_id in config.yaml.")
        self.http = http or httpx.AsyncClient(timeout=15)
        self.oauth_url = oauth_url.rstrip("/")
        self.purchase_url = purchase_url.rstrip("/")
        self.products_url = products_url.rstrip("/")
        self._token: str | None = None
        self._token_expires = 0.0
        self._last_purchase_hash: str | None = None
        self._seen: set[str] = set()

    async def close(self):
        await self.http.aclose()

    # ------------------------------------------------------------------ auth
    async def _auth_headers(self) -> dict:
        if not self._token or time.time() > self._token_expires - 120:
            r = await self.http.post(
                f"{self.oauth_url}/token",
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "client_id": self.client_id,
                    "assertion": self.api_key,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if r.status_code != 200:
                raise ZettleError(f"Zettle login failed ({r.status_code}): {r.text[:200]}")
            data = r.json()
            self._token = data["access_token"]
            self._token_expires = time.time() + float(data.get("expires_in", 7200))
        return {"Authorization": f"Bearer {self._token}"}

    async def _request(self, method: str, url: str, **kw) -> httpx.Response:
        headers = await self._auth_headers()
        headers.update(kw.pop("headers", {}))
        r = await self.http.request(method, url, headers=headers, **kw)
        if r.status_code == 401:  # token expired early - retry once
            self._token = None
            headers.update(await self._auth_headers())
            r = await self.http.request(method, url, headers=headers, **kw)
        return r

    # ------------------------------------------------------------------ purchases
    async def new_purchases(self, since_iso: str) -> list[Purchase]:
        """Purchases we have not returned before, made after `since_iso` (UTC)."""
        out: list[Purchase] = []
        for _ in range(20):  # at most 20 pages per poll
            params = {"limit": 100, "startDate": since_iso}
            if self._last_purchase_hash:
                params["lastPurchaseHash"] = self._last_purchase_hash
            r = await self._request("GET", f"{self.purchase_url}/purchases/v2", params=params)
            if r.status_code != 200:
                raise ZettleError(f"Reading sales failed ({r.status_code}): {r.text[:200]}")
            data = r.json()
            purchases = data.get("purchases") or []
            if not purchases:
                break
            for p in purchases:
                pid = p.get("purchaseUUID1") or p.get("purchaseUUID") or p.get("globalPurchaseNumber")
                pid = str(pid) if pid is not None else json.dumps(p, sort_keys=True)[:200]
                if pid in self._seen:
                    continue
                self._seen.add(pid)
                out.append(Purchase(uuid=pid, timestamp=p.get("timestamp", ""), lines=p.get("products") or []))
            if data.get("lastPurchaseHash"):
                self._last_purchase_hash = data["lastPurchaseHash"]
            if len(purchases) < 100:
                break
        return out

    # ------------------------------------------------------------------ products
    async def list_products(self) -> list[dict]:
        r = await self._request("GET", f"{self.products_url}/organizations/self/products/v2")
        if r.status_code != 200:
            raise ZettleError(f"Reading products failed ({r.status_code}): {r.text[:200]}")
        data = r.json()
        if isinstance(data, dict):  # be tolerant of a wrapped list
            data = data.get("products") or data.get("items") or []
        return data

    async def get_product(self, product_uuid: str) -> dict:
        for p in await self.list_products():
            if p.get("uuid") == product_uuid:
                return p
        raise ZettleError(f"Product {product_uuid} not found in Zettle")

    async def set_variant_prices(self, product: dict, changes: dict, currency: str) -> None:
        """changes: variant uuid -> cents, or None to remove the price ("price at checkout").

        Zettle requires If-Match with the product's etag (optimistic locking). If the
        product changed in between (412), we re-read it once and try again.
        """
        for attempt in range(2):
            variants = json.loads(json.dumps(product.get("variants") or []))  # deep copy
            missing = set(changes) - {v.get("uuid") for v in variants}
            if missing:
                raise ZettleError(f"Variant(s) not found on product {product.get('name')!r}")
            for v in variants:
                if v.get("uuid") in changes:
                    cents = changes[v["uuid"]]
                    v["price"] = None if cents is None else {"amount": int(cents), "currencyId": currency}
            headers = {"Content-Type": "application/json"}
            etag = product.get("etag")
            if etag:
                headers["If-Match"] = etag if etag.startswith(('"', "W/")) else f'"{etag}"'
            r = await self._request(
                "PUT",
                f"{self.products_url}/organizations/self/products/v2/{product['uuid']}",
                json={"variants": variants},
                headers=headers,
            )
            if r.status_code in (200, 204):
                return
            if r.status_code in (409, 412) and attempt == 0:   # someone changed it: refresh etag, retry
                product = await self.get_product(product["uuid"])
                continue
            raise ZettleError(f"Updating {product.get('name')!r} failed ({r.status_code}): {r.text[:200]}")
