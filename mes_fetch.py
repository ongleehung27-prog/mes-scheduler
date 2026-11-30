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


if __name__ == "__main__":
    main()
