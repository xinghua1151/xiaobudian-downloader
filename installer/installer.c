/* 小不点下载器 安装程序（原创，免管理员）
 * 默认安装到 %LOCALAPPDATA%\Programs\XiaobudianDownloader，可在安装窗口
 * 点「浏览…」改到任意文件夹；记住上次安装目录，覆盖升级默认装回原处。
 * 数据在 %LOCALAPPDATA%\XiaobudianDownloader\data，与程序分离，覆盖升级/卸载默认保留。
 * 用法：双击图形安装；/S 静默安装；/D=路径 指定目录；/uninstall 卸载。
 * 静默安装退出码：0 成功，2 校验失败（路径/空间/权限），3 解压失败；
 * 过程日志写 %TEMP%\xiaobudian-installer.log。
 * 载荷 payload.zip 以资源形式嵌入，用 System32 自带 tar.exe（bsdtar）解压，
 * 必须用绝对路径：裸 tar.exe 会被 PATH 里 Git/MSYS 的 GNU tar 抢先（解不了 zip）。
 * 卸载只删已知程序文件清单（installer_files.h，构建时由载荷生成），不整目录删除。
 */
#define WIN32_LEAN_AND_MEAN
#ifndef UNICODE
#define UNICODE
#endif
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>
#include <objbase.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define APP_NAME L"小不点下载器"
#define APP_VERSION L"1.4.0"
#define IDR_PAYLOAD 101
#ifndef PAYLOAD_EXTRACTED_BYTES
#define PAYLOAD_EXTRACTED_BYTES (40ULL * 1024 * 1024)
#endif
#if defined(__has_include)
#  if __has_include("installer_files.h")
#    include "installer_files.h"
#  endif
#endif
#ifndef XBD_KNOWN_FILES_DEFINED
static const wchar_t *KNOWN_FILES[] = {
    L"小不点下载器.exe", L"app.py", L"ui.html", L"aria2c.exe",
    L"extension\\manifest.json", L"extension\\background.js",
    L"extension\\popup.html", L"extension\\popup.js", L"extension\\popup.css",
    L"extension\\README.md", L"使用说明.txt"
};
#define KNOWN_FILES_COUNT (sizeof(KNOWN_FILES) / sizeof(KNOWN_FILES[0]))
#endif

static wchar_t g_installDir[MAX_PATH * 2];
static wchar_t g_prevDir[MAX_PATH * 2];
static HWND g_status = NULL, g_btn = NULL, g_btnCancel = NULL, g_btnBrowse = NULL;
static HWND g_editDir = NULL, g_space = NULL, g_chkDesktop = NULL, g_chkLaunch = NULL;
static HBRUSH g_bgBrush = NULL, g_bannerBrush = NULL;
static int g_silent = 0;
static wchar_t g_logPath[MAX_PATH * 2] = L"";

/* 静默模式日志：UTF-8 带 BOM，PowerShell Get-Content 与记事本都能直接读。
 * 不用 _wfopen ccs=UTF-8：mingw/MSVCRT 下 BOM 与追加行为不稳，CI 打印曾乱码。 */
static void log_bytes(const char *data, DWORD len) {
    if (!g_logPath[0] || !len) return;
    HANDLE f = CreateFileW(g_logPath, FILE_APPEND_DATA,
                           FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    LARGE_INTEGER sz;
    DWORD written = 0;
    if (GetFileSizeEx(f, &sz) && sz.QuadPart == 0) {
        const unsigned char bom[3] = {0xEF, 0xBB, 0xBF};
        WriteFile(f, bom, 3, &written, NULL);
    }
    WriteFile(f, data, len, &written, NULL);
    CloseHandle(f);
}

static void log_line(const wchar_t *s) {
    if (!g_logPath[0]) return;
    int n = WideCharToMultiByte(CP_UTF8, 0, s, -1, NULL, 0, NULL, NULL);
    if (n <= 1) return;
    char *buf = (char *)malloc(n + 2);
    if (!buf) return;
    WideCharToMultiByte(CP_UTF8, 0, s, -1, buf, n, NULL, NULL);
    buf[n - 1] = '\r'; buf[n] = '\n';
    log_bytes(buf, (DWORD)(n + 1));
    free(buf);
}

static void set_status(const wchar_t *s) {
    if (g_status) SetWindowTextW(g_status, s);
    if (g_silent) log_line(s);
}

static int dir_exists(const wchar_t *p) {
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && (a & FILE_ATTRIBUTE_DIRECTORY);
}

static void ensure_dir(const wchar_t *p) {
    wchar_t tmp[MAX_PATH * 2];
    wcsncpy(tmp, p, MAX_PATH * 2 - 1); tmp[MAX_PATH * 2 - 1] = 0;
    for (wchar_t *q = tmp + 3; *q; q++) {
        if (*q == L'\\') { *q = 0; CreateDirectoryW(tmp, NULL); *q = L'\\'; }
    }
    CreateDirectoryW(tmp, NULL);
}

/* ---- 路径工具 ---- */
/* s 是否等于 prefix 或在 prefix 目录之下 */
static int path_within_i(const wchar_t *s, const wchar_t *prefix) {
    size_t n = wcslen(prefix);
    if (_wcsnicmp(s, prefix, n) != 0) return 0;
    return s[n] == 0 || s[n] == L'\\';
}

static void normalize_dir(wchar_t *p) {
    wchar_t expanded[MAX_PATH * 2];
    if (ExpandEnvironmentStringsW(p, expanded, MAX_PATH * 2) > 0)
        wcsncpy(p, expanded, MAX_PATH * 2 - 1);
    p[MAX_PATH * 2 - 1] = 0;
    /* 去首尾空格与引号，斜杠统一为反斜杠 */
    wchar_t *s = p;
    while (*s == L' ' || *s == L'\t' || *s == L'"') s++;
    if (s != p) memmove(p, s, (wcslen(s) + 1) * sizeof(wchar_t));
    size_t len = wcslen(p);
    while (len > 0 && (p[len - 1] == L' ' || p[len - 1] == L'\t' || p[len - 1] == L'"'))
        p[--len] = 0;
    for (size_t i = 0; i < len; i++) if (p[i] == L'/') p[i] = L'\\';
    /* 去掉末尾反斜杠（盘根 D:\ 除外，下面单独处理） */
    while (len > 3 && p[len - 1] == L'\\') p[--len] = 0;
    /* 选了盘根就装到盘根下的子文件夹，避免把程序文件撒在根目录 */
    if (len == 3 && p[1] == L':' && p[2] == L'\\')
        _snwprintf(p, MAX_PATH * 2, L"%sXiaobudianDownloader", p);
}

static int is_absolute_dir(const wchar_t *p) {
    if (p[0] && p[1] == L':' && p[2] == L'\\') return 1;      /* C:\... */
    if (p[0] == L'\\' && p[1] == L'\\') return 1;              /* UNC */
    return 0;
}

static unsigned long long needed_bytes(void) {
    return (unsigned long long)PAYLOAD_EXTRACTED_BYTES + 10ULL * 1024 * 1024;
}

/* 找最近的已存在祖先目录，查该盘剩余空间；成功返回 1 */
static int free_space_of(const wchar_t *dir, unsigned long long *freeBytes) {
    wchar_t tmp[MAX_PATH * 2];
    wcsncpy(tmp, dir, MAX_PATH * 2 - 1); tmp[MAX_PATH * 2 - 1] = 0;
    for (;;) {
        if (dir_exists(tmp)) {
            ULARGE_INTEGER avail;
            if (GetDiskFreeSpaceExW(tmp, &avail, NULL, NULL)) {
                *freeBytes = avail.QuadPart;
                return 1;
            }
            return 0;
        }
        wchar_t *slash = wcsrchr(tmp, L'\\');
        if (!slash || slash == tmp + 2) {
            /* 退到盘根再试一次 */
            if (tmp[1] == L':') {
                wchar_t root[4] = { tmp[0], L':', L'\\', 0 };
                ULARGE_INTEGER avail;
                if (GetDiskFreeSpaceExW(root, &avail, NULL, NULL)) {
                    *freeBytes = avail.QuadPart;
                    return 1;
                }
            }
            return 0;
        }
        *slash = 0;
    }
}

static void fmt_size(unsigned long long bytes, wchar_t *out, size_t outsz) {
    if (bytes >= 1024ULL * 1024 * 1024)
        _snwprintf(out, outsz, L"%.1f GB", bytes / (1024.0 * 1024 * 1024));
    else
        _snwprintf(out, outsz, L"%.0f MB", bytes / (1024.0 * 1024));
}

static void update_space_label(void) {
    if (!g_space || !g_editDir) return;
    wchar_t dir[MAX_PATH * 2];
    GetWindowTextW(g_editDir, dir, MAX_PATH * 2);
    normalize_dir(dir);
    wchar_t need[32], msg[256];
    fmt_size(needed_bytes(), need, 32);
    unsigned long long freeB = 0;
    if (is_absolute_dir(dir) && free_space_of(dir, &freeB)) {
        wchar_t freeS[32];
        fmt_size(freeB, freeS, 32);
        _snwprintf(msg, 256, L"所需空间约 %s，目标盘剩余 %s。%s",
                   need, freeS, freeB < needed_bytes() ? L"空间不足，请换个位置。" : L"");
    } else {
        _snwprintf(msg, 256, L"所需空间约 %s。请输入完整路径（如 D:\\小不点下载器），或点「浏览…」选择。", need);
    }
    SetWindowTextW(g_space, msg);
}

/* ---- 记住上次安装目录 ---- */
static int read_saved_install_dir(wchar_t *out) {
    const wchar_t *keys[2] = {
        L"Software\\XiaobudianDownloader",
        L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\XiaobudianDownloader"
    };
    const wchar_t *vals[2] = { L"InstallDir", L"InstallLocation" };
    for (int i = 0; i < 2; i++) {
        HKEY key;
        if (RegOpenKeyExW(HKEY_CURRENT_USER, keys[i], 0, KEY_READ, &key) == ERROR_SUCCESS) {
            DWORD type = 0, size = MAX_PATH * 2 * sizeof(wchar_t);
            LONG r = RegQueryValueExW(key, vals[i], NULL, &type, (BYTE *)out, &size);
            RegCloseKey(key);
            if (r == ERROR_SUCCESS && type == REG_SZ && out[0]) {
                normalize_dir(out);
                if (is_absolute_dir(out)) return 1;
            }
        }
    }
    out[0] = 0;
    return 0;
}

static void save_install_dir(void) {
    HKEY key;
    if (RegCreateKeyExW(HKEY_CURRENT_USER, L"Software\\XiaobudianDownloader",
                        0, NULL, 0, KEY_WRITE, NULL, &key, NULL) == ERROR_SUCCESS) {
        RegSetValueExW(key, L"InstallDir", 0, REG_SZ,
                       (BYTE *)g_installDir, (DWORD)((wcslen(g_installDir) + 1) * 2));
        RegCloseKey(key);
    }
}

/* 安装前校验：路径、数据目录冲突、Program Files 提醒、空间、可写 */
static int validate_install_dir(int interactive) {
    wchar_t msg[1024];
    if (!is_absolute_dir(g_installDir)) {
        _snwprintf(msg, 1024, L"安装位置要填完整路径，比如 D:\\小不点下载器。\n也可以点「浏览…」选一个文件夹。");
        if (interactive) MessageBoxW(NULL, msg, APP_NAME, MB_OK | MB_ICONWARNING);
        set_status(msg);
        return 0;
    }
    wchar_t local[MAX_PATH];
    if (GetEnvironmentVariableW(L"LOCALAPPDATA", local, MAX_PATH) > 0) {
        wchar_t dataParent[MAX_PATH * 2], dataDir[MAX_PATH * 2];
        _snwprintf(dataParent, MAX_PATH * 2, L"%s\\XiaobudianDownloader", local);
        _snwprintf(dataDir, MAX_PATH * 2, L"%s\\data", dataParent);
        if (path_within_i(g_installDir, dataDir) || path_within_i(dataDir, g_installDir)) {
            _snwprintf(msg, 1024,
                L"这个位置和数据目录重叠了，换个文件夹吧。\n任务、设置、历史存在：\n%s\n程序装到别处，升级卸载才不会碰到数据。", dataDir);
            if (interactive) MessageBoxW(NULL, msg, APP_NAME, MB_OK | MB_ICONWARNING);
            set_status(L"安装位置与数据目录重叠，请换一个文件夹。");
            return 0;
        }
    }
    wchar_t winDir[MAX_PATH];
    if (GetWindowsDirectoryW(winDir, MAX_PATH) > 0 && path_within_i(g_installDir, winDir)) {
        if (interactive)
            MessageBoxW(NULL, L"不要装到 Windows 系统目录里，换个文件夹吧（如 D:\\小不点下载器）。",
                        APP_NAME, MB_OK | MB_ICONWARNING);
        set_status(L"不要装到 Windows 系统目录里，请换一个文件夹。");
        return 0;
    }
    if (interactive) {
        const wchar_t *envs[2] = { L"ProgramFiles", L"ProgramFiles(x86)" };
        for (int i = 0; i < 2; i++) {
            wchar_t pf[MAX_PATH];
            if (GetEnvironmentVariableW(envs[i], pf, MAX_PATH) > 0 && path_within_i(g_installDir, pf)) {
                int r = MessageBoxW(NULL,
                    L"你选的是 Program Files 目录，往里写文件通常需要管理员权限，"
                    L"普通双击安装可能会失败。\n\n建议换到不用管理员的位置（如 D:\\小不点下载器），"
                    L"或右键安装程序选「以管理员身份运行」。\n\n还要继续尝试装到这里吗？",
                    APP_NAME, MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2);
                if (r != IDYES) {
                    set_status(L"已取消，请换一个安装位置再点「安装」。");
                    return 0;
                }
                break;
            }
        }
    }
    unsigned long long freeB = 0;
    if (free_space_of(g_installDir, &freeB) && freeB < needed_bytes()) {
        wchar_t need[32], freeS[32];
        fmt_size(needed_bytes(), need, 32);
        fmt_size(freeB, freeS, 32);
        _snwprintf(msg, 1024, L"目标盘空间不足：需要约 %s，只剩 %s。\n清理一下或换个盘再装。", need, freeS);
        if (interactive) MessageBoxW(NULL, msg, APP_NAME, MB_OK | MB_ICONWARNING);
        set_status(msg);
        return 0;
    }
    /* 可写测试：建目录并写一个临时文件 */
    ensure_dir(g_installDir);
    if (!dir_exists(g_installDir)) {
        _snwprintf(msg, 1024,
            L"没法在这个位置建文件夹：\n%s\n多半是权限不够。换个位置（如 D:\\小不点下载器），"
            L"或右键安装程序选「以管理员身份运行」。", g_installDir);
        if (interactive) MessageBoxW(NULL, msg, APP_NAME, MB_OK | MB_ICONERROR);
        set_status(L"安装位置不可写，请换个文件夹或以管理员身份运行。");
        return 0;
    }
    wchar_t probe[MAX_PATH * 2];
    _snwprintf(probe, MAX_PATH * 2, L"%s\\.xbd-write-test-%lu", g_installDir, GetCurrentProcessId());
    HANDLE f = CreateFileW(probe, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS,
                           FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE, NULL);
    if (f == INVALID_HANDLE_VALUE) {
        _snwprintf(msg, 1024,
            L"这个位置写不进去：\n%s\n多半是权限不够。换个位置（如 D:\\小不点下载器），"
            L"或右键安装程序选「以管理员身份运行」。", g_installDir);
        if (interactive) MessageBoxW(NULL, msg, APP_NAME, MB_OK | MB_ICONERROR);
        set_status(L"安装位置不可写，请换个文件夹或以管理员身份运行。");
        return 0;
    }
    CloseHandle(f);
    return 1;
}

/* 子进程输出转码进日志：UTF-16LE 或系统 ANSI 代码页 -> UTF-8，避免混编码乱码 */
static void log_child_output(const wchar_t *capPath) {
    HANDLE f = CreateFileW(capPath, GENERIC_READ, FILE_SHARE_READ, NULL,
                           OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    LARGE_INTEGER sz;
    if (!GetFileSizeEx(f, &sz) || sz.QuadPart <= 0 || sz.QuadPart > 1024 * 1024) {
        CloseHandle(f); return;
    }
    DWORD len = (DWORD)sz.QuadPart, got = 0;
    char *raw = (char *)malloc(len + 2);
    if (!raw) { CloseHandle(f); return; }
    ReadFile(f, raw, len, &got, NULL);
    CloseHandle(f);
    raw[got] = 0; raw[got + 1] = 0;
    int nul = 0;
    for (DWORD i = 1; i < got; i += 2) if (raw[i] == 0) nul++;
    wchar_t *wide = NULL;
    if ((got >= 2 && (unsigned char)raw[0] == 0xFF && (unsigned char)raw[1] == 0xFE) ||
        (got > 4 && nul > (int)(got / 4))) {
        wide = (wchar_t *)raw;   /* UTF-16LE */
        if ((unsigned char)raw[0] == 0xFF) wide++;
    } else {
        int wn = MultiByteToWideChar(CP_ACP, 0, raw, (int)got, NULL, 0);
        if (wn > 0) {
            wide = (wchar_t *)malloc((wn + 1) * sizeof(wchar_t));
            if (wide) {
                MultiByteToWideChar(CP_ACP, 0, raw, (int)got, wide, wn);
                wide[wn] = 0;
            }
        }
    }
    if (wide && wide[0]) {
        int n = WideCharToMultiByte(CP_UTF8, 0, wide, -1, NULL, 0, NULL, NULL);
        if (n > 1) {
            char *buf = (char *)malloc(n + 2);
            if (buf) {
                WideCharToMultiByte(CP_UTF8, 0, wide, -1, buf, n, NULL, NULL);
                buf[n - 1] = '\r'; buf[n] = '\n';
                log_bytes(buf, (DWORD)(n + 1));
                free(buf);
            }
        }
    }
    if (wide && wide != (wchar_t *)raw && wide != (wchar_t *)raw + 1) free(wide);
    free(raw);
}

/* 跑一个解压命令，输出转码追加进日志；返回退出码，启动失败返回 -1。
 * 标准句柄必须可继承：CreateFile 默认不可继承时 CreateProcess 直接
 * ERROR_INVALID_HANDLE 失败（CI smoke 静默安装 exit 3 的根因，GUI 模式
 * 不写日志、不走此路径所以一直正常）。stdin 给可继承的 NUL，不用
 * GUI 进程无效的 GetStdHandle。 */
static int run_extract_cmd(wchar_t *cmd) {
    wchar_t tmpDir[MAX_PATH], capPath[MAX_PATH * 2];
    GetTempPathW(MAX_PATH, tmpDir);
    _snwprintf(capPath, MAX_PATH * 2, L"%sxbd-extract-%lu.log", tmpDir, GetCurrentProcessId());
    SECURITY_ATTRIBUTES sa;
    ZeroMemory(&sa, sizeof(sa));
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;
    HANDLE cap = CreateFileW(capPath, GENERIC_WRITE, FILE_SHARE_READ, &sa,
                             CREATE_ALWAYS, FILE_ATTRIBUTE_TEMPORARY, NULL);
    HANDLE nul = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             &sa, OPEN_EXISTING, 0, NULL);
    STARTUPINFOW si; PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si)); si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW; si.wShowWindow = SW_HIDE;
    int inherit = FALSE;
    if (cap != INVALID_HANDLE_VALUE && nul != INVALID_HANDLE_VALUE) {
        si.dwFlags |= STARTF_USESTDHANDLES;
        si.hStdOutput = cap;
        si.hStdError = cap;
        si.hStdInput = nul;
        inherit = TRUE;
    }
    ZeroMemory(&pi, sizeof(pi));
    int code = -1;
    if (CreateProcessW(NULL, cmd, NULL, NULL, inherit,
                       CREATE_NO_WINDOW, NULL, NULL, &si, &pi)) {
        WaitForSingleObject(pi.hProcess, 180000);
        DWORD c = 1;
        GetExitCodeProcess(pi.hProcess, &c);
        code = (int)c;
        CloseHandle(pi.hProcess); CloseHandle(pi.hThread);
    } else {
        wchar_t msg[512];
        _snwprintf(msg, 512, L"解压命令启动失败，错误码 %lu", GetLastError());
        log_line(msg);
    }
    if (cap != INVALID_HANDLE_VALUE) CloseHandle(cap);
    if (nul != INVALID_HANDLE_VALUE) CloseHandle(nul);
    log_child_output(capPath);
    DeleteFileW(capPath);
    return code;
}

/* PowerShell 单引号字符串转义：' -> '' */
static void ps_escape(const wchar_t *in, wchar_t *out, size_t outsz) {
    size_t o = 0;
    for (size_t i = 0; in[i] && o + 2 < outsz; i++) {
        if (in[i] == L'\'') out[o++] = L'\'';
        out[o++] = in[i];
    }
    out[o] = 0;
}

static int payload_present(const wchar_t *destDir) {
    wchar_t p[MAX_PATH * 2];
    _snwprintf(p, MAX_PATH * 2, L"%s\\app.py", destDir);
    if (GetFileAttributesW(p) == INVALID_FILE_ATTRIBUTES) return 0;
    _snwprintf(p, MAX_PATH * 2, L"%s\\aria2c.exe", destDir);
    if (GetFileAttributesW(p) == INVALID_FILE_ATTRIBUTES) return 0;
    /* 中文主程序名也验：解压工具编码不对会把名字弄坏，此时走兜底重解 */
    _snwprintf(p, MAX_PATH * 2, L"%s\\小不点下载器.exe", destDir);
    return GetFileAttributesW(p) != INVALID_FILE_ATTRIBUTES;
}

/* 解压工具若把中文主程序名弄坏（编码转码），把唯一的候选 exe 改回正名 */
static void repair_main_exe_name(const wchar_t *destDir) {
    wchar_t want[MAX_PATH * 2], pat[MAX_PATH * 2];
    _snwprintf(want, MAX_PATH * 2, L"%s\\小不点下载器.exe", destDir);
    if (GetFileAttributesW(want) != INVALID_FILE_ATTRIBUTES) return;
    _snwprintf(pat, MAX_PATH * 2, L"%s\\*.exe", destDir);
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(pat, &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    wchar_t cand[MAX_PATH * 2] = L"";
    int count = 0;
    do {
        if (_wcsicmp(fd.cFileName, L"aria2c.exe") == 0) continue;
        if (wcsncmp(fd.cFileName, L"卸载", 2) == 0) continue;
        _snwprintf(cand, MAX_PATH * 2, L"%s\\%s", destDir, fd.cFileName);
        count++;
    } while (FindNextFileW(h, &fd));
    FindClose(h);
    if (count == 1 && MoveFileW(cand, want))
        log_line(L"主程序文件名编码被解压工具弄坏，已改回正名");
}

static int extract_payload(const wchar_t *destDir) {
    HRSRC res = FindResourceW(NULL, MAKEINTRESOURCEW(IDR_PAYLOAD), RT_RCDATA);
    if (!res) { log_line(L"载荷资源缺失"); return 0; }
    HGLOBAL h = LoadResource(NULL, res);
    DWORD size = SizeofResource(NULL, res);
    void *data = LockResource(h);
    if (!data || !size) { log_line(L"载荷资源读取失败"); return 0; }
    wchar_t tmpDir[MAX_PATH], zipPath[MAX_PATH * 2];
    GetTempPathW(MAX_PATH, tmpDir);
    _snwprintf(zipPath, MAX_PATH * 2, L"%sxbd-payload-%lu.zip", tmpDir, GetCurrentProcessId());
    HANDLE f = CreateFileW(zipPath, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_TEMPORARY, NULL);
    if (f == INVALID_HANDLE_VALUE) { log_line(L"临时载荷文件写不进去"); return 0; }
    DWORD written = 0;
    WriteFile(f, data, size, &written, NULL);
    CloseHandle(f);
    if (written != size) { DeleteFileW(zipPath); log_line(L"临时载荷文件没写全（空间不足？）"); return 0; }
    ensure_dir(destDir);
    wchar_t sysDir[MAX_PATH], cmd[MAX_PATH * 6], msg[1024];
    GetSystemDirectoryW(sysDir, MAX_PATH);
    /* 绝对路径调 System32 的 bsdtar，防 PATH 里 GNU tar 抢先解不了 zip */
    _snwprintf(cmd, MAX_PATH * 6, L"\"%s\\tar.exe\" -xf \"%s\" -C \"%s\"", sysDir, zipPath, destDir);
    int code = run_extract_cmd(cmd);
    _snwprintf(msg, 1024, L"tar.exe 解压退出码 %d -> %s", code, destDir);
    log_line(msg);
    repair_main_exe_name(destDir);
    if (code != 0 || !payload_present(destDir)) {
        /* 兜底一：PowerShell Expand-Archive（同样绝对路径） */
        wchar_t zipEsc[MAX_PATH * 4], destEsc[MAX_PATH * 4];
        ps_escape(zipPath, zipEsc, MAX_PATH * 4);
        ps_escape(destDir, destEsc, MAX_PATH * 4);
        _snwprintf(cmd, MAX_PATH * 6,
            L"\"%s\\WindowsPowerShell\\v1.0\\powershell.exe\" -NoProfile -ExecutionPolicy Bypass "
            L"-Command \"Expand-Archive -LiteralPath '%s' -DestinationPath '%s' -Force\"",
            sysDir, zipEsc, destEsc);
        code = run_extract_cmd(cmd);
        _snwprintf(msg, 1024, L"Expand-Archive 兜底退出码 %d", code);
        log_line(msg);
        repair_main_exe_name(destDir);
    }
    if (!payload_present(destDir)) {
        /* 兜底二：.NET ZipFile 显式 UTF-8 解压（不依赖系统代码页） */
        wchar_t zipEsc[MAX_PATH * 4], destEsc[MAX_PATH * 4];
        ps_escape(zipPath, zipEsc, MAX_PATH * 4);
        ps_escape(destDir, destEsc, MAX_PATH * 4);
        _snwprintf(cmd, MAX_PATH * 6,
            L"\"%s\\WindowsPowerShell\\v1.0\\powershell.exe\" -NoProfile -ExecutionPolicy Bypass "
            L"-Command \"Add-Type -AssemblyName System.IO.Compression.FileSystem; "
            L"$s=Join-Path $env:TEMP ('xbd-stage-'+[guid]::NewGuid().ToString('N')); "
            L"[IO.Compression.ZipFile]::ExtractToDirectory('%s',$s,[Text.Encoding]::UTF8); "
            L"Copy-Item (Join-Path $s '*') '%s' -Recurse -Force; "
            L"Remove-Item $s -Recurse -Force\"",
            sysDir, zipEsc, destEsc);
        code = run_extract_cmd(cmd);
        _snwprintf(msg, 1024, L".NET ZipFile UTF-8 兜底退出码 %d", code);
        log_line(msg);
        repair_main_exe_name(destDir);
    }
    DeleteFileW(zipPath);
    if (!payload_present(destDir)) {
        log_line(L"解压后关键文件缺失（app.py/aria2c.exe）");
        return 0;
    }
    return 1;
}

static int make_shortcut(const wchar_t *lnkPath, const wchar_t *target, const wchar_t *workDir, const wchar_t *desc) {
    IShellLinkW *link = NULL;
    HRESULT hr = CoCreateInstance(&CLSID_ShellLink, NULL, CLSCTX_INPROC_SERVER, &IID_IShellLinkW, (void **)&link);
    if (FAILED(hr)) return 0;
    link->lpVtbl->SetPath(link, target);
    link->lpVtbl->SetWorkingDirectory(link, workDir);
    link->lpVtbl->SetDescription(link, desc);
    link->lpVtbl->SetIconLocation(link, target, 0);
    IPersistFile *pf = NULL;
    hr = link->lpVtbl->QueryInterface(link, &IID_IPersistFile, (void **)&pf);
    int ok = 0;
    if (SUCCEEDED(hr)) {
        ok = SUCCEEDED(pf->lpVtbl->Save(pf, lnkPath, TRUE));
        pf->lpVtbl->Release(pf);
    }
    link->lpVtbl->Release(link);
    return ok;
}

static void known_folder(int csidl, wchar_t *out) {
    SHGetFolderPathW(NULL, csidl, NULL, 0, out);
}

static void write_uninstall_registry(const wchar_t *uninstallExe) {
    HKEY key;
    if (RegCreateKeyExW(HKEY_CURRENT_USER,
        L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\XiaobudianDownloader",
        0, NULL, 0, KEY_WRITE, NULL, &key, NULL) != ERROR_SUCCESS) return;
    wchar_t cmd[MAX_PATH * 2 + 32];
    _snwprintf(cmd, MAX_PATH * 2 + 32, L"\"%s\" /uninstall", uninstallExe);
    RegSetValueExW(key, L"DisplayName", 0, REG_SZ, (BYTE *)APP_NAME, (DWORD)((wcslen(APP_NAME) + 1) * 2));
    RegSetValueExW(key, L"DisplayVersion", 0, REG_SZ, (BYTE *)APP_VERSION, (DWORD)((wcslen(APP_VERSION) + 1) * 2));
    RegSetValueExW(key, L"Publisher", 0, REG_SZ, (BYTE *)L"小不点", 8);
    RegSetValueExW(key, L"InstallLocation", 0, REG_SZ, (BYTE *)g_installDir, (DWORD)((wcslen(g_installDir) + 1) * 2));
    RegSetValueExW(key, L"UninstallString", 0, REG_SZ, (BYTE *)cmd, (DWORD)((wcslen(cmd) + 1) * 2));
    RegSetValueExW(key, L"DisplayIcon", 0, REG_SZ, (BYTE *)uninstallExe, (DWORD)((wcslen(uninstallExe) + 1) * 2));
    DWORD one = 1;
    RegSetValueExW(key, L"NoModify", 0, REG_DWORD, (BYTE *)&one, 4);
    RegSetValueExW(key, L"NoRepair", 0, REG_DWORD, (BYTE *)&one, 4);
    DWORD estKb = (DWORD)(needed_bytes() / 1024);
    RegSetValueExW(key, L"EstimatedSize", 0, REG_DWORD, (BYTE *)&estKb, 4);
    RegCloseKey(key);
}

static int do_install(int desktopShortcut) {
    set_status(L"正在安装，请稍等…");
    if (!extract_payload(g_installDir)) {
        set_status(L"安装失败：解压文件出错。可能是位置不可写或空间不足，换个文件夹再试；"
                   L"装到 Program Files 需要右键「以管理员身份运行」。");
        return 0;
    }
    /* 把安装程序副本放进安装目录作卸载入口 */
    wchar_t self[MAX_PATH * 2], uninstallExe[MAX_PATH * 2], mainExe[MAX_PATH * 2];
    GetModuleFileNameW(NULL, self, MAX_PATH * 2);
    _snwprintf(uninstallExe, MAX_PATH * 2, L"%s\\卸载小不点下载器.exe", g_installDir);
    CopyFileW(self, uninstallExe, FALSE);
    _snwprintf(mainExe, MAX_PATH * 2, L"%s\\小不点下载器.exe", g_installDir);
    CoInitialize(NULL);
    wchar_t folder[MAX_PATH], lnk[MAX_PATH * 2];
    known_folder(CSIDL_PROGRAMS, folder);
    wchar_t startDir[MAX_PATH * 2];
    _snwprintf(startDir, MAX_PATH * 2, L"%s\\小不点下载器", folder);
    ensure_dir(startDir);
    _snwprintf(lnk, MAX_PATH * 2, L"%s\\小不点下载器.lnk", startDir);
    make_shortcut(lnk, mainExe, g_installDir, L"小不点个人下载器");
    _snwprintf(lnk, MAX_PATH * 2, L"%s\\卸载小不点下载器.lnk", startDir);
    make_shortcut(lnk, uninstallExe, g_installDir, L"卸载小不点下载器");
    if (desktopShortcut) {
        known_folder(CSIDL_DESKTOPDIRECTORY, folder);
        _snwprintf(lnk, MAX_PATH * 2, L"%s\\小不点下载器.lnk", folder);
        make_shortcut(lnk, mainExe, g_installDir, L"小不点个人下载器");
    }
    CoUninitialize();
    write_uninstall_registry(uninstallExe);
    save_install_dir();
    wchar_t done[1024];
    _snwprintf(done, 1024, L"安装完成！装在：%s\n任务和设置保存在用户数据目录，覆盖升级不会丢。", g_installDir);
    set_status(done);
    return 1;
}

static int do_uninstall(void) {
    if (!g_silent) {
        int r = MessageBoxW(NULL,
            L"确定卸载小不点下载器吗？\n\n只删除程序文件；任务、设置和历史记录默认保留，"
            L"以后重装还能接着用。已下载的文件和安装目录里的其他文件都不会动。",
            APP_NAME, MB_YESNO | MB_ICONQUESTION);
        if (r != IDYES) return 0;
    }
    wchar_t folder[MAX_PATH], path[MAX_PATH * 2];
    known_folder(CSIDL_DESKTOPDIRECTORY, folder);
    _snwprintf(path, MAX_PATH * 2, L"%s\\小不点下载器.lnk", folder);
    DeleteFileW(path);
    known_folder(CSIDL_PROGRAMS, folder);
    wchar_t startDir[MAX_PATH * 2];
    _snwprintf(startDir, MAX_PATH * 2, L"%s\\小不点下载器", folder);
    _snwprintf(path, MAX_PATH * 2, L"%s\\小不点下载器.lnk", startDir);
    DeleteFileW(path);
    _snwprintf(path, MAX_PATH * 2, L"%s\\卸载小不点下载器.lnk", startDir);
    DeleteFileW(path);
    RemoveDirectoryW(startDir);   /* 只在空时才删得掉 */
    RegDeleteKeyW(HKEY_CURRENT_USER,
        L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\XiaobudianDownloader");
    RegDeleteKeyW(HKEY_CURRENT_USER, L"Software\\XiaobudianDownloader");
    /* 只删已知程序文件清单，绝不整目录删除：data 与用户文件不在清单里 */
    wchar_t self[MAX_PATH * 2], selfDir[MAX_PATH * 2];
    GetModuleFileNameW(NULL, self, MAX_PATH * 2);
    wcsncpy(selfDir, self, MAX_PATH * 2 - 1); selfDir[MAX_PATH * 2 - 1] = 0;
    wchar_t *slash = wcsrchr(selfDir, L'\\');
    if (slash) *slash = 0;
    for (size_t i = 0; i < KNOWN_FILES_COUNT; i++) {
        _snwprintf(path, MAX_PATH * 2, L"%s\\%s", selfDir, KNOWN_FILES[i]);
        if (_wcsicmp(path, self) == 0) continue;
        SetFileAttributesW(path, FILE_ATTRIBUTE_NORMAL);
        DeleteFileW(path);
    }
    /* 程序子目录只在变空后移除 */
    _snwprintf(path, MAX_PATH * 2, L"%s\\extension", selfDir);
    RemoveDirectoryW(path);
    /* 卸载程序自身最后由批处理删掉，目录只在空时移除（不用 /s） */
    wchar_t bat[MAX_PATH * 2], cmd[MAX_PATH * 4];
    GetTempPathW(MAX_PATH, folder);
    _snwprintf(bat, MAX_PATH * 2, L"%sxbd-uninstall-%lu.bat", folder, GetCurrentProcessId());
    FILE *f = _wfopen(bat, L"w,ccs=UTF-8");
    if (f) {
        fwprintf(f, L"@echo off\r\nping 127.0.0.1 -n 2 >nul\r\ndel /f /q \"%s\"\r\nrmdir \"%s\"\r\ndel \"%%~f0\"\r\n",
                 self, selfDir);
        fclose(f);
        _snwprintf(cmd, MAX_PATH * 4, L"cmd.exe /c \"%s\"", bat);
        STARTUPINFOW si; PROCESS_INFORMATION pi;
        ZeroMemory(&si, sizeof(si)); si.cb = sizeof(si);
        si.dwFlags = STARTF_USESHOWWINDOW; si.wShowWindow = SW_HIDE;
        ZeroMemory(&pi, sizeof(pi));
        if (CreateProcessW(NULL, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi)) {
            CloseHandle(pi.hProcess); CloseHandle(pi.hThread);
        }
    }
    if (!g_silent)
        MessageBoxW(NULL, L"已卸载。任务、设置和历史记录保留在用户数据目录，重装后可继续使用。", APP_NAME, MB_OK);
    return 1;
}

/* ---- 文件夹选择对话框 ---- */
static int CALLBACK browse_cb(HWND h, UINT msg, LPARAM lp, LPARAM data) {
    (void)lp;
    if (msg == BFFM_INITIALIZED && data)
        SendMessageW(h, BFFM_SETSELECTIONW, TRUE, data);
    return 0;
}

static void browse_for_dir(HWND owner) {
    wchar_t cur[MAX_PATH * 2];
    GetWindowTextW(g_editDir, cur, MAX_PATH * 2);
    normalize_dir(cur);
    /* 初始定位到已存在的祖先，免得对话框打不开 */
    wchar_t start[MAX_PATH * 2];
    wcsncpy(start, cur, MAX_PATH * 2 - 1); start[MAX_PATH * 2 - 1] = 0;
    while (start[0] && !dir_exists(start)) {
        wchar_t *slash = wcsrchr(start, L'\\');
        if (!slash || slash == start + 2) break;
        *slash = 0;
    }
    BROWSEINFOW bi;
    ZeroMemory(&bi, sizeof(bi));
    bi.hwndOwner = owner;
    bi.lpszTitle = L"选择安装位置（程序文件会装到这个文件夹）";
    bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX;
    bi.lpfn = browse_cb;
    bi.lParam = (LPARAM)(dir_exists(start) ? start : NULL);
    CoInitialize(NULL);
    PIDLIST_ABSOLUTE pidl = SHBrowseForFolderW(&bi);
    if (pidl) {
        wchar_t picked[MAX_PATH * 2];
        if (SHGetPathFromIDListW(pidl, picked)) {
            normalize_dir(picked);
            SetWindowTextW(g_editDir, picked);
            update_space_label();
            set_status(L"已选好位置，点「安装」开始。");
        }
        CoTaskMemFree(pidl);
    }
    CoUninitialize();
}

static void set_controls_enabled(int on) {
    EnableWindow(g_btn, on);
    EnableWindow(g_btnBrowse, on);
    EnableWindow(g_editDir, on);
    EnableWindow(g_chkDesktop, on);
    EnableWindow(g_chkLaunch, on);
}

static LRESULT CALLBACK wnd_proc(HWND h, UINT m, WPARAM w, LPARAM l) {
    if (m == WM_CTLCOLORSTATIC) {
        HDC dc = (HDC)w;
        if ((HWND)l == GetDlgItem(h, 100)) {   /* 顶部钢蓝横幅 */
            SetBkMode(dc, TRANSPARENT);
            SetTextColor(dc, RGB(255, 255, 255));
            return (LRESULT)g_bannerBrush;
        }
        SetBkMode(dc, TRANSPARENT);
        SetTextColor(dc, RGB(31, 41, 55));
        return (LRESULT)g_bgBrush;
    }
    if (m == WM_COMMAND && LOWORD(w) == 10 && HIWORD(w) == EN_CHANGE) {
        update_space_label();
        return 0;
    }
    if (m == WM_COMMAND && LOWORD(w) == 3) { browse_for_dir(h); return 0; }
    if (m == WM_COMMAND && LOWORD(w) == 1) {
        GetWindowTextW(g_editDir, g_installDir, MAX_PATH * 2);
        normalize_dir(g_installDir);
        SetWindowTextW(g_editDir, g_installDir);
        update_space_label();
        if (!validate_install_dir(1)) return 0;
        if (g_prevDir[0] && _wcsicmp(g_prevDir, g_installDir) != 0) {
            wchar_t oldExe[MAX_PATH * 2], msg[1024];
            _snwprintf(oldExe, MAX_PATH * 2, L"%s\\小不点下载器.exe", g_prevDir);
            if (GetFileAttributesW(oldExe) != INVALID_FILE_ATTRIBUTES) {
                _snwprintf(msg, 1024,
                    L"检测到旧版装在：\n%s\n这次改装到：\n%s\n\n快捷方式会指向新位置，"
                    L"旧目录不会自动删除（怕误删你的文件），确认不用后可手动删。任务和设置不受影响。\n\n继续吗？",
                    g_prevDir, g_installDir);
                if (MessageBoxW(h, msg, APP_NAME, MB_YESNO | MB_ICONQUESTION) != IDYES) return 0;
            }
        }
        set_controls_enabled(FALSE);
        int desktop = SendMessageW(g_chkDesktop, BM_GETCHECK, 0, 0) == BST_CHECKED;
        if (do_install(desktop)) {
            SetWindowTextW(g_btn, L"完成");
            EnableWindow(g_btn, TRUE);
            SetWindowLongPtrW(g_btn, GWLP_ID, 2);
            EnableWindow(g_btnCancel, FALSE);
            if (SendMessageW(g_chkLaunch, BM_GETCHECK, 0, 0) == BST_CHECKED) {
                wchar_t mainExe[MAX_PATH * 2];
                _snwprintf(mainExe, MAX_PATH * 2, L"%s\\小不点下载器.exe", g_installDir);
                ShellExecuteW(NULL, L"open", mainExe, NULL, g_installDir, SW_SHOWNORMAL);
            }
        } else {
            set_controls_enabled(TRUE);
        }
        return 0;
    }
    if (m == WM_COMMAND && LOWORD(w) == 2) { DestroyWindow(h); return 0; }
    if (m == WM_DESTROY) { PostQuitMessage(0); return 0; }
    return DefWindowProcW(h, m, w, l);
}

int WINAPI WinMain(HINSTANCE hi, HINSTANCE hp, LPSTR cmdline, int show) {
    (void)hp; (void)cmdline;
    wchar_t local[MAX_PATH];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", local, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) {
        MessageBoxW(NULL, L"找不到用户目录，安装无法继续。", APP_NAME, MB_OK | MB_ICONERROR);
        return 1;
    }
    /* 默认装回上次目录；没有记录才用当前用户目录（免管理员） */
    if (read_saved_install_dir(g_prevDir)) {
        wcsncpy(g_installDir, g_prevDir, MAX_PATH * 2 - 1);
    } else {
        g_prevDir[0] = 0;
        _snwprintf(g_installDir, MAX_PATH * 2, L"%s\\Programs\\XiaobudianDownloader", local);
    }
    int argc = 0;
    LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    int uninstall = 0;
    for (int i = 1; i < argc; i++) {
        if (!_wcsicmp(argv[i], L"/S") || !_wcsicmp(argv[i], L"/silent")) g_silent = 1;
        if (!_wcsicmp(argv[i], L"/uninstall")) uninstall = 1;
        if (!_wcsnicmp(argv[i], L"/D=", 3)) {
            wcsncpy(g_installDir, argv[i] + 3, MAX_PATH * 2 - 1);
            normalize_dir(g_installDir);
        }
    }
    if (g_silent || uninstall) {
        wchar_t tmpDir[MAX_PATH];
        GetTempPathW(MAX_PATH, tmpDir);
        _snwprintf(g_logPath, MAX_PATH * 2, L"%sxiaobudian-installer.log", tmpDir);
        wchar_t msg[1024];
        _snwprintf(msg, 1024, L"--- %s %s 目标目录 %s ---",
                   uninstall ? L"卸载" : L"静默安装", APP_VERSION, g_installDir);
        log_line(msg);
    }
    if (uninstall) return do_uninstall() ? 0 : 1;
    if (g_silent) {
        if (!validate_install_dir(0)) return 2;
        return do_install(1) ? 0 : 3;
    }

    g_bgBrush = CreateSolidBrush(RGB(237, 242, 252));      /* 分类树淡蓝 */
    g_bannerBrush = CreateSolidBrush(RGB(101, 134, 201));  /* 菜单钢蓝 #6586C9 */
    WNDCLASSW wc; ZeroMemory(&wc, sizeof(wc));
    wc.lpfnWndProc = wnd_proc; wc.hInstance = hi;
    wc.hIcon = LoadIconW(hi, MAKEINTRESOURCEW(1));
    wc.hCursor = LoadCursorW(NULL, MAKEINTRESOURCEW(32512));
    wc.hbrBackground = g_bgBrush;
    wc.lpszClassName = L"XiaobudianInstaller";
    RegisterClassW(&wc);
    HWND hwnd = CreateWindowExW(0, wc.lpszClassName, L"安装小不点下载器",
        WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX,
        CW_USEDEFAULT, CW_USEDEFAULT, 580, 470, NULL, NULL, hi, NULL);
    HFONT font = CreateFontW(-16, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET,
                             0, 0, DEFAULT_QUALITY, 0, L"Microsoft YaHei");
    HFONT fontTitle = CreateFontW(-20, 0, 0, 0, FW_BOLD, 0, 0, 0, DEFAULT_CHARSET,
                                  0, 0, DEFAULT_QUALITY, 0, L"Microsoft YaHei");
    HWND banner = CreateWindowExW(0, L"STATIC", L"  小不点个人下载器 1.4.0",
        WS_CHILD | WS_VISIBLE | SS_CENTERIMAGE, 0, 0, 580, 44, hwnd, (HMENU)100, hi, NULL);
    HWND t1 = CreateWindowExW(0, L"STATIC",
        L"全中文、无广告、无捆绑。默认装到当前用户目录（免管理员），"
        L"也可以改到任意文件夹。\n任务、设置、历史与程序分开保存，覆盖升级和卸载都不会丢。",
        WS_CHILD | WS_VISIBLE, 24, 58, 520, 44, hwnd, NULL, hi, NULL);
    HWND lbl = CreateWindowExW(0, L"STATIC", L"安装位置：",
        WS_CHILD | WS_VISIBLE, 24, 112, 90, 24, hwnd, NULL, hi, NULL);
    g_editDir = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", g_installDir,
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL,
        24, 138, 400, 30, hwnd, (HMENU)10, hi, NULL);
    g_btnBrowse = CreateWindowExW(0, L"BUTTON", L"浏览…",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP, 434, 138, 110, 30, hwnd, (HMENU)3, hi, NULL);
    g_space = CreateWindowExW(0, L"STATIC", L"",
        WS_CHILD | WS_VISIBLE, 24, 176, 520, 24, hwnd, NULL, hi, NULL);
    g_chkDesktop = CreateWindowExW(0, L"BUTTON", L"创建桌面快捷方式",
        WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX, 24, 208, 240, 24, hwnd, NULL, hi, NULL);
    SendMessageW(g_chkDesktop, BM_SETCHECK, BST_CHECKED, 0);
    g_chkLaunch = CreateWindowExW(0, L"BUTTON", L"安装完成后立即打开",
        WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX, 24, 238, 240, 24, hwnd, NULL, hi, NULL);
    SendMessageW(g_chkLaunch, BM_SETCHECK, BST_CHECKED, 0);
    g_status = CreateWindowExW(0, L"STATIC",
        g_prevDir[0] ? L"已记住上次安装位置，覆盖升级默认装回原处；想换位置点「浏览…」。"
                     : L"选好位置后点「安装」开始。",
        WS_CHILD | WS_VISIBLE, 24, 276, 520, 56, hwnd, NULL, hi, NULL);
    g_btnCancel = CreateWindowExW(0, L"BUTTON", L"取消",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP, 284, 368, 120, 40, hwnd, (HMENU)2, hi, NULL);
    g_btn = CreateWindowExW(0, L"BUTTON", L"安装",
        WS_CHILD | WS_VISIBLE | BS_DEFPUSHBUTTON, 414, 368, 130, 40, hwnd, (HMENU)1, hi, NULL);
    HWND all[] = {t1, lbl, g_editDir, g_btnBrowse, g_space, g_chkDesktop, g_chkLaunch,
                  g_status, g_btnCancel, g_btn};
    for (int i = 0; i < 10; i++) SendMessageW(all[i], WM_SETFONT, (WPARAM)font, TRUE);
    SendMessageW(banner, WM_SETFONT, (WPARAM)fontTitle, TRUE);
    update_space_label();
    ShowWindow(hwnd, show);
    UpdateWindow(hwnd);
    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) { TranslateMessage(&msg); DispatchMessageW(&msg); }
    return 0;
}
