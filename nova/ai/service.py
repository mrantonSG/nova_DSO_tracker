"""AI provider abstraction layer.

Provides a unified interface for multiple AI providers (Anthropic, OpenAI, Ollama).
"""

import logging

import requests
from flask import current_app

logger = logging.getLogger(__name__)


class AIServiceError(Exception):
    """Raised when an AI provider request fails."""
    pass


def get_ai_response(prompt: str, system: str = None, stream: bool = False, max_tokens: int = 4000, timeout: int = 120) -> str | object:
    """Get a response from the configured AI provider.

    Args:
        prompt: The user prompt to send to the AI.
        system: Optional system prompt for context/instructions.
        stream: If True, returns a generator yielding text chunks.
        max_tokens: Maximum tokens in the response (default: 4000).
        timeout: Request timeout in seconds (default: 120).

    Returns:
        If stream=False: The AI's response text.
        If stream=True: A generator yielding text chunks.

    Raises:
        AIServiceError: If the provider is unsupported or the request fails.
    """
    config = current_app.config
    provider = config.get("AI_PROVIDER", "").lower()
    api_key = config.get("AI_API_KEY")
    model = config.get("AI_MODEL")
    base_url = config.get("AI_BASE_URL")

    if provider == "anthropic":
        if stream:
            return _stream_anthropic(api_key, model, prompt, system, max_tokens, timeout)
        return _call_anthropic(api_key, model, prompt, system, max_tokens, timeout)
    elif provider == "openai":
        if stream:
            return _stream_openai(api_key, model, base_url, prompt, system, max_tokens, timeout)
        return _call_openai(api_key, model, base_url, prompt, system, max_tokens, timeout)
    elif provider == "openai-compatible":
        if not base_url:
            raise AIServiceError("AI_BASE_URL is required for openai-compatible provider")
        if stream:
            return _stream_openai(api_key, model, base_url, prompt, system, max_tokens, timeout)
        return _call_openai(api_key, model, base_url, prompt, system, max_tokens, timeout)
    elif provider == "ollama":
        if stream:
            return _stream_ollama(base_url, model, prompt, system, timeout)
        return _call_ollama(base_url, model, prompt, system, timeout)
    else:
        raise AIServiceError(f"Unsupported AI provider: {provider}")


def _no_text_error(stop_reason) -> AIServiceError:
    """The error for an Anthropic answer without any text, e.g. when thinking
    used up max_tokens or the request was refused."""
    return AIServiceError(f"The AI returned no text (stop reason: {stop_reason or 'unknown'}).")


def _call_anthropic(api_key: str, model: str, prompt: str, system: str = None, max_tokens: int = 1500, timeout: int = 120) -> str:
    """Call the Anthropic API."""
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=api_key)

        kwargs = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
            "timeout": timeout,
        }
        if system is not None:
            kwargs["system"] = system

        response = client.messages.create(**kwargs)
        # Newer models can put thinking blocks before the text.
        text = "".join(block.text for block in response.content if block.type == "text")
        if not text.strip():
            raise _no_text_error(response.stop_reason)
        return text
    except Exception as e:
        raise AIServiceError(str(e))


def _call_openai(api_key: str, model: str, base_url: str, prompt: str, system: str = None, max_tokens: int = 1500, timeout: int = 120) -> str:
    """Call the OpenAI API (or compatible endpoint)."""
    try:
        import openai

        kwargs = {"api_key": api_key, "timeout": timeout}
        if base_url:
            kwargs["base_url"] = base_url

        client = openai.OpenAI(**kwargs)

        messages = []
        if system is not None:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        response = client.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
        )
        content = response.choices[0].message.content
        message = response.choices[0].message
        finish_reason = response.choices[0].finish_reason

        if not content or finish_reason != "stop":
            reasoning = getattr(message, "reasoning_content", None)
            if reasoning is None:
                reasoning = getattr(message, "reasoning", None)
            if reasoning is None:
                reasoning = "N/A"

            usage = getattr(response, "usage", None)
            if usage is not None:
                prompt_tokens = getattr(usage, "prompt_tokens", "N/A")
                completion_tokens = getattr(usage, "completion_tokens", "N/A")
                completion_tokens_details = getattr(usage, "completion_tokens_details", None)
                reasoning_tokens = (
                    getattr(completion_tokens_details, "reasoning_tokens", "N/A")
                    if completion_tokens_details is not None else "N/A"
                )
                usage_str = (
                    f"prompt_tokens={prompt_tokens} completion_tokens={completion_tokens} "
                    f"reasoning_tokens={reasoning_tokens}"
                )
            else:
                usage_str = "N/A"

            logger.warning(
                "=== OpenAI response diagnostics ===\n"
                "finish_reason=%s\n"
                "content=%r\n"
                "reasoning=%r\n"
                "usage=%s\n"
                "====================================",
                finish_reason,
                content if content else "EMPTY",
                reasoning,
                usage_str,
            )
        return content
    except Exception as e:
        raise AIServiceError(str(e))


# Floor for non-streaming Ollama calls. With "stream": False Ollama sends nothing
# until the whole answer is generated, so the read timeout covers the entire
# generation, and a local model can easily need more than the 120 s default.
# Streaming calls keep the caller's timeout: there it applies per chunk.
OLLAMA_MIN_BLOCKING_TIMEOUT = 300


def _is_requests_timeout(e: Exception) -> bool:
    """True for a requests timeout, including a read timeout mid-stream, which
    requests re-raises from iter_content as ConnectionError(ReadTimeoutError)."""
    if isinstance(e, requests.exceptions.Timeout):
        return True
    if isinstance(e, requests.exceptions.ConnectionError):
        from urllib3.exceptions import ReadTimeoutError
        return any(isinstance(a, ReadTimeoutError) for a in e.args)
    return False


def _call_ollama(base_url: str, model: str, prompt: str, system: str = None, timeout: int = 120) -> str:
    """Call the Ollama API."""
    if not base_url:
        raise AIServiceError("AI_BASE_URL is required for Ollama provider")

    try:
        url = base_url.rstrip("/") + "/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
        }
        if system is not None:
            payload["system"] = system

        # max(): see OLLAMA_MIN_BLOCKING_TIMEOUT; this call blocks for the full answer.
        response = requests.post(url, json=payload, timeout=max(timeout, OLLAMA_MIN_BLOCKING_TIMEOUT))
        response.raise_for_status()
        return response.json()["response"]
    except Exception as e:
        if _is_requests_timeout(e):
            raise AIServiceError("Request timed out.")
        raise AIServiceError(str(e))


def _stream_anthropic(api_key: str, model: str, prompt: str, system: str = None, max_tokens: int = 1500, timeout: int = 120):
    """Stream response from the Anthropic API, yielding text chunks."""
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=api_key)

        kwargs = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
            "timeout": timeout,
        }
        if system is not None:
            kwargs["system"] = system

        has_text = False
        stop_reason = None
        with client.messages.create(**kwargs) as stream:
            for event in stream:
                if event.type == "content_block_delta":
                    # Thinking arrives as other delta types, which are skipped.
                    if event.delta.type == "text_delta":
                        has_text = has_text or bool(event.delta.text.strip())
                        yield event.delta.text
                elif event.type == "message_delta":
                    stop_reason = event.delta.stop_reason
        if not has_text:
            raise _no_text_error(stop_reason)
    except Exception as e:
        raise AIServiceError(str(e))


def _stream_openai(api_key: str, model: str, base_url: str, prompt: str, system: str = None, max_tokens: int = 1500, timeout: int = 120):
    """Stream response from the OpenAI API (or compatible endpoint), yielding text chunks."""
    try:
        import openai

        kwargs = {"api_key": api_key, "timeout": timeout}
        if base_url:
            kwargs["base_url"] = base_url

        client = openai.OpenAI(**kwargs)

        messages = []
        if system is not None:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        stream = client.chat.completions.create(
            model=model,
            messages=messages,
            stream=True,
            max_tokens=max_tokens,
        )
        for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content
    except Exception as e:
        raise AIServiceError(str(e))


def _stream_ollama(base_url: str, model: str, prompt: str, system: str = None, timeout: int = 120):
    """Stream response from the Ollama API, yielding text chunks."""
    if not base_url:
        raise AIServiceError("AI_BASE_URL is required for Ollama provider")

    try:
        url = base_url.rstrip("/") + "/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": True,
        }
        if system is not None:
            payload["system"] = system

        # Per-chunk timeout here, so the caller's value is used as-is.
        response = requests.post(url, json=payload, stream=True, timeout=timeout)
        response.raise_for_status()

        for line in response.iter_lines():
            if line:
                import json
                chunk = json.loads(line)
                if "response" in chunk:
                    yield chunk["response"]
    except Exception as e:
        if _is_requests_timeout(e):
            raise AIServiceError("Request timed out.")
        raise AIServiceError(str(e))
