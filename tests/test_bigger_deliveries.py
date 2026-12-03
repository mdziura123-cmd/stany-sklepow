"""Zwiększone dostawy: wykryte i zapowiedziane, w procentach wobec typowej dostawy produktu."""
import os
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import config, db, presets, stats, web  # noqa: E402
from app.scraper import Item  # noqa: E402


def it(i, stock):
    return Item(key=f"/d/{i}", name=f"D{i}", url="u", stock=stock, price=2.0, category="K", code=f"KD{i}")


def test_bigger_deliveries():
    db.init()
    sid = db.create_shop("Dostawy", presets.config_for("https://example.com"))
    today = config.now().date()
    from datetime import timedelta
    days = [(today - timedelta(days=n)).isoformat() for n in (5, 4, 3, 2, 1)]
    # D0: dostawy +10, +10, potem +30 (→ +200%); D1: +10, +10, +12 (+20%, poniżej progu); D2: pierwsza dostawa
    seq = [(0, 0, 0), (10, 10, 0), (5, 5, 0), (15, 15, 0), (45, 27, 40)]
    for d, st in zip(days, seq):
        db.save_snapshot(sid, d, [it(i, s) for i, s in enumerate(st)], f"{d} 08:00")
    shop = db.get_shop(sid)
    b = stats.bigger_deliveries(shop, days[0], days[-1])
    assert [(x["name"], round(x["pct"]), x["typical"], x["n_prev"], x["record"]) for x in b["arrived"]] == \
        [("D0", 200, 10, 2, True)]
    # zapowiedź: D1 zapowiada 25 szt. (zwykle 10,5 → ok. +138%), D0 zapowiada 12 (poniżej progu)
    nxt = (today + timedelta(days=3)).isoformat()
    c = db.conn()
    c.execute("UPDATE products SET inc_next_date=?, inc_next_qty=25 WHERE shop_id=? AND key='/d/1'", (nxt, sid))
    c.execute("UPDATE products SET inc_next_date=?, inc_next_qty=12 WHERE shop_id=? AND key='/d/0'", (nxt, sid))
    c.execute("UPDATE products SET inc_next_date=?, inc_next_qty=50 WHERE shop_id=? AND key='/d/2'", (nxt, sid))
    c.commit()
    b = stats.bigger_deliveries(shop, days[0], days[-1])
    assert [(x["name"], round(x["pct"])) for x in b["announced"]] == [("D1", round(100 * (25 / 10 - 1)))]
    html = web.shop_deliveries(SimpleNamespace(path="/x", headers={}, cookies={}), {"period": "all"}, str(sid))
    assert "Zwiększone dostawy" in html and "+200%" in html and "KD1" in html


if __name__ == "__main__":
    test_bigger_deliveries()
    print("OK")
