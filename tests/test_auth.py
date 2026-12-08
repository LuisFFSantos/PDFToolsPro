"""Device code flow (RFC 8628) contra Microsoft identity platform — apenas mocks de protocolo."""
from __future__ import annotations

import pytest
import requests

from fakes import FakeResponse, FakeSession
from montar_documento.auth import (
    AuthConfig,
    AuthError,
    ConfigError,
    TokenInfo,
    load_config,
    poll_device_flow,
    start_device_flow,
    token_is_valid,
)

CID = "11111111-2222-3333-4444-555555555555"
CFG = AuthConfig(client_id=CID, tenant="common")


# ── Configuração ─────────────────────────────────────────────────────────────

def test_load_config_absent_returns_none():
    assert load_config({}, {}) is None


def test_load_config_from_secrets_section_with_default_tenant():
    cfg = load_config({"microsoft": {"client_id": CID}}, {})
    assert cfg == AuthConfig(client_id=CID, tenant="common")


def test_load_config_from_env():
    cfg = load_config({}, {"PDFTOOLS_MS_CLIENT_ID": CID, "PDFTOOLS_MS_TENANT": "organizations"})
    assert cfg == AuthConfig(client_id=CID, tenant="organizations")


def test_secrets_take_precedence_over_env():
    other = "99999999-2222-3333-4444-555555555555"
    cfg = load_config({"microsoft": {"client_id": CID}}, {"PDFTOOLS_MS_CLIENT_ID": other})
    assert cfg.client_id == CID


@pytest.mark.parametrize("bad", ["abc", "11111111-2222-3333-4444", "../../x", " "])
def test_load_config_rejects_invalid_client_id(bad):
    with pytest.raises(ConfigError):
        load_config({"microsoft": {"client_id": bad}}, {})


@pytest.mark.parametrize(
    "tenant", ["common", "organizations", "consumers", "contoso.onmicrosoft.com", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"]
)
def test_load_config_accepts_valid_tenants(tenant):
    assert load_config({"microsoft": {"client_id": CID, "tenant": tenant}}, {}).tenant == tenant


@pytest.mark.parametrize("tenant", ["evil.com/../x", "a b", "x?y=1", "", "https://login.evil"])
def test_load_config_rejects_invalid_tenant(tenant):
    with pytest.raises(ConfigError):
        load_config({"microsoft": {"client_id": CID, "tenant": tenant}}, {})


# ── Início do fluxo ──────────────────────────────────────────────────────────

def _devicecode_body(**over):
    body = {
        "device_code": "DEVICE-SECRET",
        "user_code": "ABCD-EFGH",
        "verification_uri": "https://microsoft.com/devicelogin",
        "expires_in": 900,
        "interval": 5,
        "message": "To sign in, use a web browser...",
    }
    body.update(over)
    return body


def test_start_device_flow_posts_to_tenant_endpoint():
    http = FakeSession([FakeResponse(200, _devicecode_body())])
    flow = start_device_flow(CFG, http, now=1000.0)
    call = http.calls[0]
    assert call.method == "POST"
    assert call.url == "https://login.microsoftonline.com/common/oauth2/v2.0/devicecode"
    assert call.data["client_id"] == CID
    assert "Files.ReadWrite" in call.data["scope"]
    assert "timeout" in call.kwargs
    assert flow.user_code == "ABCD-EFGH"
    assert flow.verification_uri == "https://microsoft.com/devicelogin"
    assert flow.expires_at == 1900.0
    assert flow.interval == 5
    assert flow.next_poll_at == 1005.0


def test_start_device_flow_rejects_unexpected_verification_uri():
    http = FakeSession([FakeResponse(200, _devicecode_body(verification_uri="https://evil.example/login"))])
    with pytest.raises(AuthError):
        start_device_flow(CFG, http, now=0.0)


def test_start_device_flow_error_is_sanitized():
    http = FakeSession([FakeResponse(400, {"error": "unauthorized_client", "error_description": "AADSTS700016 ..."})])
    with pytest.raises(AuthError) as exc:
        start_device_flow(CFG, http, now=0.0)
    assert "unauthorized_client" in str(exc.value)


def test_start_device_flow_network_error():
    http = FakeSession([requests.ConnectionError("boom")])
    with pytest.raises(AuthError):
        start_device_flow(CFG, http, now=0.0)


def test_flow_repr_hides_device_code():
    http = FakeSession([FakeResponse(200, _devicecode_body())])
    flow = start_device_flow(CFG, http, now=0.0)
    assert "DEVICE-SECRET" not in repr(flow)


# ── Polling ──────────────────────────────────────────────────────────────────

def _flow(now=1000.0):
    http = FakeSession([FakeResponse(200, _devicecode_body())])
    return start_device_flow(CFG, http, now=now)


def test_poll_before_interval_does_not_call_network():
    flow = _flow()
    http = FakeSession([])
    res = poll_device_flow(CFG, flow, http, now=1001.0)
    assert res.status == "waiting"
    assert http.calls == []


def test_poll_pending_schedules_next_poll():
    flow = _flow()
    http = FakeSession([FakeResponse(400, {"error": "authorization_pending"})])
    res = poll_device_flow(CFG, flow, http, now=1010.0)
    assert res.status == "pending"
    assert res.flow.next_poll_at == 1015.0
    call = http.calls[0]
    assert call.url == "https://login.microsoftonline.com/common/oauth2/v2.0/token"
    assert call.data["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code"
    assert call.data["device_code"] == "DEVICE-SECRET"
    assert call.data["client_id"] == CID


def test_poll_slow_down_increases_interval_by_5():
    flow = _flow()
    http = FakeSession([FakeResponse(400, {"error": "slow_down"})])
    res = poll_device_flow(CFG, flow, http, now=1010.0)
    assert res.status == "pending"
    assert res.flow.interval == 10
    assert res.flow.next_poll_at == 1020.0


def test_poll_success_returns_token():
    flow = _flow()
    http = FakeSession([FakeResponse(200, {"access_token": "AT-SECRET", "expires_in": 3600, "token_type": "Bearer"})])
    res = poll_device_flow(CFG, flow, http, now=1010.0)
    assert res.status == "success"
    assert res.token.access_token == "AT-SECRET"
    assert res.token.expires_at == 4610.0
    assert "AT-SECRET" not in repr(res)


def test_poll_after_expiry_is_expired_without_network():
    flow = _flow()
    http = FakeSession([])
    res = poll_device_flow(CFG, flow, http, now=1900.0)
    assert res.status == "expired"
    assert http.calls == []


@pytest.mark.parametrize(
    "error,status",
    [("expired_token", "expired"), ("authorization_declined", "denied"), ("bad_verification_code", "error"), ("invalid_grant", "error")],
)
def test_poll_terminal_errors(error, status):
    flow = _flow()
    http = FakeSession([FakeResponse(400, {"error": error, "error_description": "desc"})])
    res = poll_device_flow(CFG, flow, http, now=1010.0)
    assert res.status == status
    assert res.token is None


def test_poll_network_error_keeps_flow_pending():
    flow = _flow()
    http = FakeSession([requests.Timeout("lento")])
    res = poll_device_flow(CFG, flow, http, now=1010.0)
    assert res.status == "pending"
    assert res.flow.next_poll_at > 1010.0


def test_poll_success_without_access_token_is_error():
    flow = _flow()
    http = FakeSession([FakeResponse(200, {"token_type": "Bearer"})])
    res = poll_device_flow(CFG, flow, http, now=1010.0)
    assert res.status == "error"


# ── Token ────────────────────────────────────────────────────────────────────

def test_token_validity_with_skew():
    tok = TokenInfo(access_token="x", expires_at=1000.0)
    assert token_is_valid(tok, now=900.0)
    assert not token_is_valid(tok, now=950.0)
    assert not token_is_valid(None, now=0.0)


def test_token_repr_hides_secret():
    assert "SEGREDO" not in repr(TokenInfo(access_token="SEGREDO", expires_at=1.0))
    assert "SEGREDO" not in str(TokenInfo(access_token="SEGREDO", expires_at=1.0))
