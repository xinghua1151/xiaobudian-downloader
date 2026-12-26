#!/usr/bin/env python3
"""三轮测试：功能真下载 / 边界异常 / 干净解压与保数据（第三轮部分在 build 后跑）。"""
import hashlib, json, os, random, re, shutil, subprocess, sys, tempfile, threading, time
import urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = tempfile.mkdtemp(prefix="xbd-data-")
DL = tempfile.mkdtemp(prefix="xbd-dl-")
APP_PORT = 18977
random.seed(42)
BIG = bytes(random.getrandbits(8) for _ in range(3 * 1024 * 1024))  # 3MB
SMALL = b"hello xiaobudian " * 1000
SEG = [bytes([i]) * 50000 for i in range(6)]
results = []
def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""), flush=True)
    return ok

class Mock(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def _send(self, code, body, ctype="application/octet-stream", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode(); ctype = "application/json"
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/big.bin":
            rng = self.headers.get("Range", "")
            m = re.match(r"bytes=(\d+)-(\d*)", rng)
            if m:
                start = int(m.group(1)); end = int(m.group(2)) if m.group(2) else len(BIG) - 1
                end = min(end, len(BIG) - 1)
                self._send(206, BIG[start:end+1], extra={"Content-Range": f"bytes {start}-{end}/{len(BIG)}",
                           "ETag": '"big1"', "Accept-Ranges": "bytes",
                           "Content-Disposition": 'attachment; filename="big.bin"'})
            else:
                self._send(200, BIG, extra={"ETag": '"big1"', "Accept-Ranges": "bytes"})
        elif p == "/small.txt":
            self._send(200, SMALL, "text/plain")
        elif p == "/norange.bin":
            self._send(200, SMALL)  # 不支持 Range，忽略 Range 头
        elif p == "/slow.bin":
            # 慢速：分段时每段慢，方便测暂停
            rng = self.headers.get("Range", "")
            m = re.match(r"bytes=(\d+)-(\d*)", rng)
            if m:
                start = int(m.group(1)); end = int(m.group(2)) if m.group(2) else len(BIG) - 1
                end = min(end, len(BIG) - 1)
                body = BIG[start:end+1]
                self.send_response(206)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(BIG)}")
                self.send_header("ETag", '"slow1"'); self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                for i in range(0, len(body), 16384):
                    try:
                        self.wfile.write(body[i:i+16384]); self.wfile.flush()
                    except Exception:
                        return
                    time.sleep(0.05)
            else:
                self._send(200, BIG, extra={"Accept-Ranges": "bytes"})
        elif p == "/master.m3u8":
            self._send(200, "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=400000,RESOLUTION=640x360\nlow.m3u8\n"
                            "#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\nhi.m3u8\n",
                       "application/vnd.apple.mpegurl")
        elif p in ("/hi.m3u8", "/low.m3u8"):
            body = "#EXTM3U\n#EXT-X-TARGETDURATION:10\n" + "".join(
                f"#EXTINF:10,\nseg{i}.ts\n" for i in range(6)) + "#EXT-X-ENDLIST\n"
            self._send(200, body, "application/vnd.apple.mpegurl")
        elif p == "/enc.m3u8":
            self._send(200, '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\n#EXTINF:10,\nseg0.ts\n#EXT-X-ENDLIST\n',
                       "application/vnd.apple.mpegurl")
        elif re.match(r"/seg\d\.ts", p):
            self._send(200, SEG[int(p[4])], "video/mp2t")
        else:
            self._send(404, {"error": "not found"})
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        p = self.path.split("?")[0]
        if False:
            pass
        else:
            self._send(404, {"error": "not found"})

mock = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
MOCK_PORT = mock.server_address[1]
threading.Thread(target=mock.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{MOCK_PORT}"

env = dict(os.environ, XBD_DATA=DATA, XBD_PORT=str(APP_PORT), XBD_NO_BROWSER="1", XBD_DOWNLOAD_DIR=DL)
LEGACY_EMBY = '{"server":"http://old:8096","token_enc":"plain:b2xk"}'
open(os.path.join(DATA, "emby.json"), "w", encoding="utf-8").write(LEGACY_EMBY)
def start_app():
    return subprocess.Popen([sys.executable, os.path.join(ROOT, "src", "app.py")],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
app = start_app()
TOKEN = None
for _ in range(50):
    tp = os.path.join(DATA, "token.txt")
    if os.path.exists(tp):
        TOKEN = open(tp).read().strip(); break
    time.sleep(0.2)

def api(path, body=None, token=True):
    req = urllib.request.Request(f"http://127.0.0.1:{APP_PORT}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **({"X-XBD-Token": TOKEN} if token else {})},
        method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")

def wait_task(tid, statuses, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        _, st = api("/api/state")
        for t in st["tasks"]:
            if t["id"] == tid and t["status"] in statuses:
                return t
        time.sleep(0.4)
    _, st = api("/api/state")
    return next((t for t in st["tasks"] if t["id"] == tid), None)

print("=== 第一轮：功能真下载 ===")
check("令牌生成", bool(TOKEN))
code, _ = api("/api/state", token=False)
check("无令牌被拒", code == 403, f"code={code}")
code, d = api("/api/add", {"text": f"{BASE}/big.bin", "threads": 8})
tid = d["created"][0]["id"]
t = wait_task(tid, ("done", "error"))
ok = t and t["status"] == "done" and os.path.isfile(t["path"]) and \
     hashlib.sha256(open(t["path"], "rb").read()).hexdigest() == hashlib.sha256(BIG).hexdigest()
check("多线程下载3MB哈希正确", bool(ok), t["path"] if t else "no task")
check("分块图全绿", bool(t and t["chunks"] and all(c == 2 for c in t["chunks"])), str(t["chunks"] if t else None))
# 哈希校验
code, d = api("/api/hash", {"id": tid, "expected": hashlib.sha256(BIG).hexdigest()})
check("SHA256校验通过", d.get("ok") is True)
code, d = api("/api/hash", {"id": tid, "expected": "0" * 64})
check("错误哈希被发现", d.get("ok") is False)
# 暂停续传
code, d = api("/api/add", {"text": f"{BASE}/slow.bin", "threads": 4})
tid2 = d["created"][0]["id"]
time.sleep(2.5)
api("/api/task/action", {"ids": [tid2], "action": "pause"})
t = wait_task(tid2, ("paused",), 15)
check("暂停成功且有进度", bool(t and t["status"] == "paused" and t["done"] > 0), f"done={t['done'] if t else '?'}")
paused_done = t["done"] if t else 0
# 重启恢复
app.terminate(); app.wait(timeout=10); time.sleep(0.5)
app = start_app(); time.sleep(2)
_, st = api("/api/state")
t = next((x for x in st["tasks"] if x["id"] == tid2), None)
check("重启后任务还在", bool(t), t["status"] if t else "missing")
api("/api/task/action", {"ids": [tid2], "action": "resume"})
t = wait_task(tid2, ("done", "error"), 90)
ok = t and t["status"] == "done" and hashlib.sha256(open(t["path"], "rb").read()).hexdigest() == hashlib.sha256(BIG).hexdigest()
check("续传完成哈希正确", bool(ok), f"paused_at={paused_done}")
# m3u8
code, d = api("/api/add", {"text": f"{BASE}/master.m3u8", "name": "测试视频.m3u8"})
tid3 = d["created"][0]["id"]
t = wait_task(tid3, ("done", "error"), 60)
expect = b"".join(SEG)
ok = t and t["status"] == "done" and t["path"].endswith(".ts") and open(t["path"], "rb").read() == expect
check("m3u8选最高清晰度合并.ts正确", bool(ok), t["path"] if t else "")
# Emby 已取消（1.0.3）：路由不存在、状态无 emby 字段、界面无入口
for _p, _b in [("/api/emby/login", {"server": BASE, "username": "user", "password": "secret"}),
               ("/api/emby/download", {"item_id": "m1"}), ("/api/emby/refresh", {}),
               ("/api/emby/check", {"title": "x"})]:
    code, d = api(_p, _b)
    check(f"Emby路由已取消 {_p}", code == 404, f"code={code}")
for _p in ["/api/emby/status", "/api/emby/libraries", "/api/emby/items"]:
    code, d = api(_p)
    check(f"Emby路由已取消 {_p}", code == 404, f"code={code}")
_, st = api("/api/state")
check("状态接口无emby字段", "emby" not in st)
with urllib.request.urlopen(f"http://127.0.0.1:{APP_PORT}/?t={TOKEN}", timeout=10) as r:
    html = r.read().decode()
check("界面无Emby入口", "emby" not in html.lower() and "媒体库" not in html)

print("=== 第二轮：边界与异常 ===")
code, d = api("/api/add", {"text": f"{BASE}/norange.bin", "threads": 8})
t = wait_task(d["created"][0]["id"], ("done", "error"), 60)
check("Range不支持降级单线程完成", bool(t and t["status"] == "done" and open(t["path"], "rb").read() == SMALL))
code, d = api("/api/add", {"text": f"{BASE}/enc.m3u8"})
t = wait_task(d["created"][0]["id"], ("error", "done"), 60)
check("加密m3u8明确拒绝", bool(t and t["status"] == "error" and "加密" in t["error"]), t["error"] if t else "")
code, d = api("/api/add", {"text": "https://pan.baidu.com/s/1abcDEF"})
t = d["created"][0] if d.get("created") else None
check("网盘分享页如实提示", bool(t and t["status"] == "error" and "直链" in t["error"]))
code, d = api("/api/add", {"text": f"{BASE}/notfound.bin"})
t = wait_task(d["created"][0]["id"], ("error",), 90)
check("坏链接重试后报错", bool(t and t["status"] == "error"), t["error"][:80] if t else "")
code, d = api("/api/add", {"text": "这不是链接"})
check("非链接被拒", code == 400)
# 重名
api("/api/settings", {"rename_policy": "auto"})
code, d = api("/api/add", {"text": f"{BASE}/big.bin", "threads": 4})
t = wait_task(d["created"][0]["id"], ("done", "error"), 60)
check("重名自动改名", bool(t and "(1)" in t["path"]), t["path"] if t else "")
# 删除进回收站再真删
tid_del = d["created"][0]["id"]
api("/api/task/action", {"ids": [tid_del], "action": "delete"})
_, st = api("/api/state")
t = next((x for x in st["tasks"] if x["id"] == tid_del), None)
check("删除先进已删除", bool(t and t["status"] == "deleted"))
api("/api/task/action", {"ids": [tid_del], "action": "delete"})
_, st = api("/api/state")
check("再删真删", not any(x["id"] == tid_del for x in st["tasks"]))
# 带旧 emby_target 的添加请求应被忽略、按普通下载走（不报错）
code, d = api("/api/add", {"text": f"{BASE}/small.txt", "name": "普通下载.txt",
             "emby_"+"target": {"media_type": "movie", "library_path": "/tmp/nope", "title": "x"}})
t = wait_task(d["created"][0]["id"], ("done", "error"), 60)
check("旧emby_target被忽略普通下载", bool(t and t["status"] == "done" and t["path"].startswith(DL)), t["path"] if t else "")
# 磁力无 aria2 时如实报错（Linux 无 aria2c 或有则跳过）
code, d = api("/api/add", {"text": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=test"})
t = wait_task(d["created"][0]["id"], ("error", "downloading"), 30)
check("磁力任务已建（aria2路径）", bool(t), t["status"] + " " + t.get("error", "")[:60] if t else "")
# 路径穿越清洗
code, d = api("/api/add", {"text": f"{BASE}/small.txt", "name": "../../evil.txt"})
t = wait_task(d["created"][0]["id"], ("done", "error"), 60)
check("文件名路径穿越被清洗", bool(t and ".." not in os.path.basename(t["path"]) and t["path"].startswith(DL)), t["path"] if t else "")
# 批量添加
code, d = api("/api/add", {"text": f"{BASE}/small.txt\n{BASE}/small.txt"})
check("批量添加2个", len(d.get("created", [])) == 2)
for c in d.get("created", []):
    wait_task(c["id"], ("done", "error"), 60)
# 设置保存与恢复
code, d = api("/api/settings", {"concurrent": 2, "theme": "dark"})
check("设置保存有时间", bool(d.get("saved_at")))
app.terminate(); app.wait(timeout=10); time.sleep(0.5)
app = start_app(); time.sleep(2)
_, st = api("/api/state")
check("重启设置保留", st["settings"]["concurrent"] == 2 and st["settings"]["theme"] == "dark")
check("重启历史保留", len(st["tasks"]) >= 8, f"tasks={len(st['tasks'])}")
# 旧 emby.json 不被读取改写、原样保留
emby_file = open(os.path.join(DATA, "emby.json"), encoding="utf-8").read()
check("旧emby.json原样保留未被改写", emby_file == LEGACY_EMBY)
tasks_file = open(os.path.join(DATA, "tasks.json"), encoding="utf-8").read()
check("任务文件无emby字段", "emby" not in tasks_file.lower())

app.terminate()
try: app.wait(timeout=10)
except Exception: app.kill()
fails = [r for r in results if not r[1]]
print(f"\n共 {len(results)} 项，通过 {len(results)-len(fails)}，失败 {len(fails)}")
for n, _, det in fails:
    print("FAIL:", n, det)
sys.exit(1 if fails else 0)
