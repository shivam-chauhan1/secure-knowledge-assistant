"""Exceptions shared across layers."""
from __future__ import annotations


class LLMUnavailableError(Exception):
    """The LLM provider failed or could not be reached (maps to HTTP 503)."""


class ConfigurationError(Exception):
    """Startup configuration is missing or invalid; the service must not start.

    Messages name the offending variable or file but never include a value.
    """
