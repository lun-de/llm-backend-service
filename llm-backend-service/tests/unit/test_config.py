import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_use_python_312_compatible_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.app_env == "development"
    assert settings.database_url.startswith("postgresql+asyncpg://")
    assert settings.openai_api_key is None


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(log_level="verbose", _env_file=None)


def test_rag_embedding_dimension_is_fixed_to_512() -> None:
    assert Settings(_env_file=None).rag_embedding_dimension == 512
    with pytest.raises(ValidationError):
        Settings(rag_embedding_dimension=1024, _env_file=None)


def test_rerank_defaults_to_explicitly_disabled_and_rejects_fake_provider() -> None:
    settings = Settings(_env_file=None)
    assert settings.rag_rerank_provider == "none"
    assert settings.rag_context_token_budget == 6000

    with pytest.raises(ValidationError):
        Settings(rag_rerank_provider="mock", _env_file=None)

    with pytest.raises(ValidationError):
        Settings(
            rag_context_token_budget=1000,
            rag_context_output_token_reserve=1000,
            _env_file=None,
        )
