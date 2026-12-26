#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小不点个人下载器 v1.4.0 — Windows 版（MotrixNext/Aria2 Next 内核 + yt-dlp 视频）
原生 exe 启动器内嵌 Python 运行时运行本文件；界面为本地三栏经典布局（仿网际快车结构、原创实现）。
只下载用户有权获取的内容；不绕 DRM/付费墙/会员限速。
数据目录：%LOCALAPPDATA%\\XiaobudianDownloader\\data（安装版/绿色版共用，覆盖升级不丢）；
可用环境变量 XBD_DATA 指定（测试用）。
"""
import base64, ctypes, hashlib, json, os, re, shutil, socket, subprocess, sys, threading, time, traceback
import urllib.request, urllib.error, urllib.parse, uuid, zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_NAME = "小不点下载器"
VERSION = "1.4.0"
ENGINE_NAME = "Aria2 Next 3.1.5（MotrixNext/Rayburst 内核）"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IS_WIN = os.name == "nt"

def default_data_dir():
    if os.environ.get("XBD_DATA"):
        return os.environ["XBD_DATA"]
    if IS_WIN:
        root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(root, "XiaobudianDownloader", "data")
    return os.path.join(BASE_DIR, "data")

DATA_DIR = default_data_dir()
PARTS_DIR = os.path.join(DATA_DIR, "parts")
os.makedirs(PARTS_DIR, exist_ok=True)
PORT_PREF = int(os.environ.get("XBD_PORT", "18777"))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) XiaobudianDownloader/1.4.0"

CATEGORIES = ["视频", "音频", "图片", "文档", "压缩包", "软件", "种子", "其他"]
EXT_CAT = {}
for _c, _exts in {
    "视频": "mp4 mkv avi mov webm flv ts m4v wmv rmvb mpg mpeg",
    "音频": "mp3 flac wav m4a ogg aac wma ape opus",
    "图片": "jpg jpeg png gif webp bmp svg ico tif tiff heic avif",
    "文档": "pdf doc docx xls xlsx ppt pptx txt md epub mobi chm rtf csv",
    "压缩包": "zip rar 7z tar gz bz2 xz iso img cab",
    "软件": "exe msi apk dmg deb rpm bat ps1 com scr jar",
    "种子": "torrent",
}.items():
    for _e in _exts.split():
        EXT_CAT[_e] = _c
DANGEROUS_EXT = {"exe", "msi", "bat", "cmd", "ps1", "scr", "com", "vbs", "js", "jar", "apk", "dll", "reg", "hta", "lnk"}
NETDISK_PATTERNS = [
    (r"pan\.baidu\.com", "百度网盘分享链接"),
    (r"(aliyundrive|alipan)\.com", "阿里云盘分享链接"),
    (r"pan\.quark\.cn", "夸克网盘分享链接"),
    (r"123pan\.com|123684\.com", "123云盘分享链接"),
    (r"lanzou[a-z]*\.com|lanzoui\.com", "蓝奏云分享链接"),
    (r"pan\.xunlei\.com", "迅雷云盘分享链接"),
    (r"115\.com", "115网盘分享链接"),
    (r"cloud\.189\.cn", "天翼云盘分享链接"),
    (r"drive\.google\.com", "Google Drive 分享链接"),
    (r"mega\.nz", "MEGA 分享链接"),
]

def now():
    return time.time()

def fmt_size(n):
    if n is None or n < 0:
        return "未知"
    for u in ["B", "KB", "MB", "GB", "TB"]:
        if n < 1024 or u == "TB":
            return f"{n:.1f} {u}" if u != "B" else f"{int(n)} B"
        n /= 1024.0

def sanitize_filename(name, fallback="未命名文件"):
    name = urllib.parse.unquote(str(name or "")).strip()
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not name:
        name = fallback
    stem, dot, ext = name.rpartition(".")
    if stem.upper() in {"CON", "PRN", "AUX", "NUL"} or re.match(r"^(COM|LPT)[1-9]$", stem.upper()):
        name = "_" + name
    if len(name) > 180:
        name = name[:160] + (dot + ext[:16] if dot else "")
    return name

def category_of(name):
    ext = name.rpartition(".")[2].lower() if "." in name else ""
    return EXT_CAT.get(ext, "其他")

def redact(s):
    s = str(s)
    s = re.sub(r"([?&](?:token|api_key|apikey|passkey|key|auth|password|pwd|sign|signature)=)[^&\s]+", r"\1***", s, flags=re.I)
    s = re.sub(r"(magnet:\?[^ \s]*?)(&tr=[^&\s]+)", r"\1", s)
    return s[:500]

def atomic_write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)

def load_json(path, default):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default

# ---------- 设置与任务存储 ----------
DEFAULT_SETTINGS = {
    "download_dir": os.environ.get("XBD_DOWNLOAD_DIR") or os.path.join(os.path.expanduser("~"), "Downloads", "小不点下载"),
    "concurrent": 3, "threads": 8, "speed_limit_kbps": 0, "retries": 3,
    "rename_policy": "auto", "auto_category": True, "theme": "light",
    "seed_minutes": 0, "upload_limit_kbps": 0, "clipboard_watch": False,
    "bt_listen_port": 6881, "bt_max_peers": 100,
    "saved_at": "",
}

class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self.settings_path = os.path.join(DATA_DIR, "settings.json")
        self.tasks_path = os.path.join(DATA_DIR, "tasks.json")
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings.update(load_json(self.settings_path, {}))
        if os.environ.get("XBD_DOWNLOAD_DIR"):
            self.settings["download_dir"] = os.environ["XBD_DOWNLOAD_DIR"]
        self.tasks = load_json(self.tasks_path, [])
        for t in self.tasks:
            if t.get("status") == "deleted" or t.get("delete_requested"):
                # 已删除优先于暂停：重启不复活、不恢复读数（v1.3.1）
                t["status"] = "deleted"; t["delete_requested"] = True; t["pause_requested"] = False
                t["upload_speed"] = 0; t["connections"] = 0; t["num_seeders"] = 0
            elif t.get("pause_requested") or t.get("status") == "paused":
                # 用户手动暂停过的任务重启后保持暂停，不自动恢复
                t["pause_requested"] = True
                t["status"] = "paused"
            elif t.get("status") in ("downloading", "waiting"):
                t["status"] = "queued"  # 重启恢复：未下完的自动排队续传
            t["speed"] = 0
            t.setdefault("log", [])
            t.setdefault("chunks", [])
            t.setdefault("speed_hist", [])
            t.pop("emby_"+"target", None); t.pop("emby_in_library", None)  # 1.1.0 已取消该功能，清理旧任务字段（target_path 保留）
        self._save_timer = None

    def save_settings(self):
        with self.lock:
            self.settings["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            atomic_write_json(self.settings_path, self.settings)

    def save_tasks(self, immediate=False):
        def _do():
            with self.lock:
                safe = []
                for t in self.tasks:
                    c = dict(t)
                    c["headers"] = {}  # 请求头可能含令牌，绝不落盘
                    safe.append(c)
                atomic_write_json(self.tasks_path, safe)
        if immediate:
            _do()
            return
        if self._save_timer and self._save_timer.is_alive():
            return
        self._save_timer = threading.Timer(1.5, _do)
        self._save_timer.daemon = True
        self._save_timer.start()


    def get(self, tid):
        for t in self.tasks:
            if t["id"] == tid:
                return t
        return None

STORE = Store()

def task_log(t, msg):
    t.setdefault("log", []).append({"ts": time.strftime("%H:%M:%S"), "msg": redact(msg)})
    t["log"] = t["log"][-120:]

# ---------- 全局限速 ----------
class RateLimiter:
    def __init__(self):
        self.lock = threading.Lock()
        self.window_start = now()
        self.window_bytes = 0

    def throttle(self, nbytes, limit_kbps):
        if not limit_kbps or limit_kbps <= 0:
            return
        limit = limit_kbps * 1024
        while True:
            with self.lock:
                t = now()
                if t - self.window_start >= 1.0:
                    self.window_start = t
                    self.window_bytes = 0
                if self.window_bytes + nbytes <= limit:
                    self.window_bytes += nbytes
                    return
                wait = 1.0 - (t - self.window_start)
            time.sleep(max(0.02, min(wait, 0.5)))

LIMITER = RateLimiter()

def http_open(url, headers=None, timeout=30):
    h = {"User-Agent": UA, "Accept-Encoding": "identity"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    return urllib.request.urlopen(req, timeout=timeout)

def filename_from_response(resp, url):
    cd = resp.headers.get("Content-Disposition", "")
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd, re.I)
    if m:
        return sanitize_filename(m.group(1))
    m = re.search(r'filename="?([^";]+)"?', cd, re.I)
    if m:
        return sanitize_filename(m.group(1))
    path = urllib.parse.urlparse(resp.geturl() or url).path
    name = sanitize_filename(path.rsplit("/", 1)[-1], "")
    return name or "未命名文件"

def classify_url(url):
    u = url.strip()
    if u.lower().startswith("magnet:"):
        return "magnet", ""
    if u.lower().startswith("ed2k://"):
        return "ed2k", ""
    low = u.lower().split("?")[0]
    if low.endswith(".m3u8"):
        return "m3u8", ""
    if low.endswith(".mpd"):
        return "mpd", ""
    if low.endswith(".torrent"):
        return "torrent_url", ""
    for pat, label in NETDISK_PATTERNS:
        if re.search(pat, u, re.I):
            # 分享页不是直链：如实提示，不破解
            if re.search(r"/s/|share|/file/|/drive/|folders?/", u, re.I) or "pan.baidu" in u:
                return "netdisk_share", label
            return "http", label
    if u.lower().startswith(("http://", "https://")):
        if is_video_page_url(u):
            return "video", ""
        return "http", ""
    return "unknown", ""

# yt-dlp 支持的常见视频页面（只认页面链接；直链文件仍按直链下）
VIDEO_PAGE_HOSTS = (
    "youtube.com", "youtu.be", "bilibili.com", "b23.tv", "vimeo.com",
    "tiktok.com", "douyin.com", "ixigua.com", "twitch.tv", "dailymotion.com",
    "nicovideo.jp", "twitter.com", "x.com", "instagram.com", "youku.com",
    "iqiyi.com", "v.qq.com", "mgtv.com", "sohu.com", "acfun.cn",
    "soundcloud.com", "bandcamp.com", "reddit.com", "facebook.com",
)
def is_video_page_url(url):
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return False
    if not any(host == h or host.endswith("." + h) for h in VIDEO_PAGE_HOSTS):
        return False
    path = urllib.parse.urlparse(url).path.lower()
    # 直链文件不算视频页面
    return not re.search(r"\.(mp4|mkv|webm|mp3|m4a|zip|exe|iso|pdf|torrent)$", path)

def extract_urls(text):
    urls = []
    for line in re.split(r"[\s\r\n]+", text or ""):
        line = line.strip().strip(",;，。")
        if not line:
            continue
        m = re.search(r"(magnet:\?[^\s]+|ed2k://[^\s]+|https?://[^\s]+)", line, re.I)
        if m:
            urls.append(m.group(1))
    # 提取码提示
    return urls


# ---------- BT 连接（公共 tracker / DHT） ----------
# 公共 tracker：ngosang/trackerslist trackers_best 2026-12-25 版，随包 trackers.txt 固定，
# 不自动更新；私有种子不注入。旧版无 tracker、无 DHT 入口/持久化，磁链只能靠冷启动 DHT，
# 基本连不上节点——这是 v1.2.0 修复的根因。
PUBLIC_TRACKERS_FALLBACK = [
    "udp://tracker.opentrackr.org:1337/announce", "udp://open.stealth.si:80/announce",
    "udp://open.demonii.com:1337/announce", "udp://open.tracker.cl:1337/announce",
    "udp://exodus.desync.com:6969/announce", "udp://tracker.qu.ax:6969/announce",
    "udp://tracker.torrent.eu.org:451/announce", "udp://tracker.theoks.net:6969/announce",
    "udp://tracker-udp.gbitt.info:80/announce", "udp://tracker.corpscorp.online:80/announce",
    "udp://tracker.startwork.cv:1337/announce", "udp://tracker.bittor.pw:1337/announce",
    "udp://tracker2.dler.org:80/announce", "udp://tracker.dler.org:6969/announce",
    "udp://explodie.org:6969/announce", "http://tracker.dler.com:6969/announce",
    "udp://retracker01-msk-virt.corbina.net:80/announce", "udp://tracker.t-rb.org:6969/announce",
    "udp://tracker.ixuexi.click:6969/announce", "udp://tracker.edkj.club:6969/announce",
]
DHT_ENTRY = "router.bittorrent.com:6881"
BT_METADATA_TIMEOUT = 180   # 磁链元数据超时（秒），到时明确报错可重试
BT_ZERO_PEER_WARN = 60      # 0 节点持续多久在日志里提示可能原因

def public_trackers():
    try:
        lines = open(os.path.join(BASE_DIR, "trackers.txt"), encoding="utf-8").read().splitlines()
        lst = [x.strip() for x in lines if x.strip() and not x.strip().startswith("#")]
        if lst:
            return lst
    except Exception:
        pass
    return list(PUBLIC_TRACKERS_FALLBACK)

def torrent_is_private(t):
    """解析 .torrent 的 info.private；解析不了按公开处理。磁链无法判断，按公开。"""
    data = t.get("torrent_b64", "")
    if not data:
        return False
    try:
        raw = base64.b64decode(data)
        def parse(i):
            c = raw[i:i+1]
            if c == b"i":
                j = raw.index(b"e", i); return int(raw[i+1:j]), j + 1
            if c == b"l":
                i += 1; out = []
                while raw[i:i+1] != b"e":
                    v, i = parse(i); out.append(v)
                return out, i + 1
            if c == b"d":
                i += 1; out = {}
                while raw[i:i+1] != b"e":
                    k, i = parse(i); v, i = parse(i); out[k] = v
                return out, i + 1
            j = raw.index(b":", i); n = int(raw[i:j])
            return raw[j+1:j+1+n], j + 1 + n
        root, _ = parse(0)
        return bool(root.get(b"info", {}).get(b"private", 0))
    except Exception:
        return False

def bt_task_options(t):
    """添加 BT 任务时的 aria2 选项：公开任务注入公共 tracker，私有种子不注入。"""
    opts = {}
    if not torrent_is_private(t):
        opts["bt-tracker"] = ",".join(public_trackers())
    return opts

def bt_zero_peer_hint(t):
    return ("已持续一段时间连不上任何节点。可能原因：①这个种子/磁链没人做种；"
            "②网络 UDP 受限或防火墙拦了 aria2c（首次运行请在 Windows 防火墙弹窗里允许 aria2c）；"
            "③tracker 失效。可先点设置里的「BT 连接自检」确认工具这边正常，再换个种子对比。")

# ---------- aria2 RPC（磁力/种子） ----------
class Aria2:
    def __init__(self):
        self.proc = None
        self.port = None
        self.secret = uuid.uuid4().hex
        self.lock = threading.Lock()
        self.bt_port = None
        self.adopted = False  # 复用了上次启动留下的 aria2 会话（本进程不是父进程）

    def _session_path(self):
        return os.path.join(DATA_DIR, "aria2-session.json")

    def _save_session(self):
        try:
            p = self._session_path()
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"port": self.port, "secret": self.secret,
                           "pid": self.proc.pid if self.proc else None}, f)
            try: os.chmod(p, 0o600)
            except Exception: pass
        except Exception:
            pass

    def _clear_session(self):
        try: os.remove(self._session_path())
        except Exception: pass

    def _try_reuse_session(self):
        """应用重启后复用上次的 aria2 会话，避免旧进程成孤儿、新启动再拉一个成双会话
        （双会话会抢 BT 监听端口与 DHT 路由表）。会话文件在数据目录，含 RPC 密钥不外发。"""
        try:
            with open(self._session_path(), encoding="utf-8") as f:
                s = json.load(f)
            port, secret = int(s["port"]), str(s["secret"])
        except Exception:
            return False
        old_port, old_secret = self.port, self.secret
        self.port, self.secret = port, secret
        try:
            self.call("aria2.getVersion")
        except Exception:
            self.port, self.secret = old_port, old_secret
            self._clear_session()
            return False
        self.adopted = True
        return True

    def exe_path(self):
        if not IS_WIN:
            return shutil.which("aria2c")
        for p in [os.path.join(BASE_DIR, "aria2c.exe"), os.path.join(BASE_DIR, "aria2", "aria2c.exe"),
                  os.path.join(BASE_DIR, "..", "vendor", "aria2", "aria2c.exe")]:
            if os.path.exists(p):
                return p
        return shutil.which("aria2c")

    def ensure(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return True
            if self.adopted:
                try:
                    self.call("aria2.getVersion")
                    return True
                except Exception:
                    self.adopted = False
                    self._clear_session()
            if self._try_reuse_session():
                return True
            exe = self.exe_path()
            if not exe:
                return False
            # 找空闲端口
            s = socket.socket(); s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]; s.close()
            bt_port = int(STORE.settings.get("bt_listen_port", 6881) or 6881)
            bt_port = max(1024, min(65500, bt_port))
            self.bt_port = bt_port
            args = [exe, "--enable-rpc=true", f"--rpc-listen-port={self.port}", "--rpc-listen-all=false",
                    f"--rpc-secret={self.secret}", "--continue=true", "--file-allocation=none",
                    f"--dir={STORE.settings['download_dir']}", "--seed-time=0",
                    "--max-connection-per-server=8", "--split=8", "--min-split-size=1M",
                    "--bt-enable-lpd=true", "--enable-dht=true", "--enable-dht6=true",
                    "--enable-peer-exchange=true",
                    f"--listen-port={bt_port}-{bt_port + 9}",
                    f"--dht-listen-port={bt_port}-{bt_port + 9}",
                    f"--dht-file-path={os.path.join(DATA_DIR, 'dht.dat')}",
                    f"--dht-file-path6={os.path.join(DATA_DIR, 'dht6.dat')}",
                    f"--dht-entry-point={DHT_ENTRY}",
                    f"--dht-entry-point6={DHT_ENTRY}",
                    f"--bt-max-peers={max(10, int(STORE.settings.get('bt_max_peers', 100) or 100))}",
                    "--bt-tracker-connect-timeout=15", "--bt-tracker-timeout=30",
                    "--bt-request-peer-speed-limit=0", "--bt-peer-id-prefix=-XBD1310-",
                    "--user-agent=XiaobudianDownloader/1.4.0 aria2-next/3.1.5",
                    "--quiet=true"]
            kw = {}
            if IS_WIN:
                kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
            for _ in range(50):
                try:
                    self.call("aria2.getVersion")
                    self._save_session()
                    return True
                except Exception:
                    time.sleep(0.1)
            # 没起来就杀掉，避免留孤儿进程与下次启动成双会话
            try: self.proc.kill()
            except Exception: pass
            self.proc = None
            return False

    def call(self, method, params=None):
        body = json.dumps({"jsonrpc": "2.0", "id": "xbd", "method": method,
                           "params": [f"token:{self.secret}"] + (params or [])}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/jsonrpc", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            out = json.loads(r.read().decode())
        if "error" in out:
            raise RuntimeError(out["error"].get("message", "aria2 错误"))
        return out.get("result")

    def pause_gid(self, gid):
        """快速暂停 BT 任务。aria2.pause 会先联系 tracker 注销，tracker 连不上时
        能卡几十秒，界面看起来像点暂停没反应（v1.2.1 修复）；forcePause 跳过这步立即停。"""
        try:
            return self.call("aria2.forcePause", [gid])
        except Exception:
            # Aria2 Next：任务已是暂停态时 forcePause 报 cannot be paused now，
            # 这其实是已暂停成功，不要误报暂停失败
            try:
                if self.call("aria2.tellStatus", [gid]).get("status") == "paused":
                    return gid
            except Exception:
                pass
            return self.call("aria2.pause", [gid])

    def stop(self):
        try:
            if (self.proc and self.proc.poll() is None) or self.adopted:
                self.call("aria2.shutdown")
        except Exception:
            pass
        self.adopted = False
        self._clear_session()

ARIA = Aria2()

def aria_pause(gid):
    if hasattr(ARIA, "pause_gid"):
        return ARIA.pause_gid(gid)
    try:
        return ARIA.call("aria2.forcePause", [gid])
    except Exception:
        return ARIA.call("aria2.pause", [gid])

def aria_remove(gid):
    """删除引擎任务：forceRemove 立即停（不联系 tracker），失败回退 remove。"""
    try:
        return ARIA.call("aria2.forceRemove", [gid])
    except Exception:
        return ARIA.call("aria2.remove", [gid])

def task_deleted(t):
    return t.get("status") == "deleted" or bool(t.get("delete_requested"))

def freeze_deleted(t):
    """已删除只保留静态历史：速度/节点清零，用时冻结在删除时刻。"""
    t["status"] = "deleted"; t["delete_requested"] = True; t["pause_requested"] = False
    t["deleted_at"] = t.get("deleted_at") or now()
    t["speed"] = 0; t["upload_speed"] = 0; t["connections"] = 0; t["num_seeders"] = 0

# ---------- 下载引擎 ----------
class Engine:
    def __init__(self):
        self.running = {}   # id -> threading.Event(pause)
        self.procs = {}     # id -> subprocess.Popen（yt-dlp 视频任务，暂停/删除时杀进程）
        self.lock = threading.Lock()
        self.stop_flag = False

    def kill_proc(self, tid):
        with self.lock:
            proc = self.procs.get(tid)
        if not proc or proc.poll() is not None:
            return False
        try:
            if IS_WIN:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            else:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        return True

    def scheduler(self):
        while not self.stop_flag:
            try:
                with STORE.lock:
                    active = sum(1 for t in STORE.tasks if t["status"] in ("downloading", "waiting") and not task_deleted(t))
                    limit = max(1, int(STORE.settings.get("concurrent", 3)))
                    for t in STORE.tasks:
                        if active >= limit:
                            break
                        if t.get("pause_requested") and t["status"] in ("queued", "downloading", "waiting"):
                            t["status"] = "paused"; t["speed"] = 0
                            continue
                        if t["status"] == "queued":
                            t["status"] = "downloading"
                            active += 1
                            ev = threading.Event()
                            with self.lock:
                                self.running[t["id"]] = ev
                            th = threading.Thread(target=self.run_task, args=(t, ev), daemon=True)
                            th.start()
                # aria2 任务状态同步
                self.sync_aria()
            except Exception:
                traceback.print_exc()
            time.sleep(0.6)

    def sync_aria(self):
        for t in list(STORE.tasks):
            if task_deleted(t):
                # 已删除不读数：只清零并重试停引擎，绝不 tellStatus 写回进度/速度
                freeze_deleted(t)
                if t.get("aria_gid") and now() - float(t.get("delete_retry_at") or 0) >= 2:
                    t["delete_retry_at"] = now()
                    try:
                        aria_remove(t["aria_gid"]); t["aria_gid"] = ""
                    except Exception:
                        pass
                continue
            if t.get("kind") in ("magnet", "torrent", "ed2k") and t.get("aria_gid") and t["status"] in ("downloading", "waiting", "paused"):
                try:
                    st = ARIA.call("aria2.tellStatus", [t["aria_gid"]])
                except Exception:
                    continue
                paused_wanted = bool(t.get("pause_requested")) or t["status"] == "paused"
                t["size"] = int(st.get("totalLength") or 0) or t.get("size", 0)
                t["done"] = int(st.get("completedLength") or 0)
                t["speed"] = 0 if paused_wanted else int(st.get("downloadSpeed") or 0)
                t["upload_speed"] = 0 if paused_wanted else int(st.get("uploadSpeed") or 0)
                t["connections"] = int(st.get("connections") or 0)
                t["num_seeders"] = int(st.get("numSeeders") or 0)
                ann = st.get("bittorrent", {}).get("announceList") or []
                t["tracker_count"] = sum(len(x) for x in ann if isinstance(x, list)) or len(ann)
                self.bt_diagnose(t, st)
                # BT 真分块：aria2 bitfield（十六进制，每 bit 一片，1=已完成）
                if st.get("numPieces"):
                    t["piece_count"] = int(st["numPieces"])
                if st.get("pieceLength"):
                    t["piece_length"] = int(st["pieceLength"])
                if st.get("bitfield") is not None:
                    t["bitfield"] = st["bitfield"]
                if st.get("bittorrent", {}).get("info", {}).get("name"):
                    t["name"] = sanitize_filename(st["bittorrent"]["info"]["name"], t["name"])
                    t["category"] = "种子"
                files = st.get("files") or []
                t["files"] = [{"index": int(f.get("index", i + 1)), "path": os.path.basename(f.get("path", "")),
                               "size": int(f.get("length") or 0), "done": int(f.get("completedLength") or 0),
                               "selected": f.get("selected") == "true"} for i, f in enumerate(files)]
                status = st.get("status")
                if paused_wanted and status in ("active", "waiting"):
                    # 用户已点暂停但 aria 侧还没停：保持已暂停并补发快速暂停，
                    # 绝不被同步覆盖回下载中（v1.2.1）
                    t["status"] = "paused"; t["speed"] = 0; t["upload_speed"] = 0
                    if now() - float(t.get("pause_retry_at") or 0) >= 2:
                        t["pause_retry_at"] = now()
                        try:
                            aria_pause(t["aria_gid"])
                        except Exception as e:
                            task_log(t, f"暂停失败：aria2 没停下来（{str(e)[:120]}），稍后会自动重试，也可以点删除或重启软件后再暂停")
                elif t["status"] == "error":
                    pass  # bt_diagnose 已判定失败（如元数据超时），不被 active 覆盖
                elif status == "complete":
                    if t["status"] != "done":
                        t["status"] = "done"; t["finished"] = now(); t["speed"] = 0
                        if files:
                            t["path"] = files[0].get("path", t.get("path", ""))
                        task_log(t, "下载完成（aria2）")
                        self.after_done(t)
                elif status == "error":
                    t["status"] = "error"; t["error"] = st.get("errorMessage", "aria2 下载失败")
                    task_log(t, "失败：" + t["error"])
                elif status == "paused":
                    t["status"] = "paused"; t["speed"] = 0; t["upload_speed"] = 0
                elif status in ("active", "waiting"):
                    if t["status"] != "paused" and not t.get("pause_requested"):
                        t["status"] = "downloading"
                STORE.save_tasks()


    def bt_diagnose(self, t, st):
        """BT 诊断：0 节点提示、磁链元数据超时报错，不无限装下载中。"""
        if t["status"] not in ("downloading", "waiting"):
            return
        started = t.get("bt_started") or t.get("started") or now()
        t["bt_started"] = started
        elapsed = now() - started
        peers = int(st.get("connections") or 0)
        has_meta = bool(st.get("numPieces")) or bool(st.get("files"))
        if peers > 0:
            t["bt_zero_since"] = None
            if not t.get("bt_connected_logged"):
                t["bt_connected_logged"] = True
                task_log(t, f"已连上节点：连接 {peers}，做种 {int(st.get('numSeeders') or 0)}，tracker {t.get('tracker_count', 0)} 个")
            return
        if not t.get("bt_zero_since"):
            t["bt_zero_since"] = now()
        zero_for = now() - t["bt_zero_since"]
        if zero_for >= BT_ZERO_PEER_WARN and not t.get("bt_zero_warned"):
            t["bt_zero_warned"] = True
            task_log(t, bt_zero_peer_hint(t))
        if t.get("kind") == "magnet" and not has_meta and elapsed >= BT_METADATA_TIMEOUT:
            try:
                aria_remove(t["aria_gid"])
            except Exception:
                pass
            t["status"] = "error"; t["speed"] = 0
            t["error"] = (f"磁链元数据获取超时（{BT_METADATA_TIMEOUT} 秒连不上节点）。"
                          "多半是没人做种或网络 UDP/防火墙受限；先做「BT 连接自检」，"
                          "确认正常后点重新下载重试，或换个磁链。")
            task_log(t, "失败：" + t["error"])

    def run_task(self, t, pause_ev):
        t["started"] = t.get("started") or now()
        try:
            kind = t.get("kind", "http")
            if kind in ("magnet", "torrent", "ed2k"):
                self.run_aria(t)
            elif kind == "m3u8":
                self.run_m3u8(t, pause_ev)
            elif kind == "mpd":
                self.run_mpd(t, pause_ev)
            elif kind == "video":
                self.run_video(t, pause_ev)
            elif kind == "netdisk_share":
                raise RuntimeError(f"这是{t.get('netdisk_label','网盘')}的分享页链接，不是直链。请在网盘里生成直链/用官方客户端下载后把直链粘贴进来；本软件不破解会员与提取码。")
            else:
                self.run_http(t, pause_ev)
            if task_deleted(t):
                freeze_deleted(t)
            elif (pause_ev.is_set() or t.get("pause_requested")) and t["status"] in ("downloading", "waiting"):
                t["status"] = "paused"; t["speed"] = 0
                task_log(t, "已暂停，进度已保存，可继续")
        except InterruptedError:
            if task_deleted(t):
                freeze_deleted(t)  # 删除借用暂停事件停线程，收尾不许改回已暂停
            else:
                t["status"] = "paused"; t["speed"] = 0
                task_log(t, "已暂停，进度已保存，可继续")
        except Exception as e:
            if task_deleted(t):
                freeze_deleted(t)
            elif pause_ev.is_set() or t.get("pause_requested") or task_deleted(t):
                t["status"] = "paused"; t["speed"] = 0
            else:
                t["status"] = "error"; t["speed"] = 0; t["error"] = str(e)[:300]
                task_log(t, "失败：" + t["error"])
        finally:
            with self.lock:
                self.running.pop(t["id"], None)
            STORE.save_tasks(immediate=True)

    # ----- HTTP 多线程 -----
    def task_headers(self, t):
        return dict(t.get("headers") or {})

    def probe(self, t):
        headers = self.task_headers(t)
        headers["Range"] = "bytes=0-0"
        resp = http_open(t["url"], headers, timeout=30)
        info = {"final_url": resp.geturl(), "status": resp.status,
                "etag": resp.headers.get("ETag", ""), "name": filename_from_response(resp, t["url"])}
        cr = resp.headers.get("Content-Range", "")
        m = re.match(r"bytes 0-0/(\d+)", cr)
        if resp.status == 206 and m:
            info["size"] = int(m.group(1)); info["range"] = True
        else:
            cl = resp.headers.get("Content-Length")
            info["size"] = int(cl) if cl and cl.isdigit() else 0
            info["range"] = (resp.headers.get("Accept-Ranges", "").lower() == "bytes")
        resp.close()
        return info

    def final_path(self, t):
        if t.get("target_path"):
            return t["target_path"]
        base = t.get("dir") or STORE.settings["download_dir"]
        if STORE.settings.get("auto_category") and not t.get("dir"):
            base = os.path.join(base, t.get("category") or category_of(t["name"]))
        return os.path.join(base, sanitize_filename(t["name"]))

    def resolve_rename(self, t, path):
        if not os.path.exists(path):
            return path
        policy = t.get("rename_policy") or STORE.settings.get("rename_policy", "auto")
        if policy == "overwrite":
            return path
        if policy == "skip":
            raise RuntimeError(f"文件已存在，按设置跳过：{os.path.basename(path)}")
        stem, dot, ext = path.rpartition(".")
        if not dot or "/" in ext or "\\" in ext:
            stem, ext = path, ""
        for i in range(1, 1000):
            cand = f"{stem} ({i})" + (f".{ext}" if ext else "")
            if not os.path.exists(cand):
                task_log(t, f"重名，已自动改名为 {os.path.basename(cand)}")
                return cand
        return path

    def run_http(self, t, pause_ev):
        retries = max(0, int(STORE.settings.get("retries", 3)))
        attempt = 0
        while True:
            try:
                self._http_once(t, pause_ev)
                return
            except InterruptedError:
                raise
            except Exception as e:
                attempt += 1
                t["retries"] = attempt
                if attempt > retries:
                    raise
                wait = min(30, 2 ** attempt)
                task_log(t, f"出错（{str(e)[:120]}），{wait} 秒后第 {attempt} 次重试")
                STORE.save_tasks()
                for _ in range(wait * 2):
                    if pause_ev.is_set() or task_deleted(t):
                        raise InterruptedError()
                    time.sleep(0.5)

    def _http_once(self, t, pause_ev):
        info = self.probe(t)
        if t.get("name") in ("", "未命名文件", "等待解析…") or t.get("name_from_url"):
            t["name"] = info["name"]
        if not t.get("category_locked"):
            t["category"] = category_of(t["name"])
        size = info["size"]
        # 文件变化检测
        if t.get("etag") and info["etag"] and t["etag"] != info["etag"] and t.get("done", 0) > 0:
            task_log(t, "服务器文件已变化（ETag 不同），已清掉旧断点重新下载，避免拼出坏文件")
            shutil.rmtree(os.path.join(PARTS_DIR, t["id"]), ignore_errors=True)
            t["done"] = 0
        t["etag"] = info["etag"] or t.get("etag", "")
        t["size"] = size
        task_log(t, f"已连接，大小 {fmt_size(size)}，{'支持断点续传' if info['range'] else '服务器不支持分段，单线程下载'}")
        dest = self.final_path(t)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        # 磁盘预检
        if size:
            free = shutil.disk_usage(os.path.dirname(dest)).free
            if free < size:
                raise RuntimeError(f"磁盘空间不足：需要 {fmt_size(size)}，剩余 {fmt_size(free)}")
        t["path"] = dest
        threads = max(1, min(32, int(t.get("threads") or STORE.settings.get("threads", 8))))
        t["threads"] = threads if (info["range"] and size > 1024 * 1024) else 1
        part_dir = os.path.join(PARTS_DIR, t["id"])
        os.makedirs(part_dir, exist_ok=True)
        started = now(); start_done = 0
        if info["range"] and size > 1024 * 1024 and threads > 1:
            seg = (size + threads - 1) // threads
            ranges = [(i * seg, min(size - 1, (i + 1) * seg - 1)) for i in range(threads)]
            t["chunks"] = [0] * threads
            t["seg_frac"] = [0.0] * threads
            errors = []
            def worker(idx, start, end):
                part = os.path.join(part_dir, f"seg{idx}.part")
                have = os.path.getsize(part) if os.path.exists(part) else 0
                want = end - start + 1
                if have > want:
                    have = 0; os.remove(part)
                if have == want:
                    t["chunks"][idx] = 2
                    t["seg_frac"][idx] = 1.0
                    return
                t["chunks"][idx] = 1
                headers = self.task_headers(t)
                headers["Range"] = f"bytes={start + have}-{end}"
                resp = http_open(t["url"], headers, timeout=60)
                if resp.status != 206:
                    resp.close()
                    raise RuntimeError("服务器拒绝分段请求")
                with open(part, "ab") as f:
                    while True:
                        if pause_ev.is_set() or t.get("pause_requested") or task_deleted(t):
                            raise InterruptedError()
                        chunk = resp.read(64 * 1024)
                        if not chunk:
                            break
                        if pause_ev.is_set() or t.get("pause_requested") or task_deleted(t):
                            raise InterruptedError()  # 这块不落盘，续传时按 part 大小重拉
                        LIMITER.throttle(len(chunk), t.get("speed_limit_kbps") or STORE.settings.get("speed_limit_kbps", 0))
                        f.write(chunk); f.flush()
                resp.close()
                if os.path.getsize(part) != want:
                    raise RuntimeError(f"分段 {idx + 1} 数据不完整")
                t["chunks"][idx] = 2
                t["seg_frac"][idx] = 1.0
            # 进度统计线程
            done_flag = threading.Event()
            def progress():
                last_done, last_t = 0, now()
                while not done_flag.is_set():
                    if task_deleted(t):
                        freeze_deleted(t); break
                    if t.get("pause_requested"):
                        t["speed"] = 0; time.sleep(0.4); continue
                    total = 0
                    for i in range(threads):
                        p = os.path.join(part_dir, f"seg{i}.part")
                        have_i = os.path.getsize(p) if os.path.exists(p) else 0
                        total += have_i
                        want_i = ranges[i][1] - ranges[i][0] + 1
                        t["seg_frac"][i] = min(1.0, have_i / want_i) if want_i else 0.0
                    t["done"] = total
                    dt = now() - last_t
                    if dt >= 0.8:
                        t["speed"] = 0 if (t.get("pause_requested") or task_deleted(t)) else int(max(0, total - last_done) / dt)
                        t["speed_hist"] = (t.get("speed_hist") or [])[-59:] + [t["speed"]]
                        last_done, last_t = total, now()
                        STORE.save_tasks()
                    time.sleep(0.4)
            pt = threading.Thread(target=progress, daemon=True); pt.start()
            try:
                with ThreadPoolExecutor(max_workers=threads) as ex:
                    futs = [ex.submit(worker, i, s, e) for i, (s, e) in enumerate(ranges)]
                    for fu in futs:
                        try:
                            fu.result()
                        except InterruptedError:
                            errors.append("paused")
                        except Exception as e:
                            errors.append(str(e))
            finally:
                done_flag.set()
            if "paused" in errors:
                raise InterruptedError()
            if errors:
                raise RuntimeError(errors[0])
            # 合并
            dest = self.resolve_rename(t, dest)
            t["path"] = dest
            with open(dest, "wb") as out:
                for i in range(threads):
                    with open(os.path.join(part_dir, f"seg{i}.part"), "rb") as f:
                        shutil.copyfileobj(f, out, 1024 * 1024)
            shutil.rmtree(part_dir, ignore_errors=True)
        else:
            # 单线程（可续传时用 Range 续）
            part = os.path.join(part_dir, "single.part")
            have = os.path.getsize(part) if os.path.exists(part) else 0
            if have and not info["range"]:
                task_log(t, "服务器不支持断点续传，已从头下载")
                have = 0
                if os.path.exists(part):
                    os.remove(part)
            if size and have > size:
                have = 0; os.remove(part)
            t["chunks"] = [1]
            t["seg_frac"] = [min(1.0, have / size) if size else 0.0]
            headers = self.task_headers(t)
            if have:
                headers["Range"] = f"bytes={have}-"
            resp = http_open(t["url"], headers, timeout=60)
            if have and resp.status != 206:
                have = 0
                if os.path.exists(part):
                    os.remove(part)
            last_done, last_t = have, now()
            with open(part, "ab" if have else "wb") as f:
                done_bytes = have
                while True:
                    if pause_ev.is_set() or t.get("pause_requested") or task_deleted(t):
                        t["done"] = done_bytes
                        raise InterruptedError()
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    if pause_ev.is_set() or t.get("pause_requested") or task_deleted(t):
                        t["done"] = done_bytes
                        raise InterruptedError()  # 这块不落盘，续传时按 part 大小重拉
                    LIMITER.throttle(len(chunk), t.get("speed_limit_kbps") or STORE.settings.get("speed_limit_kbps", 0))
                    f.write(chunk); f.flush()
                    done_bytes += len(chunk)
                    if not t.get("pause_requested"):
                        t["done"] = done_bytes
                    t["seg_frac"] = [min(1.0, done_bytes / size) if size else 0.0]
                    dt = now() - last_t
                    if dt >= 0.8:
                        t["speed"] = 0 if task_deleted(t) else int(max(0, done_bytes - last_done) / dt)
                        t["speed_hist"] = (t.get("speed_hist") or [])[-59:] + [t["speed"]]
                        last_done, last_t = done_bytes, now()
                        STORE.save_tasks()
            resp.close()
            if size and os.path.getsize(part) != size:
                raise RuntimeError("下载不完整，稍后重试续传")
            dest = self.resolve_rename(t, dest)
            t["path"] = dest
            shutil.move(part, dest)
            shutil.rmtree(part_dir, ignore_errors=True)
            t["chunks"] = [2]
            t["seg_frac"] = [1.0]
        t["done"] = os.path.getsize(t["path"]) if os.path.exists(t["path"]) else size
        t["size"] = t["size"] or t["done"]
        t["speed"] = 0; t["finished"] = now(); t["error"] = ""
        if task_deleted(t):
            freeze_deleted(t); return
        task_log(t, f"下载完成：{t['path']}")
        self.after_done(t)
        if not task_deleted(t):
            t["status"] = "done"

    def after_done(self, t):
        ext = t["name"].rpartition(".")[2].lower()
        if ext in DANGEROUS_EXT:
            t["danger"] = True
            task_log(t, f"警告：这是可执行/脚本类文件（.{ext}），请确认来源可信，不要直接双击运行")
        # 文件头核对（伪装扩展名）
        try:
            if t.get("path") and os.path.isfile(t["path"]):
                with open(t["path"], "rb") as f:
                    head = f.read(4)
                if head[:2] == b"MZ" and ext not in ("exe", "dll", "scr", "com"):
                    t["danger"] = True
                    task_log(t, "警告：文件头是 Windows 程序（MZ），但扩展名不是 exe，疑似伪装，请勿打开")
        except Exception:
            pass
        if t.get("hash_expected"):
            self.verify_hash(t, t["hash_expected"])

    def verify_hash(self, t, expected):
        expected = re.sub(r"[^0-9a-fA-F]", "", expected or "").lower()
        if len(expected) not in (32, 40, 64):
            raise ValueError("哈希长度不对：MD5 应为 32 位，SHA-1 为 40 位，SHA-256 为 64 位十六进制")
        algo = {32: "md5", 40: "sha1", 64: "sha256"}[len(expected)]
        h = hashlib.new(algo)
        with open(t["path"], "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        actual = h.hexdigest()
        t["hash_expected"] = expected
        t["hash_actual"] = actual
        t["hash_ok"] = (actual == expected)
        task_log(t, f"{algo.upper()} 校验{'通过' if t['hash_ok'] else '不通过！文件可能损坏或被篡改'}：{actual}")
        STORE.save_tasks(immediate=True)
        return t["hash_ok"]

    # ----- m3u8 / mpd -----
    def fetch_text(self, url, headers=None):
        with http_open(url, headers or {}, timeout=30) as r:
            return r.read().decode("utf-8", "replace"), r.geturl()

    def run_m3u8(self, t, pause_ev):
        text, final = self.fetch_text(t["url"], t.get("headers"))
        if "#EXTM3U" not in text:
            raise RuntimeError("这不是有效的 m3u8 播放列表")
        # 主列表选清晰度
        if "#EXT-X-STREAM-INF" in text:
            variants = []
            lines = text.splitlines()
            for i, line in enumerate(lines):
                if line.startswith("#EXT-X-STREAM-INF"):
                    bw = 0
                    m = re.search(r"BANDWIDTH=(\d+)", line)
                    if m:
                        bw = int(m.group(1))
                    res = re.search(r'RESOLUTION=([0-9x]+)', line)
                    uri = lines[i + 1].strip() if i + 1 < len(lines) else ""
                    if uri and not uri.startswith("#"):
                        variants.append({"bandwidth": bw, "resolution": res.group(1) if res else "", "uri": urllib.parse.urljoin(final, uri)})
            if not variants:
                raise RuntimeError("m3u8 主列表里没有可用清晰度")
            variants.sort(key=lambda v: v["bandwidth"])
            t["variants"] = variants
            idx = t.get("variant_index")
            chosen = variants[idx] if isinstance(idx, int) and 0 <= idx < len(variants) else variants[-1]
            task_log(t, f"共 {len(variants)} 个清晰度，已选 {chosen['resolution'] or '最高码率'}（{chosen['bandwidth']//1000} kbps）")
            text, final = self.fetch_text(chosen["uri"], t.get("headers"))
        if re.search(r"#EXT-X-KEY:METHOD=(?!NONE)", text):
            raise RuntimeError("这是加密流（带 DRM/加密密钥），本软件不下载加密流。")
        if "#EXT-X-ENDLIST" not in text and "#EXTINF" in text:
            task_log(t, "提示：这看起来是直播流，将下载当前已有的分片")
        segs = []
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                segs.append(urllib.parse.urljoin(final, line))
        if not segs:
            raise RuntimeError("m3u8 里没有分片")
        if not t["name"].lower().endswith(".ts"):
            t["name"] = sanitize_filename(re.sub(r"\.(m3u8|mp4)$", "", t["name"], flags=re.I) + ".ts")
        t["category"] = "视频"
        part_dir = os.path.join(PARTS_DIR, t["id"])
        os.makedirs(part_dir, exist_ok=True)
        t["chunks"] = [0] * min(len(segs), 200)
        done_count = [0]
        total_bytes = [0]
        def dl_seg(i, url):
            p = os.path.join(part_dir, f"{i:06d}.ts")
            if os.path.exists(p) and os.path.getsize(p) > 0:
                done_count[0] += 1
                return
            if pause_ev.is_set() or task_deleted(t):
                raise InterruptedError()
            last_err = None
            for _ in range(3):
                try:
                    with http_open(url, t.get("headers") or {}, timeout=60) as r, open(p + ".tmp", "wb") as f:
                        shutil.copyfileobj(r, f, 256 * 1024)
                    os.replace(p + ".tmp", p)
                    done_count[0] += 1
                    return
                except Exception as e:
                    last_err = e
                    time.sleep(1)
            raise RuntimeError(f"分片 {i + 1} 下载失败：{last_err}")
        task_log(t, f"共 {len(segs)} 个分片，并发下载中，完成后合并为 .ts（可用播放器直接播放；未打包 ffmpeg，不转 mp4）")
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = [ex.submit(dl_seg, i, u) for i, u in enumerate(segs)]
            for fu in futs:
                fu.result()
                if task_deleted(t):
                    freeze_deleted(t); continue
                t["done"] = done_count[0]
                t["size"] = len(segs)
                frac = done_count[0] / len(segs)
                t["chunks"] = [2 if (i + 1) / len(t["chunks"]) <= frac else 0 for i in range(len(t["chunks"]))]
                STORE.save_tasks()
        if pause_ev.is_set() or task_deleted(t):
            raise InterruptedError()
        dest = self.resolve_rename(t, self.final_path(t))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as out:
            for i in range(len(segs)):
                with open(os.path.join(part_dir, f"{i:06d}.ts"), "rb") as f:
                    shutil.copyfileobj(f, out, 1024 * 1024)
        shutil.rmtree(part_dir, ignore_errors=True)
        t["path"] = dest
        t["size"] = t["done"] = os.path.getsize(dest)
        t["speed"] = 0; t["finished"] = now()
        if task_deleted(t):
            freeze_deleted(t); return
        task_log(t, f"合并完成：{dest}")
        self.after_done(t)
        if not task_deleted(t):
            t["status"] = "done"

    def run_mpd(self, t, pause_ev):
        text, final = self.fetch_text(t["url"], t.get("headers"))
        if "ContentProtection" in text:
            raise RuntimeError("这是带 DRM 保护的 DASH 流，本软件不下载。")
        urls = re.findall(r"<SegmentURL[^>]*media=\"([^\"]+)\"", text)
        if not urls:
            raise RuntimeError("暂不支持这种 DASH（mpd）分片方式（仅支持 SegmentList）；可把直链或 m3u8 粘贴进来。")
        # 复用 m3u8 合并逻辑：构造临时分片任务
        segs = [urllib.parse.urljoin(final, u) for u in urls]
        if not t["name"].lower().endswith(".ts"):
            t["name"] = sanitize_filename(re.sub(r"\.mpd$", "", t["name"], flags=re.I) + ".ts")
        part_dir = os.path.join(PARTS_DIR, t["id"]); os.makedirs(part_dir, exist_ok=True)
        for i, u in enumerate(segs):
            if pause_ev.is_set() or task_deleted(t):
                raise InterruptedError()
            p = os.path.join(part_dir, f"{i:06d}.ts")
            if not os.path.exists(p):
                with http_open(u, t.get("headers") or {}, timeout=60) as r, open(p, "wb") as f:
                    shutil.copyfileobj(r, f, 256 * 1024)
            t["done"] = i + 1; t["size"] = len(segs)
        dest = self.resolve_rename(t, self.final_path(t))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as out:
            for i in range(len(segs)):
                with open(os.path.join(part_dir, f"{i:06d}.ts"), "rb") as f:
                    shutil.copyfileobj(f, out, 1024 * 1024)
        shutil.rmtree(part_dir, ignore_errors=True)
        t["path"] = dest; t["size"] = t["done"] = os.path.getsize(dest)
        t["finished"] = now()
        if task_deleted(t):
            freeze_deleted(t); return
        task_log(t, f"合并完成：{dest}")
        self.after_done(t)
        if not task_deleted(t):
            t["status"] = "done"


    # ----- yt-dlp 视频 -----
    def run_video(self, t, pause_ev):
        if task_deleted(t):
            freeze_deleted(t); return
        ytdlp, ffmpeg = VIDEO_COMPONENTS.ensure_blocking(task=t)
        if pause_ev.is_set() or t.get("pause_requested") or task_deleted(t):
            raise InterruptedError()
        workdir = os.path.join(PARTS_DIR, t["id"], "video")
        os.makedirs(workdir, exist_ok=True)
        t["category"] = "音频" if t.get("video_audio_only") else "视频"
        qlabel = "仅 MP3" if t.get("video_audio_only") else (
            f"{int(t['video_height'])}p" if t.get("video_height") else "最高画质")
        task_log(t, f"视频下载（{qlabel}{'，含字幕' if t.get('video_subs') else ''}），"
                    "音视频合并为 MP4；暂停保留分片，继续自动续传")
        args = build_ytdlp_args(t, ytdlp, ffmpeg, workdir)
        env = dict(os.environ); env["PYTHONIOENCODING"] = "utf-8"
        kw = {"creationflags": 0x08000000} if IS_WIN else {}
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", env=env, **kw)
        with self.lock:
            self.procs[t["id"]] = proc
        last_err = ""; last_hist = 0.0
        try:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                if line.startswith("XBDPROG "):
                    if task_deleted(t):
                        freeze_deleted(t); continue
                    parts = line.split()
                    def num(x):
                        try:
                            return float(x)
                        except Exception:
                            return 0.0
                    done = num(parts[1]) if len(parts) > 1 else 0
                    total = num(parts[2]) if len(parts) > 2 else 0
                    if not total and len(parts) > 3:
                        total = num(parts[3])
                    speed = num(parts[4]) if len(parts) > 4 else 0
                    t["done"] = int(done)
                    if total:
                        t["size"] = int(total)
                    t["speed"] = 0 if (t.get("pause_requested") or task_deleted(t)) else int(speed)
                    frac = min(1.0, done / total) if total else 0.0
                    t["seg_frac"] = [frac]; t["chunks"] = [2 if frac >= 1 else 1]
                    if now() - last_hist >= 0.8:
                        last_hist = now()
                        t["speed_hist"] = (t.get("speed_hist") or [])[-59:] + [t["speed"]]
                        STORE.save_tasks()
                    continue
                if "ERROR:" in line:
                    last_err = line.split("ERROR:", 1)[1].strip()
                    task_log(t, "yt-dlp 报错：" + last_err[:240])
                elif any(k in line for k in ("[Merger]", "[ExtractAudio]", "[VideoConvertor]",
                                              "[download] Destination", "[info]")):
                    task_log(t, line[:240])
                if pause_ev.is_set() or t.get("pause_requested") or task_deleted(t):
                    self.kill_proc(t["id"])
                    break
            proc.wait(timeout=30)
        finally:
            with self.lock:
                self.procs.pop(t["id"], None)
        if task_deleted(t):
            freeze_deleted(t); return
        if pause_ev.is_set() or t.get("pause_requested"):
            t["speed"] = 0
            raise InterruptedError()
        if proc.returncode != 0:
            raise RuntimeError(video_error_hint(last_err) + (f"（{last_err[:200]}）" if last_err else ""))
        # 找产物：workdir 里最大的媒体文件，字幕同名带走
        media_ext = (".mp4", ".mp3", ".mkv", ".webm", ".m4a", ".mov", ".flac", ".wav", ".opus")
        cands = []
        for name in os.listdir(workdir):
            fp = os.path.join(workdir, name)
            if os.path.isfile(fp) and name.lower().endswith(media_ext) \
                    and not name.endswith((".part", ".ytdl")):
                cands.append(fp)
        if not cands:
            raise RuntimeError("yt-dlp 跑完了但没找到产物文件，请重试；若反复出现请看日志。")
        main_file = max(cands, key=os.path.getsize)
        t["name"] = sanitize_filename(os.path.basename(main_file), t["name"])
        dest = self.resolve_rename(t, self.final_path(t))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(main_file, dest)
        stem = os.path.splitext(os.path.basename(main_file))[0]
        dest_stem = os.path.splitext(dest)[0]
        for name in os.listdir(workdir):
            if name.startswith(stem + ".") and name.lower().endswith((".srt", ".vtt", ".ass")):
                try:
                    shutil.move(os.path.join(workdir, name),
                                dest_stem + name[len(stem):])
                    task_log(t, f"字幕已保存：{dest_stem + name[len(stem):]}")
                except Exception:
                    pass
        shutil.rmtree(os.path.join(PARTS_DIR, t["id"]), ignore_errors=True)
        t["path"] = dest
        t["size"] = t["done"] = os.path.getsize(dest)
        t["speed"] = 0; t["finished"] = now(); t["error"] = ""
        t["seg_frac"] = [1.0]; t["chunks"] = [2]
        if task_deleted(t):
            freeze_deleted(t); return
        task_log(t, f"视频下载完成：{dest}")
        self.after_done(t)
        if not task_deleted(t):
            t["status"] = "done"

    # ----- aria2 -----
    def run_aria(self, t):
        if task_deleted(t):
            freeze_deleted(t); return
        if not ARIA.ensure():
            raise RuntimeError("Aria2 Next 组件未找到，磁力/种子/ED2K 下载不可用（请确认 aria2c.exe 与主程序在同一文件夹）")
        dest_dir = t.get("dir") or os.path.join(STORE.settings["download_dir"], "种子")
        os.makedirs(dest_dir, exist_ok=True)
        opts = {"dir": dest_dir, "continue": "true",
                "seed-time": str(int(STORE.settings.get("seed_minutes", 0))),
                "max-download-limit": f"{int(t.get('speed_limit_kbps') or STORE.settings.get('speed_limit_kbps', 0))}K",
                "max-upload-limit": f"{int(STORE.settings.get('upload_limit_kbps', 0))}K"}
        if t.get("selected_files"):
            opts["select-file"] = ",".join(str(i) for i in t["selected_files"])
        if t.get("pause_requested"):
            opts["pause"] = "true"  # 添加即暂停，点暂停时任务还没交给 aria2 也不复活
        opts.update(bt_task_options(t))
        if t.get("kind") in ("magnet", "ed2k"):
            gid = ARIA.call("aria2.addUri", [[t["url"]], opts])
        else:
            data = t.get("torrent_b64", "")
            if not data:
                raise RuntimeError("种子文件内容丢失，请重新添加 .torrent 文件")
            gid = ARIA.call("aria2.addTorrent", [data, [], opts])
        t["aria_gid"] = gid
        if task_deleted(t):
            try:
                aria_remove(gid); t["aria_gid"] = ""
            except Exception as e:
                task_log(t, f"删除失败：引擎任务没停下来（{str(e)[:120]}），稍后会自动重试")
            freeze_deleted(t); return
        if t.get("pause_requested"):
            try:
                aria_pause(gid)
            except Exception as e:
                task_log(t, f"暂停失败：aria2 没停下来（{str(e)[:120]}），稍后会自动重试")
            t["status"] = "paused"; t["speed"] = 0
        else:
            t["status"] = "downloading"
        t["bt_started"] = now(); t["bt_zero_since"] = None
        t["bt_zero_warned"] = False; t["bt_connected_logged"] = False
        if t.get("kind") == "ed2k":
            task_log(t, "已交给 Aria2 Next 下载（ED2K），正在找源…")
        elif torrent_is_private(t):
            task_log(t, "私有种子：不注入公共 tracker，只用种子自带 tracker")
            task_log(t, "已交给 Aria2 Next 下载（磁力/种子），正在获取文件列表…")
        else:
            task_log(t, f"已注入 {len(public_trackers())} 个公共 tracker + DHT 找节点，正在连接…")
            task_log(t, "已交给 Aria2 Next 下载（磁力/种子），正在获取文件列表…")
        STORE.save_tasks(immediate=True)
        # 本线程只负责启动，后续状态由 scheduler 同步；但要占一个并发位直到完成/暂停
        while t["status"] in ("downloading", "waiting") and not t.get("pause_requested") and not task_deleted(t):
            time.sleep(1)

ENGINE = Engine()


# ---------- yt-dlp 视频下载（v1.4.0） ----------
# 组件不进安装包：首次用视频功能时从官方固定版本下载到数据目录 vendor 并校验 SHA-256。
# yt-dlp 2026.12.12（Unlicense；PyInstaller 打包件另含其依赖许可），
# ffmpeg 9.1 essentials（gyan.dev 构建，GPLv3）。来源与哈希写死，校验不过不运行。
YTDLP_VERSION = "2026.12.12"
YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/yt-dlp.exe"
YTDLP_SHA256 = "4ecf269cf8d492df9a1e5c8b52658a2b531bb18cb7739045229707fa3d8c76b6"
YTDLP_SIZE = 23676803
FFMPEG_VERSION = "9.1 essentials（gyan.dev）"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip"
FFMPEG_SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
FFMPEG_SIZE = 119467219
VENDOR_DIR = os.path.join(DATA_DIR, "vendor")

class ComponentMissing(RuntimeError):
    pass

def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def download_verified(url, dest, sha256, label, progress=None):
    """下载到 .tmp、校验 SHA-256 通过才原子落位；校验不过删掉报错，绝不运行。"""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".tmp"
    h = hashlib.sha256(); got = 0; last_pct = -1
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk); h.update(chunk); got += len(chunk)
            if progress and total:
                pct = int(got * 100 / total)
                if pct >= last_pct + 5:
                    last_pct = pct; progress(label, pct, got, total)
    if h.hexdigest() != sha256:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise RuntimeError(f"{label} 下载校验失败（SHA-256 对不上），已删掉坏文件，请重试；"
                           "若反复失败可能是网络被劫持或源站更新，先不要用视频功能。")
    os.replace(tmp, dest)
    return got

class VideoComponents:
    """yt-dlp + ffmpeg 组件管理：状态、后台下载、就绪判断。"""
    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"ready": False, "downloading": False, "label": "", "percent": 0,
                      "error": "", "ytdlp_version": YTDLP_VERSION, "ffmpeg_version": FFMPEG_VERSION}
        self._thread = None

    def paths(self):
        ytdlp = os.environ.get("XBD_YTDLP") or os.path.join(VENDOR_DIR, "yt-dlp.exe" if IS_WIN else "yt-dlp")
        ffmpeg = os.environ.get("XBD_FFMPEG") or os.path.join(VENDOR_DIR, "ffmpeg.exe" if IS_WIN else "ffmpeg")
        return ytdlp, ffmpeg

    def ready(self):
        ytdlp, ffmpeg = self.paths()
        ok = os.path.isfile(ytdlp) and os.path.isfile(ffmpeg)
        with self.lock:
            self.state["ready"] = ok
        return ok

    def status(self):
        self.ready()
        with self.lock:
            return dict(self.state)

    def ensure_async(self):
        if self.ready():
            return True
        with self.lock:
            if self._thread and self._thread.is_alive():
                return False
            self.state.update({"downloading": True, "error": "", "percent": 0, "label": "准备下载视频组件"})
            self._thread = threading.Thread(target=self._ensure_quiet, daemon=True)
            self._thread.start()
        return False

    def _ensure_quiet(self):
        try:
            self.ensure_blocking()
        except Exception as e:
            with self.lock:
                self.state.update({"downloading": False, "error": str(e)[:300]})

    def ensure_blocking(self, task=None):
        if self.ready():
            return self.paths()
        if not IS_WIN and not (os.environ.get("XBD_YTDLP") and os.environ.get("XBD_FFMPEG")):
            raise ComponentMissing("视频组件自动下载只支持 Windows 版；当前系统请手动安装 yt-dlp 与 ffmpeg。")
        with self.lock:
            self.state.update({"downloading": True, "error": ""})
        def progress(label, pct, got, total):
            with self.lock:
                self.state.update({"label": label, "percent": pct})
            if task is not None:
                task["comp_label"] = label; task["comp_percent"] = pct
                if pct in (0, 25, 50, 75, 100) or pct % 25 == 0:
                    task_log(task, f"首次使用视频功能，下载{label}组件 {pct}%（{fmt_size(got)}/{fmt_size(total)}）")
                STORE.save_tasks()
        try:
            ytdlp, ffmpeg = self.paths()
            os.makedirs(VENDOR_DIR, exist_ok=True)
            if not os.path.isfile(ytdlp):
                if task is not None:
                    task_log(task, f"首次使用视频功能：从官方 GitHub 下载 yt-dlp {YTDLP_VERSION}"
                                   f"（约 {fmt_size(YTDLP_SIZE)}，校验 SHA-256 后才运行）")
                download_verified(YTDLP_URL, ytdlp, YTDLP_SHA256, "yt-dlp", progress)
            if not os.path.isfile(ffmpeg):
                if task is not None:
                    task_log(task, f"下载 ffmpeg {FFMPEG_VERSION}（约 {fmt_size(FFMPEG_SIZE)}，"
                                   "合并音视频/转 MP3 用，校验 SHA-256 后才运行）")
                zpath = os.path.join(VENDOR_DIR, "ffmpeg.zip")
                download_verified(FFMPEG_URL, zpath, FFMPEG_SHA256, "ffmpeg", progress)
                with zipfile.ZipFile(zpath) as z:
                    for want in ("ffmpeg.exe", "ffprobe.exe"):
                        member = next((n for n in z.namelist()
                                       if n.replace("\\", "/").rstrip("/").endswith("/bin/" + want)), None)
                        if not member:
                            raise RuntimeError(f"ffmpeg 压缩包里没找到 {want}，组件不完整，请重试。")
                        with z.open(member) as src, open(os.path.join(VENDOR_DIR, want), "wb") as out:
                            shutil.copyfileobj(src, out, 1024 * 1024)
                try:
                    os.remove(zpath)
                except OSError:
                    pass
            with open(os.path.join(VENDOR_DIR, "VIDEO-COMPONENTS.txt"), "w", encoding="utf-8") as f:
                f.write("视频组件来源与许可\n"
                        f"yt-dlp {YTDLP_VERSION}：{YTDLP_URL}\nSHA-256 {YTDLP_SHA256}\n"
                        "许可：Unlicense（打包件含其依赖许可，见 https://github.com/yt-dlp/yt-dlp ）\n"
                        f"ffmpeg {FFMPEG_VERSION}：{FFMPEG_URL}\nSHA-256 {FFMPEG_SHA256}\n"
                        "许可：GPLv3（gyan.dev essentials 构建，见 https://www.gyan.dev/ffmpeg/builds/ ）\n")
            with self.lock:
                self.state.update({"downloading": False, "percent": 100, "label": "视频组件已就绪"})
            if task is not None:
                task["comp_percent"] = 100
                task_log(task, "视频组件已就绪（yt-dlp + ffmpeg，校验通过）")
            return self.paths()
        except Exception:
            with self.lock:
                self.state["downloading"] = False
            raise

VIDEO_COMPONENTS = VideoComponents()

def video_error_hint(msg):
    m = str(msg or "")
    low = m.lower()
    if "drm" in low or "protected" in low:
        return "这个视频带 DRM 保护，本软件不绕 DRM，无法下载。"
    if any(k in low for k in ("sign in", "login", "private video", "members-only", "join this channel",
                              "age-restricted", "confirm your age", "premium", "付费", "会员")):
        return "这个视频需要登录/会员/年龄验证，本软件不导 Cookie 登录态、不绕付费墙，无法下载；公开视频可正常下。"
    if "not available in your country" in low or "geo" in low and "restrict" in low:
        return "这个视频在当前地区不可用（版权地区限制），无法下载。"
    if "video unavailable" in low or "removed" in low or "404" in low:
        return "视频不存在或已被删除/下架，请核对链接。"
    if "unsupported url" in low:
        return "yt-dlp 不支持这个链接，请确认是视频页面链接（不是首页/搜索页）。"
    if "timed out" in low or "connection" in low or "network" in low:
        return "网络连接失败，请检查网络后重试；已下部分会保留续传。"
    return "视频下载失败，请看日志详情后重试。"

def _ytdlp_json(ytdlp, url, extra):
    args = [ytdlp, "-J", "--no-warnings", "--no-progress", "--socket-timeout", "30"] + extra + [url]
    kw = {"creationflags": 0x08000000} if IS_WIN else {}
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, **kw)
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or not out:
        err = ""
        for line in (proc.stderr or "").splitlines():
            if "ERROR" in line:
                err = line.strip()
        raise RuntimeError(video_error_hint(err or proc.stderr) + (f"（{err[:200]}）" if err else ""))
    return json.loads(out.splitlines()[-1])

def resolve_video(url):
    """解析视频页面：标题/时长/清晰度/字幕；合集返回集数与每集标题（限选一集下）。"""
    if not VIDEO_COMPONENTS.ready():
        VIDEO_COMPONENTS.ensure_async()
        raise ComponentMissing("首次使用视频功能，正在下载 yt-dlp + ffmpeg 组件（约 140 MB，校验后运行），下完自动继续解析。")
    ytdlp, _ffmpeg = VIDEO_COMPONENTS.paths()
    info = _ytdlp_json(ytdlp, url, ["--flat-playlist"])
    entries = info.get("entries") or []
    if info.get("_type") == "playlist" or len(entries) > 1:
        eps = [{"index": i + 1, "title": e.get("title") or f"第 {i + 1} 集",
                "duration": e.get("duration")} for i, e in enumerate(entries[:200])]
        return {"is_playlist": True, "title": info.get("title") or "合集/播放列表",
                "count": len(entries), "episodes": eps, "duration": None,
                "qualities": [], "subtitles": []}
    if entries:
        info = _ytdlp_json(ytdlp, url, ["--no-playlist"])
    elif not info.get("formats"):
        info = _ytdlp_json(ytdlp, url, ["--no-playlist"])
    formats = info.get("formats") or []
    best_audio = 0
    for f in formats:
        if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none"):
            best_audio = max(best_audio, f.get("filesize") or f.get("filesize_approx") or 0)
    by_height = {}
    for f in formats:
        h = f.get("height")
        if h and f.get("vcodec") not in (None, "none"):
            size = (f.get("filesize") or f.get("filesize_approx") or 0)
            if f.get("acodec") in (None, "none"):
                size += best_audio
            by_height[int(h)] = max(by_height.get(int(h), 0), size)
    qualities = [{"height": h, "label": f"{h}p", "size": by_height[h]}
                 for h in sorted(by_height, reverse=True)]
    subs = sorted(set(list((info.get("subtitles") or {}).keys()) +
                      list((info.get("automatic_captions") or {}).keys())))
    return {"is_playlist": False, "title": info.get("title") or "未命名视频",
            "uploader": info.get("uploader") or "", "duration": info.get("duration"),
            "qualities": qualities, "subtitles": subs[:40],
            "extractor": info.get("extractor_key") or ""}

def build_ytdlp_args(t, ytdlp, ffmpeg, workdir):
    """组装 yt-dlp 命令（纯函数，可测）。暂停靠杀进程保留 .part，继续同参数续传。"""
    audio_only = bool(t.get("video_audio_only"))
    height = int(t.get("video_height") or 0)
    args = [ytdlp, "--no-warnings", "--newline", "--no-progress",
            "--progress-template",
            "download:XBDPROG %(progress.downloaded_bytes)s %(progress.total_bytes)s "
            "%(progress.total_bytes_estimate)s %(progress.speed)s %(progress.eta)s",
            "--continue", "--no-overwrites", "--windows-filenames",
            "--ffmpeg-location", os.path.dirname(os.path.abspath(ffmpeg)) or ".",
            "--socket-timeout", "30", "--retries", "3", "--fragment-retries", "3",
            "-o", os.path.join(workdir, "%(title).150s.%(ext)s")]
    if t.get("playlist_index"):
        args += ["--playlist-items", str(int(t["playlist_index"]))]
    else:
        args += ["--no-playlist"]
    limit = int(t.get("speed_limit_kbps") or STORE.settings.get("speed_limit_kbps", 0) or 0)
    if limit:
        args += ["--limit-rate", f"{limit}K"]
    if audio_only:
        args += ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "0"]
    else:
        if height:
            sel = (f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/bv*[height<={height}]+ba/"
                   f"b[height<={height}]/b")
        else:
            sel = "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b"
        args += ["-f", sel, "--merge-output-format", "mp4"]
        if t.get("video_subs"):
            args += ["--write-subs", "--write-auto-subs",
                     "--sub-langs", "zh.*,en.*", "--convert-subs", "srt", "--embed-subs"]
    args.append(t["url"])
    return args

# ---------- 任务创建 ----------
def new_task(url, opts=None):
    opts = opts or {}
    kind, label = classify_url(url)
    if opts.get("force_video") and kind == "http":
        kind = "video"
    if kind == "unknown":
        raise ValueError(f"不认识这个链接：{url[:80]}（支持 http/https 直链、magnet 磁力、ed2k、.m3u8）")
    if kind == "torrent_url":
        kind = "http"  # 先下种子文件本身
    name = opts.get("name") or ""
    if not name:
        if kind == "magnet":
            m = re.search(r"[?&]dn=([^&]+)", url)
            name = sanitize_filename(urllib.parse.unquote(m.group(1))) if m else "磁力任务（等待元数据）"
        elif kind == "video":
            name = sanitize_filename(opts.get("title") or opts.get("page_title") or "视频任务（等待解析）")
        elif kind == "ed2k":
            m = re.match(r"ed2k://\|file\|([^|]+)\|(\d+)\|", url, re.I)
            name = sanitize_filename(urllib.parse.unquote(m.group(1))) if m else "ED2K 任务"
        else:
            name = sanitize_filename(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1], "等待解析…")
    t = {
        "id": uuid.uuid4().hex[:12], "url": url, "kind": kind, "name": name,
        "name_from_url": not opts.get("name"),
        "category": ("音频" if opts.get("video_audio_only") else "视频") if kind == "video"
                    else (category_of(name) if kind not in ("magnet", "ed2k") else "种子"),
        "status": "queued", "size": 0, "done": 0, "speed": 0, "upload_speed": 0,
        "threads": int(opts.get("threads") or STORE.settings.get("threads", 8)),
        "retries": 0, "path": "", "dir": opts.get("dir", ""), "created": now(), "finished": None,
        "started": None, "error": "", "log": [], "chunks": [], "seg_frac": [], "piece_count": 0, "piece_length": 0, "bitfield": "", "speed_hist": [], "files": [],
        "hash_expected": opts.get("hash", ""), "hash_ok": None, "danger": False,
        "speed_limit_kbps": int(opts.get("speed_limit_kbps") or 0),
        "headers": opts.get("headers") or {}, "netdisk_label": label,
        "variant_index": opts.get("variant_index"),
        "selected_files": opts.get("selected_files"), "aria_gid": "", "connections": 0, "num_seeders": 0, "tracker_count": 0, "torrent_b64": opts.get("torrent_b64", ""), "pause_requested": False, "delete_requested": False, "deleted_at": None,
        "source": opts.get("source", ""), "page_title": opts.get("page_title", ""),
        "video_height": int(opts.get("video_height") or 0),
        "video_audio_only": bool(opts.get("video_audio_only")),
        "video_subs": bool(opts.get("video_subs")),
        "playlist_index": int(opts.get("playlist_index") or 0),
        "comp_label": "", "comp_percent": 0,
    }
    if kind == "netdisk_share":
        t["status"] = "error"
        t["error"] = f"这是{label}的分享页，不是直链。请生成直链后粘贴，或用网盘官方客户端下载；不破解会员/提取码。"
    task_log(t, f"新建任务（{ {'http':'直链','magnet':'磁力','m3u8':'网页视频流','mpd':'DASH流','torrent':'种子','ed2k':'ED2K','video':'视频页面','netdisk_share':'网盘分享'}.get(kind, kind)}）" + (f"，来源：{opts['source']}" if opts.get("source") else ""))
    if label and kind == "http":
        task_log(t, f"识别为{label}的直链，按直链下载；直链过期会提示重新获取，已下部分不丢")
    with STORE.lock:
        STORE.tasks.insert(0, t)
        STORE.save_tasks(immediate=True)
    return t

def public_task(t):
    out = {k: v for k, v in t.items() if k not in ("torrent_b64", "headers")}
    out["url_display"] = redact(t.get("url", ""))
    out["percent"] = round(100.0 * t["done"] / t["size"], 1) if t.get("size") else (100.0 if t["status"] == "done" else 0)
    if task_deleted(t):
        # 已删除栏只静态显示：不读速度/节点/剩余，用时冻结在删除时刻
        out["status"] = "deleted"; out["speed"] = 0; out["upload_speed"] = 0
        out["connections"] = 0; out["num_seeders"] = 0; out["eta_sec"] = None
        end = t.get("deleted_at") or t.get("finished") or t.get("created") or now()
    else:
        if t.get("speed") and t.get("size") and t["size"] > t["done"]:
            out["eta_sec"] = int((t["size"] - t["done"]) / t["speed"])
        else:
            out["eta_sec"] = None
        end = t.get("finished") or now()
    out["elapsed_sec"] = int(end - t["created"]) if t.get("created") else 0
    return out


def bt_selfcheck():
    """BT 连接自检：aria2 运行、监听端口、DHT 路由表、tracker 列表、入口解析。"""
    items = []
    ok_all = True
    def item(name, ok, detail):
        nonlocal ok_all
        ok_all = ok_all and ok
        items.append({"name": name, "ok": bool(ok), "detail": detail})
    exe = ARIA.exe_path()
    item("Aria2 Next 组件", bool(exe), exe or "未找到 aria2c.exe，磁力/种子/ED2K 不可用")
    running = False
    if exe:
        try:
            running = ARIA.ensure()
            ver = ARIA.call("aria2.getVersion").get("version", "") if running else ""
        except Exception as e:
            ver = str(e)
        item("Aria2 Next 运行", running, f"版本 {ver}" if running else f"启动失败：{ver}")
    bt_port = int(STORE.settings.get("bt_listen_port", 6881) or 6881)
    # aria2 在 listen-port 范围内监听 TCP；逐个试连确认真在听
    listening = None
    if running:
        for p in range(bt_port, bt_port + 10):
            try:
                with socket.create_connection(("127.0.0.1", p), timeout=1):
                    listening = p; break
            except Exception:
                continue
    item("BT 监听端口", listening is not None,
         f"正在监听 {listening}（范围 {bt_port}-{bt_port + 9}）。首次运行 Windows 防火墙弹窗请允许 aria2c，否则别人连不进来、速度受影响"
         if listening else f"{bt_port}-{bt_port + 9} 没在监听，可能被占用或防火墙拦截，可在设置里换个端口")
    dht_path = os.path.join(DATA_DIR, "dht.dat")
    dht_size = os.path.getsize(dht_path) if os.path.exists(dht_path) else 0
    item("DHT 路由表", True,
         f"已保存到数据目录（{dht_size} 字节），下次启动直接用，不用冷启动找节点" if dht_size
         else "还没生成（首次连上 DHT 后自动保存到数据目录），入口节点 " + DHT_ENTRY)
    trs = public_trackers()
    item("公共 tracker", len(trs) >= 10, f"随包 {len(trs)} 个（ngosang/trackerslist 2026-12-25 版），公开磁链/种子自动注入，私有种子不注入")
    try:
        socket.gethostbyname(DHT_ENTRY.split(":")[0])
        item("DHT 入口解析", True, DHT_ENTRY + " 域名可解析")
    except Exception as e:
        item("DHT 入口解析", False, f"{DHT_ENTRY} 解析失败（{e}），检查网络/DNS")
    return {"ok": ok_all, "items": items,
            "summary": "工具这边 BT 配置正常；若某个磁链仍 0 节点，多半是那个种子没人做种，换个种子对比即可。"
                       if ok_all else "上面有项目没通过，先按提示处理再试磁链。"}

def state_payload():
    with STORE.lock:
        tasks = [public_task(t) for t in STORE.tasks]
        counts = {}
        for t in STORE.tasks:
            if t["status"] == "deleted":
                counts["已删除"] = counts.get("已删除", 0) + 1
            elif t["status"] == "done":
                counts["已下载"] = counts.get("已下载", 0) + 1
                counts[t.get("category", "其他")] = counts.get(t.get("category", "其他"), 0) + 1
            else:
                counts["正在下载"] = counts.get("正在下载", 0) + 1
        total_speed = sum(t.get("speed", 0) for t in STORE.tasks if t["status"] == "downloading")
        downloading = sum(1 for t in STORE.tasks if t["status"] == "downloading")
        queued = sum(1 for t in STORE.tasks if t["status"] == "queued")
    try:
        free = shutil.disk_usage(STORE.settings["download_dir"] if os.path.exists(STORE.settings["download_dir"]) else os.path.expanduser("~")).free
    except Exception:
        free = 0
    return {"tasks": tasks, "counts": counts, "settings": STORE.settings,
            "video_components": VIDEO_COMPONENTS.status(),
            "total_speed": total_speed, "downloading": downloading, "queued": queued,
            "disk_free": free, "version": VERSION, "token_hint": TOKEN[:4] + "…"}

# ---------- 本地接口 ----------
TOKEN_PATH = os.path.join(DATA_DIR, "token.txt")
if os.path.exists(TOKEN_PATH):
    TOKEN = open(TOKEN_PATH, encoding="utf-8").read().strip()
else:
    TOKEN = uuid.uuid4().hex
    with open(TOKEN_PATH, "w", encoding="utf-8") as f:
        f.write(TOKEN)

def load_ui():
    p = os.path.join(BASE_DIR, "ui.html")
    if os.path.exists(p):
        return open(p, encoding="utf-8").read()
    return "<h1>界面文件 ui.html 缺失</h1>"

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-XBD-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send(200, b"{}")

    def _authed(self, qs):
        tok = self.headers.get("X-XBD-Token") or (qs.get("t") or [""])[0]
        cookie = self.headers.get("Cookie", "")
        m = re.search(r"xbd_token=([0-9a-f]+)", cookie)
        return tok == TOKEN or (m and m.group(1) == TOKEN)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        if parsed.path in ("/", "/index.html"):
            if not self._authed(qs):
                self._send(200, "<meta charset=utf-8><h2>小不点下载器</h2><p>请从软件窗口打开界面（地址里带令牌），不要直接收藏这个地址。</p>", "text/html; charset=utf-8")
                return
            html = load_ui().replace("__XBD_TOKEN__", TOKEN)
            body = html.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Set-Cookie", f"xbd_token={TOKEN}; Path=/; SameSite=Strict")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/health":
            self._send(200, {"ok": True, "version": VERSION})
            return
        if not self._authed(qs):
            self._send(403, {"error": "令牌不对，请从下载器界面操作；扩展请在设置里填令牌"})
            return
        try:
            if parsed.path == "/api/state":
                self._send(200, state_payload())
            elif parsed.path == "/api/token":
                self._send(200, {"token": TOKEN, "port": SERVER_PORT})
            else:
                self._send(404, {"error": "not found"})
        except Exception as e:
            self._send(400, {"error": str(e)[:300]})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if not self._authed(qs):
            self._send(403, {"error": "令牌不对"})
            return
        try:
            body = json.loads(raw.decode() or "{}")
        except Exception:
            body = {}
        try:
            self.handle_post(parsed.path, body)
        except Exception as e:
            traceback.print_exc()
            self._send(400, {"error": str(e)[:400]})

    def handle_post(self, path, body):
        if path == "/api/add":
            urls = body.get("urls") or extract_urls(body.get("text", ""))
            if not urls:
                raise ValueError("没有识别到链接，请粘贴 http/https 直链、magnet 磁力、ed2k 或 m3u8 地址（一行一个）")
            created, errors = [], []
            for u in urls[:200]:
                try:
                    opts = {k: body.get(k) for k in ("dir", "threads", "hash", "speed_limit_kbps", "variant_index", "name", "source", "page_title", "title", "video_height", "video_audio_only", "video_subs", "playlist_index", "force_video") if body.get(k)}
                    if not opts.get("page_title") and body.get("pageTitle"):
                        opts["page_title"] = body["pageTitle"]
                    if body.get("referer"):
                        opts["headers"] = {"Referer": body["referer"]}
                    t = new_task(u.strip(), opts)
                    created.append(public_task(t))
                except Exception as e:
                    errors.append(str(e))
            self._send(200, {"created": created, "errors": errors})
        elif path == "/api/torrent":
            data = body.get("data_b64", "")
            if not data:
                raise ValueError("种子文件为空")
            raw = base64.b64decode(data)
            if not raw.startswith(b"d") or b"announce" not in raw[:2000]:
                raise ValueError("这不像 .torrent 种子文件")
            t = new_task("torrent://" + sanitize_filename(body.get("name", "种子.torrent")),
                         {"name": sanitize_filename(body.get("name", "种子.torrent")), "torrent_b64": data})
            t["kind"] = "torrent"; t["category"] = "种子"
            STORE.save_tasks(immediate=True)
            self._send(200, {"created": [public_task(t)]})
        elif path == "/api/task/action":
            self.task_action(body)
        elif path == "/api/video/resolve":
            url = (body.get("url") or "").strip()
            if not url:
                raise ValueError("先粘贴视频页面链接")
            try:
                self._send(200, {"ok": True, "info": resolve_video(url)})
            except ComponentMissing as e:
                self._send(200, {"ok": False, "need_components": True, "error": str(e),
                                 "components": VIDEO_COMPONENTS.status()})
        elif path == "/api/video/components":
            self._send(200, {"ok": True, "components": VIDEO_COMPONENTS.status()})
        elif path == "/api/bt/selfcheck":
            self._send(200, bt_selfcheck())
        elif path == "/api/settings":
            for k in DEFAULT_SETTINGS:
                if k in body and k != "saved_at":
                    STORE.settings[k] = body[k]
            os.makedirs(STORE.settings["download_dir"], exist_ok=True)
            STORE.save_settings()
            self._send(200, {"ok": True, "saved_at": STORE.settings["saved_at"], "settings": STORE.settings})
        elif path == "/api/hash":
            t = STORE.get(body.get("id", ""))
            if not t or not t.get("path") or not os.path.isfile(t["path"]):
                raise ValueError("任务文件不存在，无法校验")
            ok = ENGINE.verify_hash(t, body.get("expected", ""))
            self._send(200, {"ok": ok, "actual": t["hash_actual"]})
        elif path == "/api/open":
            t = STORE.get(body.get("id", ""))
            if not t or not t.get("path"):
                raise ValueError("还没有文件路径")
            what = body.get("what", "file")
            if IS_WIN:
                if what == "folder":
                    subprocess.Popen(["explorer", "/select,", t["path"]])
                else:
                    os.startfile(t["path"])  # noqa
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(t["path"]) if what == "folder" else t["path"]])
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def task_action(self, body):
        ids = body.get("ids") or [body.get("id")]
        action = body.get("action", "")
        errors = []
        for tid in ids:
            t = STORE.get(tid)
            if not t:
                continue
            if action == "pause":
                with ENGINE.lock:
                    ev = ENGINE.running.get(tid)
                if ev:
                    ev.set()
                ENGINE.kill_proc(tid)  # 视频任务：停 yt-dlp 进程，分片保留续传
                if t["status"] in ("queued", "downloading", "waiting", "paused"):
                    # 先落暂停状态再停 aria2：aria2.pause 联系 tracker 会卡，
                    # 旧版等它返回才改状态，界面长时间显示下载中像没反应（v1.2.1）
                    t["pause_requested"] = True
                    t["status"] = "paused"; t["speed"] = 0; t["upload_speed"] = 0
                    if t.get("aria_gid"):
                        try:
                            aria_pause(t["aria_gid"])
                            task_log(t, "已暂停")
                        except Exception as e:
                            msg = f"暂停失败：aria2 没停下来（{str(e)[:120]}），已记下暂停，稍后会自动重试；还不行就重启软件后再暂停"
                            task_log(t, msg); errors.append(msg)
                    else:
                        task_log(t, "已暂停")
            elif action == "resume":
                t["pause_requested"] = False; t["delete_requested"] = False; t["deleted_at"] = None
                if t.get("aria_gid") and t["status"] == "paused":
                    try:
                        ARIA.call("aria2.unpause", [t["aria_gid"]])
                        t["status"] = "downloading"; t["error"] = ""
                        task_log(t, "继续下载")
                        continue
                    except Exception:
                        t["aria_gid"] = ""
                if t["status"] in ("paused", "error", "deleted"):
                    t["status"] = "queued"; t["error"] = ""
                    task_log(t, "继续下载（断点续传）")
            elif action == "delete":
                was_deleted = task_deleted(t)
                # 先落已删除并清读数，再停线程/引擎；收尾与同步都尊重删除标志
                freeze_deleted(t)
                with ENGINE.lock:
                    ev = ENGINE.running.get(tid)
                if ev:
                    ev.set()
                ENGINE.kill_proc(tid)  # 视频任务：删除即停进程，不再读数
                if t.get("aria_gid"):
                    try:
                        aria_remove(t["aria_gid"]); t["aria_gid"] = ""
                    except Exception as e:
                        msg = f"删除失败：引擎任务没停下来（{str(e)[:120]}），已移到「已删除」且不再读数，稍后会自动重试；还不行就重启软件后再彻底删除"
                        task_log(t, msg); errors.append(msg)
                if was_deleted:
                    # 真删：引擎没停时保留记录重试，不假装清掉
                    if t.get("aria_gid"):
                        pass
                    else:
                        if body.get("delete_file") and t.get("path") and os.path.isfile(t["path"]):
                            try:
                                os.remove(t["path"])
                            except Exception as e:
                                msg = f"删除文件失败：{str(e)[:120]}，记录已清除，请手动删除文件"
                                errors.append(msg)
                        shutil.rmtree(os.path.join(PARTS_DIR, tid), ignore_errors=True)
                        STORE.tasks = [x for x in STORE.tasks if x["id"] != tid]
                else:
                    task_log(t, "已移到「已删除」，已停止下载且不再读数；在那里再删一次才真删")
            elif action == "redownload":
                shutil.rmtree(os.path.join(PARTS_DIR, tid), ignore_errors=True)
                t["done"] = 0; t["chunks"] = []; t["seg_frac"] = []; t["piece_count"] = 0; t["bitfield"] = ""; t["aria_gid"] = ""; t["pause_requested"] = False; t["delete_requested"] = False; t["deleted_at"] = None; t["status"] = "queued"; t["error"] = ""
                task_log(t, "重新下载（已清断点）")
            elif action == "select_files":
                t["selected_files"] = body.get("files") or []
                if t.get("aria_gid"):
                    try:
                        ARIA.call("aria2.changeOption", [t["aria_gid"], {"select-file": ",".join(str(i) for i in t["selected_files"])}])
                        task_log(t, f"已选 {len(t['selected_files'])} 个文件下载")
                    except Exception as e:
                        task_log(t, f"选文件失败：{e}")
            elif action == "set_limit":
                t["speed_limit_kbps"] = int(body.get("kbps") or 0)
                task_log(t, f"单任务限速：{t['speed_limit_kbps']} KB/s" if t["speed_limit_kbps"] else "单任务不限速")
            elif action == "rename_category":
                t["category"] = body.get("category", t["category"])
        STORE.save_tasks(immediate=True)
        self._send(200, {"ok": not errors, "errors": errors})

SERVER_PORT = PORT_PREF

# 界面窗口专用参数：独立 profile + 不加载任何浏览器插件/默认应用，
# 避免首跑导入、插件弹窗。绝不把界面网址交给默认浏览器打开
# （v1.0.0 找不到写死路径的 Edge 时走默认浏览器，用户默认 Chrome 就每次弹 Chrome）。
UI_BROWSER_FLAGS = ["--no-first-run", "--no-default-browser-check",
                    "--disable-extensions", "--disable-default-apps",
                    "--disable-component-extensions-with-background-pages",
                    "--window-size=1360,860"]

def browser_candidates(env=None, registry_paths=None):
    """按优先级列 Edge、Chrome 候选路径（纯函数，可测）。
    registry_paths: {"msedge.exe": 路径, "chrome.exe": 路径} 来自注册表 App Paths。"""
    env = os.environ if env is None else env
    registry_paths = registry_paths or {}
    rel = {"msedge.exe": os.path.join("Microsoft", "Edge", "Application", "msedge.exe"),
           "chrome.exe": os.path.join("Google", "Chrome", "Application", "chrome.exe")}
    roots = [env.get("ProgramFiles(x86)"), env.get("ProgramFiles"), env.get("LOCALAPPDATA")]
    out = []
    for exe in ("msedge.exe", "chrome.exe"):  # Edge 优先，其次 Chrome
        cands = []
        if registry_paths.get(exe):
            cands.append(registry_paths[exe])
        for root in roots:
            if root:
                cands.append(os.path.join(root, rel[exe]))
        for c in cands:
            if c and c not in out:
                out.append(c)
    return out

def registry_browser_paths():
    """从注册表 App Paths 查 Edge/Chrome 真实安装路径（HKCU 优先于 HKLM）。"""
    found = {}
    try:
        import winreg
    except ImportError:
        return found
    for exe in ("msedge.exe", "chrome.exe"):
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (0, getattr(winreg, "KEY_WOW64_32KEY", 0)):
                try:
                    key = 'SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\' + exe
                    with winreg.OpenKey(hive, key,
                                        0, winreg.KEY_READ | view) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                    if val:
                        found[exe] = os.path.expandvars(val.strip('"'))
                        break
                except OSError:
                    continue
            if exe in found:
                break
    return found

def build_ui_command(browser, url, profile):
    return [browser, f"--app={url}", f"--user-data-dir={profile}"] + UI_BROWSER_FLAGS

def _ui_error(msg):
    try:
        with open(os.path.join(BASE_DIR, "error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass
    print(msg, flush=True)
    if IS_WIN:
        try:
            ctypes.windll.user32.MessageBoxW(None, msg, APP_NAME, 0x30)
        except Exception:
            pass

def open_ui(port):
    url = f"http://127.0.0.1:{port}/?t={TOKEN}"
    if os.environ.get("XBD_NO_BROWSER"):
        print("UI:", url, flush=True)
        return True
    if not IS_WIN:
        print("UI:", url, flush=True)
        return True
    # 新 profile 目录：旧 edge-profile 的首次运行标记/导入状态不再带进来；
    # 任务/设置/历史在 DATA_DIR 其他文件里，不受影响。
    profile = os.path.join(DATA_DIR, "ui-profile-v2")
    try:
        os.makedirs(profile, exist_ok=True)
    except OSError:
        pass
    tried = []
    for browser in browser_candidates(registry_paths=registry_browser_paths()):
        if not os.path.exists(browser):
            continue
        tried.append(browser)
        try:
            subprocess.Popen(build_ui_command(browser, url, profile))
            return True
        except OSError as e:
            _ui_error(f"用 {browser} 打开界面失败：{e}，继续找下一个浏览器。")
    _ui_error("没找到可用的 Edge 或 Chrome，界面打不开。下载服务已在后台运行，"
              "请安装 Microsoft Edge 或 Google Chrome 后重新打开小不点下载器；"
              f"也可以手动在浏览器打开 http://127.0.0.1:{port}/ （已查找：{tried or '注册表与常见安装路径均无'}）")
    return False

def main():
    global SERVER_PORT
    os.makedirs(STORE.settings["download_dir"], exist_ok=True)
    # 单实例：端口占用且健康检查通过则只打开界面
    server = None
    for port in range(PORT_PREF, PORT_PREF + 20):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            SERVER_PORT = port
            break
        except OSError:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
                    if json.loads(r.read()).get("ok"):
                        open_ui(port)
                        return
            except Exception:
                continue
    if server is None:
        raise RuntimeError("本地端口都被占用，启动失败")
    with open(os.path.join(DATA_DIR, "port.txt"), "w") as f:
        f.write(str(SERVER_PORT))
    th = threading.Thread(target=ENGINE.scheduler, daemon=True)
    th.start()
    print(f"{APP_NAME} v{VERSION} 已启动 http://127.0.0.1:{SERVER_PORT}", flush=True)
    open_ui(SERVER_PORT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        ARIA.stop()
        STORE.save_tasks(immediate=True)

if __name__ == "__main__":
    try:
        main()
    except Exception:
        err = traceback.format_exc()
        try:
            with open(os.path.join(BASE_DIR, "error.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + err + "\n")
        except Exception:
            pass
        if IS_WIN:
            try:
                ctypes.windll.user32.MessageBoxW(None, "小不点下载器启动失败，详情在同目录 error.log。\n" + err[-400:], APP_NAME, 0x10)
            except Exception:
                pass
        raise
