import logging
from typing import Protocol

import anthropic
from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

MAX_TOKENS = 32_000


class ModelError(Exception):
    """No usable answer after one retry."""


class ModelAccessError(Exception):
    """The API key was rejected, so every call would fail."""


class Ask(Protocol):
    async def __call__[T: BaseModel](self, system: str, user: str, schema: type[T]) -> T: ...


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
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
                raise ModelAccessError from error
            except (anthropic.APIError, ValidationError) as error:
                reason = type(error).__name__
            log.warning("model call failed: %s", reason)
        raise ModelError(reason)
