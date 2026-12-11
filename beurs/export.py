"""CSV exports for the treasurer (Dutch Excel friendly: ; separator, decimal comma)."""
from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path

from .market import Market


def _t(text) -> str:
    """Text cell: stop Excel from running it as a formula (CSV injection)."""
    text = str(text or "")
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _n(x: float) -> str:
    return f"{x:.2f}".replace(".", ",")


def _csv(rows: list[list]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerows(rows)
    return "\ufeff" + buf.getvalue()   # BOM so Excel opens it as UTF-8


def sales_csv(m: Market) -> str:
    rows = [["Time", "Symbol", "Item", "Qty", "Price paid", "Original price", "Difference",
             "Cost", "Profit", "During crash", "Source", "Payment reference"]]
    for s in m.sales:
        qty = s["qty"]
        rows.append([
            datetime.fromtimestamp(s["t"]).strftime("%Y-%m-%d %H:%M:%S"), _t(s["symbol"]), _t(s["name"]), f"{qty:g}",
            _n(s["price"]), _n(s["original"]), _n(qty * (s["price"] - s["original"])),
            _n(qty * s["cost"]), _n(qty * (s["price"] - s["cost"])), "yes" if s["crash"] else "no", _t(s["source"]), _t(s.get("ref", "")),
        ])
    return _csv(rows)


def summary_csv(m: Market) -> str:
    rows = [["Symbol", "Item", "Sold", "Takings", "At original prices", "Difference", "Difference %",
             "Cost", "Profit", "Given away in crashes", "Original price", "Low", "High"]]
    for s in m.drinks.values():
        if not s.sold:
            continue
        diff = s.revenue - s.normal_revenue
        rows.append([_t(s.symbol), _t(s.cfg.name), f"{s.sold:g}", _n(s.revenue), _n(s.normal_revenue), _n(diff),
                     _n(diff / s.normal_revenue * 100) if s.normal_revenue else "0,00",
                     _n(s.cost_total), _n(s.revenue - s.cost_total), _n(s.crash_discount),
                     _n(s.cfg.base), _n(s.low), _n(s.high)])
    p = m.pnl()
    rows += [[], ["TOTAL", "", f"{sum(s.sold for s in m.drinks.values()):g}", _n(p["revenue"]), _n(p["normal_revenue"]),
                  _n(p["effect"]), _n(p["effect_pct"]), _n(p["cost"]), _n(p["profit"]), _n(p["crash_discount"])]]
    return _csv(rows)


def save_exports(m: Market, folder: Path) -> list[Path]:
    if not m.sales:
        return []
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out = []
    for name, text in (("sales", sales_csv(m)), ("summary", summary_csv(m))):
        p = folder / f"beurs-{stamp}-{name}.csv"
        p.write_text(text, encoding="utf-8", newline="")
        out.append(p)
    return out
