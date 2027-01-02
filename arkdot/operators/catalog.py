"""Small offline index. No network access in the UI or the recorder."""

import json
import unicodedata
from functools import lru_cache

from arkdot.appdata import ROOT

FILE = ROOT / "data" / "prts_operators.json"


@lru_cache(maxsize=1)
def roster():
    try:
        data = json.loads(FILE.read_bytes())
        return {r["title"]: r for r in data["operators"]}, data["fetched"][:10]
    except (OSError, KeyError, ValueError, TypeError):
        return {}, ""


def normalize(name):
    text = unicodedata.normalize("NFKC", name.strip()).casefold()
    return "".join(text.split()).strip('“”"')


@lru_cache(maxsize=1)
def by_id():
    return {unit["id"]: title for title, unit in roster()[0].items()}


@lru_cache(maxsize=1)
def aliases():
    names = {}
    for title, unit in roster()[0].items():
        forms = [title, unit["id"]]
        if "(" in title:
            forms.append(title.partition("(")[0])
        for form in forms:
            names.setdefault(normalize(form), set()).add(title)
    # Unqualified names belong to the main form. Other forms stay distinct.
    result = {key: next(iter(v)) for key, v in names.items() if len(v) == 1}
    result.update({normalize(title): title for title in roster()[0]})
    if "阿米娅" in roster()[0]:
        result["阿米娅(术师)"] = "阿米娅"
    return result


def canonical(name):
    """Resolve a CN display name, a uniquely matching alias, or a game character ID."""
    return aliases().get(normalize(name), name)


def lookup(name):
    return roster()[0].get(canonical(name))


def rate_options():
    # A known talent does not mean that talent is currently active.
    return sorted(
        {
            entry["natural_rate_bonus_pct"]
            for unit in roster()[0].values()
            for entry in unit["talents"]
            if "natural_rate_bonus_pct" in entry
        }
    )


def cost_hint(name):
    unit = lookup(name)
    if not unit:
        return ""
    price = " → ".join(map(str, unit["cost"]))
    extra = (
        "  ·  影响自然回费"
        if "自然回费" in unit["affects"]
        else "  ·  可透支费用"
        if "费用下限" in unit["affects"]
        else ""
    )
    return f"基础 {price} 费  ·  再部署 {unit['redeploy']} 秒{extra}"


def talent_hint(talent):
    if "dp_floor" in talent:
        extra = (
            f"  ·  潜能 {talent['potential']} 后 {talent['dp_floor_potential']}"
            if "dp_floor_potential" in talent
            else ""
        )
        return f"费用下限 {talent['dp_floor']}{extra}"
    if "natural_rate_bonus_pct" in talent:
        return f"在场时自然回费 +{talent['natural_rate_bonus_pct']}%"
    return "、".join(talent.get("affects", []))


def search(needle="", mechanic="", profession="", stars=None):
    key = normalize(needle)
    for name, info in roster()[0].items():
        if mechanic and mechanic not in info["affects"]:
            continue
        if profession and info["profession"] != profession:
            continue
        if stars and info["stars"] != stars:
            continue
        if key:
            fields = [name, info["id"], info["en"], info["profession"], info["branch"], *info["tags"]]
            fields.extend(t["name"] for group in ("skills", "talents", "modules") for t in info[group])
            if key not in " ".join(normalize(field) for field in fields) and canonical(needle) != name:
                continue
        yield name
