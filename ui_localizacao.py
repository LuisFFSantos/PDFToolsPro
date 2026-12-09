"""Tradução dos uploaders nativos do Streamlit 1.45 (sem opção de locale).

Altera apenas nós de texto das instruções e do botão, não os inputs, handlers,
limites ou nomes de arquivos. Um único observer acompanha navegação e reruns.
Revalidar os seletores data-testid ao atualizar o Streamlit.
"""
import streamlit.components.v1 as components

UPLOAD_TRANSLATION_SCRIPT = r"""
<script>
(() => {
    const host = window.parent;
    const doc = host.document;
    const key = 'pdfToolsUploadPtBr';
    const selector = '[data-testid="stFileUploaderDropzoneInstructions"], ' +
                     '[data-testid="stFileUploaderDropzone"] button, ' +
                     '[data-testid="stFileUploaderPagination"]';
    function translate() {
        doc.querySelectorAll(selector).forEach(root => {
            const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT);
            const nodes = [];
            let node;
            while ((node = walker.nextNode())) nodes.push(node);
            nodes.forEach((node, index) => {
                const original = node.data;
                const plural = nodes[index + 1] && nodes[index + 1].data === 's';
                let text = original;
                if (text === 'Drag and drop files here') text = 'Arraste e solte os arquivos aqui';
                else if (text === 'Drag and drop file here') text = 'Arraste e solte o arquivo aqui';
                else if (text === 'Drag and drop files') text = 'Arraste e solte os arquivos';
                // O Streamlit renderiza o plural como nó separado: "file" + "s".
                else if (text === 'Drag and drop file' || text === 'Arraste e solte o arquivo' ||
                         text === 'Arraste e solte os arquivo') {
                    text = plural ? 'Arraste e solte os arquivo' : 'Arraste e solte o arquivo';
                }
                else if (text === ' here') text = ' aqui';
                else if (text === 'Browse files') text = 'Selecionar arquivos';
                else if (/^Showing page \d+ of \d+$/.test(text)) {
                    text = text.replace(/^Showing page (\d+) of (\d+)$/, 'Página $1 de $2');
                }
                else text = text.replace(/^Limit (\d+(?:\.\d+)?)\s*(MB|GB|KB) per file\b/,
                                         'Limite de $1 $2 por arquivo');
                if (text !== original) node.data = text;
            });
        });
    }
    if (!host[key]) {
        const observer = new MutationObserver(translate);
        observer.observe(doc.body, {childList: true, subtree: true, characterData: true});
        host[key] = observer;
    }
    translate();
})();
</script>
"""


def traduzir_uploaders():
    """Instala uma tradução global, inclusive para campos exibidos após upload."""
    components.html(UPLOAD_TRANSLATION_SCRIPT, height=0, scrolling=False, tab_index=-1)
