"""Reads the F.572 "Vista Previa" PDF: taxpayer, dependents and deductions already loaded."""

import contextlib
import json
import re
from pathlib import Path
from typing import Any

from ..models.f572 import DependentModel, F572Data, F572LoadedInvoice, category_for_concept
from ..models.invoice import InvoiceData
from ..utils.env_manager import safe_update_env
from ..utils.logger import logger

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None  # type: ignore[assignment,misc]


def extract_text_from_f572_pdf(pdf_path: str) -> str:
    if PdfReader is None:
        logger.error("pypdf is not installed. Cannot read F.572 PDF.")
        return ""
    try:
        reader = PdfReader(pdf_path)
        text = ""
        for page in reader.pages:
            extracted = page.extract_text()
            if extracted:
                text += extracted + "\n"
        return text
    except Exception as e:
        logger.error(f"Error reading F.572 PDF {pdf_path}: {e}")
        return ""


MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)
MONTH = "(?:" + "|".join(MONTHS) + ")"
AMOUNT = r"-?[\d.]+,\d{2}"

DEPENDENT_LINE = re.compile(
    rf"^(?:CUIL|CUIT)\s*(\d{{11}})(.+?) (\d{{2}}/\d{{2}}/\d{{4}}) (.+?)({MONTH} - .*)$", re.IGNORECASE
)
CONCEPT_LINE = re.compile(rf"^(?!{MONTH}\b)([^\W\d].*?) \$ ({AMOUNT})$", re.IGNORECASE)
VENDOR_START = re.compile(r"^(\d{11}) - (.*)$")
SUBTOTAL = re.compile(rf"({AMOUNT})Subtotal:")
MONTH_LINE = re.compile(rf"^({MONTH}) ({AMOUNT})\$$", re.IGNORECASE)
MONTH_RANGE_LINE = re.compile(rf"^({MONTH}) - ({MONTH}) {AMOUNT}\$\d+ x\s+\$ ({AMOUNT})$", re.IGNORECASE)
FAMILY_DETAIL = re.compile(r"Familiar: (?:CUIL|CUIT)\s*(\d{11}) - (.+?) - ")
PAYMENT_CONCEPTS = ("pago a cuenta", "retenci", "percepci", "impuesto sobre los cr")


def _amount(text: str) -> float:
    return float(text.replace(".", "").replace(",", "."))


def _iso(date: str) -> str:
    day, month, year = date.split("/")
    return f"{year}-{month}-{day}"


def _parse_dependent(match: re.Match, following: list[str]) -> DependentModel:
    last_name, _, first_name = match.group(2).strip().partition(",")
    period = match.group(5).strip()
    # The end date and percentage wrap to the next lines only when the period ends in "hasta".
    tail = " ".join([period, *following[:2]]) if period.endswith("hasta") else period
    percentage = re.search(r"(\d{1,3})%", tail)
    until = re.search(r"hasta\s+(\d{2}/\d{2}/\d{4})", tail)
    return DependentModel(
        cuit=match.group(1),
        first_name=first_name.strip(),
        last_name=last_name.strip(),
        birth_date=_iso(match.group(3)),
        relationship=match.group(4).strip(),
        period=re.sub(r"\s*(?:hasta|\d{1,3}%)$", "", period),
        percentage=int(percentage.group(1)) if percentage else 100,
        valid_until=_iso(until.group(1)) if until else "",
    )


def parse_f572_pdf_text(raw_text: str) -> F572Data:
    """Parses the text of an F.572 Web PDF (sent form or draft preview).

    Section titles are not reliable anchors in the extracted text, so amounts are attached to the
    last concept heading seen and each concept is checked against its printed total.
    """
    data = F572Data()
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]

    if match := re.search(r"\b(ORIGINAL|RECTIFICATIVA)\s*CUIT:\s*(\d{11})", raw_text):
        data.presentation_type, data.taxpayer_cuit = match.group(1), match.group(2)
    elif match := re.search(r"CUI[TL]:?\s*(\d{2}-?\d{8}-?\d)", raw_text):
        data.taxpayer_cuit = match.group(1)
    if match := re.search(r"Apellido y Nombre:\s*([^\n\r]+)", raw_text):
        data.taxpayer_name = match.group(1).strip()
    if match := re.search(r"Per[ií]odo\s*(?:Fiscal)?\s*:?\s*(\d{4})", raw_text, re.IGNORECASE):
        data.fiscal_year = int(match.group(1))
    if match := re.search(r"Agente de Retenci[oó]n:\s*(\d{11}) - ([^\n\r]+)", raw_text):
        data.employer_cuit, data.employer_name = match.group(1), match.group(2).strip()
    if dates := re.findall(r"^\d{2}/\d{2}/\d{4}$", raw_text, re.MULTILINE):
        data.presentation_date = _iso(dates[-1])

    seen_dependents: set[str] = set()
    concept = ""
    vendor: tuple[str, str] | None = None
    pending_vendor: list[str] | None = None
    block: list[F572LoadedInvoice] = []

    def add(month: int, amount: float) -> None:
        if vendor is None:
            return
        item = F572LoadedInvoice(
            vendor_cuit=vendor[0],
            vendor_name=vendor[1],
            total_amount=amount,
            month=month,
            concept=concept,
            category=category_for_concept(concept),
            section="PAYMENT_ON_ACCOUNT" if concept.lower().startswith(PAYMENT_CONCEPTS) else "DEDUCTION",
        )
        block.append(item)
        data.loaded_invoices.append(item)

    for index, line in enumerate(lines):
        if pending_vendor is not None:
            pending_vendor.append(line)
            if SUBTOTAL.search(line):
                cuit, *name_parts = pending_vendor
                name = SUBTOTAL.split(" ".join(name_parts))[0]
                vendor, pending_vendor, block = (cuit, re.sub(rf"\s*{AMOUNT}$", "", name).strip()), None, []
            continue

        if match := DEPENDENT_LINE.match(line):
            if match.group(1) not in seen_dependents:
                seen_dependents.add(match.group(1))
                data.dependents.append(_parse_dependent(match, lines[index + 1 : index + 3]))
        elif match := VENDOR_START.match(line):
            pending_vendor = [match.group(1), match.group(2)]
            if SUBTOTAL.search(line):
                name = SUBTOTAL.split(match.group(2))[0]
                vendor, pending_vendor, block = (match.group(1), re.sub(rf"\s*{AMOUNT}$", "", name).strip()), None, []
        elif match := MONTH_LINE.match(line):
            add(MONTHS.index(match.group(1).lower()) + 1, _amount(match.group(2)))
        elif match := MONTH_RANGE_LINE.match(line):
            first, last = (MONTHS.index(match.group(n).lower()) + 1 for n in (1, 2))
            for month in range(first, last + 1):
                add(month, _amount(match.group(3)))
        elif match := FAMILY_DETAIL.search(line):
            for item in block:
                item.dependent_cuit, item.dependent_name = match.group(1), match.group(2).strip()
        elif (match := CONCEPT_LINE.match(line)) and "(continuaci" not in line:
            concept, vendor, block = match.group(1).strip(), None, []
            data.concept_totals[concept] = _amount(match.group(2))

    for name, printed in data.concept_totals.items():
        parsed = round(sum(i.total_amount for i in data.loaded_invoices if i.concept == name), 2)
        if abs(parsed - printed) > 0.05:
            data.warnings.append(f"{name}: parsed ${parsed:,.2f} but the form prints ${printed:,.2f}.")
    return data


def sync_f572_to_env(f572_data: F572Data | dict[str, Any], env_file_path: str = ".env") -> bool:
    """Writes taxpayer data and dependents to .env. Login credentials are never touched."""
    data = F572Data(**f572_data) if isinstance(f572_data, dict) else f572_data
    updates: dict[str, Any] = {}

    if data.taxpayer_cuit:
        updates["TAXPAYER_CUIT"] = data.taxpayer_cuit
    if data.taxpayer_name:
        updates["TAXPAYER_NAME"] = data.taxpayer_name
    if data.fiscal_year:
        updates["FISCAL_YEAR"] = data.fiscal_year

    for idx, dep in enumerate(data.dependents, start=1):
        updates[f"DEPENDENT_{idx}_CUIT"] = dep.cuit
        updates[f"DEPENDENT_{idx}_FIRST_NAME"] = dep.first_name
        updates[f"DEPENDENT_{idx}_LAST_NAME"] = dep.last_name
        updates[f"DEPENDENT_{idx}_RELATIONSHIP"] = dep.relationship
        if dep.birth_date:
            updates[f"DEPENDENT_{idx}_BIRTH_DATE"] = dep.birth_date
        updates[f"DEPENDENT_{idx}_PERCENTAGE"] = dep.percentage

    return safe_update_env(updates, env_file_path=env_file_path)


def process_vistaprevia_f572(pdf_file_path: str, sync_env: bool = True) -> F572Data:
    """Parses the PDF, saves the extraction next to it as .json and optionally syncs .env."""
    pdf_path = Path(pdf_file_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"F.572 PDF file not found at: {pdf_file_path}")

    raw_text = extract_text_from_f572_pdf(str(pdf_path))
    parsed_data = parse_f572_pdf_text(raw_text)
    parsed_data.source_pdf = pdf_path.name

    json_path = pdf_path.with_suffix(".json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(parsed_data.model_dump(), f, indent=2, ensure_ascii=False)

    if sync_env:
        sync_f572_to_env(parsed_data)

    logger.info(f"Extracted F.572 JSON saved to: {json_path}")
    return parsed_data


def is_invoice_already_in_f572(invoice: InvoiceData | dict[str, Any], f572_data: F572Data | dict[str, Any]) -> bool:
    """True when the invoice matches an entry already loaded, by receipt number or by month and amount."""
    if isinstance(invoice, InvoiceData):
        cand_cuit = invoice.vendor_cuit
        cand_pos = invoice.point_of_sale
        cand_num = invoice.receipt_number
        cand_amount = invoice.total_amount
        issue_date_str = invoice.issue_date
    else:
        cand_cuit = re.sub(r"\D", "", invoice.get("vendor_cuit", ""))
        cand_pos = invoice.get("point_of_sale")
        cand_num = invoice.get("receipt_number")
        cand_amount = float(invoice.get("total_amount") or 0.0)
        issue_date_str = invoice.get("issue_date", "")

    if isinstance(f572_data, F572Data):
        loaded_list = f572_data.loaded_invoices
    else:
        loaded_list = [F572LoadedInvoice(**x) for x in f572_data.get("loaded_invoices", [])]

    cand_month = None
    if issue_date_str:
        parts = issue_date_str.split("-")
        if len(parts) >= 2:
            with contextlib.suppress(ValueError):
                cand_month = int(parts[1])

    for item in loaded_list:
        item_cuit = item.vendor_cuit
        if cand_cuit != item_cuit:
            continue

        item_pos = item.point_of_sale
        item_num = item.receipt_number

        if cand_pos is not None and cand_num is not None and item_pos is not None and item_num is not None:
            if cand_pos == item_pos and cand_num == item_num:
                logger.info(f"Duplicate detected: Invoice {cand_cuit}-{cand_pos}-{cand_num} already in F.572")
                return True

        # Monthly aggregates carry no receipt number: compare month and amount.
        item_month = item.month
        item_amount = item.total_amount

        if (item_pos is None or item_num is None) and cand_month is not None and item_month is not None:
            if cand_month == item_month and abs(cand_amount - item_amount) < 0.01:
                logger.info(f"Duplicate detected by month {cand_month} and amount ${cand_amount} for CUIT {cand_cuit}")
                return True

    return False
