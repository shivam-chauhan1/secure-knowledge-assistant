"""LLM factory and the deterministic chat-model double.

``build_chat_model`` returns a LangChain chat model chosen by ``LLM_PROVIDER``.
Every real provider is wrapped so that provider errors and connection failures
surface as :class:`LLMUnavailableError` with a fixed message (no provider text,
which could carry secrets).
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Iterator, List, Optional

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field, PrivateAttr

from ska.config import AppConfig
from ska.errors import ConfigurationError, LLMUnavailableError

DEFAULT_MODELS = {
    "anthropic": "claude-haiku-4-5",
    "openai": "gpt-4o-mini",
}
DEFAULT_FAKE_REPLY = "{}"
LLM_UNAVAILABLE_MESSAGE = "The language model is unavailable"

logger = logging.getLogger(__name__)


def _log_llm_failure(exc: BaseException) -> None:
    """Log only non-sensitive facts: exception type, HTTP status, provider error type."""
    parts = [f"exception_type={type(exc).__name__}"]
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        parts.append(f"http_status={status}")
        body = getattr(exc, "body", None)
        if isinstance(body, dict):
            err = body.get("error", body)
            etype = err.get("type") if isinstance(err, dict) else None
            if isinstance(etype, str) and len(etype) <= 64 and etype.replace("_", "").isalnum():
                parts.append(f"provider_error_type={etype}")
    logger.error("LLM call failed: %s", " ".join(parts))


def render_prompt(messages: List[BaseMessage]) -> str:
    """Stable text form of a message list; the double's only input."""
    return "\n".join(f"{m.type}: {m.content}" for m in messages)


class DeterministicChatModel(BaseChatModel):
    """Chat model whose reply is a pure function of the prompt.

    No network, no randomness. ``responder`` maps the rendered prompt to the
    reply text; the default returns a fixed string. Every prompt is appended to
    ``prompts`` so tests can inspect exactly what was sent.
    """

    responder: Callable[[str], str] = Field(default=lambda prompt: DEFAULT_FAKE_REPLY)
    prompts: List[str] = Field(default_factory=list)
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    @property
    def _llm_type(self) -> str:
        return "ska-deterministic"

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        prompt = render_prompt(messages)
        with self._lock:
            self.prompts.append(prompt)
        text = self.responder(prompt)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    def _stream(self, *args: Any, **kwargs: Any) -> Iterator[Any]:  # pragma: no cover
        raise NotImplementedError


class GuardedChatModel(BaseChatModel):
    """Delegates to ``inner`` and maps any failure to LLMUnavailableError."""

    inner: BaseChatModel

    @property
    def _llm_type(self) -> str:
        return "ska-guarded"

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        try:
            return self.inner._generate(messages, stop=stop, **kwargs)
        except Exception as exc:
            _log_llm_failure(exc)
            raise LLMUnavailableError(LLM_UNAVAILABLE_MESSAGE) from None

    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        try:
            return await self.inner._agenerate(messages, stop=stop, **kwargs)
        except Exception as exc:
            _log_llm_failure(exc)
            raise LLMUnavailableError(LLM_UNAVAILABLE_MESSAGE) from None


def build_chat_model(
    config: AppConfig, *, responder: Callable[[str], str] | None = None
) -> BaseChatModel:
    """Return the chat model selected by ``config.llm_provider``."""
    provider = config.llm_provider
    if provider == "fake":
        if responder is None:
            return DeterministicChatModel()
        return DeterministicChatModel(responder=responder)
    model = config.llm_model or DEFAULT_MODELS.get(provider)
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        inner: BaseChatModel = ChatAnthropic(
            model=model,
            api_key=config.anthropic_api_key,
            temperature=0,
            max_tokens=1024,
            max_retries=config.llm_max_retries,
            timeout=25,
        )
    elif provider == "openai":
        from langchain_openai import ChatOpenAI

        extra: dict[str, Any] = {}
        if config.openai_base_url:
            if not config.llm_model:
                raise ConfigurationError(
                    'Environment variable LLM_MODEL is required when OPENAI_BASE_URL is set'
                )
            extra['base_url'] = config.openai_base_url
        inner = ChatOpenAI(
            model=model,
            api_key=config.openai_api_key,
            **extra,
            temperature=0,
            max_retries=config.llm_max_retries,
            timeout=25,
        )
    else:
        raise ConfigurationError("Environment variable LLM_PROVIDER has an invalid value")
    return GuardedChatModel(inner=inner)
