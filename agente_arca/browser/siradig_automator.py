"""Loads deductions into SiRADIG - Trabajador (F.572 Web) and saves them as draft.

The form is never submitted to the employer: the only save action used is "Guardar".
"""

import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from ..models.automator import AutomatorBatchResult, AutomatorItemResult
from ..models.invoice import InvoiceData, SiRADIGCategory
from ..utils.logger import logger
from .siradig_session import (
    CREDENTIALS_MISSING,
    PLAYWRIGHT_MISSING,
    open_draft_form,
    open_siradig,
    save_form,
    sync_playwright,
)

MONTHS = (
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
)
NEW_RECEIPT = "input[value='Alta de Comprobante']"


def _amount(value: Any) -> str:
    return f"{float(value or 0.0):.2f}"


def _fill_receipt(page: Any, item: dict[str, Any]) -> None:
    if item.get("point_of_sale"):
        page.fill("input#puntoVenta", str(item["point_of_sale"]))
    if item.get("receipt_number"):
        page.fill("input#nroComprobante", str(item["receipt_number"]))
    if item.get("issue_date"):
        page.fill("input#fechaEmision", item["issue_date"])
    page.fill("input#montoTotal", _amount(item.get("total_amount")))


def _fill_medical(page: Any, item: dict[str, Any]) -> None:
    page.click("text=Médicos y Paramédicos", timeout=5000)
    page.click(NEW_RECEIPT, timeout=5000)
    page.fill("input#cuitPrestador", item["vendor_cuit"])
    page.click("input#btnBuscarPrestador")
    page.wait_for_load_state("networkidle")
    page.select_option("select#tipoComprobante", item["receipt_type"])
    _fill_receipt(page, item)
    if item.get("reimbursed_amount"):
        page.fill("input#montoReintegro", _amount(item["reimbursed_amount"]))
    if item.get("beneficiary_cuil"):
        page.select_option("select#cuitBeneficiario", item["beneficiary_cuil"])


RECEIPT_TYPE_CODES = {
    "FACTURA_B": "6",
    "NOTA_DE_DEBITO_B": "7",
    "NOTA_DE_CREDITO_B": "8",
    "RECIBO_B": "9",
    "FACTURA_C": "11",
    "NOTA_DE_DEBITO_C": "12",
    "NOTA_DE_CREDITO_C": "13",
    "RECIBO_C": "15",
    "TICKET_FACTURA": "82",
}


def _form_date(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{day}/{month}/{year}"


def _fill_education(page: Any, item: dict[str, Any]) -> None:
    """Gastos de Educación: one entry per institution, month and family member, with its receipt."""
    if item["receipt_type"] not in RECEIPT_TYPE_CODES:
        raise ValueError(f"SiRADIG does not accept receipt type {item['receipt_type']} here.")
    if not item.get("beneficiary_cuil"):
        raise ValueError("Education expenses need the family member (beneficiary_cuil).")

    page.goto(f"{page.url.rsplit('/', 1)[0]}/verGastosEducacion.do")
    page.wait_for_selector("#numeroDoc")
    page.fill("#numeroDoc", item["vendor_cuit"])
    page.dispatch_event("#numeroDoc", "change")
    page.wait_for_function("document.getElementById('razonSocial').value !== ''", timeout=15000)
    page.select_option("#idTipoGasto", "1")
    page.select_option("#mesDesde", str(int(item["issue_date"][5:7])))

    page.click("#btn_seleccion_familiar")
    page.locator("#tabla_cargas_familia tr", has_text=item["beneficiary_cuil"]).locator("input[type=radio]").check()
    page.locator(".ui-dialog:visible button", has_text="Aceptar").click()

    page.click("#btn_alta_comprobante")
    page.fill("#cmpFechaEmision", _form_date(item["issue_date"]))
    # Clicking the title closes the date picker; Escape would close the whole dialog.
    page.locator(".ui-dialog:visible .ui-dialog-title").click()
    page.select_option("#cmpTipo", RECEIPT_TYPE_CODES[item["receipt_type"]])
    page.fill("#cmpPuntoVenta", str(item["point_of_sale"]))
    page.fill("#cmpNumero", str(item["receipt_number"]))
    page.fill("#cmpMontoFacturado", _amount(item.get("total_amount")).replace(".", ","))
    page.locator(".ui-dialog:visible button", has_text="Agregar").click()
    page.wait_for_function("document.getElementById('montoTotal').value !== ''", timeout=10000)


def _fill_rental(page: Any, item: dict[str, Any]) -> None:
    page.click("text=Alquiler de inmuebles destinados a casa habitación", timeout=5000)
    page.click(NEW_RECEIPT, timeout=5000)
    page.fill("input#cuitLocador", item["vendor_cuit"])
    _fill_receipt(page, item)


def _fill_domestic_service(page: Any, item: dict[str, Any]) -> None:
    page.click("text=Personal de Casas Particulares", timeout=5000)
    page.click(NEW_RECEIPT, timeout=5000)
    page.fill("input#cuitTrabajador", item["vendor_cuit"])
    page.fill("input#montoAportes", _amount(item.get("total_amount")))


# Categories without an entry here are reported as FAILED instead of being loaded elsewhere.
FORM_FILLERS: dict[str, Callable[[Any, dict[str, Any]], None]] = {
    SiRADIGCategory.MEDICO_PARAMEDICO.value: _fill_medical,
    SiRADIGCategory.CUOTA_MEDICO_ASSIST.value: _fill_medical,
    SiRADIGCategory.GASTOS_EDUCACION.value: _fill_education,
    SiRADIGCategory.ALQUILER_HABITACION.value: _fill_rental,
    SiRADIGCategory.CASAS_PARTICULARES.value: _fill_domestic_service,
}


class SiRADIGAutomator:
    def __init__(
        self,
        cuil: str,
        clave_fiscal: str,
        headless: bool = False,
        slow_mo: int = 500,
        screenshots_dir: str = "screenshots",
        dry_run: bool = False,
    ):
        self.cuil = cuil.replace("-", "")
        self.clave_fiscal = clave_fiscal
        self.headless = headless
        self.slow_mo = slow_mo
        self.screenshots_dir = Path(screenshots_dir)
        self.dry_run = dry_run

    def _screenshot(self, page: Any, name: str) -> str:
        try:
            self.screenshots_dir.mkdir(parents=True, exist_ok=True)
            path = self.screenshots_dir / f"siradig_{name}_{int(time.time())}.png"
            page.screenshot(path=str(path), full_page=True)
            return str(path)
        except Exception as e:
            logger.warning(f"Could not take screenshot {name}: {e}")
            return ""

    def _open_deductions(self, page: Any, fiscal_year: int, screenshots: list[str]) -> Any:
        siradig = open_siradig(page, self.cuil, self.clave_fiscal)
        screenshots.append(self._screenshot(siradig, "home"))
        open_draft_form(siradig, fiscal_year)
        return siradig

    @staticmethod
    def _draft_entries(page: Any) -> set[tuple[str, int, float]]:
        """(vendor CUIT, month, amount) of every entry already in the draft."""
        rows = page.eval_on_selector_all(
            "tr[data-id-reg]", "rows => rows.map(r => Array.from(r.cells).map(c => c.innerText.trim()))"
        )
        entries = set()
        for cells in rows:
            month = next((MONTHS.index(c) + 1 for c in cells if c in MONTHS), None)
            amounts = [c for c in cells if c.replace(".", "", 1).isdigit() and "." in c]
            if month and amounts:
                entries.add((cells[0], month, round(float(amounts[-1]), 2)))
        return entries

    def _load_item(self, page: Any, invoice: InvoiceData, existing: set[tuple[str, int, float]]) -> AutomatorItemResult:
        item = invoice.model_dump(mode="json")
        category = item["suggested_category"]
        result = AutomatorItemResult(
            siradig_code=category,
            category_name=category,
            invoice_id=invoice.invoice_id,
            point_of_sale=invoice.point_of_sale,
            receipt_number=invoice.receipt_number,
            amount=invoice.total_amount,
            status="FAILED",
        )
        month = int(invoice.issue_date[5:7]) if invoice.issue_date else 0
        if (invoice.vendor_cuit, month, round(invoice.total_amount, 2)) in existing:
            result.status = "ALREADY_IN_DRAFT"
            return result
        filler = FORM_FILLERS.get(category)
        if filler is None:
            reason = "set suggested_category manually" if category == "UNKNOWN" else "load it manually"
            result.error = f"Category {category} is not supported by the automator; {reason}."
            logger.warning(f"Skipping {result.invoice_id}: {result.error}")
            return result
        try:
            filler(page, item)
            if self.dry_run:
                result.status = "DRY_RUN"
            else:
                save_form(page)
                result.status = "DRAFT_SAVED"
            result.screenshot_path = self._screenshot(page, f"{result.status.lower()}_{result.invoice_id}")
        except Exception as e:
            logger.error(f"Could not load {result.invoice_id}: {e}")
            result.error = str(e)
            result.screenshot_path = self._screenshot(page, f"error_{result.invoice_id}")
        try:
            page.goto(f"{page.url.rsplit('/', 1)[0]}/verMenuDeducciones.do")
        except Exception as e:
            logger.warning(f"Could not return to the form menu: {e}")
        return result

    def run_draft_upload(
        self, fiscal_year: int, deductions: Sequence[InvoiceData | dict[str, Any]]
    ) -> AutomatorBatchResult:
        if sync_playwright is None:
            return AutomatorBatchResult(
                success=False,
                fiscal_year=fiscal_year,
                error=PLAYWRIGHT_MISSING,
            )
        if not self.cuil or not self.clave_fiscal:
            return AutomatorBatchResult(
                success=False,
                fiscal_year=fiscal_year,
                error=CREDENTIALS_MISSING,
            )

        items = [d if isinstance(d, InvoiceData) else InvoiceData(**d) for d in deductions]
        start = time.time()
        screenshots: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=self.headless, slow_mo=self.slow_mo)
            context = browser.new_context(viewport={"width": 1366, "height": 868})
            page = context.new_page()
            try:
                logger.info(f"Logging in to ARCA as {self.cuil}, fiscal year {fiscal_year}")
                siradig = self._open_deductions(page, fiscal_year, screenshots)
                existing = self._draft_entries(siradig)
                results = [self._load_item(siradig, item, existing) for item in items]
            except Exception as e:
                logger.error(f"Automation aborted: {e}")
                shot = self._screenshot(page, "fatal_error")
                return AutomatorBatchResult(
                    success=False,
                    fiscal_year=fiscal_year,
                    error=str(e),
                    message="Could not reach the deductions form. Check the portal status and credentials.",
                    session_screenshots=[shot] if shot else [],
                )
            finally:
                browser.close()

        saved = sum(1 for r in results if r.status != "FAILED")
        screenshots += [r.screenshot_path for r in results if r.screenshot_path]
        return AutomatorBatchResult(
            success=bool(results) and saved == len(results),
            fiscal_year=fiscal_year,
            processed_count=len(results),
            saved_count=saved,
            failed_count=len(results) - saved,
            items=results,
            message=f"{saved} of {len(results)} items saved as draft in SiRADIG.",
            session_screenshots=[s for s in screenshots if s],
            execution_time_seconds=round(time.time() - start, 2),
        )
