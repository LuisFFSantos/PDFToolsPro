"""Fluxos da tela com Graph mockado (prova a fiação da UI, não a integração real)."""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from conftest import make_pdf, widths_of
from montar_documento import graph as md_graph
from montar_documento.auth import TokenInfo

MONTAR = str(Path(__file__).parent / "apps" / "montar_app.py")
CID = "11111111-2222-3333-4444-555555555555"
PDF = make_pdf([123, 456])


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv("PDFTOOLS_MS_CLIENT_ID", raising=False)


def _connected_app(state=None):
    at = AppTest.from_file(MONTAR, default_timeout=30)
    at.secrets["microsoft"] = {"client_id": CID}
    at.session_state["md_auth_token"] = TokenInfo("AT", time.time() + 3600)
    for k, v in (state or {}).items():
        at.session_state[k] = v
    return at.run()


def _btn(at, key):
    return next(b for b in at.button if b.key == key)


def test_word_conversion_requires_consent_then_adds_pdf_and_keeps_cleanup_warning(monkeypatch):
    calls = []

    def fake_convert(client, name, data, consent):
        calls.append((name, data, consent))
        return md_graph.WordConversionResult("Contrato.pdf", PDF, "PDFToolsPro-tmp-abc.docx", False, "falhou limpeza X")

    monkeypatch.setattr(md_graph, "convert_local_word", fake_convert)
    at = _connected_app({"md_pending_word": [{"pid": "p1", "name": "Contrato.docx", "data": b"PK"}]})
    assert not at.exception
    assert _btn(at, "md_convert_word").disabled  # sem consentimento
    at.checkbox(key="md_consent").check().run()
    _btn(at, "md_convert_word").click().run()
    assert not at.exception
    assert calls == [("Contrato.docx", b"PK", True)]
    ws = at.session_state["md_workspace"]
    assert widths_of(ws.build_pdf()) == [123, 456]
    assert at.session_state["md_pending_word"] == []
    at.run()  # aviso de limpeza continua visível após rerun
    assert any("falhou limpeza X" in w.value for w in at.warning)


def test_word_conversion_blocked_without_login():
    at = AppTest.from_file(MONTAR, default_timeout=30)
    at.secrets["microsoft"] = {"client_id": CID}
    at.session_state["md_pending_word"] = [{"pid": "p1", "name": "a.docx", "data": b"PK"}]
    at.run()
    assert _btn(at, "md_convert_word").disabled
    assert any("Conecte" in w.value for w in at.warning)


def test_import_link_adds_document(monkeypatch):
    seen = {}

    def fake_import(client, url):
        seen["url"] = url
        return md_graph.ImportResult("Laudo.pdf", PDF, False, "Laudo.pdf")

    monkeypatch.setattr(md_graph, "import_from_share_link", fake_import)
    at = _connected_app()
    at.text_input(key="md_link_input").set_value("https://contoso.sharepoint.com/:b:/s/x/abc")
    _btn(at, "md_import_link").click().run()
    assert not at.exception
    assert seen["url"] == "https://contoso.sharepoint.com/:b:/s/x/abc"
    ws = at.session_state["md_workspace"]
    assert [d.origin for d in ws.documents.values()] == ["sharepoint"]


def test_import_link_auth_expired_disconnects(monkeypatch):
    def fake_import(client, url):
        raise md_graph.AuthExpiredError("Sessão Microsoft expirada")

    monkeypatch.setattr(md_graph, "import_from_share_link", fake_import)
    at = _connected_app()
    at.text_input(key="md_link_input").set_value("https://contoso.sharepoint.com/:b:/s/x/abc")
    _btn(at, "md_import_link").click().run()
    assert not at.exception
    assert "md_auth_token" not in at.session_state.filtered_state
    assert [b for b in at.button if b.key == "md_login"]
    assert any("expirada" in e.value for e in at.error)


def test_import_invalid_pdf_from_graph_is_rejected(monkeypatch):
    monkeypatch.setattr(
        md_graph, "import_from_share_link", lambda c, u: md_graph.ImportResult("x.pdf", b"lixo", False, "x.pdf")
    )
    at = _connected_app()
    at.text_input(key="md_link_input").set_value("https://contoso.sharepoint.com/:b:/s/x/abc")
    _btn(at, "md_import_link").click().run()
    assert not at.exception
    assert at.session_state["md_workspace"].pages == []
    assert at.error
