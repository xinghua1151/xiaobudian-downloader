#!/usr/bin/env python3
"""v1.3.0 暂停专项：BT mock 多轮同步不回跳、暂停失败报错、HTTP 真下载暂停/重启/续传。"""
import hashlib, importlib.util, json, os, random, re, subprocess, sys, tempfile, threading, time
import urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["XBD_DATA"] = tempfile.mkdtemp(prefix="xbd-pause-unit-")
spec = importlib.util.spec_from_file_location("xbd_app", os.path.join(ROOT, "src", "app.py"))
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)
fails = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""), flush=True)
    if not ok: fails.append(name)

check("版本1.3.0", app.VERSION == "1.3.0", app.VERSION)

def make_handler():
    h = object.__new__(app.Handler)
    h.sent = []
    h._send = lambda code, obj: h.sent.append((code, obj))
    return h

def bt_task(tid="p1", status="downloading"):
    return {"id": tid, "kind": "torrent", "aria_gid": "g-" + tid, "status": status,
            "name": "x", "size": 1000, "done": 100, "speed": 50, "category": "种子",
            "log": [], "started": time.time(), "bt_started": time.time()}

# ---- BT：aria2.pause 慢（联系 tracker 注销会卡），必须走 forcePause 且状态立即暂停 ----
class SlowPauseAria:
    def __init__(self): self.calls = []; self.status = "active"
    def call(self, method, params=None):
        self.calls.append(method)
        if method == "aria2.pause":
            time.sleep(3)  # 旧版卡在这里，界面一直显示下载中
            self.status = "paused"; return params[0]
        if method == "aria2.forcePause":
            self.status = "paused"; return params[0]
        if method == "aria2.unpause":
            self.status = "active"; return params[0]
        if method == "aria2.tellStatus":
            return {"totalLength": "1000", "completedLength": "100", "downloadSpeed": "50",
                    "uploadSpeed": "0", "connections": "3", "numSeeders": "2",
                    "numPieces": "10", "pieceLength": "100", "bitfield": "c0",
                    "status": self.status, "files": [], "bittorrent": {}}
        return {}
fake = SlowPauseAria(); real = app.ARIA; app.ARIA = fake
t = bt_task(); app.STORE.tasks = [t]
ev = threading.Event(); app.ENGINE.running[t["id"]] = ev
h = make_handler(); t0 = time.time()
h.task_action({"ids": [t["id"]], "action": "pause"})
elapsed = time.time() - t0
check("BT暂停不卡tracker注销", elapsed < 1.5, f"{elapsed:.2f}s calls={fake.calls}")
check("BT暂停状态已暂停速度归零", t["status"] == "paused" and t["speed"] == 0, t["status"])
check("BT暂停标志落盘字段", t.get("pause_requested") is True)
# aria 侧迟迟还是 active（暂停未生效）时，多轮同步不许回跳下载中，并要补发 forcePause
fake.status = "active"; fake.calls.clear()
for _ in range(3):
    app.ENGINE.sync_aria()
check("BT多轮同步不回跳", t["status"] == "paused" and t["speed"] == 0, t["status"])
check("BT同步补发forcePause", "aria2.forcePause" in fake.calls, str(fake.calls))
# 继续
h = make_handler(); h.task_action({"ids": [t["id"]], "action": "resume"})
check("BT继续恢复下载中", t["status"] == "downloading" and not t.get("pause_requested"), t["status"])
app.ENGINE.sync_aria()
check("BT继续后同步保持下载中", t["status"] == "downloading")

# ---- BT 暂停 RPC 失败：必须人话报错，不能假装成功 ----
class FailPauseAria(SlowPauseAria):
    def call(self, method, params=None):
        if method in ("aria2.forcePause", "aria2.pause"):
            raise RuntimeError("aria2 无响应")
        return super().call(method, params)
app.ARIA = FailPauseAria()
t2 = bt_task("p2"); app.STORE.tasks = [t2]
h = make_handler(); h.task_action({"ids": [t2["id"]], "action": "pause"})
resp = h.sent[-1][1] if h.sent else {}
check("BT暂停失败有报错返回", bool(resp.get("errors")), str(resp))
check("BT暂停失败日志人话", any("暂停失败" in l["msg"] for l in t2["log"]), str(t2["log"]))
app.ARIA = real

# ---- UI：没选中时工具栏暂停自动选唯一下载中任务（静态检查）----
ui = open(os.path.join(ROOT, "src", "ui.html"), encoding="utf-8").read()
check("界面暂停自动选唯一任务", "autoPickSingle" in ui)
check("界面版本1.3.0", "1.3.0" in ui)

# ---- HTTP 真下载：暂停后字节不增长、重启保持暂停、续传哈希正确 ----
random.seed(7)
BIG = bytes(random.getrandbits(8) for _ in range(2 * 1024 * 1024))
class Mock(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_GET(self):
        rng = self.headers.get("Range", "")
        m = re.match(r"bytes=(\d+)-(\d*)", rng)
        start = int(m.group(1)) if m else 0
        end = int(m.group(2)) if m and m.group(2) else len(BIG) - 1
        end = min(end, len(BIG) - 1)
        body = BIG[start:end+1]
        self.send_response(206 if m else 200)
        self.send_header("Content-Length", str(len(body)))
        if m: self.send_header("Content-Range", f"bytes {start}-{end}/{len(BIG)}")
        self.send_header("ETag", '"slow-pause"'); self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", 'attachment; filename="slow.bin"')
        self.end_headers()
        for i in range(0, len(body), 16384):
            try:
                self.wfile.write(body[i:i+16384]); self.wfile.flush()
            except Exception:
                return
            time.sleep(0.1)
mock = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{mock.server_address[1]}"
DATA = tempfile.mkdtemp(prefix="xbd-pause-data-"); DL = tempfile.mkdtemp(prefix="xbd-pause-dl-")
PORT = 18979
env = dict(os.environ, XBD_DATA=DATA, XBD_PORT=str(PORT), XBD_NO_BROWSER="1", XBD_DOWNLOAD_DIR=DL)
def start_app():
    return subprocess.Popen([sys.executable, os.path.join(ROOT, "src", "app.py")], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
proc = start_app()
TOKEN = ""
for _ in range(50):
    tp = os.path.join(DATA, "token.txt")
    if os.path.exists(tp):
        TOKEN = open(tp).read().strip(); break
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
def wait_status(tid, statuses, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        t = get_task(tid)
        if t and t["status"] in statuses: return t
        time.sleep(0.3)
    return get_task(tid)
try:
    d = api("/api/add", {"text": f"{BASE}/slow.bin", "threads": 4})
    tid = d["created"][0]["id"]
    time.sleep(2.0)
    api("/api/task/action", {"ids": [tid], "action": "pause"})
    t = wait_status(tid, ("paused",), 15)
    check("HTTP暂停成功", bool(t and t["status"] == "paused" and t["done"] > 0),
          f"{t['status'] if t else '?'} done={t['done'] if t else '?'}")
    done1 = t["done"] if t else 0
    time.sleep(2.0)
    t = get_task(tid)
    check("HTTP暂停后字节不增长速度归零",
          bool(t and t["status"] == "paused" and t["done"] == done1 and t["speed"] == 0),
          f"done {done1}->{t['done'] if t else '?'} speed={t['speed'] if t else '?'}")
    proc.terminate(); proc.wait(timeout=10); time.sleep(0.5)
    proc = start_app(); time.sleep(2.5)
    t = get_task(tid)
    check("重启后保持暂停不自动恢复", bool(t and t["status"] == "paused"),
          t["status"] if t else "missing")
    api("/api/task/action", {"ids": [tid], "action": "resume"})
    t = wait_status(tid, ("done", "error"), 90)
    ok = t and t["status"] == "done" and os.path.isfile(t["path"]) and \
        hashlib.sha256(open(t["path"], "rb").read()).hexdigest() == hashlib.sha256(BIG).hexdigest()
    check("HTTP续传完成哈希正确", bool(ok), t["status"] if t else "missing")
finally:
    proc.terminate()
    try: proc.wait(timeout=10)
    except Exception: proc.kill()
    mock.shutdown()

print(f"\n{len(fails)} failures: {fails}")
raise SystemExit(1 if fails else 0)
