"""Tops up benchmark/pages/, which git ignores, to 10 new pages for each brand.

uv run python -m benchmark.collect
"""

import asyncio
import json
import random
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from brand_ranking.fetch import fetch_pages
from brand_ranking.search import find_pages
from brand_ranking.settings import Settings

HERE = Path(__file__).parent
# Nike needs more searches: the first live runs used most pages its own name finds.
SEARCHES = {
    "Nike": ("Nike", "Nike running", "Nike clothing"),
    "Aritzia": ("Aritzia",),
    "Apple": ("Apple",),
}
PAGES = 10
PER_SITE = 2
LENGTH = range(1_000, 15_000)  # characters: long enough to name products, short enough to check


async def main() -> None:
    settings = Settings()  # type: ignore[call-arg]  # values come from .env
    used = set((HERE / "used_urls.txt").read_text().split())
    now = datetime.now(UTC)
    (HERE / "pages").mkdir(exist_ok=True)
    async with httpx.AsyncClient() as http:
        for brand, searches in SEARCHES.items():
            path = HERE / "pages" / f"{brand.lower()}.json"
            chosen: dict[str, str] = json.loads(path.read_text()) if path.exists() else {}
            sites = Counter(urlsplit(url).netloc for url in chosen)
            for search in searches:
                if len(chosen) >= PAGES:
                    break
                hits, _ = await find_pages(http, settings, search, now)
                urls = sorted({h.url for h in hits} - used - chosen.keys())
                random.Random(search).shuffle(urls)
                pages = await fetch_pages(http, settings, urls[: PAGES * 5], now)
                for url in urls:
                    site = urlsplit(url).netloc
                    if len(chosen) == PAGES or url not in pages or sites[site] == PER_SITE:
                        continue
                    if len(pages[url].text) in LENGTH:
                        sites[site] += 1
                        chosen[url] = pages[url].text
            path.write_text(json.dumps(chosen, indent=1, ensure_ascii=False))
            print(brand, len(chosen), "pages")


if __name__ == "__main__":
    asyncio.run(main())
