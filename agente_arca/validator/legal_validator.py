"""Formal checks an invoice must pass before it is loaded into SiRADIG."""

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from ..models.f572 import DependentModel
from ..models.invoice import InvoiceData, ReceiptType, SiRADIGCategory
from ..models.validation import ValidationErrorDetail, ValidationResult

VALID_CUIT_PREFIXES = {"20", "23", "24", "25", "26", "27", "30", "33", "34"}
CUIT_WEIGHTS = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
EDUCATION_MAX_AGE = 24


def validate_cuit(cuit: str) -> bool:
    """Checks length, prefix and the modulo 11 verifier digit."""
    digits = re.sub(r"\D", "", cuit or "")
    if len(digits) != 11 or digits[:2] not in VALID_CUIT_PREFIXES:
        return False
    remainder = sum(int(d) * w for d, w in zip(digits[:10], CUIT_WEIGHTS, strict=True)) % 11
    verifier = 0 if remainder == 0 else 11 - remainder
    return verifier != 10 and verifier == int(digits[10])


def calculate_age_at_date(birth_date_str: str, target_date: datetime) -> int | None:
    try:
        birth = datetime.strptime(birth_date_str, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return target_date.year - birth.year - ((target_date.month, target_date.day) < (birth.month, birth.day))


class _Report:
    def __init__(self) -> None:
        self.details: list[ValidationErrorDetail] = []

    def error(self, field: str, code: str, message: str) -> None:
        self.details.append(ValidationErrorDetail(field=field, message=message, severity="ERROR", error_code=code))

    def warning(self, field: str, code: str, message: str) -> None:
        self.details.append(ValidationErrorDetail(field=field, message=message, severity="WARNING", error_code=code))

    def messages(self, severity: str) -> list[str]:
        return [d.message for d in self.details if d.severity == severity]


def _check_beneficiary(
    inv: InvoiceData,
    dependents: Sequence[DependentModel],
    taxpayer_cuit: str,
    issue_dt: datetime | None,
    report: _Report,
) -> None:
    is_education = inv.suggested_category is SiRADIGCategory.GASTOS_EDUCACION
    beneficiary = inv.beneficiary_cuil
    if not beneficiary:
        if is_education:
            report.warning(
                "beneficiary_cuil",
                "EDUCATION_BENEFICIARY_MISSING",
                "Education expenses are deductible only for dependents; set beneficiary_cuil.",
            )
        return
    if not validate_cuit(beneficiary):
        report.error("beneficiary_cuil", "INVALID_BENEFICIARY_CUIT", f"Invalid beneficiary CUIL: '{beneficiary}'.")
        return
    if beneficiary == taxpayer_cuit:
        if is_education:
            report.error(
                "beneficiary_cuil",
                "EDUCATION_NOT_FOR_TAXPAYER",
                "Education expenses are deductible only for dependents, not for the taxpayer.",
            )
        return

    by_cuit = {d.cuit: d for d in dependents if d.cuit}
    dependent = by_cuit.get(beneficiary)
    if by_cuit and dependent is None:
        report.error(
            "beneficiary_cuil",
            "BENEFICIARY_NOT_REGISTERED",
            f"Beneficiary {beneficiary} is not registered as a dependent of the taxpayer.",
        )
    if is_education and dependent and issue_dt:
        age = calculate_age_at_date(dependent.birth_date, issue_dt)
        if age is not None and age > EDUCATION_MAX_AGE:
            report.error(
                "beneficiary_cuil",
                "EDUCATION_AGE_EXCEEDED",
                f"Education expense not deductible: beneficiary is {age} (maximum age is {EDUCATION_MAX_AGE}).",
            )


def validate_invoice_detailed(
    invoice_data: InvoiceData | dict[str, Any],
    dependents_list: Sequence[DependentModel | dict[str, Any]],
    fiscal_year: int,
    taxpayer_cuit: str = "",
) -> ValidationResult:
    inv = InvoiceData(**invoice_data) if isinstance(invoice_data, dict) else invoice_data
    dependents = [DependentModel(**d) if isinstance(d, dict) else d for d in dependents_list]
    taxpayer_cuit = re.sub(r"\D", "", taxpayer_cuit or "")
    report = _Report()

    if not inv.vendor_cuit:
        report.error("vendor_cuit", "MISSING_CUIT", "Missing vendor CUIT.")
    elif not validate_cuit(inv.vendor_cuit):
        report.error("vendor_cuit", "INVALID_CUIT_MOD11", f"Invalid vendor CUIT: '{inv.vendor_cuit}'.")

    if inv.receipt_type is ReceiptType.UNKNOWN:
        report.error("receipt_type", "INVALID_RECEIPT_TYPE", "Unknown receipt type.")
    if inv.point_of_sale is None or not 1 <= inv.point_of_sale <= 99999:
        report.error("point_of_sale", "INVALID_POS", f"Invalid point of sale: {inv.point_of_sale}.")
    if inv.receipt_number is None or not 1 <= inv.receipt_number <= 99999999:
        report.error("receipt_number", "INVALID_RECEIPT_NUM", f"Invalid receipt number: {inv.receipt_number}.")

    if inv.total_amount <= 0:
        report.error("total_amount", "INVALID_AMOUNT", "Total amount must be greater than 0.")
    if inv.reimbursed_amount > inv.total_amount:
        report.error(
            "reimbursed_amount",
            "EXCESS_REIMBURSEMENT",
            f"Reimbursed amount ({inv.reimbursed_amount}) exceeds the total ({inv.total_amount}).",
        )

    issue_dt = None
    if not inv.issue_date:
        report.error("issue_date", "MISSING_DATE", "Missing issue date.")
    else:
        try:
            issue_dt = datetime.strptime(inv.issue_date, "%Y-%m-%d")
        except ValueError:
            report.error("issue_date", "INVALID_DATE_FORMAT", f"Invalid issue date '{inv.issue_date}' (YYYY-MM-DD).")
        else:
            if issue_dt.year != fiscal_year:
                report.error(
                    "issue_date",
                    "YEAR_MISMATCH",
                    f"Issue date {inv.issue_date} does not match fiscal year ({fiscal_year}).",
                )

    if not inv.cae:
        report.warning("cae", "MISSING_CAE", "No CAE/CAEA recorded.")
    elif not re.fullmatch(r"\d{14}", inv.cae):
        report.warning("cae", "UNEXPECTED_CAE_FORMAT", f"CAE '{inv.cae}' is not a 14-digit code.")

    if inv.suggested_category is SiRADIGCategory.UNKNOWN:
        report.error("suggested_category", "UNKNOWN_CATEGORY", "Category is UNKNOWN; set suggested_category.")

    _check_beneficiary(inv, dependents, taxpayer_cuit, issue_dt, report)

    errors = report.messages("ERROR")
    return ValidationResult(
        is_valid=not errors,
        invoice_id=inv.invoice_id,
        errors=errors,
        warnings=report.messages("WARNING"),
        details=report.details,
    )
