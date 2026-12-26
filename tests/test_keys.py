import sys
from collections.abc import Iterator
from dataclasses import replace

import pytest

from jarvis import keys
from jarvis.core.cloud import GROQ, Provider


@pytest.fixture
def provider() -> Iterator[Provider]:
    """A service that nobody has a real key for."""
    provider = replace(GROQ, id="test-only", key_variable="JARVIS_TEST_ONLY_KEY")
    yield provider
    keys.forget(provider)


def test_a_key_in_the_environment(provider: Provider, monkeypatch: pytest.MonkeyPatch) -> None:
    assert keys.find(provider) is None
    monkeypatch.setenv(provider.key_variable, " abc ")
    assert keys.find(provider) == "abc"


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows keeps keys")
def test_windows_keeps_a_key(provider: Provider, monkeypatch: pytest.MonkeyPatch) -> None:
    assert not keys.forget(provider)
    keys.save(provider, "first")
    keys.save(provider, "gsk_" + "x" * 300)
    assert keys.find(provider) == "gsk_" + "x" * 300
    monkeypatch.setenv(provider.key_variable, "from the environment")
    assert keys.find(provider) == "from the environment"
    monkeypatch.delenv(provider.key_variable)
    assert keys.forget(provider)
    assert keys.find(provider) is None


@pytest.mark.skipif(sys.platform == "win32", reason="Windows can keep keys")
def test_elsewhere_it_says_where_to_put_the_key(provider: Provider) -> None:
    with pytest.raises(keys.KeyStoreError, match="環境変数"):
        keys.save(provider, "abc")
