"""Link anônimo do SharePoint: validação, download real via urllib e mensagens.

O servidor local simula o SharePoint (redirect com cookie, Content-Disposition, página de
login). `_allow` é injetado só para aceitar 127.0.0.1 nos testes; produção usa a allowlist.
"""
from __future__ import annotations

import http.server
import threading
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from conftest import make_pdf
from montar_documento import sharepoint_link as spl
from test_converter import make_docx

PDF = make_pdf([111])
DOCX = make_docx(["Protocolo"])


# ── validação de URL ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "https://empresa.sharepoint.com/:w:/s/Qualidade/EAbc123?e=xyz",
    "https://empresa-my.sharepoint.com/:b:/g/personal/ana/EAbc?e=1",
    "  https://EMPRESA.SharePoint.com/:w:/r/sites/x/doc.docx  ",
])
def test_accepts_sharepoint_https_links_and_forces_download(url):
    out = spl.normalize_url(url)
    parts = urlsplit(out)
    assert parts.scheme == "https" and parts.hostname.endswith(".sharepoint.com")
    assert parse_qs(parts.query)["download"] == ["1"]


def test_keeps_existing_query_and_replaces_download_flag():
    out = spl.normalize_url("https://a.sharepoint.com/:w:/s/x/E1?e=abc&download=0")
    q = parse_qs(urlsplit(out).query)
    assert q["e"] == ["abc"] and q["download"] == ["1"]


@pytest.mark.parametrize("url", [
    "", "texto", "http://empresa.sharepoint.com/:w:/s/x/E1",
    "https://sharepoint.com.evil.com/x", "https://evilsharepoint.com/x",
    "https://empresa.sharepoint.com.evil.com/x", "https://user@empresa.sharepoint.com/x",
    "https://empresa.sharepoint.com:8443/x", "https://127.0.0.1/x", "file:///etc/passwd",
    "https://drive.google.com/file/d/1",
])
def test_rejects_non_sharepoint_links(url):
    with pytest.raises(spl.SharePointLinkError, match="SharePoint"):
        spl.normalize_url(url)


# ── servidor simulado ────────────────────────────────────────────────────────

class _Handler(http.server.BaseHTTPRequestHandler):
    routes: dict = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        route = self.routes.get(path)
        if route is None:
            self.send_response(404)
            self.end_headers()
            return
        status, headers, body = route(self)
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def server():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    _Handler.routes = {}
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield base, _Handler.routes
    httpd.shutdown()


def _allow_local(url):
    return urlsplit(url).hostname == "127.0.0.1"


def _get(url, **kw):
    return spl.download_shared_file(url, max_bytes=kw.pop("max_bytes", 5 * 1024 * 1024), _allow=_allow_local, **kw)


def test_follows_guest_redirect_with_cookie_and_reads_filename(server):
    base, routes = server
    routes["/:w:/s/x/E1"] = lambda h: (302, {"Location": "/guestaccess", "Set-Cookie": "FedAuth=ok; Path=/"}, b"")
    routes["/guestaccess"] = lambda h: (
        (200, {"Content-Type": "application/octet-stream",
               "Content-Disposition": "attachment; filename*=UTF-8''Protocolo%20Valida%C3%A7%C3%A3o.docx"}, DOCX)
        if "FedAuth=ok" in (h.headers.get("Cookie") or "") else (403, {}, b"")
    )
    f = _get(base + "/:w:/s/x/E1?download=1")
    assert f.kind == "word" and f.name == "Protocolo Validação.docx" and f.data == DOCX


def test_name_from_final_redirect_path_like_real_sharepoint(server):
    # Comportamento observado no SharePoint real: 302 para o caminho do arquivo, sem
    # Content-Disposition, e o PDF servido como application/pdf.
    base, routes = server
    routes["/:b:/g/personal/ana/EbX"] = lambda h: (
        302, {"Location": "/personal/ana/Documents/Mobilit%c4%83%c8%9bi/Subject%20Topics%20(1).pdf?ga=1"}, b"")
    routes[unquote("/personal/ana/Documents/Mobilit%c4%83%c8%9bi/Subject%20Topics%20(1).pdf")] = lambda h: (
        200, {"Content-Type": "application/pdf"}, PDF)
    f = _get(base + "/:b:/g/personal/ana/EbX?e=1&download=1")
    assert f.kind == "pdf" and f.name == "Subject Topics (1).pdf"


def test_pdf_detected_by_content_and_fallback_name(server):
    base, routes = server
    routes["/f"] = lambda h: (200, {"Content-Type": "application/octet-stream"}, PDF)
    f = _get(base + "/f")
    assert f.kind == "pdf" and f.name.endswith(".pdf") and f.data == PDF


def test_wrong_extension_is_fixed_from_content(server):
    base, routes = server
    routes["/f"] = lambda h: (200, {"Content-Disposition": 'attachment; filename="../../ata"'}, PDF)
    f = _get(base + "/f")
    assert f.name == "ata.pdf"


def test_html_login_page_gives_login_message(server):
    base, routes = server
    routes["/f"] = lambda h: (200, {"Content-Type": "text/html"}, b"<html>Sign in to your account</html>")
    with pytest.raises(spl.SharePointLinkError, match="Qualquer pessoa"):
        _get(base + "/f")


@pytest.mark.parametrize("status", [401, 403])
def test_forbidden_gives_login_message(server, status):
    base, routes = server
    routes["/f"] = lambda h: (status, {}, b"")
    with pytest.raises(spl.SharePointLinkError, match="Qualquer pessoa"):
        _get(base + "/f")


def test_redirect_to_microsoft_login_gives_login_message(server):
    base, routes = server
    routes["/f"] = lambda h: (302, {"Location": "https://login.microsoftonline.com/common/oauth2"}, b"")
    with pytest.raises(spl.SharePointLinkError, match="Qualquer pessoa"):
        _get(base + "/f")


def test_redirect_to_other_host_is_blocked(server):
    base, routes = server
    routes["/f"] = lambda h: (302, {"Location": "http://169.254.169.254/latest/meta-data"}, b"")
    with pytest.raises(spl.SharePointLinkError, match="não permitido"):
        _get(base + "/f")


def test_not_found_message(server):
    base, _ = server
    with pytest.raises(spl.SharePointLinkError, match="não encontrado"):
        _get(base + "/nada")


def test_size_limit_stops_download(server):
    base, routes = server
    routes["/f"] = lambda h: (200, {}, b"%PDF-" + b"0" * 4000)
    with pytest.raises(spl.SharePointLinkError, match="MB"):
        _get(base + "/f", max_bytes=1000)


def test_unsupported_content(server):
    base, routes = server
    routes["/f"] = lambda h: (200, {"Content-Disposition": 'attachment; filename="planilha.xlsx"'}, b"PK\x03\x04xx")
    with pytest.raises(spl.SharePointLinkError, match="PDF ou Word"):
        _get(base + "/f")


def test_default_allowlist_blocks_local_server(server):
    base, routes = server
    routes["/f"] = lambda h: (200, {}, PDF)
    with pytest.raises(spl.SharePointLinkError):
        spl.download_shared_file(base + "/f", max_bytes=1024 * 1024)
