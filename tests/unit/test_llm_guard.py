"""GuardedChatModel maps failures to a generic error and logs no secrets."""
import logging

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.language_models.chat_models import BaseChatModel

from ska.agent.llm import GuardedChatModel, LLM_UNAVAILABLE_MESSAGE
from ska.errors import LLMUnavailableError

SECRET = "sk-ant-SECRET-KEY prompt-text"


class _StatusError(Exception):
    status_code = 402

    def __init__(self):
        super().__init__(SECRET)
        self.body = {"error": {"type": "billing_error", "message": SECRET}}


class _Failing(BaseChatModel):
    exc_factory: object

    @property
    def _llm_type(self) -> str:
        return "failing"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise self.exc_factory()


def test_generic_error_and_safe_log(caplog):
    model = GuardedChatModel(inner=_Failing(exc_factory=_StatusError))
    with caplog.at_level(logging.ERROR):
        with pytest.raises(LLMUnavailableError) as ei:
            model.invoke([HumanMessage(content=SECRET)])
    assert LLM_UNAVAILABLE_MESSAGE in str(ei.value)
    assert SECRET not in str(ei.value)
    text = caplog.text
    assert "_StatusError" in text and "402" in text and "billing_error" in text
    assert "SECRET" not in text and "prompt-text" not in text


def test_plain_exception_logs_type_only(caplog):
    model = GuardedChatModel(inner=_Failing(exc_factory=lambda: ConnectionError(SECRET)))
    with caplog.at_level(logging.ERROR):
        with pytest.raises(LLMUnavailableError):
            model.invoke([HumanMessage(content="hi")])
    assert "ConnectionError" in caplog.text
    assert "SECRET" not in caplog.text
