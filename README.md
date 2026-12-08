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
2. Importar **links de arquivo** do SharePoint/OneDrive (PDF é baixado; Word é convertido).
3. Converter **Word → PDF** pela Microsoft (Microsoft Graph `?format=pdf`).
4. Organizar todas as páginas: girar, remover, mover ↑/↓ ou arrastar; remover documentos.
5. Gerar e baixar um PDF final (também serve para "só converter Word").

Sem configuração Microsoft, a tela continua funcionando com PDFs locais e mostra instruções.

### Arquitetura

| Módulo | Responsabilidade | Streamlit? | Rede? |
|---|---|---|---|
| `montar_documento/engine.py` | validação de PDF, limites, `Workspace` (IDs únicos por página), montagem com pypdf, miniaturas PyMuPDF | não | não |
| `montar_documento/auth.py` | device code flow (RFC 8628) em `login.microsoftonline.com` | não | sim (injetável) |
| `montar_documento/graph.py` | cliente Graph mínimo: `/shares`, download, conversão, upload/exclusão temporários | não | sim (injetável) |
| `montar_documento/ui.py` | tela; único lugar com `st.session_state` (chaves `md_*`) | sim | via módulos acima |

`app.py` só ganhou a opção "Montar documento" (import lazy). Os módulos `menu_*.py` e
`utilizadades.py` não foram alterados (`pegar_dados_pdf` é reutilizado).

### Limites (em `engine.Limits` / `graph.py`)

| Limite | Valor |
|---|---|
| PDF por arquivo (local ou baixado) | 50 MB, 500 páginas |
| Sessão | 1000 páginas, 150 MB de PDFs, 40 documentos |
| Word para conversão (Graph) | **2 MB** — limite documentado em [driveitem-get-content-format](https://learn.microsoft.com/en-us/graph/api/driveitem-get-content-format?view=graph-rest-1.0) |
| Redirects de download | 3 saltos; timeouts 10 s conexão / 60 s leitura |

PDFs protegidos por senha/criptografia (inclusive só com senha de proprietário), corrompidos
ou sem páginas são recusados. Use **Remover senha** antes.

### Fidelidade da conversão Word

A conversão é feita pelo serviço da Microsoft (mesmo mecanismo do OneDrive/SharePoint), o que
costuma dar boa fidelidade, mas **não é garantido que seja idêntica ao "Salvar como PDF" do Word
desktop** (fontes não incorporadas, macros, campos e objetos podem diferir). Valide com seus
documentos reais.

### Configuração no Microsoft Entra ID

1. Entra admin center → *App registrations* → *New registration*.
   - *Supported account types*: **Accounts in any organizational directory and personal Microsoft accounts**.
   - Redirect URI: não é necessário para device code.
2. *Authentication* → *Advanced settings* → **Allow public client flows = Yes**.
3. *API permissions* → Microsoft Graph → **Delegated** → `Files.ReadWrite` (sem client secret,
   sem certificado). Em tenants que exigem, um admin precisa consentir.
4. Copie o *Application (client) ID* para `.streamlit/secrets.toml`
   (modelo em `.streamlit/secrets.toml.example`; o arquivo real é ignorado pelo git):

```toml
[microsoft]
client_id = "00000000-0000-0000-0000-000000000000"
tenant = "common"   # ou organizations | consumers | GUID | contoso.onmicrosoft.com
```

Alternativa: variáveis `PDFTOOLS_MS_CLIENT_ID` e `PDFTOOLS_MS_TENANT`. Use um app registrado
pela sua organização — não reutilize client_id de terceiros.

### Por que `Files.ReadWrite`

- `GET /shares/{u!…}/driveItem` (resolver link de SharePoint/OneDrive) tem `Files.ReadWrite`
  como permissão delegada de menor privilégio; mesmo links públicos exigem login.
- Word **local** precisa ser enviado ao OneDrive do próprio usuário para a Microsoft converter.

### Fluxos e garantias

- **Login**: código de dispositivo na página oficial da Microsoft; o app nunca pede senha nem
  token. O polling ocorre **um por clique** em "Já autorizei", respeitando `interval`,
  `slow_down` (+5 s) e expiração. O token de acesso fica **só em `st.session_state`** (sem
  refresh token, sem cache global, disco ou logs). "Desconectar" apaga todo o estado `md_auth_*`
  (não encerra a sessão do navegador na Microsoft).
- **Link SharePoint/OneDrive**: aceita apenas `https` em `*.sharepoint.com`, `1drv.ms`,
  `onedrive.live.com`; o link nunca é acessado diretamente — é codificado (`u!` + base64url sem
  padding) e resolvido no Graph. Só links de **arquivo** (pastas são recusadas; não há navegador
  de pastas nesta entrega). PDF: download sem alterar o original. Word: conversão direto do
  original (`/drives/{d}/items/{i}/content?format=pdf`), sem upload nem exclusão.
- **Word local**: exige checkbox de consentimento. Envia para a raiz do OneDrive do usuário como
  `PDFToolsPro-tmp-<uuid>.docx` (`conflictBehavior=fail`), converte e, em `finally`, exclui
  **apenas o item criado**. A exclusão do OneDrive pode mover o arquivo para a **Lixeira**.
  Falha na exclusão gera aviso persistente com o nome do arquivo para remoção manual.
- **HTTP**: Bearer só para `https://graph.microsoft.com/v1.0`; redirects seguidos sem
  `Authorization` e apenas para hosts HTTPS Microsoft (`*.sharepoint.com`, `*.1drv.com`,
  `*.svc.ms`, `*.livefilestore.com`, `onedrive.live.com`); downloads em streaming com limite.
  Mensagens de erro não incluem token nem corpo bruto.
- **Organização**: cada página tem um UUID (arquivos com nomes iguais não colidem); qualquer
  mudança invalida o PDF gerado; o PDF gerado persiste entre reruns; "Limpar sessão" remove
  arquivos/resultado (mantém o login). Miniaturas são renderizadas sem `st.cache_data`.

### Testes

```bash
python -m pytest -q
```

- `tests/test_engine.py`: pypdf real (ordem, rotação, exclusão, duplicatas, protegidos, inválidos, limites).
- `tests/test_auth.py`, `tests/test_graph.py`: protocolo com HTTP **falso**.
- `tests/test_ui_smoke.py`, `tests/test_ui_flows.py`: Streamlit AppTest (menus antigos, nova tela sem config, ações, login/logout, fluxos com Graph mockado).

**Os mocks não provam integração com a Microsoft.** Antes de publicar, faça o gate manual
em um deploy separado (não em produção), com um app Entra de teste:

1. Login com conta **pessoal** e com conta **organizacional**; "Desconectar" volta ao estado inicial.
2. Link de PDF do SharePoint e do OneDrive → páginas aparecem; original intacto.
3. Link de DOCX ≤ 2 MB → PDF convertido; comparar visualmente com o Word (fidelidade).
4. DOCX local ≤ 2 MB com consentimento → PDF; confirmar que `PDFToolsPro-tmp-*` sumiu do OneDrive (ver Lixeira).
5. DOCX > 2 MB, link de pasta, link de outro domínio, PDF com senha → mensagens claras.
6. Menus antigos continuam funcionando.
