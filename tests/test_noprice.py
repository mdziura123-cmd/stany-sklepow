"""Zakładka „Bez ceny”: produkty na stanie z ceną 0 albo bez ceny."""
import os
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import db, presets, stats, web  # noqa: E402
from app.scraper import Item  # noqa: E402


def it(i, stock, price):
    return Item(key=f"/z/{i}", name=f"Z{i}", url=f"https://x/z/{i}", stock=stock, price=price, category="K",
                code=f"C{i}")


def test_zero_price_tab():
    db.init()
    sid = db.create_shop("Ceny", presets.config_for("https://example.com"))
    db.save_snapshot(sid, "2026-11-30", [it(0, 5, 10.0), it(1, 3, 20.0), it(2, 0, 0.0), it(3, 4, None),
                                         it(4, 2, 7.0)], "2026-11-30 08:00")
    # Z0: cena spada do 0 przy stanie 5; Z1: cena 0, ale stan 0 → nie; Z2: stan 0 → nie;
    # Z3: nigdy nie miał ceny; Z4: ma cenę → nie
    db.save_snapshot(sid, "2026-12-01", [it(0, 5, 0.0), it(1, 0, 0.0), it(2, 0, 0.0), it(3, 4, None),
                                         it(4, 2, 7.0)], "2026-12-01 08:00")
    z = stats.zero_price_rows(db.get_shop(sid))
    by = {r["name"]: r for r in z["rows"]}
    assert set(by) == {"Z0", "Z3"}
    assert by["Z0"]["kind"] == "zero" and by["Z0"]["last_price"] == 10.0 and by["Z0"]["est_value"] == 50.0
    assert by["Z0"]["since"] == "2026-12-01 08:00"
    assert by["Z3"]["kind"] == "brak" and by["Z3"]["last_price"] is None and by["Z3"]["since"] == "2026-11-30 08:00"
    assert (z["n"], z["n_zero"], z["n_missing"], z["units"]) == (2, 1, 1, 9)
    assert stats.zero_price_count(sid) == 2
    R = SimpleNamespace(path=f"/shop/{sid}/noprice", headers={}, cookies={})
    html = web.shop_noprice(R, {}, str(sid))
    assert "Na stanie, a cena zerowa lub brak ceny" in html and "C0" in html and "C4" not in html
    assert '<span class="badge">2</span>' in html          # licznik przy zakładce
    assert '<span class="badge">2</span>' in web.shop_view(R, {}, str(sid))


class FakeFetcher:
    """Strony produktów: Z0 ma na stronie cenę 21,04 zł, Z3 nadal bez ceny."""
    def __init__(self, cfg, stop=None):
        self.requests = 0

    def get(self, url):
        self.requests += 1
        if url.endswith("/z/0"):
            return "<h1>Z0</h1><p>Od PLN 21.04</p><p>Na stanie: 5 szt.</p>"
        return "<h1>Z3</h1><p>Na stanie: 4 szt.</p>"


def test_daily_page_price_check(monkeypatch):
    from app import noprice, scraper
    db.init()
    cfg = presets.config_for("https://ringsen.com/pl/store")
    sid = db.create_shop("Strony", cfg)
    mk = lambda i, s, p: Item(key=f"/z/{i}", name=f"Z{i}", url=f"https://ringsen.com/z/{i}", stock=s, price=p,
                              category="K", code=f"C{i}")
    db.save_snapshot(sid, "2026-12-01", [mk(0, 5, 0.0), mk(3, 4, None)], "2026-12-01 08:00")
    assert stats.zero_price_count(sid) == 2
    monkeypatch.setattr(scraper, "Fetcher", FakeFetcher)
    res = noprice.check_shop(db.get_shop(sid), presets.merged(cfg))
    assert (res["checked"], res["priced"], res["confirmed_zero"]) == (2, 1, 1)
    z = stats.zero_price_rows(db.get_shop(sid))
    assert [r["name"] for r in z["rows"]] == ["Z3"] and z["rows"][0]["page_price_ts"]
    # kolejny odczyt listy znów pokazuje 0 – potwierdzona cena zostaje, bez fałszywej zmiany ceny
    db.save_snapshot(sid, "2026-12-01", [mk(0, 5, 0.0), mk(3, 4, None)], "2026-12-01 17:00")
    assert stats.zero_price_count(sid) == 1
    cur = db.conn().execute("SELECT cur_price FROM products WHERE shop_id=? AND key='/z/0'", (sid,)).fetchone()[0]
    assert cur == 21.04
    assert db.conn().execute("SELECT COUNT(*) FROM changes WHERE shop_id=? AND price=0", (sid,)).fetchone()[0] == 0
    # Z0: lista pokazała 0 → zaznaczony do porannego sprawdzenia; strona nadal ma cenę → zostaje 21,04
    assert [r["id"] for r in noprice.pick(sid, 10)][0] is not None
    # sklep naprawdę zmienia cenę na 0 (strona produktu też bez ceny) → produkt wraca do zakładki
    FakeFetcher.get = lambda self, url: "<h1>Z</h1><p>Na stanie: 5 szt.</p>"
    noprice.check_shop(db.get_shop(sid), presets.merged(cfg))
    assert {r["name"] for r in stats.zero_price_rows(db.get_shop(sid))["rows"]} == {"Z0", "Z3"}
    # potem lista znów pokazuje 0 – tym razem już bez pomijania (potwierdzone zero)
    db.save_snapshot(sid, "2026-12-01", [mk(0, 5, 0.0), mk(3, 4, None)], "2026-12-01 23:00")
    assert stats.zero_price_count(sid) == 2
    # zmiana ceny na liście na inną dodatnią nadal jest zapisywana
    db.save_snapshot(sid, "2026-12-02", [mk(0, 5, 25.0), mk(3, 4, None)], "2026-12-02 08:00")
    assert db.conn().execute("SELECT cur_price FROM products WHERE shop_id=? AND key='/z/0'", (sid,)).fetchone()[0] == 25.0


if __name__ == "__main__":
    test_zero_price_tab()
    print("OK")
