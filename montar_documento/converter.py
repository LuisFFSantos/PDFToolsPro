"""Conversão Word → PDF local com LibreOffice headless (sem rede, sem login).

No Streamlit Community Cloud o LibreOffice é instalado via `packages.txt`.
Cada conversão usa um diretório temporário exclusivo, apagado ao final; o perfil do
LibreOffice é reaproveitado (só configurações). O documento nunca sai do servidor do app.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path

from montar_documento.word_layout import prepare_docx_section_spacing

WORD_EXTS = (".doc", ".docx")
MAX_WORD_BYTES = 20 * 1024 * 1024
DEFAULT_TIMEOUT = 180

# Uma conversão por vez: o LibreOffice usa bastante memória e o plano gratuito é limitado.
_LOCK = threading.Lock()


class ConversionError(RuntimeError):
    """Falha ao converter (arquivo inválido, timeout ou LibreOffice ausente)."""


class ConverterUnavailable(ConversionError):
    """LibreOffice não está instalado no servidor."""


def find_soffice() -> str | None:
    for name in ("soffice", "libreoffice"):
        path = shutil.which(name)
        if path:
            return path
    for path in ("/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice",
                 "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if os.path.exists(path):
            return path
    return None


def is_available() -> bool:
    return find_soffice() is not None


def pdf_name(filename: str) -> str:
    stem = Path(filename).stem or "documento"
    return f"{stem}.pdf"


def _profile_dir() -> Path:
    """Perfil LibreOffice reaproveitado entre conversões (evita ~5-8 s de inicialização por arquivo).
    Seguro porque as conversões são serializadas por _LOCK; não guarda documentos."""
    path = Path(tempfile.gettempdir()) / f"pdftools-lo-perfil-{os.getpid()}"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _looks_like_word(ext: str, data: bytes) -> bool:
    """.docx = ZIP com word/document.xml; .doc = OLE (Word 97-2003) ou RTF salvo como .doc."""
    if ext == ".docx" or data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return "word/document.xml" in z.namelist()
        except (zipfile.BadZipFile, OSError, ValueError):
            return False
    return data.startswith(_OLE_MAGIC) or data.lstrip()[:5] == b"{\\rtf"


def _run(cmd: list[str], timeout: int, filename: str) -> int:
    """Executa o LibreOffice em grupo de processos próprio; no timeout mata o grupo todo
    (o `soffice` é um script que dispara `soffice.bin`, que sobreviveria a um kill simples)."""
    proc = subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name == "posix"
    )
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_group(proc)
        raise ConversionError(f"A conversão de '{filename}' passou de {timeout} s e foi cancelada.") from exc


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def convert_word_to_pdf(
    filename: str, data: bytes, timeout: int = DEFAULT_TIMEOUT, *,
    adjust_section_spacing: bool = False,
) -> bytes:
    """Convert Word to PDF; the optional DOCX workaround never changes originals."""
    ext = Path(filename).suffix.lower()
    if ext not in WORD_EXTS:
        raise ConversionError("Apenas arquivos .doc e .docx podem ser convertidos.")
    if not data:
        raise ConversionError(f"'{filename}' está vazio.")
    if len(data) > MAX_WORD_BYTES:
        raise ConversionError(
            f"'{filename}' tem {len(data) / (1024 * 1024):.1f} MB; o limite para conversão é "
            f"{MAX_WORD_BYTES // (1024 * 1024)} MB."
        )
    if not _looks_like_word(ext, data):
        # Sem esta checagem o LibreOffice "converte" lixo como texto puro e gera um PDF sem sentido.
        raise ConversionError(f"'{filename}' não é um documento Word válido (arquivo corrompido ou de outro tipo).")
    soffice = find_soffice()
    if soffice is None:
        raise ConverterUnavailable(
            "Conversor de Word indisponível neste servidor (LibreOffice não instalado)."
        )

    with _LOCK, tempfile.TemporaryDirectory(prefix="pdftools-word-") as tmp:
        tmpdir = Path(tmp)
        src = tmpdir / f"entrada{ext}"  # nome neutro: evita problemas com acentos/espaços
        if adjust_section_spacing and ext == ".docx":
            prepared, _ = prepare_docx_section_spacing(data)
        else:
            prepared = data
        src.write_bytes(prepared)
        profile = _profile_dir().as_uri()
        cmd = [
            soffice,
            f"-env:UserInstallation={profile}",
            "--headless", "--invisible", "--norestore", "--nolockcheck", "--nodefault",
            "--convert-to", "pdf:writer_pdf_Export",
            "--outdir", str(tmpdir),
            str(src),
        ]
        returncode = _run(cmd, timeout, filename)
        out = tmpdir / "entrada.pdf"
        if returncode != 0 or not out.exists() or out.stat().st_size == 0:
            raise ConversionError(
                f"Não foi possível converter '{filename}'. Verifique se o arquivo abre no Word "
                "e não está protegido por senha."
            )
        return out.read_bytes()
