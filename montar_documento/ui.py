"""Tela Streamlit 'Montar documento'.

Único módulo que conhece st.session_state. Todas as chaves usam o prefixo
`md_`; o estado de autenticação usa `md_auth_` e vive SOMENTE na sessão.
"""
from __future__ import annotations

import os
import time
import uuid
from datetime import datetime

import requests
import streamlit as st

from montar_documento import auth as md_auth
from montar_documento import graph as md_graph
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
    "sharepoint": "PDF do SharePoint/OneDrive",
    "sharepoint-word": "Word do SharePoint/OneDrive → PDF",
    "word-local": "Word local → PDF (Microsoft)",
}
_SETUP_HELP = """
**Integração Microsoft não configurada** — PDFs locais continuam funcionando normalmente.

Para importar links do SharePoint/OneDrive e converter Word com a Microsoft, registre um
aplicativo *público* no Microsoft Entra ID (contas pessoais + organizacionais, *Allow public
client flows* ativado, permissão delegada `Files.ReadWrite`) e informe o `client_id` em
`.streamlit/secrets.toml`:

```toml
[microsoft]
client_id = "00000000-0000-0000-0000-000000000000"
tenant = "common"
```

Detalhes no README (seção *Montar documento*).
"""


# ── estado ───────────────────────────────────────────────────────────────────

def _state():
    ss = st.session_state
    if not isinstance(ss.get("md_workspace"), Workspace):
        ss["md_workspace"] = Workspace()
    ss.setdefault("md_output", None)
    ss.setdefault("md_uploader_nonce", 0)
    ss.setdefault("md_seen_uploads", set())
    ss.setdefault("md_pending_word", [])
    ss.setdefault("md_cleanup_warnings", [])
    return ss, ss["md_workspace"]


def _load_config():
    try:
        secrets = st.secrets.to_dict() if hasattr(st.secrets, "to_dict") else dict(st.secrets)
    except Exception:
        secrets = {}
    try:
        return md_auth.load_config(secrets, os.environ), None
    except md_auth.ConfigError as exc:
        return None, str(exc)


def _token():
    tok = st.session_state.get("md_auth_token")
    if tok is not None and not md_auth.token_is_valid(tok):
        st.session_state["md_auth_token"] = None
        st.session_state["md_auth_msg"] = ("warning", "A sessão Microsoft expirou. Conecte novamente.")
        return None
    return tok


def _client(ws: Workspace):
    tok = _token()
    if tok is None:
        return None
    return md_graph.GraphClient(tok.access_token, max_download_bytes=ws.limits.max_file_bytes)


# ── callbacks de autenticação ────────────────────────────────────────────────

def _cb_login(cfg):
    try:
        with requests.Session() as http:
            flow = md_auth.start_device_flow(cfg, http, time.time())
        st.session_state["md_auth_flow"] = flow
        st.session_state["md_auth_msg"] = None
    except md_auth.AuthError as exc:
        st.session_state["md_auth_flow"] = None
        st.session_state["md_auth_msg"] = ("error", str(exc))


def _cb_poll(cfg):
    flow = st.session_state.get("md_auth_flow")
    if flow is None:
        return
    with requests.Session() as http:
        res = md_auth.poll_device_flow(cfg, flow, http, time.time())
    if res.status == "success":
        st.session_state["md_auth_token"] = res.token
        st.session_state["md_auth_flow"] = None
        st.session_state["md_auth_msg"] = ("success", "Conectado à Microsoft.")
    elif res.status in ("expired", "denied", "error"):
        st.session_state["md_auth_flow"] = None
        st.session_state["md_auth_msg"] = ("error", res.message)
    else:
        st.session_state["md_auth_flow"] = res.flow
        st.session_state["md_auth_msg"] = ("info", res.message)


def _cb_logout():
    for key in [k for k in st.session_state.keys() if str(k).startswith("md_auth_")]:
        del st.session_state[key]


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
    ss["md_cleanup_warnings"] = []
    ss["md_uploader_nonce"] = ss.get("md_uploader_nonce", 0) + 1
    ss["md_link_input"] = ""


def _cb_dismiss_warnings():
    st.session_state["md_cleanup_warnings"] = []


# ── seções ───────────────────────────────────────────────────────────────────

def _secao_microsoft(cfg, cfg_error):
    ss = st.session_state
    st.markdown("### 1. Conta Microsoft *(opcional)*")
    if cfg_error:
        st.error(f"Configuração Microsoft inválida: {cfg_error}")
        return
    if cfg is None:
        st.info(_SETUP_HELP)
        return

    msg = ss.get("md_auth_msg")
    tok = _token()
    if tok is not None:
        hora = datetime.fromtimestamp(tok.expires_at).strftime("%H:%M")
        st.success(f"Conectado à Microsoft (sessão válida até ~{hora}; credencial guardada só nesta aba).")
        st.button("Desconectar", key="md_logout", on_click=_cb_logout)
        return

    flow = ss.get("md_auth_flow")
    if msg:
        getattr(st, msg[0], st.info)(msg[1])
    if flow is not None:
        st.info(
            f"Abra **{flow.verification_uri}** em outra aba, digite o código **{flow.user_code}** "
            "e faça login na página da Microsoft. Depois clique em *Já autorizei*."
        )
        st.link_button("Abrir página de login da Microsoft", flow.verification_uri)
        c1, c2 = st.columns(2)
        c1.button("Já autorizei — verificar", key="md_poll", on_click=_cb_poll, args=(cfg,), type="primary")
        c2.button("Cancelar login", key="md_cancel_login", on_click=_cb_logout)
        return
    st.caption(
        "O login acontece na página oficial da Microsoft (código de dispositivo). "
        "Este app nunca pede sua senha."
    )
    st.button("Entrar com Microsoft", key="md_login", on_click=_cb_login, args=(cfg,))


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
        elif ext in md_graph.WORD_EXTS:
            if f.size > md_graph.MAX_WORD_CONVERSION_BYTES:
                st.error(
                    f"'{f.name}' tem {f.size / MB:.1f} MB; a conversão Word→PDF do Microsoft Graph aceita até 2 MB."
                )
                continue
            ss["md_pending_word"].append({"pid": uuid.uuid4().hex, "name": f.name, "data": f.getvalue()})
        else:
            st.error(f"'{f.name}': tipo não suportado. Use PDF, DOC ou DOCX.")


def _handle_graph_error(exc):
    if isinstance(exc, md_graph.AuthExpiredError):
        # Esquece a credencial e redesenha a tela já desconectada (mensagem preservada).
        _cb_logout()
        st.session_state["md_auth_msg"] = ("error", str(exc))
        st.rerun()
    st.error(str(exc))


def _secao_entrada(ws: Workspace, cfg):
    ss = st.session_state
    st.markdown("### 2. Adicionar arquivos")
    files = st.file_uploader(
        "PDF, DOC ou DOCX (vários arquivos)",
        type=["pdf", "doc", "docx"],
        accept_multiple_files=True,
        key=f"md_upload_{ss['md_uploader_nonce']}",
    )
    _ingest_uploads(ws, files)

    if cfg is None:
        return
    connected = _token() is not None
    st.text_input(
        "Link de ARQUIVO do SharePoint/OneDrive",
        key="md_link_input",
        placeholder="https://empresa.sharepoint.com/:w:/s/Equipe/...",
        disabled=not connected,
    )
    st.caption(
        "Somente links de um arquivo (não de pastas). PDFs são baixados sem alterar o original; "
        "Word (até 2 MB) é convertido pela Microsoft direto do original, sem cópia nem exclusão."
    )
    if st.button("Importar link", key="md_import_link", disabled=not connected):
        client = _client(ws)
        if client is None:
            st.error("Conecte-se à Microsoft primeiro.")
            return
        try:
            with st.spinner("Buscando arquivo no SharePoint/OneDrive..."):
                res = md_graph.import_from_share_link(client, ss.get("md_link_input", ""))
                ws.add_pdf(res.name, res.pdf_bytes, origin="sharepoint-word" if res.converted else "sharepoint")
            st.success(f"'{res.name}' importado.")
        except md_graph.GraphError as exc:
            _handle_graph_error(exc)
        except PdfValidationError as exc:
            st.error(str(exc))


def _secao_word(ws: Workspace, cfg):
    ss = st.session_state
    pending = ss["md_pending_word"]
    if not pending:
        return
    st.markdown("### Word aguardando conversão")
    for w in pending:
        c1, c2 = st.columns([5, 1])
        c1.markdown(f"📝 **{w['name']}** ({len(w['data']) / 1024:.0f} KB)")
        c2.button("Remover", key=f"md_rm_word_{w['pid']}", on_click=_cb_remove_word, args=(w["pid"],))

    if cfg is None:
        st.warning("A conversão Word→PDF exige a integração Microsoft configurada (veja acima).")
        return
    connected = _token() is not None
    if not connected:
        st.warning("Conecte-se à Microsoft (seção 1) para converter arquivos Word.")
    consent = st.checkbox(
        "Autorizo enviar TEMPORARIAMENTE estes arquivos Word para a raiz do MEU OneDrive "
        f"(nome aleatório `{md_graph.TEMP_PREFIX}…`), convertê-los em PDF pela Microsoft e excluí-los em "
        "seguida. A exclusão pode deixar o arquivo na Lixeira do OneDrive.",
        key="md_consent",
        disabled=not connected,
    )
    if st.button(
        "Converter Word para PDF",
        key="md_convert_word",
        type="primary",
        disabled=not (connected and consent),
    ):
        client = _client(ws)
        if client is None:
            st.error("Conecte-se à Microsoft primeiro.")
            return
        for w in list(pending):
            try:
                with st.spinner(f"Convertendo '{w['name']}' com a Microsoft..."):
                    res = md_graph.convert_local_word(client, w["name"], w["data"], consent=bool(consent))
                if not res.cleanup_ok:
                    ss["md_cleanup_warnings"].append(res.cleanup_error)
                ws.add_pdf(res.name, res.pdf_bytes, origin="word-local")
                _cb_remove_word(w["pid"])
                st.success(f"'{w['name']}' convertido.")
            except md_graph.GraphError as exc:
                _handle_graph_error(exc)
                if isinstance(exc, md_graph.AuthExpiredError):
                    break
            except PdfValidationError as exc:
                st.error(str(exc))


def _secao_avisos():
    warnings = st.session_state.get("md_cleanup_warnings") or []
    if not warnings:
        return
    for w in warnings:
        st.warning(w)
    st.button("Entendi, ocultar avisos de limpeza", key="md_dismiss_warnings", on_click=_cb_dismiss_warnings)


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
        if doc.origin in ("word-local", "sharepoint-word"):
            c2.download_button(
                "Baixar PDF convertido",
                data=doc.data,
                file_name=sanitize_output_name(doc.name),
                mime="application/pdf",
                key=f"md_dl_doc_{doc.doc_id}",
            )
        c3.button("Remover documento", key=f"md_rmdoc_{doc.doc_id}", on_click=_cb_remove_doc, args=(doc.doc_id,))


def _secao_paginas(ws: Workspace):
    st.markdown("### 3. Organizar páginas")
    if not ws.pages:
        st.caption("Adicione PDFs, links ou converta arquivos Word para organizar as páginas aqui.")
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

    st.markdown("### 4. Gerar documento")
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
        help="Não desconecta a conta Microsoft.",
    )


def exibir_menu_montar_documento(coluna):
    with coluna:
        st.markdown(
            """
        # Montar documento

        Junte PDFs locais, arquivos do SharePoint/OneDrive e documentos Word convertidos pela
        Microsoft; depois reordene, gire ou remova páginas e baixe um único PDF.
        """
        )
        ss, ws = _state()
        cfg, cfg_error = _load_config()
        _secao_microsoft(cfg, cfg_error)
        _secao_entrada(ws, cfg)
        _secao_word(ws, cfg)
        _secao_avisos()
        _secao_documentos(ws)
        _secao_paginas(ws)
        _secao_saida(ws)
