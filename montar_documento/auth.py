"""Device code flow (OAuth 2.0 RFC 8628) na Microsoft identity platform.

- Cliente público (sem segredo); client_id/tenant vêm de st.secrets ou env.
- Sem Streamlit, sem cache global, sem disco: o chamador guarda o estado
  (no app, exclusivamente em st.session_state).
- Polling é feito UMA vez por chamada (por clique), respeitando interval,
  slow_down (+5 s) e expiração; nunca bloqueia indefinidamente.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

import requests

LOGIN_HOST = "https://login.microsoftonline.com"
SCOPES = "https://graph.microsoft.com/Files.ReadWrite"
HTTP_TIMEOUT = (10, 20)
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
ALLOWED_VERIFICATION_URIS = {
    "https://microsoft.com/devicelogin",
    "https://www.microsoft.com/devicelogin",
    "https://login.microsoftonline.com/common/oauth2/deviceauth",
}

_GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$")
_TENANT_ALIASES = {"common", "organizations", "consumers"}


class ConfigError(ValueError):
    pass


class AuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class AuthConfig:
    client_id: str
    tenant: str = "common"


def _validate(client_id: str, tenant: str) -> AuthConfig:
    client_id = (client_id or "").strip()
    tenant = (tenant or "").strip()
    if not _GUID.match(client_id):
        raise ConfigError("client_id inválido: use o 'Application (client) ID' (GUID) do app registrado no Entra ID.")
    if not (tenant in _TENANT_ALIASES or _GUID.match(tenant) or _DOMAIN.match(tenant)):
        raise ConfigError("tenant inválido: use common, organizations, consumers, um GUID ou domínio do tenant.")
    return AuthConfig(client_id=client_id, tenant=tenant)


def load_config(secrets: Mapping[str, Any] | None, environ: Mapping[str, str] | None) -> AuthConfig | None:
    """Lê [microsoft] client_id/tenant dos secrets ou PDFTOOLS_MS_CLIENT_ID/PDFTOOLS_MS_TENANT do ambiente.

    Devolve None se não configurado; ConfigError se configurado com valor inválido.
    """
    section: Mapping[str, Any] = {}
    try:
        if secrets and "microsoft" in secrets:
            section = secrets["microsoft"] or {}
    except Exception:
        section = {}
    environ = environ or {}
    client_id = section.get("client_id") if section else None
    tenant = section.get("tenant") if section else None
    if client_id is None:
        client_id = environ.get("PDFTOOLS_MS_CLIENT_ID")
        if tenant is None:
            tenant = environ.get("PDFTOOLS_MS_TENANT")
    if client_id is None:
        return None
    return _validate(str(client_id), "common" if tenant is None else str(tenant))


@dataclass(frozen=True)
class TokenInfo:
    access_token: str = field(repr=False)
    expires_at: float = 0.0

    def __str__(self) -> str:  # nunca expor o token
        return f"TokenInfo(expires_at={self.expires_at})"


def token_is_valid(token: TokenInfo | None, now: float | None = None, skew: float = 60.0) -> bool:
    if token is None or not token.access_token:
        return False
    now = time.time() if now is None else now
    return now < token.expires_at - skew


@dataclass(frozen=True)
class DeviceCodeFlow:
    device_code: str = field(repr=False)
    user_code: str = ""
    verification_uri: str = ""
    expires_at: float = 0.0
    interval: int = 5
    next_poll_at: float = 0.0


@dataclass(frozen=True)
class PollResult:
    status: str  # waiting | pending | success | expired | denied | error
    flow: DeviceCodeFlow
    token: TokenInfo | None = None
    message: str = ""


def _endpoint(cfg: AuthConfig, name: str) -> str:
    return f"{LOGIN_HOST}/{cfg.tenant}/oauth2/v2.0/{name}"


def _json(resp) -> dict:
    try:
        body = resp.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


def start_device_flow(cfg: AuthConfig, http, now: float | None = None) -> DeviceCodeFlow:
    now = time.time() if now is None else now
    try:
        resp = http.post(
            _endpoint(cfg, "devicecode"),
            data={"client_id": cfg.client_id, "scope": SCOPES},
            timeout=HTTP_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise AuthError(f"Falha de rede ao contatar a Microsoft ({type(exc).__name__}).") from None
    body = _json(resp)
    if resp.status_code != 200:
        code = str(body.get("error") or resp.status_code)
        raise AuthError(f"A Microsoft recusou o início do login ({code}). Verifique o registro do app no Entra ID.")
    try:
        device_code = str(body["device_code"])
        user_code = str(body["user_code"])
        uri = str(body.get("verification_uri") or body.get("verification_url"))
        expires_in = int(body.get("expires_in", 900))
        interval = int(body.get("interval", 5)) or 5
    except (KeyError, TypeError, ValueError):
        raise AuthError("Resposta inesperada da Microsoft ao iniciar o login.") from None
    if uri.rstrip("/") not in ALLOWED_VERIFICATION_URIS:
        raise AuthError("Endereço de verificação inesperado retornado pela Microsoft; login cancelado.")
    return DeviceCodeFlow(
        device_code=device_code,
        user_code=user_code,
        verification_uri=uri,
        expires_at=now + expires_in,
        interval=interval,
        next_poll_at=now + interval,
    )


def poll_device_flow(cfg: AuthConfig, flow: DeviceCodeFlow, http, now: float | None = None) -> PollResult:
    """Faz no máximo UMA requisição ao endpoint de token."""
    now = time.time() if now is None else now
    if now >= flow.expires_at:
        return PollResult("expired", flow, message="O código expirou. Inicie o login novamente.")
    if now < flow.next_poll_at:
        wait = int(flow.next_poll_at - now + 0.999)
        return PollResult("waiting", flow, message=f"Aguarde {wait}s antes de verificar novamente.")
    try:
        resp = http.post(
            _endpoint(cfg, "token"),
            data={"grant_type": DEVICE_GRANT, "client_id": cfg.client_id, "device_code": flow.device_code},
            timeout=HTTP_TIMEOUT,
        )
    except requests.RequestException as exc:
        nxt = replace(flow, next_poll_at=now + flow.interval)
        return PollResult("pending", nxt, message=f"Falha de rede ({type(exc).__name__}); tente novamente.")
    body = _json(resp)
    if resp.status_code == 200:
        token = body.get("access_token")
        if not token:
            return PollResult("error", flow, message="Resposta de token inválida da Microsoft.")
        try:
            expires_in = int(body.get("expires_in", 3600))
        except (TypeError, ValueError):
            expires_in = 3600
        return PollResult("success", flow, TokenInfo(str(token), now + expires_in), "Conectado.")
    error = str(body.get("error") or "")
    if error == "authorization_pending":
        return PollResult(
            "pending", replace(flow, next_poll_at=now + flow.interval), message="Login ainda não concluído."
        )
    if error == "slow_down":
        interval = flow.interval + 5
        return PollResult(
            "pending",
            replace(flow, interval=interval, next_poll_at=now + interval),
            message="A Microsoft pediu para aguardar mais entre verificações.",
        )
    if error == "expired_token":
        return PollResult("expired", flow, message="O código expirou. Inicie o login novamente.")
    if error == "authorization_declined":
        return PollResult("denied", flow, message="O login foi recusado.")
    return PollResult("error", flow, message=f"Falha no login ({error or resp.status_code}).")
