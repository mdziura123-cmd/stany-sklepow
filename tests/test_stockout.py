"""Braki: okresy bez towaru i szacunek utraconej sprzedaży."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import config, db, presets, stockout, web  # noqa: E402
from app.scraper import Item  # noqa: E402

TODAY = date(2026, 12, 16)
R = SimpleNamespace(path="/", headers={}, cookies={})


def run(monkeypatch, plans, start=-30):
    """plans: lista funkcji dzień → stan o 8:00 (None = nie ma w ofercie); jeden odczyt dziennie."""
    monkeypatch.setattr(config, "now", lambda: datetime(2026, 12, 16, 8, 30, tzinfo=config.TZ))
    db.init()
    # tło: produkty sprzedające się równo co dzień, żeby wagi dni tygodnia były takie same
    plans = plans + [lambda d, i=i: 2000 + i - 3 * d for i in range(60)]
    sid = db.create_shop("Braki", presets.config_for("https://example.com"))
    for d in range(start, 1):
        day = (TODAY + timedelta(days=d)).isoformat()
        db.save_snapshot(sid, day, [Item(key=f"/b/{i}", name=f"B{i}", url="u", stock=f(d), price=2.0, category="C",
                                         code=f"BB{i}") for i, f in enumerate(plans) if f(d) is not None], f"{day} 08:00")
        db.mark_removed(sid, f"{day} 08:00")
    return db.get_shop(sid)


def steady(d):      # 10 szt. dziennie, koniec towaru 10 dni temu
    return max(0, (-10 - d) * 10)


def rows(b):
    return {r["name"]: r for r in b["rows"]}


def test_open_stockout_and_period_clipping(monkeypatch):
    shop = run(monkeypatch, [steady])
    r = rows(stockout.report(shop, "30"))["B0"]
    assert r["open"] and r["since"] == "2026-12-06" and r["n"] == 1 and round(r["days"]) == 10
    assert r["rate"] == pytest.approx(10, rel=.005) and r["units"] == pytest.approx(100, rel=.005) and r["value"] == pytest.approx(200, rel=.005)
    # 7 dni: od 10.12 00:00 do odczytu 16.12 08:00
    assert rows(stockout.report(shop, "7"))["B0"]["units"] == pytest.approx(10 * (6 + 8 / 24), rel=.005)


def test_refill_repeat_and_unobserved_time(monkeypatch):
    def twice(d):
        if d < -15:
            return max(0, (-18 - d) * 10)    # zero od -18 do -16
        return max(0, (-5 - d) * 10)         # dostawa w -15 (100 szt.), zero od -5
    b = stockout.report(run(monkeypatch, [twice]), "30")
    r = rows(b)["B0"]
    assert r["n"] == 2 and r["open"] and r["since"] == "2026-12-11"
    assert r["days"] == pytest.approx(2 + 5)   # tylko między odczytami ze stanem 0
    assert b["now_n"] == 1 and b["no_date_n"] == 1


def test_one_big_order_does_not_inflate(monkeypatch):
    def big(d):
        return 0 if d >= -10 else 5000 + (-10 - d) * 10     # ostatni spadek to 5010 szt.
    r = rows(stockout.report(run(monkeypatch, [big]), "30"))["B0"]
    assert r["rate"] == pytest.approx((19 * 10 + 40) / 20, rel=.005)


def test_no_estimate_without_history(monkeypatch):
    plans = [lambda d: 0,                                # nigdy nie było towaru
             lambda d: 500 if d < -10 else 0,            # jedna sprzedaż
             lambda d: max(0, (-26 - d) * 10)]           # tylko 4 dni na stanie
    b = stockout.report(run(monkeypatch, plans), "30")
    assert not b["rows"] and b["unknown"] == 2 and b["value"] == 0


def test_removed_from_offer_and_glitch(monkeypatch):
    plans = [lambda d: None if d > -5 else steady(d),            # brak od -10, w ofercie do -5
             lambda d: 0 if d == -3 else 100 + (-d) * 10]        # chwilowe zero i powrót
    b = stockout.report(run(monkeypatch, plans), "30")
    r = rows(b)["B0"]
    assert not r["open"] and r["gone"] and r["days"] == pytest.approx(5) and b["now_n"] == 0


def test_weekday_weights():
    cal = stockout.Calendar.__new__(stockout.Calendar)
    cal.w, cal.base = [1.4] * 5 + [0.0, 0.0], date(2026, 12, 2)
    dt = datetime
    assert cal.between(dt(2026, 12, 5), dt(2026, 12, 7)) == pytest.approx(0)          # weekend
    assert cal.between(dt(2026, 12, 7), dt(2026, 12, 14)) == pytest.approx(7)         # tydzień
    assert cal.between(dt(2026, 12, 8, 12), dt(2026, 12, 9, 12)) == pytest.approx(1.4)
    assert cal.between(dt(2026, 12, 9), dt(2026, 12, 8)) == 0


def test_pages(monkeypatch):
    for s in db.list_shops():
        db.delete_shop(s["id"])
    shop = run(monkeypatch, [steady])
    html = web.shop_stockouts(R, {}, str(shop["id"]))
    assert "brak od 06.12" in html and "bez terminu" in html and "ok. 200 zł" in html
    pid = stockout.report(shop, "30")["rows"][0]["id"]
    with db.conn() as c:
        for d, q in (("2026-12-28", 70), ("2026-12-21", 50)):
            c.execute("""INSERT INTO announcements (shop_id, product_id, first_ts, last_ts, first_date, date, qty, shifts, status)
                         VALUES (?,?,'2026-12-10 08:30','2026-12-16 08:30',?,?,?,0,'open')""", (shop["id"], pid, d, d, q))
    b = stockout.report(shop, "30")
    assert b["rows"][0]["next_date"] == "2026-12-21" and b["rows"][0]["next_qty"] == 50 and b["no_date_n"] == 0
    assert "21.12" in web.shop_stockouts(R, {}, str(shop["id"]))
    home = web.index(R, {})
    assert "Utracona sprzedaż (30 dni)" in home and "ok. 200 zł" in home
    with pytest.raises(web.Raw) as e:
        web.export(R, {}, str(shop["id"]), "stockouts")
    body = e.value.body if isinstance(e.value.body, str) else e.value.body.decode("utf-8-sig")
    assert "B0" in body
