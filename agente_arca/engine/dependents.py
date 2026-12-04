"""Eligibility of a family dependent (cargas de familia, art. 30 inc. b)."""

from datetime import datetime

from ..models.dependent import DependentCheck, DependentRequest
from ..models.f572 import DependentModel
from ..validator.legal_validator import calculate_age_at_date, validate_cuit
from .fiscal_parameters import get_fiscal_caps

ADULT_AGE = 18


def check_dependent(
    request: DependentRequest, fiscal_year: int, registered: list[DependentModel] | None = None
) -> DependentCheck:
    """Checks the conditions SiRADIG states for a dependent and estimates the yearly deduction."""
    caps = get_fiscal_caps(fiscal_year)
    relationship = request.relationship
    errors: list[str] = []
    warnings: list[str] = []

    if request.document_type.value in ("CUIT", "CUIL") and not validate_cuit(request.document_number):
        errors.append(f"Invalid {request.document_type.value}: '{request.document_number}'.")
    if any(d.cuit == request.document_number for d in registered or []):
        errors.append("This person is already registered as a dependent.")
    if not request.resident:
        errors.append("The dependent must be resident in Argentina.")
    if request.annual_income > caps.mni_anual:
        errors.append(
            f"Annual income ${request.annual_income:,.2f} exceeds the ganancia no imponible "
            f"of {fiscal_year} (${caps.mni_anual:,.2f})."
        )
    elif request.annual_income > 0.9 * caps.mni_anual:
        warnings.append("Annual income is within 10% of the limit; confirm the figure before filing.")

    if relationship.is_partner and not request.union_date:
        errors.append("Marriage or union date is required for a spouse or partner.")
    if relationship.is_partner and any(
        "nyuge" in d.relationship or "convivencial" in d.relationship for d in registered or []
    ):
        errors.append("A spouse or partner is already registered.")
    if relationship.is_minor:
        if request.birth_date:
            age = calculate_age_at_date(request.birth_date, datetime(fiscal_year, request.month_from, 1))
            if age is not None and age >= ADULT_AGE:
                errors.append(f"The child is already {age} at the start of the period.")
    if request.percentage == 50 and relationship.is_partner:
        errors.append("A spouse or partner is deducted at 100%.")
    if request.percentage == 50 and not relationship.is_partner and not validate_cuit(request.other_parent_cuit):
        errors.append("At 50% the CUIT of the other parent is required.")

    months = request.month_to - request.month_from + 1
    annual = caps.conyuge_anual if relationship.is_partner else caps.hijo_anual
    if relationship.value.endswith("INCAPACITADO"):
        annual = caps.hijo_incapacitado_anual
    estimate = round(annual * months / 12 * request.percentage / 100, 2) if annual else None
    if annual is None:
        warnings.append(f"Family deduction amounts are not loaded for {fiscal_year}.")
    return DependentCheck(
        eligible=not errors,
        months=months,
        annual_deduction=annual,
        estimated_deduction=estimate if not errors else 0.0,
        errors=errors,
        warnings=warnings,
    )
