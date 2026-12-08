"""Fluxos da conversão Word na tela (conversor mockado: prova a fiação da UI).

A conversão real com LibreOffice é testada em tests/test_converter.py.
"""
from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from conftest import make_pdf, widths_of
from montar_documento import converter as md_conv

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


def test_remove_pending_word():
    at = _app(_pending("a.docx", "b.docx"))
    _btn(at, "md_rm_word_p0").click().run()
    assert [w["name"] for w in at.session_state["md_pending_word"]] == ["b.docx"]
