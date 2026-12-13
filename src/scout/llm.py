"""One factory for every model call. Primary = Gemini (free), fallback = Groq (different provider on purpose:
a second Gemini model shares the same quota and the same outage)."""
from __future__ import annotations

from typing import Callable, TypeVar

from pydantic import BaseModel

from scout.config import settings

T = TypeVar("T", bound=BaseModel)

# Tests set this to a function (schema, system, user) -> instance, so no network/LLM is needed.
_override: Callable[[type[BaseModel], str, str], BaseModel] | None = None


def structured(schema: type[T], system: str, user: str, temperature: float = 0.0) -> T:
    if _override is not None:
        return _override(schema, system, user)             # type: ignore[return-value]
    from langchain.chat_models import init_chat_model     # imported lazily: importing must work without keys

    primary = init_chat_model(settings.primary_model, temperature=temperature).with_structured_output(schema)
    chain = primary.with_retry(stop_after_attempt=2)
    try:                                           # a missing fallback key must not break a working primary
        fallback = init_chat_model(settings.fallback_model, temperature=temperature).with_structured_output(schema)
        chain = chain.with_fallbacks([fallback])
    except Exception:
        pass
    return chain.invoke([("system", system), ("human", user)])



# Tests set this to a function (system, user) -> tool_call dict | None to fake a tool-bound model.
_tool_override: Callable[[str, str], dict | None] | None = None


def tool_call(tools: list, system: str, user: str) -> dict | None:
    """Ask a model that has `tools` BOUND (bind_tools) to emit a tool call. Returns the first call, or None.

    The caller never trusts the arguments: they are clamped, quoted and approved before any API call happens.
    None means 'model gave no usable call' and the caller falls back to a deterministic plan."""
    if _tool_override is not None:
        return _tool_override(system, user)
    if _override is not None:                       # tests / demos with a faked structured LLM: no real model
        return None
    try:
        from langchain.chat_models import init_chat_model
        model = init_chat_model(settings.primary_model, temperature=0).bind_tools(tools, tool_choice="any")
        msg = model.invoke([("system", system), ("human", user)])
        return dict(msg.tool_calls[0]) if getattr(msg, "tool_calls", None) else None
    except Exception:
        return None