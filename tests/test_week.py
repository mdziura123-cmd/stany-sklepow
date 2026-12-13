"""Zakładka „Ten tydzień”: zapowiedzi, spóźnione zapowiedzi i prognozy z regularnych dostaw."""
import os
import sys
import tempfile
from datetime import timedelta
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import config, db, presets, web, weekplan  # noqa: E402
from app.scraper import Item  # noqa: E402


def it(i, stock):
    return Item(key=f"/w/{i}", name=f"W{i}", url="u", stock=stock, price=3.0, category="K", code=f"KW{i}")


def test_week_plan():
    db.init()
    sid = db.create_shop("Tydzień", presets.config_for("https://example.com"))
    today = config.today_date()
    start, end = weekplan.week_bounds(0)
    # W0: regularne dostawy co 7 dni; wzrost widać w odczycie dnia d, dzień dostawy = poprzedni odczyt (d-1)
    wed = start + timedelta(days=2)
    last = wed - timedelta(days=7) + timedelta(days=1)
    deliveries = [last - timedelta(days=7 * k) for k in (3, 2, 1, 0)]
    first = deliveries[0] - timedelta(days=2)
    days = [first + timedelta(days=n) for n in range((deliveries[-1] - first).days + 2)]  # codzienne odczyty
    stock = 5
    for d in days:
        if d in deliveries:
            stock += 20
        elif d != first and stock > 3:
            stock -= 1
        # dostawa widoczna w odczycie następnego dnia rano → dzień dostawy = dzień poprzedniego odczytu
        db.save_snapshot(sid, d.isoformat(), [it(0, stock), it(1, 2), it(2, 0)], f"{d.isoformat()} 08:00")
    f = weekplan._forecasts(sid)
    pid0 = db.conn().execute("SELECT id FROM products WHERE shop_id=? AND key='/w/0'", (sid,)).fetchone()[0]
    assert pid0 in f and round(f[pid0]["avg_gap"]) == 7 and f[pid0]["qty"] == 20
    # zapowiedzi: W1 na piątek tego tygodnia, W2 spóźniona (wczoraj)
    pid1, pid2 = [db.conn().execute("SELECT id FROM products WHERE shop_id=? AND key=?", (sid, k)).fetchone()[0]
                  for k in ("/w/1", "/w/2")]
    # piątek tego tygodnia; w sobotę i niedzielę piątek już minął, więc zapowiedź na dziś
    fri = max(start + timedelta(days=4), today)
    yest = today - timedelta(days=1)
    c = db.conn()
    for pid, d, q in ((pid1, fri, 50), (pid2, yest, 10)):
        c.execute("""INSERT INTO announcements(shop_id, product_id, first_ts, last_ts, first_date, date, qty, status, shifts)
                     VALUES (?,?,?,?,?,?,?,'open',0)""", (sid, pid, "x", "x", d.isoformat(), d.isoformat(), q))
    c.commit()
    wk = weekplan.plan(db.get_shop(sid), 0)
    src = {r["name"]: r["source"] for r in wk["rows"]}
    assert src.get("W1") == "announced"
    assert src.get("W2") == "late" and [r for r in wk["rows"] if r["name"] == "W2"][0]["date"] == today
    expected_w0 = wed if wed >= today else None
    if expected_w0:
        assert src.get("W0") == "forecast"
    assert wk["n_announced"] == (1 if fri >= start else 0)
    # W2 nie ma towaru → „zabraknie przed dostawą”
    assert [r for r in wk["rows"] if r["name"] == "W2"][0]["cover"] == "empty"
    # następny tydzień: zapowiedzi z tego tygodnia nie wchodzą
    assert "W1" not in {r["name"] for r in weekplan.plan(db.get_shop(sid), 1)["rows"]}
    R = SimpleNamespace(path=f"/shop/{sid}/week", headers={}, cookies={})
    for w in ("0", "1", "2", "x"):
        html = web.shop_week(R, {"w": w}, str(sid))
        assert "Dzień po dniu" in html
    html = web.shop_week(R, {}, str(sid))
    assert "zapowiedź spóźniona" in html and "KW1" in html
    # producenci na kalendarzu
    c.execute("UPDATE products SET brand='Weicon' WHERE id=?", (pid1,))
    c.execute("UPDATE products SET brand='OEM' WHERE id=?", (pid2,))
    c.commit()
    wk = weekplan.plan(db.get_shop(sid), 0)
    names = {b["name"] for d in wk["by_day"] for b in d["brands"]}
    assert "OEM" in names and ({"Weicon"} <= names or fri < today)
    html = web.shop_week(R, {}, str(sid))
    assert 'data-brand="OEM"' in html and "Producenci w tym tygodniu" in html
    # kafelek dnia otwiera okno z listą towaru (kod i ilość)
    assert 'id="wday-dialog"' in html and 'data-day="' in html
    import re
    tpl = re.search(r'<template id="wday-(\d)"[^>]*>(.*?)</template>', html, re.S)
    assert tpl and "KW" in tpl.group(2) and "szt." in tpl.group(2)


if __name__ == "__main__":
    test_week_plan()
    print("OK")
