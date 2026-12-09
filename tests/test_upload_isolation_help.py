"""Regressões de identidade dos uploaders e ajuda inicial das ferramentas.

Marca d'água e Montar documento são cobertos pelo trabalho paralelo nessas telas.
AppTest não envia arquivos; o AST inclui também o uploader condicional de inserção.
"""
import ast
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
MENUS = tuple(sorted(p.stem for p in ROOT.glob("menu_*.py") if p.stem != "menu_marca_dagua"))
PDF_EDITORS = set(MENUS) - {"menu_imagens", "menu_pdf_imagens"}


def test_uploaders_have_explicit_tool_scoped_unique_keys():
    seen = {}
    counts = {}
    for menu in MENUS:
        tree = ast.parse((ROOT / f"{menu}.py").read_text())
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute)
                 and isinstance(node.func.value, ast.Name)
                 and node.func.value.id == "st" and node.func.attr == "file_uploader"]
        assert calls, f"{menu}: nenhum uploader encontrado"
        counts[menu] = len(calls)
        for call in calls:
            keys = [kw.value for kw in call.keywords if kw.arg == "key"]
            assert len(keys) == 1, f"{menu}:{call.lineno}: uploader sem key explícita"
            assert isinstance(keys[0], ast.Constant) and isinstance(keys[0].value, str)
            key = keys[0].value
            assert key.startswith(menu.removeprefix("menu_") + "_"), (menu, key)
            assert key not in seen, f"key {key!r} compartilhada por {seen.get(key)} e {menu}"
            seen[key] = menu
    assert counts["menu_organizar"] == 2, "Cobrir PDF principal e PDF a inserir"


@pytest.mark.parametrize("menu", MENUS)
def test_menu_displays_short_help_before_upload(menu):
    tool = menu.removeprefix("menu_")
    app = AppTest.from_string(
        f"import streamlit as st\nfrom {menu} import exibir_menu_{tool}\n"
        f"exibir_menu_{tool}(st.container())\n"
    ).run()
    assert not app.exception
    assert app.caption, f"{menu}: ajuda deve aparecer antes de enviar arquivos"
    help_text = app.caption[0].value
    for label in ("O que faz:", "Entrada:", "Saída:"):
        assert label in help_text, (menu, label, help_text)
    assert len(help_text) <= 650, "Ajuda deve ser curta"
    if menu in PDF_EDITORS:
        assert "invalidam assinaturas digitais" in help_text
    if menu == "menu_comprimir":
        assert "qualidade" in help_text
        assert "pesquisável" in help_text
        assert "varia" in help_text
    if menu == "menu_remover_senha":
        assert "senha atual" in help_text
