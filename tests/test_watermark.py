"""Marca PDF preservada e imagem com proporção, posição e transparência."""
import io
from types import SimpleNamespace

import pymupdf
import pytest
from PIL import Image
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from conftest import make_pdf
from menu_marca_dagua import adicionar_marca_dagua


def image_upload(mode='RGBA'):
    image = Image.new(mode, (200, 100), (255, 0, 0, 255) if mode=='RGBA' else (255,0,0))
    out = io.BytesIO(); image.save(out, format='PNG' if mode=='RGBA' else 'JPEG')
    out.seek(0); out.name = 'logo.png' if mode=='RGBA' else 'logo.jpg'
    return out


def test_legacy_pdf_watermark_keeps_page_count():
    out = adicionar_marca_dagua(io.BytesIO(make_pdf([300,400])), io.BytesIO(make_pdf([100])))
    assert len(PdfReader(io.BytesIO(out)).pages) == 2


@pytest.mark.parametrize('mode',['RGBA','RGB'])
def test_image_watermark_geometry_and_opacity(mode):
    pdf = make_pdf([400,600])
    out = adicionar_marca_dagua(io.BytesIO(pdf), image_upload(mode), tamanho=50, opacidade=50, posicao='Centro')
    with pymupdf.open(stream=out, filetype='pdf') as doc:
        assert len(doc) == 2
        for page in doc:
            pix = page.get_pixmap()
            im=Image.frombytes('RGB',(pix.width,pix.height),pix.samples)
            # Vermelho 50% sobre branco: pixel central rosa, exterior branco.
            r,g,b=im.getpixel((pix.width//2,pix.height//2))
            assert r>245 and 115<g<140 and 115<b<140
            assert im.getpixel((0,0)) == (255,255,255)
            rect=page.get_image_rects(page.get_images()[0][0])[0]
            assert rect.width / rect.height == pytest.approx(2, abs=.01)
            assert rect.width == pytest.approx(page.rect.width*.5,abs=1)


def test_image_position_top_right():
    out=adicionar_marca_dagua(io.BytesIO(make_pdf([400])),image_upload(),tamanho=25,opacidade=100,posicao='Superior direito')
    with pymupdf.open(stream=out,filetype='pdf') as doc:
        page=doc[0]; r=page.get_image_rects(page.get_images()[0][0])[0]
        assert r.x0 > page.rect.width/2 and r.y0 < page.rect.height/4


def test_transparent_png_keeps_background():
    im=Image.new('RGBA',(200,100),(255,0,0,0)); im.putpixel((100,50),(255,0,0,255))
    buf=io.BytesIO();im.save(buf,format='PNG');buf.seek(0);buf.name='logo.png'
    out=adicionar_marca_dagua(io.BytesIO(make_pdf([400])),buf,tamanho=50,opacidade=100)
    with pymupdf.open(stream=out,filetype='pdf') as doc:
        p=doc[0].get_pixmap();assert p.pixel(p.width//2-20,p.height//2)==(255,255,255)


def test_cropped_rotated_page_uses_visible_area():
    from pypdf import PdfWriter
    writer=PdfWriter();page=writer.add_blank_page(800,800)
    page.cropbox.lower_left=(200,200);page.cropbox.upper_right=(600,600)
    page.rotate(90)
    buf=io.BytesIO();writer.write(buf)
    out=adicionar_marca_dagua(buf,image_upload(),tamanho=50,opacidade=100,posicao='Superior direito')
    with pymupdf.open(stream=out,filetype='pdf') as doc:
        p=doc[0];r=p.get_image_rects(p.get_images()[0][0])[0]
        assert r.width==pytest.approx(p.rect.width*.5,abs=1)
        assert 0<=r.x0<r.x1<=p.rect.width and 0<=r.y0<r.y1<=p.rect.height


def test_pdf_watermark_preserves_original_and_stamp_text_on_every_page():
    with pymupdf.open() as stamp:
        stamp.new_page().insert_text((20,40),'MARCA PDF')
        mark=io.BytesIO(stamp.tobytes())
    with pymupdf.open() as base:
        for i in range(2):
            base.new_page().insert_text((20,100),f'ORIGINAL {i}')
        original=io.BytesIO(base.tobytes())
    out=adicionar_marca_dagua(original,mark)
    with pymupdf.open(stream=out,filetype='pdf') as result:
        assert len(result)==2
        for i,page in enumerate(result):
            assert 'MARCA PDF' in page.get_text() and f'ORIGINAL {i}' in page.get_text()


def test_image_settings_execute_in_streamlit(monkeypatch):
    import streamlit as st
    import streamlit_option_menu
    monkeypatch.setattr(streamlit_option_menu,'option_menu',lambda **kw:"Adicionar marca d'água")
    original=io.BytesIO(make_pdf([400]));original.name='base.pdf'
    logo=image_upload()
    real=st.file_uploader
    def upload(*args,**kwargs):
        real(*args,**kwargs)
        return original if kwargs.get('key')=='marca_base_pdf' else logo
    monkeypatch.setattr(st,'file_uploader',upload)
    at=AppTest.from_file('app.py',default_timeout=30).run()
    at.slider(key='marca_tamanho').set_value(60)
    at.slider(key='marca_opacidade').set_value(70)
    at.selectbox(key='marca_posicao').select('Inferior esquerdo').run()
    at.button(key='marca_processar').click().run()
    assert not at.exception and not at.error
    assert len(at.get('download_button'))==1


def test_invalid_image_is_rejected():
    data=io.BytesIO(b'invalido');data.name='logo.png'
    with pytest.raises(ValueError,match='imagem'):
        adicionar_marca_dagua(io.BytesIO(make_pdf([400])),data)


def test_watermark_screen_accepts_pdf_png_jpg_and_has_isolated_keys(monkeypatch):
    import streamlit_option_menu
    monkeypatch.setattr(streamlit_option_menu,'option_menu',lambda **kw:"Adicionar marca d'água")
    at=AppTest.from_file('app.py',default_timeout=30).run()
    assert not at.exception
    ups=at.get('file_uploader')
    assert ups[0].proto.id.endswith('-marca_base_pdf') and ups[1].proto.id.endswith('-marca_arquivo')
    assert {'.pdf','.png','.jpg','.jpeg'} <= set(ups[1].proto.type)
