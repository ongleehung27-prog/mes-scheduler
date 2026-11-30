"""Turn mes_work_orders.csv into schedule_input.csv for the scheduling simulator.

Reads the local CSV only. Customer fields are left out of the output.
Run (in the agent-office folder):   python mes_prepare.py
"""
import csv
import re
import statistics
import time
from bisect import bisect_right
from collections import defaultdict

IN_FILE = "mes_work_orders.csv"
OUT_FILE = "schedule_input.csv"

STATUS = {"已打印": "PRINTED", "生产中": "INPROD", "已完成": "DONE", "被中止": "ABORTED"}
TYPE_PRI = {"生产": 2, "打样": 3, "研发": 4}  # assumed priority by order type (1 = most urgent)


def to_ms(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def use_hours(text):
    """'4276分钟' -> hours. Default unit is minutes."""
    m = re.search(r"(\d+(?:\.\d+)?)", text or "")
    if not m:
        return None
    n = float(m.group(1))
    if "天" in text:
        return n * 24
    if "小时" in text:
        return n
    return n / 60.0


def main():
    now = int(time.time() * 1000)
    with open(IN_FILE, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    orders = []
    for r in rows:
        status = STATUS.get((r.get("orderSnStatusName") or "").strip())
        if not status:
            continue
        start, end = to_ms(r.get("startTime")), to_ms(r.get("endTime"))
        actual = use_hours(r.get("useTime"))
        if actual is None and start and end and end > start:
            actual = (end - start) / 3600000.0
        typ = (r.get("typeName") or "").strip()
        orders.append({
            "wo": (r.get("orderNumber") or "").strip(),
            "product": (r.get("productCode") or "").strip(),
            "name": (r.get("productName") or "").strip(),
            "qty": r.get("productionQuantity") or "",
            "actual": actual,
            "planned": to_ms(r.get("plannedProductionDate")),
            "start": start,
            "end": end,
            "status": status,
            "type": typ,
            "line": (r.get("lineCode") or "").strip(),
            "cur": (r.get("processName") or "").strip(),
            "pri": TYPE_PRI.get(typ, 3),
        })

    # Duration estimate: median actual hours of finished orders with the same product code.
    done = [o for o in orders if o["status"] == "DONE" and o["actual"] and o["actual"] > 0]
    by_product = defaultdict(list)
    for o in done:
        by_product[o["product"]].append(o["actual"])
    overall = statistics.median([o["actual"] for o in done]) if done else 24.0
    est_by_product = {p: statistics.median(v) for p, v in by_product.items() if len(v) >= 3}
    for o in orders:
        o["est"] = round(est_by_product.get(o["product"], overall), 1)

    cols = ["wo", "product", "productName", "qty", "estHours", "actualHours", "plannedMs",
            "startMs", "endMs", "status", "type", "line", "pri", "currentProcess"]
    with open(OUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
        f.write("#asofMs=%d\n" % now)
        w = csv.writer(f)
        w.writerow(cols)
        for o in orders:
            w.writerow([
                o["wo"], o["product"], o["name"], o["qty"], o["est"],
                "" if o["actual"] is None else round(o["actual"], 2),
                o["planned"] or "", o["start"] or "", o["end"] or "",
                o["status"], o["type"], o["line"], o["pri"], o["cur"],
            ])

    counts_by_status = defaultdict(int)
    for o in orders:
        counts_by_status[o["status"]] += 1
    print("Wrote %d orders to %s" % (len(orders), OUT_FILE))
    print("By status:", dict(counts_by_status))
    print("Products with >=3 finished orders (own estimate): %d of %d" % (
        len(est_by_product), len({o["product"] for o in orders})))
    print("Fallback estimate (median of all finished orders): %.1f hours" % overall)
    print("\nNext: open the simulator page and upload %s" % OUT_FILE)


if __name__ == "__main__":
    main()
