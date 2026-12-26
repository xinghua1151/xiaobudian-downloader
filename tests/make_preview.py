#!/usr/bin/env python3
"""界面预览图：沙箱无头浏览器下载超时，按 ui.html 真实三栏布局用 PIL 渲染（非真机截图）。"""
from PIL import Image, ImageDraw, ImageFont
import os
W, H = 1360, 860
img = Image.new("RGB", (W, H), (238, 242, 247))
d = ImageDraw.Draw(img)
def font(sz, bold=False):
    p = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
    return ImageFont.truetype(p, sz)
ACC = (22, 119, 210); LINE = (201, 214, 228); BAR = (247, 250, 253)
# 菜单栏
d.rectangle([0, 0, W, 34], fill=BAR); d.line([0, 34, W, 34], fill=LINE)
d.rounded_rectangle([10, 6, 32, 28], 5, fill=ACC)
d.polygon([(21, 12), (16, 18), (19, 18), (19, 14), (23, 14), (23, 18), (26, 18)], fill=(255, 255, 255))
d.text((40, 8), "小不点下载器", font=font(15, True), fill=ACC)
x = 170
for m in ["文件", "任务", "查看", "工具", "帮助"]:
    d.text((x, 9), m, font=font(13), fill=(28, 43, 58)); x += 56
# 工具栏
d.rectangle([0, 35, W, 92], fill=(248, 251, 254)); d.line([0, 92, W, 92], fill=LINE)
tools = ["新建", "批量添加", "开始", "暂停", "删除", "视频嗅探", "设置"]
x = 16
for t in tools:
    d.rounded_rectangle([x + 8, 42, x + 32, 66], 6, outline=ACC, width=2)
    d.polygon([(x + 20, 48), (x + 14, 56), (x + 18, 56), (x + 18, 52), (x + 22, 52), (x + 22, 56), (x + 26, 56)], fill=ACC)
    tw = d.textlength(t, font=font(12))
    d.text((x + 20 - tw / 2, 70), t, font=font(12), fill=(28, 43, 58)); x += 76
d.rounded_rectangle([W - 260, 48, W - 20, 78], 14, outline=LINE, fill=(255, 255, 255))
d.text((W - 246, 55), "搜索任务/历史…", font=font(12), fill=(130, 145, 160))
# 左栏
d.rectangle([0, 93, 210, 678], fill=BAR); d.line([210, 93, 210, 678], fill=LINE)
cats = [("正在下载", 3, True, 0), ("已下载", 12, False, 0), ("视频", 5, False, 1), ("音频", 2, False, 1),
        ("图片", 1, False, 1), ("文档", 2, False, 1), ("压缩包", 1, False, 1), ("软件", 1, False, 1),
        ("种子", 0, False, 1), ("其他", 0, False, 1), ("已删除", 1, False, 0)]
y = 106
for name, cnt, on, sub in cats:
    if on:
        d.rounded_rectangle([6, y - 3, 204, y + 24], 5, fill=ACC)
    d.text((16 + sub * 22, y), name, font=font(13), fill=(255, 255, 255) if on else (28, 43, 58))
    d.text((182, y), str(cnt), font=font(12), fill=(255, 255, 255) if on else (120, 135, 150))
    y += 34
d.text((14, y + 16), "拖链接或 .torrent 文件\n到窗口即可添加。", font=font(11), fill=(107, 127, 147))
# 右表
d.rectangle([211, 93, W, 678], fill=(255, 255, 255))
cols = [("状态", 92), ("文件名", 300), ("大小", 96), ("已完成", 96), ("百分比", 132), ("速度", 104),
        ("剩余", 76), ("线程", 60), ("保存路径", 240)]
x = 226
d.rectangle([211, 93, W, 128], fill=BAR); d.line([211, 128, W, 128], fill=LINE)
for name, w in cols:
    d.text((x, 102), name, font=font(12, True), fill=(28, 43, 58)); x += w
rows = [
    ("下载中", (217, 242, 226), "测试电影 (2024).mp4", "1.4 GB", "812 MB", 58, "18.6 MB/s", "32秒", "8", "下载\\小不点下载\\视频"),
    ("下载中", (217, 242, 226), "ubuntu-24.04.iso", "5.7 GB", "1.1 GB", 19, "9.2 MB/s", "8分", "8", "下载\\小不点下载\\压缩包"),
    ("已暂停", (255, 240, 207), "课程回放.ts", "860 MB", "430 MB", 50, "—", "—", "6分片", "下载\\小不点下载\\视频"),
]
y = 140
for st, bg, name, size, done, pct, speed, eta, th, path in rows:
    d.rounded_rectangle([226, y, 226 + 58, y + 22], 9, fill=bg)
    d.text((234, y + 3), st, font=font(11), fill=(36, 68, 85))
    vals = [name, size, done, None, speed, eta, th, path]
    x = 226 + 92
    for v, (cn, w) in zip(vals, cols[1:]):
        if v is None:
            d.rounded_rectangle([x, y + 4, x + 108, y + 18], 6, fill=(219, 230, 242))
            d.rounded_rectangle([x, y + 4, x + 108 * pct / 100, y + 18], 6, fill=ACC)
            d.text((x + 42, y + 4), f"{pct}%", font=font(10), fill=(17, 34, 51))
        else:
            d.text((x, y + 3), v, font=font(12), fill=(28, 43, 58))
        x += w
    y += 42
    d.line([211, y - 8, W, y - 8], fill=LINE)
# 底部面板
d.rectangle([0, 678, W, 828], fill=BAR); d.line([0, 678, W, 678], fill=LINE)
d.text((14, 686), "图表 / 日志", font=font(13, True), fill=(28, 43, 58))
d.text((110, 688), "测试电影 (2024).mp4", font=font(12), fill=(107, 127, 147))
d.text((W - 260, 688), "灰=未下 黄=正在下 绿=已下", font=font(11), fill=(107, 127, 147))
d.line([0, 714, W, 714], fill=LINE)
d.text((14, 722), "分块图", font=font(12, True), fill=(28, 43, 58))
for i in range(8):
    cx = 14 + i * 22
    col = (34, 181, 115) if i < 5 else (255, 176, 32) if i < 7 else (195, 210, 226)
    d.rounded_rectangle([cx, 748, cx + 16, 764], 3, fill=col)
d.text((14, 774), "共 8 块，已完成 5 块", font=font(11), fill=(107, 127, 147))
d.line([520, 714, 520, 828], fill=LINE)
d.text((536, 722), "速度曲线", font=font(12, True), fill=(28, 43, 58))
pts = [(536 + i * 14, 800 - v) for i, v in enumerate([8, 22, 18, 34, 30, 42, 38, 48, 44, 52, 46, 50, 55, 48, 52, 56, 50, 54])]
d.line(pts, fill=ACC, width=2)
d.text((536, 806), "当前 18.6 MB/s", font=font(11), fill=(107, 127, 147))
d.line([880, 714, 880, 828], fill=LINE)
d.text((896, 722), "连接日志", font=font(12, True), fill=(28, 43, 58))
logs = ["11:42:01 新建任务（直链）", "11:42:02 已连接，大小 1.4 GB，支持断点续传", "11:42:03 8 线程分段下载中…"]
for i, l in enumerate(logs):
    d.text((896, 748 + i * 24), l, font=font(11), fill=(60, 80, 100))
# 状态栏
d.rectangle([0, 828, W, H], fill=ACC)
d.text((14, 836), "总速度 27.8 MB/s    下载中 2 · 排队 1    磁盘剩余 128.4 GB", font=font(12), fill=(255, 255, 255))
d.text((W - 240, 836), "设置已保存 11:40:12", font=font(12), fill=(255, 255, 255))
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "shots", "ui-main.png")
os.makedirs(os.path.dirname(out), exist_ok=True)
img.save(out)
print(out)
