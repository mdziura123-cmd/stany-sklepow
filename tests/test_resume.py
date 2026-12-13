"""Przerwany odczyt jest dokańczany od miejsca przerwania co 30 min, najpóźniej 2 h przed kolejnym odczytem."""
import os
import sys
import tempfile
import time as _time
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import config, db, presets, runner, scraper  # noqa: E402
from tests.fake_shop import Shop  # noqa: E402

_real_sleep = _time.sleep


class FlakyShop(Shop):
    """Sklep testowy, który na wybranej stronie listy zwraca błąd 500."""
    fail = None   # (kategoria, numer strony)

    def category(self, cat, q):
        if self.fail and cat == self.fail[0] and int(q.get("page", ["1"])[0]) == self.fail[1] and "limit" in q:
            raise RuntimeError("awaria")
        return super().category(cat, q)


def _setup():
    scraper.time.sleep = lambda s: _real_sleep(min(s, 0.02))   # bez czekania na ponowienia zapytań
    shop = FlakyShop()
    srv = shop.serve()
    db.init()
    cfg = presets.config_for(shop.base + "/pl")
    cfg.update(presets.PRESETS["ringsen.com"])
    cfg.update(delay_seconds=0.3, respect_robots=False, site_counters_url="", incoming_pages=0,
               start_url=shop.base + "/pl")
    now = config.now()
    h = now.hour
    cfg["run_hours"] = sorted({h, (h + 8) % 24})
    sid = db.create_shop("Wznawianie", cfg)
    # harmonogram ma ruszać tylko ten sklep (wspólna baza z innymi testami)
    db.conn().execute("UPDATE shops SET enabled=0 WHERE id<>?", (sid,))
    db.conn().commit()
    day = now.strftime("%Y-%m-%d")
    db.set_setting(f"noprice_day_{sid}", day)
    db.set_setting(f"incoming_day_{sid}", day)
    return shop, srv, sid, f"{day} {h:02d}:00"


def _patch_handler(srv, shop):
    """Błąd w obsłudze strony → odpowiedź 500 zamiast zerwanego połączenia."""
    H = srv.RequestHandlerClass
    orig = H.do_GET

    def do_GET(self):
        try:
            orig(self)
        except RuntimeError:
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
    H.do_GET = do_GET


def test_resume_from_broken_page():
    shop, srv, sid, slot = _setup()
    _patch_handler(srv, shop)
    shop.fail = ("o-rings", 3)
    runner.run_shop(sid, slot=slot)
    r1 = db.last_run(sid)
    assert r1["status"] == "częściowy", r1["message"]
    assert "dokończę je od miejsca przerwania" in r1["message"]
    ck = db.get_setting(f"resume_{sid}")
    assert ck and ck["reading_ts"] == slot and ck["deadline"] > slot
    st = db.get_setting(f"resume_{sid}_state")
    assert st["src"][next(u for u in st["src"] if "o-rings" in u)]["next"] == 3

    # za wcześnie na ponowienie – nic się nie dzieje
    now = config.now()
    runner.scheduler_tick(now + timedelta(minutes=10), now)
    assert db.last_run(sid)["id"] == r1["id"]

    # po 30 min: sklep znowu działa, odczyt dokańcza tylko brakującą stronę
    shop.fail = None
    runner.scheduler_tick(now + timedelta(minutes=31), now)
    r2 = db.last_run(sid)
    assert r2["id"] != r1["id"] and r2["status"] == "ok", r2["message"]
    assert "Wznowienie przerwanego odczytu" in r2["message"]
    assert r2["found"] == len(shop.products)
    assert r2["requests"] <= 3, r2["requests"]          # bez ponownego czytania całego sklepu
    assert db.get_setting(f"resume_{sid}") is None
    # jeden odczyt o godzinie zaplanowanego pobrania, bez podwójnych zmian
    n = db.conn().execute("SELECT COUNT(*) FROM readings WHERE shop_id=?", (sid,)).fetchone()[0]
    assert n == 1


def test_deadline_and_manual_stop():
    shop, srv, sid, slot = _setup()
    _patch_handler(srv, shop)
    shop.fail = ("o-rings", 3)
    runner.run_shop(sid, slot=slot)
    ck = db.get_setting(f"resume_{sid}")
    assert ck
    # termin minął (2 h przed następnym odczytem) – koniec ponowień, częściowy odczyt zostaje
    late = config.now() + timedelta(hours=7)
    runner.scheduler_tick(late, config.now())
    assert db.get_setting(f"resume_{sid}") is None
    assert db.conn().execute("SELECT COUNT(*) FROM readings WHERE shop_id=? AND ts=?", (sid, slot)).fetchone()[0] == 1

    # ręczne „zatrzymaj” – bez automatycznego wznawiania
    db.set_setting(f"resume_{sid}", {"slot": slot, "reading_ts": slot, "deadline": "2999-01-01 00:00"})
    runner._stop.set()
    orig = runner.Crawler.run
    runner.Crawler.run = lambda self: (_ for _ in ()).throw(scraper.StopRequested())
    try:
        runner.run_shop(sid)
    finally:
        runner.Crawler.run = orig
    assert db.last_run(sid)["message"] == runner.MANUAL_STOP
    assert db.get_setting(f"resume_{sid}") is None


def teardown_module(_m=None):
    scraper.time.sleep = _real_sleep


def test_resume_deadline():
    shop = {"config": {"run_hours": [8, 17, 23]}}
    assert runner.resume_deadline(shop, "2026-12-13 08:00") == "2026-12-13 15:00"
    assert runner.resume_deadline(shop, "2026-12-13 17:00") == "2026-12-13 21:00"
    assert runner.resume_deadline(shop, "2026-12-13 23:00") == "2026-12-14 06:00"


if __name__ == "__main__":
    test_resume_deadline()
    test_resume_from_broken_page()
    test_deadline_and_manual_stop()
    print("OK")
