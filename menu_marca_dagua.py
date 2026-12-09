import io
from pathlib import Path

import pymupdf
import pypdf
import streamlit as st
from PIL import Image, UnidentifiedImageError

from utilizadades import pegar_dados_pdf

POSICOES = ["Centro", "Superior esquerdo", "Superior direito", "Inferior esquerdo", "Inferior direito"]


def exibir_menu_marca_dagua(coluna):
    with coluna:
        st.markdown("# Adicionar marca d'água no PDF")
        st.caption(
            "Selecione o PDF original e a marca em PDF, PNG, JPG ou JPEG. "
            "A marca será aplicada em todas as páginas; o resultado é um novo PDF."
        )
        arquivo_pdf = st.file_uploader("Selecione o arquivo PDF...", type="pdf", key="marca_base_pdf")
        arquivo_marca = st.file_uploader(
            "Selecione a marca d'água (PDF ou imagem)",
            type=["pdf", "png", "jpg", "jpeg"], key="marca_arquivo",
        )
        imagem = arquivo_marca is not None and Path(arquivo_marca.name).suffix.lower() != ".pdf"
        tamanho, opacidade, posicao = 40, 30, "Centro"
        if imagem:
            st.caption(
                "Imagens: proporção preservada, aplicadas sobre o conteúdo. "
                "PNG mantém o fundo transparente. Opacidade menor deixa a marca mais discreta."
            )
            tamanho = st.slider("Tamanho (% da largura da página)", 10, 90, 40, key="marca_tamanho")
            opacidade = st.slider("Opacidade (%)", 5, 100, 30, key="marca_opacidade")
            posicao = st.selectbox("Posição da marca", POSICOES, key="marca_posicao")
        else:
            st.caption("Marca em PDF: usa a primeira página, ajustada à página inteira e atrás do conteúdo, como antes.")
        st.caption("Alterar o PDF pode invalidar assinaturas digitais. Quando necessário, assine o resultado final.")
        if st.button("Aplicar marca d'água", key="marca_processar", type="primary",
                     use_container_width=True, disabled=not (arquivo_pdf and arquivo_marca)):
            try:
                with st.spinner("Aplicando marca d'água..."):
                    dados_pdf = adicionar_marca_dagua(arquivo_pdf, arquivo_marca,
                                                     tamanho=tamanho, opacidade=opacidade, posicao=posicao)
                st.download_button("Baixar PDF com marca d'água", data=dados_pdf,
                                   file_name=f"{Path(arquivo_pdf.name).stem}_marca.pdf",
                                   mime="application/pdf", use_container_width=True, key="marca_download")
            except (ValueError, pypdf.errors.PdfReadError, OSError):
                st.error("Não foi possível aplicar a marca. Confira se o PDF não está protegido e se a marca é válida.")


def _preparar_imagem(arquivo, opacidade):
    try:
        arquivo.seek(0)
        with Image.open(arquivo) as source:
            if source.width * source.height > 25_000_000:
                raise ValueError("A imagem ultrapassa 25 milhões de pixels.")
            image = source.convert("RGBA")
        image.putalpha(image.getchannel("A").point(lambda x: round(x * opacidade / 100)))
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        return buf.getvalue(), image.width / image.height
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Não foi possível ler a imagem da marca d'água.") from exc


def _marca_imagem(pagina, png, proporcao, tamanho, posicao):
    if pagina.rotation:
        pagina.transfer_rotation_to_content()
    box = pagina.cropbox
    width, height = float(box.width), float(box.height)
    margin = min(width, height) * .03
    w = min(width * tamanho / 100, width - 2 * margin)
    h = w / proporcao
    if h > height - 2 * margin:
        h = height - 2 * margin
        w = h * proporcao
    x, y = (width - w) / 2, (height - h) / 2
    if "esquerdo" in posicao:
        x = margin
    elif "direito" in posicao:
        x = width - margin - w
    if posicao.startswith("Superior"):
        y = margin
    elif posicao.startswith("Inferior"):
        y = height - margin - h
    with pymupdf.open() as stamp:
        p = stamp.new_page(width=width, height=height)
        p.insert_image(pymupdf.Rect(x, y, x + w, y + h), stream=png)
        overlay = pypdf.PdfReader(io.BytesIO(stamp.tobytes())).pages[0]
        pagina.merge_transformed_page(overlay, pypdf.Transformation().translate(float(box.left), float(box.bottom)), over=True)


def adicionar_marca_dagua(arquivo_pdf, arquivo_marca, *, tamanho=40, opacidade=30, posicao="Centro"):
    arquivo_pdf.seek(0)
    arquivo_marca.seek(0)
    leitor_pdf = pypdf.PdfReader(arquivo_pdf)
    escritor = pypdf.PdfWriter()
    imagem = Path(getattr(arquivo_marca, "name", "marca.pdf")).suffix.lower() in (".png", ".jpg", ".jpeg")
    if imagem:
        if not (10 <= tamanho <= 90 and 0 <= opacidade <= 100 and posicao in POSICOES):
            raise ValueError("Ajustes da imagem inválidos.")
        png, proporcao = _preparar_imagem(arquivo_marca, opacidade)
        for pagina in leitor_pdf.pages:
            _marca_imagem(pagina, png, proporcao, tamanho, posicao)
            escritor.add_page(pagina)
    else:
        # Preserva o modo PDF: primeira página, escala completa, fundo.
        leitor_marca = pypdf.PdfReader(arquivo_marca)
        for pagina in leitor_pdf.pages:
            pagina_marca = leitor_marca.pages[0]
            transf = pypdf.Transformation().scale(pagina.mediabox.width / pagina_marca.mediabox.width,
                                                 pagina.mediabox.height / pagina_marca.mediabox.height)
            pagina.merge_transformed_page(pagina_marca, transf, over=False)
            escritor.add_page(pagina)
    return pegar_dados_pdf(escritor)
