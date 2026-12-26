"use strict";
/*
 * 小不点个人下载器 - 嗅探弹窗
 * 数据来源：
 *  1) background 通过 webRequest 收集、按 tabId 存在 storage.session 的资源；
 *  2) 打开弹窗时再扫一遍页面里的 <video>/<audio>/<source> 和媒体直链，补漏。
 * 发送统一交给 background（它负责读令牌、拼请求、报人话错误）。
 */

const DEFAULT_API_BASE = "http://127.0.0.1:18777";
const MEDIA_EXTS = ["mp4", "webm", "mkv", "mp3", "m4a", "m3u8", "mpd", "ts", "flv", "mov", "m4v", "aac", "ogg", "wav", "opus"];
const TYPE_LABELS = {
  m3u8: "HLS 流", mpd: "DASH 流", mp4: "MP4 视频", webm: "WebM 视频",
  mkv: "MKV 视频", mov: "MOV 视频", flv: "FLV 视频", m4v: "M4V 视频",
  ts: "TS 分片", mp3: "MP3 音频", m4a: "M4A 音频", aac: "AAC 音频",
  ogg: "OGG 音频", wav: "WAV 音频", opus: "Opus 音频"
};

let currentTab = null;
let resources = [];

const $ = function (id) { return document.getElementById(id); };

function showStatus(text, ok) {
  const el = $("status");
  el.textContent = text;
  el.className = "status " + (ok ? "ok" : "err");
  el.hidden = !text;
}

function formatSize(bytes) {
  if (!bytes || bytes <= 0) return "大小未知";
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  if (bytes < 1024 * 1024 * 1024) return (bytes / 1024 / 1024).toFixed(1) + " MB";
  return (bytes / 1024 / 1024 / 1024).toFixed(2) + " GB";
}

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
  return "";
}

function describeUrl(url) {
  let ext = "";
  let fileName = "";
  try {
    const u = new URL(url);
    const parts = u.pathname.split("/").filter(Boolean);
    fileName = decodeURIComponent(parts[parts.length - 1] || u.hostname);
    const m = u.pathname.match(/\.([a-z0-9]{2,5})$/i);
    if (m) ext = m[1].toLowerCase();
  } catch (e) { fileName = url; }
  if (!MEDIA_EXTS.includes(ext)) ext = "mp4";
  return {
    url: url,
    ext: ext,
    typeLabel: TYPE_LABELS[ext] || ext.toUpperCase(),
    contentType: "",
    size: 0,
    fileName: fileName,
    quality: qualityHint(url + " " + fileName),
    fromPage: true
  };
}

function sortResources(list) {
  const rank = function (r) {
    if (r.ext === "m3u8" || r.ext === "mpd") return 0;      // 流媒体清单最有用
    if (["mp4", "webm", "mkv", "mov", "flv", "m4v"].includes(r.ext)) return 1;
    if (["mp3", "m4a", "aac", "ogg", "wav", "opus"].includes(r.ext)) return 2;
    return 3;                                                // TS 分片排最后
  };
  return list.slice().sort(function (a, b) {
    const d = rank(a) - rank(b);
    if (d !== 0) return d;
    return (b.size || 0) - (a.size || 0);
  });
}

function updateCount() {
  const checked = document.querySelectorAll(".item input[type=checkbox]:checked").length;
  $("countInfo").textContent = resources.length
    ? ("共 " + resources.length + " 条，已勾选 " + checked + " 条")
    : "";
  $("btnSendSelected").disabled = checked === 0;
}

function render() {
  const listEl = $("list");
  listEl.textContent = "";
  $("empty").hidden = resources.length > 0;

  resources.forEach(function (res, idx) {
    const item = document.createElement("div");
    item.className = "item";

    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.dataset.index = String(idx);
    // 默认勾选流媒体和完整音视频，TS 分片不默认勾（通常下清单就够了）
    cb.checked = res.ext !== "ts";
    cb.addEventListener("change", updateCount);

    const main = document.createElement("div");
    main.className = "item-main";

    const name = document.createElement("div");
    name.className = "item-name";
    name.textContent = res.fileName || "未命名资源";
    name.title = res.fileName || "";

    const meta = document.createElement("div");
    meta.className = "item-meta";
    const badge = document.createElement("span");
    badge.className = "badge" +
      (res.ext === "m3u8" || res.ext === "mpd" ? " stream" :
       ["mp3", "m4a", "aac", "ogg", "wav", "opus"].includes(res.ext) ? " audio" : "");
    badge.textContent = res.typeLabel || (res.ext || "").toUpperCase();
    meta.appendChild(badge);
    const metaText = [
      res.size ? ("约 " + formatSize(res.size)) : "大小未知",
      res.quality ? ("清晰度线索 " + res.quality) : "",
      res.fromPage ? "页面元素" : "网络嗅探"
    ].filter(Boolean).join(" · ");
    meta.appendChild(document.createTextNode(metaText));

    const urlEl = document.createElement("div");
    urlEl.className = "item-url";
    urlEl.textContent = res.url;
    urlEl.title = res.url;

    main.appendChild(name);
    main.appendChild(meta);
    main.appendChild(urlEl);

    const actions = document.createElement("div");
    actions.className = "item-actions";

    const btnSend = document.createElement("button");
    btnSend.type = "button";
    btnSend.textContent = "发送";
    btnSend.addEventListener("click", function () { sendUrls([res.url], btnSend); });

    const btnCopy = document.createElement("button");
    btnCopy.type = "button";
    btnCopy.textContent = "复制链接";
    btnCopy.addEventListener("click", async function () {
      try {
        await navigator.clipboard.writeText(res.url);
        showStatus("链接已复制到剪贴板。", true);
      } catch (e) {
        showStatus("复制失败，请长按/右键链接手动复制：" + res.url, false);
      }
    });

    actions.appendChild(btnSend);
    actions.appendChild(btnCopy);

    item.appendChild(cb);
    item.appendChild(main);
    item.appendChild(actions);
    listEl.appendChild(item);
  });

  updateCount();
}

async function scanPageElements(tabId) {
  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId: tabId },
      func: function () {
        const found = new Set();
        const exts = ["mp4", "webm", "mkv", "mp3", "m4a", "m3u8", "mpd", "flv", "mov", "m4v", "aac", "ogg", "wav"];
        document.querySelectorAll("video, audio").forEach(function (el) {
          if (el.currentSrc) found.add(el.currentSrc);
          if (el.src) found.add(el.src);
        });
        document.querySelectorAll("source[src]").forEach(function (el) {
          if (el.src) found.add(el.src);
        });
        document.querySelectorAll("a[href]").forEach(function (el) {
          try {
            const u = new URL(el.href);
            const m = u.pathname.match(/\.([a-z0-9]{2,5})$/i);
            if (m && exts.includes(m[1].toLowerCase())) found.add(el.href);
          } catch (e) { /* 忽略坏链接 */ }
        });
        return Array.from(found).filter(function (u) { return /^https?:\/\//i.test(u); });
      }
    });
    return (results && results[0] && results[0].result) || [];
  } catch (e) {
    return []; // 特殊页面注入不了，只靠网络嗅探结果
  }
}

async function loadResources() {
  showStatus("", true);
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  currentTab = tabs && tabs[0] ? tabs[0] : null;
  if (!currentTab) {
    $("pageInfo").textContent = "读不到当前标签页。";
    resources = [];
    render();
    return;
  }
  $("pageInfo").textContent = currentTab.title || currentTab.url || "";
  $("pageInfo").title = currentTab.url || "";

  const key = "tab_" + currentTab.id;
  const data = await chrome.storage.session.get(key);
  const sniffed = Array.isArray(data[key]) ? data[key] : [];

  const byUrl = new Map();
  sniffed.forEach(function (r) { byUrl.set(r.url, r); });
  const pageUrls = await scanPageElements(currentTab.id);
  pageUrls.forEach(function (url) {
    if (!byUrl.has(url)) byUrl.set(url, describeUrl(url));
  });

  resources = sortResources(Array.from(byUrl.values()));
  render();
}

async function sendUrls(urls, btn, video) {
  if (!urls.length) {
    showStatus("先勾选要发送的资源。", false);
    return;
  }
  if (btn) btn.disabled = true;
  showStatus("正在发送到本地下载器…", true);
  try {
    const result = await chrome.runtime.sendMessage({
      type: "xbd-send",
      urls: urls,
      pageTitle: currentTab ? (currentTab.title || "") : "",
      pageUrl: currentTab ? (currentTab.url || "") : "",
      video: !!video
    });
    if (result && result.ok) {
      showStatus("已发送 " + result.count + " 条到小不点下载器，打开下载器即可看到任务。", true);
    } else {
      showStatus((result && result.error) || "发送失败，请确认下载器已启动。", false);
      if (result && /令牌/.test(result.error || "")) $("settingsBox").open = true;
    }
  } catch (e) {
    showStatus("发送失败：扩展后台没有响应，请重新打开弹窗再试。", false);
  } finally {
    if (btn) btn.disabled = false;
    updateCount();
  }
}

/* ---- 设置 ---- */
async function loadSettings() {
  const data = await chrome.storage.local.get(["apiBase", "token"]);
  $("apiBase").value = data.apiBase || DEFAULT_API_BASE;
  $("token").value = data.token || "";
  if (!data.token) {
    $("settingsBox").open = true;
    $("settingsHint").textContent = "第一次用：先把下载器设置页的令牌粘贴进来保存。";
  }
}

async function saveSettings() {
  const apiBase = $("apiBase").value.trim().replace(/\/+$/, "") || DEFAULT_API_BASE;
  const token = $("token").value.trim();
  await chrome.storage.local.set({ apiBase: apiBase, token: token });
  $("apiBase").value = apiBase;
  $("settingsHint").textContent = token
    ? "已保存。现在可以发送资源到下载器了。"
    : "已保存地址，但令牌还是空的，发送前记得填。";
  showStatus(token ? "设置已保存。" : "地址已保存，令牌未填，发送时会提醒。", !!token);
}

/* ---- 事件 ---- */
$("btnRefresh").addEventListener("click", loadResources);
$("btnSelectAll").addEventListener("click", function () {
  document.querySelectorAll(".item input[type=checkbox]").forEach(function (cb) { cb.checked = true; });
  updateCount();
});
$("btnSelectNone").addEventListener("click", function () {
  document.querySelectorAll(".item input[type=checkbox]").forEach(function (cb) { cb.checked = false; });
  updateCount();
});
$("btnClear").addEventListener("click", async function () {
  if (!currentTab) return;
  await chrome.runtime.sendMessage({ type: "xbd-clear-tab", tabId: currentTab.id }).catch(function () {});
  resources = resources.filter(function (r) { return r.fromPage; });
  render();
  showStatus("已清空本页网络嗅探记录（页面元素里的链接仍会列出）。", true);
});
$("btnSendSelected").addEventListener("click", function () {
  const urls = [];
  document.querySelectorAll(".item input[type=checkbox]:checked").forEach(function (cb) {
    const res = resources[Number(cb.dataset.index)];
    if (res) urls.push(res.url);
  });
  sendUrls(urls, $("btnSendSelected"));
});
$("btnSendPageVideo").addEventListener("click", function () {
  if (!currentTab || !/^https?:\/\//i.test(currentTab.url || "")) {
    showStatus("当前页不是普通网页，无法按视频发送。", false); return;
  }
  sendUrls([currentTab.url], $("btnSendPageVideo"), true);
});
$("btnSaveSettings").addEventListener("click", saveSettings);

loadSettings();
loadResources();
