"""Application configuration from environment variables and ``config/`` files.

Errors name the variable or file at fault and never include a value, so a
secret cannot reach a log through a configuration message.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, TypeVar

import yaml

from ska.auth.policy import AccessPolicy
from ska.errors import ConfigurationError

T = TypeVar("T")

SUBSECTION_STRATEGY = "subsection"
CHAPTER_STRATEGY = "chapter"
CHUNKING_STRATEGIES = (SUBSECTION_STRATEGY, CHAPTER_STRATEGY)

LLM_PROVIDERS = ("anthropic", "openai", "fake")
# Environment variable that must be set for each provider (none for the double).
PROVIDER_REQUIRED_VARS: Mapping[str, tuple[str, ...]] = {
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openai": ("OPENAI_API_KEY",),
    "fake": (),
}

DEFAULT_API_KEY_HEADER = "X-API-Key"
DEFAULT_EXCLUSION_LIST: tuple[str, ...] = ("test_questions_all.md",)
# Calibrated by task 15.7 (reports/calibration/threshold.json): lowest expected-Section
# Rerank_Score -2.9559 minus margin 0.5, rounded down.
DEFAULT_RELEVANCE_THRESHOLD = -3.5
DEFAULT_RERANKER_MAX_LENGTH = 512


@dataclass(frozen=True)
class AppConfig:
    access_policy: AccessPolicy
    injection_patterns: tuple[str, ...]
    llm_provider: str = "anthropic"
    llm_model: str | None = None
    # Secrets: excluded from repr so they cannot leak through logging.
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    openai_base_url: str = ''  # OpenAI-compatible endpoint (Groq, Gemini, Ollama); not secret
    llm_max_retries: int = 1  # SDK retries with exponential backoff
    corpus_dir: Path = Path("sample_docs")
    index_dir: Path = Path("data/index")
    key_store_path: Path = Path("data/keys.db")
    audit_log_path: Path = Path("data/audit.jsonl")
    chunking_strategy: str = SUBSECTION_STRATEGY
    top_k: int = 5
    candidate_pool_size: int = 20
    relevance_threshold: float = DEFAULT_RELEVANCE_THRESHOLD
    request_timeout_s: float = 60.0
    mcp_call_timeout_s: float = 30.0
    api_key_header: str = DEFAULT_API_KEY_HEADER
    exclusion_list: tuple[str, ...] = DEFAULT_EXCLUSION_LIST
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_revision: str = "main"
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    reranker_revision: str = "main"
    reranker_max_length: int = DEFAULT_RERANKER_MAX_LENGTH
    threads: int = 0  # 0 = use the allocated core count

    def __repr__(self) -> str:  # never print secrets
        return (
            f"AppConfig(llm_provider={self.llm_provider!r}, "
            f"chunking_strategy={self.chunking_strategy!r}, top_k={self.top_k}, "
            f"candidate_pool_size={self.candidate_pool_size})"
        )


def load_injection_patterns(path: str | Path) -> tuple[str, ...]:
    p = Path(path)
    if not p.is_file():
        raise ConfigurationError(f"Injection patterns file not found: {p.name}")
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError, OSError) as exc:
        raise ConfigurationError(f"Injection patterns file {p.name} cannot be read as YAML") from exc
    patterns = raw.get("patterns") if isinstance(raw, dict) else raw
    if not isinstance(patterns, list) or not all(
        isinstance(x, str) and x.strip() for x in patterns
    ):
        raise ConfigurationError(
            f"Invalid injection patterns file {p.name}: expected a list of non-empty strings"
        )
    return tuple(x.strip() for x in patterns)


def _get(env: Mapping[str, str], name: str, default: T, parse: Callable[[str], T]) -> T:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return parse(raw.strip())
    except ValueError:
        raise ConfigurationError(f"Environment variable {name} has an invalid value") from None


def _positive_int(text: str) -> int:
    n = int(text)
    if n < 1:
        raise ValueError
    return n


def _positive_float(text: str) -> float:
    x = float(text)
    if not x > 0:
        raise ValueError
    return x


def _nonneg_int(text: str) -> int:
    n = int(text)
    if n < 0:
        raise ValueError
    return n


def _csv(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in text.split(",") if part.strip())


def _one_of(options: tuple[str, ...]) -> Callable[[str], str]:
    def parse(text: str) -> str:
        value = text.lower()
        if value not in options:
            raise ValueError
        return value

    return parse


def load_config(
    env: Mapping[str, str] | None = None, config_dir: str | Path | None = None
) -> AppConfig:
    """Build an AppConfig, raising ConfigurationError on any problem."""
    env = os.environ if env is None else env
    cdir = Path(config_dir or env.get("CONFIG_DIR") or "config")

    provider = _get(env, "LLM_PROVIDER", "anthropic", _one_of(LLM_PROVIDERS))
    missing = [
        name
        for name in PROVIDER_REQUIRED_VARS[provider]
        if not (env.get(name) or "").strip()
    ]
    if missing:
        raise ConfigurationError(
            "Missing required environment variable(s): " + ", ".join(missing)
        )

    base_url = (env.get('OPENAI_BASE_URL') or '').strip()
    if provider == 'openai' and base_url and not (env.get('LLM_MODEL') or '').strip():
        raise ConfigurationError(
            'Environment variable LLM_MODEL is required when OPENAI_BASE_URL is set'
        )

    policy = AccessPolicy.load(cdir / "access_policy.yaml")
    patterns = load_injection_patterns(cdir / "injection_patterns.yaml")
    d = AppConfig.__dataclass_fields__

    def default(name: str):
        return d[name].default

    return AppConfig(
        access_policy=policy,
        injection_patterns=patterns,
        llm_provider=provider,
        llm_model=_get(env, "LLM_MODEL", None, str),
        anthropic_api_key=(env.get("ANTHROPIC_API_KEY") or None),
        openai_api_key=(env.get("OPENAI_API_KEY") or None),
        openai_base_url=base_url,
        llm_max_retries=_get(env, 'LLM_MAX_RETRIES', 1, _nonneg_int),
        corpus_dir=_get(env, "CORPUS_DIR", default("corpus_dir"), Path),
        index_dir=_get(env, "INDEX_DIR", default("index_dir"), Path),
        key_store_path=_get(env, "KEY_STORE_PATH", default("key_store_path"), Path),
        audit_log_path=_get(env, "AUDIT_LOG_PATH", default("audit_log_path"), Path),
        chunking_strategy=_get(
            env, "CHUNKING_STRATEGY", SUBSECTION_STRATEGY, _one_of(CHUNKING_STRATEGIES)
        ),
        top_k=_get(env, "TOP_K", 5, _positive_int),
        candidate_pool_size=_get(env, "CANDIDATE_POOL_SIZE", 20, _positive_int),
        relevance_threshold=_get(
            env, "RELEVANCE_THRESHOLD", DEFAULT_RELEVANCE_THRESHOLD, float
        ),
        request_timeout_s=_get(env, "REQUEST_TIMEOUT_S", 60.0, _positive_float),
        mcp_call_timeout_s=_get(env, "MCP_CALL_TIMEOUT_S", 30.0, _positive_float),
        api_key_header=_get(env, "API_KEY_HEADER", DEFAULT_API_KEY_HEADER, str),
        exclusion_list=_get(env, "EXCLUSION_LIST", DEFAULT_EXCLUSION_LIST, _csv),
        embedding_model=_get(env, "EMBEDDING_MODEL", default("embedding_model"), str),
        embedding_revision=_get(env, "EMBEDDING_REVISION", "main", str),
        reranker_model=_get(env, "RERANKER_MODEL", default("reranker_model"), str),
        reranker_revision=_get(env, "RERANKER_REVISION", "main", str),
        reranker_max_length=_get(
            env, "RERANKER_MAX_LENGTH", DEFAULT_RERANKER_MAX_LENGTH, _positive_int
        ),
        threads=_get(env, "THREADS", 0, _nonneg_int),
    )
