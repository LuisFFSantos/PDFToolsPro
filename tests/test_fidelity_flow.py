"""Safe fidelity choice; all fixtures are synthetic and local."""
from types import SimpleNamespace

import pymupdf
import streamlit as st

from conftest import make_pdf
from test_ui_flows import _app as _legacy_app, _btn, _pending
from montar_documento import converter


def _app(state):
    state = dict(state)
    state.pop('md_word_route', None)
    return _legacy_app(state)


def test_pending_word_defaults_to_pdf_route_without_conversion(monkeypatch):
    monkeypatch.setattr(converter, 'is_available', lambda: True)
    calls = []
    monkeypatch.setattr(converter, 'convert_word_to_pdf', lambda *a, **k: calls.append(a))
    at = _app(_pending('example.docx'))
    assert not at.exception
    assert any(r.key == 'md_word_route' for r in at.radio), 'Missing explicit fidelity route'
    assert at.radio(key='md_word_route').value == 'Usar PDF exportado pelo Word (recomendado)'
    assert not [b for b in at.button if b.key == 'md_convert_word']
    assert not calls
    assert at.session_state['md_pending_word']


def test_experimental_adjustment_requires_acknowledgement(monkeypatch):
    monkeypatch.setattr(converter, 'is_available', lambda: True)
    calls = []
    monkeypatch.setattr(converter, 'convert_word_to_pdf', lambda *a, **k: calls.append(k) or make_pdf([123]))
    at = _app(_pending('example.docx'))
    assert any(r.key == 'md_word_route' for r in at.radio), 'Missing explicit fidelity route'
    at.radio(key='md_word_route').set_value('Converter com LibreOffice (pode alterar layout)').run()
    assert not at.checkbox(key='md_adjust_section_spacing').value
    at.checkbox(key='md_adjust_section_spacing').check().run()
    assert _btn(at, 'md_convert_word').disabled
    at.checkbox(key='md_accept_experimental').check().run()
    _btn(at, 'md_convert_word').click().run()
    assert calls == [{'adjust_section_spacing': True}]
    assert not at.exception
    assert any('experimental' in c.value.lower() for c in at.caption)
    at.run()
    assert any('reconverter' in c.value.lower() and 'limpe a sessão' in c.value.lower()
               for c in at.caption), 'Reconversion instructions must remain after conversion'


def test_pdf_route_assembles_without_converter_and_preserves_every_page(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('PDF route must never invoke Word conversion')
    monkeypatch.setattr(converter, 'convert_word_to_pdf', forbidden)
    sources = [make_pdf([123, 456]), make_pdf([789])]
    real_uploader = st.file_uploader
    files = [SimpleNamespace(name=f'source{i}.pdf', size=len(data), file_id=f'pdf{i}', getvalue=lambda data=data: data)
             for i, data in enumerate(sources)]
    def upload(*args, **kwargs):
        result = real_uploader(*args, **kwargs)
        return files if kwargs.get('key', '').startswith('md_upload_') else result
    monkeypatch.setattr(st, 'file_uploader', upload)
    at = _app(_pending('unused.docx'))
    _btn(at, 'md_build').click().run()
    assert not at.exception
    with pymupdf.open(stream=at.session_state['md_output']['data'], filetype='pdf') as output:
        assert len(output) == 3
        index = 0
        for data in sources:
            with pymupdf.open(stream=data, filetype='pdf') as source:
                for page in source:
                    target = output[index]
                    assert page.rect == target.rect
                    assert page.rotation == target.rotation
                    assert page.get_text() == target.get_text()
                    assert page.get_pixmap().samples == target.get_pixmap().samples
                    index += 1
    assert not [b for b in at.button if b.key == 'md_convert_word']
