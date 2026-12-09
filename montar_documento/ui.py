"""Tela Streamlit 'Montar documento'.

Único módulo que conhece st.session_state. Todas as chaves usam o prefixo `md_`.
"""
from __future__ import annotations

import os
import uuid

import streamlit as st

from montar_documento import converter as md_conv
from montar_documento import sharepoint_link as md_link
from montar_documento.engine import (
    MB,
    PdfValidationError,
    Workspace,
    render_thumbnail,
    sanitize_output_name,
)

GRID_BLOCK = 24
SORTABLE_MAX_PAGES = 200
_ORIGINS = {
    "local": "PDF local",
    "word-local": "Word → PDF",
    "sharepoint-link": "SharePoint (link)",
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


def _cb_move(uid, offset):
    _safe(st.session_state["md_workspace"].move_page, uid, offset)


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


def _cb_add_link():
    """Baixa o link no clique; mensagem fica em md_link_msg para o próximo render."""
    ss = st.session_state
    url = (ss.get("md_link_url") or "").strip()
    ws = ss["md_workspace"]
    max_bytes = max(ws.limits.max_file_bytes, md_conv.MAX_WORD_BYTES)
    try:
        shared = md_link.download_shared_file(url, max_bytes=max_bytes)
        if shared.kind == "pdf":
            ws.add_pdf(shared.name, shared.data, origin="sharepoint-link")
            msg = f"'{shared.name}' adicionado do SharePoint."
        else:
            if len(shared.data) > md_conv.MAX_WORD_BYTES:
                raise md_link.SharePointLinkError(
                    f"'{shared.name}' tem {len(shared.data) / MB:.1f} MB; a conversão Word→PDF aceita até "
                    f"{md_conv.MAX_WORD_BYTES // MB} MB."
                )
            ss["md_pending_word"].append({"pid": uuid.uuid4().hex, "name": shared.name, "data": shared.data})
            msg = f"'{shared.name}' baixado do SharePoint. Converta abaixo para PDF."
        ss["md_link_msg"] = ("success", msg)
        ss["md_link_url"] = ""
    except (md_link.SharePointLinkError, PdfValidationError) as exc:
        ss["md_link_msg"] = ("error", str(exc))


def _secao_entrada(ws: Workspace):
    ss = st.session_state
    st.markdown("### 1. Adicionar arquivos")
    files = st.file_uploader(
        "PDF, DOC ou DOCX (vários arquivos)",
        type=["pdf", "doc", "docx"],
        accept_multiple_files=True,
        key=f"md_upload_{ss['md_uploader_nonce']}",
    )
    _ingest_uploads(ws, files)
    st.caption(
        "Arquivos Word são convertidos em PDF aqui mesmo no servidor do app (LibreOffice), "
        "sem login e sem envio a serviços externos."
    )

    c1, c2 = st.columns([5, 2], vertical_alignment="bottom")
    c1.text_input(
        "Ou cole o link do arquivo no SharePoint",
        key="md_link_url",
        placeholder="https://empresa.sharepoint.com/:w:/s/...",
    )
    c2.button("Adicionar do link", key="md_link_add", on_click=_cb_add_link, use_container_width=True)
    msg = ss.pop("md_link_msg", None)
    if msg:
        (st.success if msg[0] == "success" else st.error)(msg[1])
    st.caption(
        "Funciona com links 'Qualquer pessoa com o link' (SharePoint → Compartilhar → Copiar link), "
        "se a empresa permitir esse tipo. Links restritos à empresa pedem login: nesse caso, "
        "baixe o arquivo ou use a pasta sincronizada no computador."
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

    available = md_conv.is_available()
    if not available:
        st.warning("Conversor de Word indisponível neste servidor (LibreOffice não instalado).")
    st.caption(
        "A conversão usa o LibreOffice. Documentos com layout complexo (caixas de texto, SmartArt, "
        "sumário automático) podem ter pequenas diferenças em relação ao Word; confira o PDF."
    )
    if st.button(
        "Converter Word para PDF",
        key="md_convert_word",
        type="primary",
        disabled=not available,
    ):
        total = len(pending)
        for n, w in enumerate(list(pending), start=1):
            try:
                with st.spinner(f"Convertendo '{w['name']}' ({n}/{total})..."):
                    pdf = md_conv.convert_word_to_pdf(w["name"], w["data"])
                ws.add_pdf(md_conv.pdf_name(w["name"]), pdf, origin="word-local")
                _cb_remove_word(w["pid"])
                st.success(f"'{w['name']}' convertido.")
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
        "PDF da assinatura ou outros anexos",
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
    for doc in list(ws.documents.values()):
        n = sum(1 for p in ws.pages if p.doc_id == doc.doc_id)
        c1, c2, c3 = st.columns([5, 2, 2])
        c1.markdown(f"**{doc.name}** — {_ORIGINS.get(doc.origin, doc.origin)} · {n}/{doc.page_count} pág.")
        if doc.origin == "word-local":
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
        cols = st.columns([2, 5, 1, 1, 1, 1, 1], vertical_alignment="center")
        if show_thumbs:
            src = render_thumbnail(doc.data, page.page_index, page.rotation, zoom=0.2)
            if src:
                cols[0].image(src, use_container_width=True)
            else:
                cols[0].markdown("*(sem prévia)*")
        rot = f" · girada {page.rotation}°" if page.rotation else ""
        cols[1].markdown(f"**{pos + 1}.** {doc.name} — pág. {page.page_index + 1}{rot}")
        u = page.uid
        cols[2].button("↺", key=f"md_rot_l_{u}", help="Girar 90° anti-horário", on_click=_cb_rotate, args=(u, -90))
        cols[3].button("↻", key=f"md_rot_r_{u}", help="Girar 90° horário", on_click=_cb_rotate, args=(u, 90))
        cols[4].button("↑", key=f"md_up_{u}", help="Mover para cima", on_click=_cb_move, args=(u, -1), disabled=pos == 0)
        cols[5].button(
            "↓", key=f"md_down_{u}", help="Mover para baixo", on_click=_cb_move, args=(u, 1), disabled=pos == total - 1
        )
        cols[6].button("🗑", key=f"md_del_{u}", help="Remover página", on_click=_cb_remove_page, args=(u,))

    if total <= SORTABLE_MAX_PAGES:
        with st.expander("Reordenar arrastando (todas as páginas)"):
            _sortable(ws)
    else:
        st.caption(f"Arrastar para reordenar fica disponível até {SORTABLE_MAX_PAGES} páginas; use ↑/↓.")


def _sortable(ws: Workspace):
    try:
        from streamlit_sortables import sort_items
    except Exception:
        st.caption("Componente de arrastar indisponível; use ↑/↓.")
        return
    labels = [ws.page_label(p) for p in ws.pages]
    by_label = {label: p.uid for label, p in zip(labels, ws.pages)}
    result = sort_items(labels, direction="vertical", key=f"md_sort_{ws.version}")
    if isinstance(result, list) and result != labels and sorted(result) == sorted(labels):
        ws.set_order([by_label[label] for label in result])
        st.rerun()


def _secao_saida(ws: Workspace):
    ss = st.session_state
    out = ss.get("md_output")
    if out is not None and out.get("version") != ws.version:
        ss["md_output"] = out = None  # qualquer mudança invalida a saída

    st.markdown("### 3. Gerar documento")
    nome = st.text_input("Nome do arquivo de saída", value="documento_montado", key="md_output_name")
    if st.button("Gerar PDF", key="md_build", type="primary", disabled=not ws.pages, use_container_width=True):
        try:
            with st.spinner("Montando PDF..."):
                data = ws.build_pdf()
            ss["md_output"] = out = {"version": ws.version, "data": data, "name": sanitize_output_name(nome)}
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
