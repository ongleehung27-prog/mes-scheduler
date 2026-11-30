"""Build the process model (routes, step times, equipment capacity) from the MES
process-step Excel export. Writes model.json. Operator names are not included."""
import json
import re
import sys
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
SRC = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else "model.json"

EQ_NAMES = {
    "EQ-0007": "清洗 Clean",
    "EQ-0010": "激光 Laser (P1/P3P4)",
    "EQ-0012": "蒸发 Evaporation",
    "EQ-0013": "PVD 溅射 PVD",
    "EQ-0014": "ALD 原子层沉积",
    "EQ-0026": "P2 激光 P2 Laser",
    "EQ-0027": "激光切片 Slicing",
    "EQ-0028": "EL/PL 检测",
    "EQ-0060": "超声波喷涂 Spray",
    "EQ-0062": "静电喷涂 E-spray",
    "LAM": "合片/层压 Lamination",
}

df = pd.read_excel(SRC)
d = df.iloc[:, :15].copy()
d.columns = ["wo", "product", "kind", "process", "equip", "ndev", "util", "yield_", "load", "unload",
             "secs", "operator", "recipe", "ok", "abn"]
d["load"] = pd.to_datetime(d["load"], errors="coerce")
d["unload"] = pd.to_datetime(d["unload"], errors="coerce")
d["secs"] = pd.to_numeric(d["secs"], errors="coerce")
d["process"] = d["process"].astype(str).str.strip()
d["product"] = d["product"].astype(str).str.strip()
d = d.dropna(subset=["load", "unload", "secs"])


def eq_id(s):
    s = str(s)
    ids = re.findall(r"EQ-(\d{4})", s)
    if len(ids) == 1 and "," not in s:
        return "EQ-" + ids[0]
    return "LAM"


d["eq"] = d["equip"].map(eq_id)
d = d.sort_values(["wo", "load"])
d["pos"] = d.groupby("wo").cumcount() + 1

OPEN_H, CLOSE_H = 7, 23


def open_minutes(a, b):
    """Minutes between a and b that fall inside Mon-Fri 07:00-23:00."""
    total, day = 0.0, a.normalize()
    while day <= b:
        if day.dayofweek < 5:
            o = max(a, day + pd.Timedelta(hours=OPEN_H))
            c = min(b, day + pd.Timedelta(hours=CLOSE_H))
            if c > o:
                total += (c - o).total_seconds() / 60.0
        day += pd.Timedelta(days=1)
    return total


# working-time wait before each step (minutes of open time since the previous step finished)
d["prev_unload"] = d.groupby("wo")["unload"].shift()
d["wwait"] = [open_minutes(a, b) if pd.notna(a) and b >= a else np.nan for a, b in zip(d["prev_unload"], d["load"])]

# equipment capacity = typical batch size: 90th percentile of work orders on the machine at the same time
equipment = []
for eq, v in d.groupby("eq"):
    ev = sorted([(t, 1) for t in v["load"]] + [(t, -1) for t in v["unload"]])
    cur, last, segs = 0, None, []
    for t, x in ev:
        if last is not None and cur > 0:
            segs.append((cur, (t - last).total_seconds()))
        cur += x
        last = t
    segs.sort()
    tot = sum(s for _, s in segs) or 1.0
    acc, p90 = 0.0, 1
    for c, s in segs:
        acc += s
        if acc >= 0.9 * tot:
            p90 = c
            break
    union_h = sum(s for _, s in segs) / 3600.0
    equipment.append({
        "id": eq, "name": EQ_NAMES.get(eq, eq), "cap": int(max(1, p90)),
        "processes": sorted(v["process"].unique().tolist()),
        "busyH": round(union_h, 1),
    })

proc_hold = d.groupby("process")["wwait"].agg(lambda s: s.dropna().median() if s.notna().sum() >= 5 else np.nan)

products = []
for prod, v in d.groupby("product"):
    nsn = v["wo"].nunique()
    st = v.groupby("process").agg(
        n=("wo", "nunique"), pos=("pos", "median"),
        med=("secs", lambda s: float(s.median()) / 60), p90=("secs", lambda s: float(s.quantile(0.9)) / 60),
        hold=("wwait", lambda s: float(s.dropna().median()) if s.notna().sum() >= 5 else np.nan),
        eq=("eq", lambda s: s.mode().iat[0]))
    st = st[st["n"] >= max(1, 0.3 * nsn)]
    st = st[st["med"] >= 1.0]  # drop trivial steps (<1 min) that only create fake queues
    st = st.sort_values("pos")
    route = []
    for k, r in st.iterrows():
        h = r["hold"]
        if pd.isna(h):
            h = proc_hold.get(k, np.nan)
        if pd.isna(h):
            h = 30.0
        route.append({"p": k[:40], "e": r["eq"], "m": round(r["med"], 1), "m90": round(r["p90"], 1),
                      "h": round(float(h), 0)})
    products.append({"name": prod, "samples": int(nsn), "route": route})
products.sort(key=lambda p: -p["samples"])

# actual order-level numbers, used to check the simulator
o = d.groupby("wo").agg(first=("load", "min"), last=("unload", "max"), prod=("product", "first"),
                         proc_h=("secs", lambda s: s.sum() / 3600), steps=("process", "size"))
o["lead_h"] = (o["last"] - o["first"]).dt.total_seconds() / 3600
# The Excel times are local Singapore time (UTC+8): convert to true epoch milliseconds.
EPOCH = pd.Timestamp("1970-01-01")
hist = [{"wo": k, "product": r["prod"],
         "startMs": int((r["first"] - EPOCH).total_seconds() * 1000 - 8 * 3600 * 1000),
         "leadH": round(float(r["lead_h"]), 2)} for k, r in o.iterrows()]

model = {
    "source": "MES process-step export, %s to %s" % (d["load"].min().date(), d["load"].max().date()),
    "totals": {"workOrders": int(d["wo"].nunique()), "steps": int(len(d)), "products": len(products),
               "equipment": len(equipment)},
    "equipment": equipment,
    "products": products,
    "actual": {"medianLeadH": round(float(o["lead_h"].median()), 1),
               "medianProcessH": round(float(o["proc_h"].median()), 1)},
    "history": hist,
}
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(model, f, ensure_ascii=False, separators=(",", ":"))
print("model written:", OUT, "| products", len(products), "| equipment", len(equipment), "| history", len(hist))
for e in equipment:
    print("  %-8s cap=%-2d %s" % (e["id"], e["cap"], e["name"]))
for p in products[:2]:
    print(p["name"], [(s["p"][:12], s["e"], s["m"]) for s in p["route"]])
