"""Rótulos dos campos de envio e textos de limite reais de Montar documento.

Módulo leve, usado pela tela e pela tradução global dos uploaders (`ui_localizacao`).
"""
from montar_documento.converter import MAX_WORD_BYTES
from montar_documento.engine import MB, Limits

LABEL_ENTRADA = "PDF, DOC ou DOCX (vários arquivos)"
LABEL_ANEXOS = "PDF da assinatura ou outros anexos"

_PDF_MB = Limits().max_file_bytes // MB
_WORD_MB = MAX_WORD_BYTES // MB

# O Streamlit mostra o limite global do servidor (200 MB); aqui vale o limite real da tela.
LIMITES_POR_CAMPO = {
    LABEL_ENTRADA: f"Limite: PDF até {_PDF_MB} MB e Word até {_WORD_MB} MB",
    LABEL_ANEXOS: f"Limite de {_PDF_MB} MB por arquivo",
}
