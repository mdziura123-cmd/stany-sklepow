"""Raz dziennie: sprawdzenie ceny na stronie produktu dla produktów, które na liście mają cenę 0 albo brak ceny.

Na liście produktów sklepu cena bywa 0,00 (np. produkty z wariantami), choć na stronie produktu jest
prawdziwa cena. Taka cena jest zapisywana jako potwierdzona (page_price) – produkt znika z zakładki
„Bez ceny”, a późniejsze zero z listy nie nadpisuje już ceny.
"""
from __future__ import annotations

import logging

from . import config, db, presets, scraper, stats

log = logging.getLogger(__name__)
DEFAULT_PAGES = 300


LIST_ZERO = """(p.shop_id=? AND p.gone_ts IS NULL AND p.cur_ts IS NOT NULL AND p.list_zero_ts IS NOT NULL
    AND (p.cur_stock > 0 OR (p.cur_stock IS NULL AND p.cur_avail = 1)))"""


def pick(shop_id: int, limit: int) -> list:
    """Do sprawdzenia: produkty z zakładki „Bez ceny” oraz te, przy których lista znów pokazała 0
    mimo potwierdzonej ceny (cena mogła naprawdę spaść do zera)."""
    return db.conn().execute(f"""
        SELECT p.id, p.url, p.name FROM products p LEFT JOIN watch w ON w.product_id = p.id
        WHERE ({stats.ZERO_PRICE_WHERE}) OR {LIST_ZERO}
        ORDER BY (w.product_id IS NULL), (p.page_price_ts IS NOT NULL), p.page_price_ts, COALESCE(p.cur_stock, 0) DESC
        LIMIT ?""", (shop_id, shop_id, limit)).fetchall()


def check_shop(shop: dict, cfg: dict, stop=None, limit: int | None = None, progress=None) -> dict:
    limit = int(limit or cfg.get("noprice_pages") or DEFAULT_PAGES)
    rows = pick(shop["id"], limit)
    res = {"checked": 0, "priced": 0, "confirmed_zero": 0, "errors": 0, "requests": 0, "total": len(rows)}
    if not rows:
        return res
    rules = scraper.Rules.from_config(presets.merged(cfg))
    fetcher = scraper.Fetcher(cfg, stop)
    c = db.conn()
    for i, r in enumerate(rows):
        if progress:
            progress(i, len(rows))
        html = fetcher.get(r["url"])
        res["requests"] = fetcher.requests
        ts = f"{config.now():%Y-%m-%d %H:%M}"
        if not html:
            res["errors"] += 1
            continue
        it = scraper.parse_product_page(html, r["url"], rules)
        price = it.price if it else None
        res["checked"] += 1
        with c:
            if price and price > 0:
                c.execute("UPDATE products SET page_price=?, page_price_ts=?, cur_price=?, list_zero_ts=NULL WHERE id=?",
                          (price, ts, price, r["id"]))
                res["priced"] += 1
            else:
                # strona produktu też bez ceny → cena naprawdę 0: produkt trafia do zakładki „Bez ceny”
                c.execute("""UPDATE products SET page_price=0, page_price_ts=?, list_zero_ts=NULL,
                             cur_price=CASE WHEN cur_price IS NULL THEN NULL ELSE 0 END WHERE id=?""", (ts, r["id"]))
                res["confirmed_zero"] += 1
    db.bump_rev()
    return res
