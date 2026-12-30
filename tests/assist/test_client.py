"""Tests for the chat API client."""

import asyncio
import json
import threading

import httpx
import pytest

from frugal_mcp.assist.client import Image, OpenAiClient, Prompt
from frugal_mcp.config import AssistSettings
from frugal_mcp.errors import AssistError
from tests.conftest import FakeChatApi, sse

PROMPT = Prompt("system", "question")


async def test_streams_an_answer(client: OpenAiClient, chat_api: FakeChatApi) -> None:
    chat_api.reply = lambda body: sse("Hel", "lo")
    assert await client.complete(PROMPT) == "Hello"
    assert chat_api.requests == [
        {
            "model": "large",
            "messages": [
                {"role": "system", "content": "system"},
                {"role": "user", "content": "question"},
            ],
            "stream": True,
        }
    ]
    assert chat_api.headers[0]["authorization"] == "Bearer the-key"
    await client.aclose()


async def test_servers_without_keys(settings: AssistSettings, chat_api: FakeChatApi) -> None:
    await OpenAiClient(settings, lambda: None, chat_api.transport).complete(PROMPT)
    assert "authorization" not in chat_api.headers[0]


async def test_servers_that_do_not_stream(client: OpenAiClient, chat_api: FakeChatApi) -> None:
    body = {"choices": [{"message": {"content": "whole"}, "finish_reason": "stop"}]}
    chat_api.reply = lambda _: httpx.Response(200, json=body)
    assert await client.complete(PROMPT) == "whole"


async def test_thoughts_are_removed(client: OpenAiClient, chat_api: FakeChatApi) -> None:
    chat_api.reply = lambda body: sse("<think>hm\n</think>\n", "answer")
    assert await client.complete(PROMPT) == "answer"


async def test_a_cut_off_answer_says_so(client: OpenAiClient, chat_api: FakeChatApi) -> None:
    chat_api.reply = lambda body: sse("half an ans", finish="length")
    assert "output limit]" in await client.complete(PROMPT)


async def test_pictures_go_to_a_model_that_sees(
    client: OpenAiClient, chat_api: FakeChatApi
) -> None:
    await client.complete(Prompt("s", "what is it", (Image("image/png", "QUJD"),)))
    assert chat_api.requests[0]["messages"][1]["content"] == [
        {"type": "text", "text": "what is it"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
    ]


async def test_no_model_sees(settings: AssistSettings, chat_api: FakeChatApi) -> None:
    blind = settings.model_copy(update={"models": settings.models[1:]})
    client = OpenAiClient(blind, lambda: None, chat_api.transport)
    with pytest.raises(AssistError, match="accepts images"):
        await client.complete(Prompt("s", "q", (Image("image/png", ""),)))


async def test_next_model_takes_over(client: OpenAiClient, chat_api: FakeChatApi) -> None:
    chat_api.reply = lambda body: httpx.Response(429) if body["model"] == "large" else sse("ok")
    assert await client.complete(PROMPT) == "ok"
    assert chat_api.requests[-1]["temperature"] == 0


def _refuse(_: object) -> httpx.Response:
    raise httpx.ConnectError("no route to secret-host")


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (lambda _: httpx.Response(500, text="oops the-key"), r"large: HTTP 500 oops \[key\]"),
        (_refuse, r"connection failed \(ConnectError\)"),
        (lambda _: sse(), "the reply was empty"),
        (lambda _: httpx.Response(200, text="data: {oops"), "not valid JSON"),
        (
            lambda _: httpx.Response(200, text=f"data: {json.dumps({'error': 'overloaded'})}"),
            "the API reported: overloaded",
        ),
    ],
)
async def test_every_model_is_tried_twice(
    client: OpenAiClient, chat_api: FakeChatApi, reply: object, message: str
) -> None:
    chat_api.reply = reply  # ty: ignore[invalid-assignment] - a table of handlers
    with pytest.raises(AssistError, match=message):
        await client.complete(PROMPT)
    assert [request["model"] for request in chat_api.requests] == ["large", "small"] * 2


async def test_a_server_without_a_key_shows_errors_as_they_are(
    settings: AssistSettings, chat_api: FakeChatApi
) -> None:
    chat_api.reply = lambda _: httpx.Response(404, text="no such model")
    with pytest.raises(AssistError, match="no such model"):
        await OpenAiClient(settings, lambda: None, chat_api.transport).complete(PROMPT)


async def test_the_key_is_looked_up_once_and_not_before_it_is_needed(
    settings: AssistSettings, chat_api: FakeChatApi
) -> None:
    lookups: list[int] = []

    def find_key() -> str:
        lookups.append(threading.get_ident())
        return "k"

    client = OpenAiClient(settings, find_key, chat_api.transport)
    assert lookups == []
    await asyncio.gather(client.complete(PROMPT), client.complete(PROMPT))
    assert len(lookups) == 1
    assert lookups != [threading.get_ident()], "a keychain prompt would stop the whole server"


async def test_a_keychain_that_waits_for_the_user(
    settings: AssistSettings, chat_api: FakeChatApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    allowed = threading.Event()
    prompts: list[str] = []

    def find_key() -> str:
        prompts.append("may Python read this?")
        allowed.wait(10)
        return "k"

    client = OpenAiClient(settings, find_key, chat_api.transport)
    monkeypatch.setattr("frugal_mcp.assist.client.KEY_WAIT", 0.01)
    with pytest.raises(AssistError, match="ask the user to allow Python"):
        await client.complete(PROMPT)
    assert chat_api.requests == []
    monkeypatch.setattr("frugal_mcp.assist.client.KEY_WAIT", 10)
    allowed.set()
    await client.complete(PROMPT)
    assert chat_api.headers[0]["authorization"] == "Bearer k"
    assert len(prompts) == 1


async def test_a_key_that_is_fixed_while_the_server_runs(
    settings: AssistSettings, chat_api: FakeChatApi
) -> None:
    keys = iter([None, "old", "new"])
    client = OpenAiClient(settings, lambda: next(keys), chat_api.transport)
    chat_api.reply = lambda _: httpx.Response(401)
    with pytest.raises(AssistError, match="none was found or the system keychain refused"):
        await client.complete(PROMPT)
    with pytest.raises(AssistError, match="rejected the API key"):
        await client.complete(PROMPT)
    chat_api.reply = lambda _: sse("ok")
    assert await client.complete(PROMPT) == "ok"
    assert chat_api.headers[-1]["authorization"] == "Bearer new"


async def test_a_rejected_key_ends_it_at_once(client: OpenAiClient, chat_api: FakeChatApi) -> None:
    chat_api.reply = lambda _: httpx.Response(401)
    with pytest.raises(AssistError, match="rejected the API key"):
        await client.complete(PROMPT)
    assert len(chat_api.requests) == 1
