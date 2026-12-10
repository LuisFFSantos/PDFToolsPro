"""Document/page drag ordering and grayscale output regressions."""
from io import BytesIO
from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from conftest import make_pdf, widths_of
from montar_documento.engine import Workspace


def colored_pdf():
    with fitz.open() as doc:
        page = doc.new_page(width=240, height=180)
        page.draw_rect(fitz.Rect(10, 10, 80, 60), color=(1, 0, 0), fill=(1, 0, 0))
        page.insert_text((10, 100), 'Relatorio colorido', color=(0, 0, 1))
        image = Image.new('RGB', (16, 16), (0, 255, 0))
        data = BytesIO()
        image.save(data, format='PNG')
        page.insert_image(fitz.Rect(110, 10, 160, 60), stream=data.getvalue())
        annot = page.add_rect_annot(fitz.Rect(180, 10, 220, 60))
        annot.set_colors(stroke=(0, 0, 1), fill=(0, 0, 1))
        annot.update()
        return doc.tobytes()


def has_color(data):
    with fitz.open(stream=data, filetype='pdf') as doc:
        for page in doc:
            pixels = page.get_pixmap(colorspace=fitz.csRGB, alpha=False).samples
            if any(r != g or g != b for r, g, b in zip(pixels[::3], pixels[1::3], pixels[2::3])):
                return True
    return False


def test_reorder_documents_preserves_current_internal_page_order():
    ws = Workspace()
    a = ws.add_pdf('same.pdf', make_pdf([100, 110]))
    b = ws.add_pdf('same.pdf', make_pdf([200, 210]), origin='word-local')
    c = ws.add_pdf('last.pdf', make_pdf([300]))
    ws.set_order([ws.pages[i].uid for i in [1, 2, 0, 3, 4]])
    ws.rotate_page(ws.pages[0].uid, 90)
    before = ws.version
    ws.set_document_order([c.doc_id, b.doc_id, a.doc_id])
    assert widths_of(ws.build_pdf()) == [300, 200, 210, 110, 100]
    assert list(ws.documents) == [c.doc_id, b.doc_id, a.doc_id]
    assert ws.pages[-2].rotation == 90
    assert ws.version > before


@pytest.mark.parametrize('bad', [[], ['missing'], ['a', 'a']])
def test_document_order_rejects_invalid_permutation(bad):
    ws = Workspace()
    ws.add_pdf('a.pdf', make_pdf([100]))
    original = list(ws.pages)
    with pytest.raises(ValueError):
        ws.set_document_order(bad)
    assert ws.pages == original


def test_grayscale_covers_text_vectors_images_annotations_and_keeps_text():
    ws = Workspace()
    original = colored_pdf()
    ws.add_pdf('report.pdf', original)
    ws.add_pdf('word.pdf', original, origin='word-local')
    ws.rotate_page(ws.pages[-1].uid, 90)
    assert has_color(ws.build_pdf())
    result = ws.build_pdf(grayscale=True)
    assert not has_color(result)
    with fitz.open(stream=result, filetype='pdf') as doc:
        assert len(doc) == 2
        assert all('Relatorio colorido' in page.get_text() for page in doc)
        assert doc[1].rotation == 90
    assert all(d.data == original for d in ws.documents.values())
    assert has_color(ws.build_pdf())


def app(ws):
    at = AppTest.from_file(str(Path(__file__).parent / 'apps/montar_app.py'), default_timeout=30)
    at.session_state['md_workspace'] = ws
    return at.run()


def test_ui_color_choice_invalidates_download_and_has_no_move_arrows():
    ws = Workspace()
    ws.add_pdf('report.pdf', colored_pdf())
    at = app(ws)
    assert not at.exception
    assert not any(b.key and b.key.startswith(('md_up_', 'md_down_')) for b in at.button)
    choice = next(c for c in at.checkbox if c.key == 'md_grayscale')
    assert choice.value is False
    at.button(key='md_build').click().run()
    assert has_color(at.session_state['md_output']['data'])
    at.checkbox(key='md_grayscale').check().run()
    assert at.session_state['md_output'] is None
    at.button(key='md_build').click().run()
    assert not has_color(at.session_state['md_output']['data'])
    at.checkbox(key='md_grayscale').uncheck().run()
    assert at.session_state['md_output'] is None


def test_ui_drag_components_update_documents_then_pages(monkeypatch):
    import streamlit_sortables
    ws = Workspace()
    ws.add_pdf('first.pdf', make_pdf([100, 110]))
    ws.add_pdf('last.pdf', make_pdf([200]))
    moves = {'documents': True, 'pages': False}
    seen = []

    def drag(items, **kwargs):
        key = kwargs['key']
        seen.append((key, kwargs.get('direction')))
        kind = 'documents' if key.startswith('md_docs_sort_') else 'pages'
        if moves[kind]:
            moves[kind] = False
            return list(reversed(items))
        return items

    monkeypatch.setattr(streamlit_sortables, 'sort_items', drag)
    at = app(ws)
    assert widths_of(ws.build_pdf()) == [200, 100, 110]
    moves['pages'] = True
    at.run()
    assert widths_of(ws.build_pdf()) == [110, 100, 200]
    assert any(k.startswith('md_docs_sort_') for k, _ in seen)
    assert any(k.startswith('md_sort_') and d == 'horizontal' for k, d in seen)
    assert not at.exception
