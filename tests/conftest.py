import pytest


@pytest.fixture(autouse=True)
def no_real_ai_calls(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
