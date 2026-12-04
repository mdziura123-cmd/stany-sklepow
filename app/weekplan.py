"""Zbliżające się dostawy w wybranym tygodniu – zapowiedzi sklepu i prognoza z historii dostaw.

Źródła (od najpewniejszego):
1. zapowiedź na stronie produktu (tabela `announcements`, status „open”),
2. prognoza dla produktu, który dostaje towar regularnie: ostatnia dostawa + średni odstęp,
   ilość = typowa (mediana) dostawa; tylko gdy produkt nie ma otwartej zapowiedzi,
3. dni tygodnia, w które sklep zwykle przyjmuje większe dostawy (kalendarz dostaw).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from statistics import mean, median, pstdev

from . import config, db, stats

WEEKDAYS_FULL = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]
MIN_DELIVERIES = 3     # prognoza tylko dla produktów z co najmniej tylu dostawami
MAX_CV = 0.6           # i w miarę regularnymi odstępami (odchylenie / średnia)
MAX_GAP_DAYS = 120


def week_bounds(offset: int = 0) -> tuple[date, date]:
    today = config.today_date()
    start = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
    return start, start + timedelta(days=6)


def _forecasts(sid: int) -> dict[int, dict]:
    """Produkt → prognoza następnej dostawy z historii wykrytych dostaw."""
    hist = defaultdict(list)
    for r in db.conn().execute(
            """SELECT product_id, day, prev_ts, delta FROM changes
               WHERE shop_id=? AND kind='delivery' ORDER BY product_id, COALESCE(ts, day)""", (sid,)):
        hist[r["product_id"]].append((stats._arrival_day(r), r["delta"]))
    out = {}
    for pid, rows in hist.items():
        days = sorted({d for d, _ in rows})
        if len(days) < MIN_DELIVERIES:
            continue
        gaps = [(stats._d(b) - stats._d(a)).days for a, b in zip(days, days[1:])]
        gaps = [g for g in gaps if g > 0]
        if len(gaps) < MIN_DELIVERIES - 1:
            continue
        avg = mean(gaps)
        if avg <= 0 or avg > MAX_GAP_DAYS:
            continue
        cv = pstdev(gaps) / avg
        if cv > MAX_CV:
            continue
        nxt = stats._d(days[-1]) + timedelta(days=round(avg))
        out[pid] = {
            "date": nxt, "qty": median(q for _, q in rows), "avg_gap": avg, "cv": cv, "n": len(days),
            "last": days[-1], "confidence": "wysoka" if cv <= 0.25 and len(days) >= 4 else "średnia",
            "window": max(1, round(avg * cv)),   # ± dni
        }
    return out


def plan(shop: dict, offset: int = 0) -> dict:
    sid = shop["id"]
    c = db.conn()
    start, end = week_bounds(offset)
    today = config.today_date()
    days = db.shop_days(sid)
    sold, span = stats._avg_daily_sales(sid, days[-1]) if len(days) >= 2 else ({}, 1)
    meta = {r["id"]: r for r in c.execute(
        """SELECT p.id, p.name, p.code, p.category, p.url, p.cur_stock, p.cur_price, p.cur_status, p.brand,
                  (w.product_id IS NOT NULL) AS watched
           FROM products p LEFT JOIN watch w ON w.product_id = p.id
           WHERE p.shop_id=? AND p.gone_ts IS NULL""", (sid,))}

    # punktualność zapowiedzi (z rozliczonych zapowiedzi – ta sama logika co w „W drodze”)
    inc = stats.incoming_page(shop)
    punct = {"pct": inc.get("punct"), "median": inc.get("median_delay"), "n": inc.get("settled") or 0}

    items = []
    open_pids = set()
    for a in c.execute("SELECT * FROM announcements WHERE shop_id=? AND status='open' ORDER BY date", (sid,)):
        open_pids.add(a["product_id"])
        d = stats._d(a["date"])
        late = d < today
        if not (start <= d <= end) and not (late and offset == 0):
            continue
        items.append({"pid": a["product_id"], "date": max(d, today) if late else d, "orig_date": d,
                      "source": "late" if late else "announced", "qty": a["qty"], "shifts": a["shifts"]})

    for pid, f in _forecasts(sid).items():
        if pid in open_pids or pid not in meta:
            continue
        d = f["date"]
        overdue = d < today and (today - d).days <= max(3, f["window"]) and offset == 0
        if not (start <= d <= end) and not overdue:
            continue
        items.append({"pid": pid, "date": max(d, today) if overdue else d, "orig_date": d,
                      "source": "forecast_late" if overdue else "forecast", "qty": f["qty"], "f": f})

    rows = []
    for it in items:
        m = meta.get(it["pid"])
        if not m:
            continue
        avg = sold.get(it["pid"], 0) / span
        stock = m["cur_stock"] or 0
        until = (it["date"] - today).days
        left = stock / avg if avg > 0 else None
        if stock <= 0:
            cover = "empty"
        elif left is not None and left < until:
            cover = "short"
        else:
            cover = "ok"
        rows.append(dict(m) | it | {
            "product_id": it["pid"], "avg": avg, "days_left": left, "cover": cover,
            "value": (it["qty"] or 0) * (m["cur_price"] or 0), "weekday": it["date"].weekday(),
        })
    order = {"late": 0, "announced": 1, "forecast_late": 2, "forecast": 3}
    rows.sort(key=lambda r: (r["date"], order[r["source"]], -(r["value"] or 0)))

    by_day = []
    for i in range(7):
        d = start + timedelta(days=i)
        rs = [r for r in rows if r["date"] == d]
        brands = defaultdict(lambda: {"n": 0, "qty": 0.0})
        for r in rs:
            b = brands[r["brand"] or ""]
            b["n"] += 1
            b["qty"] += r["qty"] or 0
        brand_list = sorted(({"name": k, **v} for k, v in brands.items() if k), key=lambda x: (-x["n"], x["name"]))
        by_day.append({
            "brands": brand_list, "unknown_brand": brands[""]["n"] if "" in brands else 0,
            "date": d, "name": WEEKDAYS_FULL[i], "past": d < today, "today": d == today,
            "announced": sum(1 for r in rs if r["source"] in ("announced", "late")),
            "forecast": sum(1 for r in rs if r["source"].startswith("forecast")),
            "qty": sum(r["qty"] or 0 for r in rs), "value": sum(r["value"] for r in rs),
        })
    mx = max([d["announced"] + d["forecast"] for d in by_day] + [1])
    for d in by_day:
        n = d["announced"] + d["forecast"]
        d["level"] = 0 if not n else min(4, 1 + int(3 * n / mx))

    cal = stats.delivery_calendar(shop) or {}
    wd = cal.get("weekdays") or []
    tot = sum(w["count"] for w in wd) or 0
    usual = [w for w in wd if tot and w["count"] >= max(2, 0.2 * tot)]
    shop_next = stats._d(cal["next"]) if cal.get("next") else None

    def cnt(*src):
        return sum(1 for r in rows if r["source"] in src)

    # stały kolor dla każdego producenta w tym tygodniu (najczęstsi dostają pierwsze kolory)
    totals = defaultdict(int)
    for r in rows:
        if r["brand"]:
            totals[r["brand"]] += 1
    palette = {b: i % 8 for i, b in enumerate(sorted(totals, key=lambda b: (-totals[b], b)))}
    for d in by_day:
        for b in d["brands"]:
            b["color"] = palette[b["name"]]
    return {
        "start": start, "end": end, "offset": offset, "rows": rows, "by_day": by_day,
        "brands": [{"name": b, "n": totals[b], "color": palette[b]} for b in sorted(totals, key=lambda b: (-totals[b], b))],
        "n_no_brand": sum(1 for r in rows if not r["brand"]),
        "n_announced": cnt("announced"), "n_late": cnt("late"),
        "n_forecast": cnt("forecast", "forecast_late"),
        "qty": sum(r["qty"] or 0 for r in rows), "value": sum(r["value"] for r in rows),
        "n_short": sum(1 for r in rows if r["cover"] in ("short", "empty")),
        "usual_days": [w["full"] for w in usual],
        "shop_next": shop_next if shop_next and start <= shop_next <= end else None,
        "punct": punct, "has_history": bool(cal),
    }
