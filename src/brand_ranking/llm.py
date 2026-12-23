import logging
from typing import Protocol

import anthropic
import httpx2
from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

MAX_TOKENS = 32_000


class ModelError(Exception):
    """No usable answer after one retry."""


class ModelAccessError(Exception):
    """Every call would fail, for the reason in the message, which users see."""


class Ask(Protocol):
    async def __call__[T: BaseModel](self, system: str, user: str, schema: type[T]) -> T: ...


def openrouter_client(
    key: str, http: httpx2.AsyncClient | None = None
) -> anthropic.AsyncAnthropic:
    """OpenRouter speaks Anthropic's Messages API."""
    return anthropic.AsyncAnthropic(
        base_url="https://openrouter.ai/api",
        auth_token=key,
        http_client=http,
    )


class Haiku:
    def __init__(self, client: anthropic.AsyncAnthropic, model: str) -> None:
        self._client = client
        self._model = model

    async def __call__[T: BaseModel](self, system: str, user: str, schema: type[T]) -> T:
        reason = ""
        for _ in range(2):
            try:
                async with self._client.messages.stream(
                    model=self._model,
                    max_tokens=MAX_TOKENS,
                    system=system,
                    messages=[{"role": "user", "content": user}],
                    output_format=schema,
                ) as stream:
                    message = await stream.get_final_message()
                if message.stop_reason == "end_turn" and message.parsed_output is not None:
                    return message.parsed_output
                reason = f"stopped with {message.stop_reason}"
            except anthropic.AuthenticationError as error:
                raise ModelAccessError("OpenRouter rejected the API key") from error
            except anthropic.PermissionDeniedError as error:
                raise ModelAccessError("OpenRouter refused access") from error
            except anthropic.NotFoundError as error:
                raise ModelAccessError(
                    f"OpenRouter does not know the model {self._model}"
                ) from error
            except (anthropic.APIError, ValidationError) as error:
                if isinstance(error, anthropic.APIStatusError) and error.status_code == 402:
                    raise ModelAccessError("The OpenRouter account is out of credits") from error
                reason = type(error).__name__
            log.warning("model call failed: %s", reason)
        raise ModelError(reason)
