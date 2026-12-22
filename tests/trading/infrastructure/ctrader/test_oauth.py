"""Offline tests for cTrader Open API OAuth helpers."""

import json
from pathlib import Path

import httpx

from desk.trading.infrastructure.ctrader.oauth import (
    build_authorize_url,
    exchange_code,
    refresh_tokens,
    write_tokens_to_env,
)


def test_build_authorize_url() -> None:
    url = build_authorize_url(client_id="cid-123", redirect_uri="http://127.0.0.1:8765/callback")
    assert "id.ctrader.com/my/settings/openapi/grantingaccess/" in url
    assert "client_id=cid-123" in url
    assert "scope=trading" in url


def test_exchange_code_parses_tokens() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["grant_type"] == "authorization_code"
        assert request.url.params["code"] == "auth-code-1"
        body = {
            "accessToken": "acc-1",
            "refreshToken": "ref-1",
            "expiresIn": 2628000,
            "tokenType": "bearer",
        }
        return httpx.Response(200, content=json.dumps(body))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tokens = exchange_code(
            client=client,
            client_id="cid",
            client_secret="sec",
            redirect_uri="http://127.0.0.1:8765/callback",
            code="auth-code-1",
        )
    assert tokens.access_token == "acc-1"
    assert tokens.refresh_token == "ref-1"
    assert tokens.expires_in == 2628000


def test_refresh_tokens_parses_tokens() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["grant_type"] == "refresh_token"
        assert request.url.params["refreshToken"] == "old-ref"
        body = {
            "accessToken": "acc-2",
            "refreshToken": "ref-2",
            "expiresIn": 2628000,
        }
        return httpx.Response(200, content=json.dumps(body))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tokens = refresh_tokens(
            client=client,
            client_id="cid",
            client_secret="sec",
            refresh_token="old-ref",
        )
    assert tokens.access_token == "acc-2"
    assert tokens.refresh_token == "ref-2"


def test_write_tokens_to_env_preserves_other_lines(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("CTRADER_CLIENT_ID=cid\nCTRADER_ACCESS_TOKEN=old-acc\nOTHER_VAR=keep-me\n")
    write_tokens_to_env(env_file, access_token="new-acc", refresh_token="new-ref")
    content = env_file.read_text()
    assert "CTRADER_CLIENT_ID=cid" in content
    assert "OTHER_VAR=keep-me" in content
    assert "CTRADER_ACCESS_TOKEN=new-acc" in content
    assert "CTRADER_REFRESH_TOKEN=new-ref" in content
    assert "old-acc" not in content


def test_oauth_token_set_masks_secrets_in_repr() -> None:
    from desk.trading.infrastructure.ctrader.oauth import OAuthTokenSet

    tokens = OAuthTokenSet(access_token="secret-acc", refresh_token="secret-ref", expires_in=3600)
    rendered = repr(tokens)
    assert "secret-acc" not in rendered
    assert "secret-ref" not in rendered


def test_write_tokens_to_env_sets_0600_permissions(tmp_path: Path) -> None:
    import stat

    env_file = tmp_path / ".env"
    write_tokens_to_env(env_file, access_token="new-acc", refresh_token="new-ref")
    mode = stat.S_IMODE(env_file.stat().st_mode)
    assert mode == 0o600


def test_exchange_code_wraps_http_and_json_errors() -> None:
    import pytest

    from desk.trading.infrastructure.ctrader.oauth import OAuthError

    def bad_json(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    with (
        httpx.Client(transport=httpx.MockTransport(bad_json)) as client,
        pytest.raises(OAuthError),
    ):
        exchange_code(
            client=client,
            client_id="cid",
            client_secret="sec",
            redirect_uri="http://127.0.0.1:8765/callback",
            code="code",
        )

    def http_err(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    with (
        httpx.Client(transport=httpx.MockTransport(http_err)) as client,
        pytest.raises(OAuthError),
    ):
        exchange_code(
            client=client,
            client_id="cid",
            client_secret="sec",
            redirect_uri="http://127.0.0.1:8765/callback",
            code="code",
        )
