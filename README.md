# ArkAxis · 方舟操作轴

在 Windows 上为《明日方舟》国服 PC 客户端编排和执行操作轴。可按费用与费用条格数安排部署、撤退和技能，支持地图选格、同帧连续操作和 AFA 子弹时间过帧。程序通过画面识别核对操作结果，识别失败时会停止。

## 快速开始

1. 从 [最新发行版](https://github.com/HuangJiar/ArkAxis/releases/latest) 下载 **ArkAxis.zip**，解压到可写目录，打开其中的「安装指南.html」。
2. 安装 Python 3.13 x64，保留 Python Launcher 和 Tcl/Tk。准备 MAA 的资源文件及 AFA（Arknights Frame Assistant）。
3. 双击「启动.cmd」，首次启动会联网安装依赖。按提示选择 MAA 目录。ArknightsGameData 和 ArkLab 可选，纯费用轴无需填写初始费用。
4. 先在演习中测试。保持 AFA 开启，确认 W 暂停选中、T 和 R 过帧以及空格暂停可用。游戏使用 16:9 窗口、1 倍速。启用 AFA 开局暂停后，「从头执行」支持从编队界面自动点击开始行动，也可从关内暂停开始。「从选中操作执行」仅支持关内暂停。切回游戏，按 **F8** 启动，**F10** 急停并在检测到战斗运行时尝试暂停。停止后请核对游戏暂停状态和最后一次操作是否已生效。

详见[使用说明](使用说明.txt)。运行记录和截图保存在本地，分享问题时请先检查截图中的个人信息。

## 按名字部署

ArkLab 操作轴可直接用单位名部署。未指定卡位和头像时，执行器在部署前查找该名字的可用外观。MAA 提供基础模板。还可在「卡片管理 → 本机头像库」中给一个名字收录多个皮肤、召唤物或装置外观。

可选的本地提取工具需要已配置 MAA 和 ArkLab，并使用安装了 UnityPy、OpenCV 和 lz4 的 ArkLab Python 环境。在源码目录运行以下命令，替换路径为自己的安装路径。

```powershell
& "ArkLab目录\.venv\Scripts\python.exe" -X utf8 extract_avatars.py "包含 Arknights_Data 的游戏目录"
```

重启编辑器后生效。游戏更新后可重新提取。原始头像和索引仅保存在本机 `local/avatars`，不随源码和发行包分发。

## 开发与打包

在 Windows 上用「启动.cmd」完成环境初始化、配置 MAA 资源并重启后，在项目根目录运行以下命令。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest
.\.venv\Scripts\python.exe -X utf8 make_release.py
```

部分回放测试需要本地演习截图、游戏数据或 ArkLab，缺少时会跳过。发行包生成在 `dist/ArkAxis.zip`，仅含运行文件、文档、空路径配置和示例轴。
