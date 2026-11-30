"""Print the field names of the first item returned by a MES GET address.
Read-only. Prints names and types, plus values only for fields that look
process-related (process, route, craft, step, time, hour, duration, seq, order).

Usage (Windows cmd, in the agent-office folder; set the token first):
    set MES_TOKEN=paste-the-token-here
    python mes_probe.py "/admin-api/product/info/page?pageNo=1&pageSize=1"
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("MES_BASE", "http://192.168.88.10:88").rstrip("/")
HINTS = ("process", "route", "craft", "step", "time", "hour", "duration", "seq", "order", "operation", "workstation")


def fetch(path, token):
    headers = {"Accept": "application/json", "Authorization": "Bearer " + token}
    tenant = os.environ.get("MES_TENANT_ID")
    if tenant:
        headers["tenant-id"] = tenant
    req = urllib.request.Request(BASE + path, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        sys.exit("HTTP %s: %r" % (e.code, e.read()[:300]))
    except urllib.error.URLError as e:
        sys.exit("Cannot reach %s: %s" % (BASE, e.reason))


def first_item(data):
    """Find the first record: data.list[0], or data[0], or data itself."""
    if isinstance(data, dict):
        if isinstance(data.get("list"), list) and data["list"]:
            return data["list"][0]
        return data
    if isinstance(data, list) and data:
        return data[0]
    return data


def show(obj, prefix="", depth=0):
    if isinstance(obj, dict):
        for k, v in obj.items():
            name = prefix + k
            hint = any(h in k.lower() for h in HINTS)
            if isinstance(v, dict):
                print("  %s  (object)" % name)
                if depth < 3:
                    show(v, name + ".", depth + 1)
            elif isinstance(v, list):
                print("  %s  (list of %d)" % (name, len(v)))
                if v and depth < 3:
                    show(v[0], name + "[0].", depth + 1)
            else:
                value = "  = %s" % str(v)[:60] if hint else ""
                print("  %s  (%s)%s" % (name, type(v).__name__, value))
    else:
        print("  ", str(obj)[:80])


def main():
    token = os.environ.get("MES_TOKEN", "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:]
    if not token or len(sys.argv) < 2:
        sys.exit('Usage: set MES_TOKEN=... then: python mes_probe.py "/admin-api/...?pageNo=1&pageSize=1"')
    res = fetch(sys.argv[1], token)
    if isinstance(res, dict) and res.get("code") not in (0, None):
        sys.exit("API error: code=%s msg=%s" % (res.get("code"), res.get("msg")))
    data = res.get("data") if isinstance(res, dict) and "data" in res else res
    if isinstance(data, dict) and "total" in data:
        print("total records:", data["total"])
    print("\nFields of the first item:")
    show(first_item(data))


if __name__ == "__main__":
    main()
