"use strict";
/*
 * 小不点个人下载器 - 网页视频嗅探（MV3 service worker）
 *
 * 只监听、不阻断网络请求（MV3 非阻断 webRequest 需要 host_permissions）。
 * 收集到的媒体 URL 按 tabId 存入 chrome.storage.session，关浏览器即清。
 * 不绕过 DRM / 付费墙：只记录浏览器已经正常请求到的公开媒体地址。
 */

const DEFAULT_API_BASE = "http://127.0.0.1:18777";
const MAX_PER_TAB = 300;

// 按扩展名识别
const MEDIA_EXTS = new Set([
  "mp4", "webm", "mkv", "mp3", "m4a", "m3u8", "mpd",
  "ts", "flv", "mov", "m4v", "aac", "ogg", "wav", "opus"
]);

// 按 Content-Type 识别（扩展名缺失时靠它）
function extFromContentType(ct) {
  if (!ct) return "";
  const t = ct.split(";")[0].trim().toLowerCase();
  if (t === "application/vnd.apple.mpegurl" || t === "application/x-mpegurl" ||
      t === "audio/mpegurl" || t === "audio/x-mpegurl") return "m3u8";
  if (t === "application/dash+xml") return "mpd";
  if (t === "video/mp4") return "mp4";
  if (t === "video/webm") return "webm";
  if (t === "video/x-matroska") return "mkv";
  if (t === "video/quicktime") return "mov";
  if (t === "video/x-flv") return "flv";
  if (t === "video/mp2t") return "ts";
  if (t === "audio/mpeg") return "mp3";
  if (t === "audio/mp4" || t === "audio/x-m4a") return "m4a";
  if (t === "audio/aac") return "aac";
  if (t === "audio/ogg") return "ogg";
  if (t === "audio/wav" || t === "audio/x-wav") return "wav";
  if (t.startsWith("video/")) return "mp4";
  if (t.startsWith("audio/")) return "mp3";
  return "";
}

function isMediaContentType(ct) {
  if (!ct) return false;
  const t = ct.split(";")[0].trim().toLowerCase();
  return t.startsWith("video/") || t.startsWith("audio/") ||
    t === "application/vnd.apple.mpegurl" ||
    t === "application/x-mpegurl" ||
    t === "application/dash+xml";
}

function headerValue(headers, name) {
  if (!headers) return "";
  const lower = name.toLowerCase();
  for (const h of headers) {
    if (h.name && h.name.toLowerCase() === lower) return h.value || "";
  }
  return "";
}

function parseUrl(raw) {
  try { return new URL(raw); } catch (e) { return null; }
}

function extFromUrl(u) {
  const path = u.pathname || "";
  const m = path.match(/\.([a-z0-9]{2,5})$/i);
  return m ? m[1].toLowerCase() : "";
}

function fileNameFromUrl(u, ext) {
  let name = "";
  try {
    const parts = (u.pathname || "").split("/").filter(Boolean);
    name = decodeURIComponent(parts[parts.length - 1] || "");
  } catch (e) { name = ""; }
  if (!name) name = u.hostname || "未命名资源";
  if (ext && !name.toLowerCase().endsWith("." + ext)) name += "." + ext;
  return name;
}

// 从 URL / 文件名里找清晰度线索，如 1080p、720、4k、1920x1080
function qualityHint(text) {
  const s = String(text || "").toLowerCase();
  const dim = s.match(/(3840|2560|1920|1280|854|640)\s*[x×]\s*(2160|1440|1080|720|480|360)/);
  if (dim) return dim[1] + "×" + dim[2];
  if (/(^|[^0-9])2160p?([^0-9]|$)/.test(s) || s.includes("4k")) return "2160p / 4K";
  if (/(^|[^0-9])1440p?([^0-9]|$)/.test(s)) return "1440p";
  if (/(^|[^0-9])1080p?([^0-9]|$)/.test(s)) return "1080p";
  if (/(^|[^0-9])720p?([^0-9]|$)/.test(s)) return "720p";
  if (/(^|[^0-9])480p?([^0-9]|$)/.test(s)) return "480p";
  if (/(^|[^0-9])360p?([^0-9]|$)/.test(s)) return "360p";
  if (s.includes("hd")) return "HD 线索";
  return "";
}

const TYPE_LABELS = {
  m3u8: "HLS 流", mpd: "DASH 流", mp4: "MP4 视频", webm: "WebM 视频",
  mkv: "MKV 视频", mov: "MOV 视频", flv: "FLV 视频", m4v: "M4V 视频",
  ts: "TS 分片", mp3: "MP3 音频", m4a: "M4A 音频", aac: "AAC 音频",
  ogg: "OGG 音频", wav: "WAV 音频", opus: "Opus 音频"
};

function looksLikeTracking(u) {
  const s = (u.hostname + u.pathname).toLowerCase();
  return s.includes("doubleclick") || s.includes("/tracking") ||
    s.includes("/beacon") || s.includes("/pixel") || s.includes("analytics");
}

/*
 * 判断一条响应是不是要收的媒体；返回资源对象或 null。
 * 过滤规则：
 *  - 图片一律不收（追踪像素、封面图都排除）；
 *  - 非媒体扩展名且非媒体 Content-Type 不收；
 *  - 已知大小且小于 32KB 的普通音视频多半是广告/提示音，丢弃
 *    （m3u8/mpd 清单本身就小，不受此限）；
 *  - 明显追踪域名/路径丢弃。
 */
function toResource(details) {
  if (!details || details.tabId == null || details.tabId < 0) return null;
  if (details.statusCode && (details.statusCode < 200 || details.statusCode >= 400)) return null;
  const u = parseUrl(details.url || "");
  if (!u || (u.protocol !== "http:" && u.protocol !== "https:")) return null;
  if (looksLikeTracking(u)) return null;

  const ct = headerValue(details.responseHeaders, "content-type");
  const ctl = ct.split(";")[0].trim().toLowerCase();
  if (ctl.startsWith("image/")) return null;

  let ext = extFromUrl(u);
  const byExt = MEDIA_EXTS.has(ext);
  const byType = isMediaContentType(ct);
  if (!byExt && !byType) return null;
  if (!byExt) ext = extFromContentType(ct) || "mp4";

  const lenRaw = headerValue(details.responseHeaders, "content-length");
  const size = lenRaw ? parseInt(lenRaw, 10) : 0;
  const isManifest = ext === "m3u8" || ext === "mpd";
  if (!isManifest && size > 0 && size < 32 * 1024) return null;

  const fileName = fileNameFromUrl(u, ext);
  return {
    url: details.url,
    ext: ext,
    typeLabel: TYPE_LABELS[ext] || ext.toUpperCase(),
    contentType: ctl,
    size: Number.isFinite(size) ? size : 0,
    fileName: fileName,
    quality: qualityHint(details.url + " " + fileName),
    time: Date.now()
  };
}

/* ---- 按 tab 存取（串行化，避免并发写覆盖） ---- */
const tabQueues = new Map();

function storageKey(tabId) { return "tab_" + tabId; }

function enqueue(tabId, task) {
  const prev = tabQueues.get(tabId) || Promise.resolve();
  const next = prev.then(task, task);
  tabQueues.set(tabId, next.catch(function () {}));
  return next;
}

async function readTab(tabId) {
  const data = await chrome.storage.session.get(storageKey(tabId));
  const list = data[storageKey(tabId)];
  return Array.isArray(list) ? list : [];
}

async function updateBadge(tabId, count) {
  try {
    await chrome.action.setBadgeBackgroundColor({ tabId: tabId, color: "#2563eb" });
    await chrome.action.setBadgeText({ tabId: tabId, text: count > 0 ? String(count) : "" });
  } catch (e) { /* 标签页可能已关闭 */ }
}

function addResource(tabId, res) {
  return enqueue(tabId, async function () {
    const list = await readTab(tabId);
    const idx = list.findIndex(function (it) { return it.url === res.url; });
    if (idx >= 0) {
      // 同一 URL 只补全信息（大小/类型），不重复计数
      const old = list[idx];
      if (!old.size && res.size) old.size = res.size;
      if (!old.contentType && res.contentType) old.contentType = res.contentType;
      if (!old.quality && res.quality) old.quality = res.quality;
    } else {
      list.push(res);
      if (list.length > MAX_PER_TAB) list.splice(0, list.length - MAX_PER_TAB);
    }
    const obj = {};
    obj[storageKey(tabId)] = list;
    await chrome.storage.session.set(obj);
    await updateBadge(tabId, list.length);
  });
}

function clearTab(tabId) {
  return enqueue(tabId, async function () {
    await chrome.storage.session.remove(storageKey(tabId));
    await updateBadge(tabId, 0);
  });
}

/* ---- 网络监听（仅监听，不阻断、不改请求） ---- */
function onResponse(details) {
  const res = toResource(details);
  if (res) addResource(details.tabId, res);
}

chrome.webRequest.onHeadersReceived.addListener(
  onResponse,
  { urls: ["<all_urls>"] },
  ["responseHeaders"]
);

chrome.webRequest.onCompleted.addListener(
  onResponse,
  { urls: ["<all_urls>"] },
  ["responseHeaders"]
);

/* ---- 标签页生命周期 ---- */
chrome.tabs.onRemoved.addListener(function (tabId) {
  clearTab(tabId);
  tabQueues.delete(tabId);
});

// 主框架开始加载新地址时清空上一页的嗅探结果
const lastTabUrl = new Map();
chrome.tabs.onUpdated.addListener(function (tabId, changeInfo, tab) {
  if (changeInfo.status === "loading" && changeInfo.url) {
    const prev = lastTabUrl.get(tabId);
    if (prev && prev !== changeInfo.url) clearTab(tabId);
    lastTabUrl.set(tabId, changeInfo.url);
  } else if (tab && tab.url && !lastTabUrl.has(tabId)) {
    lastTabUrl.set(tabId, tab.url);
  }
});

/* ---- 发送到本地下载器 ---- */
async function getSettings() {
  const data = await chrome.storage.local.get(["apiBase", "token"]);
  const apiBase = String(data.apiBase || DEFAULT_API_BASE).trim().replace(/\/+$/, "") || DEFAULT_API_BASE;
  const token = String(data.token || "").trim();
  return { apiBase: apiBase, token: token };
}

async function sendToDownloader(urls, pageTitle, pageUrl, video) {
  const clean = (urls || []).filter(function (u) { return typeof u === "string" && /^https?:\/\//i.test(u); });
  if (!clean.length) return { ok: false, error: "没有可发送的链接。" };

  const settings = await getSettings();
  if (!settings.token) {
    return {
      ok: false,
      error: "还没填令牌：请打开「小不点个人下载器」的设置页复制令牌，粘贴到本扩展弹窗下方的「令牌」框里保存，再重新发送。"
    };
  }

  const controller = new AbortController();
  const timer = setTimeout(function () { controller.abort(); }, 6000);
  let resp;
  try {
    resp = await fetch(settings.apiBase + "/api/add", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-XBD-Token": settings.token
      },
      body: JSON.stringify({
        urls: clean,
        source: "extension",
        pageTitle: pageTitle || "",
        pageUrl: pageUrl || "",
        force_video: !!video,
        title: video ? (pageTitle || "") : ""
      }),
      signal: controller.signal
    });
  } catch (e) {
    return {
      ok: false,
      error: "连不上本地下载器（" + settings.apiBase + "）。请确认「小不点个人下载器」已经启动、没有被防火墙拦住，接口地址填对了，再重试。"
    };
  } finally {
    clearTimeout(timer);
  }

  let bodyText = "";
  try { bodyText = await resp.text(); } catch (e) { bodyText = ""; }
  if (!resp.ok) {
    if (resp.status === 401 || resp.status === 403) {
      return { ok: false, error: "下载器拒绝了请求（" + resp.status + "）：多半是令牌不对，请从下载器设置页重新复制令牌填入。" };
    }
    return { ok: false, error: "下载器返回错误（" + resp.status + "）" + (bodyText ? "：" + bodyText.slice(0, 200) : "，请稍后重试。") };
  }
  return { ok: true, count: clean.length };
}

/* ---- 页面内小提示（右键发送时用；失败就静默） ---- */
async function toastInPage(tabId, text, ok) {
  if (tabId == null || tabId < 0) return;
  try {
    await chrome.scripting.executeScript({
      target: { tabId: tabId },
      func: function (msg, good) {
        var el = document.createElement("div");
        el.textContent = msg;
        el.style.cssText = "position:fixed;top:18px;right:18px;z-index:2147483647;" +
          "max-width:360px;padding:12px 16px;border-radius:10px;color:#fff;" +
          "font:14px/1.5 system-ui,sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.35);" +
          "background:" + (good ? "#2563eb" : "#b91c1c");
        document.documentElement.appendChild(el);
        setTimeout(function () { el.remove(); }, 4200);
      },
      args: [text, !!ok]
    });
  } catch (e) { /* 特殊页面（扩展页、应用商店等）注入不了，忽略 */ }
}

/* ---- 右键菜单 ---- */
chrome.runtime.onInstalled.addListener(function () {
  chrome.contextMenus.removeAll(function () {
    chrome.contextMenus.create({
      id: "xbd-download",
      title: "用小不点下载器下载",
      contexts: ["link", "video", "audio", "page"]
    });
    chrome.contextMenus.create({
      id: "xbd-download-video",
      title: "用小不点下载当前页视频（yt-dlp）",
      contexts: ["page"]
    });
  });
});

chrome.contextMenus.onClicked.addListener(async function (info, tab) {
  if (info.menuItemId !== "xbd-download" && info.menuItemId !== "xbd-download-video") return;
  const isVideo = info.menuItemId === "xbd-download-video";
  const url = isVideo ? (info.pageUrl || (tab && tab.url) || "")
                      : (info.linkUrl || info.srcUrl || info.pageUrl || (tab && tab.url) || "");
  const result = await sendToDownloader(
    [url],
    tab ? tab.title : "",
    info.pageUrl || (tab ? tab.url : ""),
    isVideo
  );
  const tabId = tab ? tab.id : null;
  if (result.ok) {
    toastInPage(tabId, "已发送到小不点下载器，打开下载器即可看到任务。", true);
  } else {
    toastInPage(tabId, result.error, false);
  }
});

/* ---- 弹窗消息 ---- */
chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
  if (!msg || typeof msg !== "object") return false;

  if (msg.type === "xbd-send") {
    sendToDownloader(msg.urls || [], msg.pageTitle || "", msg.pageUrl || "", !!msg.video)
      .then(sendResponse)
      .catch(function (e) {
        sendResponse({ ok: false, error: "发送失败：" + (e && e.message ? e.message : "未知错误") });
      });
    return true; // 异步回复
  }

  if (msg.type === "xbd-clear-tab" && typeof msg.tabId === "number") {
    clearTab(msg.tabId)
      .then(function () { sendResponse({ ok: true }); })
      .catch(function () { sendResponse({ ok: false }); });
    return true;
  }

  if (msg.type === "xbd-get-settings") {
    getSettings().then(sendResponse);
    return true;
  }

  return false;
});
