#!/bin/bash
# 小不点下载器 打包：启动器 exe + Python 运行时 + aria2 + 扩展 -> 安装版 exe + 绿色版 -> zip
set -e
cd "$(dirname "$0")"
MINGW="${LLVM_MINGW_BIN:-$(dirname "$(command -v x86_64-w64-mingw32-gcc)")}"
GCC="$MINGW/x86_64-w64-mingw32-gcc"
WINDRES="$MINGW/x86_64-w64-mingw32-windres"
rm -rf build package
mkdir -p build/payload package

echo "== 编译启动器 =="
cp launcher/app.ico launcher/app.manifest build/ 2>/dev/null || true
cat > build/launcher.rc <<'RC'
1 ICON "app.ico"
1 24 "app.manifest"
RC
(cd build && "$WINDRES" launcher.rc -O coff -o launcher.res.o)
"$GCC" -O2 -Wall -Wno-unused-parameter -DWIN32_WINNT=0x0601 \
  -o "build/payload/小不点下载器.exe" launcher/main.c build/launcher.res.o \
  -mwindows -municode -static -lshell32 -luser32 -lgdi32 -ladvapi32

echo "== 组装载荷 =="
cp src/app.py src/ui.html src/trackers.txt build/payload/
cp vendor/aria2-next/aria2c.exe build/payload/
cp vendor/aria2-next/COPYING-aria2-next.txt build/payload/
cp vendor/aria2-next/LICENSE-MotrixNext.txt build/payload/
cp vendor/aria2-next/SOURCE.txt build/payload/ENGINE-SOURCE.txt
cp vendor/python/* build/payload/
cp vendor/python/LICENSE.txt build/payload/LICENSE-python.txt
rm -f build/payload/LICENSE.txt
# python312._pth：标准库 zip + 同目录 + site
printf 'python312.zip\n.\nimport site\n' > build/payload/python312._pth
mkdir -p build/payload/extension
cp -r extension/* build/payload/extension/
cp 使用说明.txt build/payload/ 2>/dev/null || true
ls build/payload | head -n 50
du -sh build/payload

echo "== 载荷 zip（嵌进安装器） =="
python3 - <<'PY'
import os, zipfile
src = "build/payload"
with zipfile.ZipFile("build/payload.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for root, dirs, files in os.walk(src):
        for f in files:
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, src))
print("payload.zip", os.path.getsize("build/payload.zip"))
PY

echo "== 生成卸载已知文件清单 =="
PAYLOAD_BYTES=$(python3 - <<'PYEOF'
import os
total=0; files=[]
for root,dirs,fs in os.walk("build/payload"):
    for f in fs:
        p=os.path.join(root,f); total+=os.path.getsize(p)
        files.append(os.path.relpath(p,"build/payload").replace(os.sep,"\\"))
def wlit(t):
    return 'L"' + ''.join(c if 32<=ord(c)<127 and c not in '"\\' else ('\\\\' if c=='\\' else '\\u%04x'%ord(c)) for c in t) + '"'
with open("build/installer_files.h","w",encoding="utf-8") as fh:
    fh.write("/* 构建时由载荷生成：卸载只删这些已知程序文件，不整目录删除 */\n")
    fh.write("#define XBD_KNOWN_FILES_DEFINED 1\n")
    fh.write("static const wchar_t *KNOWN_FILES[] = {\n")
    for f in sorted(files): fh.write("    %s,\n"%wlit(f))
    fh.write("};\n#define KNOWN_FILES_COUNT (sizeof(KNOWN_FILES) / sizeof(KNOWN_FILES[0]))\n")
print(total)
PYEOF
)
echo "payload extracted bytes: $PAYLOAD_BYTES"

echo "== 编译安装器 =="
cp launcher/app.ico launcher/app.manifest build/
cat > build/installer.rc <<'RC'
1 ICON "app.ico"
1 24 "app.manifest"
101 RCDATA "payload.zip"
RC
(cd build && "$WINDRES" installer.rc -O coff -o installer.res.o)
"$GCC" -O2 -Wall -Wno-unused-parameter -DWIN32_WINNT=0x0601 \
  -Ibuild -DPAYLOAD_EXTRACTED_BYTES=${PAYLOAD_BYTES}ULL \
  -o "package/小不点下载器-安装版.exe" installer/installer.c build/installer.res.o \
  -mwindows -static -lshell32 -luser32 -lgdi32 -lole32 -luuid -ladvapi32

echo "== 绿色版 =="
mkdir -p "package/小不点下载器-绿色版"
cp -r build/payload/* "package/小不点下载器-绿色版/"
cp 使用说明.txt package/ 2>/dev/null || true

echo "== 最终 zip =="
python3 - <<'PY'
import os, zipfile
out = os.environ.get("XBD_ZIP", os.path.join(os.path.dirname(__file__), "..", "dist", "xiaobudian-downloader-windows.zip"))
os.makedirs(os.path.dirname(out), exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for root, dirs, files in os.walk("package"):
        for f in files:
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, "package"))
print(out, os.path.getsize(out))
PY
file "package/小不点下载器-安装版.exe" "build/payload/小不点下载器.exe" build/payload/aria2c.exe
ls -lh dist/xiaobudian-downloader-windows.zip
