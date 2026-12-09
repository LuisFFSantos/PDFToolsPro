"""Baixar um arquivo por link anônimo do SharePoint ("Qualquer pessoa com o link").

Sem login e sem Microsoft Graph: o link recebe `download=1` e o servidor do app baixa o
arquivo. Só aceita https em *.sharepoint.com, inclusive em cada redirecionamento, para
que um link colado não faça o servidor acessar outros endereços. Sem Streamlit.
"""
from __future__ import annotations

import http.cookiejar
import io
import re
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from email.message import Message
from pathlib import PurePosixPath, PureWindowsPath
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

DEFAULT_TIMEOUT = 30
_CHUNK = 256 * 1024
_LOGIN_HOSTS = ("login.microsoftonline.com", "login.live.com", "login.windows.net")
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

MSG_INVALID = "Cole um link https do SharePoint (endereço terminado em sharepoint.com)."
MSG_LOGIN = (
    "O SharePoint pediu login para este link. Gere um link do tipo 'Qualquer pessoa com o link' "
    "ou baixe o arquivo e envie pelo campo acima."
)


class SharePointLinkError(ValueError):
    """Mensagem pronta para exibir ao usuário."""


@dataclass(frozen=True)
class SharedFile:
    name: str
    data: bytes
    kind: str  # "pdf" | "word"


def is_allowed_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and host.endswith(".sharepoint.com")
        and re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com", host) is not None
        and not parts.username
        and not parts.password
        and port in (None, 443)
    )


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not is_allowed_url(url):
        raise SharePointLinkError(MSG_INVALID)
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() != "download"]
    query.append(("download", "1"))
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, urlencode(query), ""))


def _make_redirect_handler(allow):
    class _Redirect(urllib.request.HTTPRedirectHandler):
        max_redirections = 8

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            host = (urlsplit(newurl).hostname or "").lower()
            if host in _LOGIN_HOSTS:
                raise SharePointLinkError(MSG_LOGIN)
            if not allow(newurl):
                raise SharePointLinkError("O link redirecionou para um endereço não permitido.")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return _Redirect


def _clean_name(name: str | None) -> str | None:
    if not name:
        return None
    name = PureWindowsPath(PurePosixPath(name).name).name.strip().strip(".")
    return name or None


def _filename(headers, final_url: str) -> str | None:
    raw = headers.get("Content-Disposition")
    if raw:
        msg = Message()
        msg["Content-Disposition"] = raw
        name = _clean_name(msg.get_filename())  # trata filename* (RFC 2231) e filename
        if name:
            return name
    # O SharePoint redireciona o link para o caminho real do arquivo e não envia
    # Content-Disposition: o nome vem do último segmento da URL final.
    name = _clean_name(unquote(urlsplit(final_url).path.rsplit("/", 1)[-1]))
    if name and PurePosixPath(name).suffix.lower() in (".pdf", ".doc", ".docx"):
        return name
    return None


def _kind(data: bytes) -> str | None:
    if data.lstrip()[:5] == b"%PDF-":
        return "pdf"
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return "word" if "word/document.xml" in z.namelist() else None
        except (zipfile.BadZipFile, OSError, ValueError):
            return None
    if data.startswith(_OLE_MAGIC) or data.lstrip()[:5] == b"{\\rtf":
        return "word"
    return None


def _final_name(name: str | None, kind: str, data: bytes) -> str:
    stem, ext = "documento_sharepoint", ""
    if name:
        p = PurePosixPath(name)
        stem, ext = (p.stem or stem), p.suffix.lower()
    if kind == "pdf":
        return f"{stem}.pdf"
    if ext in (".doc", ".docx"):
        return f"{stem}{ext}"
    return f"{stem}.docx" if data[:4] == b"PK\x03\x04" else f"{stem}.doc"


def download_shared_file(url: str, *, max_bytes: int, timeout: int = DEFAULT_TIMEOUT, _allow=None) -> SharedFile:
    """Baixa o arquivo do link. `_allow` existe só para testes com servidor local."""
    allow = _allow or is_allowed_url
    if _allow is None:
        url = normalize_url(url)
    elif not allow(url):
        raise SharePointLinkError(MSG_INVALID)

    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        _make_redirect_handler(allow),
    )
    req = urllib.request.Request(url, headers={"User-Agent": "PDFToolsPro/1.0", "Accept": "*/*"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            buf = bytearray()
            while True:
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > max_bytes:
                    raise SharePointLinkError(
                        f"O arquivo do link passa de {max_bytes / (1024 * 1024):.0f} MB."
                    )
            headers = resp.headers
            final_url = resp.geturl()
    except SharePointLinkError:
        raise
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise SharePointLinkError(MSG_LOGIN) from None
        if exc.code == 404:
            raise SharePointLinkError("Arquivo não encontrado ou link expirado.") from None
        raise SharePointLinkError(f"O SharePoint respondeu com erro {exc.code}.") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SharePointLinkError(f"Não foi possível acessar o link ({type(exc).__name__}).") from None

    data = bytes(buf)
    kind = _kind(data)
    if kind is None:
        if "text/html" in ctype or data.lstrip()[:1] == b"<":
            raise SharePointLinkError(MSG_LOGIN)
        raise SharePointLinkError("O link não aponta para um PDF ou Word (DOC/DOCX).")
    return SharedFile(_final_name(_filename(headers, final_url), kind, data), data, kind)
