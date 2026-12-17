"""Prognoza miesiąca: dni tygodnia, święta, dzisiejszy dzień, porównania, krótka historia."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import config, db, forecast, presets, tiles, web  # noqa: E402
from app.scraper import Item  # noqa: E402

R = SimpleNamespace(path="/", headers={}, cookies={})


def sold(d):        # dni robocze 100 szt., sobota 20, niedziela i święto 10
    return 10 if forecast.is_holiday(d) or d.weekday() == 6 else 20 if d.weekday() == 5 else 100


def setup(monkeypatch, today, start, name="P", until=8, clean=True, factor=1):
    monkeypatch.setattr(config, "now", lambda: datetime(today.year, today.month, today.day, until, 30, tzinfo=config.TZ))
    db.init()
    if clean:
        for s in db.list_shops():
            db.delete_shop(s["id"])
    sid = db.create_shop(name, presets.config_for("https://example.com"))
    left, d = 1_000_000, start
    while d <= today:
        for h, part in ((8, .2), (17, .5), (23, .3)):
            if d == today and h > until:
                break
            left -= round(sold(d) * part) * factor
            db.save_snapshot(sid, d.isoformat(), [Item(key=f"/{name}/1", name=name, url="u", stock=left, price=10.0, category="C",
                                                       code="X")], f"{d.isoformat()} {h:02d}:00")
        d += timedelta(days=1)
    return db.list_shops()


def month_truth(y, m):
    return 10 * sum(sold(date.fromisoformat(d)) for d in forecast.month_days(date(y, m, 1)))


def test_holidays():
    assert {date(2026, 4, 5), date(2026, 4, 6), date(2026, 6, 4), date(2026, 12, 24)} <= forecast.holidays(2026)
    assert date(2027, 3, 28) in forecast.holidays(2027) and date(2024, 12, 24) not in forecast.holidays(2024)
    assert not forecast.is_workday(date(2026, 12, 25)) and forecast.is_workday(date(2026, 12, 28))


def test_december_with_holidays_and_short_november(monkeypatch):
    f = forecast.build(setup(monkeypatch, date(2026, 12, 17), date(2026, 11, 14)))
    assert f["total"] == pytest.approx(month_truth(2026, 12))
    assert f["low"] == pytest.approx(f["total"]) == pytest.approx(f["high"])      # dni bez odchyleń → brak niepewności
    assert f["actual"] == 10 * (sum(sold(date(2026, 12, i)) for i in range(1, 17)) + 20)
    assert f["left"] == 15 and f["xmas"] and f["month"] == "grudzień"
    assert f["prev_total"] is None and f["vs_prev"] is None and f["vs_workday"] == pytest.approx(0)


def test_full_previous_month_and_two_shops(monkeypatch):
    setup(monkeypatch, date(2026, 10, 14), date(2026, 8, 20))
    f = forecast.build(setup(monkeypatch, date(2026, 10, 14), date(2026, 8, 20), name="Q", clean=False, factor=2))
    assert f["total"] == pytest.approx(3 * month_truth(2026, 10)) and f["prev_total"] == pytest.approx(3 * month_truth(2026, 9))
    assert f["vs_prev"] is not None and not f["xmas"] and not f["missing"]


def test_evening_reading_closes_today_and_month_end(monkeypatch):
    f = forecast.build(setup(monkeypatch, date(2026, 10, 31), date(2026, 9, 10), until=23))
    assert f["left"] == 0 and f["actual"] == f["total"] == f["low"] == f["high"] and f["share"] == 100
    f = forecast.build(setup(monkeypatch, date(2026, 10, 1), date(2026, 9, 10)))
    assert f["total"] == pytest.approx(month_truth(2026, 10)) and f["left"] == 31 and f["workday"] is None


def test_short_history_and_pages(monkeypatch):
    shops = setup(monkeypatch, date(2026, 12, 17), date(2026, 12, 14))
    assert forecast.build(shops) is None
    assert "po tygodniu pełnych odczytów" in web.index(R, {})
    assert "Prognoza pojawi się" in web.tile_view(R, {}, "month")
    shops = setup(monkeypatch, date(2026, 12, 17), date(2026, 11, 14))
    home, html = web.index(R, {}), web.tile_view(R, {"w": "340"}, "month")
    assert "Prognoza na grudzień" in home and "zostało 15 dni" in home
    assert "pbar fc" in html and "Listopad był śledzony dopiero od 14.11" in html and "do tej pory, prognoza" in html
    assert "jak w niedzielę" in web.tile_view(R, {"list": "1", "sel": "2026-12-25"}, "month")
    assert "średnia z ostatnich wtorków" in web.tile_view(R, {"list": "1", "sel": "2026-12-22"}, "month")
    assert "1 000 zł" in web.tile_view(R, {"list": "1", "sel": "2026-12-16"}, "month").replace("\u00a0", " ")
    assert len(tiles.points(shops, "month")) == 31


def test_between():
    assert tiles._between(6_100_000, 6_430_000) == "6,10 – 6,43 mln zł"
    assert tiles._between(45_000, 61_200) == "45 000 – 61 200 zł"
