# PDFToolsPro - LTA

Ferramentas PDF em Streamlit (extrair, dividir, organizar, combinar, comprimir, proteger,
remover senha, imagens ↔ PDF, marca d'água) e a tela **Montar documento**.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
streamlit run app.py
python -m pytest -q
```

## Montar documento

Uma única tela para:

1. Enviar vários **PDF / DOC / DOCX** locais.
2. Converter **Word → PDF** no próprio servidor do app com **LibreOffice headless**
   (sem login, sem Microsoft, sem envio a serviços externos).
3. Organizar todas as páginas: girar, remover, mover ↑/↓ ou arrastar; remover documentos.
4. Gerar e baixar um PDF final (também serve para "só converter Word").

### Arquitetura

| Módulo | Responsabilidade | Streamlit? | Rede? |
|---|---|---|---|
| `montar_documento/engine.py` | validação de PDF, limites, `Workspace` (IDs únicos por página), montagem com pypdf, miniaturas PyMuPDF | não | não |
| `montar_documento/converter.py` | Word → PDF com `soffice --headless` (diretório e perfil temporários por conversão, uma conversão por vez, timeout que mata o processo) | não | não |
| `montar_documento/ui.py` | tela; único lugar com `st.session_state` (chaves `md_*`) | sim | não |

`app.py` só ganhou a opção "Montar documento" (import lazy). Os módulos `menu_*.py` e
`utilizadades.py` não foram alterados.

### Dependências de sistema (`packages.txt`)

O Streamlit Community Cloud instala automaticamente os pacotes apt listados em `packages.txt`:

- `libreoffice-writer-nogui` — conversor (≈200 MB; o primeiro arranque do app fica mais lento).
- `fonts-crosextra-carlito`, `fonts-crosextra-caladea` — métricas iguais a Calibri/Cambria.
- `fonts-liberation2` — métricas iguais a Arial/Times New Roman/Courier New.
- `fonts-dejavu-core` — fallback geral.

Localmente: `sudo apt install $(cat packages.txt)` (Linux) ou instale o LibreOffice (Windows/macOS).
Sem LibreOffice, a tela continua funcionando com PDFs e avisa que a conversão está indisponível.

### Limites

| Limite | Valor |
|---|---|
| PDF por arquivo | 50 MB, 500 páginas |
| Sessão | 1000 páginas, 150 MB de PDFs, 40 documentos |
| Word para conversão | 20 MB; timeout de 180 s por arquivo |

PDFs protegidos por senha/criptografia, corrompidos ou sem páginas são recusados. Use
**Remover senha** antes.

### Fidelidade da conversão Word

O LibreOffice converte bem documentos comuns (texto, títulos, tabelas, imagens, cabeçalho e
rodapé). Podem ocorrer diferenças em relação ao "Salvar como PDF" do Word em caixas de texto,
SmartArt, sumários/campos, controles de conteúdo, equações e fontes não instaladas no servidor.
Valide com documentos reais.

### Testes

```bash
python -m pytest -q
```

- `tests/test_engine.py`: pypdf real (ordem, rotação, exclusão, duplicatas, protegidos, inválidos, limites).
- `tests/test_converter.py`: validações e erros com `soffice` falso; conversão **real** com
  LibreOffice (pulada se não estiver instalado; o CI instala `packages.txt`).
- `tests/test_ui_smoke.py`, `tests/test_ui_flows.py`: Streamlit AppTest (menus antigos, nova tela,
  ações, conversão Word com conversor mockado).
