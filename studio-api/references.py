import re
from datetime import date
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import ZipFile

from docx import Document
from docx.table import Table
from openpyxl import load_workbook
from pypdf import PdfReader

MAX_FILES = 4
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TEXT = 16000
TEXT_EXTENSIONS = {".csv", ".json", ".markdown", ".md", ".tsv", ".txt"}
EXTENSIONS = sorted(TEXT_EXTENSIONS | {".pdf", ".docx", ".xlsx"})


class ReferenceError(ValueError):
    pass


def _validate_office_archive(data):
    with ZipFile(data) as archive:
        members = archive.infolist()
        if len(members) > 2048 or sum(member.file_size for member in members) > 32 * 1024 * 1024:
            raise ReferenceError("The expanded Office document is too large.")
    data.seek(0)


def _text_blocks(data, suffix):
    if suffix in TEXT_EXTENSIONS:
        raw = data.read()
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = raw.decode(encoding)
        if "\x00" in text:
            raise ReferenceError("The plain text file contains binary data.")
        yield text
    elif suffix == ".pdf":
        pdf = PdfReader(data)
        if pdf.is_encrypted:
            raise ReferenceError("Remove the PDF password before uploading it.")
        for index, page in enumerate(pdf.pages, 1):
            if index > 60:
                break
            text = (page.extract_text() or "").strip()
            if text:
                yield f"Page {index}\n{text}"
    elif suffix == ".docx":
        _validate_office_archive(data)
        for item in Document(data).iter_inner_content():
            if isinstance(item, Table):
                for row in item.rows:
                    yield " | ".join(cell.text for cell in row.cells)
            else:
                yield item.text
    else:
        _validate_office_archive(data)
        workbook = load_workbook(data, read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in workbook.worksheets[:30]:
                started = False
                for row in sheet.iter_rows(max_row=1000, max_col=80, values_only=True):
                    values = [str(value) if value is not None else "" for value in row]
                    if any(values):
                        if not started:
                            yield f"Worksheet: {sheet.title}"
                            started = True
                        yield " | ".join(values).rstrip(" |")
        finally:
            workbook.close()


def extract_reference(filename, content):
    name = PurePosixPath(filename.replace("\\", "/")).name
    name = " ".join(name.split())
    suffix = PurePosixPath(name).suffix.lower()
    if not name or len(name) > 200 or suffix not in EXTENSIONS:
        raise ReferenceError("Choose a PDF, DOCX, XLSX, Markdown, TXT, CSV, TSV, or JSON file.")
    blocks = _text_blocks(BytesIO(content), suffix)
    text = ""
    try:
        for block in blocks:
            if block.strip():
                text += ("\n\n" + block.strip())[: MAX_TEXT + 2 - len(text)]
            if len(text) >= MAX_TEXT + 2:
                break
    except ReferenceError:
        raise
    except (MemoryError, RecursionError) as exc:
        raise ReferenceError("The document is too complex to extract safely.") from exc
    except Exception as exc:
        raise ReferenceError("This file could not be read. Check its format and encoding.") from exc
    finally:
        blocks.close()
    if not re.search(r"\w", text):
        raise ReferenceError("No readable text was found. Scanned PDFs need OCR before upload.")
    return {"title": name, "url": "", "kind": "upload", "retrieved_date": date.today().isoformat(), "excerpt": text.strip()}
