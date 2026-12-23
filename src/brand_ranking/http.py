import asyncio
import re
from typing import Any

import httpx

RETRY_WAIT_S = 1.0
TIMEOUT_S = 30.0

_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")  # NUL and broken Unicode


def _clean(value: Any) -> Any:
    """Web pages can hold characters that Postgres and Anthropic do not accept."""
    if isinstance(value, str):
        return _UNSTORABLE.sub("", value)
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    return value


async def post_json(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], body: dict[str, Any]
) -> dict[str, Any]:
    """Raises httpx.HTTPError or ValueError. Retries once on 429, 5xx or a connection error."""
    for last_try in (False, True):
        try:
            response = await client.post(url, headers=headers, json=body, timeout=TIMEOUT_S)
            if last_try or not (response.status_code == 429 or response.status_code >= 500):
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    raise ValueError("reply is not a JSON object")
                return {k: _clean(v) for k, v in data.items()}
        except httpx.TransportError:
            if last_try:
                raise
        await asyncio.sleep(RETRY_WAIT_S)
    raise AssertionError("unreachable")
