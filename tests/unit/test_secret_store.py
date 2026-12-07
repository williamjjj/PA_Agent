"""Credential persistence must protect nested MCP and provider configurations."""
from pa_agent.config.secret_store import decode_credentials, encode_credentials


def test_nested_credentials_round_trip_without_exposing_plaintext(tmp_path):
    data = {
        "provider": {"api_key": "private-api", "api_profiles": {"openai": {"api_key": "private-profile"}}},
        "data_sources": {"profiles": [{"url": "https://example.test/mcp?token=private-url",
                                       "headers": {"Authorization": "Bearer private-header"},
                                       "env": {"SERVICE_TOKEN": "private-env"}}]},
        "general": {"analysis_bar_count": 3000, "theme_mode": "system"},
    }
    encrypted = encode_credentials(data, tmp_path)
    assert "private-" not in str(encrypted)
    assert encrypted["general"] == data["general"]
    plain, locked = decode_credentials(encrypted, tmp_path)
    assert plain == data
    assert not locked
    assert data["provider"]["api_key"] == "private-api"


def test_unavailable_credentials_survive_resave_until_replaced(tmp_path):
    ciphertext = "pa-secret:v1:unavailable:original"
    plain, locked = decode_credentials({"api_key": ciphertext}, tmp_path)
    assert plain == {"api_key": ""}
    assert encode_credentials(plain, tmp_path, locked) == {"api_key": ciphertext}
    changed = encode_credentials({"api_key": "replacement"}, tmp_path, locked)
    assert changed["api_key"] != ciphertext
    assert decode_credentials(changed, tmp_path)[0]["api_key"] == "replacement"


def test_legacy_plaintext_remains_readable(tmp_path):
    assert decode_credentials({"token": "old-token"}, tmp_path) == ({"token": "old-token"}, {})
