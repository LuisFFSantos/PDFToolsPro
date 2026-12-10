"""Smoke tests Streamlit (AppTest): app completo, menus legados e nova tela.

AppTest não executa componentes JS (option_menu, sort_items) nem uploads;
por isso o menu é substituído por um stub e o estado é pré-carregado.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import streamlit_option_menu
from streamlit.testing.v1 import AppTest

from conftest import make_pdf, rotations_of, widths_of
from montar_documento.engine import Workspace

TESTS = Path(__file__).parent
APP = str(TESTS.parent / "app.py")
MONTAR = str(TESTS / "apps" / "montar_app.py")

LEGACY_OPTIONS = [
    "Extrair página",
    "Dividir PDF",
    "Organizar PDF",
    "Combinar PDFs",
    "Comprimir PDF",
    "Proteger com senha",
    "Remover senha",
    "Imagens para PDF",
    "PDF para Imagens",
    "Adicionar marca d'água",
]


def _stub_menu(monkeypatch, choice, captured=None):
    def fake(menu_title=None, options=(), **kwargs):
        if captured is not None:
            captured["options"] = list(options)
            captured["icons"] = list(kwargs.get("icons") or [])
        return choice

    monkeypatch.setattr(streamlit_option_menu, "option_menu", fake)


def _texts(at):
    parts = []
    for kind in ("markdown", "info", "warning", "error", "success", "caption", "title"):
        parts += [e.value for e in getattr(at, kind)]
    return "\n".join(str(p) for p in parts)


# ── app.py ───────────────────────────────────────────────────────────────────

def test_app_lists_montar_first_then_legacy_options_in_order(monkeypatch):
    captured = {}
    _stub_menu(monkeypatch, "Extrair página", captured)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert captured["options"] == ["Montar documento"] + LEGACY_OPTIONS
    assert len(captured["icons"]) == len(captured["options"])


@pytest.mark.parametrize("choice", LEGACY_OPTIONS)
def test_legacy_menus_render_without_exception(monkeypatch, choice):
    _stub_menu(monkeypatch, choice)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert len(at.get("file_uploader")) >= 1


def test_app_new_option_renders_without_config(monkeypatch):
    _stub_menu(monkeypatch, "Montar documento")
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    text = _texts(at)
    assert "Montar documento" in text
    assert "client_id" not in text and "Microsoft" not in text  # sem login/configuração
    assert len(at.get("file_uploader")) == 1


# ── Tela isolada ─────────────────────────────────────────────────────────────

def _app(ws=None, state=None):
    at = AppTest.from_file(MONTAR, default_timeout=30)
    if ws is not None:
        at.session_state["md_workspace"] = ws
    for k, v in (state or {}).items():
        at.session_state[k] = v
    return at.run()


def _button(at, key):
    matches = [b for b in at.button if b.key == key]
    assert matches, f"botão {key} não encontrado: {[b.key for b in at.button]}"
    return matches[0]


def test_screen_needs_no_login_and_accepts_pdf_and_word():
    at = _app()
    assert not at.exception
    assert not [b for b in at.button if b.key in ("md_login", "md_logout", "md_poll")]
    up = at.get("file_uploader")[0]
    types = set(up.proto.type)
    assert {".pdf", ".doc", ".docx"} <= types
    assert up.proto.multiple_files is True


def test_sharepoint_note_explains_onedrive_shortcut_and_no_link_field():
    at = _app()
    assert not at.exception
    text = _texts(at)
    assert "Adicionar atalho ao OneDrive" in text
    assert "Selecionar arquivos" in text
    assert not [t for t in at.text_input if "link" in t.label.lower()]
    assert not [b for b in at.button if b.key == "md_link_add"]


def test_screen_has_no_password_or_token_inputs():
    at = _app()
    assert not at.exception
    for ti in at.text_input:
        assert ti.proto.type != ti.proto.PASSWORD
        assert "senha" not in ti.label.lower() and "token" not in ti.label.lower()


def _ws():
    ws = Workspace()
    ws.add_pdf("igual.pdf", make_pdf([100, 101]))
    ws.add_pdf("igual.pdf", make_pdf([300]))
    return ws


def test_rotate_remove_and_drag_act_on_unique_ids(monkeypatch):
    ws = _ws()
    a0, a1, b0 = [p.uid for p in ws.pages]
    at = _app(ws)
    assert not at.exception
    _button(at, f"md_rot_r_{b0}").click().run()
    _button(at, f"md_del_{a0}").click().run()
    import streamlit_sortables
    moved = False

    def drag(items, **kwargs):
        nonlocal moved
        if kwargs['key'].startswith('md_sort_') and not moved:
            moved = True
            return list(reversed(items))
        return items

    monkeypatch.setattr(streamlit_sortables, 'sort_items', drag)
    at.run()
    assert not at.exception
    ws2 = at.session_state["md_workspace"]
    assert [p.uid for p in ws2.pages] == [b0, a1]
    assert widths_of(ws2.build_pdf()) == [300, 101]
    assert rotations_of(ws2.build_pdf()) == [90, 0]


def test_build_output_persists_and_is_invalidated_on_change():
    ws = _ws()
    at = _app(ws)
    at.text_input(key="md_output_name").set_value("Meu Documento")
    _button(at, "md_build").click().run()
    assert not at.exception
    out = at.session_state["md_output"]
    assert out["name"] == "Meu_Documento.pdf"
    assert widths_of(out["data"]) == [100, 101, 300]
    assert len(at.get("download_button")) == 1
    at.run()  # rerun sem ação: saída continua disponível
    assert len(at.get("download_button")) == 1
    _button(at, f"md_rot_l_{ws.pages[0].uid}").click().run()
    assert "md_output" not in at.session_state or at.session_state["md_output"] is None
    assert len(at.get("download_button")) == 0


def test_clear_session_empties_workspace_and_output():
    at = _app(_ws())
    _button(at, "md_build").click().run()
    _button(at, "md_clear").click().run()
    assert not at.exception
    assert at.session_state["md_workspace"].pages == []
    assert at.session_state["md_output"] is None


def test_new_screen_does_not_reuse_legacy_cached_thumbnails():
    src = (TESTS.parent / "montar_documento" / "ui.py").read_text(encoding="utf-8")
    assert "menu_organizar" not in src
    assert "cache_data" not in src


def test_microsoft_integration_was_removed():
    pkg = TESTS.parent / "montar_documento"
    assert not (pkg / "auth.py").exists() and not (pkg / "graph.py").exists()
    src = (pkg / "ui.py").read_text(encoding="utf-8")
    assert "graph" not in src.lower() and "md_auth" not in src
