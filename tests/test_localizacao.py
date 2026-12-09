"""Cobertura global da tradução, sem alterar os uploaders nativos."""
import importlib
from pathlib import Path
import shutil
import subprocess

import pytest
from streamlit.testing.v1 import AppTest
import streamlit_option_menu

ROOT = Path(__file__).resolve().parents[1]
OPTIONS = ["Extrair página", "Dividir PDF", "Organizar PDF", "Combinar PDFs",
           "Comprimir PDF", "Proteger com senha", "Remover senha", "Imagens para PDF",
           "PDF para Imagens", "Adicionar marca d'água", "Montar documento"]


@pytest.mark.parametrize("choice", OPTIONS)
def test_localizacao_instalada_em_todas_as_telas(monkeypatch, choice):
    calls = []
    import streamlit.components.v1 as components
    monkeypatch.setattr(components, "html", lambda body, **kw: calls.append((body, kw)))
    monkeypatch.setattr(streamlit_option_menu, "option_menu", lambda **kw: choice)
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    assert not at.exception
    assert len(at.get("file_uploader")) >= 1
    assert any("pdfToolsUploadPtBr" in body for body, _ in calls)
    assert all(kw.get("height") == 0 for _, kw in calls)


def test_traducao_preserva_limites_tipos_e_nomes():
    assert (ROOT / "ui_localizacao.py").is_file(), "Localização global ainda ausente"
    module = importlib.import_module("ui_localizacao")
    if not shutil.which("node"):
        pytest.skip("Node necessário para testar o JavaScript real")
    script = module.UPLOAD_TRANSLATION_SCRIPT.split("<script>", 1)[1].split("</script>", 1)[0]
    # O ambiente mínimo permite testar o mesmo script distribuído pelo app.
    harness = '''
const assert = require('node:assert/strict');
const texts = ['Drag and drop files here', 'Drag and drop file here',
 'Limit 200MB per file • PDF', 'Limit 50MB per file • PDF, DOC, DOCX',
 'Browse files', 'Browse files.pdf', 'Drag and drop file', 'Drag and drop files', ' here',
 'Drag and drop file', 's', ' here', 'Arraste e solte o arquivo', 's',
 'Showing page 1 of 2', 'Showing page 10 of 12'];
const nodes = texts.map(data => ({data}));
const root = {};
global.window = {parent: {}};
window.parent.document = {body: root, querySelectorAll: () => [root],
 createTreeWalker: () => {let i = 0; return {nextNode: () => nodes[i++] || null};}};
global.NodeFilter = {SHOW_TEXT: 4};
global.MutationObserver = class {observe() {}};
'''
    assertions = '''
assert.deepEqual(nodes.map(n => n.data), ['Arraste e solte os arquivos aqui',
 'Arraste e solte o arquivo aqui', 'Limite de 200 MB por arquivo • PDF',
 'Limite de 50 MB por arquivo • PDF, DOC, DOCX', 'Selecionar arquivos', 'Browse files.pdf',
 'Arraste e solte o arquivo', 'Arraste e solte os arquivos', ' aqui',
 'Arraste e solte os arquivo', 's', ' aqui', 'Arraste e solte os arquivo', 's',
 'Página 1 de 2', 'Página 10 de 12']);
'''
    result = subprocess.run(["node", "-e", harness + script + assertions], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
