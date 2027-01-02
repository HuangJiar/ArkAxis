"""Re-evaluate the three user-provided tag charts against the installed CN MAA pool."""

import hashlib
import sys
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arkdot.appdata import ROOT, maa_path, maa_root
from arkdot.recruitment.pool import Recruitment

# The names here are a transcription of the charts, never an alternative recruitment pool.
FOUR = """
先锋+远程位 豆苗
先锋+治疗 桃金娘
近卫+减速 霜叶
减速+近战位 霜叶
减速+输出 霜叶/安比尔/梅
术师+减速 格雷伊
减速+群攻 格雷伊
狙击+减速 安比尔/梅/白雪
狙击+生存 杰西卡
生存+远程位 杰西卡
辅助+治疗 波登可
减速+治疗 波登可
输出+群攻 松果
特种
"""

FIVE = """
召唤+辅助 梅尔
召唤+控场 梅尔
辅助+控场 梅尔/格劳克斯
近卫+输出+群攻 断崖
近战位+输出+群攻 断崖
近卫+防护 星极
先锋+支援 凛冬/极境
先锋+控场 德克萨斯
位移+重装 可颂
位移+防护 可颂
生存+重装 火神
生存+防护 火神
输出+重装 火神
输出+防护 火神
防护+术师 蜜蜡
防护+远程位 蜜蜡
防护+群攻 蜜蜡
治疗+术师 夜魔
治疗+输出 夜魔
术师+输出+减速 夜魔
爆发+术师 莱恩哈特
爆发+群攻 莱恩哈特
爆发+远程位 莱恩哈特/守林人
爆发+狙击 守林人
削弱+群攻 陨星/慑砂
削弱+特种 槐琥
削弱+快速复活 槐琥
削弱+近战位 槐琥
控场+特种 红/卡夫卡
控场+快速复活 红/卡夫卡
控场+近战位 红/卡夫卡
减速+特种 食铁兽
减速+位移 食铁兽
输出+位移 崖心
特种+生存 狮蝎/绮良
辅助+削弱 初雪/巫恋
辅助+输出 真理
减速+控场 格劳克斯
辅助+生存 月禾
辅助+支援 月禾
支援+生存 月禾
"""

OTHER = """
召唤
辅助+支援+远程位
辅助+防护
辅助+近战位
辅助+爆发
医疗+支援
爆发+输出
削弱+狙击
输出+特种
远程位+费用回复
治疗+费用回复
控场+费用回复
支援+费用回复
"""


def compare(pool, chart, target):
    rows = []
    for line in chart.strip().splitlines():
        combo, _, names = line.partition(" ")
        tags = tuple(t if t in pool.names else t + "干员" for t in combo.split("+"))
        if any(tag not in pool.names for tag in tags):
            raise ValueError(f"资源库里缺少 {combo} 的词条，请检查。")
        operators = pool.candidates(tags)
        floor = min((o.stars for o in operators), default=None)
        eligible = {o.name for o in operators if o.stars == target}
        shown = set(names.split("/"))
        if not operators:
            result = "无匹配"
        elif not target:
            result = f"{floor}★"
        elif floor != target:
            result = f"**{floor}★，与图不同**"
        elif names and eligible != shown:
            result = f"{floor}★，同星名单有差异"
        else:
            result = f"{floor}★"
        groups = []
        for star in range(5, 2, -1):
            group = [o.name for o in operators if o.stars == star]
            if group:
                groups.append(f"{star}★ " + "、".join(group))
        rows.append(
            (combo.replace("+", " ＋ "), names.replace("/", "、") or "—", result, " / ".join(groups) or "—")
        )
    return rows


def report(path):
    pool = Recruitment.from_file(path)
    charts = [
        ("图一的四星组合", FOUR, 4),
        ("图二和图三的五星组合", FIVE, 5),
        ("单选、图中备注和补充组合", OTHER, None),
    ]
    blocks = [(title, compare(pool, chart, target)) for title, chart, target in charts]
    lines = [
        "# 三张公招速查图与本机 MAA 的核对结果",
        "",
        f"本次按本机国服招募库的 {len(pool.operators)} 个条目核对。按 9 小时、所选标签全部保留计算，普通组合只计 3～5 星。实战若掉标签，最低星级也可能下降。",
        "",
        "同一个组合在多处提到的干员已合并。职业名省略「干员」，快活写作快速复活，昵称统一换为正式名称。粉色按最低四星、黄色按最低五星检查。高于保底的候选另列，图片只写四星干员时不据此判错。",
        "",
        "## 需要注意的组合",
        "",
    ]
    diffs = [r for _, rows in blocks[:2] for r in rows if "差异" in r[2] or "不同" in r[2] or r[2] == "无匹配"]
    for combo, names, result, actual in sorted(diffs, key=lambda r: "差异" in r[2]):
        if result == "无匹配":
            lines.append(f"- **{combo}**　当前招募池无匹配干员。")
        elif "与图不同" in result:
            floor = result.strip("*").split("，")[0]
            lines.append(f"- **{combo}**　图中列出{names}。实际保底 {floor}，候选有 {actual}。")
        else:
            lines.append(f"- **{combo}**　保底星级相符。图中列出{names}，完整名单为 {actual}。")
    if not diffs:
        lines.append("本次未发现保底星级或同星名单差异。")
    moon = [("辅助干员", "支援", "远程位"), ("辅助干员", "生存"), ("支援", "生存")]
    if all({o.name for o in pool.candidates(tags)} == {"月禾"} for tags in moon):
        lines += [
            "",
            "想锁定月禾，可以在「辅助＋支援」上再选「远程位」。也可直接使用「辅助＋生存」或「支援＋生存」，具体名单见下表。",
        ]
    lines += [
        "",
        "「召唤单独记」只当作记忆提示，单选结果见下表。「辅助＋控场」在两张黄色图中分别提到了不同干员，不能从其中一张推断唯一人选。「医疗没有」按没有独有的保底组合理解，医疗仍可搭配本身就保底的标签。",
        "",
    ]
    for title, rows in blocks:
        lines += [
            f"## {title}",
            "",
            "| 词条 | 图中列出的干员 | 本机保底 | 全部候选 |",
            "| --- | --- | --- | --- |",
        ]
        lines.extend("| " + " | ".join(r) + " |" for r in rows)
        lines.append("")
    lines += [
        "## 数据来源",
        "",
        f"文件为 `resource/{path.name}`。SHA-256 为 `{hashlib.sha256(path.read_bytes()).hexdigest()}`。",
        "",
        "浮窗与本表共用同一候选筛选函数。更新 MAA 资源后，可在项目目录运行 `.venv\\Scripts\\python.exe -X utf8 tools/recruit_compare.py` 重新生成。本地 PRTS 库用于查战斗属性，不参与公招筛选。",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    source = maa_root(maa_path()) / "resource" / "recruitment.json"
    dest = ROOT / "docs" / "reports" / "公招核对.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(report(source), encoding="utf8")
    print(dest)
