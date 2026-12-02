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


if __name__ == "__main__":
    test_zero_price_tab()
    print("OK")
