#!/usr/bin/env python3
"""v1.2.0 BT 连接修复：公共 tracker 注入、私有种子不注入、DHT 入口/持久化参数、
节点诊断、磁链元数据超时、BT 自检。"""
import base64, importlib.util, os, tempfile, time
os.environ["XBD_DATA"] = tempfile.mkdtemp(prefix="xbd-bt-")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("xbd_app", os.path.join(ROOT, "src", "app.py"))
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)
fails = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not ok: fails.append(name)

check("版本1.4.0", app.VERSION == "1.4.0")
trs = app.public_trackers()
check("公共tracker>=10", len(trs) >= 10, str(len(trs)))
check("含opentrackr", any("opentrackr" in t for t in trs))
check("trackers.txt随包源存在", os.path.exists(os.path.join(ROOT, "src", "trackers.txt")))

# 公开磁链注入 tracker
opts = app.bt_task_options({"kind": "magnet", "torrent_b64": ""})
check("磁链注入bt-tracker", opts.get("bt-tracker", "").count(",") >= 9)

# 私有种子不注入 / 公开种子注入
def make_torrent(private):
    info = b"d6:lengthi100e4:name4:test12:piece lengthi16384e6:pieces20:" + b"\x00" * 20
    if private: info += b"7:privatei1e"
    info += b"e"
    return base64.b64encode(b"d8:announce35:http://tracker.example.com/announce4:info" + info + b"e").decode()
check("私有种子识别", app.torrent_is_private({"torrent_b64": make_torrent(True)}))
check("公开种子识别", not app.torrent_is_private({"torrent_b64": make_torrent(False)}))
check("私有种子不注入", app.bt_task_options({"torrent_b64": make_torrent(True)}) == {})
check("公开种子注入", "bt-tracker" in app.bt_task_options({"torrent_b64": make_torrent(False)}))

# aria2 启动参数含 DHT 入口/持久化/监听端口（静态检查源码）
src = open(os.path.join(ROOT, "src", "app.py"), encoding="utf-8").read()
for needle in ("--dht-entry-point=", "--dht-file-path=", "dht.dat", "--listen-port=",
               "--dht-listen-port=", "--bt-max-peers=", "--bt-tracker-connect-timeout=",
               "bt_listen_port", "bt_max_peers", "/api/bt/selfcheck", "BT_METADATA_TIMEOUT"):
    check(f"源码含 {needle}", needle in src)
check("设置默认BT端口6881", app.DEFAULT_SETTINGS["bt_listen_port"] == 6881)

# sync_aria 带回节点/做种/tracker 数
t = {"id": "b1", "kind": "magnet", "aria_gid": "g1", "status": "downloading", "name": "x",
     "size": 0, "done": 0, "speed": 0, "category": "种子", "log": [], "started": time.time()}
app.STORE.tasks = [t]
class FakeAria:
    def call(self, method, params=None):
        if method == "aria2.tellStatus":
            return {"totalLength": "1000", "completedLength": "100", "downloadSpeed": "10",
                    "uploadSpeed": "0", "connections": "12", "numSeeders": "5",
                    "numPieces": "10", "pieceLength": "100", "bitfield": "c0",
                    "status": "active", "files": [{"index": "1", "path": "/tmp/x", "length": "1000",
                    "completedLength": "100", "selected": "true"}],
                    "bittorrent": {"announceList": [["udp://a/announce"], ["udp://b/announce", "udp://c/announce"]],
                                   "info": {"name": "x"}}}
        return {}
real = app.ARIA; app.ARIA = FakeAria()
try: app.ENGINE.sync_aria()
finally: app.ARIA = real
check("节点数同步", t.get("connections") == 12)
check("做种数同步", t.get("num_seeders") == 5)
check("tracker数同步", t.get("tracker_count") == 3, str(t.get("tracker_count")))
check("连上节点有日志", any("已连上节点" in l["msg"] for l in t["log"]))

# 磁链元数据超时：0 节点、无元数据、超过时限 -> 明确报错
t2 = {"id": "b2", "kind": "magnet", "aria_gid": "g2", "status": "downloading", "name": "y",
      "size": 0, "done": 0, "speed": 0, "category": "种子", "log": [],
      "started": time.time() - app.BT_METADATA_TIMEOUT - 5,
      "bt_started": time.time() - app.BT_METADATA_TIMEOUT - 5}
app.STORE.tasks = [t2]
removed = []
class FakeAria2:
    def call(self, method, params=None):
        if method in ("aria2.forceRemove", "aria2.remove"): removed.append(params); return {}
        return {"totalLength": "0", "completedLength": "0", "downloadSpeed": "0", "uploadSpeed": "0",
                "connections": "0", "numSeeders": "0", "status": "active", "files": [], "bittorrent": {}}
app.ARIA = FakeAria2()
try: app.ENGINE.sync_aria()
finally: app.ARIA = real
check("元数据超时变失败", t2["status"] == "error", t2["status"])
check("超时报错人话", "元数据获取超时" in t2.get("error", "") and "自检" in t2["error"])
check("超时已从aria2移除", len(removed) == 1)

# 0 节点警告日志
t3 = {"id": "b3", "kind": "torrent", "aria_gid": "g3", "status": "downloading", "name": "z",
      "size": 100, "done": 0, "speed": 0, "category": "种子", "log": [],
      "started": time.time(), "bt_started": time.time(),
      "bt_zero_since": time.time() - app.BT_ZERO_PEER_WARN - 1}
app.ENGINE.bt_diagnose(t3, {"connections": 0, "numSeeders": 0, "numPieces": 5, "files": [1]})
check("0节点提示原因", any("没人做种" in l["msg"] and "防火墙" in l["msg"] for l in t3["log"]))

# 自检结构（沙箱无 aria2 时也要人话返回，不抛异常）
r = app.bt_selfcheck()
check("自检返回结构", isinstance(r.get("items"), list) and len(r["items"]) >= 4 and "summary" in r)
check("自检含tracker项", any("tracker" in i["name"] for i in r["items"]))


# 启动复用单个 aria2 会话：上次会话还活着时不新拉进程（防双会话抢端口/DHT）
import json as _json, threading as _th
from http.server import BaseHTTPRequestHandler as _H, ThreadingHTTPServer as _Srv
class _Rpc(_H):
    def log_message(self, *a): pass
    def do_POST(self):
        body = _json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        out = _json.dumps({"jsonrpc": "2.0", "id": "x", "result": {"version": "3.1.5"}}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
_srv = _Srv(("127.0.0.1", 0), _Rpc); _th.Thread(target=_srv.serve_forever, daemon=True).start()
_sess = os.path.join(app.DATA_DIR, "aria2-session.json")
with open(_sess, "w", encoding="utf-8") as f:
    _json.dump({"port": _srv.server_address[1], "secret": "s3cret", "pid": 12345}, f)
_spawned = []
_real_popen = app.subprocess.Popen
app.subprocess.Popen = lambda *a, **k: _spawned.append(a) or (_ for _ in ()).throw(AssertionError("不应新拉 aria2"))
try:
    _a = app.Aria2()
    check("启动复用已有aria2会话", _a.ensure() is True and _a.adopted and _a.port == _srv.server_address[1])
    check("复用时不新拉进程(单会话)", _spawned == [])
    check("再次ensure仍单会话", _a.ensure() is True and _spawned == [])
finally:
    app.subprocess.Popen = _real_popen
# 死会话：清掉会话文件，不误复用
with open(_sess, "w", encoding="utf-8") as f:
    _json.dump({"port": 1, "secret": "x", "pid": 1}, f)
_a2 = app.Aria2()
check("死会话不复用且清文件", _a2._try_reuse_session() is False and not os.path.exists(_sess))
_srv.shutdown()

# UI 静态
ui = open(os.path.join(ROOT, "src", "ui.html"), encoding="utf-8").read()
for needle in ("BT 连接自检", "setBtPort", "btSelfcheck", "做种", "1.4.0"):
    check(f"界面含 {needle}", needle in ui)

print(f"\n{len(fails)} failures")
raise SystemExit(1 if fails else 0)
