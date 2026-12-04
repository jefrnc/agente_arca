"""Deductible amounts and annual caps for SiRADIG F.572 general deductions."""

from collections.abc import Sequence
from typing import Any

from ..categories import CapBasis, CategoryRule, get_rule
from ..models.deduction import AnnualDeductionSummary, CategorySummary, DeductionResult, FiscalYearCaps
from ..models.invoice import InvoiceData, SiRADIGCategory
from .fiscal_parameters import get_fiscal_caps


def _as_invoice(invoice: InvoiceData | dict[str, Any]) -> InvoiceData:
    return invoice if isinstance(invoice, InvoiceData) else InvoiceData(**invoice)


def _annual_cap(
    rule: CategoryRule, caps: FiscalYearCaps, annual_net_income: float | None
) -> tuple[float | None, str | None]:
    if rule.cap_basis is None:
        return None, None
    if rule.cap_basis is CapBasis.MNI:
        limit = round(rule.cap_value * caps.mni_anual, 2)
        return limit, f"{rule.cap_value:.0%} of the annual GNI (${limit:,.2f})"
    if rule.cap_basis is CapBasis.FIXED:
        return rule.cap_value, f"fixed annual cap (${rule.cap_value:,.2f})"
    if rule.cap_basis is CapBasis.INSURANCE:
        if caps.seguros_anual is None:
            return None, "insurance cap not loaded for this fiscal year"
        return caps.seguros_anual, f"annual insurance premium cap (${caps.seguros_anual:,.2f})"
    if annual_net_income is None:
        return None, f"{rule.cap_value:.0%} of annual net income, applied by the employer"
    limit = round(rule.cap_value * annual_net_income, 2)
    return limit, f"{rule.cap_value:.0%} of annual net income (${limit:,.2f})"


def compute_deduction(
    invoice_data: InvoiceData | dict[str, Any],
    siradig_code: str | SiRADIGCategory | None = None,
    fiscal_year: int = 2026,
    cumulative_category_total: float = 0.0,
    annual_net_income: float | None = None,
    custom_caps: FiscalYearCaps | None = None,
) -> DeductionResult:
    """Computes the deductible amount of one invoice.

    `cumulative_category_total` is what the category already accumulated in the year,
    so the annual cap is applied to the remainder. Credit notes yield negative amounts.
    """
    invoice = _as_invoice(invoice_data)
    rule = get_rule(siradig_code or invoice.suggested_category)
    caps = custom_caps or get_fiscal_caps(fiscal_year)

    sign = -1.0 if invoice.is_credit_note else 1.0
    net = max(0.0, invoice.total_amount - invoice.reimbursed_amount)
    subtotal = round(net * rule.rate, 2)
    cap_limit, cap_description = _annual_cap(rule, caps, annual_net_income)

    computable = subtotal
    cap_exceeded = False
    warnings: list[str] = []
    if cap_limit is not None and sign > 0:
        remaining = max(0.0, cap_limit - cumulative_category_total)
        if subtotal > remaining:
            cap_exceeded = True
            computable = round(remaining, 2)
            warnings.append(
                f"{rule.code.value}: annual cap reached ({cap_description}). "
                f"Subtotal ${subtotal:,.2f}, computable ${computable:,.2f}."
            )
    needs_employer_check = rule.cap_basis is not None and cap_limit is None
    if needs_employer_check:
        warnings.append(f"{rule.code.value}: cap not checked ({cap_description}).")

    return DeductionResult(
        invoice_id=invoice.invoice_id,
        siradig_code=rule.code.value,
        gross_amount=sign * invoice.total_amount,
        reimbursed_amount=sign * invoice.reimbursed_amount,
        net_out_of_pocket=sign * net,
        deductible_rate=rule.rate,
        subtotal_before_cap=sign * subtotal,
        applied_annual_cap=cap_limit,
        cap_limit_description=cap_description,
        computable_deduction=sign * computable,
        cap_exceeded=cap_exceeded,
        requires_employer_cap_check=needs_employer_check,
        warnings=warnings,
    )


def compute_batch_deductions(
    invoices: Sequence[InvoiceData | dict[str, Any]],
    fiscal_year: int = 2026,
    annual_net_income: float | None = None,
    custom_caps: FiscalYearCaps | None = None,
) -> AnnualDeductionSummary:
    """Computes a set of invoices, accumulating each category against its annual cap."""
    caps = custom_caps or get_fiscal_caps(fiscal_year)
    breakdown: dict[str, CategorySummary] = {}
    items: list[DeductionResult] = []
    warnings: list[str] = []

    for raw in invoices:
        invoice = _as_invoice(raw)
        code = invoice.suggested_category.value
        category = breakdown.get(code)
        result = compute_deduction(
            invoice,
            fiscal_year=fiscal_year,
            cumulative_category_total=category.computable_total if category else 0.0,
            annual_net_income=annual_net_income,
            custom_caps=caps,
        )
        if category is None:
            category = breakdown[code] = CategorySummary(cap_limit=result.applied_annual_cap)
        category.count += 1
        category.gross_total = round(category.gross_total + result.gross_amount, 2)
        category.computable_total = round(category.computable_total + result.computable_deduction, 2)
        items.append(result)
        warnings.extend(w for w in result.warnings if w not in warnings)

    return AnnualDeductionSummary(
        fiscal_year=fiscal_year,
        total_invoices_evaluated=len(items),
        total_gross_amount=round(sum(i.gross_amount for i in items), 2),
        total_reimbursed_amount=round(sum(i.reimbursed_amount for i in items), 2),
        total_net_out_of_pocket=round(sum(i.net_out_of_pocket for i in items), 2),
        total_computable_deductions=round(sum(i.computable_deduction for i in items), 2),
        category_breakdown=breakdown,
        items=items,
        warnings=warnings,
    )


def generate_siradig_payload(
    taxpayer_cuit: str,
    fiscal_year: int,
    invoices: Sequence[InvoiceData | dict[str, Any]],
    annual_net_income: float | None = None,
) -> dict[str, Any]:
    """Builds the draft payload: each invoice with its category and computable deduction."""
    parsed = [_as_invoice(i) for i in invoices]
    summary = compute_batch_deductions(parsed, fiscal_year, annual_net_income)
    deductions = [
        {
            "siradig_code": result.siradig_code,
            "vendor_cuit": invoice.vendor_cuit,
            "receipt_type": invoice.receipt_type.value,
            "point_of_sale": invoice.point_of_sale,
            "receipt_number": invoice.receipt_number,
            "issue_date": invoice.issue_date,
            "total_amount": invoice.total_amount,
            "reimbursed_amount": invoice.reimbursed_amount,
            "cae": invoice.cae,
            "beneficiary_cuil": invoice.beneficiary_cuil,
            "computable_deduction": result.computable_deduction,
        }
        for invoice, result in zip(parsed, summary.items, strict=True)
    ]
    return {
        "taxpayer_cuit": "".join(ch for ch in taxpayer_cuit if ch.isdigit()),
        "fiscal_year": fiscal_year,
        "presentation_type": "DRAFT",
        "total_items": len(deductions),
        "total_computable_deductions": summary.total_computable_deductions,
        "deductions": deductions,
        "warnings": summary.warnings,
    }
