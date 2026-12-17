"""Interaktywne kafelki Pulpitu: mini-wykres na kafelku i okienko z wykresem oraz listą.

Kafelek → punkty wykresu (dzień albo „za ile dni się skończy”) → po wybraniu punktu lista produktów.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from . import config, db, forecast, stats, stockout
from .dashboard import WEEKDAYS_FULL, last_hours

PERIODS = (7, 30, 90)
MINI = 14
TOP = 8
LOW_MAX = 14
TILES = {
    "value": {"title": "Sprzedaż (netto)", "money": True, "var": "--series-1", "page": "sales", "list": "Najlepiej sprzedające się"},
    "sold": {"title": "Sprzedane sztuki", "money": False, "var": "--series-1", "page": "sales", "list": "Najwięcej sztuk"},
    "delivered": {"title": "Dostawy (szt.)", "money": False, "var": "--series-2", "page": "deliveries", "list": "Największe dostawy"},
    "stock": {"title": "Wartość magazynu", "money": True, "var": "--series-1", "page": "stock", "list": "Najwięcej pieniędzy w towarze"},
    "low": {"title": "Kończy się (≤ 14 dni)", "money": False, "var": "--series-2", "page": "stock", "list": "Skończą się najszybciej"},
    "lost": {"title": "Utracona sprzedaż (szacunek)", "money": True, "var": "--series-1", "page": "stockouts", "list": "Największe straty"},
    "month": {"title": "Prognoza miesiąca", "money": True, "var": "--series-1", "page": "sales", "list": "Najlepiej sprzedające się w tym miesiącu"},
}


def fmt(v: float, money: bool) -> str:
    return f"{v:,.0f}".replace(",", " ") + (" zł" if money else " szt.")


def day_title(day: str) -> str:
    return f"{WEEKDAYS_FULL[stats._d(day).weekday()]}, {day[8:10]}.{day[5:7]}"


def _span(shops, days: int, with_today=True, key="") -> list[str]:
    """Kolejne dni kalendarza (do wczoraj, opcjonalnie z dzisiejszym), nie wcześniej niż początek śledzenia.

    Utracona sprzedaż: dzisiejszy dzień wlicza się do okresu, tak jak na kafelku i w zakładce „Braki”."""
    known = sorted({d for s in shops for d in db.shop_days(s["id"])})
    if len(known) < 2:
        return []
    today = config.today()
    last = min(known[-1], today)
    if last == today and not with_today:
        last = stats._shift(today, -1)
    # okres = tyle pełnych dni; dzisiejszy (niepełny) jest dodatkowo
    end_full = stats._shift(today, -1) if last == today else last
    if key == "lost" and last == today:
        days -= 1
    d = max(known[0], stats._shift(end_full, -(days - 1)))
    out = []
    while d <= last:
        out.append(d)
        d = stats._shift(d, 1)
    return out


def _lost_by_day(shop: dict, days: list[str]) -> tuple[dict, dict]:
    """Dzień → utracona wartość oraz dzień → {produkt: [sztuki, wartość]}."""
    data = stockout.episodes(shop["id"])
    cal = data["cal"]
    total, prod = defaultdict(float), defaultdict(dict)
    if not days:
        return total, prod
    lo = datetime.fromisoformat(days[0])
    hi = datetime.fromisoformat(days[-1]) + timedelta(days=1)
    for e in data["episodes"]:
        if e["rate"] is None:
            continue
        t, end = max(e["start"], lo), min(e["end"], hi)
        while t < end:
            nxt = min(end, datetime.combine(t.date() + timedelta(days=1), datetime.min.time()))
            u = e["rate"] * cal.between(t, nxt)
            d = t.date().isoformat()
            total[d] += u * e["price"]
            x = prod[d].setdefault(e["pid"], [0.0, 0.0])
            x[0] += u
            x[1] += u * e["price"]
            t = nxt
    return total, prod


def low_rows(shops) -> list[dict]:
    out = []
    for s in shops:
        out += [x | {"shop_id": s["id"], "shop": s["name"]} for x in stats.days_of_supply(s, limit=None, max_days=LOW_MAX)]
    return sorted(out, key=lambda x: x["days_left"])


def points(shops: list[dict], key: str, days: int = 30, with_today=True) -> list[dict]:
    """Punkty wykresu: key (wartość do zapytania o listę), label, title, value, partial."""
    if key == "low":
        n = [0] * (LOW_MAX + 1)
        for x in low_rows(shops):
            n[int(x["days_left"])] += 1
        if not sum(n):
            return []
        return [{"key": str(i), "label": str(i), "value": v, "partial": False,
                 "title": "skończy się w ciągu doby" if i == 0 else f"skończy się za {i} {'dzień' if i == 1 else 'dni'}"}
                for i, v in enumerate(n)]
    if key == "month":
        f = forecast.build(shops)
        return [{"key": p["day"], "label": f"{p['day'][8:10]}.{p['day'][5:7]}", "title": day_title(p["day"]), "value": p["value"],
                 "partial": False, "forecast": p["kind"] in ("today", "future"), "actual": p["actual"], "kind": p["kind"]}
                for p in f["points"]] if f else []
    span = _span(shops, days, with_today, key)
    if not span:
        return []
    by: dict[str, float] = defaultdict(float)
    if key == "stock":
        for s in shops:
            rows = {r["day"]: r["stock_value"] or 0 for r in db.shop_day_rows(s["id"])}
            # dni bez odczytu: ostatnia znana wartość
            cur = next((rows[d] for d in sorted(rows, reverse=True) if d < span[0]), 0)
            for d in span:
                cur = rows.get(d, cur)
                by[d] += cur
    elif key == "lost":
        for s in shops:
            for d, v in _lost_by_day(s, span)[0].items():
                by[d] += v
    else:
        for s in shops:
            for r in stats.daily_series(s["id"], span[0], span[-1]):
                by[r["day"]] += r[key]
    today = config.today()
    return [{"key": d, "label": f"{d[8:10]}.{d[5:7]}", "title": day_title(d), "value": by[d],
             "partial": d == today and key != "stock"} for d in span]


def mini(shops: list[dict], key: str) -> list[float]:
    """Wartości do mini-wykresu na kafelku (bez dzisiejszego, niepełnego dnia)."""
    return [p["value"] for p in points(shops, key, MINI, with_today=key == "stock")]


def rows(shops: list[dict], key: str, days: int = 30, sel: str | None = None) -> list[dict]:
    """Najważniejsze produkty: w całym okresie albo w wybranym punkcie wykresu."""
    money = TILES[key]["money"]
    out = []
    if key == "low":
        for x in low_rows(shops):
            if sel is None or str(int(x["days_left"])) == sel:
                d = x["days_left"]
                out.append({"shop_id": x["shop_id"], "shop": x["shop"], "id": x["id"], "name": x["name"], "code": x["code"],
                            "sort": -d, "val": "< 1 dzień" if d < 1 else f"{d:.0f} " + ("dzień" if round(d) == 1 else "dni"),
                            "sub": f"zostało {fmt(x['stock'], False)}, schodzi ok. "
                                   + f"{x['avg']:.1f}".replace(".", ",") + " dziennie"})
        return out if sel is None else sorted(out, key=lambda r: -r["sort"])
    if key == "month":
        span = [d for d in forecast.month_days(stats._d(config.today())) if d <= config.today()]
    else:
        span = _span(shops, days, key=key)
    if not span:
        return []
    lo, hi = (sel, sel) if sel else (span[0], span[-1])
    for s in shops:
        sid = s["id"]
        base = {"shop_id": sid, "shop": s["name"]}
        if key in ("value", "sold", "month"):
            by = "sold" if key == "sold" else "value"
            for p in stats.top_products(stats.changes(sid, lo, hi), limit=None):
                other = fmt(p["sold"], False) if by == "value" else fmt(p["value"], True)
                out.append(base | {"id": p["id"], "name": p["name"], "code": p["code"], "sort": p[by],
                                   "val": fmt(p[by], money), "sub": other})
        elif key == "delivered":
            q: dict[int, list] = {}
            for r in stats.changes(sid, lo, hi):
                if r["kind"] == "delivery":
                    x = q.setdefault(r["product_id"], [r, 0.0, 0.0])
                    x[1] += r["delta"]
                    x[2] += r["delta"] * stats._price(r)
            out += [base | {"id": pid, "name": r["name"], "code": r["code"], "sort": n, "val": fmt(n, False),
                            "sub": "wartość " + fmt(v, True)} for pid, (r, n, v) in q.items()]
        elif key == "stock" and sel:
            q = {}
            for r in stats.changes(sid, sel, sel):
                x = q.setdefault(r["product_id"], [r, 0.0, 0.0])
                x[1] += r["delta"]
                x[2] += r["delta"] * stats._price(r)
            out += [base | {"id": pid, "name": r["name"], "code": r["code"], "sort": abs(v),
                            "val": ("+" if v > 0 else "−") + fmt(abs(v), True),
                            "sub": ("przybyło " if n > 0 else "ubyło ") + fmt(abs(n), False)}
                    for pid, (r, n, v) in q.items() if round(abs(v)) > 0]
        elif key == "stock":
            known = db.shop_days(sid)
            for r in db.conn().execute(
                    """SELECT id, name, code, cur_stock, cur_stock * cur_price AS v FROM products
                       WHERE shop_id=? AND last_seen=? AND cur_stock > 0 AND cur_price > 0 ORDER BY v DESC LIMIT ?""",
                    (sid, known[-1] if known else "", TOP)):
                out.append(base | {"id": r["id"], "name": r["name"], "code": r["code"], "sort": r["v"],
                                   "val": fmt(r["v"], True), "sub": "stan " + fmt(r["cur_stock"], False)})
        elif key == "lost":
            prods = stockout.episodes(sid)["products"]
            q = {}
            for d, items in _lost_by_day(s, span)[1].items():
                if lo <= d <= hi:
                    for pid, (u, v) in items.items():
                        x = q.setdefault(pid, [0.0, 0.0])
                        x[0] += u
                        x[1] += v
            out += [base | {"id": pid, "name": prods[pid]["name"], "code": prods[pid]["code"], "sort": v,
                            "val": "ok. " + fmt(v, True), "sub": "ok. " + fmt(u, False)} for pid, (u, v) in q.items()]
    return sorted(out, key=lambda r: (-r["sort"], r["name"]))


LIST_DAY = {"value": "Najlepiej sprzedające się tego dnia", "sold": "Najwięcej sztuk tego dnia",
            "delivered": "Dostawy tego dnia", "stock": "Co zmieniło wartość tego dnia",
            "low": "Skończą się w tym czasie", "month": "Najlepiej sprzedające się tego dnia", "lost": "Największe straty tego dnia"}


def listing(shops, key, days, sel=None) -> dict:
    if key == "month" and sel and sel > config.today():
        return {"title": "Prognoza dnia", "rows": [], "n": 0, "msg": forecast.day_note(sel)}
    all_rows = rows(shops, key, days, sel)
    return {"title": LIST_DAY[key] if sel else TILES[key]["list"], "rows": all_rows[:TOP],
            # lista magazynu dla okresu jest z góry skrócona, więc nie podajemy liczby
            "n": None if key == "stock" and not sel else len(all_rows)}


def _pct(v: float) -> str:
    return f"{v:+.0f}%".replace("-", "−")


def _between(a: float, b: float) -> str:
    if b >= 1_000_000:
        return f"{a / 1e6:.2f} – {b / 1e6:.2f} mln zł".replace(".", ",")
    return f"{fmt(a, True)[:-3]} – {fmt(b, True)}"


def _month_facts(f: dict) -> list[tuple]:
    r = forecast.rough
    out = [("Prognoza", "ok. " + fmt(r(f["total"]), True)), ("Prawdopodobnie", _between(r(f["low"]), r(f["high"]))),
           ("Do tej pory", f"{fmt(f['actual'], True)} ({f['share']:.0f}%)")]
    if f["prev_total"]:
        out.append((f["prev_month"].capitalize(), fmt(f["prev_total"], True)
                    + (f" (prognoza {_pct(f['vs_prev'])})" if f["vs_prev"] is not None else "")))
    if f["workday"]:
        out.append(("Średnio w dniu roboczym", fmt(f["workday"], True)))
        if f["workday_prev"]:
            out.append((f"Dzień roboczy, {f['prev_month']}", fmt(f["workday_prev"], True)
                        + (f" (teraz {_pct(f['vs_workday'])})" if f["vs_workday"] is not None else "")))
    return out


def _month_note(f: dict) -> str:
    out = ["Prognoza dnia to średnia z ostatnich 4 takich samych dni tygodnia, a święta liczymy jak niedziele."]
    if f["xmas"]:
        out.append("Między świętami a Nowym Rokiem sprzedaż bywa niższa, a aplikacja nie ma jeszcze takich danych, więc wynik może być zawyżony.")
    first = f"{f['first'][8:10]}.{f['first'][5:7]}"
    if f["partial_month"]:
        out.append(f"Śledzenie zaczęło się {first}, więc miesiąc jest niepełny.")
    elif f["prev_total"] is None:
        out.append(f"{f['prev_month'].capitalize()} był śledzony dopiero od {first}, dlatego porównujemy średni dzień roboczy, a nie sumę.")
    if f["missing"]:
        out.append("Bez prognozy (za krótka historia): " + ", ".join(f["missing"]) + ".")
    return " ".join(out)


def detail(shops: list[dict], key: str, days: int) -> dict:
    t = TILES[key]
    pts = points(shops, key, days)
    full = [p for p in pts if not p["partial"]]
    partial = next((p for p in pts if p["partial"]), None)
    facts, note, more = [], "", ""
    if key == "low" and pts:
        n = [p["value"] for p in pts]
        facts = [("Razem", f"{sum(n)} prod."), ("W ciągu 3 dni", f"{sum(n[:4])} prod."),
                 ("W ciągu 7 dni", f"{sum(n[:8])} prod.")]
        note = "Słupki pokazują, za ile dni skończy się towar przy obecnej sprzedaży."
    elif key == "month" and pts:
        f = forecast.build(shops)
        facts, note, more = _month_facts(f), "Jasne słupki to prognoza.", _month_note(f)
    elif key == "stock" and pts:
        v = [p["value"] for p in pts]
        ch = stats._change(v[-1], v[0])
        facts = [("Teraz", fmt(v[-1], True)),
                 (f"Zmiana od {pts[0]['label']}", ("+" if v[-1] >= v[0] else "−") + fmt(abs(v[-1] - v[0]), True)
                  + (f" ({ch:+.1f}%)".replace(".", ",").replace("-", "−") if ch is not None else "")),
                 ("Najwyżej", fmt(max(v), True))]
        note = "Oś nie zaczyna się od zera, żeby było widać zmiany."
    elif full:
        best = max(full, key=lambda p: p["value"])
        total = sum(p["value"] for p in full)
        shown = total + (partial["value"] if partial and key == "lost" else 0)
        facts = [("Suma", fmt(shown, t["money"])), ("Średnio dziennie", fmt(total / len(full), t["money"])),
                 ("Najwyższy dzień", f"{fmt(best['value'], t['money'])} ({best['label']})")]
    if partial:
        hrs = [h for s in shops if (h := last_hours(db.readings(s["id"])).get(config.today())) is not None]
        upto = f" do {max(hrs):02d}:00" if hrs else ""
        note = f"Szary słupek to dziś{upto}. " + ("Wchodzi do sumy, ale nie do średniej." if key == "lost"
                                                      else "Nie wchodzi do sumy ani średniej.")
    for p in pts:
        p["text"] = f"{p['value']} prod." if key == "low" else fmt(p["value"], t["money"])
        if p.get("kind") == "today":
            p["text"] = f"{fmt(p['actual'], True)} do tej pory, prognoza ok. {fmt(forecast.rough(p['value']), True)}"
        elif p.get("forecast"):
            p["text"] = f"prognoza ok. {fmt(forecast.rough(p['value']), True)}"
        elif p.get("kind") == "before":
            p["text"] = "przed początkiem śledzenia"
        if p["partial"]:
            p["text"] += " (do tej pory)"
    return t | {"key": key, "days": days, "points": pts, "facts": facts, "note": note, "more": more}
