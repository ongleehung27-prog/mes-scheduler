"""Quantitative comparison between:
  - Baseline: Original Custom Step Times (no daily startup/shutdown prep)
  - CT3 Dynamic (Process Only): CT3 3-tier dynamic process times (WO -> Product -> Global)
  - CT3 Dynamic (Full = Process + Daily Power Prep): CT3 dynamic process times + daily startup/shutdown prep

Mirrors both Page 1 (multi-day discrete-event simulation) and Page 2 (night + day shift smartAutoPlan)
using live mes_data.json and ct3_standard_times.json.
"""
from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TZ8 = timezone(timedelta(hours=8))

# Original custom baseline model (exact match to M0 in index.html)
M0_EQUIPMENT = {
    "EQ-0010": 1, "EQ-0007": 6, "EQ-0013": 5, "EQ-0060": 5, "EQ-0062": 2,
    "EQ-0012": 5, "EQ-0014": 5, "EQ-0026": 1, "LAM": 5, "EQ-0027": 1, "EQ-0028": 1,
}

M0_PRODUCTS = {
    "210*105 mm": [
        {"p": "P1 Laser", "e": "EQ-0010", "m": 6, "h": 104, "batch": False, "linkPrev": False},
        {"p": "Post P1 clean", "e": "EQ-0007", "m": 15, "h": 515, "batch": False, "linkPrev": False},
        {"p": "NiO2", "e": "EQ-0013", "m": 38, "h": 0, "batch": True, "linkPrev": True},
        {"p": "超声波喷涂 Spray", "e": "EQ-0060", "m": 11, "h": 131, "batch": False, "linkPrev": False},
        {"p": "PVK--蒸发制备", "e": "EQ-0012", "m": 131, "h": 466, "batch": True, "linkPrev": False},
        {"p": "C60--evaporation", "e": "EQ-0012", "m": 47, "h": 244, "batch": True, "linkPrev": False},
        {"p": "SnO2-ALD制备", "e": "EQ-0014", "m": 110, "h": 13, "batch": True, "linkPrev": False},
        {"p": "P2激光划线", "e": "EQ-0026", "m": 16, "h": 49, "batch": False, "linkPrev": False},
        {"p": "ITO--PVD", "e": "EQ-0013", "m": 29, "h": 0, "batch": True, "linkPrev": True},
        {"p": "Ni --- PVD", "e": "EQ-0013", "m": 16, "h": 0, "batch": True, "linkPrev": True},
        {"p": "P3+P4 laser", "e": "EQ-0010", "m": 9, "h": 52, "batch": False, "linkPrev": False},
        {"p": "合片封装/层压", "e": "LAM", "m": 16, "h": 0, "batch": False, "linkPrev": True},
    ],
    "210*105 mm 玻璃": [
        {"p": "P1 Laser", "e": "EQ-0010", "m": 6, "h": 62, "batch": False, "linkPrev": False},
        {"p": "Post P1 clean", "e": "EQ-0007", "m": 12, "h": 1070, "batch": False, "linkPrev": False},
        {"p": "NiO2", "e": "EQ-0013", "m": 36, "h": 0, "batch": True, "linkPrev": True},
        {"p": "超声波喷涂 Spray", "e": "EQ-0060", "m": 26, "h": 888, "batch": False, "linkPrev": False},
        {"p": "PVK--静电喷涂", "e": "EQ-0062", "m": 82, "h": 243, "batch": False, "linkPrev": False},
        {"p": "C60--evaporation", "e": "EQ-0012", "m": 48, "h": 281, "batch": True, "linkPrev": False},
        {"p": "SnO2-ALD制备", "e": "EQ-0014", "m": 106, "h": 124, "batch": True, "linkPrev": False},
        {"p": "P2激光划线", "e": "EQ-0026", "m": 19, "h": 112, "batch": False, "linkPrev": False},
        {"p": "ITO--PVD", "e": "EQ-0013", "m": 28, "h": 0, "batch": True, "linkPrev": True},
        {"p": "Ni --- PVD", "e": "EQ-0013", "m": 12, "h": 0, "batch": True, "linkPrev": True},
        {"p": "P3+P4 laser", "e": "EQ-0010", "m": 8, "h": 66, "batch": False, "linkPrev": False},
        {"p": "合片封装/层压", "e": "LAM", "m": 15, "h": 0, "batch": False, "linkPrev": True},
    ],
}

OPEN_H = 7
CLOSE_H = 23
WORK_DAYS = [0, 1, 1, 1, 1, 1, 0]  # Mon-Fri


def lookup_ct3(ct3: dict, step: str, prod: str | None = None, wo: str | None = None) -> dict | None:
    pt = ct3.get("processTimes", {})
    s = (step or "").strip()
    if wo and wo in pt.get("byWorkOrder", {}):
        if s in pt["byWorkOrder"][wo]:
            return pt["byWorkOrder"][wo][s]
    if prod and prod in pt.get("byProduct", {}):
        if s in pt["byProduct"][prod]:
            return pt["byProduct"][prod][s]
    if s in pt.get("byStep", {}):
        return pt["byStep"][s]
    return None


def next_open(t: float, dow0: int) -> float:
    d = int(math.floor(t / 1440.0))
    for _ in range(500):
        if WORK_DAYS[(dow0 + d) % 7]:
            o = d * 1440 + OPEN_H * 60
            c = d * 1440 + CLOSE_H * 60
            if t < o:
                return float(o)
            if t < c:
                return float(t)
        d += 1
        t = float(d * 1440)
    return float(t)


def get_eff_prep(eq_id: str, eq_daily_prep: dict) -> tuple[float, float, dict | None]:
    info = eq_daily_prep.get(eq_id)
    if not info:
        return 0.0, 0.0, None
    shift_len = (CLOSE_H - OPEN_H) * 60
    st = max(0.0, float(info.get("startupMin") or 0.0))
    sd = max(0.0, float(info.get("shutdownMin") or 0.0))
    if st + sd > shift_len - 60:
        scale = max(0.0, shift_len - 60) / max(1.0, st + sd)
        st = round(st * scale, 1)
        sd = round(sd * scale, 1)
    return st, sd, info


def next_open_for_chain(t: float, chain_min: float, eq_id: str, eq_daily_prep: dict, dow0: int) -> float:
    shift_len = (CLOSE_H - OPEN_H) * 60
    st, sd, _ = get_eff_prep(eq_id, eq_daily_prep)
    usable = max(30.0, shift_len - st - sd)
    for _ in range(500):
        t = next_open(t, dow0)
        d = int(math.floor(t / 1440.0))
        o = d * 1440 + OPEN_H * 60 + st
        c = d * 1440 + CLOSE_H * 60 - sd
        if t < o:
            t = o
        if chain_min >= usable or t + chain_min <= c + 1e-6:
            return float(t)
        t = float(d * 1440 + CLOSE_H * 60)
    return float(t)


def add_open(t: float, m: float, dow0: int) -> float:
    t = next_open(t, dow0)
    for _ in range(2000):
        if m <= 0:
            break
        d = int(math.floor(t / 1440.0))
        c = d * 1440 + CLOSE_H * 60
        room = c - t
        if m <= room:
            return t + m
        m -= room
        t = next_open(float(c), dow0)
    return t


def linked_chain_dur(route: list[dict], idx: int) -> float:
    d = max(1.0, float(route[idx]["m"]))
    for k in range(idx + 1, len(route)):
        if not route[k].get("linkPrev"):
            break
        d += max(1.0, float(route[k]["m"]))
    return d


def simulate_page1(orders: list[dict], asof_ms: int, ct3: dict, mode: str, include_daily_prep: bool) -> dict:
    # Start date = Monday of current week (matching index.html init())
    dt_now = datetime.fromtimestamp(asof_ms / 1000.0, tz=TZ8)
    monday = dt_now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=dt_now.weekday())
    t0_ms = int(monday.timestamp() * 1000)
    dow0 = (monday.weekday() + 1) % 7  # JS getUTCDay(): Sun=0, Mon=1

    eq_daily_prep = ct3["dailyEquipmentPrep"]["bySimEq"] if include_daily_prep else {}

    jobs = []
    for rec in orders:
        st_name = rec.get("status")
        if st_name not in ("PRINTED", "INPROD"):
            continue
        wo = (rec.get("wo") or "").strip()
        if not wo:
            continue
        erp = wo.rsplit("-", 1)[0] if "-" in wo and wo.rsplit("-", 1)[1].isdigit() else wo
        pname = (rec.get("productName") or "").strip()
        base_route = M0_PRODUCTS.get(pname, M0_PRODUCTS["210*105 mm"])
        route = []
        for r in base_route:
            rc = dict(r)
            if mode == "ct3":
                hit = lookup_ct3(ct3, rc["p"], pname, wo)
                if hit and hit.get("totalMin"):
                    rc["m"] = max(1.0, round(float(hit["totalMin"]), 1))
                    rc["_src"] = hit.get("scope", "ct3")
                else:
                    rc["_src"] = "custom_fallback"
            else:
                rc["_src"] = "custom"
            route.append(rc)

        cp = (rec.get("currentProcess") or "").strip()
        step0 = 0
        if st_name == "INPROD" and cp:
            for k, r in enumerate(route):
                a = r["p"][:6]
                if a in cp or cp[:6] in r["p"]:
                    step0 = k
                    break

        planned = int(rec.get("plannedMs") or 0)
        rel_ms = asof_ms if st_name == "INPROD" else max(planned or asof_ms, asof_ms)
        due_ms = (planned or rel_ms) + 5 * 86400 * 1000
        jobs.append({
            "erp": erp,
            "wo": wo,
            "product": pname,
            "route": route,
            "rel": max(0.0, (rel_ms - t0_ms) / 60000.0),
            "due": (due_ms - t0_ms) / 60000.0,
            "pri": int(rec.get("pri") or 2),
            "startStep": step0,
        })

    caps = dict(M0_EQUIPMENT)
    slots = {k: [0.0] * max(1, v) for k, v in caps.items()}
    st = [
        {"j": j, "i": i, "step": j["startStep"], "ready": j["rel"], "done": len(j["route"]) <= j["startStep"], "segs": [], "comp": j["rel"]}
        for i, j in enumerate(jobs)
    ]
    left = sum(1 for s in st if not s["done"])
    eq_active_days: dict[str, dict[int, dict]] = defaultdict(dict)
    eq_proc_min: dict[str, float] = defaultdict(float)
    eq_runs: dict[str, int] = defaultdict(int)

    batch_seq = 0
    guard = 0
    while left > 0 and guard < 3000000:
        guard += 1
        cand: dict[str, float] = {}
        for s in st:
            if s["done"]:
                continue
            e = s["j"]["route"][s["step"]]["e"]
            if e not in cand or s["ready"] < cand[e]:
                cand[e] = s["ready"]
        best_e, best_t = None, float("inf")
        for e, rdy in cand.items():
            t = next_open_for_chain(max(min(slots[e]), rdy), 1.0, e, eq_daily_prep, dow0)
            if t < best_t:
                best_t, best_e = t, e

        pick, pv = None, None
        for c in st:
            if c["done"] or c["j"]["route"][c["step"]]["e"] != best_e or c["ready"] > best_t:
                continue
            v = (c["j"]["due"], c["i"])
            if pick is None or v < pv:
                pick, pv = c, v

        stp = pick["j"]["route"][pick["step"]]
        dur = max(1.0, float(stp["m"]))
        chain_dur = linked_chain_dur(pick["j"]["route"], pick["step"])
        start_t = next_open_for_chain(best_t, chain_dur, best_e, eq_daily_prep, dow0)

        if stp.get("batch"):
            batch_cap = max(5, caps.get(best_e, 5))
            group = [pick]
            for c2 in st:
                if len(group) >= batch_cap:
                    break
                if c2 is pick or c2["done"]:
                    continue
                stp2 = c2["j"]["route"][c2["step"]]
                if stp2["p"] == stp["p"] and stp2["e"] == best_e and c2["ready"] <= start_t + 1e-6:
                    group.append(c2)
            erp_pending = [
                c3 for c3 in st
                if not c3["done"] and c3 not in group
                and c3["j"]["erp"] == pick["j"]["erp"]
                and c3["j"]["route"][c3["step"]]["p"] == stp["p"]
                and c3["ready"] <= start_t + 120
            ]
            erp_pending.sort(key=lambda x: x["ready"])
            for c3 in erp_pending:
                if len(group) < batch_cap:
                    group.append(c3)
                    if c3["ready"] > start_t:
                        start_t = next_open_for_chain(c3["ready"], chain_dur, best_e, eq_daily_prep, dow0)

            end_t = start_t + dur
            batch_seq += 1
            bid = f"B{batch_seq}"
            slots[best_e][0] = end_t
            d_idx = int(math.floor(start_t / 1440.0))
            rec_d = eq_active_days[best_e].setdefault(d_idx, {"firstStart": start_t, "lastEnd": end_t, "runs": 0})
            rec_d["firstStart"] = min(rec_d["firstStart"], start_t)
            rec_d["lastEnd"] = max(rec_d["lastEnd"], end_t)
            rec_d["runs"] += 1
            eq_proc_min[best_e] += dur
            eq_runs[best_e] += 1

            for mem in group:
                ms = mem["j"]["route"][mem["step"]]
                mem["segs"].append({"e": best_e, "s": start_t, "t": end_t, "p": ms["p"], "batch": True, "batchId": bid})
                mem["step"] += 1
                if mem["step"] < len(mem["j"]["route"]):
                    nx = mem["j"]["route"][mem["step"]]
                    mem["ready"] = end_t if nx.get("linkPrev") else add_open(end_t, nx.get("h", 30), dow0)
                mem["comp"] = end_t
                if mem["step"] >= len(mem["j"]["route"]):
                    mem["done"] = True
                    left -= 1
        else:
            arr = slots[best_e]
            si = -1
            for k, v in enumerate(arr):
                if v <= start_t and (si < 0 or v > arr[si]):
                    si = k
            if si < 0:
                si = 0
            end_t = start_t + dur
            arr[si] = end_t
            d_idx = int(math.floor(start_t / 1440.0))
            rec_d = eq_active_days[best_e].setdefault(d_idx, {"firstStart": start_t, "lastEnd": end_t, "runs": 0})
            rec_d["firstStart"] = min(rec_d["firstStart"], start_t)
            rec_d["lastEnd"] = max(rec_d["lastEnd"], end_t)
            rec_d["runs"] += 1
            eq_proc_min[best_e] += dur
            eq_runs[best_e] += 1

            pick["segs"].append({"e": best_e, "s": start_t, "t": end_t, "p": stp["p"], "batch": False})
            pick["step"] += 1
            if pick["step"] < len(pick["j"]["route"]):
                nx = pick["j"]["route"][pick["step"]]
                pick["ready"] = end_t if nx.get("linkPrev") else add_open(end_t, nx.get("h", 30), dow0)
            pick["comp"] = end_t
            if pick["step"] >= len(pick["j"]["route"]):
                pick["done"] = True
                left -= 1

    # Daily power prep summary
    prep_by_eq = {}
    tot_startup = 0.0
    tot_shutdown = 0.0
    active_eq_days = 0
    for eq_id, dmap in eq_active_days.items():
        st_m, sd_m, info = get_eff_prep(eq_id, eq_daily_prep)
        if st_m + sd_m > 0:
            days = len(dmap)
            active_eq_days += days
            tot_startup += st_m * days
            tot_shutdown += sd_m * days
            prep_by_eq[eq_id] = {
                "ct3Id": info["ct3Id"],
                "name": info["name"],
                "days": days,
                "dailyStartup": st_m,
                "dailyShutdown": sd_m,
                "totalStartup": round(st_m * days, 1),
                "totalShutdown": round(sd_m * days, 1),
                "totalPrep": round((st_m + sd_m) * days, 1),
            }

    makespan = max((s["comp"] for s in st if s["segs"]), default=0.0)
    first = min((s["segs"][0]["s"] for s in st if s["segs"]), default=0.0)
    leads = [s["comp"] - s["j"]["rel"] for s in st if s["segs"]]
    by_erp = {}
    for s in st:
        e = s["j"]["erp"]
        cur = by_erp.get(e)
        late = s["comp"] > s["j"]["due"] + 1e-6
        if cur is None:
            by_erp[e] = {"erp": e, "product": s["j"]["product"], "comp": s["comp"], "due": s["j"]["due"], "late": late, "pcs": 1}
        else:
            cur["comp"] = max(cur["comp"], s["comp"])
            cur["late"] = cur["late"] or late
            cur["pcs"] += 1

    def fmt_ts(m: float) -> str:
        dt = datetime.fromtimestamp((t0_ms + m * 60000) / 1000.0, tz=TZ8)
        return dt.strftime("%m-%d %H:%M")

    return {
        "t0_ms": t0_ms,
        "makespan": round(makespan, 1),
        "makespan_str": fmt_ts(makespan),
        "span_days": round((makespan - first) / 1440.0, 2),
        "avg_lead_h": round((sum(leads) / len(leads)) / 60.0, 2) if leads else 0.0,
        "proc_machine_min": round(sum(eq_proc_min.values()), 1),
        "prep_startup_min": round(tot_startup, 1),
        "prep_shutdown_min": round(tot_shutdown, 1),
        "prep_total_min": round(tot_startup + tot_shutdown, 1),
        "total_machine_min": round(sum(eq_proc_min.values()) + tot_startup + tot_shutdown, 1),
        "batch_runs": batch_seq,
        "late_erps": sum(1 for v in by_erp.values() if v["late"]),
        "total_erps": len(by_erp),
        "eq_proc_min": {k: round(v, 1) for k, v in eq_proc_min.items()},
        "eq_runs": dict(eq_runs),
        "eq_days": {k: len(v) for k, v in eq_active_days.items()},
        "prep_by_eq": prep_by_eq,
        "by_erp": {k: {**v, "comp_str": fmt_ts(v["comp"])} for k, v in by_erp.items()},
    }


def simulate_page2_shifts(ct3: dict, mode: str, include_daily_prep: bool) -> dict:
    """Simulate a typical full CT3 operating day (Night Shift 17:30/19:00 + Day Shift 07:00/08:30)
    mirroring Page 2's real active WIP workload (from live mes_data.json):
      - Night shift:
          * C60 + ALD furnace 1 (ZJ15-01,02,04,05, 4 pcs, start 17:30) -> P2
          * C60 furnace 2 (GX171-01, 1 pc)
          * C60 furnace 3 (YY21-01,02,03, 3 pcs)
          * P2 (XL7-01, 1 pc)
          * P1 (ZJ16-01..05, 5 pcs; YY23-01..02, 2 pcs)
      - Day shift:
          * PVK-蒸发 (GX169-01..05, 5 pcs, start 07:00)
          * PVK-静电喷涂 (YY22-01..03, 3 pcs, start 08:30)
          * ALD furnace 1 (GX171-01, 1 pc) & ALD furnace 2 (YY21-01..03, 3 pcs)
          * NiO2 (ZJ16-01..05, 5 pcs) + ITO+Ni (ZJ15-03, 1 pc; XL7-01, 1 pc)
          * P3P4 + Encap (ZJ15-03, 1 pc)
    """
    board_prep = ct3["dailyEquipmentPrep"]["byBoardEq"] if include_daily_prep else {}

    def step_dur(step: str, pcs: int, prod: str, batch: bool = False) -> int:
        if mode == "ct3":
            rec = lookup_ct3(ct3, step, prod, None)
            if rec and rec.get("totalMin"):
                if batch:
                    return max(1, round(rec["totalMin"]))
                if rec.get("avgPcs", 1.0) > 1.25 and rec.get("perPieceMin"):
                    return max(1, round(max(rec["totalMin"], rec["perPieceMin"] * pcs)))
                return max(1, round(rec["totalMin"] * pcs))
        custom_map = {
            "C60--evaporation": (47, True),
            "PVK--蒸发设备制备": (131, True),
            "SnO2-ALD制备": (110, True),
            "NiO2": (36, True),
            "ITO--PVD": (28, True),
            "Ni --- PVD": (16, True),
            "P1 Laser": (6, False),
            "P2激光划线": (15, False),
            "P3+P4  laser scribing": (8, False),
            "超声波喷涂 Ultrasonic Spraying Process": (15, False),
            "PVK--静电喷涂": (82, False),
            "Post P1 clean": (12, False),
            "合片封装 + 层压机合片 (300)": (16, False),
        }
        d, is_b = custom_map.get(step, (20, batch))
        return round(d) if (is_b or batch) else round(d * pcs)

    night_tasks = [
        {"wo": "ZJ15-01,02,04,05", "prod": "Guoxiao/ZJ", "eq": "蒸发", "proc": "C60", "step": "C60--evaporation", "pcs": 4, "batch": True, "pin": 17 * 60 + 30},
        {"wo": "ZJ15-01,02,04,05", "prod": "Guoxiao/ZJ", "eq": "ALD", "proc": "ALD", "step": "SnO2-ALD制备", "pcs": 4, "batch": True, "pin": None},
        {"wo": "ZJ15-01,02,04,05", "prod": "Guoxiao/ZJ", "eq": "E23", "proc": "P2", "step": "P2激光划线", "pcs": 4, "batch": False, "pin": None},
        {"wo": "GX171-01", "prod": "R023-600*600干法", "eq": "蒸发", "proc": "C60", "step": "C60--evaporation", "pcs": 1, "batch": True, "pin": 17 * 60 + 30},
        {"wo": "YY21-01..03", "prod": "YangYing", "eq": "蒸发", "proc": "C60", "step": "C60--evaporation", "pcs": 3, "batch": True, "pin": 17 * 60 + 30},
        {"wo": "XL7-01", "prod": "ALL-PVSK", "eq": "E23", "proc": "P2", "step": "P2激光划线", "pcs": 1, "batch": False, "pin": 19 * 60},
        {"wo": "ZJ16-01..05", "prod": "Guoxiao/ZJ", "eq": "E13", "proc": "P1", "step": "P1 Laser", "pcs": 5, "batch": False, "pin": 19 * 60},
        {"wo": "YY23-01..02", "prod": "YangYing", "eq": "E13", "proc": "P1", "step": "P1 Laser", "pcs": 2, "batch": False, "pin": 19 * 60},
    ]

    day_tasks = [
        {"wo": "GX169-01..05", "prod": "Guoxiao/ZJ", "eq": "蒸发", "proc": "PVK-蒸发", "step": "PVK--蒸发设备制备", "pcs": 5, "batch": True, "pin": 7 * 60},
        {"wo": "GX172-01", "prod": "R023-600*600干法", "eq": "蒸发", "proc": "PVK-蒸发", "step": "PVK--蒸发设备制备", "pcs": 1, "batch": True, "pin": 7 * 60},
        {"wo": "YY22-01..03", "prod": "YangYing", "eq": "E65 (静电喷涂)", "proc": "PVK-静电喷涂", "step": "PVK--静电喷涂", "pcs": 3, "batch": False, "pin": 8 * 60 + 30},
        {"wo": "GX171-01", "prod": "R023-600*600干法", "eq": "ALD", "proc": "ALD", "step": "SnO2-ALD制备", "pcs": 1, "batch": True, "pin": 8 * 60 + 30},
        {"wo": "YY21-01..03", "prod": "YangYing", "eq": "ALD", "proc": "ALD", "step": "SnO2-ALD制备", "pcs": 3, "batch": True, "pin": 8 * 60 + 30},
        {"wo": "ZJ16-01..05", "prod": "Guoxiao/ZJ", "eq": "PVD", "proc": "NiO2", "step": "NiO2", "pcs": 5, "batch": True, "pin": 8 * 60 + 30},
        {"wo": "ZJ15-03", "prod": "Guoxiao/ZJ", "eq": "PVD", "proc": "ITO+Ni", "step": "ITO--PVD", "pcs": 1, "batch": True, "pin": 8 * 60 + 30},
        {"wo": "ZJ15-03", "prod": "Guoxiao/ZJ", "eq": "PVD", "proc": "Ni", "step": "Ni --- PVD", "pcs": 1, "batch": True, "pin": None},
        {"wo": "XL7-01", "prod": "ALL-PVSK", "eq": "PVD", "proc": "ITO+Ni", "step": "ITO--PVD", "pcs": 1, "batch": True, "pin": 8 * 60 + 30},
        {"wo": "ZJ15-03", "prod": "Guoxiao/ZJ", "eq": "E13", "proc": "P3P4", "step": "P3+P4  laser scribing", "pcs": 1, "batch": False, "pin": None},
        {"wo": "ZJ15-03", "prod": "Guoxiao/ZJ", "eq": "E16 (合片封装 + 层压机合片)", "proc": "Encap", "step": "合片封装 + 层压机合片 (300)", "pcs": 1, "batch": True, "pin": None},
    ]

    def run_shift(tasks: list[dict], prefix: str, base_min: int, other_eqs: set[str]) -> dict:
        eq_free: dict[str, int] = {}
        wo_free: dict[str, int] = {}
        out = []

        # Startup prep
        eq_first: dict[str, int] = {}
        for t in tasks:
            st0 = t["pin"] if t["pin"] is not None else base_min
            if t["eq"] not in eq_first or st0 < eq_first[t["eq"]]:
                eq_first[t["eq"]] = st0
        for eq, st0 in eq_first.items():
            bp = board_prep.get(eq)
            if bp and bp["startupMin"] > 0 and (prefix == "day" or eq not in other_eqs):
                sd = round(bp["startupMin"])
                eq_free[eq] = st0 + sd
                out.append({"eq": eq, "wo": "[开机准备]", "proc": "开机升温/准备", "start": st0, "end": st0 + sd, "dur": sd, "prep": True})

        for t in tasks:
            dur = step_dur(t["step"], t["pcs"], t["prod"], t["batch"])
            st = t["pin"] if t["pin"] is not None else base_min
            if t["eq"] in eq_free and eq_free[t["eq"]] > st:
                st = eq_free[t["eq"]]
            if t["wo"] in wo_free and wo_free[t["wo"]] > st:
                st = wo_free[t["wo"]]
            en = st + dur
            eq_free[t["eq"]] = en
            wo_free[t["wo"]] = en
            out.append({"eq": t["eq"], "wo": t["wo"], "proc": t["proc"], "start": st, "end": en, "dur": dur, "prep": False})

        # Shutdown prep
        for eq, en0 in list(eq_free.items()):
            bp = board_prep.get(eq)
            if bp and bp["shutdownMin"] > 0 and (prefix == "night" or eq not in other_eqs):
                sd = round(bp["shutdownMin"])
                eq_free[eq] = en0 + sd
                out.append({"eq": eq, "wo": "[关机降温]", "proc": "关机降温", "start": en0, "end": en0 + sd, "dur": sd, "prep": True})

        def fclk(m: int) -> str:
            t = m % 1440
            return f"{t // 60:02d}:{t % 60:02d}" + ("(+1d)" if m >= 1440 else "")

        eq_end = {eq: fclk(v) for eq, v in eq_free.items()}
        shift_end = max(eq_free.values()) if eq_free else base_min
        return {
            "shift_end_min": shift_end,
            "shift_end_str": fclk(shift_end),
            "eq_end_min": dict(eq_free),
            "eq_end_str": eq_end,
            "proc_min": sum(x["dur"] for x in out if not x["prep"]),
            "prep_min": sum(x["dur"] for x in out if x["prep"]),
            "items": [{**x, "start_str": fclk(x["start"]), "end_str": fclk(x["end"])} for x in out],
        }

    night_eqs = {t["eq"] for t in night_tasks}
    day_eqs = {t["eq"] for t in day_tasks}
    return {
        "night": run_shift(night_tasks, "night", 19 * 60, day_eqs),
        "day": run_shift(day_tasks, "day", 8 * 60 + 30, night_eqs),
    }


def main():
    with open(os.path.join(BASE_DIR, "mes_data.json"), "r", encoding="utf-8") as f:
        mes = json.load(f)
    with open(os.path.join(BASE_DIR, "ct3_standard_times.json"), "r", encoding="utf-8") as f:
        ct3 = json.load(f)

    orders = mes["orders"]
    asof_ms = mes["asofMs"]

    p1_custom = simulate_page1(orders, asof_ms, ct3, mode="custom", include_daily_prep=False)
    p1_ct3_proc = simulate_page1(orders, asof_ms, ct3, mode="ct3", include_daily_prep=False)
    p1_ct3_full = simulate_page1(orders, asof_ms, ct3, mode="ct3", include_daily_prep=True)

    p2_custom = simulate_page2_shifts(ct3, mode="custom", include_daily_prep=False)
    p2_ct3_proc = simulate_page2_shifts(ct3, mode="ct3", include_daily_prep=False)
    p2_ct3_full = simulate_page2_shifts(ct3, mode="ct3", include_daily_prep=True)

    report = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ct3Meta": ct3.get("meta", {}),
        "openOrdersCount": len(orders),
        "page1": {
            "custom": p1_custom,
            "ct3_proc_only": p1_ct3_proc,
            "ct3_full": p1_ct3_full,
        },
        "page2": {
            "custom": p2_custom,
            "ct3_proc_only": p2_ct3_proc,
            "ct3_full": p2_ct3_full,
        },
    }

    out_json = os.path.join(BASE_DIR, "comparison_result.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("=== PAGE 1: MULTI-DAY WORK ORDER SCHEDULING (37 LIVE ORDERS) ===")
    for lbl, r in [("Original Custom", p1_custom), ("CT3 Process Only", p1_ct3_proc), ("CT3 Full (+PowerPrep)", p1_ct3_full)]:
        print(
            f"  {lbl:22s} | Makespan: {r['makespan_str']} (span {r['span_days']}d) | "
            f"AvgLead: {r['avg_lead_h']}h | LateERPs: {r['late_erps']}/{r['total_erps']} | "
            f"ProcMin: {r['proc_machine_min']}m ({r['proc_machine_min']/60:.1f}h) | "
            f"PrepMin: {r['prep_total_min']}m ({r['prep_total_min']/60:.1f}h) | "
            f"TotalMach: {r['total_machine_min']/60:.1f}h"
        )
    print("\n  CT3 Full Daily Power-Prep Breakdown:")
    for eq, b in p1_ct3_full["prep_by_eq"].items():
        print(f"    {eq} ({b['name']}): {b['days']} active days | startup={b['totalStartup']}m + shutdown={b['totalShutdown']}m = {b['totalPrep']}m ({b['totalPrep']/60:.2f}h)")

    print("\n  Per-ERP Completion Diff (CT3 Full vs Original Custom):")
    for erp in sorted(p1_ct3_full["by_erp"].keys()):
        a = p1_custom["by_erp"][erp]
        b = p1_ct3_proc["by_erp"][erp]
        c = p1_ct3_full["by_erp"][erp]
        dm = round(c["comp"] - a["comp"], 1)
        print(f"    {erp:22s} ({c['pcs']}pc) | Custom: {a['comp_str']} | CT3-Proc: {b['comp_str']} | CT3-Full: {c['comp_str']} | Diff: {dm:+.0f}m ({dm/60:+.2f}h)")

    print("\n=== PAGE 2: DAILY SHIFT SCHEDULING (NIGHT + DAY SHIFT) ===")
    for sh in ("night", "day"):
        print(f"\n  --- {sh.upper()} SHIFT ---")
        for lbl, r in [("Original Custom", p2_custom[sh]), ("CT3 Process Only", p2_ct3_proc[sh]), ("CT3 Full (+PowerPrep)", p2_ct3_full[sh])]:
            print(f"    {lbl:22s} | ShiftEnd: {r['shift_end_str']:10s} | Proc: {r['proc_min']:3d}m | Prep: {r['prep_min']:3d}m | EqEnds: {r['eq_end_str']}")


if __name__ == "__main__":
    main()
