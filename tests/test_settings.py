import pytest
from pydantic import ValidationError

from brand_ranking.settings import Settings


def test_a_missing_key_does_not_show_the_others(tmp_path, monkeypatch):
    for name in ("SERPER_API_KEY", "EXA_API_KEY", "OPENROUTER_API_KEY", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text("SERPER_API_KEY=hidden1\nEXA_API_KEY=hidden2\nDATABASE_URL=hidden3\n")
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=env)
    assert "openrouter_api_key" in str(error.value)
    assert "hidden" not in str(error.value)
