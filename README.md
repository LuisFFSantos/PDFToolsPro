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
3. Opcionalmente, usar o campo **PDF da assinatura ou outros anexos** após a conversão.
   O anexo entra no final, sem baixar o PDF intermediário nem trocar de aba.
4. Organizar todas as páginas: girar, remover, mover ↑/↓ ou arrastar; remover documentos.
5. Gerar e baixar um PDF final. Para apenas converter Word, usar **Baixar PDF convertido**
   no documento de origem; esse download não é alterado pelas operações da montagem.

**SharePoint:** além do seletor (pastas sincronizadas ou arquivos baixados), há o campo
**Ou cole o link do arquivo no SharePoint**. Funciona sem login com links do tipo
"Qualquer pessoa com o link", se o tenant permitir esse tipo. O servidor acrescenta `download=1`,
baixa o arquivo e o envia ao fluxo normal: PDF entra direto; Word vai para a conversão. Links
restritos à empresa pedem login e mostram uma mensagem orientando a baixar o arquivo. Não há
navegação por pastas, integração Graph nem login Microsoft.

Segurança do link (`montar_documento/sharepoint_link.py`): só aceita `https://<tenant>.sharepoint.com`
sem usuário/porta, valida cada redirecionamento (outros hosts são bloqueados; o login da Microsoft
gera a mensagem de link restrito), limita o tamanho a 50 MB durante o download, usa timeout de 30 s
e identifica PDF/Word pelo conteúdo, não pela extensão.

**Assinaturas digitais:** juntar páginas não preserva a validade de assinaturas criptográficas
presentes nos PDFs de origem. Quando aplicável, assinar digitalmente o PDF final após a montagem.

## Campos de envio em português

O Streamlit 1.45 não traduz o campo nativo de envio. `ui_localizacao.py`, chamado uma vez em
`app.py`, traduz em todas as telas "Drag and drop", "Limit … per file", "Browse files" e a
paginação "Showing page X of Y". Só altera textos de exibição; tipos aceitos, limites, nomes de
arquivos e o funcionamento do envio não mudam. Revalidar ao atualizar a versão do Streamlit.

### Arquitetura

| Módulo | Responsabilidade | Streamlit? | Rede? |
|---|---|---|---|
| `montar_documento/engine.py` | validação de PDF, limites, `Workspace` (IDs únicos por página), montagem com pypdf, miniaturas PyMuPDF | não | não |
| `montar_documento/converter.py` | Word → PDF com `soffice --headless` (diretório e perfil temporários por conversão, uma conversão por vez, timeout que mata o processo) | não | não |
| `montar_documento/ui.py` | tela; único lugar com `st.session_state` (chaves `md_*`) | sim | só via `sharepoint_link` |
| `montar_documento/sharepoint_link.py` | download por link anônimo do SharePoint (allowlist, redirects, limite, tipo) | não | sim |

`app.py` só ganhou a opção "Montar documento" (import lazy) e a chamada `traduzir_uploaders()`.
Os módulos `menu_*.py` e `utilizadades.py` não foram alterados.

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
- `tests/test_sharepoint_link.py`: validação de URL e download real via urllib contra servidor
  local que simula o SharePoint (redirect com cookie, nome no caminho final, login, 401/403/404,
  limite de tamanho, host proibido).
- `tests/test_localizacao.py`: tradução instalada nas 11 telas e o JavaScript executado no Node.
- `tests/test_ui_smoke.py`, `tests/test_ui_flows.py`: Streamlit AppTest (menus antigos, nova tela,
  ações, conversão isolada e protocolo Word → PDF → anexo de assinatura → montagem).
  O fluxo integrado também usa LibreOffice real quando disponível; a organização testa
  rotação, mudança de ordem, exclusão, ausência de duplicatas e invalidação do resultado.
  AppTest simula uploads e não executa os componentes JS; validar arquivos reais no app de teste.
