"""Read the local MAA recruitment pool and rank nine-hour combinations."""

import json
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

TOP_OPERATOR = "高级资深干员"


@dataclass(frozen=True)
class Operator:
    name: str
    stars: int
    tags: frozenset[str]


@dataclass(frozen=True)
class Recommendation:
    tags: tuple[str, ...]
    operators: tuple[Operator, ...]

    @property
    def stars(self) -> int:
        return self.operators[-1].stars


@dataclass
class Recruitment:
    names: dict[str, str]
    operators: tuple[Operator, ...]

    @classmethod
    def from_file(cls, path: Path) -> "Recruitment":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        operators = [Operator(row["name"], row["rarity"], frozenset(row["tags"])) for row in data["operators"]]
        used_tags = {tag for operator in operators for tag in operator.tags}
        return cls(
            {tag: data["tags"][tag] for tag in used_tags},
            tuple(sorted(operators, key=lambda op: -op.stars)),
        )

    def candidates(self, tags: tuple[str, ...]) -> tuple[Operator, ...]:
        """Nine-hour pool for one precise choice, assuming every tag sticks."""
        required = frozenset(tags)
        ceiling = 6 if TOP_OPERATOR in required else 5
        return tuple(op for op in self.operators if 3 <= op.stars <= ceiling and required <= op.tags)

    def best(self, tags: tuple[str, ...]) -> list[Recommendation]:
        if len(tags) != 5 or len(set(tags)) != 5 or not set(tags) <= self.names.keys():
            raise ValueError("请先识别完整的 5 个公招词条。")

        results = []
        for count in range(1, 4):
            for choice in combinations(tags, count):
                eligible = self.candidates(choice)
                if eligible:
                    results.append(Recommendation(choice, eligible))

        if not results:
            fallback = self.candidates(())
            return [Recommendation((), fallback)] if fallback else []

        highest = max(result.stars for result in results)
        return [result for result in results if result.stars == highest]
