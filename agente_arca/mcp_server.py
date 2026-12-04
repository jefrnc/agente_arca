"""MCP server exposing the invoice extraction, validation and deduction engine as tools."""

import functools
import inspect
from typing import Any

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import history
from .browser.siradig_dependents import add_dependent
from .categories import CATEGORY_RULES
from .engine.deduction_calculator import compute_batch_deductions, compute_deduction
from .engine.deduction_calculator import generate_siradig_payload as build_payload
from .engine.dependents import check_dependent
from .engine.fiscal_parameters import get_fiscal_caps
from .models.deduction import AnnualDeductionSummary, DeductionResult
from .models.dependent import DependentCheck, DependentRequest, DependentUploadResult
from .models.f572 import DependentModel, F572Data
from .models.invoice import InvoiceData, InvoiceParseResult, SiRADIGCategory
from .models.validation import ValidationResult
from .parser.invoice_parser import parse_invoice_text, process_pdf_invoice
from .settings import get_settings
from .validator.legal_validator import validate_invoice_detailed

server = MCPServer(
    "agente-arca",
    instructions=(
        "Tools to prepare Argentine income tax deductions for SiRADIG F.572: extract invoices, "
        "validate them, and compute deductible amounts with their annual caps. "
        "Typical flow: parse_and_extract_invoice, review suggested_category and beneficiary_cuil, "
        "validate_deduction_eligibility, then compute_annual_summary over all valid invoices. "
        "The history tools read forms archived by the CLI. Only add_dependent_to_draft logs in to ARCA; "
        "it writes to the draft F.572 when save is true and never sends the form to the employer."
    ),
)


def tool(fn):
    """Registers a tool whose ValueErrors reach the client as readable tool errors."""

    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except (ValueError, RuntimeError) as e:
                raise ToolError(str(e)) from e

        return server.tool()(async_wrapper)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ValueError as e:
            raise ToolError(str(e)) from e

    return server.tool()(wrapper)


@tool
def parse_and_extract_invoice(raw_text: str | None = None, file_path: str | None = None) -> InvoiceParseResult:
    """Extract invoice fields from a PDF/image file path, or from already extracted text.

    Extraction is heuristic: check the result, in particular total_amount and suggested_category.
    """
    if file_path:
        return process_pdf_invoice(file_path, write_json=False, dependents=get_settings().dependents)
    if raw_text:
        return InvoiceParseResult(success=True, invoice=parse_invoice_text(raw_text), raw_text=raw_text)
    raise ValueError("Provide raw_text or file_path.")


@tool
def validate_deduction_eligibility(
    invoice: InvoiceData,
    fiscal_year: int | None = None,
    dependents: list[DependentModel] | None = None,
    taxpayer_cuit: str | None = None,
) -> ValidationResult:
    """Check an invoice before loading it: CUITs, receipt data, fiscal year, category and beneficiary.

    fiscal_year, dependents and taxpayer_cuit default to the values configured in .env.
    """
    settings = get_settings()
    return validate_invoice_detailed(
        invoice,
        settings.dependents if dependents is None else dependents,
        fiscal_year or settings.fiscal_year,
        taxpayer_cuit or settings.taxpayer_cuit,
    )


@tool
def compute_deductions_engine(
    invoice: InvoiceData,
    category: SiRADIGCategory | None = None,
    fiscal_year: int | None = None,
    cumulative_category_total: float = 0.0,
    annual_net_income: float | None = None,
) -> DeductionResult:
    """Compute the deductible amount of a single invoice.

    category overrides invoice.suggested_category. cumulative_category_total is what the category
    already accumulated this year; for several invoices prefer compute_annual_summary.
    annual_net_income enables the caps defined as 5% of net income (medical, prepaga, donations).
    """
    settings = get_settings()
    return compute_deduction(
        invoice,
        category,
        fiscal_year or settings.fiscal_year,
        cumulative_category_total,
        annual_net_income if annual_net_income is not None else settings.annual_net_income,
    )


@tool
def compute_annual_summary(
    invoices: list[InvoiceData], fiscal_year: int | None = None, annual_net_income: float | None = None
) -> AnnualDeductionSummary:
    """Compute all invoices of a fiscal year, applying each category's annual cap cumulatively."""
    settings = get_settings()
    return compute_batch_deductions(
        invoices,
        fiscal_year or settings.fiscal_year,
        annual_net_income if annual_net_income is not None else settings.annual_net_income,
    )


@tool
def generate_siradig_payload(
    invoices: list[InvoiceData], fiscal_year: int | None = None, taxpayer_cuit: str | None = None
) -> dict[str, Any]:
    """Build the draft F.572 payload (one entry per invoice with its computable deduction)."""
    settings = get_settings()
    return build_payload(
        taxpayer_cuit or settings.taxpayer_cuit,
        fiscal_year or settings.fiscal_year,
        invoices,
        settings.annual_net_income,
    )


@tool
def list_deduction_categories(fiscal_year: int | None = None) -> list[dict[str, Any]]:
    """List the supported categories with their deductible rate and annual cap rule for a fiscal year."""
    caps = get_fiscal_caps(fiscal_year or get_settings().fiscal_year)
    return [
        {
            "code": rule.code.value,
            "label": rule.label,
            "rate": rule.rate,
            "cap_basis": rule.cap_basis.value if rule.cap_basis else None,
            "cap_value": rule.cap_value if rule.cap_basis else None,
            "mni_anual": caps.mni_anual,
            "seguros_anual": caps.seguros_anual,
        }
        for rule in CATEGORY_RULES.values()
    ]


@tool
def list_fiscal_history() -> list[dict[str, Any]]:
    """List the archived F.572 forms: one summary per fiscal year with dependents and concept totals.

    The archive is filled from the CLI with `agente-arca download-f572` or `sync-f572`.
    """
    return [history.summarize_year(history.load_year(year)) for year in history.list_years()]


@tool
def get_fiscal_year_form(fiscal_year: int) -> F572Data:
    """Return the archived F.572 of a fiscal year: employer, dependents and every amount declared."""
    return history.load_year(fiscal_year)


@tool
def plan_next_fiscal_year(from_year: int | None = None) -> dict[str, Any]:
    """Carry-over plan for the year after `from_year` (default: latest archived year).

    Returns the dependents with what to review (age limits, partial periods) and the vendors that were
    declared in three or more months, which are expected to repeat.
    """
    years = history.list_years()
    if from_year is None and not years:
        raise ValueError("The archive is empty. Run `agente-arca download-f572` first.")
    return history.plan_next_year(history.load_year(from_year or years[-1]))


@tool
def compare_fiscal_years(base_year: int, other_year: int) -> dict[str, Any]:
    """Compare two archived years: concept totals, vendors that appear in only one, and dependents."""
    return history.compare_years(history.load_year(base_year), history.load_year(other_year))


@tool
def check_dependent_eligibility(dependent: DependentRequest, fiscal_year: int | None = None) -> DependentCheck:
    """Check whether a relative can be declared as a family dependent, and estimate the yearly deduction.

    Applies the conditions of the F.572: resident, annual income up to the ganancia no imponible,
    children under 18, one spouse or partner. Runs offline.
    """
    settings = get_settings()
    return check_dependent(dependent, fiscal_year or settings.fiscal_year, settings.dependents)


@tool
async def add_dependent_to_draft(
    dependent: DependentRequest,
    fiscal_year: int | None = None,
    save: bool = False,
    accept_observations: bool = False,
) -> DependentUploadResult:
    """Register a family dependent in section 1 of the draft F.572 in SiRADIG.

    Logs in with the credentials in .env and opens a browser. With save=false (default) the form is
    filled and captured in a screenshot without saving, to review first. With save=true the dependent is
    saved in the draft. The form is never sent to the employer: the taxpayer does that from SiRADIG.

    SiRADIG may answer with an observation (for example, the person is registered in Monotributo).
    It is returned in `message` and nothing is saved. Set accept_observations=true only after the
    taxpayer has read it and decided to declare the dependent anyway.
    """
    settings = get_settings()
    year = fiscal_year or settings.fiscal_year
    check = check_dependent(dependent, year, settings.dependents)
    if not check.eligible:
        return DependentUploadResult(saved=False, message="; ".join(check.errors), check=check)
    result = await anyio.to_thread.run_sync(
        functools.partial(
            add_dependent,
            settings.arca_cuil,
            settings.arca_clave_fiscal,
            dependent,
            year,
            dry_run=not save,
            accept_observations=accept_observations,
            slow_mo=settings.browser_slowmo_ms,
        )
    )
    result.check = check
    return result


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
