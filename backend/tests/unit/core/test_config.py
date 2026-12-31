"""Settings must load from the values people really put in backend/.env (#35)."""

from pathlib import Path

import pytest

from core.config import Settings

ENV_EXAMPLE = Path(__file__).parents[3] / ".env.example"


@pytest.fixture
def clean_env(monkeypatch):
    """Hide the developer's own variables, so only the given file counts."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _load(env_file: Path) -> Settings:
    return Settings(_env_file=env_file)  # type: ignore[call-arg]  # pyright: ignore[reportCallIssue]


def test_env_example_loads(clean_env):
    assert _load(ENV_EXAMPLE).cors_origins == ["http://localhost:5173"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://a.example", ["https://a.example"]),
        (
            "https://a.example, https://b.example,",
            ["https://a.example", "https://b.example"],
        ),
        (
            '["https://a.example", "https://b.example"]',
            ["https://a.example", "https://b.example"],
        ),
    ],
)
def test_cors_origins_accepts_a_list_or_json(clean_env, value, expected):
    clean_env.setenv("CORS_ORIGINS", value)
    assert _load(ENV_EXAMPLE).cors_origins == expected


def test_malformed_cors_json_is_rejected(clean_env):
    clean_env.setenv("CORS_ORIGINS", '["https://a.example"')
    with pytest.raises(ValueError):
        _load(ENV_EXAMPLE)
