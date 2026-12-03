import re
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

import pymupdf
from docx import Document as WordDocument
from docx.table import Table

from app.core.config import get_settings


class IngestionError(Exception):
    """Safe user-facing processing failure."""


@dataclass
class Section:
    text: str
    page: int | None = None
    section: str | None = None
    heading: str | None = None
    table_header: str | None = None


def extract(path: Path, file_type: str) -> tuple[list[Section], str | None]:
    settings = get_settings()
    sections: list[Section] = []
    total = 0
    warning = None

    def append(text: str, page: int | None = None, section: str | None = None, heading: str | None = None, table_header: str | None = None):
        nonlocal total
        text = text.replace("\x00", "").strip()
        total += len(text)
        if total > settings.document_max_characters:
            raise IngestionError("Extracted text exceeds the configured document text limit.")
        if text:
            sections.append(Section(text, page, section, heading, table_header))

    try:
        if file_type == "pdf":
            with path.open("rb") as file:
                if b"%PDF-" not in file.read(1024):
                    raise IngestionError("The file is not a valid PDF.")
            with pymupdf.open(path) as pdf:
                if pdf.needs_pass:
                    raise IngestionError("Password-protected PDFs are not supported. Upload an unlocked copy.")
                if len(pdf) > settings.document_max_pages:
                    raise IngestionError("PDF exceeds the configured page limit.")
                image_pages = []
                for index, page in enumerate(pdf):
                    text = page.get_text("text", sort=True)
                    if not text.strip() and page.get_images():
                        image_pages.append(index + 1)
                    append(text, page=index + 1)
                if not sections:
                    raise IngestionError("This PDF has no extractable text and may be scanned. Run OCR and upload a searchable PDF; OCR is not included.")
                if image_pages:
                    warning = "Pages with images but no text were skipped and may need OCR: " + ", ".join(map(str, image_pages[:30]))
                    if len(image_pages) > 30:
                        warning += " (and additional pages)"
        elif file_type == "docx":
            with ZipFile(path) as archive:
                entries = archive.infolist()
                if len(entries) > 10000 or sum(item.file_size for item in entries) > settings.docx_max_uncompressed_bytes:
                    raise IngestionError("DOCX exceeds the allowed uncompressed size or entry count.")
                names = set(archive.namelist())
                if "word/document.xml" not in names or "[Content_Types].xml" not in names:
                    raise IngestionError("The file is not a valid DOCX document.")
                if any(name.endswith("vbaProject.bin") for name in names):
                    raise IngestionError("Macro-enabled Word documents are not supported.")
            document = WordDocument(path)
            heading = None
            for index, block in enumerate(document.iter_inner_content(), 1):
                if isinstance(block, Table):
                    rows = list(block.rows)
                    header = " | ".join(cell.text for cell in rows[0].cells) if rows else ""
                    for row_number, row in enumerate(rows, 1):
                        text = " | ".join(cell.text for cell in row.cells)
                        append(text, section=f"Block {index}, table row {row_number}", heading=heading,
                               table_header=header if row_number > 1 else None)
                else:
                    if block.style and block.style.name.startswith("Heading"):
                        heading = block.text.strip() or heading
                    append(block.text, section=f"Paragraph {index}", heading=heading)
        else:
            text = path.read_text(encoding="utf-8-sig")
            if "\x00" in text or any(ord(c) < 32 and c not in "\n\r\t\f" for c in text):
                raise IngestionError("TXT must contain UTF-8 text, not binary data.")
            append(text, section="Text")
    except IngestionError:
        raise
    except OSError:
        raise  # Storage failures are retryable infrastructure errors.
    except Exception as exc:
        raise IngestionError("The file is malformed or unreadable. TXT files must use UTF-8 encoding.") from exc
    if not sections:
        raise IngestionError("No readable text was found in this document.")
    return sections, warning


def chunk_sections(sections: list[Section], size: int, overlap: int) -> list[dict]:
    """Boundary-aware chunks with a conservative UTF-8 byte token upper bound.

    Byte-level BPE cannot require more tokens than bytes. This is deliberately
    conservative across supported provider tokenizers; embeddings retain their
    own model tokenization limits. Offsets describe the original body only.
    """
    settings = get_settings()
    chunks = []
    for section in sections:
        start = 0
        text = section.text
        while start < len(text):
            prefix = (section.heading + "\n") if section.heading and section.heading != text else ""
            if len(prefix.encode("utf-8")) > settings.chunk_token_limit // 3:
                prefix = ""  # Full heading remains a separate source paragraph.
            if section.table_header:
                prefix += section.table_header + "\n"
            if len(prefix.encode("utf-8")) > settings.chunk_token_limit // 2:
                raise IngestionError("A table header exceeds the chunk token limit. Increase CHUNK_TOKEN_LIMIT and retry.")
            end = min(start + size, len(text))
            while end > start + 1 and len((prefix + text[start:end]).encode("utf-8")) > settings.chunk_token_limit:
                end -= 1
            if end < len(text):
                boundaries = list(re.finditer(r"\n\s*\n|(?<=[.!?])\s+|\n", text[start:end]))
                if boundaries and boundaries[-1].end() >= (end-start) // 2:
                    end = start + boundaries[-1].end()
                else:
                    space = text.rfind(" ", start, end)
                    if space > start + (end-start)//2:
                        end = space + 1
            body = text[start:end].strip()
            if body:
                chunks.append(dict(text=prefix + body, page=section.page, section=section.section,
                    char_start=start, char_end=end, chunk_index=len(chunks),
                    ingestion_config_version=settings.ingestion_config_version))
                if len(chunks) > settings.document_max_chunks:
                    raise IngestionError("Document exceeds the configured chunk limit.")
            if end == len(text):
                break
            # Never start overlap midway through a word; ensure forward progress.
            next_start = max(start + 1, end - min(overlap, (end-start)//3))
            while next_start < end and not text[next_start-1].isspace():
                next_start += 1
            start = next_start
    return chunks
