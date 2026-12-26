#!/usr/bin/env python3
"""v1.4.0 yt-dlp 视频专项：识别/解析/清晰度/合集选集/MP4/MP3/暂停续传/删除冻结/组件校验/DRM 报错。
用 mock yt-dlp（本地脚本）跑全链路；真 yt-dlp 本地媒体实测见报告（沙箱手动跑）。"""
import hashlib, importlib.util, json, os, stat, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="xbd-video-unit-")
os.environ["XBD_DATA"] = os.path.join(TMP, "data")
os.environ["XBD_DOWNLOAD_DIR"] = os.path.join(TMP, "downloads")

# ---- mock yt-dlp ----
MOCK = os.path.join(TMP, "yt-dlp")
with open(MOCK, "w", encoding="utf-8") as f:
    f.write(r'''#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
url = args[-1]
if "-J" in args:
    if "playlist" in url and "--flat-playlist" in args:
        print(json.dumps({"_type": "playlist", "title": "测试合集", "entries": [
            {"title": "第一集", "duration": 60}, {"title": "第二集", "duration": 70},
            {"title": "第三集", "duration": 80}]})); sys.exit(0)
    if "drm" in url:
        print("ERROR: This video is DRM protected", file=sys.stderr); sys.exit(1)
    print(json.dumps({"title": "测试视频标题", "uploader": "测试UP", "duration": 125,
        "extractor_key": "Youtube",
        "formats": [
            {"height": 1080, "vcodec": "avc1", "acodec": "none", "filesize_approx": 80000000},
            {"height": 720, "vcodec": "avc1", "acodec": "none", "filesize_approx": 40000000},
            {"height": 360, "vcodec": "avc1", "acodec": "mp4a", "filesize": 10000000},
            {"height": None, "vcodec": "none", "acodec": "mp4a", "filesize_approx": 3000000}],
        "subtitles": {"zh-Hans": [{}]}, "automatic_captions": {"en": [{}]}}))
    sys.exit(0)
# download mode
out_tpl = args[args.index("-o") + 1]
workdir = os.path.dirname(out_tpl)
os.makedirs(workdir, exist_ok=True)
audio = "-x" in args
ext = "mp3" if audio else "mp4"
part = os.path.join(workdir, "测试视频标题." + ext + ".part")
final = os.path.join(workdir, "测试视频标题." + ext)
slow = "slow" in url
have = os.path.getsize(part) if os.path.exists(part) else 0
total = 100000
print("[info] 测试视频标题", flush=True)
print("[download] Destination: " + part, flush=True)
with open(part, "ab") as fh:
    while have < total:
        step = min(20000, total - have)
        fh.write(b"x" * step); fh.flush(); have += step
        print(f"XBDPROG {have} {total} {total} 50000 2", flush=True)
        if slow:
            time.sleep(0.6)
os.replace(part, final)
if not audio:
    print("[Merger] Merging formats into \"" + final + "\"", flush=True)
else:
    print("[ExtractAudio] Destination: " + final, flush=True)
sys.exit(0)
''')
os.chmod(MOCK, os.stat(MOCK).st_mode | stat.S_IEXEC)
FFMPEG = os.path.join(TMP, "ffmpeg")
open(FFMPEG, "wb").write(b"fake-ffmpeg")
os.environ["XBD_YTDLP"] = MOCK
os.environ["XBD_FFMPEG"] = FFMPEG

spec = importlib.util.spec_from_file_location("xbd_app_video", os.path.join(ROOT, "src", "app.py"))
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)
fails = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""), flush=True)
    if not ok: fails.append(name)

check("版本1.4.0", app.VERSION == "1.4.0", app.VERSION)
check("YouTube识别视频", app.classify_url("https://www.youtube.com/watch?v=abc")[0] == "video")
check("B站识别视频", app.classify_url("https://www.bilibili.com/video/BV1xx")[0] == "video")
check("直链不误判", app.classify_url("https://example.com/movie.mp4")[0] == "http")
check("组件就绪(mock)", app.VIDEO_COMPONENTS.ready())

# 解析：清晰度/字幕/合集
info = app.resolve_video("https://www.youtube.com/watch?v=abc")
check("解析标题时长", info["title"] == "测试视频标题" and info["duration"] == 125, str(info)[:160])
check("解析清晰度", [q["height"] for q in info["qualities"]] == [1080, 720, 360], str(info["qualities"]))
check("1080p大小含音频", info["qualities"][0]["size"] == 83000000, str(info["qualities"][0]))
check("解析字幕", "zh-Hans" in info["subtitles"] and "en" in info["subtitles"], str(info["subtitles"]))
pl = app.resolve_video("https://www.youtube.com/playlist?list=x")
check("合集解析", pl["is_playlist"] and pl["count"] == 3 and pl["episodes"][1]["title"] == "第二集", str(pl)[:160])
try:
    app.resolve_video("https://www.youtube.com/watch?v=drm")
    check("DRM报错", False)
except RuntimeError as e:
    check("DRM报错", "DRM" in str(e), str(e))

# 参数组装
t0 = {"url": "https://www.youtube.com/watch?v=abc", "video_height": 720,
      "video_audio_only": False, "video_subs": True, "playlist_index": 2,
      "speed_limit_kbps": 500}
a = app.build_ytdlp_args(t0, MOCK, FFMPEG, "/tmp/wd")
check("参数清晰度字幕选集限速", any("height<=720" in x for x in a) and "--embed-subs" in a
      and a[a.index("--playlist-items") + 1] == "2" and "500K" in a, " ".join(a))

def run_task_sync(t):
    ev = threading.Event(); app.ENGINE.running[t["id"]] = ev
    t["status"] = "downloading"
    app.ENGINE.run_task(t, ev)
    return ev

# MP4 下载全链路
app.STORE.tasks = []
t = app.new_task("https://www.youtube.com/watch?v=abc",
                 {"title": "测试视频标题", "video_height": 720, "video_subs": True})
check("新建视频任务分类", t["kind"] == "video" and t["category"] == "视频", str(t)[:160])
run_task_sync(t)
check("MP4下载完成", t["status"] == "done" and os.path.isfile(t["path"])
      and t["path"].endswith(".mp4") and os.path.getsize(t["path"]) == 100000,
      f"{t['status']} {t.get('path')} {t.get('error')}")
check("MP4落分类目录", "视频" in t["path"], t["path"])

# MP3
t2 = app.new_task("https://www.bilibili.com/video/BV1xx", {"video_audio_only": True})
run_task_sync(t2)
check("MP3下载完成", t2["status"] == "done" and t2["path"].endswith(".mp3")
      and t2["category"] == "音频", f"{t2['status']} {t2.get('path')}")

# 暂停杀进程保留分片，继续续传完成
def make_handler():
    h = object.__new__(app.Handler); h.sent = []
    h._send = lambda code, obj: h.sent.append((code, obj))
    return h

t3 = app.new_task("https://www.youtube.com/watch?v=slow1", {"video_height": 360})
th = threading.Thread(target=run_task_sync, args=(t3,), daemon=True); th.start()
time.sleep(1.4)
h = make_handler(); h.task_action({"ids": [t3["id"]], "action": "pause"})
th.join(timeout=10)
part = os.path.join(app.PARTS_DIR, t3["id"], "video", "测试视频标题.mp4.part")
check("暂停停进程保分片", t3["status"] == "paused" and t3["speed"] == 0
      and os.path.isfile(part) and 0 < os.path.getsize(part) < 100000,
      f"{t3['status']} part={os.path.getsize(part) if os.path.exists(part) else -1}")
h.task_action({"ids": [t3["id"]], "action": "resume"})
check("继续排队", t3["status"] == "queued" and not t3["pause_requested"])
run_task_sync(t3)
check("续传完成", t3["status"] == "done" and os.path.getsize(t3["path"]) == 100000, t3["status"])

# 删除即停冻结
t4 = app.new_task("https://www.youtube.com/watch?v=slow2", {})
th = threading.Thread(target=run_task_sync, args=(t4,), daemon=True); th.start()
time.sleep(1.4)
h.task_action({"ids": [t4["id"]], "action": "delete"})
th.join(timeout=10)
done0 = t4["done"]
time.sleep(1.2)
pub = app.public_task(t4)
check("删除冻结不读数", t4["status"] == "deleted" and pub["speed"] == 0
      and pub["eta_sec"] is None and t4["done"] == done0,
      f"{t4['status']} done={t4['done']}->{done0}")

# 组件校验下载（本地 HTTP）
payload = b"component-bytes" * 1000
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Length", str(len(payload))); self.end_headers()
        self.wfile.write(payload)
    def log_message(self, *a): pass
srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
dest = os.path.join(TMP, "comp.bin")
app.download_verified(f"http://127.0.0.1:{srv.server_address[1]}/x", dest,
                      hashlib.sha256(payload).hexdigest(), "测试组件")
check("组件校验下载", open(dest, "rb").read() == payload)
try:
    app.download_verified(f"http://127.0.0.1:{srv.server_address[1]}/x", dest, "0" * 64, "测试组件")
    check("校验不过拒绝", False)
except RuntimeError as e:
    check("校验不过拒绝", "校验失败" in str(e) and not os.path.exists(dest + ".tmp"), str(e))
srv.shutdown()

# 界面/扩展入口
ui = open(os.path.join(ROOT, "src", "ui.html"), encoding="utf-8").read()
check("界面视频选项", all(x in ui for x in ("newVideo", "videoQuality", "resolveVideo", "1.4.0")))
popup = open(os.path.join(ROOT, "extension", "popup.html"), encoding="utf-8").read()
bg = open(os.path.join(ROOT, "extension", "background.js"), encoding="utf-8").read()
check("扩展发送当前页视频", "btnSendPageVideo" in popup and "xbd-download-video" in bg
      and "force_video" in bg)
check("组件固定版本哈希", app.YTDLP_VERSION == "2026.12.12" and len(app.YTDLP_SHA256) == 64
      and len(app.FFMPEG_SHA256) == 64)

print(f"\n{'全部通过' if not fails else '失败: ' + ', '.join(fails)}")
sys.exit(1 if fails else 0)
