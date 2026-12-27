# 小不点下载器

网际快车风格三栏界面的 Windows 个人下载器，全中文、无广告。界面与后端为原创重写，只借鉴经典三栏布局与配色，不含网际快车代码与素材。

当前版本：**v1.4.0**（MotrixNext Aria2 Next 3.1.5 内核 + yt-dlp 视频下载）

## 功能

- 直链下载：多线程分段、断点续传、队列、限速、重试、重名策略、分类归档、哈希校验
- 磁力 / BT 种子 / ED2K：DHT、公共 tracker 注入（私有种子不注入）、选文件下载、做种、节点/做种数显示、BT 连接自检、立即暂停
- 视频页面下载：YouTube、B站等链接自动识别，解析标题/时长/清晰度，选 MP4 清晰度或仅 MP3，可选字幕嵌入，合集选集；首次使用自动下载 yt-dlp + ffmpeg 官方固定版本组件（约 140 MB，SHA-256 校验后运行，不进安装包）
- 网页视频嗅探：Chrome/Edge MV3 扩展，监听媒体请求、勾选发送到下载器，也可发送当前页为视频任务
- m3u8 分片合并为 `.ts`（加密流拒绝）；mpd 为有限支持
- 经典三栏界面：菜单与工具栏、左分类树、右任务表格、底部速度曲线/分块图/日志、状态栏，深浅主题
- 本地接口只绑 `127.0.0.1` 并带随机令牌；日志脱敏
- 不绕付费墙、会员限速、DRM 或登录权限，不导 Cookie 登录态

## 安装

到本仓库 **Releases** 下载 `xiaobudian-downloader-windows.zip`，解压后双击「小不点下载器-安装版.exe」：

- 安装位置可自选（浏览按钮），默认装到用户目录免管理员，并记住上次目录
- 覆盖升级：直接双击新版安装版覆盖安装，任务、设置、历史保留（数据在 `%LOCALAPPDATA%\XiaobudianDownloader\data`，与程序分离）
- 卸载只删程序文件，不动已下载文件与数据
- 也可以用 zip 里的绿色版，解压即用
- 首次运行 Windows 防火墙弹窗请允许 `aria2c`，否则 BT/ED2K 连不上节点

## BT 连不上节点？

先看设置里的「BT 连接自检」。若自检正常但节点一直为 0，常见原因是本机代理软件的 TUN/虚拟网卡模式接管了 DNS 与 UDP，把 BT 的 tracker、DHT 和直连节点拦掉了：下载 BT 时关掉这类 TUN 模式或让下载器走直连，再重启下载器等两三分钟看节点数。

## 已知未实现

- m3u8 转 mp4、DASH 音视频分离合并、边下边播、直播录制
- 定时下载、FTP/SFTP、局域网推送、网盘分享页解析（网盘直链可用）
- 悬浮窗、全局快捷键、列拖宽、代理设置、杀毒联动

## 构建

需要 llvm-mingw（`x86_64-w64-mingw32-gcc` 在 PATH，或设 `LLVM_MINGW_BIN`）与第三方二进制，见 [`vendor/README.md`](vendor/README.md)。放好后运行：

```bash
bash build.sh   # 产物 dist/xiaobudian-downloader-windows.zip（安装版+绿色版）
```

架构：原生 Win32 启动器（单实例、托盘、无黑窗口）+ Python 后端 `src/app.py` + 三栏界面 `src/ui.html` + Aria2 Next 引擎（RPC）+ 原生安装器 `installer/installer.c`。

测试在 `tests/`，例如 `python3 tests/test_pause.py`（暂停专项）、`tests/test_bt.py`（BT/tracker）、`tests/test_all.py`（真下载/续传）。

## 许可与来源

- 本仓库源码：GPL-3.0，见 [`LICENSE`](LICENSE)
- 下载内核 Aria2 Next 3.1.5：GPLv2-or-later，来自 MotrixNext/Rayburst 项目，来源与校验见 [`licenses/ENGINE-SOURCE.txt`](licenses/ENGINE-SOURCE.txt)，许可全文见 [`licenses/COPYING-aria2-next.txt`](licenses/COPYING-aria2-next.txt)
- MotrixNext/Rayburst：MIT，Copyright (c) 2025-present AnInsomniacy，见 [`licenses/LICENSE-MotrixNext.txt`](licenses/LICENSE-MotrixNext.txt)
- Python 运行时为官方 embeddable 包，随安装包分发并附其许可

请只下载你有权获取的内容；做种会占用上行带宽并向其他节点暴露你的 IP。
- yt-dlp 2026.12.12（Unlicense）与 ffmpeg 9.1 essentials 构建（GPLv3，gyan.dev）为首次使用视频功能时下载的外部组件，来源与 SHA-256 见使用说明。

## 支持作者

本工具免费开源、无广告、不锁功能。如果帮到了你，欢迎在爱发电请作者喝杯奶茶，支持持续更新：

👉 [爱发电打赏](https://afdian.com/a/xinghua1151)

打赏完全自愿，不打赏一样全功能使用。
