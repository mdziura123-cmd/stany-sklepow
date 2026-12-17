"""Interaktywne kafelki: każdy kafelek wskazuje istniejącą sekcję albo stronę."""
import os
import re
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from bs4 import BeautifulSoup  # noqa: E402

from app import db, presets, stats, web  # noqa: E402
from app.scraper import Item  # noqa: E402


def test_every_tile_points_somewhere():
    db.init()
    sid = db.create_shop("Kafelki", presets.config_for("https://example.com"))
    for n, (d, s) in enumerate([("2026-11-20", 10), ("2026-11-21", 6), ("2026-11-22", 30), ("2026-11-23", 25)]):
        db.save_snapshot(sid, d, [Item(key=f"/k/{i}", name=f"K{i}", url="u", stock=s + i, price=5.0, category="C",
                                       code=f"KK{i}") for i in range(8)], f"{d} 08:00")
    pid = db.conn().execute("SELECT id FROM products WHERE shop_id=? LIMIT 1", (sid,)).fetchone()[0]
    R = SimpleNamespace(path="/x", headers={}, cookies={})
    q = {"period": "all"}
    pages = {
        "przegląd": web.shop_view(R, q, str(sid)), "sprzedaż": web.shop_sales(R, q, str(sid)),
        "dostawy": web.shop_deliveries(R, q, str(sid)), "tydzień": web.shop_week(R, {}, str(sid)),
        "w drodze": web.shop_incoming(R, {}, str(sid)), "magazyn": web.shop_stock(R, q, str(sid)),
        "braki": web.shop_stockouts(R, q, str(sid)),
        "oferta": web.shop_offer(R, q, str(sid)), "bez ceny": web.shop_noprice(R, {}, str(sid)),
        "diagnostyka": web.shop_runs(R, {}, str(sid)), "produkt": web.product_view(R, {}, str(sid), str(pid)),
        "konkurencja": web.competition_view(R, {"period": "custom", "from": "2026-11-19", "to": "2026-11-24"}),
    }
    for name, html in pages.items():
        tiles = re.findall(r'<(?:div|a) class="kpi(?: kpi-link)?"', html)
        targets = re.findall(r'data-kpi-target="#([\w-]+)"', html)
        links = re.findall(r'<a class="kpi kpi-link"\s+href="([^"]+)"', html)
        plain = re.findall(r'<div class="kpi">', html)
        assert not plain, f"{name}: kafelek bez akcji"
        for t in targets:
            assert f'id="{t}"' in html, f"{name}: brak sekcji #{t}"
        assert len(tiles) == len(targets) + len(links), name
        # każda ukryta sekcja (widoczna tylko w oknie) musi być osiągalna z kafelka
        soup = BeautifulSoup(html, "lxml")
        for el in soup.select(".kpi-src"):
            ids = {el.get("id")} | {p.get("id") for p in el.parents if p.get("id")}
            assert ids & set(targets), f"{name}: ukryta sekcja #{el.get('id')} bez kafelka"
    assert 'id="kpi-dialog"' in pages["sprzedaż"]


def test_changes_cache_invalidates_on_new_reading():
    db.init()
    sid = db.create_shop("Cache", presets.config_for("https://example.com"))
    mk = lambda s: [Item(key="/c/0", name="C0", url="u", stock=s, price=1.0, category="C")]
    db.save_snapshot(sid, "2026-11-20", mk(10), "2026-11-20 08:00")
    db.save_snapshot(sid, "2026-11-21", mk(7), "2026-11-21 08:00")
    assert len(stats.changes(sid, "2026-11-01", "2026-11-30")) == 1
    assert stats.changes(sid, "2026-11-01", "2026-11-30") is stats.changes(sid, "2026-11-01", "2026-11-30")
    db.save_snapshot(sid, "2026-11-22", mk(3), "2026-11-22 08:00")
    assert len(stats.changes(sid, "2026-11-01", "2026-11-30")) == 2


if __name__ == "__main__":
    test_every_tile_points_somewhere()
    test_changes_cache_invalidates_on_new_reading()
    print("OK")
