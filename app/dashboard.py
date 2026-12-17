"""Pulpit: wczoraj (cały dzień) i dziś do tej pory, porównania, „Wymaga uwagi”, dostawy na 7 dni.

„Dzień” to suma zmian z odczytów tego dnia – przy odczytach 8:00, 17:00, 23:00 obejmuje czas
od 23:00 poprzedniego dnia do 23:00. Dopóki dzień trwa, jego liczby są niepełne, dlatego
nigdy nie porównujemy dnia dzisiejszego z pełnymi dniami.
"""
from __future__ import annotations

from . import config, db, stats, stockout

KEYS = ("value", "sold", "delivered")
WEEKDAYS_FULL = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]
WEEKDAYS_GEN = ["poniedziałków", "wtorków", "śród", "czwartków", "piątków", "sobót", "niedziel"]
MAX_HOUR_DIFF = 3   # godziny
WEEKS = 4           # średnia z tylu tygodni
PER_GROUP = 3       # tyle pozycji każdego rodzaju w „Wymaga uwagi”


def _totals(sid: int, day: str) -> dict:
    t = stats._totals(stats.changes(sid, day, day))
    return {k: t[k] for k in KEYS}


def last_hours(readings: list[str]) -> dict[str, int]:
    """Dzień → godzina ostatniego odczytu."""
    return {r[:10]: int(r[11:13]) for r in sorted(readings) if len(r) >= 13}


def _why_partial(days: set[str], hours: dict[str, int], day: str) -> str:
    """Dlaczego dzień nie nadaje się do porównań („” = pełna doba).

    Pełna doba: są odczyty tego i poprzedniego dnia, a ostatnie odczyty obu dni były o podobnej porze
    (różnica do 3 h – żeby zmiana harmonogramu z 22:00 na 23:00 nie psuła porównań)."""
    prev = stats._shift(day, -1)
    if prev not in days:
        before = [d for d in days if d < day]
        return (f"obejmuje zmiany od {short(max(before))} (przerwa w odczytach)" if before
                else "pierwszy dzień śledzenia")
    h, hp = hours.get(day), hours.get(prev)
    if h is None or hp is None or abs(h - hp) <= MAX_HOUR_DIFF:
        return ""
    return (f"niepełny, ostatni odczyt o {h}:00" if h < hp
            else f"obejmuje też zmiany z {short(prev)} po {hp}:00")


def shop_days_summary(shop: dict, day: str) -> dict:
    """Sklep: wskazany dzień, dziś do tej pory i punkty odniesienia."""
    sid = shop["id"]
    today = config.today()
    days = set(db.shop_days(sid))
    readings = db.readings(sid)
    hours = last_hours(readings)
    out = {"day": None, "today": None, "today_until": None, "week_ago": None, "avg": None, "avg_n": 0, "note": ""}
    if len(days) < 2:
        return out
    if day in days:
        out["day"] = _totals(sid, day)
        out["note"] = _why_partial(days, hours, day)
        if not out["note"]:
            def full(d):
                return d in days and not _why_partial(days, hours, d)
            wk = stats._shift(day, -7)
            if full(wk):
                out["week_ago"] = _totals(sid, wk)
            base = [_totals(sid, d) for d in (stats._shift(day, -7 * i) for i in range(1, WEEKS + 1)) if full(d)]
            if len(base) >= 2:   # z jednego tygodnia byłoby to samo co „tydzień temu”
                out["avg"] = {k: sum(b[k] for b in base) / len(base) for k in KEYS}
                out["avg_n"] = len(base)
    if today in days:
        out["today"] = _totals(sid, today)
        ts = max((r for r in readings if r[:10] == today), default="")
        out["today_until"] = ts[11:16] or None
    return out


def short(day: str) -> str:
    return f"{day[8:10]}.{day[5:7]}"


def _compare(rows: list[dict], ref: str) -> dict:
    """Zmiana w % liczona tylko ze sklepów, które mają punkt odniesienia (inaczej nowy sklep zawyżałby wynik)."""
    both = [r for r in rows if r["day"] and r[ref]]
    return {k: stats._change(sum(r["day"][k] for r in both), sum(r[ref][k] for r in both)) if both else None
            for k in KEYS}


def _attention(shop: dict, upcoming: list[dict], day: str | None) -> dict[str, list[dict]]:
    sid = shop["id"]
    out: dict[str, list[dict]] = {"short": [], "watch": [], "shifted": [], "big": []}

    def add(kind, r, text, weight, cls="warn"):
        out[kind].append({"shop_id": sid, "shop": shop["name"], "id": r["id"], "name": r["name"],
                          "code": r["code"], "text": text, "weight": weight, "cls": cls})

    for u in upcoming:
        price = u["cur_price"] or 0
        when = short(u["date"])
        if u["avg"] > 0 and u["cover"] in ("short", "empty"):
            if u["cover"] == "empty":
                text = f"brak towaru, dostawa {when}" if u["until"] >= 0 else f"brak towaru, dostawa po terminie ({when})"
                missing = max(u["until"], 1)
            else:
                n = max(1, round(u["gap"]))
                text = f"zabraknie ok. {n} {'dzień' if n == 1 else 'dni'} przed dostawą {when}"
                missing = n
            add("short", u, text, u["avg"] * price * missing, "bad")
        if u["date"] > u["first_date"]:
            add("shifted", u, f"dostawa przesunięta {short(u['first_date'])} → {when}", u["avg"] * price)
    for w in stats.watch_rows(shop):
        if w["alerts"]:
            add("watch", w, ", ".join(w["alerts"]), w["avg"] * (w["cur_price"] or 0),
                "bad" if "brak towaru" in w["alerts"] else "warn")
    if day:
        for b in stats.big_orders(shop, day, config.today(), limit=1000):
            add("big", b, f"{short(b['day'])}: {b['units']:,.0f} szt. za {b['value']:,.0f} zł".replace(",", " "),
                b["value"], "info")
    return out


GROUPS = [
    ("short", "Zabraknie przed dostawą", "alert", "incoming"),
    ("watch", "Obserwowane", "star", "watch"),
    ("shifted", "Przesunięte dostawy", "clock", "incoming"),
    ("big", "Duże zamówienia", "zap", "sales?period=7#duze"),
]


def build(shops: list[dict]) -> dict:
    today = config.today()
    past = [d for s in shops for d in db.shop_days(s["id"])[1:] if d < today]
    day = max(past) if past else None

    per_shop, upcoming, found = {}, [], {k: [] for k, *_ in GROUPS}
    for s in shops:
        per_shop[s["id"]] = shop_days_summary(s, day or "")
        up = stats.upcoming_deliveries(s)
        upcoming += [u | {"shop_id": s["id"], "shop": s["name"]} for u in up]
        for k, rows in _attention(s, up, day).items():
            found[k] += rows

    rows = list(per_shop.values())
    out = {s["id"]: stockout.report(s, "30") for s in shops}
    with_day = [r for r in rows if r["day"]]
    with_today = [r for r in rows if r["today"]]
    wd = stats._d(day).weekday() if day else 0
    notes = [(s["name"], per_shop[s["id"]]["note"]) for s in shops if per_shop[s["id"]]["note"]]

    groups = []
    for key, label, ic, page in GROUPS:
        items = sorted(found[key], key=lambda x: -x["weight"])
        if items:
            links = [{"shop": s["name"], "href": f"/shop/{s['id']}/{page}",
                      "n": sum(1 for x in items if x["shop_id"] == s["id"])} for s in shops]
            groups.append({"key": key, "label": label, "icon": ic, "n": len(items), "rows": items[:PER_GROUP],
                           "links": [x for x in links if x["n"]]})

    week = []
    for i in range(7):
        d = stats._shift(today, i)
        us = [u for u in upcoming if u["date"] == d]
        week.append({"date": d, "name": WEEKDAYS_FULL[stats._d(d).weekday()], "today": i == 0, "products": len(us),
                     "qty": sum(u["qty"] or 0 for u in us), "value": sum(u["value"] for u in us)})
    soon = [u for u in upcoming if 0 <= u["until"] <= 6]
    return {
        "day": day, "is_yesterday": day == stats._shift(today, -1), "weekday": WEEKDAYS_FULL[wd],
        "weekday_gen": WEEKDAYS_GEN[wd], "shops": per_shop, "n_day": len(with_day),
        "t": {k: sum(r["day"][k] for r in with_day) for k in KEYS} if with_day else None,
        "today": {k: sum(r["today"][k] for r in with_today) for k in KEYS} if with_today else None,
        "today_until": max((r["today_until"] or "" for r in with_today), default="") or None,
        "vs_week": _compare(rows, "week_ago"), "vs_avg": _compare(rows, "avg"),
        "avg_n": max((r["avg_n"] for r in rows), default=0), "notes": notes,
        "groups": groups, "attention_n": sum(g["n"] for g in groups),
        "week": week, "week_products": len(soon), "week_qty": sum(u["qty"] or 0 for u in soon),
        "week_value": sum(u["value"] for u in soon),
        "soon": sorted(soon, key=lambda u: -u["value"])[:6],
        "lost": {"value": sum(o["value"] for o in out.values()), "now_n": sum(o["now_n"] for o in out.values()),
                 "enough": any(o["enough"] for o in out.values()),
                 "days": min(30, max((o["range"].tracked_days + 1 for o in out.values() if o["enough"]), default=0)),
                 "href": f"/shop/{max(out, key=lambda k: out[k]['value'])}/stockouts" if out else ""},
        "late": sum(1 for u in upcoming if u["until"] < 0),
    }
