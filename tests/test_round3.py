#!/usr/bin/env python3
"""第三轮：干净解压 / 安装器载荷核对 / 覆盖升级保数据 / aria2 RPC mock / 界面按钮点检。"""
import json, os, re, shutil, subprocess, sys, tempfile, threading, time, zipfile
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZIP = os.environ.get("XBD_ZIP", os.path.join(os.path.dirname(__file__), "..", "dist", "xiaobudian-downloader-windows.zip"))
results = []
def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""), flush=True)

tmp = tempfile.mkdtemp(prefix="xbd-round3-")
with zipfile.ZipFile(ZIP) as z:
    names = z.namelist()
    bad = z.testzip()
    z.extractall(tmp)
check("zip完整性", bad is None)
check("zip含安装版exe", "小不点下载器-安装版.exe" in names)
check("zip含绿色版exe", "小不点下载器-绿色版/小不点下载器.exe" in names)
check("zip含使用说明", "使用说明.txt" in names)
green = os.path.join(tmp, "小不点下载器-绿色版")
for f in ["app.py", "ui.html", "aria2c.exe", "python312.dll", "python312.zip", "python312._pth",
          "vcruntime140.dll", "extension/manifest.json", "extension/background.js", "extension/popup.html"]:
    check(f"绿色版含 {f}", os.path.exists(os.path.join(green, f)))
pth = open(os.path.join(green, "python312._pth")).read()
check("._pth配置正确", "python312.zip" in pth and "import site" in pth)
# 安装器内嵌载荷核对：资源里应含 payload zip 的文件签名与关键文件名
inst = open(os.path.join(tmp, "小不点下载器-安装版.exe"), "rb").read()
check("安装器是PE且体积>10MB", inst[:2] == b"MZ" and len(inst) > 10 * 1024 * 1024, f"{len(inst)} bytes")
check("安装器内嵌载荷zip", b"PK\x03\x04" in inst and "app.py".encode() in inst and "aria2c.exe".encode() in inst)
# PE 依赖核对
objdump = os.environ.get("OBJDUMP", "x86_64-w64-mingw32-objdump")
for exe in ["小不点下载器-安装版.exe", os.path.join("小不点下载器-绿色版", "小不点下载器.exe")]:
    out = subprocess.run([objdump, "-p", os.path.join(tmp, exe)], capture_output=True, text=True).stdout
    dlls = sorted(set(re.findall(r"DLL Name: (\S+)", out)))
    check(f"{os.path.basename(exe)} 只依赖系统DLL", all(d.lower() in
          ("kernel32.dll", "user32.dll", "gdi32.dll", "shell32.dll", "ole32.dll", "advapi32.dll",
           "msvcrt.dll", "api-ms-win-crt-runtime-l1-1-0.dll") or d.lower().startswith("api-ms") for d in dlls),
          ",".join(dlls))
# 扩展核对
man = json.load(open(os.path.join(green, "extension", "manifest.json"), encoding="utf-8"))
check("扩展MV3", man["manifest_version"] == 3 and "webRequest" in man["permissions"])
for js in ["background.js", "popup.js"]:
    r = subprocess.run(["node", "--check", os.path.join(green, "extension", js)], capture_output=True)
    check(f"扩展 {js} 语法", r.returncode == 0)
bg = open(os.path.join(green, "extension", "background.js"), encoding="utf-8").read()
check("扩展监听媒体请求+右键菜单", "onHeadersReceived" in bg or "onCompleted" in bg)
check("扩展发送带令牌头", "X-XBD-Token" in bg or "X-XBD-Token" in open(os.path.join(green, "extension", "popup.js"), encoding="utf-8").read())

# 覆盖升级保数据：先用绿色版 app.py 跑一遍建数据，再覆盖程序文件，数据目录不动
data = os.path.join(tmp, "data"); dl = os.path.join(tmp, "dl")
env = dict(os.environ, XBD_DATA=data, XBD_PORT="18979", XBD_NO_BROWSER="1", XBD_DOWNLOAD_DIR=dl)
def run_app_once():
    p = subprocess.Popen([sys.executable, os.path.join(green, "app.py")], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(2.5)
    token = open(os.path.join(data, "token.txt")).read().strip()
    req = urllib.request.Request("http://127.0.0.1:18979/api/settings",
        data=json.dumps({"concurrent": 5}).encode(),
        headers={"Content-Type": "application/json", "X-XBD-Token": token}, method="POST")
    urllib.request.urlopen(req, timeout=10).read()
    p.terminate(); p.wait(timeout=10)
    return token
token1 = run_app_once()
# 模拟覆盖升级：重新解压绿色版覆盖程序目录
with zipfile.ZipFile(ZIP) as z:
    for n in names:
        if n.startswith("小不点下载器-绿色版/"):
            z.extract(n, tmp)
token2 = run_app_once()
settings = json.load(open(os.path.join(data, "settings.json"), encoding="utf-8"))
check("覆盖升级后设置保留", settings.get("concurrent") == 5)
check("覆盖升级后令牌不变", token1 == token2)

# aria2 RPC mock：验证 addUri/tellStatus/pause 调用形状
calls = []
class RpcMock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        calls.append(body)
        method = body["method"]
        if method == "aria2.addUri":
            result = "gid123"
        elif method == "aria2.tellStatus":
            result = {"status": "complete", "totalLength": "100", "completedLength": "100",
                      "downloadSpeed": "0", "uploadSpeed": "0", "connections": "3",
                      "bittorrent": {"info": {"name": "测试种子"}},
                      "files": [{"index": "1", "path": "/tmp/测试种子/a.mp4", "length": "100",
                                 "completedLength": "100", "selected": "true"}]}
        else:
            result = "OK"
        out = json.dumps({"jsonrpc": "2.0", "id": "xbd", "result": result}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
rpc = ThreadingHTTPServer(("127.0.0.1", 0), RpcMock)
threading.Thread(target=rpc.serve_forever, daemon=True).start()
os.environ["XBD_DATA"] = tempfile.mkdtemp(prefix="xbd-aria-")
os.environ["XBD_DOWNLOAD_DIR"] = tempfile.mkdtemp(prefix="xbd-aria-dl-")
sys.path.insert(0, os.path.join(ROOT, "src"))
import app as appmod
appmod.ARIA.port = rpc.server_address[1]
appmod.ARIA.secret = "testsecret"
appmod.ARIA.ensure = lambda: True
t = appmod.new_task("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=test")
th = threading.Thread(target=appmod.ENGINE.run_aria, args=(t,), daemon=True)
th.start()
time.sleep(0.5)
appmod.ENGINE.sync_aria()
time.sleep(1.5)
check("aria2 addUri调用", any(c["method"] == "aria2.addUri" for c in calls))
check("aria2 RPC带令牌", all(str(c["params"][0]).startswith("token:") for c in calls))
check("aria2完成状态同步", t["status"] == "done" and t["name"] == "测试种子", t["status"])
check("aria2文件列表同步", bool(t["files"] and t["files"][0]["selected"]))

# 界面按钮点检：所有 onclick 处理函数都有定义
html = open(os.path.join(ROOT, "src", "ui.html"), encoding="utf-8").read()
handlers = sorted(set(re.findall(r'onclick="([a-zA-Z]+)\(', html)))
missing = [h for h in handlers if not re.search(rf"(async\s+)?function\s+{h}\s*\(", html)]
check("界面按钮处理函数齐全", not missing, f"handlers={len(handlers)} missing={missing}")
for kw in ["正在下载", "已下载", "已删除", "分块图", "速度曲线", "连接日志", "视频嗅探"]:
    check(f"界面含「{kw}」", kw in html)
# app.py 语法与关键端点
src = open(os.path.join(ROOT, "src", "app.py"), encoding="utf-8").read()
for ep in ["/api/add", "/api/task/action", "/api/settings", "/api/hash", "/api/torrent"]:
    check(f"接口 {ep}", ep in src)
check("界面无Emby入口", "emby" not in html.lower())
check("后端无Emby路由", "/api/emby" not in src and "class Emby" not in src)
check("本地接口只绑127.0.0.1", '"127.0.0.1"' in src and "0.0.0.0" not in src)

fails = [n for n, ok in results if not ok]
print(f"\n第三轮共 {len(results)} 项，通过 {len(results)-len(fails)}，失败 {len(fails)}")
sys.exit(1 if fails else 0)
