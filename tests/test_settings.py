"""Ustawienia: aplikacja nie ma połączenia z Home Assistant, e-mail i reszta ustawień zostają."""
import os
import sys
import tempfile
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from app import db, notify, web  # noqa: E402


def test_home_assistant_removed_email_kept():
    db.init()
    db.set_setting("notify", {"ha_url": "http://x", "ha_token": "t", "ha_service": "notify.a", "daily": False,
                              "smtp_host": "smtp.x", "smtp_to": "a@b.pl", "smtp_password": "p"})
    db.set_setting("api_key", "k")
    db.init()
    s = db.get_setting("notify")
    assert not [k for k in s if k.startswith("ha_")] and not db.get_setting("api_key")
    assert s["smtp_password"] == "p" and s["daily"] is False
    assert notify.channels(notify.settings()) == ["e-mail"]
    html = web.settings_view(SimpleNamespace(path="/settings", headers={}), {})
    assert "Home Assistant" not in html and "Klucz API" not in html and "E-mail" in html
    form = {"smtp_host": "smtp.y", "smtp_to": "a@b.pl", "smtp_password": "", "comp_price_pct": "5", "comp_many": "1"}
    with pytest.raises(web.Redirect):
        web.settings_notify(SimpleNamespace(form=lambda: form), {})
    s = db.get_setting("notify")
    assert s["smtp_host"] == "smtp.y" and s["smtp_password"] == "p"
