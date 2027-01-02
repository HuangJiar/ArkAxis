"""Read-only batch importer for public PRTS operator facts. Never run during a battle."""

import argparse
import gzip
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SOURCE = "https://prts.wiki"
CATEGORY = "分类:干员"
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUTPUT = ROOT / "data" / "prts_operators.json"
USER_AGENT = "ArkDot/1.1 (local offline Arknights operator facts; MediaWiki API)"
SECTIONS = {"干员信息", "获得方式", "属性", "天赋", "潜能提升", "技能", "模组", "攻击范围"}


class Wiki:
    def __init__(self):
        self.last = 0.0

    def query(self, **params):
        query = dict(action="query", format="json", formatversion=2, maxlag=5, **params)
        request = Request(
            f"{SOURCE}/api.php?{urlencode(query)}",
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"},
        )
        for attempt in range(5):
            delay = max(0.0, self.last + 1.5 - time.monotonic())
            if delay:
                time.sleep(delay)
            self.last = time.monotonic()
            retry = 4 * 2**attempt
            try:
                with urlopen(request, timeout=45) as response:
                    data = response.read()
                    if response.headers.get("Content-Encoding", "") == "gzip":
                        data = gzip.decompress(data)
                    obj = json.loads(data)
                if "error" not in obj:
                    return obj
                if obj["error"]["code"] not in {"maxlag", "ratelimited", "readonly"}:
                    raise RuntimeError(obj["error"]["info"])
            except HTTPError as exc:
                if exc.code not in {429, 500, 502, 503, 504}:
                    raise
                wait = exc.headers.get("Retry-After", "")
                retry = max(retry, int(wait) if wait.isdigit() else 15)
            except (URLError, TimeoutError, json.JSONDecodeError, gzip.BadGzipFile):
                if attempt >= 4:
                    raise
            time.sleep(retry)
        raise RuntimeError("PRTS 暂时无法访问，已保留之前的资料。")

    def roster(self):
        pages = {}
        extra = {}
        while True:
            obj = self.query(
                list="categorymembers",
                cmtitle=CATEGORY,
                cmtype="page",
                cmnamespace=0,
                cmlimit=500,
                meta="siteinfo",
                siprop="rightsinfo",
                **extra,
            )
            pages.update({p["pageid"]: p["title"] for p in obj["query"]["categorymembers"]})
            if "continue" not in obj:
                return pages, obj["query"]["rightsinfo"]
            extra = obj["continue"]


def sections(text):
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    parts = re.split(r"^==([^=\n]+)==\s*$", text, flags=re.M)
    return {
        key.strip(): body for key, body in zip(parts[1::2], parts[2::2], strict=True) if key.strip() in SECTIONS
    }


def download(wiki, roster, cache=None):
    # Optional build cache only contains the requested combat sections, not voices or stories.
    done = {}
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
        for page_id, title in roster.items():
            path = cache / f"{page_id}.json"
            if path.is_file():
                page = json.loads(path.read_bytes())
                if page["title"] == title:
                    done[page_id] = page
    ids = sorted(set(roster) - done.keys())
    for start in range(0, len(ids), 32):
        batch = ids[start : start + 32]
        got = wiki.query(
            prop="revisions",
            rvprop="content|ids|timestamp",
            rvslots="main",
            pageids="|".join(map(str, batch)),
        )
        for page in got["query"]["pages"]:
            rev = page["revisions"][0]
            pid = page["pageid"]
            item = {
                "pageid": pid,
                "title": page["title"],
                "revision": rev["revid"],
                "updated": rev["timestamp"],
                "fields": sections(rev["slots"]["main"]["content"]),
            }
            done[pid] = item
            if cache:
                (cache / f"{pid}.json").write_text(json.dumps(item, ensure_ascii=False), encoding="utf8")
        print(f"PRTS    {len(done)} / {len(roster)}", flush=True)
    if done.keys() != roster.keys():
        raise ValueError(f"目录和正文数量不一致，缺少 {len(set(roster) - done.keys())} 个页面。")
    return [done[n] for n in roster]


def plain(text):
    """Unwrap presentation templates before extracting numbers. Never keep page prose."""

    def unwrap(match):
        k, *parts = match[1].split("|")
        if not parts:
            return k
        if k in {"术语", "color", "变动数值lite", "+", "-", "黑幕", "颜色"}:
            return parts[-1]
        return parts[0]

    for _ in range(7):
        if "{{" not in text:
            break
        text = re.sub(r"\{\{([^{}]+)\}\}", unwrap, text)
    text = re.sub(r"\[\[(?:[^]|]+\|)?([^]]+)]]", r"\1", text)
    return re.sub(r"<[^>]*>|'{2,}", "", text).strip()


def blocks(section, templates):
    starts = list(re.finditer(r"^\{\{(?:" + templates + r")\s*(?=\||\n)", section, re.M))
    for n, start in enumerate(starts):
        end = starts[n + 1].start() if n + 1 < len(starts) else len(section)
        part = section[start.start() : end]
        yield {k.strip(): v.strip() for k, v in re.findall(r"^\|([^=|\n]+)=(.*)$", part, re.M)}


def number(value):
    if not value:
        return None
    return int(value) if value.isdecimal() else float(value)


def impacts(text):
    """Mechanic tags only. Cost changes must never all be treated as natural regeneration."""
    hits = []
    for pattern, key in [
        ("费用.{0,4}(?:自然|回复速度|恢复速度)|自然回费", "自然回费"),
        ("费用下限", "费用下限"),
        ("(?:返还|退还|返还率).{0,12}费用|费用.{0,8}(?:返还|退还)", "返费"),
        ("获得.{0,9}费用|(?:回复|恢复).{0,10}费用|费用(?:获取|回复|恢复)(?!速度)", "获得费用"),
        ("消耗.{0,10}费用|费用.{0,6}(?:减少|降低|增加)|部署费用[+-]", "费用变化"),
        ("再部署|复活时间", "再部署"),
        ("技力.{0,8}(?:速度|回复|恢复)|(?:获得|回复|恢复).{0,9}技力|初始技力", "技力"),
    ]:
        if re.search(pattern, text):
            hits.append(key)
    return hits


def skill_data(fields):
    levels = []
    flags = set()
    for rank in [*map(str, range(1, 8)), "专精1", "专精2", "专精3"]:
        key = f"技能{rank}"
        if key + "描述" not in fields:
            continue
        desc = plain(fields[key + "描述"])
        flags.update(impacts(desc))
        # A single skill can also grant DP over time, on kill or per charge.
        # Keep the numeric observations separate, never apply them as an unconditional bonus.
        points = [int(v) for v in re.findall(r"(?:获得|回复|恢复)(?:总共)?(\d+)点(?:部署)?费用", desc)]
        points.extend(int(v) for v in re.findall(r"部署费用回复\+(\d+)", desc))
        levels.append([*(number(fields[key + s]) for s in ("初始", "消耗", "持续")), points])
    return {
        "name": plain(fields["技能名"]),
        "charge": fields.get("技能类型1", ""),
        "trigger": fields.get("技能类型2") or ("被动" if fields.get("技能类型1") == "被动" else ""),
        "levels": levels,
        "affects": sorted(flags),
    }


def talent_data(fields):
    variants = []
    for key, value in fields.items():
        if not re.fullmatch(r"(?:第一)?天赋\d+", key):
            continue
        condition = plain(fields[key + "条件"])
        item = {"name": plain(value), "condition": condition}
        for prefix in ("", "潜能增强_"):
            raw = fields.get(prefix + key + "效果")
            if not raw:
                continue
            text = plain(raw)
            flags = impacts(text)
            if flags:
                item["affects"] = sorted(set(flags) | set(item.get("affects", [])))
            lower = re.search(r"费用下限降低(\d+)", text)
            regen = re.search(r"费用的?自然回[复覆]速度\+(\d+)%", text)
            if lower or regen:
                field = "dp_floor" if lower else "natural_rate_bonus_pct"
                if prefix:
                    item["potential"] = fields.get("潜能增强", "")
                    field += "_potential"
                item[field] = -int(lower[1]) if lower else int(regen[1])
        variants.append(item)
    return variants


def module_data(fields):
    d = {"name": plain(fields["名称"]), "type": fields["类型"]}
    for field, code in [("部署费用", "cost"), ("再部署", "redeploy")]:
        amounts = [plain(fields.get(field + key, "")) for key in ("", "2", "3")]
        if any(amounts):
            d[code] = amounts
    tags = impacts(plain(" ".join(fields.get(k, "") for k in ("特性", "天赋2", "天赋3"))))
    if tags:
        d["affects"] = tags
    return d


def extract(doc):
    f = doc["fields"]
    info = next(blocks(f["干员信息"], "CharinfoV2"))
    attr = next(blocks(f["属性"], "属性"))
    potential = next(blocks(f["潜能提升"], "潜能提升"), {})
    modules = [module_data(b) for b in blocks(f.get("模组", ""), r"模组(?:/卫戍协议)?") if b.get("类型")]
    talents = [t for b in blocks(f["天赋"], "天赋列表3?") for t in talent_data(b)]
    skills = [skill_data(b) for b in blocks(f["技能"], "技能2?")]
    deltas = {}
    for key, text in potential.items():
        if not re.fullmatch(r"潜能[2-6]", key):
            continue
        for source, field in [("部署费用", "cost"), ("再部署时间", "redeploy")]:
            match = re.search(source + r"([+-]\d+)", plain(text))
            if match:
                deltas.setdefault(key[-1], {})[field] = int(match[1])
    flags = set(impacts(plain(info["特性"])))
    for record in talents + skills + modules:
        flags.update(record.get("affects", []))
    return {
        "id": info["干员id"],
        "title": doc["title"],
        "name": info["干员名"],
        "en": info.get("干员外文名", ""),
        "revision": doc["revision"],
        "updated": doc["updated"],
        "stars": int(info["稀有度"]) + 1,
        "profession": info["职业"],
        "branch": info["分支"],
        "position": info["位置"],
        "tags": info["标签"].split(),
        "cost": list(map(int, attr["部署费用"].split("→"))),
        "redeploy": number(attr["再部署"].rstrip("s")),
        "interval": attr["攻击速度"],
        "block": attr["阻挡数"],
        "potentials": deltas,
        "talents": talents,
        "skills": skills,
        "modules": modules,
        "affects": sorted(flags),
    }


def build(docs, rights, date):
    rows = []
    for doc in docs:
        try:
            rows.append(extract(doc))
        except (KeyError, ValueError, StopIteration) as exc:
            raise ValueError(f"{doc['title']} 的资料结构有变动，请核对字段 {exc}") from exc
    if len(rows) < 400 or len(set(op["id"] for op in rows)) != len(rows):
        raise ValueError("干员目录不完整或 ID 有重复，已保留旧版。")
    for op in rows:
        if not op["id"].startswith("char_") or not 1 <= op["stars"] <= 6 or not op["cost"]:
            raise ValueError(f"{op['title']} 的干员属性不完整")
        if any(len(sk["levels"]) not in (7, 10) for sk in op["skills"]):
            raise ValueError(f"{op['title']} 的技能数据不完整")
    result = {
        "schema": 1,
        "source": SOURCE + "/w/" + CATEGORY,
        "authors": "PRTS Wiki 各页面贡献者",
        "license": rights,
        "revisions": SOURCE + "/w/Special:PermanentLink/{revision}",
        "changes": "战斗参数摘录、格式转换与机制分类",
        "fetched": date,
        "level_columns": ["初始技力", "消耗技力", "持续秒数", "描述中直接获得的费用数值（不累计）"],
        "operators": rows,
    }
    from arkdot.appdata import save_json

    save_json(OUTPUT, result)
    print(f"{len(rows)} 名干员 / {sum(len(op['skills']) for op in rows)} 个技能    {OUTPUT}")


def main():
    parser = argparse.ArgumentParser(description="从 PRTS 批量更新干员离线资料")
    parser.add_argument("--offline-cache", type=Path, help="仅从已有构建缓存重建，不访问网络")
    args = parser.parse_args()
    if args.offline_cache:
        roster, rights, date = json.loads((args.offline_cache / "roster.json").read_bytes())
        docs = [json.loads((args.offline_cache / f"{pid}.json").read_bytes()) for pid in roster]
    else:
        wiki = Wiki()
        roster, rights = wiki.roster()
        docs = download(wiki, roster)
        date = datetime.now(UTC).isoformat(timespec="seconds")
    build(docs, rights, date)


if __name__ == "__main__":
    main()
