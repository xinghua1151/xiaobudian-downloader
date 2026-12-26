#!/usr/bin/env python3
"""v1.1.2 分块图铺满：aria2 bitfield 同步、HTTP 段进度、界面画布铺满逻辑。"""
import importlib.util, os, subprocess, sys, tempfile
os.environ["XBD_DATA"] = tempfile.mkdtemp(prefix="xbd-chunk-")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("xbd_app", os.path.join(ROOT, "src", "app.py"))
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)
fails = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not ok: fails.append(name)

# --- aria2 sync 带回 bitfield / piece_count ---
t = {"id": "t1", "kind": "torrent", "aria_gid": "gid1", "status": "downloading",
     "name": "x.mkv", "size": 0, "done": 0, "speed": 0, "category": "种子", "log": []}
app.STORE.tasks = [t]
class FakeAria:
    def call(self, method, params=None):
        assert method == "aria2.tellStatus"
        # 2163 片，前 1000 片完成
        bits = bytearray(271)
        for i in range(1000):
            bits[i >> 3] |= 1 << (7 - (i & 7))
        return {"totalLength": "18136380745", "completedLength": "8388608000",
                "downloadSpeed": "0", "uploadSpeed": "0", "connections": "3",
                "numPieces": "2163", "pieceLength": "8388608",
                "bitfield": bits.hex(), "status": "active", "files": []}
real_aria = app.ARIA
app.ARIA = FakeAria()
try:
    app.ENGINE.sync_aria()
finally:
    app.ARIA = real_aria
check("BT piece_count 同步", t.get("piece_count") == 2163, str(t.get("piece_count")))
check("BT bitfield 同步", len(t.get("bitfield", "")) == 542)
check("BT piece_length 同步", t.get("piece_length") == 8388608)
pub = app.public_task(t)
check("state 暴露 bitfield/piece_count", pub.get("piece_count") == 2163 and pub.get("bitfield"))

# 0 进度 BT：bitfield 全 0 也要带回（界面铺满灰格）
t2 = dict(t, id="t2", status="downloading", bitfield="", piece_count=0)
app.STORE.tasks = [t2]
class FakeAria0(FakeAria):
    def call(self, method, params=None):
        d = super().call(method, params)
        d["bitfield"] = "00" * 271; d["completedLength"] = "0"
        return d
app.ARIA = FakeAria0()
try:
    app.ENGINE.sync_aria()
finally:
    app.ARIA = real_aria
check("BT 0进度 bitfield 全零带回", t2.get("bitfield") == "00" * 271 and t2.get("piece_count") == 2163)

# --- 界面静态检查 ---
ui = open(os.path.join(ROOT, "src", "ui.html"), encoding="utf-8").read()
check("界面无暂无分块信息空白", "暂无分块信息" not in ui)
for needle in ("chunkCanvas", "bitfieldFracs", "seg_frac", "ResizeObserver", "roundRect",
               "#FFC21C", "#97CCEC", "#EDF2F7", "正在获取种子分片信息"):
    check(f"界面含 {needle}", needle in ui)
check("版本1.3.1", app.VERSION == "1.3.1" and "1.3.1" in ui)

# --- JS 逻辑真跑：抽 buildChunkModel/bitfieldFracs 用 node 验 ---
start = ui.index("let chunkModel=")
end = ui.index("function drawChunks(){")
js = ui[start:end] + r"""
const bf=new Uint8Array(271);for(let i=0;i<1000;i++)bf[i>>3]|=1<<(7-(i&7));
const hex=[...bf].map(b=>b.toString(16).padStart(2,"0")).join("");
let m=buildChunkModel({kind:"torrent",status:"downloading",piece_count:2163,bitfield:hex,percent:46.2});
console.log("BT",m.fracs.length,m.fracs.reduce((a,b)=>a+b,0),m.info);
m=buildChunkModel({kind:"torrent",status:"downloading",piece_count:2163,bitfield:"00".repeat(271),percent:0});
console.log("BT0",m.fracs.length,m.fracs.reduce((a,b)=>a+b,0));
m=buildChunkModel({kind:"torrent",status:"downloading",piece_count:0,bitfield:"",percent:0});
console.log("BTmeta",m.placeholder,m.info);
m=buildChunkModel({kind:"http",status:"downloading",seg_frac:[1,0.5,0,0.25],percent:43.8,chunks:[2,1,0,1]});
console.log("HTTP",m.fracs.join(","),[...m.doing].join(","));
m=buildChunkModel({kind:"http",status:"paused",seg_frac:[1,0.5],percent:75,chunks:[2,1]});
console.log("PAUSED",m.doing.size);
m=buildChunkModel(null);
console.log("NONE",m.placeholder,m.info);
m=buildChunkModel({kind:"torrent",status:"done",piece_count:2163,bitfield:hex,percent:100});
console.log("DONE",m.fracs.length,m.fracs.every(f=>f===1));
"""
r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
out = r.stdout
print(out)
check("node 跑通", r.returncode == 0, r.stderr[:200])
check("BT 2163片1000完成", "BT 2163 1000" in out)
check("BT 0进度铺满灰格数据", "BT0 2163 0" in out)
check("BT 元数据未到占位", "BTmeta true" in out)
check("HTTP 段进度+doing", "HTTP 1,0.5,0,0.25 1,2,3" in out)
check("暂停无闪烁doing", "PAUSED 0" in out)
check("无选中占位", "NONE true" in out)
check("完成全蓝数据", "DONE 2163 true" in out)

print(f"\n{len(fails)} failures")
sys.exit(1 if fails else 0)
