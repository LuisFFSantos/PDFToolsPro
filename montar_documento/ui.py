"""Tela Streamlit 'Montar documento'.

Único módulo que conhece st.session_state. Todas as chaves usam o prefixo `md_`.
"""
from __future__ import annotations

import os
import uuid

import streamlit as st

from montar_documento import converter as md_conv
from montar_documento.engine import (
    MB,
    PdfValidationError,
    Workspace,
    render_thumbnail,
    sanitize_output_name,
)
from montar_documento.textos import LABEL_ANEXOS, LABEL_ENTRADA

GRID_BLOCK = 24
_ORIGINS = {
    "local": "PDF local",
    "word-local": "Word → PDF",
}


# ── estado ───────────────────────────────────────────────────────────────────

def _state():
    ss = st.session_state
    if not isinstance(ss.get("md_workspace"), Workspace):
        ss["md_workspace"] = Workspace()
    ss.setdefault("md_output", None)
    ss.setdefault("md_uploader_nonce", 0)
    ss.setdefault("md_seen_uploads", set())
    ss.setdefault("md_pending_word", [])
    return ss, ss["md_workspace"]


# ── callbacks de organização ─────────────────────────────────────────────────

def _safe(fn, *args):
    try:
        fn(*args)
    except (KeyError, ValueError):
        pass  # clique duplicado/obsoleto: ignora


def _cb_rotate(uid, delta):
    _safe(st.session_state["md_workspace"].rotate_page, uid, delta)


def _cb_remove_page(uid):
    _safe(st.session_state["md_workspace"].remove_page, uid)


def _cb_remove_doc(doc_id):
    _safe(st.session_state["md_workspace"].remove_document, doc_id)


def _cb_remove_word(pid):
    ss = st.session_state
    ss["md_pending_word"] = [w for w in ss["md_pending_word"] if w["pid"] != pid]


def _cb_clear():
    ss = st.session_state
    ss["md_workspace"].clear()
    ss["md_output"] = None
    ss["md_pending_word"] = []
    ss["md_seen_uploads"] = set()
    ss["md_uploader_nonce"] = ss.get("md_uploader_nonce", 0) + 1


# ── seções ───────────────────────────────────────────────────────────────────

def _ingest_uploads(ws: Workspace, files):
    ss = st.session_state
    for f in files or []:
        fid = getattr(f, "file_id", None) or f"{f.name}:{f.size}"
        if fid in ss["md_seen_uploads"]:
            continue
        ss["md_seen_uploads"].add(fid)
        ext = os.path.splitext(f.name)[1].lower()
        if ext == ".pdf":
            try:
                ws.add_pdf(f.name, f.getvalue(), origin="local")
            except PdfValidationError as exc:
                st.error(str(exc))
        elif ext in md_conv.WORD_EXTS:
            if f.size > md_conv.MAX_WORD_BYTES:
                st.error(
                    f"'{f.name}' tem {f.size / MB:.1f} MB; a conversão Word→PDF aceita até "
                    f"{md_conv.MAX_WORD_BYTES // MB} MB."
                )
                continue
            ss["md_pending_word"].append({"pid": uuid.uuid4().hex, "name": f.name, "data": f.getvalue()})
        else:
            st.error(f"'{f.name}': tipo não suportado. Use PDF, DOC ou DOCX.")


def _secao_entrada(ws: Workspace):
    ss = st.session_state
    st.markdown("### 1. Adicionar arquivos")
    files = st.file_uploader(
        LABEL_ENTRADA,
        type=["pdf", "doc", "docx"],
        accept_multiple_files=True,
        key=f"md_upload_{ss['md_uploader_nonce']}",
    )
    _ingest_uploads(ws, files)
    st.caption(
        "Arquivos Word são convertidos em PDF aqui mesmo no servidor do app (LibreOffice), "
        "sem login e sem envio a serviços externos."
    )
    st.info(
        "**Arquivos do SharePoint:** no SharePoint, abra a pasta e clique em "
        "**Adicionar atalho ao OneDrive** (só uma vez). A pasta passa a aparecer no "
        "Explorador de Arquivos, dentro do OneDrive. Depois, clique em **Selecionar arquivos** "
        "acima e escolha o documento direto nessa pasta, sem precisar baixá-lo."
    )


def _secao_word(ws: Workspace):
    ss = st.session_state
    pending = ss["md_pending_word"]
    if not pending:
        return
    st.markdown("### Word aguardando conversão")
    for w in pending:
        c1, c2 = st.columns([5, 1])
        c1.markdown(f"**{w['name']}** ({len(w['data']) / 1024:.0f} KB)")
        c2.button("Remover", key=f"md_rm_word_{w['pid']}", on_click=_cb_remove_word, args=(w["pid"],))

    route = st.radio(
        "Como preparar o documento Word?",
        ["Usar PDF exportado pelo Word (recomendado)",
         "Converter com LibreOffice (pode alterar layout)"],
        key="md_word_route",
    )
    if route == "Usar PDF exportado pelo Word (recomendado)":
        st.info(
            "No Word, use Arquivo → Exportar → Criar PDF/XPS (ou Salvar como → PDF). "
            "Adicione esse PDF em 'Adicionar arquivos' e os anexos abaixo. "
            "O DOC/DOCX pendente não será convertido nem incluído na montagem; pode removê-lo da lista. "
            "O app une as páginas do PDF sem recalcular o layout do Word. "
            "Para manter a aparência e as cores, deixe 'Gerar em preto e branco' desmarcado."
        )
        return

    available = md_conv.is_available()
    if not available:
        st.warning("Conversor de Word indisponível neste servidor (LibreOffice não instalado).")
    st.caption(
        "A conversão usa o LibreOffice e pode alterar fontes, tabelas e paginação em relação ao Word. "
        "Confira o PDF. Para máxima fidelidade, exporte o PDF no próprio Word e envie esse PDF para montar."
    )
    adjust_spacing = False
    accepted = False
    if any(w["name"].lower().endswith(".docx") for w in pending):
        with st.expander("Ajuste experimental de compatibilidade DOCX", expanded=False):
            adjust_spacing = st.checkbox(
                "Experimental: ajustar páginas extras por espaçamento (DOCX)",
                value=False,
                key="md_adjust_section_spacing",
                help=(
                    "Reduz parágrafos vazios com espaço antes de quebras de seção de próxima página. "
                    "Não apaga páginas nem modifica o Word original. Pode deslocar conteúdo e não "
                    "corrige fontes substituídas ou garante fidelidade ao Word."
                ),
            )
            if adjust_spacing:
                st.warning(
                    "Ajuste experimental: pode deslocar tabelas e paginação. A contagem de páginas "
                    "não comprova fidelidade. Para reconverter sem ajuste, baixe antes o resultado "
                    "para comparação, limpe a sessão (remove também os anexos), envie o Word novamente "
                    "e deixe esta opção desmarcada. Arquivos DOC seguem sem esse ajuste."
                )
                accepted = st.checkbox(
                    "Entendo que o ajuste é experimental e pode deslocar tabelas e paginação",
                    value=False, key="md_accept_experimental",
                )
    if st.button(
        "Converter Word para PDF",
        key="md_convert_word",
        type="primary",
        disabled=not available or (adjust_spacing and not accepted),
    ):
        total = len(pending)
        for n, w in enumerate(list(pending), start=1):
            try:
                with st.spinner(f"Convertendo '{w['name']}' ({n}/{total})..."):
                    options = {"adjust_section_spacing": True} if adjust_spacing else {}
                    pdf = md_conv.convert_word_to_pdf(w["name"], w["data"], **options)
                ws.add_pdf(md_conv.pdf_name(w["name"]), pdf, origin="word-local")
                _cb_remove_word(w["pid"])
                st.success(f"'{w['name']}' convertido. Confira o layout antes de usar.")
                st.caption(
                    "Conversão com ajuste experimental de espaçamento."
                    if adjust_spacing and w["name"].lower().endswith(".docx")
                    else "Conversão LibreOffice sem ajuste de espaçamento."
                )
            except md_conv.ConversionError as exc:
                st.error(str(exc))
            except PdfValidationError as exc:
                st.error(str(exc))


def _secao_anexos(ws: Workspace):
    if not ws.documents:
        return
    st.markdown("### Anexar assinatura ou outro PDF (opcional)")
    st.caption(
        "Quer apenas converter? Use 'Baixar PDF convertido' abaixo. "
        "Para concluir o protocolo com a assinatura, adicione o PDF aqui: "
        "as páginas entram no final e podem ser organizadas logo abaixo, sem trocar de tela."
    )
    files = st.file_uploader(
        LABEL_ANEXOS,
        type=["pdf"],
        accept_multiple_files=True,
        key=f"md_append_{st.session_state['md_uploader_nonce']}",
    )
    _ingest_uploads(ws, files)
    st.caption(
        "Unir PDFs não preserva a validade de assinaturas digitais criptográficas. "
        "Se necessário, assine digitalmente o documento final após a montagem."
    )


def _secao_documentos(ws: Workspace):
    if not ws.documents:
        return
    lim = ws.limits
    st.markdown("### Documentos")
    st.caption(
        f"{len(ws.pages)}/{lim.max_total_pages} páginas · {ws.total_bytes / MB:.1f}/{lim.max_total_bytes / MB:.0f} MB · "
        f"{len(ws.documents)}/{lim.max_documents} documentos"
    )
    st.caption(
        "Arraste os documentos completos para definir a ordem. As páginas de cada documento "
        "acompanham o movimento na sua ordem atual. Se páginas estiverem intercaladas, "
        "elas serão reunidas por documento ao arrastar."
    )
    _sortable_documents(ws)
    for doc in list(ws.documents.values()):
        n = sum(1 for p in ws.pages if p.doc_id == doc.doc_id)
        c1, c2, c3 = st.columns([5, 2, 2])
        c1.markdown(f"**{doc.name}** — {_ORIGINS.get(doc.origin, doc.origin)} · {n}/{doc.page_count} pág.")
        if doc.origin == "word-local":
            c1.caption(
                "PDF convertido pelo LibreOffice: confira fontes, tabelas e paginação. "
                "Mudar as opções não altera este PDF já convertido. Para reconverter, baixe "
                "o resultado para comparação, limpe a sessão (remove também os anexos) e envie "
                "o Word novamente. Se precisar preservar o layout do Word, use seu PDF exportado."
            )
            c2.download_button(
                "Baixar PDF convertido",
                data=doc.data,
                file_name=sanitize_output_name(doc.name),
                mime="application/pdf",
                key=f"md_dl_doc_{doc.doc_id}",
            )
        c3.button("Remover documento", key=f"md_rmdoc_{doc.doc_id}", on_click=_cb_remove_doc, args=(doc.doc_id,))


def _secao_paginas(ws: Workspace):
    st.markdown("### 2. Organizar páginas")
    if not ws.pages:
        st.caption("Adicione PDFs ou converta arquivos Word para organizar as páginas aqui.")
        return

    st.caption("Arraste os cards para reordenar páginas, inclusive entre documentos.")
    _sortable(ws)
    total = len(ws.pages)
    start = 0
    if total > GRID_BLOCK:
        blocks = list(range(0, total, GRID_BLOCK))
        start = st.selectbox(
            "Páginas exibidas",
            blocks,
            format_func=lambda s: f"{s + 1}–{min(s + GRID_BLOCK, total)} de {total}",
            key="md_grid_block",
        )
    show_thumbs = st.toggle("Mostrar miniaturas", value=True, key="md_thumbs")

    for pos in range(start, min(start + GRID_BLOCK, total)):
        page = ws.pages[pos]
        doc = ws.documents[page.doc_id]
        cols = st.columns([2, 5, 1, 1, 1], vertical_alignment="center")
        if show_thumbs:
            src = render_thumbnail(doc.data, page.page_index, page.rotation, zoom=0.2)
            if src:
                cols[0].image(src, use_container_width=True)
            else:
                cols[0].markdown("*(sem prévia)*")
        rot = f" · girada {page.rotation}°" if page.rotation else ""
        cols[1].markdown(f"**{pos + 1}.** {doc.name} — pág. {page.page_index + 1}{rot}")
        u = page.uid
        cols[2].button(":material/rotate_left:", key=f"md_rot_l_{u}", help="Girar 90° anti-horário",
                       on_click=_cb_rotate, args=(u, -90))
        cols[3].button(":material/rotate_right:", key=f"md_rot_r_{u}", help="Girar 90° horário",
                       on_click=_cb_rotate, args=(u, 90))
        cols[4].button(":material/delete:", key=f"md_del_{u}", help="Remover página",
                       on_click=_cb_remove_page, args=(u,))

def _sortable_documents(ws: Workspace):
    from streamlit_sortables import sort_items

    labels = [f"{i}. {doc.name} · #{doc.doc_id}" for i, doc in enumerate(ws.documents.values(), 1)]
    by_label = dict(zip(labels, ws.documents))
    result = sort_items(labels, direction="vertical", key=f"md_docs_sort_{ws.version}")
    if isinstance(result, list) and result != labels and sorted(result) == sorted(labels):
        ws.set_document_order([by_label[label] for label in result])
        st.rerun()


def _sortable(ws: Workspace):
    try:
        from streamlit_sortables import sort_items
    except Exception:
        st.caption("Componente de arrastar indisponível. Recarregue a página ou contate o responsável pelo app.")
        return
    labels = [ws.page_label(p) for p in ws.pages]
    by_label = {label: p.uid for label, p in zip(labels, ws.pages)}
    result = sort_items(labels, direction="horizontal", key=f"md_sort_{ws.version}")
    if isinstance(result, list) and result != labels and sorted(result) == sorted(labels):
        ws.set_order([by_label[label] for label in result])
        st.rerun()


def _secao_saida(ws: Workspace):
    ss = st.session_state
    out = ss.get("md_output")
    st.markdown("### 3. Gerar documento")
    grayscale = st.checkbox("Gerar em preto e branco", value=False, key="md_grayscale")
    st.caption(
        "Aplica tons de cinza a todo o PDF final, inclusive imagens e Word convertido. "
        "Desmarcado, mantém as cores originais. Os arquivos de origem e o download "
        "individual do Word convertido não mudam. Na saída em cinza, comentários e "
        "campos passam a fazer parte da página e deixam de ser editáveis."
    )
    if out is not None and (
        out.get("version") != ws.version or out.get("grayscale", False) != grayscale
    ):
        ss["md_output"] = out = None

    nome = st.text_input("Nome do arquivo de saída", value="documento_montado", key="md_output_name")
    if st.button("Gerar PDF", key="md_build", type="primary", disabled=not ws.pages, use_container_width=True):
        try:
            with st.spinner("Montando PDF..."):
                data = ws.build_pdf(grayscale=grayscale)
            ss["md_output"] = out = {"version": ws.version, "grayscale": grayscale, "data": data, "name": sanitize_output_name(nome)}
        except Exception as exc:  # pypdf pode falhar em PDFs exóticos
            st.error(f"Não foi possível montar o PDF ({type(exc).__name__}).")

    if out is not None:
        out["name"] = sanitize_output_name(nome)
        st.success(f"PDF pronto: **{len(ws.pages)} página(s)**, {len(out['data']) / MB:.2f} MB.")
        st.download_button(
            "Download do PDF montado",
            data=out["data"],
            file_name=out["name"],
            mime="application/pdf",
            type="primary",
            use_container_width=True,
            key="md_download",
        )

    st.divider()
    st.button(
        "Limpar sessão (remove arquivos e resultado)",
        key="md_clear",
        on_click=_cb_clear,
    )


def exibir_menu_montar_documento(coluna):
    with coluna:
        st.markdown(
            """
        # Montar documento

        Junte PDFs e documentos Word (convertidos em PDF automaticamente); depois reordene,
        gire ou remova páginas e baixe um único PDF.
        """
        )
        ss, ws = _state()
        _secao_entrada(ws)
        _secao_word(ws)
        _secao_anexos(ws)
        _secao_documentos(ws)
        _secao_paginas(ws)
        _secao_saida(ws)
