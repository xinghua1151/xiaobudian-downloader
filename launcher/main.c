/*
 * 小不点个人下载器 - Windows 启动器
 *
 * 方案：自有 exe（GUI 子系统，无黑窗口）+ 同目录 python312.dll + 同目录 app.py（明文）
 * 选 app.py 而非 app.pyz：出问题时用户/排查者能直接打开看、改、对照 error.log，
 * 不用先解包；代价是源码明文可见，本工具是个人自用下载器，可接受。
 *
 * 最终打包布局（全部平铺在同一目录）：
 *   小不点个人下载器.exe   <- 本文件编译产物
 *   app.py
 *   python312.dll / python3.dll / python312.zip / python312._pth
 *   *.pyd / libssl-3.dll / libcrypto-3.dll / sqlite3.dll / libffi-8.dll
 *   vcruntime140.dll / vcruntime140_1.dll / LICENSE.txt
 *   data/token.txt         <- app.py 启动后写入，托盘“打开界面”读它拼 URL
 *   error.log              <- 启动失败与 Python 的 stdout/stderr 都追加到这里
 *
 * python312._pth 最终内容（与 python312.dll 同目录，缺一不可）：
 *   python312.zip
 *   .
 *   import site
 * 说明：._pth 存在即进入 isolated 模式，忽略注册表/PYTHONPATH/PYTHONHOME；
 *       “python312.zip”提供标准库；“.”让同目录模块可 import；
 *       “import site”才启用 site（site-packages 等），不写则不导入。
 */
#define WIN32_LEAN_AND_MEAN
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <shellapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define APP_NAME        L"小不点个人下载器"
#define MUTEX_NAME      L"Local\\XiaobudianDownloader.SingleInstance.v1"
#define TRAY_CLASS_NAME L"XiaobudianDownloaderTrayWindow"
#define WM_TRAYICON     (WM_APP + 1)
#define ID_TRAY_OPEN    1001
#define ID_TRAY_EXIT    1002
#define PATH_BUF        4096

typedef int (__cdecl *Py_MainFn)(int argc, wchar_t **argv);

static wchar_t g_exeDir[PATH_BUF];
static HWND    g_trayHwnd = NULL;
static UINT    g_taskbarCreatedMsg = 0;
static HANDLE  g_trayReadyEvent = NULL;

/* ---------- 路径小工具 ---------- */

static int join_path(wchar_t *out, size_t outCount, const wchar_t *dir, const wchar_t *name)
{
    int n = _snwprintf(out, outCount, L"%s\\%s", dir, name);
    if (n < 0 || (size_t)n >= outCount) return 0;
    out[outCount - 1] = L'\0';
    return 1;
}

static int file_exists(const wchar_t *path)
{
    DWORD a = GetFileAttributesW(path);
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

/* ---------- error.log（UTF-8 追加） ---------- */

static void log_line(const wchar_t *msg)
{
    wchar_t path[PATH_BUF];
    if (!join_path(path, PATH_BUF, g_exeDir, L"error.log")) return;

    SYSTEMTIME st;
    GetLocalTime(&st);
    wchar_t line[2048];
    _snwprintf(line, 2048, L"[%04d-%02d-%02d %02d:%02d:%02d] %s\r\n",
               st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond, msg);
    line[2047] = L'\0';

    int need = WideCharToMultiByte(CP_UTF8, 0, line, -1, NULL, 0, NULL, NULL);
    if (need <= 1) return;
    char *utf8 = (char *)malloc((size_t)need);
    if (!utf8) return;
    WideCharToMultiByte(CP_UTF8, 0, line, -1, utf8, need, NULL, NULL);

    HANDLE h = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        WriteFile(h, utf8, (DWORD)strlen(utf8), &written, NULL);
        CloseHandle(h);
    }
    free(utf8);
}

/* 启动失败：写 error.log + 人话弹窗。detail 可为 NULL。 */
static void fatal_box(const wchar_t *human, const wchar_t *detail)
{
    wchar_t buf[2048];
    if (detail && detail[0])
        _snwprintf(buf, 2048, L"%s（%s）", human, detail);
    else
        _snwprintf(buf, 2048, L"%s", human);
    buf[2047] = L'\0';
    log_line(buf);

    wchar_t shown[2560];
    _snwprintf(shown, 2560,
               L"%s\n\n详细原因已写进程序同目录的 error.log。\n"
               L"请确认压缩包已完整解压（不要只把 exe 单独拷出来），再重新打开。",
               buf);
    shown[2559] = L'\0';
    MessageBoxW(NULL, shown, APP_NAME, MB_OK | MB_ICONERROR | MB_SETFOREGROUND);
}

/* ---------- 打开界面：读 data/token.txt 拼 URL ---------- */

static int read_token(char *out, size_t outSize)
{
    out[0] = '\0';
    wchar_t path[PATH_BUF];
    /* 数据目录与程序目录分离：%LOCALAPPDATA%\XiaobudianDownloader\data\token.txt */
    wchar_t localAppData[PATH_BUF];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", localAppData, PATH_BUF);
    if (n == 0 || n >= PATH_BUF) return 0;
    if (!join_path(path, PATH_BUF, localAppData, L"XiaobudianDownloader\\data\\token.txt")) return 0;

    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;

    char raw[512];
    DWORD got = 0;
    BOOL ok = ReadFile(h, raw, sizeof(raw) - 1, &got, NULL);
    CloseHandle(h);
    if (!ok || got == 0) return 0;
    raw[got] = '\0';

    /* 去掉首尾空白/换行/BOM 残留，只留中间一段 */
    char *p = raw;
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
    char *end = p + strlen(p);
    while (end > p && (end[-1] == ' ' || end[-1] == '\t' || end[-1] == '\r' || end[-1] == '\n'))
        *--end = '\0';
    if (!*p) return 0;

    /* 百分号编码非 unreserved 字符，防令牌里有特殊字符把 URL 拼坏 */
    static const char hex[] = "0123456789ABCDEF";
    size_t o = 0;
    for (size_t i = 0; p[i]; i++) {
        unsigned char c = (unsigned char)p[i];
        int safe = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
                   (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.' || c == '~';
        if (safe) {
            if (o + 1 >= outSize) return 0;
            out[o++] = (char)c;
        } else {
            if (o + 3 >= outSize) return 0;
            out[o++] = '%'; out[o++] = hex[c >> 4]; out[o++] = hex[c & 15];
        }
    }
    out[o] = '\0';
    return o > 0;
}

static int read_port(void)
{
    wchar_t localAppData[PATH_BUF], path[PATH_BUF];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", localAppData, PATH_BUF);
    if (n == 0 || n >= PATH_BUF) return 18777;
    if (!join_path(path, PATH_BUF, localAppData, L"XiaobudianDownloader\\data\\port.txt")) return 18777;
    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return 18777;
    char raw[32] = {0};
    DWORD got = 0;
    ReadFile(h, raw, sizeof(raw) - 1, &got, NULL);
    CloseHandle(h);
    int p = atoi(raw);
    return (p > 0 && p < 65536) ? p : 18777;
}

/* 找 Edge/Chrome：注册表 App Paths 优先，其次常见安装路径。
   绝不把界面网址交给默认浏览器（v1.0.0 托盘打开走 ShellExecute，
   用户默认 Chrome 时每次弹 Chrome 窗口/插件弹窗）。 */
static int browser_from_registry(const wchar_t *exe, wchar_t *out, size_t outCount)
{
    wchar_t sub[256];
    _snwprintf(sub, 256, L"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\%s", exe);
    sub[255] = L'\0';
    const HKEY hives[2] = {HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE};
    const DWORD views[2] = {0, KEY_WOW64_32KEY};
    for (int h = 0; h < 2; h++) {
        for (int v = 0; v < 2; v++) {
            DWORD bytes = (DWORD)(outCount * sizeof(wchar_t));
            DWORD type = 0;
            LONG rc = RegGetValueW(hives[h], sub, NULL, RRF_RT_REG_SZ | views[v],
                                   &type, out, &bytes);
            if (rc == ERROR_SUCCESS && out[0]) {
                /* 去掉可能的引号并展开 %变量% */
                wchar_t tmp[PATH_BUF];
                const wchar_t *src = out;
                if (src[0] == L'"') src++;
                wcsncpy(tmp, src, PATH_BUF - 1); tmp[PATH_BUF - 1] = L'\0';
                size_t n = wcslen(tmp);
                if (n && tmp[n - 1] == L'"') tmp[n - 1] = L'\0';
                DWORD en = ExpandEnvironmentStringsW(tmp, out, (DWORD)outCount);
                if (en && en < outCount && file_exists(out)) return 1;
            }
        }
    }
    return 0;
}

static int find_browser(wchar_t *out, size_t outCount)
{
    const wchar_t *exes[2] = {L"msedge.exe", L"chrome.exe"}; /* Edge 优先 */
    const wchar_t *rels[2] = {L"Microsoft\\Edge\\Application\\msedge.exe",
                              L"Google\\Chrome\\Application\\chrome.exe"};
    const wchar_t *envs[3] = {L"ProgramFiles(x86)", L"ProgramFiles", L"LOCALAPPDATA"};
    for (int i = 0; i < 2; i++) {
        if (browser_from_registry(exes[i], out, outCount)) return 1;
        for (int e = 0; e < 3; e++) {
            wchar_t root[PATH_BUF], cand[PATH_BUF];
            DWORD n = GetEnvironmentVariableW(envs[e], root, PATH_BUF);
            if (!n || n >= PATH_BUF) continue;
            if (!join_path(cand, PATH_BUF, root, rels[i])) continue;
            if (file_exists(cand)) {
                wcsncpy(out, cand, outCount - 1); out[outCount - 1] = L'\0';
                return 1;
            }
        }
    }
    return 0;
}

static void open_ui(void)
{
    char token[1024];
    wchar_t url[1400];
    int port = read_port();
    if (read_token(token, sizeof(token))) {
        wchar_t wtoken[1024];
        MultiByteToWideChar(CP_UTF8, 0, token, -1, wtoken, 1024);
        _snwprintf(url, 1400, L"http://127.0.0.1:%d/?t=%s", port, wtoken);
    } else {
        _snwprintf(url, 1400, L"http://127.0.0.1:%d/", port);
    }
    url[1399] = L'\0';

    wchar_t browser[PATH_BUF];
    if (!find_browser(browser, PATH_BUF)) {
        log_line(L"打开界面失败：注册表与常见路径都没找到 Edge/Chrome");
        wchar_t msg[512];
        _snwprintf(msg, 512,
                   L"没找到可用的 Edge 或 Chrome，界面打不开。\n\n"
                   L"下载服务已在后台运行。请安装 Microsoft Edge 或 Google Chrome 后，"
                   L"再从托盘点「打开界面」；也可以手动在浏览器打开：\nhttp://127.0.0.1:%d/", port);
        msg[511] = L'\0';
        MessageBoxW(NULL, msg, APP_NAME, MB_OK | MB_ICONWARNING | MB_SETFOREGROUND);
        return;
    }

    /* 独立 profile（ui-profile-v2，与 app.py 一致）+ 不加载插件/默认应用，
       避免首跑导入与插件弹窗；任务/设置/历史在 data 目录其他文件里，不受影响。 */
    wchar_t localAppData[PATH_BUF], profile[PATH_BUF];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", localAppData, PATH_BUF);
    if (!n || n >= PATH_BUF ||
        !join_path(profile, PATH_BUF, localAppData,
                   L"XiaobudianDownloader\\data\\ui-profile-v2")) {
        wcsncpy(profile, L"ui-profile-v2", PATH_BUF - 1);
        profile[PATH_BUF - 1] = L'\0';
    }

    static wchar_t cmd[8192];
    _snwprintf(cmd, 8192,
               L"\"%s\" --app=\"%s\" --user-data-dir=\"%s\" "
               L"--no-first-run --no-default-browser-check --disable-extensions "
               L"--disable-default-apps "
               L"--disable-component-extensions-with-background-pages "
               L"--window-size=1360,860",
               browser, url, profile);
    cmd[8191] = L'\0';

    STARTUPINFOW si; PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si)); si.cb = sizeof(si);
    ZeroMemory(&pi, sizeof(pi));
    if (!CreateProcessW(browser, cmd, NULL, NULL, FALSE, 0, NULL, NULL, &si, &pi)) {
        wchar_t detail[PATH_BUF + 128];
        _snwprintf(detail, PATH_BUF + 128, L"用 %s 打开界面失败，错误码 %lu",
                   browser, GetLastError());
        log_line(detail);
        MessageBoxW(NULL,
                    L"界面没能打开，原因已写进程序同目录 error.log。\n\n"
                    L"请确认 Edge 或 Chrome 能正常打开，再从托盘点「打开界面」。",
                    APP_NAME, MB_OK | MB_ICONWARNING | MB_SETFOREGROUND);
        return;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
}

/* ---------- 托盘图标（独立线程跑消息循环，主线程跑 Python） ---------- */

static void tray_add(HWND hwnd)
{
    NOTIFYICONDATAW nid;
    ZeroMemory(&nid, sizeof(nid));
    nid.cbSize = sizeof(nid);
    nid.hWnd = hwnd;
    nid.uID = 1;
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
    nid.uCallbackMessage = WM_TRAYICON;
    nid.hIcon = LoadIconW(GetModuleHandleW(NULL), MAKEINTRESOURCEW(1));
    if (!nid.hIcon) nid.hIcon = LoadIconW(NULL, IDI_APPLICATION);
    wcsncpy(nid.szTip, L"小不点个人下载器（右键打开界面/退出）",
            sizeof(nid.szTip) / sizeof(wchar_t) - 1);
    if (!Shell_NotifyIconW(NIM_ADD, &nid))
        log_line(L"托盘图标添加失败（不影响下载服务本身，可从浏览器打开界面）");
}

static void tray_remove(HWND hwnd)
{
    NOTIFYICONDATAW nid;
    ZeroMemory(&nid, sizeof(nid));
    nid.cbSize = sizeof(nid);
    nid.hWnd = hwnd;
    nid.uID = 1;
    Shell_NotifyIconW(NIM_DELETE, &nid);
}

static void tray_menu(HWND hwnd)
{
    HMENU menu = CreatePopupMenu();
    if (!menu) return;
    AppendMenuW(menu, MF_STRING, ID_TRAY_OPEN, L"打开界面");
    AppendMenuW(menu, MF_SEPARATOR, 0, NULL);
    AppendMenuW(menu, MF_STRING, ID_TRAY_EXIT, L"退出");

    POINT pt;
    GetCursorPos(&pt);
    SetForegroundWindow(hwnd); /* 经典做法：保证菜单点外面能消失 */
    UINT cmd = TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD,
                              pt.x, pt.y, 0, hwnd, NULL);
    PostMessageW(hwnd, WM_NULL, 0, 0);
    DestroyMenu(menu);

    if (cmd == ID_TRAY_OPEN) {
        open_ui();
    } else if (cmd == ID_TRAY_EXIT) {
        /*
         * Python 服务跑在主线程的 Py_Main 里，没有现成的优雅停机通道，
         * 这里只能整进程退出。正在下载的文件可能中断——最终集成时建议
         * app.py 提供带令牌的停机接口，启动器先调接口、等几秒再强退。
         */
        log_line(L"用户从托盘菜单退出");
        tray_remove(hwnd);
        ExitProcess(0);
    }
}

static LRESULT CALLBACK tray_wndproc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp)
{
    if (g_taskbarCreatedMsg && msg == g_taskbarCreatedMsg) {
        tray_add(hwnd); /* 资源管理器重启后把图标加回来 */
        return 0;
    }
    switch (msg) {
    case WM_TRAYICON:
        if (lp == WM_RBUTTONUP || lp == WM_CONTEXTMENU)
            tray_menu(hwnd);
        else if (lp == WM_LBUTTONDBLCLK)
            open_ui();
        return 0;
    case WM_CLOSE:
        DestroyWindow(hwnd);
        return 0;
    case WM_DESTROY:
        tray_remove(hwnd);
        PostQuitMessage(0);
        return 0;
    default:
        return DefWindowProcW(hwnd, msg, wp, lp);
    }
}

static DWORD WINAPI tray_thread(LPVOID unused)
{
    (void)unused;
    g_taskbarCreatedMsg = RegisterWindowMessageW(L"TaskbarCreated");

    WNDCLASSW wc;
    ZeroMemory(&wc, sizeof(wc));
    wc.lpfnWndProc = tray_wndproc;
    wc.hInstance = GetModuleHandleW(NULL);
    wc.lpszClassName = TRAY_CLASS_NAME;
    wc.hIcon = LoadIconW(GetModuleHandleW(NULL), MAKEINTRESOURCEW(1));
    RegisterClassW(&wc);

    /* 隐藏的顶层窗口（不用 HWND_MESSAGE，否则收不到 TaskbarCreated 广播） */
    HWND hwnd = CreateWindowExW(0, TRAY_CLASS_NAME, APP_NAME, WS_OVERLAPPED,
                                0, 0, 0, 0, NULL, NULL, wc.hInstance, NULL);
    g_trayHwnd = hwnd;
    if (hwnd) tray_add(hwnd);
    else log_line(L"托盘窗口创建失败（不影响下载服务本身）");
    if (g_trayReadyEvent) SetEvent(g_trayReadyEvent);

    MSG m;
    while (GetMessageW(&m, NULL, 0, 0) > 0) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    return 0;
}

/* ---------- 主入口 ---------- */

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE hPrev, LPWSTR cmdLine, int showCmd)
{
    (void)hInst; (void)hPrev; (void)cmdLine; (void)showCmd;

    /* 1. 定位 exe 同目录（不依赖当前工作目录，双击/快捷方式都稳） */
    wchar_t exePath[PATH_BUF];
    DWORD len = GetModuleFileNameW(NULL, exePath, PATH_BUF);
    if (len == 0 || len >= PATH_BUF) {
        MessageBoxW(NULL, L"启动失败：找不到程序所在位置，请把程序放到普通文件夹里再打开。",
                    APP_NAME, MB_OK | MB_ICONERROR);
        return 1;
    }
    wcsncpy(g_exeDir, exePath, PATH_BUF - 1);
    wchar_t *slash = wcsrchr(g_exeDir, L'\\');
    if (slash) *slash = L'\0';
    SetCurrentDirectoryW(g_exeDir);
    SetDllDirectoryW(g_exeDir);

    /* 2. 单实例：已经在跑就直接打开界面，不再起第二个服务 */
    HANDLE mutex = CreateMutexW(NULL, TRUE, MUTEX_NAME);
    if (mutex && GetLastError() == ERROR_ALREADY_EXISTS) {
        open_ui();
        CloseHandle(mutex);
        return 0;
    }

    /* 3. 检查关键文件齐不齐，缺了说人话 */
    wchar_t dllPath[PATH_BUF], appPath[PATH_BUF];
    join_path(dllPath, PATH_BUF, g_exeDir, L"python312.dll");
    join_path(appPath, PATH_BUF, g_exeDir, L"app.py");
    if (!file_exists(dllPath)) {
        fatal_box(L"启动失败：同目录缺少 python312.dll，程序文件不完整。", NULL);
        return 1;
    }
    if (!file_exists(appPath)) {
        fatal_box(L"启动失败：同目录缺少 app.py，程序文件不完整。", NULL);
        return 1;
    }

    /* 4. 加载 Python 运行时 */
    HMODULE py = LoadLibraryW(dllPath);
    if (!py) {
        wchar_t detail[256];
        _snwprintf(detail, 256, L"LoadLibraryW 错误码 %lu", GetLastError());
        fatal_box(L"启动失败：python312.dll 加载不了，可能是文件损坏或被杀毒软件拦截。",
                  detail);
        return 1;
    }
    Py_MainFn pyMain = NULL;
    FARPROC proc = GetProcAddress(py, "Py_Main");
    if (proc) memcpy(&pyMain, &proc, sizeof(pyMain));
    if (!pyMain) {
        fatal_box(L"启动失败：python312.dll 里找不到 Py_Main，运行时版本不对。", NULL);
        return 1;
    }

    /* 5. 环境：隔离掉系统 Python 的干扰，统一 UTF-8，不写 __pycache__ */
    /* ._pth 在时走隔离模式用它自己的路径；不在时靠下面两个变量兜底找到标准库 */
    SetEnvironmentVariableW(L"PYTHONHOME", g_exeDir);
    wchar_t pyPath[PATH_BUF * 2];
    _snwprintf(pyPath, PATH_BUF * 2, L"%s;%s\\python312.zip", g_exeDir, g_exeDir);
    SetEnvironmentVariableW(L"PYTHONPATH", pyPath);
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"PYTHONIOENCODING", L"utf-8");
    SetEnvironmentVariableW(L"PYTHONDONTWRITEBYTECODE", L"1");
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");

    /* 6. GUI 子系统没有控制台：把 Python 的输出重定向到 error.log，
          否则 print/traceback 无处可去，排查时什么都看不到。 */
    wchar_t logPath[PATH_BUF];
    join_path(logPath, PATH_BUF, g_exeDir, L"error.log");
    if (_wfreopen(logPath, L"a", stdout)) setvbuf(stdout, NULL, _IONBF, 0);
    if (_wfreopen(logPath, L"a", stderr)) setvbuf(stderr, NULL, _IONBF, 0);
    _wfreopen(L"NUL", L"r", stdin);
    log_line(L"启动器已启动，准备运行 app.py");

    /* 7. 托盘线程（失败不拦服务） */
    g_trayReadyEvent = CreateEventW(NULL, TRUE, FALSE, NULL);
    HANDLE tray = CreateThread(NULL, 0, tray_thread, NULL, 0, NULL);
    if (tray && g_trayReadyEvent)
        WaitForSingleObject(g_trayReadyEvent, 3000);

    /* 8. 组装宽字符参数：argv[0]=exe，argv[1]=app.py，其后透传用户参数 */
    int origArgc = 0;
    LPWSTR *origArgv = CommandLineToArgvW(GetCommandLineW(), &origArgc);
    int argc = 2 + (origArgc > 1 ? origArgc - 1 : 0);
    wchar_t **argv = (wchar_t **)calloc((size_t)argc + 1, sizeof(wchar_t *));
    if (!argv) {
        fatal_box(L"启动失败：内存不足。", NULL);
        return 1;
    }
    argv[0] = exePath;
    argv[1] = appPath;
    for (int i = 1; i < origArgc; i++) argv[1 + i] = origArgv[i];

    int rc = pyMain(argc, argv);

    /* 9. Python 退出：收托盘；非 0 退出码弹窗提示看 error.log */
    if (g_trayHwnd) PostMessageW(g_trayHwnd, WM_CLOSE, 0, 0);
    if (tray) {
        WaitForSingleObject(tray, 2000);
        CloseHandle(tray);
    }
    if (rc != 0) {
        wchar_t detail[128];
        _snwprintf(detail, 128, L"app.py 退出码 %d", rc);
        fatal_box(L"下载器已停止运行（app.py 异常退出）。", detail);
    } else {
        log_line(L"app.py 正常退出");
    }

    free(argv);
    if (origArgv) LocalFree(origArgv);
    if (mutex) CloseHandle(mutex);
    return rc;
}
