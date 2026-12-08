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
from montar_documento import auth as md_auth
from montar_documento.auth import DeviceCodeFlow, TokenInfo
from montar_documento.engine import Workspace

TESTS = Path(__file__).parent
APP = str(TESTS.parent / "app.py")
MONTAR = str(TESTS / "apps" / "montar_app.py")
CID = "11111111-2222-3333-4444-555555555555"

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


@pytest.fixture(autouse=True)
def _no_env_config(monkeypatch):
    monkeypatch.delenv("PDFTOOLS_MS_CLIENT_ID", raising=False)
    monkeypatch.delenv("PDFTOOLS_MS_TENANT", raising=False)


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

def test_app_keeps_legacy_options_in_order_and_adds_new_one(monkeypatch):
    captured = {}
    _stub_menu(monkeypatch, "Extrair página", captured)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert captured["options"][: len(LEGACY_OPTIONS)] == LEGACY_OPTIONS
    assert captured["options"][len(LEGACY_OPTIONS):] == ["Montar documento"]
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
    assert "client_id" in text  # instruções de configuração
    assert len(at.get("file_uploader")) == 1


# ── Tela isolada ─────────────────────────────────────────────────────────────

def _app(ws=None, secrets=None, state=None):
    at = AppTest.from_file(MONTAR, default_timeout=30)
    if secrets:
        for k, v in secrets.items():
            at.secrets[k] = v
    if ws is not None:
        at.session_state["md_workspace"] = ws
    for k, v in (state or {}).items():
        at.session_state[k] = v
    return at.run()


def _button(at, key):
    matches = [b for b in at.button if b.key == key]
    assert matches, f"botão {key} não encontrado: {[b.key for b in at.button]}"
    return matches[0]


def test_screen_without_config_still_allows_local_pdfs():
    at = _app()
    assert not at.exception
    assert "client_id" in _texts(at)
    assert not [b for b in at.button if b.key == "md_login"]
    up = at.get("file_uploader")[0]
    types = set(up.proto.type)
    assert {".pdf", ".doc", ".docx"} <= types
    assert up.proto.multiple_files is True


def test_screen_has_no_password_or_token_inputs():
    at = _app(secrets={"microsoft": {"client_id": CID}})
    assert not at.exception
    for ti in at.text_input:
        assert ti.proto.type != ti.proto.PASSWORD
        assert "senha" not in ti.label.lower() and "token" not in ti.label.lower()


def test_invalid_config_shows_error_without_crash():
    at = _app(secrets={"microsoft": {"client_id": "nao-e-guid"}})
    assert not at.exception
    assert any("client_id" in e.value for e in at.error)


def _ws():
    ws = Workspace()
    ws.add_pdf("igual.pdf", make_pdf([100, 101]))
    ws.add_pdf("igual.pdf", make_pdf([300]))
    return ws


def test_rotate_remove_and_move_buttons_act_on_unique_ids():
    ws = _ws()
    a0, a1, b0 = [p.uid for p in ws.pages]
    at = _app(ws)
    assert not at.exception
    _button(at, f"md_rot_r_{b0}").click().run()
    _button(at, f"md_del_{a0}").click().run()
    _button(at, f"md_up_{b0}").click().run()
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


# ── Autenticação na UI (mock de protocolo) ───────────────────────────────────

def test_login_button_starts_device_flow_and_shows_code(monkeypatch):
    def fake_start(cfg, http, now):
        assert cfg.client_id == CID
        return DeviceCodeFlow(
            device_code="DEV-SECRET",
            user_code="WXYZ-1234",
            verification_uri="https://microsoft.com/devicelogin",
            expires_at=now + 900,
            interval=5,
            next_poll_at=now + 5,
        )

    monkeypatch.setattr(md_auth, "start_device_flow", fake_start)
    at = _app(secrets={"microsoft": {"client_id": CID}})
    _button(at, "md_login").click().run()
    assert not at.exception
    text = _texts(at)
    assert "WXYZ-1234" in text
    assert "https://microsoft.com/devicelogin" in text
    assert "DEV-SECRET" not in text
    assert [b for b in at.button if b.key == "md_poll"]


def test_poll_success_stores_token_only_in_session(monkeypatch):
    flow = DeviceCodeFlow("DEV", "WXYZ-1234", "https://microsoft.com/devicelogin", 9e18, 5, 0.0)

    def fake_poll(cfg, fl, http, now):
        return md_auth.PollResult("success", fl, TokenInfo("AT-SECRET", now + 3600), "")

    monkeypatch.setattr(md_auth, "poll_device_flow", fake_poll)
    at = _app(secrets={"microsoft": {"client_id": CID}}, state={"md_auth_flow": flow})
    _button(at, "md_poll").click().run()
    assert not at.exception
    assert at.session_state["md_auth_token"].access_token == "AT-SECRET"
    assert "md_auth_flow" not in at.session_state or at.session_state["md_auth_flow"] is None
    assert "AT-SECRET" not in _texts(at)


def test_disconnect_clears_auth_state():
    import time

    at = _app(
        secrets={"microsoft": {"client_id": CID}},
        state={"md_auth_token": TokenInfo("AT-SECRET", time.time() + 3600)},
    )
    assert [b for b in at.button if b.key == "md_logout"]
    _button(at, "md_logout").click().run()
    assert not at.exception
    for k in at.session_state.filtered_state:
        assert not k.startswith("md_auth_") or at.session_state[k] is None
    assert [b for b in at.button if b.key == "md_login"]


def test_expired_token_is_treated_as_disconnected():
    at = _app(
        secrets={"microsoft": {"client_id": CID}},
        state={"md_auth_token": TokenInfo("AT-OLD", 1.0)},
    )
    assert not at.exception
    assert [b for b in at.button if b.key == "md_login"]


def test_new_screen_does_not_reuse_legacy_cached_thumbnails():
    src = (TESTS.parent / "montar_documento" / "ui.py").read_text(encoding="utf-8")
    assert "menu_organizar" not in src
    assert "cache_data" not in src
