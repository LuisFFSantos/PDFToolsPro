"""Cliente Microsoft Graph — testes de protocolo com HTTP falso.

Não provam integração real (ver README: teste manual com conta Microsoft).
"""
from __future__ import annotations

import re

import pytest
import requests

from conftest import make_pdf
from fakes import FakeResponse, FakeSession
from montar_documento.graph import (
    GRAPH_BASE,
    MAX_WORD_CONVERSION_BYTES,
    AuthExpiredError,
    ConsentRequiredError,
    GraphClient,
    GraphError,
    InvalidLinkError,
    convert_local_word,
    encode_sharing_url,
    import_from_share_link,
    is_allowed_download_url,
    validate_share_url,
)

TOKEN = "TOKEN-SUPER-SECRETO"
PDF = make_pdf([100, 200])


def client(*responses, max_bytes=10_000_000):
    http = FakeSession(list(responses))
    return GraphClient(TOKEN, session=http, max_download_bytes=max_bytes), http


def item_json(name="Contrato.docx", size=1000, drive="b!drive_1", item="01ITEM", folder=False):
    body = {"id": item, "name": name, "size": size, "parentReference": {"driveId": drive}}
    if folder:
        body["folder"] = {"childCount": 2}
    else:
        body["file"] = {"mimeType": "application/octet-stream"}
    return body


def redirect(location, status=302):
    return FakeResponse(status, headers={"Location": location})


# ── Links ────────────────────────────────────────────────────────────────────

def test_encode_sharing_url_matches_microsoft_docs_example():
    url = "https://onedrive.live.com/redir?resid=1231244193912!12&authKey=1201919!12921!1"
    assert encode_sharing_url(url) == "u!aHR0cHM6Ly9vbmVkcml2ZS5saXZlLmNvbS9yZWRpcj9yZXNpZD0xMjMxMjQ0MTkzOTEyITEyJmF1dGhLZXk9MTIwMTkxOSExMjkyMSEx"


def test_encode_sharing_url_is_base64url_without_padding():
    enc = encode_sharing_url("https://contoso.sharepoint.com/:w:/s/x/a?b=~~~")
    assert enc.startswith("u!")
    assert not re.search(r"[=+/]", enc[2:])


@pytest.mark.parametrize(
    "url",
    [
        "https://contoso.sharepoint.com/:w:/s/Equipe/EaBcD123?e=xyz",
        "https://contoso-my.sharepoint.com/:b:/g/personal/ana_contoso_com/EQx",
        "https://1drv.ms/w/s!AbCdEf",
        "https://onedrive.live.com/redir?resid=123!4&authkey=!x",
        "  https://contoso.sharepoint.com/sites/x/Shared%20Documents/a.docx  ",
    ],
)
def test_validate_share_url_accepts_microsoft_hosts(url):
    assert validate_share_url(url) == url.strip()


@pytest.mark.parametrize(
    "url",
    [
        "http://contoso.sharepoint.com/a",
        "https://evil.com/a",
        "https://sharepoint.com.evil.com/a",
        "https://evil.com/?u=https://contoso.sharepoint.com",
        "https://user:pw@contoso.sharepoint.com/a",
        "https://contoso.sharepoint.com:8443/a",
        "https://sharepoint.com/a",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://127.0.0.1/a",
        "https://contoso.sharepoint.com/" + "a" * 3000,
        "",
        None,
    ],
)
def test_validate_share_url_rejects_others(url):
    with pytest.raises(InvalidLinkError):
        validate_share_url(url)


@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://contoso.sharepoint.com/_layouts/15/download.aspx?x", True),
        ("https://public.am.files.1drv.com/y4m", True),
        ("https://southcentralus1-mediap.svc.ms/transform/pdf?x", True),
        ("http://contoso.sharepoint.com/x", False),
        ("https://evil.com/x", False),
        ("https://svc.ms.evil.com/x", False),
        ("https://user@contoso.sharepoint.com/x", False),
    ],
)
def test_download_allowlist(url, ok):
    assert is_allowed_download_url(url) is ok


# ── Resolução de link ────────────────────────────────────────────────────────

def test_resolve_share_calls_only_graph_with_bearer():
    gc, http = client(FakeResponse(200, item_json()))
    url = "https://contoso.sharepoint.com/:w:/s/Equipe/EaBcD123"
    ref = gc.resolve_share(url)
    assert len(http.calls) == 1
    call = http.calls[0]
    assert call.method == "GET"
    assert call.url == f"{GRAPH_BASE}/shares/{encode_sharing_url(url)}/driveItem"
    assert call.headers["Authorization"] == f"Bearer {TOKEN}"
    assert call.kwargs.get("allow_redirects") is False
    assert "timeout" in call.kwargs
    assert ref.drive_id == "b!drive_1" and ref.item_id == "01ITEM"
    assert ref.kind == "word" and ref.name == "Contrato.docx"


def test_resolve_share_rejects_invalid_link_before_network():
    gc, http = client()
    with pytest.raises(InvalidLinkError):
        gc.resolve_share("https://evil.com/x")
    assert http.calls == []


def test_resolve_share_rejects_folder():
    gc, _ = client(FakeResponse(200, item_json(name="Pasta", folder=True)))
    with pytest.raises(GraphError, match="pasta"):
        gc.resolve_share("https://contoso.sharepoint.com/:f:/s/x/abc")


def test_resolve_share_rejects_unsupported_extension():
    gc, _ = client(FakeResponse(200, item_json(name="planilha.xlsx")))
    with pytest.raises(GraphError, match="xlsx|suportado"):
        gc.resolve_share("https://contoso.sharepoint.com/:x:/s/x/abc")


def test_resolve_share_rejects_suspicious_ids():
    gc, _ = client(FakeResponse(200, item_json(item="../../me/drive")))
    with pytest.raises(GraphError):
        gc.resolve_share("https://contoso.sharepoint.com/:w:/s/x/abc")


# ── Download / conversão ─────────────────────────────────────────────────────

def test_download_follows_redirect_without_bearer():
    final = FakeResponse(200, body=PDF, headers={"Content-Length": str(len(PDF))})
    gc, http = client(redirect("https://contoso.sharepoint.com/_layouts/15/download.aspx?t=1"), final)
    data = gc.download_content("b!drive_1", "01ITEM")
    assert data == PDF
    first, second = http.calls
    assert first.url == f"{GRAPH_BASE}/drives/b!drive_1/items/01ITEM/content"
    assert first.headers["Authorization"].startswith("Bearer ")
    assert "Authorization" not in second.headers
    assert second.url.startswith("https://contoso.sharepoint.com/")
    assert final.closed


def test_convert_requests_format_pdf():
    gc, http = client(redirect("https://x-mediap.svc.ms/transform/pdf"), FakeResponse(200, body=PDF))
    assert gc.convert_to_pdf("b!drive_1", "01ITEM") == PDF
    assert http.calls[0].url == f"{GRAPH_BASE}/drives/b!drive_1/items/01ITEM/content"
    assert http.calls[0].params == {"format": "pdf"}


def test_redirect_to_unlisted_host_is_refused():
    gc, http = client(redirect("https://evil.com/steal"))
    with pytest.raises(GraphError):
        gc.download_content("b!d", "01I")
    assert len(http.calls) == 1


def test_redirect_to_http_is_refused():
    gc, http = client(redirect("http://contoso.sharepoint.com/x"))
    with pytest.raises(GraphError):
        gc.download_content("b!d", "01I")
    assert len(http.calls) == 1


def test_too_many_redirects():
    loc = "https://contoso.sharepoint.com/x"
    gc, http = client(*[redirect(loc) for _ in range(10)])
    with pytest.raises(GraphError, match="redirecionamento"):
        gc.download_content("b!d", "01I")
    assert len(http.calls) <= 5


def test_stream_limit_enforced_while_reading():
    big = FakeResponse(200, body=b"%PDF-" + b"x" * 500)
    gc, _ = client(big, max_bytes=100)
    with pytest.raises(GraphError, match="limite"):
        gc.download_content("b!d", "01I")
    assert big.bytes_read <= 100 + big.chunk_size
    assert big.closed


def test_content_length_limit_enforced_before_reading():
    big = FakeResponse(200, body=b"x" * 50, headers={"Content-Length": "999999"})
    gc, _ = client(big, max_bytes=100)
    with pytest.raises(GraphError, match="limite"):
        gc.download_content("b!d", "01I")
    assert big.bytes_read == 0


def test_401_raises_auth_expired():
    gc, _ = client(FakeResponse(401, {"error": {"code": "InvalidAuthenticationToken", "message": "expired"}}))
    with pytest.raises(AuthExpiredError):
        gc.resolve_share("https://contoso.sharepoint.com/:w:/s/x/abc")


@pytest.mark.parametrize("status,frag", [(403, "permiss"), (404, "encontrad"), (429, "Muitas"), (500, "Microsoft"), (406, "convers")])
def test_http_errors_are_friendly_and_never_leak_token(status, frag):
    gc, _ = client(FakeResponse(status, {"error": {"code": "x", "message": f"echo {TOKEN}"}}, headers={"Retry-After": "7"}))
    with pytest.raises(GraphError) as exc:
        gc.resolve_share("https://contoso.sharepoint.com/:w:/s/x/abc")
    assert frag.lower() in str(exc.value).lower()
    assert TOKEN not in str(exc.value)


def test_network_errors_are_wrapped_without_token():
    gc, _ = client(requests.ConnectionError(f"falhou com {TOKEN}"))
    with pytest.raises(GraphError) as exc:
        gc.resolve_share("https://contoso.sharepoint.com/:w:/s/x/abc")
    assert TOKEN not in str(exc.value)


def test_client_repr_hides_token():
    gc, _ = client()
    assert TOKEN not in repr(gc)


# ── Importar link SharePoint ─────────────────────────────────────────────────

def test_import_pdf_link_downloads_without_modifying_original():
    gc, http = client(
        FakeResponse(200, item_json(name="Laudo.pdf", size=len(PDF))),
        redirect("https://contoso.sharepoint.com/dl"),
        FakeResponse(200, body=PDF),
    )
    res = import_from_share_link(gc, "https://contoso.sharepoint.com/:b:/s/x/abc")
    assert res.pdf_bytes == PDF and res.name == "Laudo.pdf" and res.converted is False
    assert [c.method for c in http.calls] == ["GET", "GET", "GET"]
    assert http.calls[1].params in (None, {})


def test_import_word_link_converts_read_only():
    gc, http = client(
        FakeResponse(200, item_json(name="Contrato.docx", size=1000)),
        redirect("https://x-mediap.svc.ms/t"),
        FakeResponse(200, body=PDF),
    )
    res = import_from_share_link(gc, "https://contoso.sharepoint.com/:w:/s/x/abc")
    assert res.converted is True and res.pdf_bytes == PDF
    assert res.name == "Contrato.pdf"
    assert {c.method for c in http.calls} == {"GET"}
    assert http.calls[1].params == {"format": "pdf"}


def test_import_word_link_over_2mb_rejected_before_conversion():
    gc, http = client(FakeResponse(200, item_json(name="Grande.docx", size=MAX_WORD_CONVERSION_BYTES + 1)))
    with pytest.raises(GraphError, match="2 MB"):
        import_from_share_link(gc, "https://contoso.sharepoint.com/:w:/s/x/abc")
    assert len(http.calls) == 1


def test_import_pdf_link_over_limit_rejected_before_download():
    gc, http = client(FakeResponse(200, item_json(name="Enorme.pdf", size=10**9)), max_bytes=1000)
    with pytest.raises(GraphError, match="limite"):
        import_from_share_link(gc, "https://contoso.sharepoint.com/:b:/s/x/abc")
    assert len(http.calls) == 1


# ── Word local: upload temporário → conversão → exclusão ────────────────────

def test_convert_local_word_requires_consent():
    gc, http = client()
    with pytest.raises(ConsentRequiredError):
        convert_local_word(gc, "a.docx", b"PK..", consent=False)
    assert http.calls == []


def test_convert_local_word_rejects_over_2mb_before_upload():
    gc, http = client()
    with pytest.raises(GraphError, match="2 MB"):
        convert_local_word(gc, "a.docx", b"x" * (MAX_WORD_CONVERSION_BYTES + 1), consent=True)
    assert http.calls == []


def test_convert_local_word_rejects_wrong_extension():
    gc, http = client()
    with pytest.raises(GraphError):
        convert_local_word(gc, "a.exe", b"x", consent=True)
    assert http.calls == []


def test_convert_local_word_happy_path_upload_convert_delete():
    gc, http = client(
        FakeResponse(201, {"id": "01TEMP", "name": "x"}),
        redirect("https://x-mediap.svc.ms/t"),
        FakeResponse(200, body=PDF),
        FakeResponse(204),
    )
    res = convert_local_word(gc, "Proposta Final.docx", b"PK-docx", consent=True)
    assert res.pdf_bytes == PDF
    assert res.name == "Proposta Final.pdf"
    assert res.cleanup_ok is True and res.cleanup_error is None
    put, conv, dl, delete = http.calls
    m = re.fullmatch(
        re.escape(GRAPH_BASE) + r"/me/drive/root:/PDFToolsPro-tmp-([0-9a-f]{32})\.docx:/content", put.url
    )
    assert put.method == "PUT" and m, put.url
    assert put.params == {"@microsoft.graph.conflictBehavior": "fail"}
    assert put.data == b"PK-docx"
    assert conv.url == f"{GRAPH_BASE}/me/drive/items/01TEMP/content" and conv.params == {"format": "pdf"}
    assert "Authorization" not in dl.headers
    assert delete.method == "DELETE" and delete.url == f"{GRAPH_BASE}/me/drive/items/01TEMP"
    assert res.temp_name == f"PDFToolsPro-tmp-{m.group(1)}.docx"


def test_convert_local_word_uses_random_path_each_time():
    names = set()
    for _ in range(2):
        gc, http = client(
            FakeResponse(201, {"id": "01TEMP"}), FakeResponse(200, body=PDF), FakeResponse(204)
        )
        names.add(convert_local_word(gc, "a.doc", b"D0CF", consent=True).temp_name)
    assert len(names) == 2 and all(n.endswith(".doc") for n in names)


def test_convert_local_word_deletes_even_if_conversion_fails():
    gc, http = client(
        FakeResponse(201, {"id": "01TEMP"}),
        FakeResponse(406, {"error": {"code": "notSupported", "message": "x"}}),
        FakeResponse(204),
    )
    with pytest.raises(GraphError):
        convert_local_word(gc, "a.docx", b"PK", consent=True)
    assert http.calls[-1].method == "DELETE"
    assert http.calls[-1].url.endswith("/me/drive/items/01TEMP")


def test_convert_local_word_reports_cleanup_failure_without_hiding():
    gc, _ = client(
        FakeResponse(201, {"id": "01TEMP"}),
        FakeResponse(200, body=PDF),
        FakeResponse(403, {"error": {"code": "accessDenied"}}),
    )
    res = convert_local_word(gc, "a.docx", b"PK", consent=True)
    assert res.pdf_bytes == PDF
    assert res.cleanup_ok is False
    assert res.temp_name in res.cleanup_error


def test_convert_local_word_no_delete_when_upload_fails():
    gc, http = client(FakeResponse(403, {"error": {"code": "accessDenied"}}))
    with pytest.raises(GraphError):
        convert_local_word(gc, "a.docx", b"PK", consent=True)
    assert [c.method for c in http.calls] == ["PUT"]


def test_all_authorized_calls_target_graph_v1_only():
    gc, http = client(
        FakeResponse(201, {"id": "01TEMP"}),
        redirect("https://x-mediap.svc.ms/t"),
        FakeResponse(200, body=PDF),
        FakeResponse(204),
    )
    convert_local_word(gc, "a.docx", b"PK", consent=True)
    for c in http.calls:
        if "Authorization" in c.headers:
            assert c.url.startswith(GRAPH_BASE + "/")
    assert GRAPH_BASE == "https://graph.microsoft.com/v1.0"
