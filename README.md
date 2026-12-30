# ArkAxis · 方舟操作轴

在 Windows 上为《明日方舟》国服 PC 客户端编排和执行操作轴。可按费用与费用条格数安排部署、撤退和技能，支持地图选格、同帧连续操作和 AFA 子弹时间过帧。程序通过画面识别核对操作结果，识别失败时会停止。

## 快速开始

从 [ArkAxis 最新发行版](https://github.com/HuangJiar/ArkAxis/releases/latest) 下载 **ArkAxis.zip**，解压到可写目录，打开「安装指南.html」。以下工具需单独下载。

| GitHub 仓库 | 下载 | 什么时候需要 |
|---|---|---|
| [MAA · MaaAssistantArknights](https://github.com/MaaAssistantArknights/MaaAssistantArknights) | [Windows x64 完整包](https://github.com/MaaAssistantArknights/MaaAssistantArknights/releases/latest) | 初次配置需要。解压 `MAA-v…-win-x64.zip`，在 ArkAxis 中选择包含 `resource` 的文件夹。只使用资源，无需启动 MAA。 |
| [AFA · Arknights Frame Assistant](https://github.com/CloudTracey/arknights-frame-assistant) | [AFA.exe](https://github.com/CloudTracey/arknights-frame-assistant/releases/latest) | 实机执行时保持运行。将 W 绑定到「暂停选中」，T、R 分别设为 165 ms、30 ms 过帧，空格绑定暂停。 |
| [PC 费用尺 · ArknightsCostBarRuler](https://github.com/ZeroAd-06/ArknightsCostBarRuler) | [已测试的 v2.3.2](https://github.com/ZeroAd-06/ArknightsCostBarRuler/releases/tag/v2.3.2) | 可选。仅在轴设置勾选「接入费用尺」时需要。解压后运行 `ruler-app.exe`，选择同一个 PC 游戏窗口。 |

1. 安装 Python 3.13 x64，保留 Python Launcher 和 Tcl/Tk。
2. 双击「启动.cmd」，首次启动会联网安装依赖。按提示选择 MAA 目录。ArknightsGameData 和 ArkLab 可选，纯费用轴无需填写初始费用。
3. 先在演习中测试。保持 AFA 开启，核对上表中的热键。游戏使用 16:9 窗口、UI 100%、1 倍速。推荐客户区 1920×1080。**1280×720 为试验性支持**，已在 H7-1 演习中实测前 6 步部署，技能和同帧连招尚未在该分辨率下实机验证。请确保底栏、暂停键均无遮挡。其他尺寸和 UI 缩放不保证可用。
4. 启用 AFA 开局暂停后，「从头执行」支持从编队界面自动点击开始行动，也可从关内暂停开始。「从选中操作执行」仅支持关内暂停。切回游戏，按 **F8** 启动，**F10** 急停并在检测到战斗运行时尝试暂停。停止后请核对游戏暂停状态和最后一次操作是否已生效。

详见[使用说明](使用说明.txt)。运行记录和截图保存在本地，分享问题时请先检查截图中的个人信息。

## 可选的外部费用尺

每条轴可以在「轴设置」勾选「接入费用尺」，保存副本后写入 JSON 顶层 `"external_ruler": true`。默认关闭。启用后请同时运行 [ArknightsCostBarRuler](https://github.com/ZeroAd-06/ArknightsCostBarRuler/releases/tag/v2.3.2)，捕获相同的游戏窗口，进关前选好与关卡匹配的校准档和从 0 起算的显示模式。只运行一份费用尺。

勾选后，时机可填 `13s28`（JSON 中为 `{"seconds":13,"tick":28}`）。费用尺全局时间须在 13 秒到 14 秒之前，且循环刻度为 28。按累计秒数输入，1 分 13 秒写作 `73s28`。刻度取自费用条，和计时器末尾的帧数可能不同。例如 90 帧回费时，第 13 秒若显示刻度 30～59，可以填 `13s58`，填 `13s28` 会停止。可与 `16+6` 混排或续打，续打沿用费用尺当前计时。执行期间请勿重置或调整费用尺。

例如 `16+13` 要求游戏显示 16 费，[本机接口](https://github.com/ZeroAd-06/ArknightsCostBarRuler/blob/v2.3.2/docs/API.md)报告循环帧 `currentFrame = 13`。切换开关不会转换旧轴，早期部分读数相差一格，空条仍可能多帧同显。连接中断时停止执行。详见[使用说明](使用说明.txt)。

### 非 30 帧回费

例如 12-17 磨难，关卡填 `12-17磨难` 或 `tough_12-15`。只填 `12-17` 对应标准难度。

- 接入费用尺时，选好 90 帧档后重新进关。ArkAxis 直接读取当期帧数 `totalFramesInCycle`，无需手填周期。90 帧周期可用 0～89，91 帧周期还可用 90。空条可能连续 3～4 帧同显。
- 使用画面识别时，配置 ArknightsGameData 后可读取关卡基础回费间隔和固定倍率。也可在「轴设置」填画面回费帧数，例如 `90`。画面格数与外部循环帧可能不同，请先在演习暂停时「读取游戏」核对。
- 两种方式都支持 1 倍速下的选人子弹时间。费用封顶、停止自然回费或局内改变回费速度时，无法保证按费用计时。

## 按名字部署

ArkLab 操作轴可直接用单位名部署。未指定卡位和头像时，执行器在部署前查找该名字的可用外观。仓库及发行包内置 2,160 张已关联名称的头像，包括 1,425 张干员及其皮肤、142 张召唤物和 593 张装置。可查阅[名称对照表](assets/avatars/manifest.json)。MAA 仍用于地图和基础模板。还可在「卡片管理 → 本机头像库」中给一个名字收录多个皮肤、召唤物或装置外观。

可选的本地提取工具需要已配置 MAA 和 ArkLab，并使用安装了 UnityPy、OpenCV 和 lz4 的 ArkLab Python 环境。在源码目录运行以下命令，替换路径为自己的安装路径。

```powershell
& "ArkLab目录\.venv\Scripts\python.exe" -X utf8 extract_avatars.py "包含 Arknights_Data 的游戏目录"
```

游戏更新后可重新提取。重启后优先使用本机与内置索引中较新的一份。本机额外提取的文件位于 `local/avatars`，手动收录的头像保存在 `config/portraits.json`，两者均不会自动打包。

内置头像来自《明日方舟》国服 PC 客户端，用于待部署区识别。游戏图片及相关名称的权利归各自权利人所有。ArkAxis 是非官方工具。

## 开发与打包

在 Windows 上用「启动.cmd」完成环境初始化、配置 MAA 资源并重启后，在项目根目录运行以下命令。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest
.\.venv\Scripts\python.exe -X utf8 make_release.py
```

部分回放测试需要本地演习截图、游戏数据或 ArkLab，缺少时会跳过。发行包生成在 `dist/ArkAxis.zip`，包含运行文件、内置头像与索引、文档、空路径配置和示例轴。
