"""Web page reading configuration (SCR-01, ENV-02): what startup refuses. Nothing here calls a provider."""

from __future__ import annotations

import pytest

from app.kernel.infrastructure.config import ConfigError
from tests.conftest import make_settings


@pytest.mark.parametrize("key", ["two words", "line\nbreak", "tab\there", "clé"])
def test_a_key_that_cannot_go_in_a_header_is_refused_at_startup_without_echoing_it(key: str) -> None:
    """With a line break the app used to start and every read answer 503; with other characters it failed naming no
    variable."""
    with pytest.raises(ConfigError) as refused:
        make_settings(scrape_mode="sandbox", scrape_provider="firecrawl", scrape_api_key=key)
    assert "SCRAPE_API_KEY must be printable ASCII without spaces or line breaks" in str(refused.value)
    assert key not in str(refused.value)


def test_a_key_of_printable_characters_is_taken() -> None:
    settings = make_settings(scrape_mode="sandbox", scrape_provider="firecrawl", scrape_api_key="fc-0123/abc+=")
    assert settings.scrape_api_key is not None
