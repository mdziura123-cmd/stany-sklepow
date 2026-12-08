"""Zapowiedziana dostawa zamyka się, gdy dostawa wykryta w odczycie stanów już przyszła."""
import os
import sys
import tempfile
from datetime import timedelta
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import config, db, incoming, presets, weekplan  # noqa: E402
from app.scraper import Item  # noqa: E402


def it(stock):
    return [Item(key="/a/0", name="A0", url="u", stock=stock, price=4.0, category="K", code="KA0")]


def test_delivery_in_reading_closes_announcement():
    db.init()
    sid = db.create_shop("Zapowiedzi", presets.config_for("https://example.com"))
    today = config.today_date()
    d0, d1 = (today - timedelta(days=2)).isoformat(), (today - timedelta(days=1)).isoformat()
    db.save_snapshot(sid, d0, it(2), f"{d0} 08:00")
    pid = db.conn().execute("SELECT id FROM products WHERE shop_id=?", (sid,)).fetchone()[0]
    thu = (today + timedelta(days=3)).isoformat()
    # strona produktu zapowiada 20 szt. na czwartek
    incoming.save(sid, pid, {"deliveries": [{"date": thu, "qty": 20}], "orderable": [], "attrs": {}}, f"{d0} 09:00")
    assert [r["source"] for r in weekplan.plan(db.get_shop(sid), 0)["rows"] + weekplan.plan(db.get_shop(sid), 1)["rows"]] \
        == ["announced"]
    # towar przyszedł wcześniej – odczyt stanów widzi +20
    s = db.save_snapshot(sid, d1, it(22), f"{d1} 17:00")
    assert s["arrived"] == 1
    a = db.conn().execute("SELECT status, gone_ts, settled_by FROM announcements WHERE product_id=?", (pid,)).fetchone()
    assert tuple(a) == ("gone", f"{d1} 17:00", "reading")
    assert db.conn().execute("SELECT inc_next_date FROM products WHERE id=?", (pid,)).fetchone()[0] is None
    rows = weekplan.plan(db.get_shop(sid), 0)["rows"] + weekplan.plan(db.get_shop(sid), 1)["rows"]
    assert not [r for r in rows if r["source"] in ("announced", "late")]
    # strona produktu wciąż pokazuje starą zapowiedź – nie wraca
    incoming.save(sid, pid, {"deliveries": [{"date": thu, "qty": 20}], "orderable": [], "attrs": {}},
                  f"{today.isoformat()} 09:00")
    assert db.conn().execute("SELECT COUNT(*) FROM announcements WHERE product_id=? AND status='open'",
                             (pid,)).fetchone()[0] == 0
    # ponowny odczyt tej samej godziny cofa zamknięcie (i znów je robi)
    db.save_snapshot(sid, d1, it(2), f"{d1} 17:00")
    assert db.conn().execute("SELECT status FROM announcements WHERE product_id=?", (pid,)).fetchone()[0] == "open"


def test_small_restock_does_not_close_and_past_settle():
    db.init()
    sid = db.create_shop("Mała", presets.config_for("https://example.com"))
    today = config.today_date()
    d0, d1 = (today - timedelta(days=3)).isoformat(), (today - timedelta(days=2)).isoformat()
    db.save_snapshot(sid, d0, it(2), f"{d0} 08:00")
    pid = db.conn().execute("SELECT id FROM products WHERE shop_id=?", (sid,)).fetchone()[0]
    incoming.save(sid, pid, {"deliveries": [{"date": (today + timedelta(days=2)).isoformat(), "qty": 100}],
                             "orderable": [], "attrs": {}}, f"{d0} 09:00")
    db.save_snapshot(sid, d1, it(7), f"{d1} 08:00")      # +5 z zapowiedzianych 100 – to nie ta dostawa
    assert db.conn().execute("SELECT status FROM announcements WHERE product_id=?", (pid,)).fetchone()[0] == "open"
    # stara zapowiedź po dostawie sprzed aktualizacji: zamykana jednorazowo
    db.conn().execute("UPDATE changes SET delta=60 WHERE product_id=?", (pid,))
    db.conn().commit()
    assert db.settle_past_announcements() == 1


if __name__ == "__main__":
    test_delivery_in_reading_closes_announcement()
    test_small_restock_does_not_close_and_past_settle()
    print("OK")
