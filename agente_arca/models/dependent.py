from enum import Enum

from pydantic import BaseModel, Field, field_validator, model_validator

from .f572 import _digits


class Relationship(str, Enum):
    CONYUGE = "CONYUGE"
    UNION_CONVIVENCIAL = "UNION_CONVIVENCIAL"
    HIJO_MENOR = "HIJO_MENOR"
    HIJASTRO_MENOR = "HIJASTRO_MENOR"
    HIJO_INCAPACITADO = "HIJO_INCAPACITADO"
    HIJASTRO_INCAPACITADO = "HIJASTRO_INCAPACITADO"

    @property
    def is_partner(self) -> bool:
        return self in (Relationship.CONYUGE, Relationship.UNION_CONVIVENCIAL)

    @property
    def is_minor(self) -> bool:
        return self in (Relationship.HIJO_MENOR, Relationship.HIJASTRO_MENOR)


class DocumentType(str, Enum):
    CUIT = "CUIT"
    CUIL = "CUIL"
    DNI = "DNI"


class DependentRequest(BaseModel):
    """A family dependent to register in section 1 of the F.572."""

    document_type: DocumentType = DocumentType.CUIL
    document_number: str = Field(description="Digits only")
    birth_date: str = Field(default="", description="YYYY-MM-DD; SiRADIG fills it, used only for the age check")
    relationship: Relationship
    union_date: str = Field(default="", description="Marriage or union date, YYYY-MM-DD (partners only)")
    resident: bool = True
    annual_income: float = Field(default=0.0, ge=0.0, description="Net income of the dependent in the fiscal year")
    month_from: int = Field(default=1, ge=1, le=12)
    month_to: int = Field(default=12, ge=1, le=12)
    next_periods: bool = Field(default=True, description="Keep the dependent for following fiscal years")
    percentage: int = Field(default=100, description="100, or 50 when both parents deduct a child")
    other_parent_cuit: str = Field(default="", description="CUIT of the other parent, required at 50%")

    _clean = field_validator("document_number", "other_parent_cuit", mode="before")(_digits)

    @model_validator(mode="after")
    def _check_months(self):
        if self.month_from > self.month_to:
            raise ValueError("month_from cannot be after month_to")
        if self.percentage not in (50, 100):
            raise ValueError("percentage must be 50 or 100")
        return self


class DependentCheck(BaseModel):
    eligible: bool
    months: int = 0
    annual_deduction: float | None = Field(default=None, description="Published yearly amount for the relationship")
    estimated_deduction: float | None = Field(default=None, description="Yearly amount prorated by months and share")
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class DependentUploadResult(BaseModel):
    saved: bool
    dry_run: bool = False
    person: str = Field(default="", description="Name SiRADIG resolved for the document number")
    message: str = ""
    screenshot_path: str | None = None
    check: DependentCheck | None = None
