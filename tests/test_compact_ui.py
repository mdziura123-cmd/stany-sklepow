"""Zwarty Pulpit: czas pobrania po ludzku i zapamiętany zakres dat."""
import os
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())

from app import config, web  # noqa: E402


def test_fmt_ago(monkeypatch):
    monkeypatch.setattr(config, "now", lambda: datetime(2026, 12, 20, 17, 30, tzinfo=config.TZ))
    assert web.fmt_ago("2026-12-20T08:03:11") == "dziś 08:03"
    assert web.fmt_ago("2026-12-19 23:01:00") == "wczoraj 23:01"
    assert web.fmt_ago("2026-12-02T17:02:00") == "02.12 17:02"
    assert web.fmt_ago(None) == "–"


def test_period_switch_marked():
    html = web.env.from_string('{% from "_ui.html" import periods %}{{ periods("7", "/x") }}').render(PERIODS=web.stats.PERIODS)
    assert 'class="seg" data-period' in html and 'href="/x?period=30"' in html
