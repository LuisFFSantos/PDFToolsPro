"""Fluxos Word → PDF → assinatura na mesma tela.

AppTest pré-carrega o Word e simula o retorno do uploader (sem suporte a uploads/JS).
Inclui conversor mockado para organização e conversão real com LibreOffice quando disponível.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from conftest import make_pdf, rotations_of, widths_of
from montar_documento import converter as md_conv
from test_converter import HAS_LO, make_docx

MONTAR = str(Path(__file__).parent / "apps" / "montar_app.py")
PDF = make_pdf([123, 456])


def _app(state=None):
    at = AppTest.from_file(MONTAR, default_timeout=30)
    for k, v in (state or {}).items():
        at.session_state[k] = v
    return at.run()


def _btn(at, key):
    return next(b for b in at.button if b.key == key)


def _pending(*names):
    return {"md_pending_word": [{"pid": f"p{i}", "name": n, "data": b"PK"} for i, n in enumerate(names)]}


def test_word_conversion_adds_pdf_without_login(monkeypatch):
    calls = []

    def fake_convert(name, data, timeout=md_conv.DEFAULT_TIMEOUT):
        calls.append((name, data))
        return PDF

    monkeypatch.setattr(md_conv, "is_available", lambda: True)
    monkeypatch.setattr(md_conv, "convert_word_to_pdf", fake_convert)
    at = _app(_pending("Contrato.docx"))
    assert not at.exception
    assert not _btn(at, "md_convert_word").disabled
    _btn(at, "md_convert_word").click().run()
    assert not at.exception
    assert calls == [("Contrato.docx", b"PK")]
    ws = at.session_state["md_workspace"]
    assert widths_of(ws.build_pdf()) == [123, 456]
    assert [d.name for d in ws.documents.values()] == ["Contrato.pdf"]
    assert [d.origin for d in ws.documents.values()] == ["word-local"]
    assert at.session_state["md_pending_word"] == []
    assert [b for b in at.get("download_button")]  # "Baixar PDF convertido"


def test_conversion_error_keeps_file_pending_and_continues(monkeypatch):
    def fake_convert(name, data, timeout=md_conv.DEFAULT_TIMEOUT):
        if name == "ruim.docx":
            raise md_conv.ConversionError("Não foi possível converter 'ruim.docx'.")
        return PDF

    monkeypatch.setattr(md_conv, "is_available", lambda: True)
    monkeypatch.setattr(md_conv, "convert_word_to_pdf", fake_convert)
    at = _app(_pending("ruim.docx", "bom.docx"))
    _btn(at, "md_convert_word").click().run()
    assert not at.exception
    assert any("ruim.docx" in e.value for e in at.error)
    assert [w["name"] for w in at.session_state["md_pending_word"]] == ["ruim.docx"]
    assert [d.name for d in at.session_state["md_workspace"].documents.values()] == ["bom.pdf"]


def test_invalid_pdf_from_converter_is_rejected(monkeypatch):
    monkeypatch.setattr(md_conv, "is_available", lambda: True)
    monkeypatch.setattr(md_conv, "convert_word_to_pdf", lambda n, d, timeout=0: b"lixo")
    at = _app(_pending("a.docx"))
    _btn(at, "md_convert_word").click().run()
    assert not at.exception
    assert at.session_state["md_workspace"].pages == []
    assert at.error


def test_button_disabled_when_libreoffice_missing(monkeypatch):
    monkeypatch.setattr(md_conv, "is_available", lambda: False)
    at = _app(_pending("a.docx"))
    assert not at.exception
    assert _btn(at, "md_convert_word").disabled
    assert any("LibreOffice" in w.value for w in at.warning)


def test_protocol_signature_flow_in_same_screen(monkeypatch):
    monkeypatch.setattr(md_conv, "is_available", lambda: True)
    monkeypatch.setattr(md_conv, "convert_word_to_pdf", lambda *a, **k: PDF)
    real_uploader = st.file_uploader
    attachments = []

    def upload(label, *args, **kwargs):
        if str(kwargs.get("key", "")).startswith("md_append_"):
            real_uploader(label, *args, **kwargs)
            return attachments
        return real_uploader(label, *args, **kwargs)

    monkeypatch.setattr(st, "file_uploader", upload)
    at = _app(_pending("Protocolo.docx"))
    _btn(at, "md_convert_word").click().run()
    assert not at.exception
    assert any("assinatura" in u.label.lower() for u in at.get("file_uploader"))
    attachments.append(SimpleNamespace(
        name="Assinatura.pdf", size=len(make_pdf([789])), file_id="signature-1",
        getvalue=lambda: make_pdf([789]),
    ))
    at.run()
    ws = at.session_state["md_workspace"]
    assert widths_of(ws.build_pdf()) == [123, 456, 789]
    at.run()  # rerun must not duplicate the attachment
    assert widths_of(ws.build_pdf()) == [123, 456, 789]
    _btn(at, "md_build").click().run()
    assert widths_of(at.session_state["md_output"]["data"]) == [123, 456, 789]
    signature = ws.pages[-1].uid
    _btn(at, f"md_rot_r_{signature}").click().run()
    assert at.session_state["md_output"] is None
    _btn(at, f"md_up_{signature}").click().run()
    _btn(at, "md_build").click().run()
    out = at.session_state["md_output"]["data"]
    assert widths_of(out) == [123, 789, 456]
    assert rotations_of(out) == [0, 90, 0]
    # Original converted download remains unchanged by the assembly.
    converted = next(d for d in ws.documents.values() if d.origin == "word-local")
    assert widths_of(converted.data) == [123, 456]
    _btn(at, f"md_del_{signature}").click().run()
    assert widths_of(ws.build_pdf()) == [123, 456]
    assert not at.exception


@pytest.mark.skipif(not HAS_LO, reason="LibreOffice não instalado")
def test_real_word_conversion_and_signature_in_same_screen(monkeypatch):
    with pymupdf.open() as signature:
        signature.new_page().insert_text((72, 72), "Assinatura do responsavel")
        signature_pdf = signature.tobytes()
    attachment = SimpleNamespace(
        name="assinatura.pdf", size=len(signature_pdf), file_id="real-signature",
        getvalue=lambda: signature_pdf,
    )
    attachments = []
    real_uploader = st.file_uploader

    def upload(label, *args, **kwargs):
        result = real_uploader(label, *args, **kwargs)
        return attachments if str(kwargs.get("key", "")).startswith("md_append_") else result

    monkeypatch.setattr(st, "file_uploader", upload)
    state = _pending("Protocolo.docx")
    state["md_pending_word"][0]["data"] = make_docx(["Protocolo de validacao", "Versao para assinatura"])
    at = _app(state)
    _btn(at, "md_convert_word").click().run()
    assert not at.exception and not at.error
    converted = next(iter(at.session_state["md_workspace"].documents.values()))
    assert converted.origin == "word-local"
    attachments.append(attachment)
    at.run()
    _btn(at, "md_build").click().run()
    assert not at.exception and not at.error
    with pymupdf.open(stream=at.session_state["md_output"]["data"], filetype="pdf") as result:
        assert len(result) == 2
        assert "Protocolo de validacao" in result[0].get_text()
        assert "Assinatura do responsavel" in result[1].get_text()
    with pymupdf.open(stream=converted.data, filetype="pdf") as original:
        assert len(original) == 1
    _btn(at, "md_clear").click().run()
    assert not at.session_state["md_workspace"].pages
    assert at.session_state["md_output"] is None
    assert len(at.get("file_uploader")) == 1


def test_signature_uploader_not_shown_without_base_document():
    at = _app()
    assert not any("assinatura" in u.label.lower() for u in at.get("file_uploader"))


def test_remove_pending_word():
    at = _app(_pending("a.docx", "b.docx"))
    _btn(at, "md_rm_word_p0").click().run()
    assert [w["name"] for w in at.session_state["md_pending_word"]] == ["b.docx"]


# ── link do SharePoint ───────────────────────────────────────────────────────

def _fake_download(result):
    calls = []

    def fake(url, *, max_bytes, **kw):
        calls.append(url)
        if isinstance(result, Exception):
            raise result
        return result

    return fake, calls


def test_sharepoint_link_pdf_goes_to_workspace_and_clears_field(monkeypatch):
    from montar_documento import sharepoint_link as spl
    fake, calls = _fake_download(spl.SharedFile("Assinatura.pdf", make_pdf([789]), "pdf"))
    monkeypatch.setattr(spl, "download_shared_file", fake)
    at = _app()
    at.text_input(key="md_link_url").set_value("https://empresa.sharepoint.com/:b:/s/q/E1?e=x")
    _btn(at, "md_link_add").click().run()
    assert not at.exception and not at.error
    assert calls == ["https://empresa.sharepoint.com/:b:/s/q/E1?e=x"]
    ws = at.session_state["md_workspace"]
    assert widths_of(ws.build_pdf()) == [789]
    assert [d.origin for d in ws.documents.values()] == ["sharepoint-link"]
    assert at.text_input(key="md_link_url").value == ""
    assert any("Assinatura.pdf" in s.value for s in at.success)


def test_sharepoint_link_word_goes_to_pending_conversion(monkeypatch):
    from montar_documento import sharepoint_link as spl
    fake, _ = _fake_download(spl.SharedFile("Protocolo.docx", b"PK-docx", "word"))
    monkeypatch.setattr(spl, "download_shared_file", fake)
    monkeypatch.setattr(md_conv, "is_available", lambda: True)
    at = _app()
    at.text_input(key="md_link_url").set_value("https://empresa.sharepoint.com/:w:/s/q/E2")
    _btn(at, "md_link_add").click().run()
    assert not at.exception and not at.error
    pending = at.session_state["md_pending_word"]
    assert [(w["name"], w["data"]) for w in pending] == [("Protocolo.docx", b"PK-docx")]
    assert _btn(at, "md_convert_word")


def test_sharepoint_link_error_is_shown_and_field_kept(monkeypatch):
    from montar_documento import sharepoint_link as spl
    fake, _ = _fake_download(spl.SharePointLinkError("O SharePoint pediu login. Qualquer pessoa..."))
    monkeypatch.setattr(spl, "download_shared_file", fake)
    at = _app()
    at.text_input(key="md_link_url").set_value("https://empresa.sharepoint.com/:w:/s/q/E3")
    _btn(at, "md_link_add").click().run()
    assert not at.exception
    assert any("login" in e.value for e in at.error)
    assert at.text_input(key="md_link_url").value == "https://empresa.sharepoint.com/:w:/s/q/E3"
    assert at.session_state["md_workspace"].pages == []


def test_sharepoint_word_over_limit_is_rejected(monkeypatch):
    from montar_documento import sharepoint_link as spl
    big = b"P" * (md_conv.MAX_WORD_BYTES + 1)
    fake, _ = _fake_download(spl.SharedFile("Grande.docx", big, "word"))
    monkeypatch.setattr(spl, "download_shared_file", fake)
    at = _app()
    at.text_input(key="md_link_url").set_value("https://empresa.sharepoint.com/:w:/s/q/E4")
    _btn(at, "md_link_add").click().run()
    assert any("Grande.docx" in e.value for e in at.error)
    assert at.session_state["md_pending_word"] == []
