"""Interaktywne kafelki Pulpitu: punkty wykresu, lista dnia, zgodność z liczbami na kafelkach."""
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import config, dashboard, db, presets, stockout, tiles, web  # noqa: E402
from app.scraper import Item  # noqa: E402

TODAY = date(2026, 12, 16)
R = SimpleNamespace(path="/", headers={}, cookies={})


def day(n):
    return (TODAY + timedelta(days=n)).isoformat()


@pytest.fixture
def shops(monkeypatch):
    monkeypatch.setattr(config, "now", lambda: datetime(2026, 12, 16, 8, 30, tzinfo=config.TZ))
    db.init()
    for s in db.list_shops():
        db.delete_shop(s["id"])
    for name in ("Ala", "Ola"):
        sid = db.create_shop(name, presets.config_for("https://example.com"))
        for d in range(-40, 1):
            for h in (8, 23):
                if d == 0 and h > 8:
                    break
                t = d * 2 + (h > 8)
                stock = [5000 - 10 * (t + 80) + i for i in range(5)]                  # sprzedaż 20 dziennie
                stock += [max(0, 5 * (-20 - t))]                                      # wyprzedany 10 dni temu
                stock += [1000 + (300 if d >= -3 else 0)]                             # dostawa 3 dni temu
                stock += [10 * -t + 45]                                               # kończy się
                db.save_snapshot(sid, day(d), [Item(key=f"/{name}/{i}", name=f"{name} {i}", url="u", stock=s, price=2.0,
                                                    category="C", code=f"{name}{i}") for i, s in enumerate(stock)],
                                 f"{day(d)} {h:02d}:00")
    return db.list_shops()


def test_chart_matches_tiles(shops):
    dash = dashboard.build(shops)
    for key in ("value", "sold", "delivered"):
        p = {x["key"]: x for x in tiles.points(shops, key, 30)}
        assert p[day(-1)]["value"] == dash["t"][key]
        assert p[day(0)]["value"] == dash["today"][key] and p[day(0)]["partial"]
        assert len(p) == 31 and len(tiles.mini(shops, key)) == tiles.MINI
        assert tiles.mini(shops, key)[-1] == dash["t"][key]
    assert tiles.points(shops, "delivered", 7)[-4]["value"] == 600
    # utracona sprzedaż: suma słupków = kwota z kafelka (30 dni razem z dzisiejszym)
    lost = tiles.points(shops, "lost", 30)
    assert sum(x["value"] for x in lost) == pytest.approx(dash["lost"]["value"]) and dash["lost"]["value"] > 0
    assert tiles.detail(shops, "lost", 30)["facts"][0][1] == tiles.fmt(dash["lost"]["value"], True)
    stock = tiles.points(shops, "stock", 30)
    assert stock[-1]["value"] == sum(db.shop_day_rows(s["id"])[-1]["stock_value"] for s in shops)


def test_lists(shops):
    r = tiles.rows(shops, "delivered", 30, day(-3))
    assert len(r) == 2 and r[0]["val"] == "300 szt." and {x["shop"] for x in r} == {"Ala", "Ola"}
    assert tiles.rows(shops, "delivered", 30, day(-5)) == []
    for key in ("value", "sold", "lost"):
        for sel in (day(-1), day(-4)):
            want = next(p["value"] for p in tiles.points(shops, key, 30) if p["key"] == sel)
            assert sum(x["sort"] for x in tiles.rows(shops, key, 30, sel)) == pytest.approx(want)
    low = tiles.points(shops, "low")
    assert sum(p["value"] for p in low) == dashboard_low(shops) > 0
    k = next(p for p in low if p["value"])
    assert len(tiles.rows(shops, "low", 30, k["key"])) == k["value"]


def dashboard_low(shops):
    from app import stats
    return sum(stats.overview(s, "1")["low_n"] for s in shops)


def test_fragments(shops):
    home = web.index(R, {})
    assert re.findall(r'data-tile="(\w+)"', home) == list(tiles.TILES)
    assert home.count('<svg class="mini"') == 6 and 'id="tile-dialog"' in home
    for key in tiles.TILES:
        for d in ("7", "30", "90", "x"):
            html = web.tile_view(R, {"days": d, "w": "340"}, key)
            assert 'class="chart pick" viewBox="0 0 340' in html and "att-row" in html
            assert ("data-tile-days" in html) == (key not in ("low", "month"))
        assert "<html" not in html
    part = web.tile_view(R, {"list": "1", "sel": day(-1)}, "value")
    assert "tego dnia" in part and "<svg class=\"chart" not in part and "Ala" in part
    for key, q in (("nie", {}), ("value", {"sel": "' OR 1"}), ("value", {"sel": "3"}), ("low", {"sel": day(0)})):
        with pytest.raises(web.NotFound):
            web.tile_view(R, q, key)


def test_without_history(monkeypatch):
    monkeypatch.setattr(config, "now", lambda: datetime(2026, 12, 16, 8, 30, tzinfo=config.TZ))
    db.init()
    for s in db.list_shops():
        db.delete_shop(s["id"])
    web.index(R, {})
    sid = db.create_shop("Nowy", presets.config_for("https://example.com"))
    for step in range(3):
        web.index(R, {})
        for key in tiles.TILES:
            web.tile_view(R, {}, key)
        d = day(step - 2)
        db.save_snapshot(sid, d, [Item(key="/n", name="N", url="u", stock=9 - step, price=1.0, category="C")], f"{d} 08:00")
    assert not stockout.report(db.get_shop(sid))["rows"]
