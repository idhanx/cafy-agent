"""One small LLM client for every AI feature.

``LLM_PROVIDER`` selects ``ollama`` (local), ``groq`` (hosted) or ``none``. Unset means: a reachable local
Ollama first, then Groq if ``GROQ_API_KEY`` is set, otherwise AI features are off.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
DEFAULT_OLLAMA_MODEL = "qwen3:4b"
OLLAMA_TIMEOUT = (3, 180)  # local models on a laptop are much slower than a hosted API
_PROBE_TTL = 30.0
_probe: Dict[str, Any] = {"at": 0.0, "url": None, "up": False}


class LLMError(RuntimeError):
    """The model could not be reached or returned something unusable."""


@dataclass(frozen=True)
class LLMReply:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


def _groq_key() -> Optional[str]:
    return os.getenv("groq_api_key") or os.getenv("GROQ_API_KEY")


def _ollama_url() -> str:
    return (os.getenv("OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")


def _ollama_up() -> bool:
    if os.getenv("VERCEL"):
        return False
    url, now = _ollama_url(), time.monotonic()
    if _probe["url"] != url or now - _probe["at"] > _PROBE_TTL:
        try:
            up = requests.get(f"{url}/api/tags", timeout=1).status_code == 200
        except requests.RequestException:
            up = False
        _probe.update(at=now, url=url, up=up)
    return _probe["up"]


def provider() -> Optional[str]:
    """The provider to use, or None when AI is not available."""
    chosen = (os.getenv("LLM_PROVIDER") or "").strip().lower()
    if chosen == "ollama":
        return "ollama"
    if chosen == "groq":
        return "groq" if _groq_key() else None
    if chosen == "none":
        return None
    if _ollama_up():
        return "ollama"
    return "groq" if _groq_key() else None


def chat(
    messages: List[Dict[str, str]],
    *,
    schema: Optional[Dict[str, Any]] = None,
    json_mode: bool = False,
    temperature: float = 0.2,
    max_tokens: int = 800,
    timeout: Any = (5, 30),
) -> LLMReply:
    """One chat completion. ``schema`` (JSON Schema) constrains Ollama output; Groq gets plain JSON mode."""
    name = provider()
    if not name:
        raise LLMError("No AI provider is configured. Start Ollama or set GROQ_API_KEY.")
    started = time.perf_counter()
    try:
        if name == "ollama":
            model = os.getenv("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL
            body: Dict[str, Any] = {
                "model": model, "messages": messages, "stream": False, "think": False,
                "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": 8192},
            }
            if schema or json_mode:
                body["format"] = schema or "json"
            response = requests.post(f"{_ollama_url()}/api/chat", json=body, timeout=OLLAMA_TIMEOUT)
        else:
            model = os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL
            body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
            if schema or json_mode:
                body["response_format"] = {"type": "json_object"}
            response = requests.post(GROQ_URL, headers={"Authorization": f"Bearer {_groq_key()}"}, json=body, timeout=timeout)
    except requests.RequestException as err:
        raise LLMError("The AI service is temporarily unreachable.") from err
    if response.status_code != 200:
        raise LLMError(f"The AI service returned HTTP {response.status_code}.")
    try:
        data = response.json()
        if name == "ollama":
            text = data["message"]["content"]
            used_in, used_out = data.get("prompt_eval_count", 0), data.get("eval_count", 0)
        else:
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            used_in, used_out = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as err:
        raise LLMError("The AI service returned an invalid response.") from err
    if not isinstance(text, str) or not text.strip():
        raise LLMError("The AI service returned an empty response.")
    return LLMReply(text.strip(), name, model, int(used_in or 0), int(used_out or 0), time.perf_counter() - started)
