"""Reading PDF documents and extracting the facts that need no AI."""
import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from pypdf import PdfReader


@dataclass
class Document:
    text: str
    fingerprint: str          # equal for the same document, whatever the file is called
    printed_total: Decimal | None
    hour: int | None          # hour printed on the receipt, if any


def parse_document(text: str) -> Document:
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    text = "\n".join(lines)
    number = re.search(r"\bNo\.\s*(\S+)", text)
    # Vendor + document number survives a re-scan or re-export; the full text is the fallback.
    identity = f"{lines[0]}|{number.group(1)}" if lines and number else text
    total = re.search(r"^TOTAL\s+(-?\d+(?:\.\d+)?)\s+EUR\b", text, re.MULTILINE)
    time = re.search(r"\bTime:\s*(\d{1,2}):\d{2}", text)
    return Document(
        text=text,
        fingerprint=hashlib.sha256(identity.lower().encode()).hexdigest(),
        printed_total=Decimal(total.group(1)) if total else None,
        hour=int(time.group(1)) if time else None,
    )


def read_document(path: Path) -> Document:
    text = "\n".join(page.extract_text() for page in PdfReader(path).pages)
    if not text.strip():
        raise ValueError("the PDF contains no readable text")
    return parse_document(text)
