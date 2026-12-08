"""Fixtures compartilhadas: PDFs reais gerados com pypdf (sem arquivos binários no repo)."""
from __future__ import annotations

import sys
from io import BytesIO
from pathlib import Path

import pypdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def make_pdf(widths: list[int], height: int = 500) -> bytes:
    """Cria um PDF real com uma página em branco por largura informada.

    A largura identifica a página de forma única nos testes de ordenação.
    """
    writer = pypdf.PdfWriter()
    for w in widths:
        writer.add_blank_page(width=w, height=height)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def make_encrypted_pdf(user_password: str = "segredo") -> bytes:
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt(user_password=user_password, owner_password="dono")
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def make_zero_page_pdf() -> bytes:
    writer = pypdf.PdfWriter()
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def widths_of(pdf_bytes: bytes) -> list[int]:
    reader = pypdf.PdfReader(BytesIO(pdf_bytes))
    return [round(float(p.mediabox.width)) for p in reader.pages]


def rotations_of(pdf_bytes: bytes) -> list[int]:
    reader = pypdf.PdfReader(BytesIO(pdf_bytes))
    return [p.rotation % 360 for p in reader.pages]


@pytest.fixture
def pdf_factory():
    return make_pdf
