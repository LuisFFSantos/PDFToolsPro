"""Motor PDF puro da tela 'Montar documento'.

Sem Streamlit e sem rede. Cada página da montagem tem um ID único (uuid),
independente do nome do arquivo, permitindo arquivos com nomes duplicados.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from io import BytesIO

import pypdf
from pypdf.errors import PdfReadError

from utilizadades import pegar_dados_pdf

MB = 1024 * 1024


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int = 50 * MB
    max_pages_per_doc: int = 500
    max_total_pages: int = 1000
    max_total_bytes: int = 150 * MB
    max_documents: int = 40


class PdfValidationError(ValueError):
    """PDF inválido, protegido, vazio ou fora dos limites."""


class LimitError(PdfValidationError):
    """Limite de tamanho/páginas/documentos excedido."""


def _fmt_mb(n: int) -> str:
    return f"{n / MB:.1f} MB"


def inspect_pdf(data: bytes, name: str, limits: Limits) -> int:
    """Valida o PDF e devolve o número de páginas."""
    if len(data) > limits.max_file_bytes:
        raise LimitError(f"'{name}' tem {_fmt_mb(len(data))}; o limite por arquivo é {_fmt_mb(limits.max_file_bytes)}.")
    if b"%PDF-" not in data[:1024]:
        raise PdfValidationError(f"'{name}' não é um PDF válido.")
    try:
        reader = pypdf.PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise PdfValidationError(
                f"'{name}' está protegido por senha/criptografia. Use **Remover senha** antes de montar."
            )
        count = len(reader.pages)
        if count:
            reader.pages[0].mediabox  # força parse mínimo da primeira página
    except PdfValidationError:
        raise
    except (PdfReadError, Exception) as exc:  # pypdf levanta vários tipos em arquivos corrompidos
        raise PdfValidationError(f"'{name}' está corrompido ou não pôde ser lido ({type(exc).__name__}).") from None
    if count == 0:
        raise PdfValidationError(f"'{name}' não tem nenhuma página.")
    if count > limits.max_pages_per_doc:
        raise LimitError(f"'{name}' tem {count} páginas; o limite por documento é {limits.max_pages_per_doc}.")
    return count


@dataclass
class SourceDocument:
    doc_id: str
    name: str
    data: bytes = field(repr=False)
    page_count: int
    origin: str = "local"


@dataclass
class PageItem:
    uid: str
    doc_id: str
    page_index: int
    rotation: int = 0  # rotação extra (0/90/180/270), somada à rotação original


class Workspace:
    """Documentos de origem + lista ordenada de páginas da montagem."""

    def __init__(self, limits: Limits | None = None):
        self.limits = limits or Limits()
        self.documents: dict[str, SourceDocument] = {}
        self.pages: list[PageItem] = []
        self.version = 0

    # ── estado ──
    def _bump(self) -> None:
        self.version += 1

    @property
    def total_bytes(self) -> int:
        return sum(len(d.data) for d in self.documents.values())

    def _find(self, uid: str) -> int:
        for i, p in enumerate(self.pages):
            if p.uid == uid:
                return i
        raise KeyError(uid)

    def _drop_orphans(self) -> None:
        used = {p.doc_id for p in self.pages}
        for doc_id in [d for d in self.documents if d not in used]:
            del self.documents[doc_id]

    # ── mutações ──
    def add_pdf(self, name: str, data: bytes, origin: str = "local") -> SourceDocument:
        lim = self.limits
        if len(self.documents) >= lim.max_documents:
            raise LimitError(f"Limite de {lim.max_documents} documentos por sessão atingido.")
        count = inspect_pdf(data, name, lim)
        if len(self.pages) + count > lim.max_total_pages:
            raise LimitError(
                f"'{name}' ({count} pág.) ultrapassaria o limite de {lim.max_total_pages} páginas na sessão."
            )
        if self.total_bytes + len(data) > lim.max_total_bytes:
            raise LimitError(
                f"'{name}' ultrapassaria o limite de {_fmt_mb(lim.max_total_bytes)} de PDFs na sessão."
            )
        doc = SourceDocument(uuid.uuid4().hex, name, bytes(data), count, origin)
        self.documents[doc.doc_id] = doc
        self.pages.extend(PageItem(uuid.uuid4().hex, doc.doc_id, i) for i in range(count))
        self._bump()
        return doc

    def remove_document(self, doc_id: str) -> None:
        if doc_id not in self.documents:
            raise KeyError(doc_id)
        self.pages = [p for p in self.pages if p.doc_id != doc_id]
        del self.documents[doc_id]
        self._bump()

    def remove_page(self, uid: str) -> None:
        del self.pages[self._find(uid)]
        self._drop_orphans()
        self._bump()

    def rotate_page(self, uid: str, delta: int) -> None:
        if delta % 90 != 0:
            raise ValueError("Rotação deve ser múltiplo de 90°.")
        page = self.pages[self._find(uid)]
        page.rotation = (page.rotation + delta) % 360
        self._bump()

    def move_page(self, uid: str, offset: int) -> None:
        i = self._find(uid)
        j = max(0, min(len(self.pages) - 1, i + offset))
        if i != j:
            self.pages.insert(j, self.pages.pop(i))
            self._bump()

    def set_order(self, uids: list[str]) -> None:
        current = {p.uid: p for p in self.pages}
        if len(uids) != len(current) or set(uids) != set(current):
            raise ValueError("A nova ordem deve conter exatamente as páginas atuais, sem repetição.")
        self.pages = [current[u] for u in uids]
        self._bump()

    def set_document_order(self, doc_ids: list[str]) -> None:
        """Group documents in the requested order, retaining each current page order."""
        if len(doc_ids) != len(self.documents) or set(doc_ids) != set(self.documents):
            raise ValueError("A nova ordem deve conter exatamente os documentos atuais, sem repetição.")
        grouped = {doc_id: [] for doc_id in doc_ids}
        for page in self.pages:
            grouped[page.doc_id].append(page)
        self.pages = [page for doc_id in doc_ids for page in grouped[doc_id]]
        self.documents = {doc_id: self.documents[doc_id] for doc_id in doc_ids}
        self._bump()

    def clear(self) -> None:
        self.documents.clear()
        self.pages = []
        self._bump()

    # ── leitura ──
    def page_label(self, page: PageItem) -> str:
        doc = self.documents[page.doc_id]
        pos = self._find(page.uid) + 1
        return f"{pos}. {doc.name} · pág. {page.page_index + 1} · #{page.uid[:6]}"

    def build_pdf(self, *, grayscale: bool = False) -> bytes:
        if not self.pages:
            raise ValueError("Nenhuma página para montar.")
        readers = {
            doc_id: pypdf.PdfReader(BytesIO(doc.data), strict=False) for doc_id, doc in self.documents.items()
        }
        writer = pypdf.PdfWriter()
        for item in self.pages:
            added = writer.add_page(readers[item.doc_id].pages[item.page_index])
            if item.rotation:
                added.rotate(item.rotation)
        data = pegar_dados_pdf(writer)
        if not grayscale:
            return data
        import pymupdf as fitz

        with fitz.open(stream=data, filetype="pdf") as pdf:
            # Bake annotation/widget appearances before recoloring, including stamps.
            pdf.bake()
            pdf.recolor(components=1)
            return pdf.tobytes(garbage=4, deflate=True)


def render_thumbnail(data: bytes, page_index: int, rotation: int = 0, zoom: float = 0.25) -> bytes | None:
    """Renderiza miniatura PNG (sem cache global). Devolve None se falhar."""
    try:
        import pymupdf as fitz

        with fitz.open(stream=data, filetype="pdf") as doc:
            page = doc[page_index]
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom).prerotate(rotation % 360), alpha=False)
            return pix.tobytes("png")
    except Exception:
        return None


_INVALID_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f\s]+')


def sanitize_output_name(raw: str, default: str = "documento_montado") -> str:
    name = (raw or "").strip()
    if name.lower().endswith(".pdf"):
        name = name[:-4]
    name = _INVALID_CHARS.sub("_", name)
    name = name.strip("._")
    name = re.sub(r"_+", "_", name)
    name = name[:120] or default
    return f"{name}.pdf"
