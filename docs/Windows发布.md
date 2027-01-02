# Windows 版发布说明

本分支提供方舟助手桌面版，当前仅支持 Windows 10 1809 及以上版本和 Windows 11 的 x64 系统。发行标签以 `desktop-v` 开头，原版 ArkAxis 沿用自己的版本号。

## 从 GitHub 下载

[打开方舟助手 0.1.0](https://github.com/HuangJiar/ArkAxis/releases/tag/desktop-v0.1.0)，在附件中选择安装版或便携版。GitHub 自动生成的 Source code 是开发用源码。

| 选择 | 首次使用 | 更新与卸载 |
| --- | --- | --- |
| [安装版 EXE](https://github.com/HuangJiar/ArkAxis/releases/download/desktop-v0.1.0/ArkDot-0.1.0-windows-x64-setup.exe) | 选择安装目录。默认安装到当前用户的 `%LOCALAPPDATA%\Programs\ArkDot`，生成开始菜单入口，桌面快捷方式可选。 | 先退出助手，在原位置运行新安装包覆盖更新。卸载请使用 Windows 设置里的“已安装的应用”。 |
| [便携版 ZIP](https://github.com/HuangJiar/ArkAxis/releases/download/desktop-v0.1.0/ArkDot-0.1.0-windows-x64-portable.zip) | 将所有文件解压到同一文件夹，双击根目录的 `方舟助手.lnk`。也可以运行 `ArkDot\ArkDot.exe`。 | 先退出助手并备份 `UserData`。替换 `ArkDot` 目录、快捷方式和说明文件。迁移时连同 `UserData` 一起移动。 |

程序内含 Python、ArkAxis 引擎、国服地图、公招数据、识别模型和干员快照。默认离线运行。要使用更新的 MAA 数据，可在浮窗设置中指定完整 MAA 目录。

每次启动助手时，Windows 会按本机策略请求管理员权限。点击取消会中止启动。授权仅在当前进程及其启动的任务中生效，退出后失效。进入战斗不会自行接管，需选择操作轴和起始步骤后按 F2。

安装程序只安装当前用户的应用。安装版将个人设置和方案保存在 `%LOCALAPPDATA%\ArkDot`，便携版使用解压目录中的 `UserData`。两者的存档互相独立。卸载安装版会保留个人目录，如需完全清除，请先核对备份。

## 迁移原先的方案

在两端都退出助手后，按需复制原源码目录 `.arkdot\plans` 下的方案到发行版数据目录的 `plans` 文件夹。也可从操作轴直接打开原有 JSON 文件。手动收录的外观在 `portraits.json` 中。自选保存目录下的文件需另行备份。旧版设置可能包含旧电脑上的绝对路径，迁移后请检查 MAA 和 ArkLab 目录。运行日志、战斗截图和构建缓存无需迁移。

## 校验下载

Release 正文提供 SHA-256。打开 PowerShell，进入下载目录后运行以下命令，对照自己下载的文件名和校验值。

~~~powershell
Get-FileHash -Algorithm SHA256 -Path .\ArkDot-0.1.0-windows-x64-*
~~~

本次构建未使用受信任的代码签名证书。若 Windows 提示发布者未知，请先核对下载来源和校验值。

## 维护者构建

构建机需要 Windows x64、带 Tcl/Tk 的 CPython 3.14.6、项目依赖、.NET Framework 4.x 的 C# 编译器和 [Inno Setup 6.7.4](https://github.com/jrsoftware/issrc/releases/tag/is-6_7_4)。日常用户无需安装这些开发工具。脚本从 Git 索引选取应用源码，构建前请先暂存新增文件并核对工作区。

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -v
.\.venv\Scripts\python.exe -X utf8 tools/windows/build.py --iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
~~~

- [依赖清单](../tools/windows/windows.lock.json) 固定解释器、Python 包、中文语言文件、许可文本和资源版本。[引擎清单](../arkdot/engine/axis.lock.json) 固定 ArkAxis 的 25 个运行文件。
- 地图与公招池来自 [MaaResource 的 2026-12-18 快照](https://github.com/MaaAssistantArknights/MaaResource/tree/34a33699c37b21bf1e698902a1dc8a8df1db0bc7)。[MAA 对应源码](https://github.com/MaaAssistantArknights/MaaAssistantArknights/tree/4504d730df223725be888a4b1e87ae63161a2409) 提供 OCR、开局、职业、战斗状态和头像资源。只接受校验值完全一致的本机公开文件，否则从固定提交获取。词典和版本文本在比对前统一为 LF。
- 缓存使用 `.arkdot\release\cache`。输出目录为 `dist\desktop-v0.1.0`。脚本会拒绝覆盖已有产物，另一次验证可用 `--output` 指定新的空目录。
- [离屏自测](../tools/windows/smoke.py) 使用包内解释器打开合成公招画面、读取地图与干员、载入示例方案和编辑器。便携包还要在带中文与空格的目录重新解压，通过 Windows Shell 验证根目录快捷方式。
- 发布前再次检查安装位置、开始菜单、桌面选项、覆盖更新和卸载，确认用户数据保留。将两份文件附加到对应的桌面版标签，使用构建生成的 `SHA256SUMS.txt` 校验上传内容。
