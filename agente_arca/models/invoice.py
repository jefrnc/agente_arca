import re
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class ReceiptType(str, Enum):
    FACTURA_A = "FACTURA_A"
    FACTURA_B = "FACTURA_B"
    FACTURA_C = "FACTURA_C"
    FACTURA_M = "FACTURA_M"
    FACTURA_E = "FACTURA_E"
    NOTA_DE_DEBITO_A = "NOTA_DE_DEBITO_A"
    NOTA_DE_DEBITO_B = "NOTA_DE_DEBITO_B"
    NOTA_DE_DEBITO_C = "NOTA_DE_DEBITO_C"
    NOTA_DE_CREDITO_A = "NOTA_DE_CREDITO_A"
    NOTA_DE_CREDITO_B = "NOTA_DE_CREDITO_B"
    NOTA_DE_CREDITO_C = "NOTA_DE_CREDITO_C"
    RECIBO_B = "RECIBO_B"
    RECIBO_C = "RECIBO_C"
    TICKET_FACTURA = "TICKET_FACTURA"
    VEP_DOMESTICO = "VEP_DOMESTICO"
    UNKNOWN = "UNKNOWN"


class SiRADIGCategory(str, Enum):
    GASTOS_EDUCACION = "GASTOS_EDUCACION"
    MEDICO_PARAMEDICO = "MEDICO_PARAMEDICO"
    CUOTA_MEDICO_ASSIST = "CUOTA_MEDICO_ASSIST"
    ALQUILER_HABITACION = "ALQUILER_HABITACION"
    ALQUILER_ADICIONAL_10 = "ALQUILER_ADICIONAL_10"
    CASAS_PARTICULARES = "CASAS_PARTICULARES"
    INTERES_HIPOTECARIO = "INTERES_HIPOTECARIO"
    DONACIONES = "DONACIONES"
    SEGUROS_VIDA_RETIRO = "SEGUROS_VIDA_RETIRO"
    GASTOS_SEPELIO = "GASTOS_SEPELIO"
    INDUMENTARIA_EQUIPAMIENTO = "INDUMENTARIA_EQUIPAMIENTO"
    UNKNOWN = "UNKNOWN"  # not deductible until categorized by hand


class InvoiceData(BaseModel):
    vendor_cuit: str = Field(default="", description="CUIT of the issuer, digits only")
    vendor_name: str = Field(default="", description="Issuer legal name")
    receipt_type: ReceiptType = Field(default=ReceiptType.FACTURA_B)
    point_of_sale: int | None = Field(default=None, description="Punto de venta (1-99999)")
    receipt_number: int | None = Field(default=None, description="Número de comprobante (1-99999999)")
    issue_date: str = Field(default="", description="Issue date, YYYY-MM-DD")
    total_amount: float = Field(default=0.0, ge=0.0, description="Invoice total in ARS")
    reimbursed_amount: float = Field(default=0.0, ge=0.0, description="Amount reimbursed by health plan or employer")
    cae: str = Field(default="", description="14-digit CAE / CAEA")
    cae_due_date: str = Field(default="", description="CAE expiration, YYYY-MM-DD")
    concept_description: str = Field(default="")
    customer_cuit: str = Field(default="", description="CUIT/CUIL the invoice was issued to")
    beneficiary_cuil: str = Field(
        default="", description="CUIL of the dependent the expense is for; empty when it is the taxpayer's own"
    )
    suggested_category: SiRADIGCategory = Field(default=SiRADIGCategory.UNKNOWN)
    source_pdf: str | None = None
    extraction_method: str = Field(default="manual", description="pypdf, ocr or manual")

    @field_validator("vendor_cuit", "customer_cuit", "beneficiary_cuil", mode="before")
    @classmethod
    def clean_cuit(cls, v):
        if isinstance(v, str):
            return re.sub(r"\D", "", v)
        return "" if v is None else str(v)

    @property
    def invoice_id(self) -> str:
        return f"{self.vendor_cuit}-{self.point_of_sale or 0:04d}-{self.receipt_number or 0:08d}"

    @property
    def is_credit_note(self) -> bool:
        return self.receipt_type.value.startswith("NOTA_DE_CREDITO")


class InvoiceParseResult(BaseModel):
    success: bool
    invoice: InvoiceData | None = None
    raw_text: str = ""
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    file_path: str = ""
