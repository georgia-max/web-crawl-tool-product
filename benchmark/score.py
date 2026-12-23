"""Compares what the system returns with the hand-checked answers.

uv run python -m benchmark.score            reads the 30 saved pages with Haiku (about $0.05)
uv run python -m benchmark.score --saved    scores the last run again, without any calls
"""

import asyncio
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from brand_ranking.extract import Item, read_page
from brand_ranking.llm import Ask, Haiku, ModelError, openrouter_client
from brand_ranking.match import match_names
from brand_ranking.names import name_key
from brand_ranking.settings import Settings

HERE = Path(__file__).parent
BRANDS = ("nike", "aritzia", "apple")
TARGET = 0.9

Returned = dict[str, list[tuple[str, str]]]  # page URL to (product line, name on the page)


class AnswerLine(BaseModel):
    name: str
    spellings: list[str] = []


class Answers(BaseModel):
    brand: str
    lines: list[AnswerLine]
    pages: dict[str, list[str]]


@dataclass(frozen=True)
class Score:
    expected: int  # page and line pairs in the answers
    found: int
    returned: int  # page and line pairs from the system
    correct: int


def answer_for_line(answers: Answers, returned: Returned) -> dict[str, str]:
    """The answer each returned line stands for. One answer has one line: the most mentioned."""
    by_key = {
        name_key(text, answers.brand): line.name
        for line in answers.lines
        for text in (line.name, *line.spellings)
    }
    pages = Counter(line for pairs in returned.values() for line in {p[0] for p in pairs})
    names: dict[str, list[str]] = {}
    for pairs in returned.values():
        for line, name in pairs:
            names.setdefault(line, [line]).append(name)
    result: dict[str, str] = {}
    taken: set[str] = set()
    for line, _ in sorted(pages.items(), key=lambda x: (-x[1], x[0])):
        keys = (name_key(n, answers.brand) for n in names[line])
        answer = next((by_key[k] for k in keys if k in by_key), None)
        if answer and answer not in taken:
            taken.add(answer)
            result[line] = answer
    return result


def score(answers: Answers, returned: Returned) -> Score:
    answer_of = answer_for_line(answers, returned)
    expected = {(url, line) for url, lines in answers.pages.items() for line in lines}
    pairs = {(url, line) for url, items in returned.items() for line, _ in items}
    correct = {(u, answer_of[li]) for u, li in pairs if li in answer_of} & expected
    return Score(len(expected), len(correct), len(pairs), len(correct))


def mistakes(answers: Answers, returned: Returned) -> list[str]:
    answer_of = answer_for_line(answers, returned)
    out = []
    for url, expected in answers.pages.items():
        pairs = returned.get(url, [])
        got = {answer_of[line] for line, _ in pairs if line in answer_of}
        out += [f"missed  {name}  {url}" for name in expected if name not in got]
        out += [
            f"wrong   {name} (line: {line})  {url}"
            for line, name in pairs
            if answer_of.get(line) not in expected
        ]
    return out


async def read_brand(ask: Ask, answers: Answers, texts: dict[str, str]) -> Returned:
    """The real read, check and match steps, starting with no known names."""
    limit = asyncio.Semaphore(10)

    async def one(url: str) -> tuple[str, list[Item]]:
        async with limit:
            try:
                return url, await read_page(ask, answers.brand, texts[url])
            except ModelError:
                print(f"could not read {url}")
                return url, []

    items = dict(await asyncio.gather(*(one(url) for url in answers.pages)))
    names = {i.key: i.name for page in items.values() for i in page}
    lines = await match_names(ask, answers.brand, names, [])
    return {url: [(lines[i.key].name, i.name) for i in page] for url, page in items.items()}


async def main() -> None:
    saved = HERE / "pages" / "last_run.json"
    answers = {
        b: Answers.model_validate_json((HERE / "answers" / f"{b}.json").read_text())
        for b in BRANDS
    }
    if "--saved" in sys.argv:
        runs: dict[str, Returned] = json.loads(saved.read_text())
    else:
        settings = Settings()  # type: ignore[call-arg]  # values come from .env
        async with openrouter_client(settings.openrouter_api_key.get_secret_value()) as client:
            ask = Haiku(client, settings.model)
            done = await asyncio.gather(
                *(
                    read_brand(
                        ask, answers[b], json.loads((HERE / "pages" / f"{b}.json").read_text())
                    )
                    for b in BRANDS
                )
            )
        runs = dict(zip(BRANDS, done, strict=True))
        saved.write_text(json.dumps(runs, indent=1))
        print(f"{settings.extractor}")
    for b in BRANDS:
        s = score(answers[b], runs[b])
        found, correct = s.found / (s.expected or 1), s.correct / (s.returned or 1)
        passed = "meets" if min(found, correct) >= TARGET else "MISSES"
        print(
            f"\n{answers[b].brand}: found {found:.0%} ({s.found}/{s.expected}),"
            f" correct {correct:.0%} ({s.correct}/{s.returned}), {passed} the 90% target"
        )
        print("\n".join(mistakes(answers[b], runs[b])))


if __name__ == "__main__":
    asyncio.run(main())
