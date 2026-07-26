import io
import os
from typing import BinaryIO

from pypdf import PdfReader
from docx import Document
from openpyxl import load_workbook


SUPPORTED_EXTENSIONS = {
    '.pdf', '.docx', '.txt', '.md', '.xlsx', '.xls', '.csv'
}

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB


def validate_file(file: BinaryIO, filename: str) -> None:
    ext = os.path.splitext(filename)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {ext}. Supported: {', '.join(SUPPORTED_EXTENSIONS)}")
    
    file.seek(0, os.SEEK_END)
    size = file.tell()
    file.seek(0)
    if size > MAX_FILE_SIZE:
        raise ValueError(f"File too large: {size / (1024*1024):.1f}MB. Max: {MAX_FILE_SIZE / (1024*1024)}MB")


def extract_text_from_pdf(file: BinaryIO) -> str:
    reader = PdfReader(file)
    text_parts = []
    for page in reader.pages:
        text = page.extract_text()
        if text:
            text_parts.append(text)
    return "\n\n".join(text_parts)


def extract_text_from_docx(file: BinaryIO) -> str:
    doc = Document(file)
    text_parts = []
    for para in doc.paragraphs:
        if para.text.strip():
            text_parts.append(para.text)
    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join(cell.text for cell in row.cells)
            if row_text.strip():
                text_parts.append(row_text)
    return "\n\n".join(text_parts)


def extract_text_from_xlsx(file: BinaryIO) -> str:
    wb = load_workbook(file, read_only=True, data_only=True)
    text_parts = []
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        text_parts.append(f"--- Sheet: {sheet_name} ---")
        for row in ws.iter_rows(values_only=True):
            row_text = " | ".join(str(cell) if cell is not None else "" for cell in row)
            if row_text.strip():
                text_parts.append(row_text)
    return "\n\n".join(text_parts)


def extract_text_from_csv(file: BinaryIO) -> str:
    import csv
    content = file.read().decode('utf-8', errors='ignore')
    file.seek(0)
    reader = csv.reader(io.StringIO(content))
    text_parts = []
    for row in reader:
        row_text = " | ".join(str(cell) for cell in row)
        if row_text.strip():
            text_parts.append(row_text)
    return "\n".join(text_parts)


def extract_text_from_txt(file: BinaryIO) -> str:
    content = file.read()
    if isinstance(content, bytes):
        return content.decode('utf-8', errors='ignore')
    return str(content)


EXTRACTORS = {
    '.pdf': extract_text_from_pdf,
    '.docx': extract_text_from_docx,
    '.xlsx': extract_text_from_xlsx,
    '.xls': extract_text_from_xlsx,
    '.csv': extract_text_from_csv,
    '.txt': extract_text_from_txt,
    '.md': extract_text_from_txt,
}


def extract_text_from_file(file: BinaryIO, filename: str = "") -> str:
    ext = os.path.splitext(filename)[1].lower() if filename else ""
    
    validate_file(file, filename)
    
    if ext not in EXTRACTORS:
        raise ValueError(f"No extractor for file type: {ext}")
    
    return EXTRACTORS[ext](file)