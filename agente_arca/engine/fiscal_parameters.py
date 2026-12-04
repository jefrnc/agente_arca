"""Annual amounts published by ARCA that the deduction caps depend on.

Sources: "Deducciones personales art. 30 - liquidación anual" (ganancia no imponible)
and the "Deducciones generales" page (insurance premium cap). Add one entry per fiscal year.
"""

from ..models.deduction import FiscalYearCaps

FISCAL_YEAR_CAPS: dict[int, FiscalYearCaps] = {
    2024: FiscalYearCaps(fiscal_year=2024, mni_anual=3503688.17, seguros_anual=195845.39),
    2025: FiscalYearCaps(fiscal_year=2025, mni_anual=4507505.52, seguros_anual=573817.13),
    2026: FiscalYearCaps(fiscal_year=2026, mni_anual=6019671.36, seguros_anual=753472.14),
}


def get_fiscal_caps(fiscal_year: int) -> FiscalYearCaps:
    try:
        return FISCAL_YEAR_CAPS[fiscal_year]
    except KeyError:
        known = ", ".join(str(y) for y in sorted(FISCAL_YEAR_CAPS))
        raise ValueError(f"No fiscal parameters loaded for {fiscal_year} (available: {known})") from None
