#!/usr/bin/env python3
"""v1.4.0 MotrixNext/Aria2 Next 内核：ED2K 分类、引擎文件校验、Linux 同版引擎 RPC 实测。"""
import hashlib, importlib.util, json, os, subprocess, tempfile, time, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["XBD_DATA"] = tempfile.mkdtemp(prefix="xbd-next-")
spec = importlib.util.spec_from_file_location("xbd_app", os.path.join(ROOT, "src", "app.py"))
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)
fails = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""), flush=True)
    if not ok: fails.append(name)
check("版本1.4.0", app.VERSION == "1.4.0", app.VERSION)
check("ED2K分类", app.classify_url("ed2k://|file|a.iso|123|ABC|/")[0] == "ed2k")
urls = app.extract_urls("ed2k://|file|a%20b.iso|123|ABC|/\nmagnet:?xt=urn:btih:abc")
check("ED2K提取", len(urls) == 2 and urls[0].startswith("ed2k://"), str(urls))
exe = os.path.join(ROOT, "vendor", "aria2-next", "aria2c.exe")
h = hashlib.sha256(open(exe, "rb").read()).hexdigest()
check("引擎SHA256", h == "d75ad2c0df54f55bfbbac368b891328e4d5cedafce2b7f78ce58663474b5b9ca", h[:16])
check("引擎PE32+", open(exe, "rb").read(2) == b"MZ")
for f in ("LICENSE-MotrixNext.txt", "COPYING-aria2-next.txt", "SOURCE.txt"):
    check("许可文件" + f, os.path.exists(os.path.join(ROOT, "vendor", "aria2-next", f)))
linux = "/tmp/aria2-next"
if os.path.exists(linux):
    ver = subprocess.run([linux, "--version"], capture_output=True, text=True).stdout
    check("引擎版本3.1.5", "aria2-next version 3.1.5" in ver and "ED2K" in ver)
    dl = tempfile.mkdtemp(prefix="xbd-next-dl-")
    proc = subprocess.Popen([linux, "--enable-rpc=true", "--rpc-listen-port=16801",
        "--rpc-listen-all=false", "--rpc-secret=t1", f"--dir={dl}", "--seed-time=0",
        "--enable-dht=true", "--listen-port=16891-16900", "--dht-listen-port=16891-16900",
        "--bt-peer-id-prefix=-XBD1300-", "--quiet=true"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    def rpc(method, params=None):
        body = json.dumps({"jsonrpc": "2.0", "id": "x", "method": method,
                           "params": ["token:t1"] + (params or [])}).encode()
        req = urllib.request.Request("http://127.0.0.1:16801/jsonrpc", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            out = json.loads(r.read().decode())
        if "error" in out: raise RuntimeError(out["error"].get("message"))
        return out["result"]
    try:
        for _ in range(50):
            try:
                v = rpc("aria2.getVersion"); break
            except Exception: time.sleep(0.1)
        check("RPC版本", v.get("version") == "3.1.5" and v.get("product") == "aria2-next", str(v.get("version")))
        gid = rpc("aria2.addUri", [["magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"],
                                   {"pause": "true", "bt-tracker": ",".join(app.public_trackers())}])
        check("磁力addUri", bool(gid), gid)
        rpc("aria2.unpause", [gid]); time.sleep(0.5)
        rpc("aria2.forcePause", [gid])
        st = {}
        for _ in range(30):  # Aria2 Next 暂停异步生效，轮询确认
            st = rpc("aria2.tellStatus", [gid])
            if st.get("status") == "paused": break
            time.sleep(0.2)
        check("forcePause生效", st.get("status") == "paused", st.get("status"))
        rpc("aria2.unpause", [gid]); time.sleep(0.5)
        st = rpc("aria2.tellStatus", [gid])
        check("unpause恢复", st.get("status") in ("active", "waiting"), st.get("status"))
        rpc("aria2.forceRemove", [gid])
        gid2 = rpc("aria2.addUri", [["ed2k://|file|test.iso|1048576|0123456789abcdef0123456789abcdef|/"],
                                    {"pause": "true"}])
        check("ED2K addUri", bool(gid2), gid2)
        rpc("aria2.forceRemove", [gid2])
    finally:
        try: rpc("aria2.shutdown")
        except Exception: proc.kill()
else:
    print("SKIP Linux引擎实测（/tmp/aria2-next 不存在）")
print("FAILURES", len(fails), fails)
raise SystemExit(1 if fails else 0)
