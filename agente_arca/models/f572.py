import re

from pydantic import BaseModel, Field, field_validator

from .invoice import SiRADIGCategory


def _digits(v):
    if isinstance(v, str):
        return re.sub(r"\D", "", v)
    return "" if v is None else str(v)


class DependentModel(BaseModel):
    first_name: str = ""
    last_name: str = ""
    cuit: str = Field(default="", description="CUIL, digits only")
    relationship: str = Field(default="HIJO", description="As printed in the F.572, e.g. 'Hijo/a menor de 18 años'")
    birth_date: str = Field(default="", description="YYYY-MM-DD")
    percentage: int = Field(default=100, ge=1, le=100)
    period: str = Field(default="", description="Months covered, as printed (e.g. 'Enero - Diciembre')")
    valid_until: str = Field(default="", description="Date the deduction ends, YYYY-MM-DD, when printed")

    _clean = field_validator("cuit", mode="before")(_digits)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class F572LoadedInvoice(BaseModel):
    """One amount already declared in the F.572: a receipt or a monthly figure for a vendor."""

    vendor_cuit: str = ""
    vendor_name: str | None = ""
    point_of_sale: int | None = None
    receipt_number: int | None = None
    total_amount: float = 0.0
    month: int | None = Field(default=None, ge=1, le=12)
    section: str = Field(default="DEDUCTION", description="DEDUCTION or PAYMENT_ON_ACCOUNT")
    concept: str = Field(default="", description="Concept heading as printed in the form")
    category: str | None = Field(default=None, description="SiRADIGCategory value when the concept maps to one")
    dependent_cuit: str | None = None
    dependent_name: str | None = None

    _clean = field_validator("vendor_cuit", "dependent_cuit", mode="before")(_digits)


class F572Data(BaseModel):
    taxpayer_cuit: str = ""
    taxpayer_name: str = ""
    fiscal_year: int | None = None
    presentation_type: str = Field(default="", description="ORIGINAL or RECTIFICATIVA")
    presentation_number: int | None = None
    presentation_date: str = Field(default="", description="YYYY-MM-DD")
    employer_cuit: str = ""
    employer_name: str = ""
    dependents: list[DependentModel] = Field(default_factory=list)
    loaded_invoices: list[F572LoadedInvoice] = Field(default_factory=list)
    concept_totals: dict[str, float] = Field(default_factory=dict, description="Total printed for each concept")
    warnings: list[str] = Field(default_factory=list)
    source_pdf: str | None = None

    _clean = field_validator("taxpayer_cuit", "employer_cuit", mode="before")(_digits)

    def totals_by_category(self) -> dict[str, float]:
        totals: dict[str, float] = {}
        for item in self.loaded_invoices:
            key = item.category or item.concept
            totals[key] = round(totals.get(key, 0.0) + item.total_amount, 2)
        return totals


CONCEPT_CATEGORIES = (
    ("educaci", SiRADIGCategory.GASTOS_EDUCACION),
    ("indumentaria", SiRADIGCategory.INDUMENTARIA_EQUIPAMIENTO),
    ("dico asistencial", SiRADIGCategory.CUOTA_MEDICO_ASSIST),
    ("dicos y param", SiRADIGCategory.MEDICO_PARAMEDICO),
    ("alquiler", SiRADIGCategory.ALQUILER_HABITACION),
    ("casas particulares", SiRADIGCategory.CASAS_PARTICULARES),
    ("personal dom", SiRADIGCategory.CASAS_PARTICULARES),
    ("donacion", SiRADIGCategory.DONACIONES),
    ("seguro", SiRADIGCategory.SEGUROS_VIDA_RETIRO),
    ("sepelio", SiRADIGCategory.GASTOS_SEPELIO),
    ("hipotecario", SiRADIGCategory.INTERES_HIPOTECARIO),
)


def category_for_concept(concept: str) -> str | None:
    lowered = concept.lower()
    return next((category.value for key, category in CONCEPT_CATEGORIES if key in lowered), None)
