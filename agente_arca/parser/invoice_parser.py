"""Invoice extraction from PDF or image files, with OCR fallback for scanned documents."""

import functools
import json
import os
import re
import shutil
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..categories import detect_category
from ..models.f572 import DependentModel
from ..models.invoice import InvoiceData, InvoiceParseResult, ReceiptType, SiRADIGCategory
from ..utils.logger import logger

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None  # type: ignore[assignment,misc]

try:
    import pytesseract
    from PIL import Image

    OCR_AVAILABLE = True
except ImportError:
    pytesseract = None
    Image = None  # type: ignore[assignment]
    OCR_AVAILABLE = False

try:
    import pymupdf

    PDF_RASTERIZER = "pymupdf"
except ImportError:
    pymupdf = None  # type: ignore[assignment]
    try:
        from pdf2image import convert_from_path

        PDF_RASTERIZER = "pdf2image"
    except ImportError:
        convert_from_path = None
        PDF_RASTERIZER = None  # type: ignore[assignment]

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
OCR_LANGUAGES = ("spa", "eng")
WINDOWS_TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


@functools.cache
def ocr_languages() -> str:
    """Locates the Tesseract binary and returns the usable languages ("" when OCR cannot run).

    The binary is taken from TESSERACT_CMD, the PATH or the default Windows install folder.
    """
    if not OCR_AVAILABLE:
        return ""
    command = os.getenv("TESSERACT_CMD") or shutil.which("tesseract")
    if not command and os.path.exists(WINDOWS_TESSERACT):
        command = WINDOWS_TESSERACT
    if not command:
        logger.info("Tesseract is not installed; scanned invoices cannot be read.")
        return ""
    pytesseract.pytesseract.tesseract_cmd = command
    try:
        installed = set(pytesseract.get_languages(config=""))
    except Exception as e:
        logger.warning(f"Tesseract could not be run: {e}")
        return ""
    languages = [lang for lang in OCR_LANGUAGES if lang in installed]
    if "spa" not in languages:
        logger.warning("Tesseract Spanish data (spa) is missing; OCR quality will be lower.")
    return "+".join(languages)


def extract_text_from_pdf(pdf_path: str) -> str:
    if PdfReader is None:
        logger.error("pypdf is not installed. Cannot parse PDF.")
        return ""
    try:
        reader = PdfReader(pdf_path)
        text = ""
        for page in reader.pages:
            extracted = page.extract_text()
            if extracted:
                text += extracted + "\n"
        if not text.strip():
            logger.warning(f"pypdf extracted 0 text from {pdf_path}. Document might be scanned.")
        return text
    except Exception as e:
        logger.error(f"Error reading PDF {pdf_path}: {e}")
        return ""


def _rasterize_pdf_pages(pdf_path: str) -> list["Image.Image"]:
    if pymupdf is not None:
        document = pymupdf.open(pdf_path)
        try:
            pages: list[Image.Image] = []
            for page in document.pages():
                pix = page.get_pixmap(dpi=200)
                pages.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            return pages
        finally:
            document.close()
    if PDF_RASTERIZER == "pdf2image":
        return convert_from_path(pdf_path, dpi=200)
    return []


def extract_text_via_ocr_fallback(pdf_path: str) -> str:
    """OCRs a PDF (rasterized first) or an image file. Returns "" when OCR is unavailable."""
    languages = ocr_languages()
    if not languages:
        return ""

    source = Path(pdf_path)
    try:
        if source.suffix.lower() in IMAGE_EXTENSIONS:
            images: list[Image.Image] = [Image.open(source)]
        elif source.suffix.lower() == ".pdf":
            images = _rasterize_pdf_pages(str(source))
            if not images:
                logger.info(f"OCR fallback for {pdf_path}: no PDF rasterizer (pymupdf/pdf2image) available.")
                return ""
        else:
            logger.warning(f"OCR fallback skipped: unsupported file type '{source.suffix}' for {pdf_path}.")
            return ""

        logger.info(f"Attempting OCR on {pdf_path} ({len(images)} image(s))...")
        texts = [pytesseract.image_to_string(img, lang=languages) for img in images]
        return "\n".join(t for t in texts if t.strip())
    except Exception as e:
        logger.warning(f"OCR fallback failed on {pdf_path}: {e}")
        return ""


def detect_suggested_category(text: str) -> SiRADIGCategory:
    return detect_category(text)


RECEIPT_CODES = {
    "01": ReceiptType.FACTURA_A,
    "02": ReceiptType.NOTA_DE_DEBITO_A,
    "03": ReceiptType.NOTA_DE_CREDITO_A,
    "06": ReceiptType.FACTURA_B,
    "07": ReceiptType.NOTA_DE_DEBITO_B,
    "08": ReceiptType.NOTA_DE_CREDITO_B,
    "11": ReceiptType.FACTURA_C,
    "12": ReceiptType.NOTA_DE_DEBITO_C,
    "13": ReceiptType.NOTA_DE_CREDITO_C,
    "09": ReceiptType.RECIBO_B,
    "15": ReceiptType.RECIBO_C,
    "51": ReceiptType.FACTURA_M,
}

# Notes go first: "NOTA DE CREDITO B" must not be read as a plain invoice.
RECEIPT_HEADERS = (
    (r"NOTA\s+DE\s+CR[EÉ]DITO\s+{}", "NOTA_DE_CREDITO_{}", "ABC"),
    (r"NOTA\s+DE\s+D[EÉ]BITO\s+{}", "NOTA_DE_DEBITO_{}", "ABC"),
    (r"FACTURA\s+{}", "FACTURA_{}", "ABCME"),
    (r"RECIBO\s+{}", "RECIBO_{}", "BC"),
)

CUIT_PATTERN = r"(\d{2}-?\d{8}-?\d)"
DATE_PATTERN = r"(\d{2})[/.-](\d{2})[/.-](\d{4})"
AMOUNT_LABELS = (
    r"Importe\s+Total",
    r"Total\s+a\s+Pagar",
    r"Total\s+Factura",
    r"(?<![A-Za-z])Total",
)


def parse_amount(value: str) -> float:
    """Parses an amount in Argentine (1.234,56) or US (1,234.56) notation."""
    value = value.strip().rstrip(".,")
    if "," in value and "." in value:
        if value.rfind(",") > value.rfind("."):
            value = value.replace(".", "").replace(",", ".")
        else:
            value = value.replace(",", "")
    elif "," in value:
        value = value.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", value):
        value = value.replace(".", "")
    try:
        return float(value)
    except ValueError:
        return 0.0


def _iso_date(match: re.Match) -> str:
    return f"{match.group(3)}-{match.group(2)}-{match.group(1)}"


def _detect_receipt_type(text: str, filename: str | None) -> ReceiptType:
    flat = text.replace("\n", " ")
    for pattern, name, letters in RECEIPT_HEADERS:
        for letter in letters:
            if re.search(rf"\b{pattern.format(letter)}\b", flat, re.IGNORECASE):
                return ReceiptType(name.format(letter))
    match = re.search(r"(?<![A-Za-z])COD\.?\s*(\d{2})\b", flat)
    if not match and filename:
        match = re.match(r"^fa_\d{11}(\d{2})", filename, re.IGNORECASE)
    if match and match.group(1) in RECEIPT_CODES:
        return RECEIPT_CODES[match.group(1)]
    return ReceiptType.FACTURA_B


def parse_invoice_text(raw_text: str, filename: str | None = None) -> InvoiceData:
    """Extracts invoice fields from the text of an ARCA electronic invoice."""
    data: dict[str, Any] = {"receipt_type": _detect_receipt_type(raw_text, filename)}

    cuits = [
        m.group(1).replace("-", "")
        for m in re.finditer(rf"(?:C\.?U\.?I\.?[TL]\.?)[^\d\n]{{0,30}}{CUIT_PATTERN}", raw_text, re.IGNORECASE)
    ]
    if cuits:
        data["vendor_cuit"] = cuits[0]
        data["customer_cuit"] = next((c for c in cuits[1:] if c != cuits[0]), "")
        if not data["customer_cuit"]:
            dashed = (m.group(0).replace("-", "") for m in re.finditer(r"\b\d{2}-\d{8}-\d\b", raw_text))
            data["customer_cuit"] = next((c for c in dashed if c != cuits[0]), "")
    elif filename and (match := re.match(r"^fa_(\d{11})", filename, re.IGNORECASE)):
        data["vendor_cuit"] = match.group(1)

    if match := re.search(r"(?:Raz[oó]n Social|Emisor)[^:\n]*:\s*([^\n\r]+)", raw_text, re.IGNORECASE):
        data["vendor_name"] = match.group(1).strip()

    match = re.search(
        r"Punto de Venta\s*:?\s*(\d{1,5})\s+Comp\.?\s*Nro\.?\s*:?\s*(\d{1,8})", raw_text, re.IGNORECASE
    ) or re.search(r"(?<!\d)(\d{4,5})\s*-\s*(\d{8})(?!\d)", raw_text)
    if match:
        data["point_of_sale"] = int(match.group(1))
        data["receipt_number"] = int(match.group(2))

    # Some layouts print the value before its label ("05/02/2026Fecha:", "498.389,00Total:").
    match = (
        re.search(rf"Fecha\s+de\s+Emisi[oó]n\s*:?\s*{DATE_PATTERN}", raw_text, re.IGNORECASE)
        or re.search(rf"{DATE_PATTERN}\s*Fecha\s*:", raw_text, re.IGNORECASE)
        or re.search(rf"Fecha\s*:?\s*{DATE_PATTERN}", raw_text, re.IGNORECASE)
        or re.search(DATE_PATTERN, raw_text)
    )
    if match:
        data["issue_date"] = _iso_date(match)

    for label in AMOUNT_LABELS:
        if match := re.search(rf"{label}\s*:?\s*\$?\s*(\d[\d.,]*)(?![\d/])", raw_text, re.IGNORECASE):
            data["total_amount"] = parse_amount(match.group(1))
            break
    else:
        if match := re.search(r"(\d[\d.]*,\d{2})\s*Total\s*:", raw_text, re.IGNORECASE):
            data["total_amount"] = parse_amount(match.group(1))

    if (match := re.search(r"C\.?A\.?E\.?A?\.?\s*(?:N[°ºo.]*)?\s*:?\s*(\d{14})\b", raw_text, re.IGNORECASE)) or (
        match := re.search(r"(?<!\d)(\d{14})\s*C\.?A\.?E", raw_text, re.IGNORECASE)
    ):
        data["cae"] = match.group(1)

    match = re.search(
        rf"(?:Vto\.?|Vencimiento)(?:\s+del?)?\s+(?:de\s+)?CAE\s*:?\s*{DATE_PATTERN}", raw_text, re.IGNORECASE
    )
    if match:
        data["cae_due_date"] = _iso_date(match)

    category = detect_category(raw_text)
    data["suggested_category"] = category
    if match := re.search(r"(?:Concepto|Descripci[oó]n|Detalle)\s*:?\s*([^\n\r]{5,100})", raw_text, re.IGNORECASE):
        data["concept_description"] = match.group(1).strip()

    return InvoiceData(**data)


def _words(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return set(re.findall(r"[A-Z]+", plain.upper()))


def detect_beneficiary(text: str, dependents: Sequence[DependentModel]) -> str:
    """CUIL of the dependent the invoice names, by CUIL or by last name plus first given name.

    Returns "" when none or more than one matches.
    """
    digits = re.sub(r"[-.]", "", text)
    words = _words(text)
    matches = []
    for dependent in dependents:
        given = _words(dependent.first_name.split()[0]) if dependent.first_name.split() else set()
        named = bool(given) and given <= words and _words(dependent.last_name) <= words
        if dependent.cuit in digits or named:
            matches.append(dependent.cuit)
    return matches[0] if len(matches) == 1 else ""


def process_pdf_invoice(
    file_path: str,
    write_json: bool = True,
    overwrite: bool = False,
    dependents: Sequence[DependentModel] = (),
) -> InvoiceParseResult:
    """Extracts an invoice file and, when `write_json` is set, saves it next to the source as .json.

    An existing .json is kept (it may hold manual corrections) unless `overwrite` is set.
    """
    source = Path(file_path)
    if not source.exists():
        return InvoiceParseResult(success=False, file_path=file_path, errors=[f"File not found: {file_path}"])

    json_path = source.with_suffix(".json")
    if write_json and not overwrite and json_path.exists():
        with open(json_path, encoding="utf-8") as f:
            invoice = InvoiceData(**json.load(f))
        return InvoiceParseResult(
            success=True, invoice=invoice, file_path=str(source), warnings=[f"Kept existing {json_path.name}."]
        )

    raw_text = extract_text_from_pdf(str(source)) if source.suffix.lower() == ".pdf" else ""
    method = "pypdf"
    if len(raw_text.strip()) < 30:
        ocr_text = extract_text_via_ocr_fallback(str(source))
        if ocr_text.strip():
            raw_text, method = ocr_text, "ocr"

    invoice = parse_invoice_text(raw_text, filename=source.name)
    invoice.source_pdf = source.name
    if not invoice.beneficiary_cuil:
        invoice.beneficiary_cuil = detect_beneficiary(raw_text, dependents)
    invoice.extraction_method = method

    warnings = []
    if not invoice.vendor_cuit:
        warnings.append("Vendor CUIT could not be extracted.")
    if invoice.point_of_sale is None or invoice.receipt_number is None:
        warnings.append("Point of sale or receipt number could not be extracted.")
    if invoice.total_amount <= 0:
        warnings.append("Total amount could not be extracted.")
    if not invoice.issue_date:
        warnings.append("Issue date could not be extracted.")
    if invoice.suggested_category is SiRADIGCategory.UNKNOWN:
        warnings.append("Category could not be detected; set suggested_category manually.")

    if write_json:
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(invoice.model_dump(mode="json"), f, indent=2, ensure_ascii=False)
        logger.info(f"Wrote {json_path}")

    return InvoiceParseResult(
        success=bool(invoice.vendor_cuit) and invoice.total_amount > 0,
        invoice=invoice,
        raw_text=raw_text,
        warnings=warnings,
        file_path=str(source),
    )
