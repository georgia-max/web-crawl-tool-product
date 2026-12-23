from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from brand_ranking.llm import Haiku, ModelAccessError, ModelError


class Answer(BaseModel):
    n: int


class FakeClient:
    """Stands in for AsyncAnthropic: replies in order, raising any exception given."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []
        self.messages = self

    def stream(self, **request):
        self.calls.append(request)
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def get_final_message(self):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def reply(stop_reason="end_turn", n=1):
    return SimpleNamespace(stop_reason=stop_reason, parsed_output=Answer(n=n))


def status_error(kind, code, message="no"):
    response = httpx2.Response(code, request=httpx2.Request("POST", "https://api.anthropic.com"))
    return kind(message, response=response, body=None)


async def test_returns_parsed_output():
    client = FakeClient(reply(n=5))
    assert await Haiku(client, "claude-haiku-5-5")("sys", "hello", Answer) == Answer(n=5)
    assert client.calls[0]["model"] == "claude-haiku-5-5"
    assert client.calls[0]["messages"] == [{"role": "user", "content": "hello"}]


async def test_retries_once_when_reply_is_cut_off():
    client = FakeClient(reply("max_tokens"), reply())
    assert await Haiku(client, "m")("s", "u", Answer) == Answer(n=1)
    assert len(client.calls) == 2


async def test_raises_after_second_failure():
    client = FakeClient(status_error(anthropic.InternalServerError, 500), reply("refusal"))
    with pytest.raises(ModelError):
        await Haiku(client, "m")("s", "u", Answer)
    assert len(client.calls) == 2


@pytest.mark.parametrize(
    "error,reason",
    [
        (status_error(anthropic.AuthenticationError, 401), "Anthropic rejected the API key"),
        (status_error(anthropic.PermissionDeniedError, 403), "Anthropic rejected the API key"),
        (
            status_error(anthropic.BadRequestError, 400, "Your credit balance is too low"),
            "The Anthropic account is out of credits",
        ),
        (status_error(anthropic.NotFoundError, 404), "Anthropic does not know the model m"),
    ],
)
async def test_errors_that_hit_every_call_are_not_retried(error, reason):
    client = FakeClient(error)
    with pytest.raises(ModelAccessError, match=reason):
        await Haiku(client, "m")("s", "u", Answer)
    assert len(client.calls) == 1
