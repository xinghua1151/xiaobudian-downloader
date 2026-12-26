#!/usr/bin/env python3
"""安装器指定文件夹：路径逻辑/记住目录/卸载清单静态与单元检查（沙箱无 Windows）。"""
import os, re, sys, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZIP = os.path.expanduser("~/workspace/your_files/xiaobudian-downloader-windows.zip")
results = []
def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""), flush=True)

src = open(os.path.join(ROOT, "installer/installer.c"), encoding="utf-8").read()
build = open(os.path.join(ROOT, "build.sh"), encoding="utf-8").read()

check("版本1.4.0", 'APP_VERSION L"1.4.0"' in src)
check("有浏览按钮+文件夹对话框", "浏览…" in src and "SHBrowseForFolderW" in src and "BIF_RETURNONLYFSDIRS" in src)
check("有安装位置输入框", "g_editDir" in src and "安装位置：" in src)
check("默认当前用户目录免管理员", r"%s\\Programs\\XiaobudianDownloader" in src)
check("记住上次目录(注册表读写)", "read_saved_install_dir" in src and "save_install_dir" in src
      and r"Software\\XiaobudianDownloader" in src and "InstallLocation" in src)
check("显示所需与剩余空间", "所需空间约" in src and "目标盘剩余" in src and "GetDiskFreeSpaceExW" in src)
check("空间不足人话提示", "目标盘空间不足" in src)
check("不可写人话提示+管理员建议", "写不进去" in src and "以管理员身份运行" in src)
check("Program Files先提醒", "Program Files" in src and "MB_DEFBUTTON2" in src)
check("数据目录重叠拦截", "path_within_i(dataDir, g_installDir)" in src)
check("盘根自动加子文件夹", "XiaobudianDownloader" in src and "盘根" in src)
check("快捷方式指向实际目录", src.count("make_shortcut(lnk, mainExe, g_installDir") >= 1
      and "make_shortcut(lnk, uninstallExe, g_installDir" in src)
check("卸载只删已知清单", "KNOWN_FILES" in src and "只删已知程序文件清单" in src)
check("卸载无整目录删除", "delete_tree" not in src and "rmdir /s" not in src and 'rmdir \\"%s\\"' in src)
check("构建生成清单+载荷大小", "installer_files.h" in build and "PAYLOAD_EXTRACTED_BYTES" in build)
# 静默安装（CI smoke 真机失败修复）：参数、绝对路径解压、兜底、日志、退出码
check("静默参数/S /D= /uninstall", 'L"/S"' in src and 'L"/D="' in src and 'L"/uninstall"' in src)
check("tar用System32绝对路径防GNU tar抢先",
      "GetSystemDirectoryW" in src and r"%s\\tar.exe" in src and 'L"tar.exe -xf' not in src)
check("解压兜底Expand-Archive绝对路径",
      "Expand-Archive" in src and r"WindowsPowerShell\\v1.0\\powershell.exe" in src)
check("解压后验关键文件含中文主程序", "payload_present" in src and r"\\小不点下载器.exe" in src)
check("静默日志落TEMP", "xiaobudian-installer.log" in src and "log_line" in src)
check("静默退出码区分校验/解压", "return 2;" in src and "? 0 : 3;" in src)
check("子进程标准句柄可继承(CI exit3根因)", "bInheritHandle = TRUE" in src and 'L"NUL"' in src
      and "GetStdHandle(STD_INPUT_HANDLE)" not in src)
check("日志UTF-8带BOM", "0xEF, 0xBB, 0xBF" in src and "WideCharToMultiByte(CP_UTF8" in src and '_wfopen(g_logPath' not in src)
check("子进程输出转码进日志", "log_child_output" in src and "CP_ACP" in src)
check("解压兜底.NET ZipFile显式UTF8", "ExtractToDirectory" in src and "[Text.Encoding]::UTF8" in src)
check("中文主程序名弄坏可修复", "repair_main_exe_name" in src)

hdr_path = os.path.join(ROOT, "build/installer_files.h")
check("清单头文件已生成", os.path.exists(hdr_path))
if os.path.exists(hdr_path):
    hdr = open(hdr_path, encoding="utf-8").read()
    entries = re.findall(r'L"((?:[^"\\]|\\.)*)"', hdr)
    check("清单含主程序与扩展", any("app.py" == e for e in entries)
          and any(e.startswith("extension") for e in entries), f"{len(entries)}项")
    check("清单不含data/下载文件", not any(e.lower().startswith("data") or "emby" in e.lower() for e in entries))

# 路径拼接单元模拟（与 C normalize_dir 同规则）
def normalize(p):
    p = p.strip().strip('"').replace("/", "\\")
    while len(p) > 3 and p.endswith("\\"):
        p = p[:-1]
    if len(p) == 3 and p[1] == ":" and p[2] == "\\":
        p += "XiaobudianDownloader"
    return p
check("自定义路径拼接", normalize(r"D:\小不点下载器\\") == r"D:\小不点下载器")
check("盘根拼接", normalize("D:\\") == r"D:\XiaobudianDownloader")
check("斜杠统一", normalize("D:/Tools/下载器") == r"D:\Tools\下载器")

with zipfile.ZipFile(ZIP) as z:
    names = z.namelist()
    check("zip完整", z.testzip() is None)
    check("zip含安装版+绿色版+说明", "小不点下载器-安装版.exe" in names
          and "小不点下载器-绿色版/小不点下载器.exe" in names and "使用说明.txt" in names)
    inst = z.read("小不点下载器-安装版.exe")
    check("安装器PE且含浏览/版本字符串",
          inst[:2] == b"MZ" and "浏览".encode("utf-16-le") in inst and "1.4.0".encode("utf-16-le") in inst)
    ui = z.read("小不点下载器-绿色版/ui.html").decode("utf-8")
    check("界面无Emby入口且版本1.4.0", "Emby" not in ui and "1.4.0" in ui)
    note = z.read("使用说明.txt").decode("utf-8")
    check("说明写清可选目录与保数据", "浏览" in note and "覆盖升级默认装回" in note and "data" in note)

print(f"\n{sum(results)}/{len(results)} 通过")
sys.exit(0 if all(results) else 1)
