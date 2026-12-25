"""Anthropic answers with thinking blocks or without text, on a mocked client."""

import anthropic
import pytest
from anthropic.types import (
    Message, RawContentBlockDeltaEvent, RawMessageDeltaEvent,
    SignatureDelta, TextBlock, TextDelta, ThinkingBlock, ThinkingDelta,
)

from nova import app
from nova.ai import service
from nova.ai.service import AIServiceError

THINKING = ThinkingBlock(type="thinking", thinking="", signature="sig")


def _text(text):
    return TextBlock(type="text", text=text)


def _message(*blocks, stop_reason="end_turn"):
    return Message(id="msg_1", type="message", role="assistant", model="test-model",
                   content=list(blocks), stop_reason=stop_reason,
                   usage={"input_tokens": 1, "output_tokens": 1})


def _delta(delta):
    return RawContentBlockDeltaEvent(type="content_block_delta", index=0, delta=delta)


def _text_delta(text):
    return _delta(TextDelta(type="text_delta", text=text))


def _end(stop_reason="end_turn"):
    return RawMessageDeltaEvent(type="message_delta", delta={"stop_reason": stop_reason},
                                usage={"output_tokens": 1})


THINKING_DELTAS = [
    _delta(ThinkingDelta(type="thinking_delta", thinking="hidden")),
    _delta(SignatureDelta(type="signature_delta", signature="sig")),
]


class _Stream:
    def __init__(self, events):
        self._events = events

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self._events)


@pytest.fixture
def fake_client(monkeypatch):
    """Replaces the client; set `answer` to what messages.create returns."""
    class Fake:
        answer = None
        calls = []

        def __init__(self, **kwargs):
            self.messages = self

        def create(self, **kwargs):
            Fake.calls.append(kwargs)
            return Fake.answer

    monkeypatch.setattr(anthropic, "Anthropic", Fake)
    monkeypatch.setitem(app.config, "AI_PROVIDER", "anthropic")
    monkeypatch.setitem(app.config, "AI_MODEL", "test-model")
    monkeypatch.setitem(app.config, "AI_API_KEY", "test")
    return Fake


def _ask(**kwargs):
    with app.app_context():
        answer = service.get_ai_response("hi", **kwargs)
        return list(answer) if kwargs.get("stream") else answer


def test_text_only(fake_client):
    fake_client.answer = _message(_text("Hello"))
    assert _ask(system="sys", max_tokens=20000, timeout=300) == "Hello"
    assert fake_client.calls[-1] == {
        "model": "test-model", "max_tokens": 20000, "timeout": 300, "system": "sys",
        "messages": [{"role": "user", "content": "hi"}],
    }


def test_thinking_block_first_and_several_text_blocks(fake_client):
    fake_client.answer = _message(THINKING, _text("Hello "), THINKING, _text("world"))
    assert _ask() == "Hello world"


@pytest.mark.parametrize("blocks, stop_reason", [
    ([THINKING], "max_tokens"),
    ([], "refusal"),
    ([_text(" \n")], "end_turn"),
])
def test_no_text_raises(fake_client, blocks, stop_reason):
    fake_client.answer = _message(*blocks, stop_reason=stop_reason)
    with pytest.raises(AIServiceError) as exc:
        _ask()
    assert str(exc.value) == f"The AI returned no text (stop reason: {stop_reason})."


def test_stream_text_only(fake_client):
    fake_client.answer = _Stream([_text_delta("Hel"), _text_delta("lo"), _end()])
    assert _ask(stream=True) == ["Hel", "lo"]


def test_stream_skips_thinking(fake_client):
    fake_client.answer = _Stream([*THINKING_DELTAS, _text_delta("Hello"), _end()])
    assert _ask(stream=True) == ["Hello"]


def test_stream_without_text_raises(fake_client):
    fake_client.answer = _Stream([*THINKING_DELTAS, _end("max_tokens")])
    with pytest.raises(AIServiceError) as exc:
        _ask(stream=True)
    assert str(exc.value) == "The AI returned no text (stop reason: max_tokens)."
