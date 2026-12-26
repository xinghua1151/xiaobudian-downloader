#!/usr/bin/env python3
"""v1.4.0 已删除专项：删除即停、不读数、不计总速度、重启不复活、彻底删除清记录。"""
import hashlib, importlib.util, json, os, random, re, subprocess, sys, tempfile, threading, time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["XBD_DATA"] = tempfile.mkdtemp(prefix="xbd-deleted-unit-")
spec = importlib.util.spec_from_file_location("xbd_app_deleted", os.path.join(ROOT, "src", "app.py"))
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)
fails = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""), flush=True)
    if not ok: fails.append(name)

check("版本1.4.0", app.VERSION == "1.4.0", app.VERSION)

def make_handler():
    h = object.__new__(app.Handler); h.sent = []
    h._send = lambda code, obj: h.sent.append((code, obj))
    return h

def bt_task(tid="d1", status="downloading"):
    return {"id": tid, "kind": "torrent", "aria_gid": "g-" + tid, "status": status,
            "name": "x", "size": 1000, "done": 100, "speed": 50, "upload_speed": 9,
            "connections": 3, "num_seeders": 2, "tracker_count": 4, "category": "种子",
            "log": [], "created": time.time() - 20, "started": time.time(), "bt_started": time.time(),
            "speed_hist": [50], "pause_requested": False}

class FakeAria:
    def __init__(self, fail_remove=False):
        self.calls = []; self.fail_remove = fail_remove; self.removed = False
    def call(self, method, params=None):
        self.calls.append(method)
        if method in ("aria2.forceRemove", "aria2.remove"):
            if self.fail_remove:
                raise RuntimeError("aria2 无响应")
            self.removed = True; return params[0]
        if method == "aria2.tellStatus":
            return {"totalLength": "1000", "completedLength": "900", "downloadSpeed": "999",
                    "uploadSpeed": "88", "connections": "7", "numSeeders": "5",
                    "numPieces": "10", "pieceLength": "100", "bitfield": "ffc0",
                    "status": "active", "files": [], "bittorrent": {}}
        return {}

real = app.ARIA
# BT 下载中删除：必须 forceRemove、清读数、多轮同步不更新
fake = FakeAria(); app.ARIA = fake
t = bt_task(); app.STORE.tasks = [t]
ev = threading.Event(); app.ENGINE.running[t["id"]] = ev
h = make_handler(); h.task_action({"ids": [t["id"]], "action": "delete"})
check("BT删除走forceRemove", "aria2.forceRemove" in fake.calls and fake.removed, str(fake.calls))
check("BT删除状态与读数清零", t["status"] == "deleted" and t["speed"] == 0 and t.get("upload_speed", 0) == 0
      and t.get("connections", 0) == 0 and t.get("num_seeders", 0) == 0 and ev.is_set(), str(t))
done0, elapsed0 = t["done"], app.public_task(t)["elapsed_sec"]
for _ in range(3):
    app.ENGINE.sync_aria()
p = app.state_payload(); pub = next(x for x in p["tasks"] if x["id"] == t["id"])
check("BT已删除同步不读数", t["status"] == "deleted" and t["done"] == done0 and pub["speed"] == 0
      and pub["connections"] == 0 and pub["num_seeders"] == 0 and pub["eta_sec"] is None,
      f"done={t['done']} speed={pub['speed']}")
time.sleep(1.1)
check("已删除用时冻结", app.public_task(t)["elapsed_sec"] == elapsed0,
      f"{elapsed0}->{app.public_task(t)['elapsed_sec']}")
check("已删除不计总速度下载中", p["total_speed"] == 0 and p["downloading"] == 0 and p["counts"].get("已删除") == 1, str(p["counts"]))
# 彻底删除清记录
h = make_handler(); h.task_action({"ids": [t["id"]], "action": "delete"})
check("BT彻底删除清记录", app.STORE.get(t["id"]) is None)

# 已完成 BT 删除同样停引擎/清节点，彻底删除清记录
fake = FakeAria(); app.ARIA = fake
t = bt_task("d2", "done"); app.STORE.tasks = [t]
h = make_handler(); h.task_action({"ids": [t["id"]], "action": "delete"})
check("已完成删除清读数", t["status"] == "deleted" and t["speed"] == 0 and t["connections"] == 0 and fake.removed)
h = make_handler(); h.task_action({"ids": [t["id"]], "action": "delete"})
check("已完成彻底删除清记录", app.STORE.get(t["id"]) is None)

# 删除引擎失败：人话报错、保留已删除记录供重试、不假装成功
fake = FakeAria(fail_remove=True); app.ARIA = fake
t = bt_task("d3"); app.STORE.tasks = [t]
h = make_handler(); h.task_action({"ids": [t["id"]], "action": "delete"})
resp = h.sent[-1][1] if h.sent else {}
check("删除失败人话报错", bool(resp.get("errors")) and any("删除失败" in x for x in resp["errors"]), str(resp))
check("删除失败仍不读数", t["status"] == "deleted" and t["speed"] == 0 and t["connections"] == 0)
app.ARIA = real

# UI 静态：已删除行不显示速度/节点
ui = open(os.path.join(ROOT, "src", "ui.html"), encoding="utf-8").read()
check("界面已删除静态读数", "t.status===\"deleted\"" in ui and "已删除，不再下载" in ui)
check("界面版本1.4.0", "1.4.0" in ui)

# HTTP 真下载：下载中删除后状态保持已删除、done/speed 不再变；重启不复活；彻底删除消失
random.seed(11)
BIG = bytes(random.getrandbits(8) for _ in range(2 * 1024 * 1024))
class Mock(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_GET(self):
        rng = self.headers.get("Range", ""); m = re.match(r"bytes=(\d+)-(\d*)", rng)
        start = int(m.group(1)) if m else 0
        end = int(m.group(2)) if m and m.group(2) else len(BIG) - 1
        end = min(end, len(BIG) - 1); body = BIG[start:end+1]
        self.send_response(206 if m else 200)
        self.send_header("Content-Length", str(len(body)))
        if m: self.send_header("Content-Range", f"bytes {start}-{end}/{len(BIG)}")
        self.send_header("ETag", '"slow-delete"'); self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", 'attachment; filename="slow-delete.bin"')
        self.end_headers()
        for i in range(0, len(body), 16384):
            try:
                self.wfile.write(body[i:i+16384]); self.wfile.flush()
            except Exception:
                return
            time.sleep(0.08)
mock = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{mock.server_address[1]}"
DATA = tempfile.mkdtemp(prefix="xbd-deleted-data-"); DL = tempfile.mkdtemp(prefix="xbd-deleted-dl-")
PORT = 18981
env = dict(os.environ, XBD_DATA=DATA, XBD_PORT=str(PORT), XBD_NO_BROWSER="1", XBD_DOWNLOAD_DIR=DL)
def start_app():
    return subprocess.Popen([sys.executable, os.path.join(ROOT, "src", "app.py")], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
proc = start_app(); TOKEN = ""
for _ in range(50):
    tp = os.path.join(DATA, "token.txt")
    if os.path.exists(tp): TOKEN = open(tp).read().strip(); break
    time.sleep(0.2)
def api(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", "X-XBD-Token": TOKEN},
        method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read() or b"{}")
def get_task(tid):
    return next((x for x in api("/api/state")["tasks"] if x["id"] == tid), None)
try:
    tid = api("/api/add", {"text": f"{BASE}/slow-delete.bin", "threads": 4})["created"][0]["id"]
    time.sleep(2.0)
    api("/api/task/action", {"ids": [tid], "action": "delete"})
    time.sleep(0.3); t1 = get_task(tid); state1 = api("/api/state")
    time.sleep(2.0); t2 = get_task(tid); state2 = api("/api/state")
    check("HTTP删除后保持已删除", bool(t1 and t2 and t1["status"] == t2["status"] == "deleted"),
          f"{t1['status'] if t1 else '?'}->{t2['status'] if t2 else '?'}")
    check("HTTP已删除不读数", bool(t1 and t2 and t2["done"] == t1["done"] and t2["speed"] == 0),
          f"done {t1['done'] if t1 else '?'}->{t2['done'] if t2 else '?'} speed={t2['speed'] if t2 else '?'}")
    check("HTTP已删除不计总速度", state2["total_speed"] == 0 and state2["downloading"] == 0
          and state2["counts"].get("已删除") == 1, str(state2["counts"]))
    proc.terminate(); proc.wait(timeout=10); time.sleep(0.5)
    proc = start_app(); time.sleep(2.5)
    t3 = get_task(tid)
    check("重启已删除不复活不读数", bool(t3 and t3["status"] == "deleted" and t3["done"] == t2["done"] and t3["speed"] == 0),
          f"{t3['status'] if t3 else '?'} done={t3['done'] if t3 else '?'}")
    api("/api/task/action", {"ids": [tid], "action": "delete"})
    time.sleep(0.5)
    check("HTTP彻底删除清记录", get_task(tid) is None)
finally:
    proc.terminate()
    try: proc.wait(timeout=10)
    except Exception: proc.kill()
    mock.shutdown()

print(f"\n{len(fails)} failures: {fails}")
raise SystemExit(1 if fails else 0)
