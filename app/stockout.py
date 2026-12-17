"""Braki towaru: okresy ze stanem 0 i szacunek sprzedaży utraconej w tym czasie.

Szacunek = zwykła sprzedaż dzienna produktu (gdy był na stanie, do 60 dni przed brakiem) × czas bez towaru.
Zasady, żeby nie zawyżać:
- czas bez towaru liczy się tylko między pierwszym a ostatnim odczytem ze stanem 0,
- potrzeba co najmniej 7 dni na stanie i 3 sprzedaży; inaczej brak szacunku,
- jednorazowe duże zamówienia są przycinane do 4× typowej sprzedaży produktu,
- dni tygodnia mają wagi z całego sklepu (brak w niedzielę kosztuje mniej niż we wtorek).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import median

from . import db, stats

WINDOW_DAYS = 60
MIN_STOCK_DAYS = 7
MIN_SALES = 3
CAP = 4

_CACHE: dict = {}


def _dt(ts: str) -> datetime:
    return datetime.fromisoformat(ts if len(ts) > 10 else ts + " 12:00")


class Calendar:
    """Zamienia odcinek czasu na „dni sprzedaży” z wagą dnia tygodnia (średnia waga = 1)."""

    def __init__(self, sid: int, days: list[str]):
        self.w = self._weights(sid, days)
        self.base = date.fromisoformat(days[0]) - timedelta(days=7) if days else date(2020, 1, 1)

    @staticmethod
    def _weights(sid: int, days: list[str]) -> list[float]:
        n = [0] * 7
        known = set(days)
        full = [d for d in days if stats._shift(d, -1) in known][:-1]   # ostatni dzień może jeszcze trwać
        cnt = {r[0]: r[1] for r in db.conn().execute(
            "SELECT day, COUNT(*) FROM changes WHERE shop_id=? AND kind='sale' GROUP BY day", (sid,))}
        s = [0.0] * 7
        for d in full:
            i = date.fromisoformat(d).weekday()
            n[i] += 1
            s[i] += cnt.get(d, 0)
        if min(n) < 2 or not sum(s):
            return [1.0] * 7
        avg = [a / b for a, b in zip(s, n)]
        m = sum(avg) / 7
        return [a / m for a in avg]

    def _pos(self, t: datetime) -> float:
        k = (t.date() - self.base).days
        weeks, rest = divmod(k, 7)
        wd = self.base.weekday()
        whole = weeks * 7.0 + sum(self.w[(wd + i) % 7] for i in range(rest))
        return whole + self.w[t.weekday()] * (t.hour * 60 + t.minute) / 1440

    def between(self, a: datetime, b: datetime) -> float:
        return max(0.0, self._pos(b) - self._pos(a)) if b > a else 0.0


def _rate(cal: Calendar, first: datetime, start: datetime, sales: list[tuple], gaps: list[tuple]) -> float | None:
    """Sprzedaż na „dzień sprzedaży” przed brakiem, gdy towar był na stanie."""
    lo = max(first, start - timedelta(days=WINDOW_DAYS))
    in_stock = cal.between(lo, start)
    raw = (start - lo).total_seconds() / 86400
    for a, b in gaps:
        a, b = max(a, lo), min(b, start)
        if b > a:
            in_stock -= cal.between(a, b)
            raw -= (b - a).total_seconds() / 86400
    q = [x for t, x in sales if lo < t <= start]
    if raw < MIN_STOCK_DAYS or len(q) < MIN_SALES or in_stock <= 0:
        return None
    cap = CAP * median(q)
    return sum(min(x, cap) for x in q) / in_stock


def episodes(sid: int) -> dict:
    """Wszystkie okresy bez towaru w sklepie (z całej historii); pamiętane do następnej zmiany danych."""
    rev = db.data_rev()
    hit = _CACHE.get(sid)
    if hit and hit[0] == rev:
        return hit[1]
    c = db.conn()
    cal = Calendar(sid, db.shop_days(sid))
    prods = {r["id"]: r for r in c.execute(
        """SELECT * FROM products WHERE shop_id=? AND id IN
             (SELECT product_id FROM changes WHERE shop_id=? AND stock<=0 AND prev_stock>0 AND kind<>'correction')""",
        (sid, sid))}
    by = defaultdict(list)
    for r in c.execute(
            """SELECT product_id, day, prev_day, ts, prev_ts, prev_stock, stock, delta, price, prev_price, kind
               FROM changes WHERE shop_id=? AND kind<>'correction' AND stock IS NOT NULL AND prev_stock IS NOT NULL
               ORDER BY product_id, COALESCE(ts, day), id""", (sid,)):
        if r["product_id"] in prods:
            by[r["product_id"]].append(r)
    out = []
    for pid, rows in by.items():
        p = prods[pid]
        first = _dt(p["first_ts"] or p["first_seen"])
        sales = [(_dt(r["ts"] or r["day"]), -r["delta"]) for r in rows if r["kind"] == "sale"]
        gaps, cur = [], None
        # produkt, który był bez towaru już przy pierwszym odczycie: ten czas nie jest „na stanie”
        if rows[0]["prev_stock"] <= 0:
            first = _dt(rows[0]["ts"] or rows[0]["day"])
        for r in rows:
            if r["stock"] <= 0 < r["prev_stock"] and cur is None:
                start = _dt(r["ts"] or r["day"])
                price = r["price"] or r["prev_price"] or p["cur_price"] or 0
                cur = {"pid": pid, "start": start, "price": price, "rate": _rate(cal, first, start, sales, gaps)}
            elif r["stock"] > 0 and cur is not None:
                end = _dt(r["prev_ts"] or r["prev_day"])
                gaps.append((cur["start"], _dt(r["ts"] or r["day"])))
                if end > cur["start"]:
                    out.append(cur | {"end": end, "open": False})
                cur = None
        if cur is not None:
            end = max(cur["start"], _dt(p["cur_ts"] or p["last_seen"]))   # po zniknięciu z oferty już nie liczymy
            out.append(cur | {"end": end, "open": not p["gone_ts"]})
    res = {"episodes": out, "products": prods, "cal": cal}
    _CACHE[sid] = (rev, res)
    return res


def report(shop: dict, period: str = "30") -> dict:
    sid = shop["id"]
    rg = stats.Range(sid, period)
    out = {"range": rg, "enough": rg.enough, "rows": [], "value": 0.0, "units": 0.0, "now_n": 0, "now_daily": 0.0,
           "no_date_n": 0, "unknown": 0, "share": None}
    if not rg.enough:
        return out
    data = episodes(sid)
    cal, prods = data["cal"], data["products"]
    lo = _dt(rg.start + " 00:00")
    today = stats.config.today()
    by: dict[int, dict] = {}
    unknown = set()
    for e in data["episodes"]:
        if e["end"] < lo:
            continue
        if e["rate"] is None:
            unknown.add(e["pid"])
            continue
        a = max(e["start"], lo)
        units = e["rate"] * cal.between(a, e["end"])
        r = by.setdefault(e["pid"], {"units": 0.0, "value": 0.0, "days": 0.0, "n": 0, "open": False, "since": None})
        r["units"] += units
        r["value"] += units * e["price"]
        r["days"] += (e["end"] - a).total_seconds() / 86400
        r["n"] += 1
        r["rate"], r["price"], r["last_end"] = e["rate"], e["price"], e["end"].date().isoformat()
        if e["open"]:
            r["open"], r["since"] = True, e["start"].date().isoformat()
    # najbliższa otwarta zapowiedź – te same dane co w zakładce „W drodze”
    coming = {}
    for a in db.conn().execute("""SELECT product_id, date, qty FROM announcements
                                  WHERE shop_id=? AND status='open' ORDER BY date DESC""", (sid,)):
        coming[a["product_id"]] = (a["date"], a["qty"])
    rows = []
    for pid, r in by.items():
        p = prods[pid]
        nxt, qty = coming.get(pid, (None, None)) if r["open"] else (None, None)
        rows.append(r | {"id": pid, "name": p["name"], "code": p["code"], "category": p["category"],
                         "next_date": nxt, "next_qty": qty,
                         "late": bool(nxt and nxt < today), "gone": bool(p["gone_ts"]),
                         "on_request": p["cur_status"] == "on_request", "daily_value": r["rate"] * r["price"]})
    rows.sort(key=lambda x: (-x["value"], -x["daily_value"], x["name"]))
    now = [r for r in rows if r["open"]]
    value = sum(r["value"] for r in rows)
    sold = stats._totals(stats.changes(sid, rg.start, rg.end))["value"]
    out.update(rows=rows, value=value, units=sum(r["units"] for r in rows), now_n=len(now),
               now_daily=sum(r["daily_value"] for r in now), no_date_n=sum(1 for r in now if not r["next_date"]),
               unknown=len(unknown - set(by)), share=100 * value / (value + sold) if value + sold else None)
    return out
