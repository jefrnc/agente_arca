from pydantic import BaseModel, Field


class FiscalYearCaps(BaseModel):
    fiscal_year: int
    mni_anual: float = Field(description="Ganancia no imponible anual (art. 30 inc. a)")
    seguros_anual: float | None = Field(default=None, description="Tope anual de primas de seguro de vida y retiro")
    conyuge_anual: float | None = Field(default=None, description="Deducción anual por cónyuge o conviviente")
    hijo_anual: float | None = Field(default=None, description="Deducción anual por hijo menor de 18")
    hijo_incapacitado_anual: float | None = Field(default=None, description="Deducción anual por hijo incapacitado")


class DeductionResult(BaseModel):
    invoice_id: str
    siradig_code: str
    gross_amount: float
    reimbursed_amount: float
    net_out_of_pocket: float
    deductible_rate: float
    subtotal_before_cap: float
    applied_annual_cap: float | None = None
    cap_limit_description: str | None = None
    computable_deduction: float
    cap_exceeded: bool = False
    requires_employer_cap_check: bool = Field(
        default=False, description="True when the cap depends on data the engine does not have"
    )
    warnings: list[str] = Field(default_factory=list)


class CategorySummary(BaseModel):
    count: int = 0
    gross_total: float = 0.0
    computable_total: float = 0.0
    cap_limit: float | None = None


class AnnualDeductionSummary(BaseModel):
    fiscal_year: int
    total_invoices_evaluated: int
    total_gross_amount: float
    total_reimbursed_amount: float
    total_net_out_of_pocket: float
    total_computable_deductions: float
    category_breakdown: dict[str, CategorySummary] = Field(default_factory=dict)
    items: list[DeductionResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
