"""Prognoza sprzedaży do końca miesiąca.

Wynik = sprzedaż od początku miesiąca + spodziewana sprzedaż w pozostałych dniach. Spodziewana sprzedaż dnia to
średnia z ostatnich 4 takich samych dni tygodnia (pełne doby, bez świąt). Polskie święta liczymy jak niedziele.
Przedział wynika z tego, jak bardzo dni różniły się dotąd od swojej średniej (ok. 80% przypadków).
"""
from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
from math import floor, log10, sqrt

from . import config, db, stats
from .dashboard import WEEKDAYS_GEN, _why_partial, last_hours

MONTHS = ["styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec", "lipiec", "sierpień", "wrzesień", "październik",
          "listopad", "grudzień"]
WEEKS = 4
MIN_DAYS = 7
Z80 = 1.28


@lru_cache(maxsize=32)
def holidays(year: int) -> frozenset:
    """Święta ustawowo wolne w Polsce (Wigilia od 2025 r.)."""
    a, b, c = year % 19, year // 100, year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    n = h + k - 7 * m + 114
    easter = date(year, n // 31, n % 31 + 1)
    fixed = [(1, 1), (1, 6), (5, 1), (5, 3), (8, 15), (11, 1), (11, 11), (12, 25), (12, 26)]
    if year >= 2025:
        fixed.append((12, 24))
    return frozenset([date(year, *x) for x in fixed] + [easter, easter + timedelta(days=1), easter + timedelta(days=60)])


def is_holiday(d: date) -> bool:
    return d in holidays(d.year)


def is_workday(d: date) -> bool:
    return d.weekday() < 5 and not is_holiday(d)


def month_days(d: date) -> list[str]:
    first = d.replace(day=1)
    out = []
    while first.month == d.month:
        out.append(first.isoformat())
        first += timedelta(days=1)
    return out


def rough(v: float) -> float:
    """Zaokrąglenie do 3 cyfr znaczących – dokładniejsza liczba sugerowałaby pewność, której nie ma."""
    if v <= 0:
        return 0
    e = 10 ** max(0, floor(log10(v)) - 2)
    return round(v / e) * e


def _model(full: dict[str, float]) -> tuple[list[float], float, int]:
    """Średnia na dzień tygodnia, typowe odchylenie dnia i liczba dni, z których to policzono."""
    by: list[list[float]] = [[] for _ in range(7)]
    for d in sorted(full, reverse=True):
        dd = date.fromisoformat(d)
        if not is_holiday(dd) and len(by[dd.weekday()]) < WEEKS:
            by[dd.weekday()].append(full[d])

    def avg(xs):
        return sum(xs) / len(xs) if xs else None
    work, weekend = avg([x for b in by[:5] for x in b]), avg([x for b in by[5:] for x in b])
    mean = [avg(by[i]) if by[i] else ((work if i < 5 else weekend) or 0.0) for i in range(7)]
    used = sum(len(b) for b in by)
    groups = sum(1 for b in by if b)
    ss = sum((x - mean[i]) ** 2 for i, b in enumerate(by) for x in b)
    return mean, sqrt(ss / (used - groups)) if used > groups else 0.0, used


def shop_forecast(shop: dict) -> dict | None:
    sid = shop["id"]
    known = db.shop_days(sid)
    if len(known) < 2:
        return None
    today = config.today()
    days, hours = set(known), last_hours(db.readings(sid))
    sales = {r["day"]: r["value"] for r in stats.daily_series(sid, known[0], known[-1])}
    full = {d: v for d, v in sales.items() if d < today and not _why_partial(days, hours, d)}
    if len(full) < MIN_DAYS:
        return None
    mean, sd, used = _model(full)
    run = db.shop_run_hours(shop)
    today_done = today in days and bool(run) and hours.get(today, 0) >= run[-1]
    points, left = [], 0
    for d in month_days(date.fromisoformat(today)):
        dd = date.fromisoformat(d)
        actual = sales.get(d, 0.0)
        if d < known[0]:
            points.append({"day": d, "actual": 0.0, "value": 0.0, "kind": "before"})
        elif d <= known[-1] and (d < today or today_done):
            points.append({"day": d, "actual": actual, "value": actual, "kind": "done"})
        else:
            exp = mean[6] if is_holiday(dd) else mean[dd.weekday()]
            left += 1
            points.append({"day": d, "actual": actual, "value": max(actual, exp), "kind": "today" if d == today else "future"})
    return {"points": points, "left": left, "var": sd * sd * (left + left * left / used), "first": known[0],
            "sales": sales, "full": full}


def _workday_avg(fs: list[dict], month: str) -> float | None:
    """Średnia sprzedaż w dniu roboczym miesiąca (wszystkie sklepy); wymaga 3 pełnych dni w każdym sklepie."""
    total = 0.0
    for f in fs:
        v = [x for d, x in f["full"].items() if d[:7] == month and is_workday(date.fromisoformat(d))]
        if len(v) < 3:
            return None
        total += sum(v) / len(v)
    return total


def build(shops: list[dict]) -> dict | None:
    fs = [f for s in shops if (f := shop_forecast(s))]
    if not fs:
        return None
    today = date.fromisoformat(config.today())
    prev_last = today.replace(day=1) - timedelta(days=1)
    pts = []
    for same in zip(*(f["points"] for f in fs)):
        kinds = [p["kind"] for p in same]
        pts.append({"day": same[0]["day"], "actual": sum(p["actual"] for p in same), "value": sum(p["value"] for p in same),
                    "kind": next(k for k in ("future", "today", "done", "before") if k in kinds)})
    actual, total = sum(p["actual"] for p in pts), sum(p["value"] for p in pts)
    margin = Z80 * sqrt(sum(f["var"] for f in fs))
    first = max(f["first"] for f in fs)
    month, prev = today.isoformat()[:7], prev_last.isoformat()[:7]
    prev_full = first < prev + "-01"
    prev_total = sum(v for f in fs for d, v in f["sales"].items() if d[:7] == prev) if prev_full else None
    wd, wd_prev = _workday_avg(fs, month), _workday_avg(fs, prev)
    left = [p["day"] for p in pts if p["kind"] in ("today", "future")]
    return {
        "month": MONTHS[today.month - 1], "prev_month": MONTHS[prev_last.month - 1], "points": pts,
        "actual": actual, "total": total, "share": 100 * actual / total if total else 0,
        "low": max(actual, total - margin), "high": total + margin, "left": len(left),
        "partial_month": first >= month + "-01", "first": first,
        "prev_total": prev_total, "vs_prev": stats._change(total, prev_total) if prev_total else None,
        "workday": wd, "workday_prev": wd_prev, "vs_workday": stats._change(wd, wd_prev) if wd and wd_prev else None,
        "xmas": any(d[5:] >= "12-22" or d[5:] <= "01-06" for d in left),
        "missing": [s["name"] for s in shops if s["id"] and not shop_forecast(s)] if len(fs) < len(shops) else [],
    }


def day_note(day: str) -> str:
    d = date.fromisoformat(day)
    if is_holiday(d):
        return "To prognoza. W święto liczymy sprzedaż jak w niedzielę."
    return f"To prognoza: średnia z ostatnich {WEEKDAYS_GEN[d.weekday()]} (do {WEEKS})."
