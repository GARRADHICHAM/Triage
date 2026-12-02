"""Scripted stand-in for the LiteLLM router (no network)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

Reply = str | Exception | Callable[[list[dict[str, str]]], str]


def fake_response(
    text: str, *, model: str = "gemini-test", prompt: int = 12, completion: int = 5
) -> Any:
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion),
    )


@dataclass
class FakeRouter:
    """Replies in order; a callable reply receives the messages (e.g. to echo a template)."""

    replies: list[Reply]
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def acompletion(self, model: str, messages: list[Any], **kwargs: Any) -> Any:
        self.calls.append({"model": model, "messages": messages, **kwargs})
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        text = reply(messages) if callable(reply) else reply
        return fake_response(text)
