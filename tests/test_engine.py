"""Testes do motor PDF puro (pypdf real, sem Streamlit e sem rede)."""
from __future__ import annotations

import pytest

from conftest import make_encrypted_pdf, make_pdf, make_zero_page_pdf, rotations_of, widths_of
from montar_documento.engine import (
    Limits,
    LimitError,
    PdfValidationError,
    Workspace,
    inspect_pdf,
    render_thumbnail,
    sanitize_output_name,
)


# ── Validação ────────────────────────────────────────────────────────────────

def test_inspect_pdf_counts_pages():
    assert inspect_pdf(make_pdf([100, 200, 300]), "a.pdf", Limits()) == 3


def test_inspect_pdf_rejects_encrypted():
    with pytest.raises(PdfValidationError, match="senha"):
        inspect_pdf(make_encrypted_pdf(), "prot.pdf", Limits())


def test_inspect_pdf_rejects_owner_only_encryption_too():
    # Senha de usuário vazia: abre sem senha, mas continua sendo PDF protegido.
    with pytest.raises(PdfValidationError, match="senha"):
        inspect_pdf(make_encrypted_pdf(user_password=""), "prot.pdf", Limits())


@pytest.mark.parametrize("payload", [b"", b"isto nao e pdf", b"%PDF-1.7\n garbage \x00\x01", b"PK\x03\x04docx"])
def test_inspect_pdf_rejects_corrupt(payload):
    with pytest.raises(PdfValidationError):
        inspect_pdf(payload, "ruim.pdf", Limits())


def test_inspect_pdf_rejects_zero_pages():
    with pytest.raises(PdfValidationError, match="página"):
        inspect_pdf(make_zero_page_pdf(), "vazio.pdf", Limits())


def test_inspect_pdf_enforces_file_size_limit():
    data = make_pdf([100])
    with pytest.raises(LimitError):
        inspect_pdf(data, "a.pdf", Limits(max_file_bytes=len(data) - 1))


def test_inspect_pdf_enforces_pages_per_document_limit():
    with pytest.raises(LimitError):
        inspect_pdf(make_pdf([100, 101, 102]), "a.pdf", Limits(max_pages_per_doc=2))


# ── Workspace: adicionar / limites de sessão ─────────────────────────────────

def test_add_pdf_creates_unique_page_ids_even_for_duplicate_names():
    ws = Workspace()
    d1 = ws.add_pdf("igual.pdf", make_pdf([100, 101]))
    d2 = ws.add_pdf("igual.pdf", make_pdf([100, 101]))
    assert d1.doc_id != d2.doc_id
    uids = [p.uid for p in ws.pages]
    assert len(uids) == 4
    assert len(set(uids)) == 4


def test_add_pdf_rejects_invalid_without_changing_state():
    ws = Workspace()
    ws.add_pdf("ok.pdf", make_pdf([100]))
    version = ws.version
    with pytest.raises(PdfValidationError):
        ws.add_pdf("ruim.pdf", b"lixo")
    assert len(ws.documents) == 1
    assert len(ws.pages) == 1
    assert ws.version == version


def test_session_total_pages_limit():
    ws = Workspace(Limits(max_total_pages=3))
    ws.add_pdf("a.pdf", make_pdf([100, 101]))
    with pytest.raises(LimitError):
        ws.add_pdf("b.pdf", make_pdf([200, 201]))
    assert len(ws.pages) == 2


def test_session_total_bytes_limit():
    one = make_pdf([100])
    ws = Workspace(Limits(max_total_bytes=len(one) + 10))
    ws.add_pdf("a.pdf", one)
    with pytest.raises(LimitError):
        ws.add_pdf("b.pdf", one)


def test_session_documents_limit():
    ws = Workspace(Limits(max_documents=1))
    ws.add_pdf("a.pdf", make_pdf([100]))
    with pytest.raises(LimitError):
        ws.add_pdf("b.pdf", make_pdf([100]))


# ── Organização ──────────────────────────────────────────────────────────────

def test_build_concatenates_in_upload_order():
    ws = Workspace()
    ws.add_pdf("a.pdf", make_pdf([100, 101]))
    ws.add_pdf("b.pdf", make_pdf([200]))
    assert widths_of(ws.build_pdf()) == [100, 101, 200]


def test_reorder_with_set_order():
    ws = Workspace()
    ws.add_pdf("a.pdf", make_pdf([100, 101]))
    ws.add_pdf("b.pdf", make_pdf([200]))
    a0, a1, b0 = [p.uid for p in ws.pages]
    ws.set_order([b0, a1, a0])
    assert widths_of(ws.build_pdf()) == [200, 101, 100]


def test_set_order_rejects_missing_or_unknown_ids():
    ws = Workspace()
    ws.add_pdf("a.pdf", make_pdf([100, 101]))
    a0, a1 = [p.uid for p in ws.pages]
    with pytest.raises(ValueError):
        ws.set_order([a0])
    with pytest.raises(ValueError):
        ws.set_order([a0, "desconhecido"])
    with pytest.raises(ValueError):
        ws.set_order([a0, a0])


def test_move_page_up_and_down_clamped():
    ws = Workspace()
    ws.add_pdf("a.pdf", make_pdf([100, 101, 102]))
    a0, a1, a2 = [p.uid for p in ws.pages]
    ws.move_page(a2, -1)
    assert [p.uid for p in ws.pages] == [a0, a2, a1]
    ws.move_page(a0, -1)  # já no topo: sem efeito
    assert [p.uid for p in ws.pages] == [a0, a2, a1]
    ws.move_page(a0, +5)  # clamp no fim
    assert [p.uid for p in ws.pages] == [a2, a1, a0]


def test_rotation_applies_to_single_page_of_duplicates():
    ws = Workspace()
    ws.add_pdf("igual.pdf", make_pdf([100]))
    ws.add_pdf("igual.pdf", make_pdf([100]))
    first, second = [p.uid for p in ws.pages]
    ws.rotate_page(second, 90)
    assert rotations_of(ws.build_pdf()) == [0, 90]
    ws.rotate_page(second, 90)
    ws.rotate_page(second, 90)
    ws.rotate_page(second, 90)
    assert rotations_of(ws.build_pdf()) == [0, 0]
    ws.rotate_page(first, -90)
    assert rotations_of(ws.build_pdf()) == [270, 0]


def test_rotation_rejects_non_right_angles():
    ws = Workspace()
    ws.add_pdf("a.pdf", make_pdf([100]))
    with pytest.raises(ValueError):
        ws.rotate_page(ws.pages[0].uid, 45)


def test_rotation_is_added_to_existing_page_rotation():
    import pypdf
    from io import BytesIO

    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=100, height=200)
    writer.pages[0].rotate(90)
    buf = BytesIO()
    writer.write(buf)
    ws = Workspace()
    ws.add_pdf("r.pdf", buf.getvalue())
    ws.rotate_page(ws.pages[0].uid, 90)
    assert rotations_of(ws.build_pdf()) == [180]


def test_remove_page_of_one_duplicate_keeps_the_other():
    ws = Workspace()
    ws.add_pdf("igual.pdf", make_pdf([100, 101]))
    ws.add_pdf("igual.pdf", make_pdf([300, 301]))
    uids = [p.uid for p in ws.pages]
    ws.remove_page(uids[2])
    assert widths_of(ws.build_pdf()) == [100, 101, 301]


def test_remove_document_removes_only_its_pages():
    ws = Workspace()
    d1 = ws.add_pdf("igual.pdf", make_pdf([100]))
    ws.add_pdf("igual.pdf", make_pdf([300]))
    ws.remove_document(d1.doc_id)
    assert widths_of(ws.build_pdf()) == [300]
    assert list(ws.documents) != [d1.doc_id]


def test_document_without_remaining_pages_is_dropped():
    ws = Workspace()
    d1 = ws.add_pdf("a.pdf", make_pdf([100]))
    ws.add_pdf("b.pdf", make_pdf([200]))
    ws.remove_page(ws.pages[0].uid)
    assert d1.doc_id not in ws.documents


def test_build_without_pages_raises():
    ws = Workspace()
    with pytest.raises(ValueError):
        ws.build_pdf()


def test_build_does_not_mutate_sources():
    src = make_pdf([100, 101])
    ws = Workspace()
    doc = ws.add_pdf("a.pdf", src)
    ws.rotate_page(ws.pages[0].uid, 90)
    ws.build_pdf()
    ws.build_pdf()
    assert doc.data == src
    assert rotations_of(ws.build_pdf()) == [90, 0]


def test_version_changes_on_every_mutation():
    ws = Workspace()
    seen = {ws.version}
    ws.add_pdf("a.pdf", make_pdf([100, 101]))
    seen.add(ws.version)
    a0, a1 = [p.uid for p in ws.pages]
    ws.rotate_page(a0, 90)
    seen.add(ws.version)
    ws.move_page(a1, -1)
    seen.add(ws.version)
    ws.set_order([a0, a1])
    seen.add(ws.version)
    ws.remove_page(a0)
    seen.add(ws.version)
    ws.clear()
    seen.add(ws.version)
    assert len(seen) == 7


def test_clear_empties_workspace():
    ws = Workspace()
    ws.add_pdf("a.pdf", make_pdf([100]))
    ws.clear()
    assert ws.pages == [] and ws.documents == {}


def test_unknown_uid_raises_keyerror():
    ws = Workspace()
    with pytest.raises(KeyError):
        ws.rotate_page("nao-existe", 90)
    with pytest.raises(KeyError):
        ws.remove_page("nao-existe")


def test_page_label_distinguishes_duplicates():
    ws = Workspace()
    ws.add_pdf("igual.pdf", make_pdf([100]))
    ws.add_pdf("igual.pdf", make_pdf([100]))
    labels = [ws.page_label(p) for p in ws.pages]
    assert len(set(labels)) == 2
    assert all("igual.pdf" in label for label in labels)


# ── Utilidades ───────────────────────────────────────────────────────────────

def test_render_thumbnail_returns_png_and_respects_rotation():
    data = make_pdf([200], height=100)
    png0 = render_thumbnail(data, 0, 0)
    png90 = render_thumbnail(data, 0, 90)
    assert png0.startswith(b"\x89PNG")
    from io import BytesIO
    from PIL import Image

    w0, h0 = Image.open(BytesIO(png0)).size
    w90, h90 = Image.open(BytesIO(png90)).size
    assert w0 > h0 and h90 > w90


def test_render_thumbnail_returns_none_on_bad_input():
    assert render_thumbnail(b"lixo", 0, 0) is None


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Relatório Final", "Relatório_Final.pdf"),
        ("x.pdf", "x.pdf"),
        ("../../etc/passwd", "etc_passwd.pdf"),
        ("   ", "documento_montado.pdf"),
        ("a/b\\c:d*e?f\"g<h>i|j", "a_b_c_d_e_f_g_h_i_j.pdf"),
    ],
)
def test_sanitize_output_name(raw, expected):
    assert sanitize_output_name(raw) == expected


def test_sanitize_output_name_truncates():
    assert len(sanitize_output_name("a" * 500)) <= 124
