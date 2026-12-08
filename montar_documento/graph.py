"""Cliente mínimo do Microsoft Graph para a tela 'Montar documento'.

Regras de segurança:
- Links do usuário NUNCA são buscados diretamente: são validados (https +
  domínios SharePoint/OneDrive) e resolvidos via GET /shares/{u!...}/driveItem.
- Chamadas com Bearer token apenas para https://graph.microsoft.com/v1.0.
- Redirects de download (302) são seguidos SEM Authorization, somente para
  hosts HTTPS Microsoft da allowlist, com limite de saltos.
- Downloads em streaming com limite de bytes e timeouts.
- Mensagens de erro nunca incluem token nem corpo bruto das respostas.

Conversão: GET /drives/{d}/items/{i}/content?format=pdf (doc/docx). A
documentação atual do Graph limita a conversão a arquivos de até 2 MB.
"""
from __future__ import annotations

import base64
import re
import uuid
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit

import requests

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
MAX_WORD_CONVERSION_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_DOWNLOAD = 50 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_LINK_LENGTH = 2048
TIMEOUT = (10, 60)
TEMP_PREFIX = "PDFToolsPro-tmp-"

WORD_EXTS = {".doc", ".docx"}
PDF_EXTS = {".pdf"}

_SHARE_HOST_SUFFIXES = (".sharepoint.com",)
_SHARE_HOSTS_EXACT = {"1drv.ms", "onedrive.live.com"}
_DOWNLOAD_HOST_SUFFIXES = (".sharepoint.com", ".1drv.com", ".svc.ms", ".livefilestore.com")
_DOWNLOAD_HOSTS_EXACT = {"onedrive.live.com"}
_ID_RE = re.compile(r"^[A-Za-z0-9!._\-]{1,256}$")
_CODE_RE = re.compile(r"[^A-Za-z0-9_.\-]")


class GraphError(RuntimeError):
    """Erro amigável (sem segredos) ao falar com o Microsoft Graph."""


class AuthExpiredError(GraphError):
    pass


class InvalidLinkError(GraphError):
    pass


class ConsentRequiredError(GraphError):
    pass


# ── Links ────────────────────────────────────────────────────────────────────

def _safe_parts(url: str):
    parts = urlsplit(url)
    _ = parts.port  # ValueError se porta inválida
    return parts


def validate_share_url(url) -> str:
    if not isinstance(url, str):
        raise InvalidLinkError("Informe um link de compartilhamento.")
    url = url.strip()
    if not url or len(url) > MAX_LINK_LENGTH:
        raise InvalidLinkError("Link vazio ou longo demais.")
    try:
        parts = _safe_parts(url)
    except ValueError:
        raise InvalidLinkError("Link inválido.") from None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
        raise InvalidLinkError("Use um link https do SharePoint ou OneDrive (sem usuário/porta).")
    ok = host in _SHARE_HOSTS_EXACT or any(
        host.endswith(s) and len(host) > len(s) for s in _SHARE_HOST_SUFFIXES
    )
    if not ok:
        raise InvalidLinkError(
            "Somente links de arquivo do SharePoint (*.sharepoint.com) ou OneDrive (1drv.ms, onedrive.live.com)."
        )
    return url


def encode_sharing_url(url: str) -> str:
    return "u!" + base64.urlsafe_b64encode(url.encode("utf-8")).decode("ascii").rstrip("=")


def is_allowed_download_url(url: str) -> bool:
    try:
        parts = _safe_parts(url)
    except (ValueError, TypeError, AttributeError):
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
        return False
    return host in _DOWNLOAD_HOSTS_EXACT or any(
        host.endswith(s) and len(host) > len(s) for s in _DOWNLOAD_HOST_SUFFIXES
    )


def _check_id(value) -> str:
    value = str(value or "")
    if not _ID_RE.match(value) or value in {".", ".."}:
        raise GraphError("Identificador inesperado retornado pelo Microsoft Graph.")
    return value


# ── Cliente ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class DriveItemRef:
    drive_id: str
    item_id: str
    name: str
    size: int
    kind: str  # "pdf" | "word"


def _graph_code(resp) -> str:
    try:
        code = (resp.json() or {}).get("error", {}).get("code", "")
    except Exception:
        code = ""
    return _CODE_RE.sub("", str(code))[:60]


def _error_for(resp) -> GraphError:
    status = resp.status_code
    code = _graph_code(resp)
    suffix = f" [{code}]" if code else ""
    if status == 401:
        return AuthExpiredError("Sessão Microsoft expirada ou inválida; conecte novamente." + suffix)
    if status == 403:
        return GraphError(
            "Sem permissão para acessar este arquivo (verifique o compartilhamento e o consentimento Files.ReadWrite)."
            + suffix
        )
    if status == 404:
        return GraphError("Arquivo não encontrado, ou o link não dá acesso à sua conta." + suffix)
    if status == 406:
        return GraphError("A Microsoft não conseguiu fazer a conversão deste arquivo para PDF." + suffix)
    if status == 409:
        return GraphError("Conflito ao gravar o arquivo temporário no OneDrive." + suffix)
    if status == 413:
        return GraphError("Arquivo grande demais para a Microsoft processar." + suffix)
    if status in (429, 503):
        retry = str(resp.headers.get("Retry-After", "")).strip()
        wait = f" em {retry}s" if retry.isdigit() else ""
        return GraphError(f"Muitas requisições ou serviço ocupado na Microsoft; tente novamente{wait}." + suffix)
    if status >= 500:
        return GraphError(f"Erro temporário nos serviços Microsoft (HTTP {status})." + suffix)
    return GraphError(f"Resposta inesperada do Microsoft Graph (HTTP {status})." + suffix)


class GraphClient:
    def __init__(self, access_token: str, session=None, max_download_bytes: int = DEFAULT_MAX_DOWNLOAD):
        self._token = access_token
        self._http = session or requests.Session()
        self.max_download_bytes = max_download_bytes

    def __repr__(self) -> str:
        return "GraphClient(<token oculto>)"

    # ── baixo nível ──
    def _send(self, method, url, headers=None, params=None, data=None):
        try:
            return self._http.request(
                method,
                url,
                headers=headers or {},
                params=params,
                data=data,
                timeout=TIMEOUT,
                allow_redirects=False,
                stream=True,
            )
        except requests.RequestException as exc:
            raise GraphError(f"Falha de rede ao contatar a Microsoft ({type(exc).__name__}).") from None

    def _graph(self, method, path, params=None, data=None, extra_headers=None):
        if not path.startswith("/"):
            raise ValueError("path deve começar com /")
        headers = {"Authorization": f"Bearer {self._token}"}
        headers.update(extra_headers or {})
        return self._send(method, GRAPH_BASE + path, headers=headers, params=params, data=data)

    def _json_ok(self, resp, ok=(200, 201)) -> dict:
        try:
            if resp.status_code not in ok:
                raise _error_for(resp)
            body = resp.json()
            if not isinstance(body, dict):
                raise ValueError
            return body
        except GraphError:
            raise
        except Exception:
            raise GraphError("Resposta inválida do Microsoft Graph.") from None
        finally:
            _close(resp)

    def _read_limited(self, resp) -> bytes:
        limit = self.max_download_bytes
        try:
            length = resp.headers.get("Content-Length")
            if length and str(length).isdigit() and int(length) > limit:
                raise GraphError(f"Arquivo excede o limite de {limit // (1024 * 1024)} MB por arquivo.")
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                buf += chunk
                if len(buf) > limit:
                    raise GraphError(f"Arquivo excede o limite de {limit // (1024 * 1024)} MB por arquivo.")
            return bytes(buf)
        except requests.RequestException as exc:
            raise GraphError(f"Falha de rede durante o download ({type(exc).__name__}).") from None
        finally:
            _close(resp)

    def _download(self, path, params=None) -> bytes:
        resp = self._graph("GET", path, params=params)
        hops = 0
        while resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location", "")
            _close(resp)
            if hops >= MAX_REDIRECTS:
                raise GraphError("Muitos redirecionamentos no download da Microsoft.")
            if not is_allowed_download_url(location):
                raise GraphError("Download redirecionado para um endereço não permitido; operação cancelada.")
            hops += 1
            resp = self._send("GET", location)  # sem Authorization
        if resp.status_code != 200:
            err = _error_for(resp)
            _close(resp)
            raise err
        return self._read_limited(resp)

    @staticmethod
    def _content_path(drive_id, item_id) -> str:
        item = quote(_check_id(item_id), safe="!")
        if drive_id is None:
            return f"/me/drive/items/{item}/content"
        return f"/drives/{quote(_check_id(drive_id), safe='!')}/items/{item}/content"

    # ── operações ──
    def resolve_share(self, url: str) -> DriveItemRef:
        url = validate_share_url(url)
        body = self._json_ok(self._graph("GET", f"/shares/{encode_sharing_url(url)}/driveItem"), ok=(200,))
        name = str(body.get("name") or "arquivo")
        if "folder" in body or "file" not in body:
            raise GraphError(
                "O link aponta para uma pasta (ou item que não é arquivo). Use o link de um arquivo PDF/DOC/DOCX."
            )
        ext = PurePosixPath(name).suffix.lower()
        if ext in PDF_EXTS:
            kind = "pdf"
        elif ext in WORD_EXTS:
            kind = "word"
        else:
            raise GraphError(f"Tipo de arquivo não suportado ({ext or 'sem extensão'}). Use PDF, DOC ou DOCX.")
        drive_id = _check_id((body.get("parentReference") or {}).get("driveId"))
        item_id = _check_id(body.get("id"))
        try:
            size = int(body.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        return DriveItemRef(drive_id, item_id, name, size, kind)

    def download_content(self, drive_id, item_id) -> bytes:
        return self._download(self._content_path(drive_id, item_id))

    def convert_to_pdf(self, drive_id, item_id) -> bytes:
        return self._download(self._content_path(drive_id, item_id), params={"format": "pdf"})

    def upload_temp(self, ext: str, data: bytes) -> tuple[str, str]:
        if ext not in WORD_EXTS:
            raise GraphError("Extensão não permitida para upload temporário.")
        temp_name = f"{TEMP_PREFIX}{uuid.uuid4().hex}{ext}"
        body = self._json_ok(
            self._graph(
                "PUT",
                f"/me/drive/root:/{temp_name}:/content",
                params={"@microsoft.graph.conflictBehavior": "fail"},
                data=data,
                extra_headers={"Content-Type": "application/octet-stream"},
            )
        )
        return _check_id(body.get("id")), temp_name

    def delete_item(self, item_id: str) -> None:
        resp = self._graph("DELETE", f"/me/drive/items/{quote(_check_id(item_id), safe='!')}")
        try:
            if resp.status_code not in (200, 204):
                raise _error_for(resp)
        finally:
            _close(resp)


def _close(resp) -> None:
    try:
        resp.close()
    except Exception:
        pass


# ── Casos de uso ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ImportResult:
    name: str
    pdf_bytes: bytes = field(repr=False)
    converted: bool
    source_name: str


@dataclass(frozen=True)
class WordConversionResult:
    name: str
    pdf_bytes: bytes = field(repr=False)
    temp_name: str
    cleanup_ok: bool
    cleanup_error: str | None = None


def _pdf_name(name: str) -> str:
    stem = PurePosixPath(name.replace("\\", "/")).stem or "documento"
    return f"{stem}.pdf"


def _word_too_big(name: str, size: int) -> GraphError:
    return GraphError(
        f"'{name}' tem {size / (1024 * 1024):.1f} MB; a conversão Word→PDF do Microsoft Graph aceita até 2 MB."
    )


def import_from_share_link(client: GraphClient, url: str) -> ImportResult:
    """Resolve link SharePoint/OneDrive. PDF: download. Word: conversão read-only (sem upload/exclusão)."""
    ref = client.resolve_share(url)
    if ref.kind == "word":
        if ref.size > MAX_WORD_CONVERSION_BYTES:
            raise _word_too_big(ref.name, ref.size)
        data = client.convert_to_pdf(ref.drive_id, ref.item_id)
        return ImportResult(_pdf_name(ref.name), data, True, ref.name)
    if ref.size > client.max_download_bytes:
        raise GraphError(
            f"'{ref.name}' excede o limite de {client.max_download_bytes // (1024 * 1024)} MB por arquivo."
        )
    data = client.download_content(ref.drive_id, ref.item_id)
    return ImportResult(ref.name, data, False, ref.name)


def convert_local_word(client: GraphClient, filename: str, data: bytes, consent: bool) -> WordConversionResult:
    """Envia o Word ao OneDrive do usuário (nome UUID), converte e exclui o item criado."""
    if not consent:
        raise ConsentRequiredError("Confirme o consentimento para envio temporário ao seu OneDrive.")
    ext = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
    if ext not in WORD_EXTS:
        raise GraphError("Apenas arquivos .doc e .docx podem ser convertidos.")
    if not data:
        raise GraphError(f"'{filename}' está vazio.")
    if len(data) > MAX_WORD_CONVERSION_BYTES:
        raise _word_too_big(filename, len(data))

    item_id, temp_name = client.upload_temp(ext, data)
    pdf: bytes | None = None
    conv_error: GraphError | None = None
    try:
        pdf = client.convert_to_pdf(None, item_id)
    except GraphError as exc:
        conv_error = exc
    finally:
        cleanup_error = None
        try:
            client.delete_item(item_id)
        except GraphError as exc:
            cleanup_error = (
                f"Não foi possível excluir o arquivo temporário '{temp_name}' da raiz do seu OneDrive ({exc}). "
                "Exclua-o manualmente."
            )
    if conv_error is not None:
        msg = str(conv_error)
        if cleanup_error:
            msg += " " + cleanup_error
        raise type(conv_error)(msg)
    assert pdf is not None
    return WordConversionResult(_pdf_name(filename), pdf, temp_name, cleanup_error is None, cleanup_error)
