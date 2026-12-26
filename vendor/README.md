# vendor（构建前自行放置，不进 git）

构建需要以下第三方二进制，仓库不收录，请按来源下载后放到对应目录：

- `vendor/aria2-next/aria2c.exe`：Aria2 Next 3.1.5 Windows x86_64，来源见 `licenses/ENGINE-SOURCE.txt`（上游 https://github.com/AnInsomniacy/aria2-next ，GPLv2-or-later；MotrixNext/Rayburst MIT 声明见 `licenses/LICENSE-MotrixNext.txt`）。
- `vendor/python/`：Python 3.12.10 embeddable 官方 Windows x64 包解压内容（https://www.python.org/downloads/windows/ ）。
- `launcher/app.ico`、`extension/icons/*.png`：图标二进制未随源码快照发布，构建前自行放置同名图标，或从 Release 安装包中提取。
