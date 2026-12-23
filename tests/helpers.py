import json
from datetime import UTC, datetime

import httpx

from brand_ranking.settings import Settings

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)


def make_settings(**changes):
    values = {
        "serper_api_key": "s",
        "exa_api_key": "e",
        "openrouter_api_key": "o",
        "database_url": "unused",
    }
    return Settings(_env_file=None, **(values | changes))


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def body(request):
    return json.loads(request.content)
