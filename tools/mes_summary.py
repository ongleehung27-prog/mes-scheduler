"""Summarize mes_work_orders.csv so we can map columns to the scheduler.
Reads the local CSV only. Prints counts and a few sample rows (no customer fields).
Run:  python mes_summary.py
"""
import csv
import statistics
from collections import Counter

FILE = "mes_work_orders.csv"
SAMPLE_COLS = ["orderNumber", "productCode", "productionQuantity", "plannedProductionDate",
               "lineCode", "orderSnStatusName", "processName", "useTime", "conductTime",
               "estimateNum", "yield", "startTime", "endTime"]

with open(FILE, encoding="utf-8-sig", newline="") as f:
    rows = list(csv.DictReader(f))

print("Rows:", len(rows))


def top(col, n=12):
    c = Counter((r.get(col) or "(empty)") for r in rows)
    print("\n%s (top %d of %d distinct):" % (col, n, len(c)))
    for k, v in c.most_common(n):
        print("  %-30s %d" % (k[:30], v))


for col in ("orderSnStatusName", "typeName", "lineCode", "processName", "productType"):
    top(col)


def numstats(col):
    vals = []
    for r in rows:
        try:
            vals.append(float(r.get(col, "")))
        except ValueError:
            pass
    if vals:
        print("%-22s n=%d  min=%g  median=%g  max=%g" % (col, len(vals), min(vals), statistics.median(vals), max(vals)))
    else:
        print("%-22s no numeric values" % col)


print("\nNumeric columns:")
for col in ("productionQuantity", "useTime", "conductTime", "estimateNum", "yield"):
    numstats(col)

print("\nDate columns (smallest / largest as text):")
for col in ("orderDate", "plannedProductionDate", "startTime", "endTime"):
    vals = sorted(r.get(col) for r in rows if r.get(col))
    print("%-22s %s  ...  %s   (filled: %d)" % (col, vals[0] if vals else "-", vals[-1] if vals else "-", len(vals)))

print("\nOne sample row per status:")
seen = set()
for r in rows:
    s = r.get("orderSnStatusName") or "(empty)"
    if s in seen:
        continue
    seen.add(s)
    print("\n[%s]" % s)
    for c in SAMPLE_COLS:
        print("  %-22s %s" % (c, r.get(c)))
    if len(seen) >= 6:
        break
