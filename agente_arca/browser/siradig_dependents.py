"""Registers a family dependent in the draft F.572 (section 1). The form is never sent to the employer."""

from pathlib import Path
from typing import Any

from ..models.dependent import DependentRequest, DependentUploadResult, DocumentType, Relationship
from ..utils.logger import logger
from . import siradig_session as session

DOCUMENT_CODES = {DocumentType.CUIT: "80", DocumentType.CUIL: "86", DocumentType.DNI: "96"}
RELATIONSHIP_CODES = {
    Relationship.CONYUGE: "1",
    Relationship.HIJO_MENOR: "3",
    Relationship.HIJASTRO_MENOR: "30",
    Relationship.HIJO_INCAPACITADO: "31",
    Relationship.HIJASTRO_INCAPACITADO: "32",
    Relationship.UNION_CONVIVENCIAL: "51",
}


def _form_date(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{day}/{month}/{year}"


def fill_dependent_form(page: Any, request: DependentRequest) -> str:
    """Fills the form and returns the name SiRADIG resolved for the document number."""
    page.select_option("#idTipoDoc", DOCUMENT_CODES[request.document_type])
    page.fill("#numeroDoc", request.document_number)
    page.dispatch_event("#numeroDoc", "change")
    try:
        page.wait_for_function("document.getElementById('apellido').value !== ''", timeout=15000)
    except Exception as e:
        raise RuntimeError(f"SiRADIG does not know document {request.document_number}.") from e
    person = f"{page.input_value('#apellido')}, {page.input_value('#nombre')}".strip(", ")

    page.select_option("#idParentesco", RELATIONSHIP_CODES[request.relationship])
    if request.relationship.is_partner:
        if request.union_date:
            page.fill("#fechaCasamiento", _form_date(request.union_date))
            page.keyboard.press("Escape")
    else:
        page.select_option("#porcentajeDed", str(request.percentage))
        if request.percentage == 50:
            page.fill("#cuitOtroDed", request.other_parent_cuit)
            page.dispatch_event("#cuitOtroDed", "change")
    page.select_option("#familiaCargo", "S")
    page.select_option("#residente", "S" if request.resident else "N")
    page.select_option("#ingresos", "S" if request.annual_income > 0 else "N")
    if request.annual_income > 0:
        page.fill("#montoIngresos", f"{request.annual_income:.2f}".replace(".", ","))
    page.select_option("#mesDesde", str(request.month_from))
    page.select_option("#mesHasta", str(request.month_to))
    page.set_checked("#proximosPeriodos", request.next_periods)
    return person


def add_dependent(
    cuil: str,
    clave_fiscal: str,
    request: DependentRequest,
    fiscal_year: int,
    dry_run: bool = False,
    headless: bool = False,
    slow_mo: int = 0,
    screenshots_dir: str = "screenshots",
) -> DependentUploadResult:
    """Fills the dependent form and saves it in the draft. With `dry_run` it stops before saving."""
    if session.sync_playwright is None:
        raise RuntimeError(session.PLAYWRIGHT_MISSING)
    if not cuil or not clave_fiscal:
        raise RuntimeError(session.CREDENTIALS_MISSING)

    shots = Path(screenshots_dir)
    shots.mkdir(parents=True, exist_ok=True)
    shot = shots / f"siradig_dependent_{request.document_number}.png"

    with session.sync_playwright() as p:
        browser = p.chromium.launch(headless=headless, slow_mo=slow_mo)
        try:
            page = browser.new_context(viewport={"width": 1366, "height": 868}).new_page()
            siradig = session.open_siradig(page, cuil.replace("-", ""), clave_fiscal)
            session.open_draft_form(siradig, fiscal_year)
            siradig.click("a[href='#header_cargas_familia']")
            siradig.click("#btn_agregar_cargas_familia")
            siradig.wait_for_selector("#numeroDoc")
            person = fill_dependent_form(siradig, request)
            if dry_run:
                siradig.screenshot(path=str(shot), full_page=True)
                return DependentUploadResult(
                    saved=False,
                    dry_run=True,
                    person=person,
                    message="Form filled; nothing was saved.",
                    screenshot_path=str(shot),
                )
            siradig.click("#btn_guardar")
            siradig.wait_for_load_state("networkidle")
            problems = [t.strip() for t in siradig.locator(".formErrorContent:visible").all_inner_texts() if t.strip()]
            siradig.screenshot(path=str(shot), full_page=True)
            if problems or "verCargaFamilia" in siradig.url:
                message = "; ".join(problems) or "SiRADIG did not accept the form; see the screenshot."
                logger.warning(f"Dependent not saved: {message}")
                return DependentUploadResult(saved=False, person=person, message=message, screenshot_path=str(shot))
            return DependentUploadResult(
                saved=True, person=person, message="Dependent saved in the draft F.572.", screenshot_path=str(shot)
            )
        finally:
            browser.close()
