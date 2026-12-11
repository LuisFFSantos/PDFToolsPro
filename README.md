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
4. Arrastar documentos completos (as páginas acompanham o movimento na ordem interna atual).
   Se houver páginas intercaladas, arrastar documentos volta a reuni-las por documento.
   Arrastar páginas individualmente em cards horizontais; girar/remover páginas e remover documentos.
   A tela não usa mais setas para subir/descer.
5. Gerar e baixar um PDF final. Para apenas converter Word, usar **Baixar PDF convertido**
   no documento de origem; esse download não é alterado pelas operações da montagem.
6. Opcionalmente marcar **Gerar em preto e branco**: converte todo o PDF final para tons de cinza
   (texto, vetores, imagens e Word convertido), sem rasterizar o texto. Desmarcado por padrão,
   preserva as cores. Comentários e campos são achatados somente nessa saída para incluir suas
   aparências na conversão. Originais e o download individual do Word não mudam.
   Trocar essa opção ou organizar páginas invalida o download anterior; gere novamente.

**SharePoint:** no SharePoint, abrir a pasta e clicar em **Adicionar atalho ao OneDrive**
(uma vez por pessoa). A pasta aparece no Explorador de Arquivos, dentro do OneDrive, e o botão
**Selecionar arquivos** permite escolher o documento direto nela. A tela mostra essa orientação.
Não há leitura por link, integração Graph nem login Microsoft.

**Assinaturas digitais:** juntar páginas não preserva a validade de assinaturas criptográficas
presentes nos PDFs de origem. Quando aplicável, assinar digitalmente o PDF final após a montagem.

## Campos de envio em português

O Streamlit 1.45 não traduz o campo nativo de envio. `ui_localizacao.py`, chamado uma vez em
`app.py`, traduz em todas as telas "Drag and drop", "Limit … per file", "Browse files" e a
paginação "Showing page X of Y". Só altera textos de exibição; tipos aceitos, limites, nomes de
arquivos e o funcionamento do envio não mudam. Revalidar ao atualizar a versão do Streamlit.

Nos campos de Montar documento, o texto do limite mostra o limite real da tela
(`montar_documento/textos.py`: PDF até 50 MB, Word até 20 MB), em vez dos 200 MB globais do
servidor. As demais telas continuam com 200 MB.

## Marca d'água

Aceita PDF (primeira página aplicada ao fundo, comportamento anterior) ou PNG/JPG/JPEG.
Para imagem: posição no centro ou nos quatro cantos, tamanho de 10–90% da largura visível
(com proporção preservada) e opacidade de 5–100%. PNG preserva transparência. Imagens são
aplicadas sobre o conteúdo para funcionar também em PDFs digitalizados. Imagens maiores que
25 milhões de pixels são recusadas. Alterar um PDF pode invalidar assinaturas digitais.

## Menu e manutenção

- **Montar documento** é a primeira opção e a tela inicial. As outras seguem na ordem anterior;
  Combinar PDFs e Organizar PDF continuam separadas.
- Ícones em Material Symbols (sem emojis).
- `pymupdf` fixado em versão exata em `requirements.txt` e importado como `import pymupdf as fitz`
  (o nome `fitz` está obsoleto). Atualizar a versão só depois de rodar os testes.

### Arquitetura

| Módulo | Responsabilidade | Streamlit? | Rede? |
|---|---|---|---|
| `montar_documento/engine.py` | validação de PDF, limites, `Workspace` (IDs únicos por página), montagem com pypdf, miniaturas PyMuPDF | não | não |
| `montar_documento/converter.py` | Word → PDF com `soffice --headless` (diretório e perfil temporários por conversão, uma conversão por vez, timeout que mata o processo) | não | não |
| `montar_documento/ui.py` | tela; único lugar com `st.session_state` (chaves `md_*`) | sim | não |

`app.py` ganhou a opção "Montar documento" (primeira do menu, import lazy) e a chamada
`traduzir_uploaders()`. Os uploaders têm chaves exclusivas por ferramenta, para não reutilizar
arquivos de outra tela. As telas têm ajuda de entrada/saída e cuidados; a lógica das ferramentas
antigas foi preservada, com a adição de imagens à marca d'água.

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
Valide com documentos reais. Não há garantia de paginação idêntica para qualquer Word;
para máxima fidelidade, exporte o PDF no próprio Word e envie esse PDF para montar.

**Ajustar páginas extras por espaçamento (DOCX)** é uma opção desmarcada por padrão,
mostrada quando há DOCX aguardando conversão. Use somente se a conversão normal criar
páginas extras: o ajuste reduz o espaçamento de parágrafos realmente vazios no corpo,
imediatamente antes de parágrafos vazios com quebra de seção de próxima página.
Não remove páginas, não altera textos/tabelas nem regrava o Word original. As definições
de seção e todas as outras partes do DOCX permanecem intactas. Pode mudar espaços
intencionais: confira o PDF convertido antes de anexar outros documentos. Para comparar,
desmarque a opção e envie o Word novamente. DOC segue pela conversão normal.
Documentos sem o padrão elegível, assinados em OOXML, malformados ou acima dos limites
internos de inspeção seguem sem ajuste. A conversão normal continua passando os bytes
originais ao LibreOffice quando a opção está desmarcada.

### Testes

```bash
python -m pytest -q
```

- `tests/test_engine.py`: pypdf real (ordem, rotação, exclusão, duplicatas, protegidos, inválidos, limites).
- `tests/test_converter.py`: validações e erros com `soffice` falso; conversão **real** com
  LibreOffice (pulada se não estiver instalado; o CI instala `packages.txt`).
- `tests/test_ui_smoke.py`, `tests/test_ui_flows.py`: Streamlit AppTest (menus antigos, nova tela,
  ações, conversão isolada e protocolo Word → PDF → anexo de assinatura → montagem).
  O fluxo integrado também usa LibreOffice real quando disponível; a organização testa
  rotação, mudança de ordem, exclusão, ausência de duplicatas e invalidação do resultado.
  AppTest simula uploads e não executa os componentes JS; validar arquivos reais no app de teste.
