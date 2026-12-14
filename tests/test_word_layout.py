"""Conservative, opt-in DOCX spacer repair; no private document fixtures."""
from io import BytesIO
import zipfile
import xml.etree.ElementTree as ET

import pytest
from montar_documento import converter
from test_converter import make_docx, HAS_LO

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
NS = {'w': W}
SPACER = '<w:p><w:pPr><w:pStyle w:val="BodyText"/><w:spacing w:before="196"/><w:rPr><w:sz w:val="20"/></w:rPr></w:pPr></w:p>'
SECTION = '<w:p><w:pPr><w:spacing w:after="0"/><w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:bottom="1440" w:left="1440" w:right="1440"/></w:sectPr></w:pPr></w:p>'


def docx(body, extra=None):
    with zipfile.ZipFile(BytesIO(make_docx(['template']))) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    parts['word/document.xml'] = ('<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="'+W+'"><w:body>'+body+'</w:body></w:document>').encode()
    parts.update(extra or {})
    out = BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.comment = b'preserve archive comment'
        for n,b in parts.items(): z.writestr(n,b)
    return out.getvalue()


def prepare(data):
    fn = getattr(converter, 'prepare_docx_section_spacing', None)
    assert callable(fn), 'Optional section-spacing preparation is missing'
    return fn(data)


def test_large_but_bounded_document_is_supported():
    data = docx('<w:p/>' * 100_001 + SPACER + SECTION)
    assert prepare(data)[1] == 1


def test_spacer_spacing_can_be_last_child_of_properties():
    spacer = '<w:p><w:pPr><w:spacing w:before="196"/></w:pPr></w:p>'
    assert prepare(docx(spacer + SECTION))[1] == 1


def test_spacing_with_explicit_closing_tag_remains_valid():
    data = docx(SPACER.replace('<w:spacing w:before="196"/>', '<w:spacing w:before="196"></w:spacing>') + SECTION)
    prepared, count = prepare(data)
    assert count == 1
    with zipfile.ZipFile(BytesIO(prepared)) as z:
        ET.fromstring(z.read('word/document.xml'))


def test_repairs_only_empty_spacer_before_empty_nextpage_section():
    original = docx(SPACER+SECTION)
    prepared, count = prepare(original)
    assert count == 1 and prepared != original
    with zipfile.ZipFile(BytesIO(prepared)) as z:
        root = ET.fromstring(z.read('word/document.xml'))
    spacing = root.find('w:body/w:p/w:pPr/w:spacing', NS)
    assert spacing.attrib == {f'{{{W}}}before':'0',f'{{{W}}}after':'0',f'{{{W}}}line':'20',f'{{{W}}}lineRule':'exact'}


def test_preserves_other_zip_parts_and_original_section_xml():
    data = docx(SPACER+SECTION, {'word/media/test.bin':b'\0\xffimage', 'customXml/item1.xml':b'<private/>'})
    original = bytes(data)
    prepared, count = prepare(data)
    assert data == original and count == 1
    with zipfile.ZipFile(BytesIO(data)) as a, zipfile.ZipFile(BytesIO(prepared)) as b:
        assert a.namelist() == b.namelist()
        assert a.comment == b.comment
        for n in a.namelist():
            if n != 'word/document.xml': assert a.read(n) == b.read(n)
        assert SECTION.encode() in b.read('word/document.xml')


@pytest.mark.parametrize('content', ['<w:r><w:t>Texto</w:t></w:r>', '<w:r><w:br w:type="page"/></w:r>', '<w:r><w:drawing/></w:r>', '<w:bookmarkStart w:id="1" w:name="keep"/>', '<w:r><w:fldChar w:fldCharType="begin"/></w:r>', '<w:r><w:tab/></w:r>', '<w:sdt/>', '<w:ins/>', '<!--keep-comment-->', '<?keep value?>'])
def test_never_changes_paragraph_with_content_or_structural_markers(content):
    spacer = SPACER.replace('</w:p>', content+'</w:p>')
    data = docx(spacer+SECTION)
    assert prepare(data) == (data,0)


@pytest.mark.parametrize('kind', ['continuous','oddPage','evenPage'])
def test_preserves_intentional_non_nextpage_section_types(kind):
    section = SECTION.replace('<w:sectPr>', '<w:sectPr><w:type w:val="'+kind+'"/>')
    data = docx(SPACER+section)
    assert prepare(data) == (data,0)


@pytest.mark.parametrize('prop', ['<w:pageBreakBefore/>','<w:keepNext/>','<w:keepLines/>','<w:framePr/>','<w:numPr/>','<w:tabs/>','<w:sectPr/>'])
def test_skips_spacer_with_layout_or_numbering_properties(prop):
    data = docx(SPACER.replace('<w:pPr>','<w:pPr>'+prop)+SECTION)
    assert prepare(data) == (data,0)


def test_does_not_change_table_cell_or_regular_blank_paragraph():
    data = docx('<w:tbl><w:tr><w:tc>'+SPACER+SECTION+'</w:tc></w:tr></w:tbl>'+SPACER)
    assert prepare(data) == (data,0)


@pytest.mark.parametrize('before',['0','-1','automatic','9999999999'])
def test_skips_nonpositive_or_invalid_spacing(before):
    data = docx(SPACER.replace('before="196"','before="'+before+'"')+SECTION)
    assert prepare(data) == (data,0)


def test_explicit_nextpage_is_supported_and_idempotent():
    data = docx(SPACER+SECTION.replace('<w:sectPr>', '<w:sectPr><w:type w:val="nextPage"/>'))
    first, count = prepare(data)
    assert count == 1
    assert prepare(first) == (first,0)


def test_preserves_prefixes_and_unmodified_xml_bytes():
    data = docx(SPACER+SECTION)
    with zipfile.ZipFile(BytesIO(data)) as z: parts={n:z.read(n) for n in z.namelist()}
    xml=parts['word/document.xml'].replace(b'w:', b'word:').replace(b'xmlns:w=',b'xmlns:word=')
    out=BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        for n,b in parts.items(): z.writestr(n,xml if n=='word/document.xml' else b)
    fixed,count=prepare(out.getvalue())
    assert count==1
    with zipfile.ZipFile(BytesIO(fixed)) as z:
        changed=z.read('word/document.xml')
        assert b'xmlns:word=' in changed and b'ns0' not in changed
        ET.fromstring(changed)


def test_many_patches_are_applied_in_linear_time():
    import time
    pair = ('<w:p><w:pPr><w:spacing w:before="1"/></w:pPr></w:p>'
            '<w:p><w:pPr><w:sectPr/></w:pPr></w:p>')
    data = docx(pair * 30_000)
    start = time.monotonic()
    prepared, count = prepare(data)
    elapsed = time.monotonic() - start
    assert count == 30_000 and prepared != data
    assert elapsed < 8, f'Quadratic XML patching: {elapsed:.2f}s'


@pytest.mark.parametrize('kind', ['origin', 'signature'])
def test_skips_signature_relationships_outside_standard_directory(kind):
    relationship_type = 'http://schemas.openxmlformats.org/package/2006/relationships/digital-signature/' + kind
    relationships = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                     '<Relationship Id="sig" Type="'+relationship_type+'" Target="signatures/origin.sigs"/>'
                     '</Relationships>').encode()
    data = docx(SPACER+SECTION, {'_rels/.rels':relationships, 'signatures/origin.sigs':b'<signed/>'})
    assert prepare(data) == (data, 0)


def test_skips_signed_ooxml_packages():
    data=docx(SPACER+SECTION, {'_xmlsignatures/sig1.xml':b'<signature/>'})
    assert prepare(data)==(data,0)


@pytest.mark.parametrize('data',[b'not a zip',docx('<w:p/>'),docx('<w:p/>',{'word/document.xml':b'<!DOCTYPE a [<!ENTITY x "boom">]><a>&x;</a>'}),docx('<w:p/>',{'word/document.xml':b'<broken>'})])
def test_unsupported_or_malformed_input_is_byte_identical(data):
    assert prepare(data)==(data,0)


def test_default_conversion_passes_original_bytes_to_libreoffice(monkeypatch):
    data=docx(SPACER+SECTION)
    monkeypatch.setattr(converter,'find_soffice',lambda:'/fake/soffice')
    received=[]
    def run(cmd, timeout, filename):
        from pathlib import Path
        path=Path(cmd[-1]); received.append(path.read_bytes());path.with_suffix('.pdf').write_bytes(b'%PDF-test');return 0
    monkeypatch.setattr(converter,'_run',run)
    converter.convert_word_to_pdf('input.docx',data)
    assert received==[data]


def test_optin_conversion_uses_prepared_copy_and_legacy_doc_stays_identical(monkeypatch):
    monkeypatch.setattr(converter,'find_soffice',lambda:'/fake/soffice')
    received=[]
    def run(cmd, timeout, filename):
        from pathlib import Path
        path=Path(cmd[-1]);received.append(path.read_bytes());path.with_suffix('.pdf').write_bytes(b'%PDF-test');return 0
    monkeypatch.setattr(converter,'_run',run)
    data=docx(SPACER+SECTION)
    converter.convert_word_to_pdf('input.docx',data,adjust_section_spacing=True)
    assert received[-1]!=data
    legacy=b'{\\rtf1\\ansi legacy}'
    converter.convert_word_to_pdf('input.doc',legacy,adjust_section_spacing=True)
    assert received[-1]==legacy


def make_spacer_regression_docx():
    section = ('<w:sectPr><w:pgSz w:w="6000" w:h="4000"/>'
               '<w:pgMar w:top="400" w:bottom="400" w:left="400" w:right="400"/></w:sectPr>')
    table = ('<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="dxa"/></w:tblPr>'
             '<w:tblGrid><w:gridCol w:w="5000"/></w:tblGrid><w:tr>'
             '<w:trPr><w:trHeight w:val="2700" w:hRule="exact"/></w:trPr>'
             '<w:tc><w:p><w:r><w:t>TABLE CONTENT PRESERVED</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
    return docx(table + SPACER + '<w:p><w:pPr>' + section + '</w:pPr></w:p>'
                '<w:p><w:r><w:t>SECOND SECTION</w:t></w:r></w:p>' + section)


@pytest.mark.skipif(not HAS_LO, reason='LibreOffice não instalado')
def test_real_spacer_overflow_regression_and_assembly_preserve_table_and_text():
    import pymupdf
    from montar_documento.engine import Workspace
    from conftest import make_pdf
    data = make_spacer_regression_docx()
    original = converter.convert_word_to_pdf('regression.docx', data)
    fixed = converter.convert_word_to_pdf('regression.docx', data, adjust_section_spacing=True)
    with pymupdf.open(stream=original, filetype='pdf') as a, pymupdf.open(stream=fixed, filetype='pdf') as b:
        # Newer LibreOffice releases may already avoid this overflow. On 7.4,
        # the same fixture is the red baseline (3 pages); either way, enabling
        # the workaround must retain all visible source pages pixel-for-pixel.
        assert len(a) in (2, 3)
        import os
        if os.environ.get('PDFTOOLS_EXPECT_LEGACY_OVERFLOW') == '1':
            assert len(a) == 3 and not a[1].get_text().strip()
        content_pages = [p for p in a if p.get_text().strip()]
        assert len(content_pages) == 2
        assert len(b) == 2
        assert 'TABLE CONTENT PRESERVED' in b[0].get_text()
        assert 'SECOND SECTION' in b[1].get_text()
        for source, target in zip(content_pages, b):
            assert source.get_pixmap().samples == target.get_pixmap().samples
    ws = Workspace()
    ws.add_pdf('converted.pdf', fixed)
    ws.add_pdf('attachment.pdf', make_pdf([123]))
    with pymupdf.open(stream=ws.build_pdf(), filetype='pdf') as output:
        assert len(output) == 3
        assert 'TABLE CONTENT PRESERVED' in output[0].get_text()
        assert 'SECOND SECTION' in output[1].get_text()


@pytest.mark.skipif(not HAS_LO, reason='LibreOffice não instalado')
def test_real_explicit_blank_page_survives_even_when_option_is_enabled():
    import pymupdf
    data = docx('<w:p><w:r><w:t>FIRST</w:t></w:r></w:p>'
                '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
                '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
                '<w:p><w:r><w:t>THIRD</w:t></w:r></w:p>')
    pdf = converter.convert_word_to_pdf('intentional.docx', data, adjust_section_spacing=True)
    with pymupdf.open(stream=pdf, filetype='pdf') as output:
        assert len(output) == 3
        assert 'FIRST' in output[0].get_text()
        assert not output[1].get_text().strip()
        assert 'THIRD' in output[2].get_text()


def test_ui_clear_resets_spacing_option(monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(converter, 'is_available', lambda: True)
    at = AppTest.from_file(str(Path(__file__).parent/'apps'/'montar_app.py'))
    at.session_state['md_pending_word'] = [{'pid':'a', 'name':'a.docx', 'data':docx(SPACER+SECTION)}]
    at.session_state['md_word_route'] = 'Converter com LibreOffice (pode alterar layout)'
    at.run()
    at.checkbox(key='md_adjust_section_spacing').check().run()
    next(b for b in at.button if b.key=='md_clear').click().run()
    assert at.session_state.filtered_state.get('md_adjust_section_spacing', False) is False


def test_ui_spacing_option_is_off_by_default_and_is_forwarded(monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from conftest import make_pdf
    monkeypatch.setattr(converter,'is_available',lambda:True)
    calls=[]
    monkeypatch.setattr(converter,'convert_word_to_pdf',lambda *a,**kw:(calls.append(kw) or make_pdf([123])))
    at=AppTest.from_file(str(Path(__file__).parent/'apps'/'montar_app.py'))
    at.session_state['md_pending_word']=[{'pid':'a','name':'test.docx','data':docx(SPACER+SECTION)}]
    at.session_state['md_word_route'] = 'Converter com LibreOffice (pode alterar layout)'
    at.run()
    option=[c for c in at.checkbox if c.key=='md_adjust_section_spacing']
    assert len(option)==1, 'Missing opt-in layout repair control'
    assert option[0].value is False
    option[0].check().run()
    at.checkbox(key='md_accept_experimental').check().run()
    next(b for b in at.button if b.key=='md_convert_word').click().run()
    assert not at.exception
    assert calls==[{'adjust_section_spacing':True}]
