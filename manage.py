"""MES Scheduler 60-second background collector (zero external dependencies).

Commands:
    python3 -B manage.py start    # start 60s background collector daemon
    python3 -B manage.py stop     # stop background collector
    python3 -B manage.py status   # check daemon status & last sync
    python3 -B manage.py once     # run one fetch + prepare cycle now
"""
import csv
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PID_FILE = os.path.join(BASE_DIR, "collector.pid")
WEB_PID_FILE = os.path.join(BASE_DIR, "web.pid")
LOG_FILE = os.path.join(BASE_DIR, "collector.log")
WEB_LOG_FILE = os.path.join(BASE_DIR, "web.log")
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
DEFAULT_NAS_WEB = "/volume1/web/crimson-one/mes-scheduler"


def load_config():
    cfg = {
        "MES_BASE": "http://192.168.88.10:88",
        "MES_USER": "",
        "MES_PASSWORD": "",
        "MES_TOKEN": "",
        "MES_TENANT_ID": "1",
        "MES_LOGIN_PATH": "/admin-api/system/auth/login",
        "INTERVAL_SEC": 60,
        "WEB_DIR": DEFAULT_NAS_WEB if os.path.isdir("/volume1/web") else BASE_DIR,
        "CT3_DB_PATH": "",
    }
    if os.path.isfile(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            user_cfg = json.load(f)
        for k, v in user_cfg.items():
            if v is not None and v != "":
                cfg[k] = v
    for k in list(cfg.keys()):
        if k in os.environ and os.environ[k] != "":
            cfg[k] = os.environ[k]
    cfg["INTERVAL_SEC"] = max(10, int(cfg.get("INTERVAL_SEC", 60)))
    return cfg


def apply_env(cfg):
    for k in ("MES_BASE", "MES_USER", "MES_PASSWORD", "MES_TOKEN", "MES_TENANT_ID", "MES_LOGIN_PATH"):
        if cfg.get(k):
            os.environ[k] = str(cfg[k])


def atomic_write_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def build_json_from_csv(csv_path, raw_csv_path=None):
    now_ms = int(time.time() * 1000)
    orders = []
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        lines = [line for line in f if not line.startswith("#")]
    reader = csv.DictReader(lines)
    for r in reader:
        st = (r.get("status") or "").strip()
        if st not in ("PRINTED", "INPROD"):
            continue
        orders.append({
            "wo": (r.get("wo") or "").strip(),
            "productName": (r.get("productName") or "").strip(),
            "plannedMs": int(float(r["plannedMs"])) if r.get("plannedMs") else 0,
            "pri": int(float(r["pri"])) if r.get("pri") else 2,
            "status": st,
            "currentProcess": (r.get("currentProcess") or "").strip(),
        })
    raw_orders = []
    if raw_csv_path and os.path.exists(raw_csv_path):
        with open(raw_csv_path, "r", encoding="utf-8-sig", newline="") as f:
            raw_reader = csv.DictReader(f)
            for r in raw_reader:
                st_name = (r.get("orderSnStatusName") or "").strip()
                if not st_name or st_name in ("已完成", "被中止"):
                    continue
                if st_name != "已打印":
                    st_name = "生产中"
                raw_orders.append({
                    "orderNumber": (r.get("orderNumber") or "").strip(),
                    "erpOrderNumber": (r.get("erpOrderNumber") or "").strip(),
                    "orderDate": (r.get("orderDate") or "").strip(),
                    "productId": (r.get("productId") or "").strip(),
                    "productCode": (r.get("productCode") or "").strip(),
                    "productName": (r.get("productName") or "").strip(),
                    "batchNumber": (r.get("batchNumber") or "").strip(),
                    "productionQuantity": (r.get("productionQuantity") or "").strip(),
                    "plannedProductionDate": (r.get("plannedProductionDate") or "").strip(),
                    "lineCode": (r.get("lineCode") or "").strip(),
                    "typeName": (r.get("typeName") or "").strip(),
                    "orderSnStatusName": st_name,
                    "number": (r.get("number") or "").strip(),
                    "processName": (r.get("processName") or "").strip(),
                    "useTime": (r.get("useTime") or "").strip(),
                    "endTimeStr": (r.get("endTimeStr") or "").strip(),
                    "remark": (r.get("remark") or "").strip(),
                    "terminationReason": (r.get("terminationReason") or "").strip(),
                    "estimateNum": (r.get("estimateNum") or "").strip(),
                    "yield": (r.get("yield") or "").strip(),
                    "conductTime": (r.get("conductTime") or "").strip(),
                })
    product_flows = []
    flows_path = os.path.join(BASE_DIR, "mes_product_flows.json")
    if os.path.exists(flows_path):
        try:
            with open(flows_path, "r", encoding="utf-8") as ff:
                product_flows = json.load(ff)
        except Exception:
            product_flows = []
    step_times = {}
    st_path = os.path.join(BASE_DIR, "mes_step_times.json")
    if os.path.exists(st_path):
        try:
            with open(st_path, "r", encoding="utf-8") as sf:
                step_times = json.load(sf)
        except Exception:
            step_times = {}
    ct3_times = {}
    try:
        import importlib
        import ct3_time_loader
        importlib.reload(ct3_time_loader)
        ct3_times = ct3_time_loader.sync_ct3_files(load_config(), update_mes_data=False)
    except Exception as e:
        ct3_times = {"available": False, "error": str(e)}
    return {
        "asofMs": now_ms,
        "updatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(orders),
        "orders": orders,
        "rawOrders": raw_orders,
        "productFlows": product_flows,
        "stepTimes": step_times,
        "ct3Times": ct3_times,
    }


def run_once(cfg):
    os.chdir(BASE_DIR)
    apply_env(cfg)
    import mes_fetch
    import mes_prepare

    mes_fetch.main()
    mes_prepare.main()

    csv_src = os.path.join(BASE_DIR, "schedule_input.csv")
    raw_csv_src = os.path.join(BASE_DIR, "mes_work_orders.csv")
    payload = build_json_from_csv(csv_src, raw_csv_src)
    json_text = json.dumps(payload, ensure_ascii=False)

    web_dir = cfg["WEB_DIR"]
    atomic_write_text(os.path.join(BASE_DIR, "mes_data.json"), json_text)
    if os.path.abspath(web_dir) != os.path.abspath(BASE_DIR):
        os.makedirs(web_dir, exist_ok=True)
        atomic_write_text(os.path.join(web_dir, "mes_data.json"), json_text)
        ct3_src = os.path.join(BASE_DIR, "ct3_standard_times.json")
        if os.path.isfile(ct3_src):
            with open(ct3_src, "r", encoding="utf-8") as f:
                atomic_write_text(os.path.join(web_dir, "ct3_standard_times.json"), f.read())
        with open(csv_src, "r", encoding="utf-8-sig") as f:
            atomic_write_text(os.path.join(web_dir, "schedule_input.csv"), f.read())

    log_msg("Synced %d open orders -> %s" % (payload["count"], web_dir))


def log_msg(msg):
    line = "[%s] %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def read_pid():
    if not os.path.isfile(PID_FILE):
        return None
    try:
        with open(PID_FILE, "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except Exception:
        return None


def is_running(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def cmd_status():
    pid = read_pid()
    if is_running(pid):
        print("RUNNING (pid=%d)" % pid)
        if os.path.isfile(LOG_FILE):
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                lines = f.read().strip().splitlines()
            if lines:
                print("Last log:", lines[-1])
    else:
        print("STOPPED")


def cmd_start():
    pid = read_pid()
    if is_running(pid):
        print("Already running (pid=%d)" % pid)
        return
    cfg = load_config()
    if not (cfg.get("MES_TOKEN") or (cfg.get("MES_USER") and cfg.get("MES_PASSWORD"))):
        sys.exit("Please configure MES_USER & MES_PASSWORD (or MES_TOKEN) in config.json or environment variables.")

    proc = spawn_detached([sys.executable, "-B", os.path.abspath(__file__), "_daemon"], LOG_FILE)
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(proc.pid))
    print("Started MES collector (pid=%d, interval=%ds)" % (proc.pid, cfg["INTERVAL_SEC"]))


def cmd_stop():
    pid = read_pid()
    if not is_running(pid):
        print("Not running.")
        if os.path.isfile(PID_FILE):
            os.remove(PID_FILE)
        return
    os.kill(pid, signal.SIGTERM)
    if os.path.isfile(PID_FILE):
        os.remove(PID_FILE)
    print("Stopped MES collector (pid=%d)" % pid)


def cmd_daemon():
    cfg = load_config()
    interval = cfg["INTERVAL_SEC"]
    log_msg("Collector daemon started (interval=%ds, web_dir=%s)" % (interval, cfg["WEB_DIR"]))
    while True:
        try:
            cfg = load_config()
            run_once(cfg)
        except SystemExit as e:
            log_msg("Sync error: %s" % e)
        except Exception as e:
            log_msg("Unexpected error: %r" % e)
        time.sleep(interval)


def spawn_detached(args, log_path):
    log_f = open(log_path, "a", encoding="utf-8")
    kwargs = {"stdout": log_f, "stderr": log_f, "stdin": subprocess.DEVNULL, "cwd": BASE_DIR}
    if os.name == "nt":
        no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | no_win
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(args, **kwargs)


def read_pid_file(path):
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except Exception:
        return None


def cmd_start_web():
    pid = read_pid_file(WEB_PID_FILE)
    if is_running(pid):
        print("Web server already running (pid=%d)" % pid)
        return
    proc = spawn_detached([sys.executable, "-B", "-m", "http.server", "8099"], WEB_LOG_FILE)
    with open(WEB_PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(proc.pid))
    print("Started silent web server on http://localhost:8099/ (pid=%d)" % proc.pid)


def cmd_stop_web():
    pid = read_pid_file(WEB_PID_FILE)
    if is_running(pid):
        os.kill(pid, signal.SIGTERM)
        print("Stopped web server (pid=%d)" % pid)
    if os.path.isfile(WEB_PID_FILE):
        os.remove(WEB_PID_FILE)


def cmd_ensure_config():
    cfg = load_config()
    if cfg.get("MES_TOKEN") or (cfg.get("MES_USER") and cfg.get("MES_USER") != "your_mes_username" and cfg.get("MES_PASSWORD")):
        return
    print("\n=== 首次配置 MES 登录信息 ===")
    user = input("请输入 MES 登录账号 (留空则改用 Token): ").strip()
    if user:
        pwd = input("请输入 MES 登录密码: ").strip()
        tok = ""
    else:
        pwd = ""
        tok = input("请粘贴 MES Token (authorization): ").strip()
    data = {
        "MES_BASE": cfg.get("MES_BASE", "http://192.168.88.10:88"),
        "MES_USER": user,
        "MES_PASSWORD": pwd,
        "MES_TOKEN": tok,
        "MES_TENANT_ID": cfg.get("MES_TENANT_ID", "1"),
        "INTERVAL_SEC": 60,
        "WEB_DIR": ".",
    }
    atomic_write_text(CONFIG_FILE, json.dumps(data, ensure_ascii=False, indent=2))
    print("已保存配置到 config.json\n")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "start":
        cmd_start()
    elif cmd == "stop":
        cmd_stop()
    elif cmd == "start-web":
        cmd_start_web()
    elif cmd == "stop-all":
        cmd_stop()
        cmd_stop_web()
    elif cmd == "status":
        cmd_status()
    elif cmd == "once":
        run_once(load_config())
    elif cmd == "sync-ct3":
        import ct3_time_loader
        res = ct3_time_loader.sync_ct3_files(load_config(), update_mes_data=True)
        print("Synced CT3 standard times:", res.get("available"), res.get("meta", {}))
    elif cmd == "ensure-config":
        cmd_ensure_config()
    elif cmd == "_daemon":
        cmd_daemon()
    else:
        print("Usage: python3 -B manage.py {start|stop|status|once|sync-ct3}")
