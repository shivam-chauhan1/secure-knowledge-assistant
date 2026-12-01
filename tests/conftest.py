"""Shared pytest configuration: Hypothesis profile and markers."""

from hypothesis import HealthCheck, settings

settings.register_profile(
    "ska",
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("ska")


def pytest_configure(config):
    for line in (
        "integration: integration tests that exercise several components together",
        "llm: tests that call a real LLM provider",
        "compose: tests that need the Docker Compose stack",
        "benchmark: latency and performance benchmarks",
    ):
        config.addinivalue_line("markers", line)
