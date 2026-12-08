"""Load dynamic standard process times and daily equipment power-prep times
from CT3 Equipment Time's SQLite output (ct3_planning_standard_time.sqlite).

Provides:
  - 3-tier process standard time lookup:
      work_order_process -> product_process -> process_global
    Each entry carries std_total_per_run_min (= std_process_min + std_per_run_prep_min),
    avg_pieces_per_run, std_total_per_piece_min, equipment_id, and data_source.
  - Daily equipment startup/shutdown prep times (Metric 2):
      startupMin = heatupMin + otherStartupMin (before first run of an active day)
      shutdownMin = cooldownMin (after last run of an active day)
      dailyPrepMin = std_daily_prep_min (strictly separated from per-run prep)

Read-only SQLite access (?mode=ro) ensures zero contention with CT3 Equipment Time's
atomic sync writer.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from urllib.parse import quote

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CT3_DB = os.path.abspath(
    os.path.join(BASE_DIR, "..", "CT3 Equipment Time", "output", "ct3_planning_standard_time.sqlite")
)
OUT_JSON = os.path.join(BASE_DIR, "ct3_standard_times.json")

# Alias map: CT3 product_name -> simulator product names / board column keys
PRODUCT_ALIASES: dict[str, list[str]] = {
    "Guoxiao/ZJ": ["Guoxiao/ZJ", "R021-EVA", "210*105 mm", "Guoxiao/ZJ工单"],
    "YangYing": ["YangYing", "R022-静电喷涂PVK", "210*105 mm 玻璃", "YangYing工单"],
    "ALL-PVSK": ["ALL-PVSK", "Z01-ALL-PVSK", "Z01-ALL-PVSK-5.5cm*5.5cm", "XL工单"],
    "其它 · R023-600*600干法": ["其它 · R023-600*600干法", "R023-600*600干法", "600*600mm玻璃"],
    "其它 · T123-4T-600": ["其它 · T123-4T-600", "T123-4T-600"],
    "其它 · R016-Sample-Outdoor": ["其它 · R016-Sample-Outdoor", "R016-Sample-Outdoor", "R016-Sample"],
}

# Alias map: normalized CT3 process_name -> all simulator step name variants
STEP_ALIASES: dict[str, list[str]] = {
    "NiO2": ["NiO2", "NiO", "NiO2--PVD制备"],
    "ITO--PVD": ["ITO--PVD", "ITO--PVD "],
    "ITO--PVD(低沉)": ["ITO--PVD(低沉)"],
    "Ni --- PVD": ["Ni --- PVD", "Ni---PVD"],
    "C60--evaporation": ["C60--evaporation"],
    "PVK--蒸发设备制备": ["PVK--蒸发设备制备", "PVK--蒸发制备"],
    "SnO2-ALD制备": ["SnO2-ALD制备"],
    "P1 Laser": ["P1 Laser"],
    "P2激光划线": ["P2激光划线"],
    "P3+P4  laser scribing": ["P3+P4  laser scribing", "P3+P4 laser", "P3+P4 laser scribing"],
    "Post P1 clean": ["Post P1 clean"],
    "Pre - Glass Clean （ Before P1）": ["Pre - Glass Clean （ Before P1）", "Pre - Glass Clean (Before P1)"],
    "超声波喷涂 Ultrasonic Spraying Process": ["超声波喷涂 Ultrasonic Spraying Process", "超声波喷涂 Spray"],
    "PVK--静电喷涂": ["PVK--静电喷涂"],
    "合片封装 + 层压机合片 (300)": ["合片封装 + 层压机合片 (300)", "合片封装 + 层压机合片 300", "合片封装/层压", "合片封装"],
    "成品激光切割裂片": ["成品激光切割裂片"],
    "Laser slicing - cutting into small pieces": ["Laser slicing - cutting into small pieces"],
    "钙钛矿涂布--Slot Die (600 不带加热)": ["钙钛矿涂布--Slot Die (600 不带加热)"],
}

# Simulator Page 1 equipment ID -> CT3 equipment_id
SIM_EQ_TO_CT3: dict[str, str] = {
    "EQ-0010": "E13",
    "EQ-0007": "E10",
    "EQ-0013": "E5",
    "EQ-0060": "E64",
    "EQ-0062": "E65",
    "EQ-0012": "E6",
    "EQ-0014": "E20",
    "EQ-0026": "E23",
    "LAM": "E16",
    "EQ-0027": "E22",
    "EQ-0028": "E17",
}

# Simulator Page 2 board equipment label -> CT3 equipment_id
BOARD_EQ_TO_CT3: dict[str, str] = {
    "蒸发": "E6",
    "PVD": "E5",
    "ALD": "E20",
    "E13": "E13",
    "E23": "E23",
    "E64 (超声波喷涂机)": "E64",
    "E65 (静电喷涂)": "E65",
    "E16 (合片封装 + 层压机合片)": "E16",
}

# Shop-floor manual startup/zeroing standards for laser equipment whose PLC logs
# do not record power-on/zeroing events (data_freshness == 'not_logged_by_machine'):
#   - 07:00–07:20 (20 min): Machine On
#   - 07:20+: Zeroing one-by-one (depends on offset; E13 has 3 lasers -> ~20 min, actual start 07:40;
#             single-laser E23/E22 -> ~10 min, serialized one-by-one after E13 if both run)
LASER_MANUAL_STARTUP_DEFAULTS: dict[str, dict] = {
    "E13": {
        "machineOnMin": 20.0,
        "zeroingMin": 20.0,
        "laserCount": 3,
        "serialZeroing": True,
        "label": "开机20m + 3路激光逐一归零20m(07:40开工)",
        "notes": "人工实测标准：07:00–07:20 开机(20m) + 07:20–07:40 E13 3路激光逐一归零(约20m，视offset)，实际07:40开工；多台激光需逐台归零。",
    },
    "E23": {
        "machineOnMin": 20.0,
        "zeroingMin": 10.0,
        "laserCount": 1,
        "serialZeroing": True,
        "label": "开机20m + 归零10m(逐台顺序归零)",
        "notes": "人工实测标准：07:00–07:20 开机(20m) + 归零(10m，视offset)，需与其他激光机逐台顺序归零。",
    },
    "E22": {
        "machineOnMin": 20.0,
        "zeroingMin": 10.0,
        "laserCount": 1,
        "serialZeroing": True,
        "label": "开机20m + 归零10m(逐台顺序归零)",
        "notes": "人工实测标准：07:00–07:20 开机(20m) + 归零(10m，视offset)，需与其他激光机逐台顺序归零。",
    },
    "E20": {
        "machineOnMin": 0.0,
        "zeroingMin": 0.0,
        "startupMin": 30.0,
        "shutdownMin": 30.0,
        "laserCount": 0,
        "serialZeroing": False,
        "label": "ALD 开机30m + 关机30m (共60m)",
        "notes": "人工实测标准：E20 ALD 每日开机 30 分钟（早班）+ 关机 30 分钟（晚班收工），合计 60 分钟/天。",
    },
}


def resolve_ct3_db_path(cfg: dict | None = None) -> str:
    env_p = os.environ.get("CT3_DB_PATH", "").strip()
    if env_p:
        return os.path.abspath(env_p)
    if cfg and cfg.get("CT3_DB_PATH"):
        p = str(cfg["CT3_DB_PATH"]).strip()
        if not os.path.isabs(p):
            p = os.path.abspath(os.path.join(BASE_DIR, p))
        return p
    return DEFAULT_CT3_DB


def _r2(val) -> float | None:
    if val is None:
        return None
    try:
        return round(float(val), 2)
    except (TypeError, ValueError):
        return None


def _norm_step(name: str) -> str:
    return (name or "").strip()


def _expand_step_keys(proc_name: str) -> list[str]:
    norm = _norm_step(proc_name)
    if not norm:
        return []
    keys = [norm]
    if norm in STEP_ALIASES:
        for a in STEP_ALIASES[norm]:
            if a not in keys:
                keys.append(a)
    if proc_name and proc_name not in keys:
        keys.append(proc_name)
    return keys


def _expand_product_keys(prod_name: str) -> list[str]:
    norm = (prod_name or "").strip()
    if not norm:
        return []
    keys = [norm]
    if norm in PRODUCT_ALIASES:
        for a in PRODUCT_ALIASES[norm]:
            if a not in keys:
                keys.append(a)
    # Also strip "其它 · " prefix if present
    if norm.startswith("其它 · "):
        stripped = norm[len("其它 · "):].strip()
        if stripped and stripped not in keys:
            keys.append(stripped)
    return keys


def _open_readonly(db_path: str) -> sqlite3.Connection:
    # Build proper SQLite file URI on Windows/POSIX
    norm = db_path.replace("\\", "/")
    if not norm.startswith("/"):
        norm = "/" + norm
    uri = "file:" + quote(norm, safe="/:") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5.0)
    con.row_factory = sqlite3.Row
    return con


def load_ct3_standard_times(db_path: str | None = None) -> dict:
    """Read CT3 Equipment Time SQLite and return a clean JSON-serializable payload."""
    path = db_path or resolve_ct3_db_path()
    if not os.path.isfile(path):
        return {
            "available": False,
            "error": f"CT3 SQLite not found: {path}",
            "dbPath": path,
            "loadedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "meta": {},
            "processTimes": {"byWorkOrder": {}, "byProduct": {}, "byStep": {}},
            "dailyEquipmentPrep": {"byCt3Id": {}, "bySimEq": {}, "byBoardEq": {}},
            "processEquipmentMap": {},
        }

    con = _open_readonly(path)
    try:
        cur = con.cursor()

        # 1. Snapshot metadata
        meta = {}
        try:
            row = cur.execute("SELECT * FROM snapshot_meta ORDER BY id DESC LIMIT 1").fetchone()
            if row:
                meta = dict(row)
        except Exception:
            meta = {}

        # 2. Metric 1: Process standard times (3-tier)
        by_wo: dict[str, dict[str, dict]] = {}
        by_prod: dict[str, dict[str, dict]] = {}
        by_step: dict[str, dict] = {}
        proc_eq_map: dict[str, str] = {}

        rows = cur.execute(
            """
            SELECT scope_level, work_order, product_name, process_id, process_name,
                   equipment_id, equipment_name, data_source, observation_unit,
                   sample_run_count, sample_piece_count, avg_pieces_per_run,
                   std_process_min, std_per_run_prep_min, std_total_per_run_min,
                   std_total_per_piece_min, p50_total_per_run_min,
                   min_total_per_run_min, max_total_per_run_min, quality_flag
            FROM planning_process_standard_time
            WHERE std_total_per_run_min IS NOT NULL AND std_total_per_run_min > 0
            """
        ).fetchall()

        for r in rows:
            scope = r["scope_level"]
            _pname = _norm_step(r["process_name"])
            _pl = _pname.lower()
            _eid_p = (r["equipment_id"] or "").strip()
            _ename_p = (r["equipment_name"] or "").strip()
            _is_ald = ("ald" in _pl) or (_eid_p == "E20")
            _ctx_str = f"{r['product_name'] or ''} {r['work_order'] or ''}".upper()
            _is_600 = any(tok in _ctx_str for tok in ("600", "R023", "T123", "D001", "D002", "GX"))
            _is_210 = (not _is_600) and any(tok in _ctx_str for tok in ("210*105", "210X105", "R021", "R022", "S333", "ZJ", "YY"))
            _laser_std = None
            _laser_eq = None
            if _is_600:
                if "p1 laser" in _pl and "p1.5" not in _pl:
                    _laser_std, _laser_eq = 8.0, ("E13", "E13 激光划线")
                elif "p2" in _pl and "p1" not in _pl and "p3" not in _pl:
                    _laser_std, _laser_eq = 37.0, ("E13", "E13 激光划线")
                elif "p3" in _pl or "p4" in _pl:
                    _laser_std, _laser_eq = 30.0, ("E13", "E13 激光划线")
            elif _is_210:
                if "p1 laser" in _pl and "p1.5" not in _pl:
                    _laser_std, _laser_eq = 3.0, ("E13", "E13 激光划线")
                elif "p2" in _pl and "p1" not in _pl and "p3" not in _pl:
                    _laser_std, _laser_eq = 16.0, ("E23", "E23 P2激光")
                elif "p3" in _pl or "p4" in _pl:
                    _laser_std, _laser_eq = 8.0, ("E13", "E13 激光划线")
            if _laser_eq:
                _eid_p, _ename_p = _laser_eq
            _tot_val = 130.0 if _is_ald else (_laser_std if _laser_std is not None else _r2(r["std_total_per_run_min"]))
            _proc_val = 130.0 if _is_ald else (_laser_std if _laser_std is not None else _r2(r["std_process_min"]))
            _prep_val = 0.0 if (_is_ald or _laser_std is not None) else _r2(r["std_per_run_prep_min"])
            _pp_val = _laser_std if _laser_std is not None else _r2(r["std_total_per_piece_min"])
            _ds_val = "shop_floor_standard_130m" if _is_ald else (f"shop_floor_laser_{int(_laser_std)}m" if _laser_std is not None else (r["data_source"] or "").strip())
            rec = {
                "processId": r["process_id"],
                "processName": _pname,
                "eqId": _eid_p,
                "eqName": _ename_p,
                "totalMin": _tot_val,
                "processMin": _proc_val,
                "perRunPrepMin": _prep_val,
                "perPieceMin": _pp_val,
                "p50Min": _tot_val if (_is_ald or _laser_std is not None) else _r2(r["p50_total_per_run_min"]),
                "avgPcs": 1.0 if _laser_std is not None else (_r2(r["avg_pieces_per_run"]) or 1.0),
                "sampleRuns": int(r["sample_run_count"] or 0),
                "dataSource": _ds_val,
                "scope": scope,
            }
            step_keys = _expand_step_keys(r["process_name"])
            if not step_keys:
                continue

            if scope == "process_global":
                for sk in step_keys:
                    by_step[sk] = rec
                    if rec["eqId"]:
                        proc_eq_map[sk] = rec["eqId"]
            elif scope == "product_process":
                prod_keys = _expand_product_keys(r["product_name"])
                for pk in prod_keys:
                    bucket = by_prod.setdefault(pk, {})
                    for sk in step_keys:
                        bucket[sk] = rec
            elif scope == "work_order_process":
                wo = (r["work_order"] or "").strip()
                if wo:
                    bucket = by_wo.setdefault(wo, {})
                    for sk in step_keys:
                        bucket[sk] = rec

        # 3. Metric 2: Daily equipment power-on / power-off prep times
        by_ct3_eq: dict[str, dict] = {}
        eq_rows = cur.execute(
            """
            SELECT equipment_id, equipment_code, equipment_name,
                   has_machine_telemetry, telemetry_status, latest_machine_time_utc8,
                   window_start_date, window_end_date, active_workdays_observed,
                   data_freshness, std_daily_prep_min, p50_daily_prep_min,
                   min_daily_prep_min, max_daily_prep_min,
                   std_daily_heatup_min, std_daily_cooldown_min,
                   std_daily_other_power_prep_min,
                   avg_runs_per_active_day, avg_per_run_prep_min,
                   avg_run_min_per_day, avg_wait_min_per_day, avg_off_min_per_day,
                   notes
            FROM planning_daily_equipment_prep
            ORDER BY equipment_id
            """
        ).fetchall()

        for r in eq_rows:
            eid = (r["equipment_id"] or "").strip()
            if not eid:
                continue
            heat = _r2(r["std_daily_heatup_min"]) or 0.0
            cool = _r2(r["std_daily_cooldown_min"]) or 0.0
            other = _r2(r["std_daily_other_power_prep_min"]) or 0.0
            daily_tot = _r2(r["std_daily_prep_min"]) or 0.0
            startup = round(heat + other, 2)
            shutdown = round(cool, 2)
            # If daily_tot > startup + shutdown (fallback safety), allocate remainder to startup
            if daily_tot > startup + shutdown + 0.05:
                startup = round(daily_tot - shutdown, 2)

            machine_on_min = 0.0
            zeroing_min = 0.0
            laser_count = 0
            serial_zeroing = False
            freshness = (r["data_freshness"] or "").strip()
            notes_txt = (r["notes"] or "").strip()
            startup_label = ""

            # Apply shop-floor manual startup/shutdown standards when PLC doesn't log them (E13/E23/E22 lasers, E20 ALD)
            if daily_tot <= 0 and eid in LASER_MANUAL_STARTUP_DEFAULTS:
                lm = LASER_MANUAL_STARTUP_DEFAULTS[eid]
                machine_on_min = lm["machineOnMin"]
                zeroing_min = lm["zeroingMin"]
                laser_count = lm["laserCount"]
                serial_zeroing = lm["serialZeroing"]
                if "startupMin" in lm or "shutdownMin" in lm:
                    startup = round(float(lm.get("startupMin", 0.0)), 2)
                    shutdown = round(float(lm.get("shutdownMin", 0.0)), 2)
                else:
                    startup = round(machine_on_min + zeroing_min, 2)
                    shutdown = 0.0
                daily_tot = round(startup + shutdown, 2)
                other = startup
                cool = shutdown
                freshness = "manual_standard"
                startup_label = lm["label"]
                notes_txt = lm["notes"]

            by_ct3_eq[eid] = {
                "ct3Id": eid,
                "code": (r["equipment_code"] or "").strip(),
                "name": (r["equipment_name"] or eid).strip(),
                "hasTelemetry": bool(r["has_machine_telemetry"]),
                "telemetryStatus": (r["telemetry_status"] or "").strip(),
                "latestTime": (r["latest_machine_time_utc8"] or "").strip(),
                "windowStart": (r["window_start_date"] or "").strip(),
                "windowEnd": (r["window_end_date"] or "").strip(),
                "activeDays": int(r["active_workdays_observed"] or 0),
                "dataFreshness": freshness,
                "dailyPrepMin": daily_tot,
                "heatupMin": heat,
                "cooldownMin": cool,
                "otherStartupMin": other,
                "machineOnMin": machine_on_min,
                "zeroingMin": zeroing_min,
                "laserCount": laser_count,
                "serialZeroing": serial_zeroing,
                "startupLabel": startup_label,
                "startupMin": startup,
                "shutdownMin": shutdown,
                "avgRunsPerDay": _r2(r["avg_runs_per_active_day"]) or 0.0,
                "avgPerRunPrepMin": _r2(r["avg_per_run_prep_min"]) or 0.0,
                "notes": notes_txt,
            }

        by_sim_eq = {
            sim_id: by_ct3_eq[ct3_id]
            for sim_id, ct3_id in SIM_EQ_TO_CT3.items()
            if ct3_id in by_ct3_eq
        }
        by_board_eq = {
            board_eq: by_ct3_eq[ct3_id]
            for board_eq, ct3_id in BOARD_EQ_TO_CT3.items()
            if ct3_id in by_ct3_eq
        }

        return {
            "available": True,
            "dbPath": path,
            "loadedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "meta": {
                "syncTimeUtc8": meta.get("sync_time_utc8", ""),
                "windowStart": meta.get("window_start_date", ""),
                "windowEnd": meta.get("window_end_date", ""),
                "windowWorkdays": meta.get("window_workdays", 7),
                "woProcessCount": meta.get("total_work_order_process_rows", len(by_wo)),
                "productProcessCount": meta.get("total_product_process_rows", len(by_prod)),
                "processGlobalCount": meta.get("total_process_global_rows", len(by_step)),
                "equipmentCount": meta.get("total_equipment_rows", len(by_ct3_eq)),
            },
            "processTimes": {
                "byWorkOrder": by_wo,
                "byProduct": by_prod,
                "byStep": by_step,
            },
            "dailyEquipmentPrep": {
                "byCt3Id": by_ct3_eq,
                "bySimEq": by_sim_eq,
                "byBoardEq": by_board_eq,
            },
            "processEquipmentMap": proc_eq_map,
            "simEqToCt3": SIM_EQ_TO_CT3,
            "boardEqToCt3": BOARD_EQ_TO_CT3,
        }
    finally:
        con.close()


def atomic_write_json(path: str, payload: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def sync_ct3_files(cfg: dict | None = None, update_mes_data: bool = True) -> dict:
    """Export ct3_standard_times.json and optionally embed into mes_data.json."""
    db_path = resolve_ct3_db_path(cfg)
    payload = load_ct3_standard_times(db_path)
    atomic_write_json(OUT_JSON, payload)

    if update_mes_data:
        mes_path = os.path.join(BASE_DIR, "mes_data.json")
        if os.path.isfile(mes_path):
            with open(mes_path, "r", encoding="utf-8") as f:
                mes_payload = json.load(f)
            mes_payload["ct3Times"] = payload
            tmp = mes_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(mes_payload, f, ensure_ascii=False)
            os.replace(tmp, mes_path)
    return payload


if __name__ == "__main__":
    cfg_path = os.path.join(BASE_DIR, "config.json")
    user_cfg = {}
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                user_cfg = json.load(f)
        except Exception:
            pass
    res = sync_ct3_files(user_cfg, update_mes_data=True)
    if res.get("available"):
        m = res["meta"]
        prep_active = {
            k: v["dailyPrepMin"]
            for k, v in res["dailyEquipmentPrep"]["byCt3Id"].items()
            if v["dailyPrepMin"] > 0
        }
        print(
            f"[OK] Loaded CT3 standard times ({m.get('windowStart')}..{m.get('windowEnd')}, "
            f"sync={m.get('syncTimeUtc8')}): "
            f"{len(res['processTimes']['byWorkOrder'])} WOs, "
            f"{len(res['processTimes']['byProduct'])} product keys, "
            f"{len(res['processTimes']['byStep'])} step keys; "
            f"active daily power-prep: {prep_active}"
        )
    else:
        print("[WARN]", res.get("error"))
