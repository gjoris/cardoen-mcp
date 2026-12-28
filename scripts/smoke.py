"""Live smoke test over stdio using raw JSON-RPC (hits cardoen.be!).

    uv run python scripts/smoke.py [--detail] [--showrooms]

Default: tools/list + search for electric cars EUR 18-35k from 2023 onward.
"""

import json
import subprocess
import sys
import time

proc = subprocess.Popen(
    [sys.executable, "-m", "cardoen_mcp.server"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    text=True,
)
_id = 0


def rpc(method, params=None, notify=False):
    global _id
    msg = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    if not notify:
        _id += 1
        msg["id"] = _id
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()
    if notify:
        return None
    while True:
        line = proc.stdout.readline()
        if not line:
            raise SystemExit("server closed stdout")
        resp = json.loads(line)
        if resp.get("id") == _id:
            if "error" in resp:
                raise SystemExit(f"error: {resp['error']}")
            return resp["result"]


def call(name, args):
    t = time.time()
    res = rpc("tools/call", {"name": name, "arguments": args})
    if res.get("isError"):
        raise SystemExit(f"tool error: {res['content']}")
    data = res.get("structuredContent") or json.loads(res["content"][0]["text"])
    print(f"[{name} took {time.time() - t:.0f}s]")
    return data.get("result", data) if isinstance(data, dict) and set(data) == {"result"} else data


init = rpc(
    "initialize",
    {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "smoke", "version": "0"},
    },
)
print("server:", init["serverInfo"], "protocol:", init["protocolVersion"])
rpc("notifications/initialized", notify=True)
print("tools:", [t["name"] for t in rpc("tools/list")["tools"]])

r = call("search_cars", {"fuel": "electric", "price_min": 18000, "price_max": 35000, "year_min": 2023})
if r.get("degraded") or not r["listing_total"]:
    raise SystemExit(f"listing parsing degraded or empty: {r.get('note')}")
print(f"listing_total={r['listing_total']} scanned={r['listing_scanned']} complete={r['complete']} matches={r['matches']}")
for c in r["cars"]:
    print(f"  {c['id']}  €{c['price_eur']:>6}  {c['year']}  {c['mileage_km']:>6} km  {c['make']} {c['model']} - {c['version']}")

if "--detail" in sys.argv:
    ex30 = next((c for c in r["cars"] if c["model"] == "EX30"), r["cars"][0])
    d = call("get_car", {"car_id": ex30["id"]})
    print(json.dumps({k: d[k] for k in ("make", "model", "battery_kwh", "battery_soh_percent", "flags", "url")}, ensure_ascii=False))
    print("equipment items:", len(d["equipment"]))
    if not d["equipment"] or d["price_eur"] is None:
        raise SystemExit("detail page parsed without equipment or price")

if "--showrooms" in sys.argv:
    s = call("list_showrooms", {"lat": 51.117, "lon": 4.659})
    for room in s["showrooms"]:
        print(f"  {room.get('distance_km', '?'):>6} km  {room['name']}: {room['street']}, {room['postal_code']} {room['city']}")

proc.stdin.close()
proc.wait(timeout=10)
