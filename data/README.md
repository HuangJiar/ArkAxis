# PRTS 干员离线资料

[prts_operators.json](prts_operators.json) 是从 [PRTS「分类：干员」](https://prts.wiki/w/分类:干员) 的正文页面提取的战斗参数。2027 年 1 月 1 日的快照包含 473 个不重复的干员 ID、1,035 个技能、10,275 条技能等级数据和 526 条非基础模组记录。不同形态和集成战略条目按来源分开保留。条目数量不等于公招人数。

资料来源为 PRTS Wiki 各页面贡献者。根据站点 `rightsinfo`，整理后的资料按 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans) 提供。变更包括选取字段、去除模板、规范数值并添加机制分类。原始游戏内容归各权利人所有。数据文件保留每页的 `title`、`revision` 和 `updated`，用 [PRTS 固定版本链接](https://prts.wiki/w/Special:PermanentLink/) 加上 revision 数字可定位提取版本。助手中的「PRTS 原页」会打开对应版本。

## 字段约定

- `operators` 中每条按 `id` 区分。职业、分支、星级、位置和标签用来查找干员。游戏窗口上的名称匹配依然使用本机头像索引。
- `cost` 按 PRTS 展示顺序保留基础部署费用的变动值，重复的相邻精英阶段可能合并。不能把数组下标直接当作精英等级。`redeploy` 为基础再部署秒数。`potentials` 仅收录影响费用或再部署的潜能变化。模组、关卡和部署次数也会影响实际消耗。
- `skills[].levels` 按等级 1～7、专精一～三排序。每项为初始技力、所需技力、持续秒数、描述中可提取的回费数值列表。空值表示来源中未填写。数值可能按击杀、触发次数或持续时间分段生效，不能直接求和。随机区间和复杂条件需查原页。
- `talents` 保存名称、条件和相关机制。自然回费加成和费用下限单独存放，包括[可露希尔](https://prts.wiki/w/可露希尔)的模组与潜能差异、[忍冬](https://prts.wiki/w/忍冬)的在场加成。负费半速依据 [部署费用机制](https://prts.wiki/w/部署费用#负数当前费用)。
- `modules` 保存模组名、类型和影响费用或再部署的字段。`affects` 是依据页面文字整理的筛选标签，仅用于提示，不自动触发技能或修改计时器。

## 更新

在项目根目录运行 `.\.venv\Scripts\python.exe -X utf8 tools/prts_sync.py`。工具使用 MediaWiki 公开接口分批读取，等待每次请求间隔，校验后原子替换资料。更新失败时保留旧库，重启助手读取新版。正常查询和录制均离线运行。
