"""OPENAI_BASE_URL support, LLM_MODEL requirement and retry config."""
import pytest

from ska.agent.llm import GuardedChatModel, build_chat_model
from ska.config import load_config
from ska.errors import ConfigurationError

SECRET = "sk-super-secret-value"
URL = "https://api.groq.com/openai/v1"


def _env(**kw):
    env = {"LLM_PROVIDER": "openai", "OPENAI_API_KEY": SECRET}
    env.update(kw)
    return env


def test_base_url_passed_to_chat_openai():
    cfg = load_config(_env(OPENAI_BASE_URL=URL, LLM_MODEL="llama-3.3-70b-versatile", LLM_MAX_RETRIES="5"))
    model = build_chat_model(cfg)
    assert isinstance(model, GuardedChatModel)
    assert model.inner.openai_api_base == URL
    assert model.inner.model_name == "llama-3.3-70b-versatile"
    assert model.inner.max_retries == 5


def test_model_required_with_base_url_and_no_secret_leaks():
    with pytest.raises(ConfigurationError) as ei:
        load_config(_env(OPENAI_BASE_URL=URL))
    msg = str(ei.value)
    assert "LLM_MODEL" in msg and SECRET not in msg and URL not in msg


def test_default_unchanged_without_base_url():
    cfg = load_config(_env())
    assert cfg.openai_base_url == "" and cfg.llm_max_retries == 1
    model = build_chat_model(cfg)
    assert model.inner.model_name == "gpt-4o-mini"
    assert model.inner.openai_api_base is None
    assert model.inner.max_retries == 1


def test_repr_has_no_secret_or_url():
    cfg = load_config(_env(OPENAI_BASE_URL=URL, LLM_MODEL="m"))
    assert SECRET not in repr(cfg) and URL not in repr(cfg)
