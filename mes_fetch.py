"""Read-only export of MES work orders to a CSV file.

Only sends GET requests to the work order list. Nothing in the MES is changed.

Usage (Windows cmd, from the agent-office folder):
    set MES_TOKEN=paste-the-token-here
    python mes_fetch.py

Optional settings (environment variables):
    MES_BASE        default http://192.168.88.10:88
    MES_USER / MES_PASSWORD / MES_LOGIN_PATH / MES_TENANT_ID
                    log in with a username instead of a pasted token
    MES_MAX_ROWS    stop after this many rows (default: all)
"""
import csv
import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("MES_BASE", "http://192.168.88.10:88").rstrip("/")
LIST_PATH = "/admin-api/order/sn-process/productOrder/page"
LOGIN_PATH = os.environ.get("MES_LOGIN_PATH", "/admin-api/system/auth/login")
PAGE_SIZE = 200
OUT_FILE = "mes_work_orders.csv"


def call(method, path, token=None, body=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    tenant = os.environ.get("MES_TENANT_ID")
    if tenant:
        headers["tenant-id"] = tenant
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        sys.exit("HTTP %s from %s: %r" % (e.code, path, e.read()[:300]))
    except urllib.error.URLError as e:
        sys.exit("Cannot reach %s: %s" % (BASE, e.reason))


def get_token():
    token = os.environ.get("MES_TOKEN", "").strip()
    if token:
        return token[7:] if token.lower().startswith("bearer ") else token
    user = os.environ.get("MES_USER")
    password = os.environ.get("MES_PASSWORD")
    if not (user and password):
        sys.exit("Set MES_TOKEN (copied from your browser), or set MES_USER and MES_PASSWORD.")
    res = call("POST", LOGIN_PATH, body={"username": user, "password": password})
    if res.get("code") != 0:
        sys.exit("Login failed: code=%s msg=%s" % (res.get("code"), res.get("msg")))
    return res["data"]["accessToken"]


def flatten(obj, prefix=""):
    out = {}
    for key, value in obj.items():
        name = prefix + key
        if isinstance(value, dict):
            out.update(flatten(value, name + "."))
        elif isinstance(value, list):
            out[name] = json.dumps(value, ensure_ascii=False)
        else:
            out[name] = value
    return out


def fetch_paged(base_path, token, page_size=200):
    rows, page = [], 1
    while True:
        sep = "&" if "?" in base_path else "?"
        res = call("GET", "%s%spageNo=%d&pageSize=%d" % (base_path, sep, page, page_size), token)
        if res.get("code") != 0:
            break
        data = res.get("data") or {}
        batch = data.get("list") or []
        rows.extend(batch)
        total = data.get("total", len(rows))
        if not batch or len(rows) >= total:
            break
        page += 1
    return rows


def fetch_product_flows(token):
    from concurrent.futures import ThreadPoolExecutor
    roles = {}
    try:
        rres = call("GET", "/admin-api/system/role/simple-list", token)
        for role in (rres.get("data") or []):
            roles[role.get("id")] = (role.get("name") or "").strip()
    except Exception:
        pass

    prods = fetch_paged("/admin-api/product/info/page", token, 100)

    def get_steps_for(pr):
        pid = pr.get("id")
        procs = fetch_paged("/admin-api/product/process/page?productId=%s" % pid, token, 100)
        steps_raw = [p for p in procs if not p.get("deleted")]
        steps_raw.sort(key=lambda x: (x.get("processNumber") or 0, x.get("id") or 0))
        steps = [str(s.get("processName") or "").strip() for s in steps_raw if str(s.get("processName") or "").strip()]
        role_id = pr.get("roleId")
        return {
            "productId": pid,
            "productCode": (pr.get("productCode") or "").strip(),
            "productName": (pr.get("productName") or "").strip(),
            "specification": (pr.get("specification") or "").strip(),
            "dept": roles.get(role_id, ""),
            "steps": steps,
        }

    with ThreadPoolExecutor(max_workers=8) as ex:
        flows = list(ex.map(get_steps_for, prods))

    with open("mes_product_flows.json", "w", encoding="utf-8") as f:
        json.dump(flows, f, ensure_ascii=False)
    print("Saved %d product flows to mes_product_flows.json" % len(flows))
    return flows


def fetch_step_times(token, order_rows):
    import statistics, time as _time
    from concurrent.futures import ThreadPoolExecutor
    out_path = "mes_step_times.json"
    if os.path.exists(out_path) and (_time.time() - os.path.getmtime(out_path)) < 1800:
        return

    sn_to_prod = {}
    for r in order_rows:
        sid = str(r.get("orderSnId") or "").strip()
        pc = str(r.get("productCode") or r.get("productName") or "").strip()
        if sid and pc:
            sn_to_prod[sid] = pc

    head = call("GET", "/admin-api/order/sn-process/page?pageNo=1&pageSize=1000&state=2", token)
    total = (head.get("data") or {}).get("total", 0)
    last_page = max(1, (total + 999) // 1000)
    step = max(1, last_page // 14)
    pages = sorted(set(list(range(1, last_page + 1, step)) + list(range(max(1, last_page - 4), last_page + 1))))

    proc_id_names = {}
    try:
        pprocs = fetch_paged("/admin-api/product/process/page", token, 200)
        for pp in pprocs:
            pid2 = pp.get("processId")
            pnm = str(pp.get("processName") or "").strip()
            if pid2 and pnm:
                proc_id_names[pid2] = pnm
    except Exception:
        pass

    def get_pg(pno):
        res = call("GET", "/admin-api/order/sn-process/page?pageNo=%d&pageSize=1000&state=2" % pno, token)
        return (res.get("data") or {}).get("list") or []

    all_recs = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for batch in ex.map(get_pg, pages):
            all_recs.extend(batch)

    by_prod_step = {}
    by_step = {}
    for rec in all_recs:
        sec = rec.get("time")
        if sec is None or sec <= 0 or sec > 86400:
            continue
        mins = round(sec / 60.0, 1)
        if mins < 0.5:
            mins = 1.0
        pname = proc_id_names.get(rec.get("processId")) or str(rec.get("processCode") or "").strip()
        if not pname:
            continue
        prod = sn_to_prod.get(str(rec.get("orderSnId") or ""), "")
        by_step.setdefault(pname, []).append(mins)
        if prod:
            by_prod_step.setdefault((prod, pname), []).append(mins)

    prod_med = {}
    for (prod, pname), vals in by_prod_step.items():
        if len(vals) >= 1:
            prod_med.setdefault(prod, {})[pname] = max(1, round(statistics.median(vals)))
    step_med = {pname: max(1, round(statistics.median(vals))) for pname, vals in by_step.items() if vals}

    payload = {"byProduct": prod_med, "byStep": step_med}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    print("Saved MES step times (%d products, %d steps) to %s" % (len(prod_med), len(step_med), out_path))


def main():
    token = get_token()
    max_rows = int(os.environ.get("MES_MAX_ROWS", "0")) or None
    rows, page = [], 1
    while True:
        path = "%s?pageNo=%d&pageSize=%d" % (LIST_PATH, page, PAGE_SIZE)
        res = call("GET", path, token)
        if res.get("code") != 0:
            sys.exit("API error: code=%s msg=%s" % (res.get("code"), res.get("msg")))
        data = res["data"]
        batch = data.get("list") or []
        rows.extend(flatten(r) for r in batch)
        total = data.get("total", len(rows))
        print("fetched %d / %d" % (len(rows), total))
        if not batch or len(rows) >= total or (max_rows and len(rows) >= max_rows):
            break
        page += 1
    if max_rows:
        rows = rows[:max_rows]

    columns = []
    for r in rows:
        for k in r:
            if k not in columns:
                columns.append(k)
    with open(OUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    print("\nSaved %d work orders to %s" % (len(rows), OUT_FILE))
    print("\nCOLUMN NAMES (send me this line, not the data):")
    print(", ".join(columns))
    try:
        fetch_product_flows(token)
    except Exception as e:
        print("Warning: failed to fetch product flows:", e)
    try:
        fetch_step_times(token, rows)
    except Exception as e:
        print("Warning: failed to fetch step times:", e)


if __name__ == "__main__":
    main()
