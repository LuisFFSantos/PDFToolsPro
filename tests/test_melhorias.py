"""Itens 2-5: dependência fixada, limites reais no campo, menu e ícones."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import streamlit_option_menu
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
EMOJI = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]")


# ── item 2: PyMuPDF fixado e sem `import fitz` obsoleto ──────────────────────

def test_pymupdf_version_is_pinned():
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    line = next(l for l in reqs if l.lower().startswith("pymupdf"))
    assert re.fullmatch(r"pymupdf==[\d.]+", line.strip().lower()), line


def test_no_deprecated_fitz_import():
    files = list(ROOT.glob("*.py")) + list((ROOT / "montar_documento").glob("*.py"))
    offenders = [f.name for f in files if re.search(r"^\s*import fitz\b", f.read_text(encoding="utf-8"), re.M)]
    assert offenders == []


# ── item 3: limite real nos campos de Montar documento ───────────────────────

def test_montar_limits_follow_engine_and_converter():
    from montar_documento.converter import MAX_WORD_BYTES
    from montar_documento.engine import Limits
    from montar_documento import ui
    import ui_localizacao as loc

    pdf_mb = Limits().max_file_bytes // (1024 * 1024)
    word_mb = MAX_WORD_BYTES // (1024 * 1024)
    assert loc.LIMITES_POR_CAMPO[ui.LABEL_ENTRADA] == f"Limite: PDF até {pdf_mb} MB e Word até {word_mb} MB"
    assert loc.LIMITES_POR_CAMPO[ui.LABEL_ANEXOS] == f"Limite de {pdf_mb} MB por arquivo"
    at = AppTest.from_file(str(ROOT / "tests" / "apps" / "montar_app.py"), default_timeout=30).run()
    assert [u.label for u in at.get("file_uploader")] == [ui.LABEL_ENTRADA]


@pytest.mark.skipif(not shutil.which("node"), reason="Node necessário")
def test_limit_text_replaced_only_in_mapped_uploaders():
    import ui_localizacao as loc

    script = loc.UPLOAD_TRANSLATION_SCRIPT.split("<script>", 1)[1].split("</script>", 1)[0]
    label = next(iter(loc.LIMITES_POR_CAMPO))
    harness = """
const assert = require('node:assert/strict');
const mk = (label, texts) => ({label, nodes: texts.map(data => ({data})),
  closest: () => ({getAttribute: () => label})});
const mapped = mk(%s, ['Limit 200MB per file', ' • PDF, DOC, DOCX']);
const other = mk('Selecione o arquivo PDF...', ['Limit 200MB per file', ' • PDF']);
const roots = [mapped, other];
global.window = {parent: {}};
window.parent.document = {body: {}, querySelectorAll: () => roots,
  createTreeWalker: (root) => {let i = 0; return {nextNode: () => root.nodes[i++] || null};}};
global.NodeFilter = {SHOW_TEXT: 4};
global.MutationObserver = class {observe() {}};
""" % json.dumps(label)
    check = """
assert.deepEqual(mapped.nodes.map(n => n.data), [%s, ' • PDF, DOC, DOCX']);
assert.deepEqual(other.nodes.map(n => n.data), ['Limite de 200 MB por arquivo', ' • PDF']);
""" % json.dumps(loc.LIMITES_POR_CAMPO[label])
    r = subprocess.run(["node", "-e", harness + script + check], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ── item 4: Montar documento primeiro e tela inicial ─────────────────────────

def test_montar_documento_is_first_and_default(monkeypatch):
    seen = {}

    def fake(menu_title=None, options=(), **kw):
        seen.update(options=list(options), icons=list(kw.get("icons") or []), default=kw.get("default_index"))
        return list(options)[kw.get("default_index", 0)]

    monkeypatch.setattr(streamlit_option_menu, "option_menu", fake)
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    assert not at.exception
    assert seen["options"][0] == "Montar documento" and seen["default"] == 0
    assert seen["icons"][0] == "collection-fill" and len(seen["icons"]) == len(seen["options"]) == 11
    assert any("Montar documento" in str(m.value) for m in at.markdown)


# ── item 5: sem emojis na interface ──────────────────────────────────────────

def test_interface_has_no_emojis():
    files = [ROOT / "app.py", ROOT / "montar_documento" / "ui.py"] + list(ROOT.glob("menu_*.py"))
    found = [f"{f.name}:{i}" for f in files
             for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if EMOJI.search(line)]
    assert found == []
