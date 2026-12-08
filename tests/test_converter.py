"""Conversor Word → PDF (LibreOffice).

- Testes de validação/erros usam um `soffice` falso (script shell) e rodam em qualquer lugar.
- `test_real_*` usam o LibreOffice de verdade e são pulados se ele não estiver instalado
  (no CI ele é instalado a partir de packages.txt, igual ao Streamlit Cloud).
"""
from __future__ import annotations

import os
import stat
import time
import zipfile
from io import BytesIO

import pymupdf
import pytest

from montar_documento import converter as md_conv

HAS_LO = md_conv.find_soffice() is not None and os.environ.get("PDFTOOLS_SKIP_LO") != "1"


def make_docx(paragraphs: list[str], header: str = "") -> bytes:
    """DOCX mínimo válido montado à mão (sem python-docx)."""
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' \
         'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

    def p(t):
        return f'<w:p><w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:p>'

    body = "".join(p(t) for t in paragraphs)
    sect = '<w:sectPr><w:headerReference w:type="default" r:id="rIdH"/></w:sectPr>' if header else ""
    doc = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {ns}><w:body>{body}{sect}</w:body></w:document>'
    rels_doc = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + ('<Relationship Id="rIdH" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>' if header else "")
        + "</Relationships>"
    )
    ct = (
        '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        + ('<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>' if header else "")
        + "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels", rels_doc)
        if header:
            z.writestr("word/header1.xml", f'<?xml version="1.0" encoding="UTF-8"?><w:hdr {ns}>{p(header)}</w:hdr>')
    return buf.getvalue()


@pytest.fixture
def fake_soffice(tmp_path, monkeypatch):
    """Instala um `soffice` falso; o comportamento é escolhido por FAKE_MODE."""
    script = tmp_path / "soffice"
    script.write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do last="$a"; done\n'
        'outdir=""; prev=""\n'
        'for a in "$@"; do [ "$prev" = "--outdir" ] && outdir="$a"; prev="$a"; done\n'
        'case "$FAKE_MODE" in\n'
        '  ok) printf "%%PDF-fake" > "$outdir/entrada.pdf" ;;\n'
        "  fail) exit 1 ;;\n"
        "  empty) : > \"$outdir/entrada.pdf\" ;;\n"
        "  hang) sleep 30 ;;\n"
        "esac\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(md_conv, "find_soffice", lambda: str(script))
    return monkeypatch


def test_rejects_non_word_empty_and_too_big():
    with pytest.raises(md_conv.ConversionError, match=".doc e .docx"):
        md_conv.convert_word_to_pdf("a.pdf", b"x")
    with pytest.raises(md_conv.ConversionError, match="vazio"):
        md_conv.convert_word_to_pdf("a.docx", b"")
    with pytest.raises(md_conv.ConversionError, match="limite"):
        md_conv.convert_word_to_pdf("a.docx", b"x" * (md_conv.MAX_WORD_BYTES + 1))


def test_unavailable_when_libreoffice_missing(monkeypatch):
    monkeypatch.setattr(md_conv, "find_soffice", lambda: None)
    assert md_conv.is_available() is False
    with pytest.raises(md_conv.ConverterUnavailable):
        md_conv.convert_word_to_pdf("a.docx", make_docx(["x"]))


@pytest.mark.parametrize(
    "name,data",
    [
        ("lixo.docx", b"isto nao e um docx"),
        ("zip.docx", None),  # ZIP válido, mas não é Word
        ("lixo.doc", b"texto qualquer"),
    ],
)
def test_rejects_files_that_are_not_word(fake_soffice, name, data):
    fake_soffice.setenv("FAKE_MODE", "ok")
    if data is None:
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("a.txt", "oi")
        data = buf.getvalue()
    with pytest.raises(md_conv.ConversionError, match="não é um documento Word válido"):
        md_conv.convert_word_to_pdf(name, data)


@pytest.mark.parametrize("data", [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100, b"{\\rtf1\\ansi oi}"])
def test_accepts_legacy_doc_ole_and_rtf(fake_soffice, data):
    fake_soffice.setenv("FAKE_MODE", "ok")
    assert md_conv.convert_word_to_pdf("antigo.doc", data).startswith(b"%PDF")


def test_pdf_name():
    assert md_conv.pdf_name("Relatório Final.docx") == "Relatório Final.pdf"
    assert md_conv.pdf_name("x.DOC") == "x.pdf"


def test_fake_success_returns_pdf_bytes(fake_soffice):
    fake_soffice.setenv("FAKE_MODE", "ok")
    assert md_conv.convert_word_to_pdf("Contrato ção.docx", make_docx(["x"])).startswith(b"%PDF")


@pytest.mark.parametrize("mode", ["fail", "empty"])
def test_fake_failure_raises_clear_error(fake_soffice, mode):
    fake_soffice.setenv("FAKE_MODE", mode)
    with pytest.raises(md_conv.ConversionError, match="Não foi possível converter 'x.docx'"):
        md_conv.convert_word_to_pdf("x.docx", make_docx(["x"]))


@pytest.mark.skipif(os.name != "posix", reason="usa script shell")
def test_fake_timeout_kills_and_raises(fake_soffice):
    fake_soffice.setenv("FAKE_MODE", "hang")
    t0 = time.monotonic()
    with pytest.raises(md_conv.ConversionError, match="cancelada"):
        md_conv.convert_word_to_pdf("x.docx", make_docx(["x"]), timeout=1)
    assert time.monotonic() - t0 < 10


# ── LibreOffice real ─────────────────────────────────────────────────────────

@pytest.mark.skipif(not HAS_LO, reason="LibreOffice não instalado")
def test_real_docx_to_pdf_keeps_text_and_accents():
    texto = "Teor de µg/mL ± 2,0% — ação, é, ü"
    data = make_docx(["Procedimento Operacional Padrão", texto], header="Cabeçalho POP-001")
    pdf = md_conv.convert_word_to_pdf("Relatório.docx", data)
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    assert doc.page_count == 1
    txt = doc[0].get_text()
    assert "Procedimento Operacional Padrão" in txt
    assert texto in txt
    assert "Cabeçalho POP-001" in txt


@pytest.mark.skipif(not HAS_LO, reason="LibreOffice não instalado")
def test_real_corrupted_docx_raises():
    with pytest.raises(md_conv.ConversionError):
        md_conv.convert_word_to_pdf("quebrado.docx", b"isto nao e um docx")
