"""One small LLM client for every AI feature.

``LLM_PROVIDER`` selects ``ollama`` (local), ``groq`` (hosted) or ``none``. Unset means: a reachable local
Ollama first, then Groq if ``GROQ_API_KEY`` is set, otherwise AI features are off.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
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
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)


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


def _groq_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for m in messages:
        m = {k: v for k, v in m.items() if k != "tool_name"}
        if m.get("tool_calls"):
            m["tool_calls"] = [{"id": c["id"], "type": "function", "function": {
                "name": c["function"]["name"], "arguments": json.dumps(c["function"]["arguments"])}} for c in m["tool_calls"]]
        out.append(m)
    return out


# Small local models such as qwen3:4b ignore "think": false and reason aloud until the token limit, so neither
# plain text nor native tool calls are reliable. Decoding constrained to a JSON schema makes both immediate.
_ANSWER_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}


def _action_schema(tools: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One JSON object: either a call to one of ``tools`` with valid arguments, or a final answer."""
    # A short thought before the action lets the model decide whether it needs a tool at all.
    thought = {"thought": {"type": "string", "maxLength": 200}}
    calls = [{"type": "object", "required": ["thought", "tool", "arguments"], "properties": {
        **thought, "tool": {"const": t["function"]["name"]},
        "arguments": {**t["function"]["parameters"], "additionalProperties": False}}} for t in tools]
    answer = {"type": "object", "required": ["thought", "answer"], "properties": {**thought, "answer": {"type": "string"}}}
    return {"anyOf": calls + [answer]} if calls else _ANSWER_SCHEMA


def _action_messages(messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for m in messages:
        if m.get("tool_calls"):
            out += [{"role": "assistant", "content": json.dumps(
                {"tool": c["function"]["name"], "arguments": c["function"]["arguments"]})} for c in m["tool_calls"]]
        elif m.get("role") == "tool":
            out.append({"role": "user", "content": f"Result of {m.get('tool_name')}: {m['content']}"})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    if tools:
        guide = ("Tools:\n" + "\n".join(json.dumps(t["function"]) for t in tools)
                 + '\nReply with one JSON object. To call a tool: {"thought": what is still unknown, "tool": name, "arguments": {...}}. '
                 'To answer the user: {"thought": why no tool is needed, "answer": text}.')
        out.insert(1 if out and out[0]["role"] == "system" else 0, {"role": "system", "content": guide})
    return out


def _read_tool_calls(raw: Any) -> List[Dict[str, Any]]:
    calls = []
    for i, call in enumerate(raw or []):
        args = call["function"].get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                pass  # left as text; the agent's argument check reports it to the model
        calls.append({"id": call.get("id") or f"call_{i}", "function": {"name": call["function"]["name"], "arguments": args}})
    return calls


def chat(
    messages: List[Dict[str, Any]],
    *,
    schema: Optional[Dict[str, Any]] = None,
    json_mode: bool = False,
    tools: Optional[List[Dict[str, Any]]] = None,
    temperature: float = 0.2,
    max_tokens: int = 800,
    timeout: Any = (5, 30),
) -> LLMReply:
    """One chat completion. ``schema`` (JSON Schema) constrains Ollama output; Groq gets plain JSON mode.

    With ``tools`` the model may return ``tool_calls`` instead of text.
    """
    name = provider()
    if not name:
        raise LLMError("No AI provider is configured. Start Ollama or set GROQ_API_KEY.")
    started = time.perf_counter()
    plain = not (schema or json_mode)
    try:
        if name == "ollama":
            model = os.getenv("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL
            body: Dict[str, Any] = {
                "model": model, "messages": _action_messages(messages, tools or []), "stream": False, "think": False,
                "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": int(os.getenv("OLLAMA_NUM_CTX") or 8192)},
            }
            body["format"] = _action_schema(tools or []) if plain else (schema or "json")
            response = requests.post(f"{_ollama_url()}/api/chat", json=body, timeout=OLLAMA_TIMEOUT)
        else:
            model = os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL
            body = {"model": model, "messages": _groq_messages(messages), "temperature": temperature, "max_tokens": max_tokens}
            if schema or json_mode:
                body["response_format"] = {"type": "json_object"}
            if tools:
                body["tools"] = tools
            response = requests.post(GROQ_URL, headers={"Authorization": f"Bearer {_groq_key()}"}, json=body, timeout=timeout)
    except requests.RequestException as err:
        raise LLMError("The AI service is temporarily unreachable.") from err
    if response.status_code != 200:
        raise LLMError(f"The AI service returned HTTP {response.status_code}.")
    try:
        data = response.json()
        if name == "ollama":
            message = data["message"]
            used_in, used_out = data.get("prompt_eval_count", 0), data.get("eval_count", 0)
        else:
            message = data["choices"][0]["message"]
            usage = data.get("usage") or {}
            used_in, used_out = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
        text = message.get("content")
        tool_calls = _read_tool_calls(message.get("tool_calls")) if tools else []
        if name == "ollama" and plain:
            action = json.loads(text)
            text = action.get("answer") or ""
            if action.get("tool"):
                tool_calls = [{"id": "call_0", "function": {"name": action["tool"], "arguments": action.get("arguments") or {}}}]
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as err:
        raise LLMError("The AI service returned an invalid response.") from err
    if tool_calls and text is None:
        text = ""
    if not isinstance(text, str) or not (text.strip() or tool_calls):
        raise LLMError("The AI service returned an empty response.")
    return LLMReply(text.strip(), name, model, int(used_in or 0), int(used_out or 0), time.perf_counter() - started, tool_calls)
