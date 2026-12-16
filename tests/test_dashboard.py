"""Pulpit: wczoraj a dziś, porównania, pełny licznik „Kończy się”, „Wymaga uwagi”, dostawy na 7 dni."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import config, dashboard, db, presets, stats, web  # noqa: E402
from app.scraper import Item  # noqa: E402

TODAY = date(2026, 12, 16)  # środa
R = SimpleNamespace(path="/", headers={}, cookies={})


def day(n):
    return (TODAY + timedelta(days=n)).isoformat()


def setup(monkeypatch):
    monkeypatch.setattr(config, "now", lambda: datetime(2026, 12, 16, 8, 30, tzinfo=config.TZ))
    db.init()
    for s in db.list_shops():
        db.delete_shop(s["id"])


def fill(name, per_day, start=-30, n=10, stock=10000, skip=(), today=True):
    """per_day(d) = sprzedaż na produkt: 1/4 rano, 1/4 po południu, 1/2 wieczorem."""
    sid = db.create_shop(name, presets.config_for("https://example.com"))
    left = stock
    for d in range(start, 1):
        for h, part in ((8, .25), (17, .25), (23, .5)):
            if d == 0 and (h > 8 or not today):
                break
            left -= per_day(d) * part
            if (d, h) in skip:
                continue
            db.save_snapshot(sid, day(d), [Item(key=f"/{name}/{i}", name=f"{name} {i}", url="u", stock=left, price=2.0,
                                               category="C", code=f"{name}{i}") for i in range(n)],
                             f"{day(d)} {h:02d}:00")
    return sid


def test_yesterday_is_full_day_and_today_is_separate(monkeypatch):
    setup(monkeypatch)
    # wczoraj 40/produkt, tydzień temu 20, wcześniejsze wtorki 40 → średnia (20+40+40+40)/4 = 35
    fill("A", lambda d: {-1: 40, -8: 20}.get(d, 40))
    b = dashboard.build(db.list_shops())
    assert b["day"] == day(-1) and b["is_yesterday"] and b["weekday"] == "wtorek"
    assert b["t"] == {"sold": 400, "value": 800, "delivered": 0}
    assert b["today"]["sold"] == 100 and b["today_until"] == "08:00"
    assert b["vs_week"]["sold"] == 100
    assert b["avg_n"] == 4 and round(b["vs_avg"]["sold"], 1) == 14.3
    html = web.index(R, {})
    assert "+100%" in html and "niż średnia z 4 wtorków" in html and "dziś do 08:00" in html


def test_no_comparison_without_reliable_days(monkeypatch):
    setup(monkeypatch)
    fill("B", lambda d: 40, skip={(-1, 23)})
    b = dashboard.build(db.list_shops())
    assert b["vs_week"]["sold"] is None and "ostatni odczyt o 17:00" in b["notes"][0][1]
    setup(monkeypatch)
    fill("C", lambda d: 40, skip={(-2, h) for h in (8, 17, 23)})
    b = dashboard.build(db.list_shops())
    assert b["vs_week"]["sold"] is None and "przerwa w odczytach" in b["notes"][0][1]
    # przerwa tydzień temu: brak porównania z tym dniem, średnia z pozostałych
    setup(monkeypatch)
    fill("D", lambda d: 40, skip={(-9, h) for h in (8, 17, 23)})
    b = dashboard.build(db.list_shops())
    assert b["vs_week"]["sold"] is None and b["avg_n"] == 3 and b["vs_avg"]["sold"] == 0 and not b["notes"]


def test_new_shop_does_not_distort_comparison(monkeypatch):
    setup(monkeypatch)
    fill("Stary", lambda d: 40)
    fill("Nowy", lambda d: 400, start=-3)
    b = dashboard.build(db.list_shops())
    assert b["t"]["sold"] == 4400 and b["vs_week"]["sold"] == 0


def test_empty_and_fresh_shops_render(monkeypatch):
    setup(monkeypatch)
    assert "Nie masz jeszcze" in web.index(R, {})
    fill("Pierwszy", lambda d: 40, start=0)
    assert "Analiza pojawi się" in web.index(R, {})
    setup(monkeypatch)
    fill("Drugi", lambda d: 40, start=-1)
    b = dashboard.build(db.list_shops())
    assert b["t"] is None and b["today"]["sold"] == 100
    assert "dziś do 08:00" in web.index(R, {})


def test_low_counter_is_not_capped(monkeypatch):
    setup(monkeypatch)
    sid = fill("E", lambda d: 10, n=25, stock=400)
    ov = stats.overview(db.get_shop(sid), "1")
    assert ov["low_n"] == 25 and len(ov["low"]) == 6
    assert "25 kończy się" in web.index(R, {})


def test_attention_and_week(monkeypatch):
    setup(monkeypatch)
    sid = fill("F", lambda d: 10, n=7, stock=400)      # zostaje ok. 100 szt. = 10 dni
    ids = [r["id"] for r in db.conn().execute("SELECT id FROM products WHERE shop_id=? ORDER BY id", (sid,))]
    c = db.conn()
    with c:
        for pid, first, d, qty in ((ids[0], day(20), day(20), 500), (ids[1], day(1), day(3), 50),
                                   (ids[2], day(6), day(6), 70), (ids[3], day(7), day(7), 90),
                                   (ids[4], day(-2), day(-2), 10)):
            c.execute("""INSERT INTO announcements (shop_id, product_id, first_ts, last_ts, first_date, date, qty, shifts, status)
                         VALUES (?,?,?,?,?,?,?,?,'open')""",
                      (sid, pid, f"{day(-9)} 08:30", f"{day(0)} 08:30", first, d, qty, int(first != d)))
    db.set_watch(sid, ids[5], True, 10000)
    b = dashboard.build(db.list_shops())
    g = {x["key"]: x for x in b["groups"]}
    assert [r["id"] for r in g["short"]["rows"]] == [ids[0]] and "przed dostawą" in g["short"]["rows"][0]["text"]
    assert [r["id"] for r in g["shifted"]["rows"]] == [ids[1]]
    assert [r["id"] for r in g["watch"]["rows"]] == [ids[5]]
    assert [d["products"] for d in b["week"]] == [0, 0, 0, 1, 0, 0, 1]   # 7. dzień to już kolejny tydzień
    assert b["week_qty"] == 120 and b["week_value"] == 240 and b["late"] == 1
    html = web.index(R, {})
    assert "Wymaga uwagi" in html and "Dostawy na 7 dni" in html and "Po terminie" in html
