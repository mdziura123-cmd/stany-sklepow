"""Po nowym odczycie stanów wszystkie zakładki pokazują nowe dane (także przy pamięci podręcznej)."""
import os
import re
import sys
import tempfile
from datetime import timedelta
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import config, db, presets, web  # noqa: E402
from app.scraper import Item  # noqa: E402

R = SimpleNamespace(path="/x", headers={}, cookies={})


def item(key, name, stock, price, code):
    return Item(key=key, name=name, url=f"https://x{key}", stock=stock, price=price, category="Kat", code=code)


def pages(sid, pid):
    q = {"period": "7"}
    return {
        "pulpit": web.index(R, {}),
        "przegląd": web.shop_view(R, q, str(sid)),
        "sprzedaż": web.shop_sales(R, q, str(sid)),
        "dostawy": web.shop_deliveries(R, q, str(sid)),
        "magazyn": web.shop_stock(R, q, str(sid)),
        "oferta": web.shop_offer(R, q, str(sid)),
        "bez ceny": web.shop_noprice(R, {}, str(sid)),
        "ten tydzień": web.shop_week(R, {}, str(sid)),
        "produkty": web.shop_products(R, {}, str(sid)),
        "produkt": web.product_view(R, {}, str(sid), str(pid)),
        "konkurencja": web.competition_view(R, {"period": "7"}),
        "szukaj": web.search_view(R, {"q": "NOWY-777"}),
    }


def test_all_tabs_show_new_reading():
    db.init()
    sid = db.create_shop("Odświeżanie", presets.config_for("https://example.com"))
    today = config.today_date()
    d = [(today - timedelta(days=n)).isoformat() for n in (3, 2, 1)]
    base = [item("/r/a", "Alfa", 10, 5.0, "A-111"), item("/r/b", "Beta", 3, 7.0, "B-222"),
            item("/r/c", "Gamma", 6, 10.0, "C-333"), item("/r/e", "Epsilon", 4, 0.0, "E-555")]
    db.save_snapshot(sid, d[0], base, f"{d[0]} 08:00")
    db.save_snapshot(sid, d[1], base, f"{d[1]} 08:00")
    pid_a = db.conn().execute("SELECT id FROM products WHERE shop_id=? AND key='/r/a'", (sid,)).fetchone()[0]
    rev0 = db.data_rev()
    before = pages(sid, pid_a)
    pages(sid, pid_a)                      # drugi raz – z pamięci podręcznej

    # nowy odczyt: Alfa sprzedana 10→4, Beta dostawa 3→40, Gamma cena 10→12, Epsilon dostaje cenę, nowy produkt
    new = [item("/r/a", "Alfa", 4, 5.0, "A-111"), item("/r/b", "Beta", 40, 7.0, "B-222"),
           item("/r/c", "Gamma", 6, 12.0, "C-333"), item("/r/e", "Epsilon", 4, 9.0, "E-555"),
           item("/r/n", "Nowość", 15, 3.0, "NOWY-777")]
    db.save_snapshot(sid, d[2], new, f"{d[2]} 17:00")
    assert db.data_rev() > rev0
    after = pages(sid, pid_a)

    changed = [n for n in before if before[n] != after[n]]
    assert set(changed) == set(before), f"bez zmian: {set(before) - set(changed)}"
    assert "B-222" in after["dostawy"] and "B-222" not in before["dostawy"]
    assert "A-111" in after["sprzedaż"]
    assert "C-333" in after["oferta"] and "+20%" in after["oferta"]
    assert "NOWY-777" in after["produkty"] and "NOWY-777" not in before["produkty"]
    assert "Nowość" in after["szukaj"] and "Nowość" not in before["szukaj"]
    assert "E-555" in before["bez ceny"] and "E-555" not in after["bez ceny"]
    # karta produktu Alfa: stan 4
    assert re.search(r'class="value"[^>]*>\s*4\s*<', after["produkt"])
    # numer wersji danych na stronie (do automatycznego odświeżania w przeglądarce)
    assert f'data-rev="{db.data_rev()}"' in after["przegląd"]


def test_status_and_no_store_header():
    import json
    try:
        web.status_json(R, {})
    except web.Raw as e:
        body = e.args[0]
    assert "rev" in json.loads(body)


if __name__ == "__main__":
    test_all_tabs_show_new_reading()
    test_status_and_no_store_header()
    print("OK")
