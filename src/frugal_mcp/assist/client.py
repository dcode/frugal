"""Talks to OpenAI-compatible chat APIs."""

import asyncio
import json
import re
from collections.abc import AsyncIterable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import structlog

from frugal_mcp.config import AssistSettings, ModelSettings
from frugal_mcp.errors import AssistError

log = structlog.get_logger()

# Free models queue requests, so the first words can take a while.
TIMEOUT = httpx.Timeout(120, connect=15)

# How long to wait for the API key. A system keychain may be asking the user for permission.
KEY_WAIT = 60.0

# Pause before going through the models a second time.
RETRY_PAUSE = 3.0

# Some servers leave a reasoning model's thoughts in the answer.
_THOUGHTS = re.compile(r"^\s*<think(?:ing)?>.*?</think(?:ing)?>", re.DOTALL)


@dataclass(frozen=True, slots=True)
class Image:
    """A picture for a model to look at.

    Attributes:
        media_type: Such as ``image/png``.
        base64: The file, base64-encoded.
    """

    media_type: str
    base64: str


@dataclass(frozen=True, slots=True)
class Prompt:
    """One request to a model.

    Attributes:
        system: Instructions.
        text: The user message.
        images: Pictures that go with the text.
    """

    system: str
    text: str
    images: tuple[Image, ...] = ()


class ChatClient(Protocol):
    """Anything that can answer a prompt."""

    async def complete(self, prompt: Prompt) -> str:
        """Answer a prompt.

        Args:
            prompt: The request.

        Returns:
            The model's answer.

        Raises:
            AssistError: No model could answer.
        """
        ...


class OpenAiClient:
    """A `ChatClient` for OpenAI-compatible APIs that falls back from one model to the next."""

    def __init__(
        self,
        settings: AssistSettings,
        find_key: Callable[[], str | None],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create the client. Nothing is looked up or sent until the first prompt.

        Args:
            settings: The API and its models.
            find_key: Looks up the key for the API, if it needs one. It may block, and is called
                in a thread.
            transport: Replacement HTTP transport, used by tests.
        """
        self._models = settings.models
        self._find_key = find_key
        self._key_lookup: asyncio.Task[str | None] | None = None
        self._url = f"{str(settings.base_url).rstrip('/')}/chat/completions"
        self._slots = asyncio.Semaphore(settings.concurrency)
        self._http = httpx.AsyncClient(timeout=TIMEOUT, transport=transport)

    async def aclose(self) -> None:
        """Close the connections."""
        await self._http.aclose()

    async def complete(self, prompt: Prompt) -> str:
        """Answer a prompt with the first model that can.

        Args:
            prompt: The request.

        Returns:
            The model's answer.

        Raises:
            AssistError: Every model failed twice, or the API rejected the key.
        """
        models = [m for m in self._models if m.vision or not prompt.images]
        if not models:
            raise AssistError("No configured assist model accepts images.", retryable=False)
        failures: dict[str, str] = {}
        async with self._slots:
            for pause in (0.0, RETRY_PAUSE):
                await asyncio.sleep(pause)
                for model in models:
                    try:
                        return await self.ask_model(model, prompt)
                    except AssistError as exc:
                        if not exc.retryable:
                            raise
                        log.warning("assist model failed", model=model.name, error=str(exc))
                        failures[model.name] = str(exc)
        summary = "; ".join(f"{name}: {why}" for name, why in failures.items())
        raise AssistError(f"No assist model could answer. {summary}", retryable=True)

    async def ask_model(self, model: ModelSettings, prompt: Prompt) -> str:
        """Send a prompt to one model, once.

        Args:
            model: The model.
            prompt: The request.

        Returns:
            Its answer.

        Raises:
            AssistError: The model could not answer.
        """
        key = await self._key()
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        body = {
            "model": model.name,
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": _content(prompt)},
            ],
            "stream": True,
            **model.extra_body,
        }
        try:
            async with self._http.stream("POST", self._url, json=body, headers=headers) as response:
                if response.is_error:
                    raise self._rejection(response, await response.aread(), key)
                if "json" in response.headers.get("content-type", ""):
                    answer = _text_of([json.loads(await response.aread())])
                else:
                    answer = _text_of([event async for event in _events(response.aiter_lines())])
        except httpx.HTTPError as exc:
            raise AssistError(f"connection failed ({type(exc).__name__})", retryable=True) from exc
        except ValueError as exc:
            raise AssistError("the reply was not valid JSON", retryable=True) from exc
        answer = _THOUGHTS.sub("", answer).strip()
        if not answer:
            raise AssistError("the reply was empty", retryable=True)
        return answer

    async def _key(self) -> str | None:
        """Look up the API key once, however many prompts are waiting for it."""
        if self._key_lookup is None:
            self._key_lookup = asyncio.create_task(asyncio.to_thread(self._find_key))
        try:
            async with asyncio.timeout(KEY_WAIT):
                # Shielded, so that the next prompt can go on waiting for the same lookup instead
                # of making the keychain ask the user again.
                return await asyncio.shield(self._key_lookup)
        except TimeoutError as exc:
            raise AssistError(
                f"The system keychain did not hand over the API key within {KEY_WAIT:.0f} seconds. "
                "It is probably showing a prompt: ask the user to allow Python to read the key, "
                "then try again.",
                retryable=False,
            ) from exc

    def _rejection(self, response: httpx.Response, body: bytes, key: str | None) -> AssistError:
        if response.status_code in (401, 403):
            # The user may replace the key, or allow access to it, while the server runs.
            self._key_lookup = None
            problem = (
                "rejected the API key"
                if key
                else "wants an API key, and none was found or the system keychain refused access"
            )
            return AssistError(
                f"The assist API {problem} (HTTP {response.status_code}). "
                "The user can check it with: frugal-mcp doctor --ping",
                retryable=False,
            )
        detail = body.decode(errors="replace")[:300]
        # Some APIs quote the key they were sent.
        detail = detail.replace(key, "[key]") if key else detail
        return AssistError(f"HTTP {response.status_code} {detail}", retryable=True)


def _content(prompt: Prompt) -> str | list[dict[str, Any]]:
    if not prompt.images:
        return prompt.text
    pictures = [f"data:{image.media_type};base64,{image.base64}" for image in prompt.images]
    return [
        {"type": "text", "text": prompt.text},
        *({"type": "image_url", "image_url": {"url": picture}} for picture in pictures),
    ]


async def _events(lines: AsyncIterable[str]) -> AsyncIterable[dict[str, Any]]:
    """Decode server-sent events."""
    async for line in lines:
        data = line.removeprefix("data:").strip()
        if line.startswith("data:") and data != "[DONE]":
            yield json.loads(data)


def _text_of(events: Sequence[dict[str, Any]]) -> str:
    """Join the text of a streamed reply, or read that of a whole one."""
    parts = []
    for event in events:
        if error := event.get("error"):
            raise AssistError(f"the API reported: {str(error)[:300]}", retryable=True)
        for choice in event.get("choices") or []:
            message = choice.get("delta") or choice.get("message") or {}
            parts.append(message.get("content") or "")
            if choice.get("finish_reason") == "length":
                parts.append("\n[cut off at the assist model's output limit]")
    return "".join(parts)
