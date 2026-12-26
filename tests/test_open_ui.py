#!/usr/bin/env python3
"""v1.0.1 启动弹窗修复回归：浏览器查找/参数构造/无默认浏览器回退。"""
import importlib.util, os, sys, tempfile
os.environ["XBD_DATA"] = tempfile.mkdtemp(prefix="xbd-ui-")
os.environ.pop("XBD_NO_BROWSER", None)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("xbd_app", os.path.join(ROOT, "src", "app.py"))
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)
fails = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not ok: fails.append(name)

env = {"ProgramFiles(x86)": r"C:\Program Files (x86)", "ProgramFiles": r"C:\Program Files",
       "LOCALAPPDATA": r"C:\Users\u\AppData\Local"}
cands = app.browser_candidates(env=env, registry_paths={"chrome.exe": r"D:\Chrome\chrome.exe"})
check("Edge候选排在Chrome前", cands[0].endswith("msedge.exe") and all("chrome" not in c for c in cands[:3]), str(cands))
check("含LOCALAPPDATA路径", any(c.startswith(env["LOCALAPPDATA"]) for c in cands))
check("注册表Chrome路径在候选内", r"D:\Chrome\chrome.exe" in cands)
check("候选去重", len(cands) == len(set(cands)))

cmd = app.build_ui_command(r"C:\Edge\msedge.exe", "http://127.0.0.1:18777/?t=x", r"C:\data\ui-profile-v2")
for flag in ("--app=http://127.0.0.1:18777/?t=x", r"--user-data-dir=C:\data\ui-profile-v2",
             "--no-first-run", "--disable-extensions", "--disable-default-apps"):
    check(f"参数含 {flag.split('=')[0]}", flag in cmd, str(cmd))

# mock Windows：只有 LOCALAPPDATA 下的 Chrome 存在 -> 应以 --app 打开它，绝不走默认浏览器
app.IS_WIN = True
os.environ.update(env)
chrome = os.path.join(env["LOCALAPPDATA"], "Google", "Chrome", "Application", "chrome.exe")
real_exists, real_popen, real_reg = os.path.exists, app.subprocess.Popen, app.registry_browser_paths
opened = []
os.path.exists = lambda p: p == chrome or real_exists(p) and "ui-profile" in str(p)
app.registry_browser_paths = lambda: {}
app.subprocess.Popen = lambda c, *a, **k: opened.append(c)
try:
    ok = app.open_ui(18777)
finally:
    os.path.exists, app.subprocess.Popen, app.registry_browser_paths = real_exists, real_popen, real_reg
check("只有Chrome时用--app独立窗口打开", ok and opened and opened[0][0] == chrome
      and any(x.startswith("--app=") for x in opened[0])
      and "--disable-extensions" in opened[0]
      and any("ui-profile-v2" in x for x in opened[0]), str(opened))

# mock：一个浏览器都没有 -> 返回 False + 写 error.log，不抛异常、不打开任何东西
opened.clear(); errors = []
os.path.exists = lambda p: False
app.registry_browser_paths = lambda: {}
app.subprocess.Popen = lambda c, *a, **k: opened.append(c)
real_err = app._ui_error
app._ui_error = lambda m: errors.append(m)
try:
    ok = app.open_ui(18777)
finally:
    os.path.exists, app.subprocess.Popen, app.registry_browser_paths, app._ui_error = \
        real_exists, real_popen, real_reg, real_err
check("无浏览器时人话报错不静默打开", ok is False and not opened and errors and "Edge" in errors[0], str(errors))

src = open(os.path.join(ROOT, "src", "app.py"), encoding="utf-8").read()
check("app.py无startfile(url)回退", "startfile(url)" not in src)
check("版本1.4.0", app.VERSION == "1.4.0")
launcher = open(os.path.join(ROOT, "launcher", "main.c"), encoding="utf-8").read()
check("启动器无ShellExecute开网址", 'ShellExecuteW(NULL, L"open", url' not in launcher)
for needle in ("App Paths", "--disable-extensions", "ui-profile-v2", "CreateProcessW"):
    check(f"启动器含 {needle}", needle in launcher)
print(f"\n{len(fails)} failures")
sys.exit(1 if fails else 0)
