"""Login to ARCA and navigation to the SiRADIG - Trabajador home screen."""

from typing import Any

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None  # type: ignore[assignment]

LOGIN_URL = "https://auth.afip.gob.ar/contribuyente_/login.xhtml"
PORTAL_SEARCH = "#buscadorInput"
NEW_DRAFT = "#btn_nuevo_borrador"
DRAFT_FORM = "#btn_carga"
SAVE = "#btn_guardar"
FORM_MENU = "**/verMenuDeducciones.do*"
PLAYWRIGHT_MISSING = "Playwright is not installed. Run `pip install playwright && playwright install chromium`."
CREDENTIALS_MISSING = "Missing CUIL or Clave Fiscal credentials in environment (.env)."


def open_siradig(page: Any, cuil: str, clave_fiscal: str) -> Any:
    """Logs in and returns the SiRADIG page, positioned on its home screen."""
    page.goto(LOGIN_URL, wait_until="networkidle")
    page.fill("[id='F1:username']", cuil)
    page.click("[id='F1:btnSiguiente']")
    page.wait_for_selector("[id='F1:password']", timeout=15000)
    page.fill("[id='F1:password']", clave_fiscal)
    page.click("[id='F1:btnIngresar']")
    page.wait_for_selector(PORTAL_SEARCH, timeout=30000)

    # The portal has no direct link: the service is opened from the search box, in a new tab.
    page.fill(PORTAL_SEARCH, "siradig")
    with page.expect_popup(timeout=60000) as popup:
        page.get_by_text("SiRADIG - Trabajador", exact=True).first.click()
    siradig = popup.value
    siradig.wait_for_load_state("load")
    siradig.click("input.btn_empresa")
    siradig.wait_for_load_state("load")
    reminder = siradig.locator("button:has-text('Aceptar')")
    if reminder.is_visible():
        reminder.click()
    return siradig


def open_draft_form(siradig: Any, fiscal_year: int) -> None:
    """From the home screen, opens the draft F.572 of the period shown.

    SiRADIG offers "Crear Nuevo Borrador" (a copy of the last presentation) at the start of every
    session; the draft only persists once something is saved in it.
    """
    if f"Período {fiscal_year}" not in siradig.inner_text("#contenido"):
        raise RuntimeError(f"SiRADIG is not showing fiscal period {fiscal_year}.")
    if not siradig.locator(DRAFT_FORM).is_visible():
        siradig.click(NEW_DRAFT)
        siradig.wait_for_selector(DRAFT_FORM, state="visible", timeout=15000)
    siradig.click(DRAFT_FORM)
    siradig.wait_for_url(FORM_MENU)


def _submit(page: Any) -> dict[str, Any]:
    with page.expect_response(lambda r: "/guardar" in r.url, timeout=30000) as response:
        page.click(SAVE, timeout=6000)
    return response.value.json()


def save_form(page: Any, accept_observations: bool = False) -> list[str]:
    """Saves the open form in the draft and raises with SiRADIG's reasons when it is not accepted.

    Observations are warnings SiRADIG asks to confirm with a second save. They are a rejection unless
    `accept_observations` is set, in which case they are confirmed and returned.
    """
    try:
        result = _submit(page)
    except Exception as e:
        problems = [t.strip() for t in page.locator(".formErrorContent:visible").all_inner_texts() if t.strip()]
        raise RuntimeError("; ".join(problems) or f"The form was not submitted: {e}") from e

    errors = [r for messages in (result.get("camposErrores") or {}).values() for r in messages]
    observations = [r for messages in (result.get("camposObservaciones") or {}).values() for r in messages]
    if result.get("estado") != "ok" and observations and not errors and accept_observations:
        page.wait_for_function("document.getElementById('observacionesConfirmadas').value === 'S'", timeout=5000)
        result = _submit(page)
        errors = [r for messages in (result.get("camposErrores") or {}).values() for r in messages]
    if result.get("estado") != "ok":
        reasons = errors + observations
        raise RuntimeError("; ".join(reasons) or result.get("mensajeError") or "SiRADIG did not accept the form.")
    return observations
