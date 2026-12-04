"""Downloads the F.572 forms already sent, from SiRADIG's "Consulta de Formularios Enviados".

Read-only: it lists the presentations of each period and fetches the PDF of the latest one.
"""

import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .. import history
from ..models.f572 import F572Data
from ..parser.f572_parser import extract_text_from_f572_pdf, parse_f572_pdf_text
from ..utils.logger import logger
from . import siradig_session as session

ROWS = "#tabla_formularios tbody tr[data-id-reg]"


def _parse_pdf(pdf: bytes) -> F572Data:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "f572.pdf"
        path.write_bytes(pdf)
        return parse_f572_pdf_text(extract_text_from_f572_pdf(str(path)))


def _download_period(siradig: Any, period: str) -> F572Data | None:
    with siradig.expect_navigation():
        siradig.evaluate(
            "p => { document.getElementById('periodo').value = p; document.getElementById('formulario').submit(); }",
            period,
        )
    rows = siradig.eval_on_selector_all(ROWS, "rs => rs.map(r => [r.dataset.idReg, r.cells[0].innerText.trim()])")
    if not rows:
        logger.info(f"{period}: no forms sent")
        return None
    record_id, number = max(rows, key=lambda r: int(r[1]))
    base = siradig.url.rsplit("/", 1)[0]
    pdf = siradig.context.request.get(f"{base}/descargarPDF.do?id={record_id}&s=a").body()
    if not pdf.startswith(b"%PDF"):
        raise RuntimeError(f"SiRADIG did not return a PDF for period {period}.")
    data = _parse_pdf(pdf)
    data.presentation_number = int(number)
    data.fiscal_year = data.fiscal_year or int(period)
    history.save_year(data, pdf)
    return data


def download_sent_forms(
    cuil: str,
    clave_fiscal: str,
    years: Sequence[int] | None = None,
    headless: bool = False,
    slow_mo: int = 0,
) -> list[F572Data]:
    """Archives the latest presentation of each requested fiscal year (all available when `years` is empty)."""
    if session.sync_playwright is None:
        raise RuntimeError(session.PLAYWRIGHT_MISSING)
    if not cuil or not clave_fiscal:
        raise RuntimeError(session.CREDENTIALS_MISSING)

    with session.sync_playwright() as p:
        browser = p.chromium.launch(headless=headless, slow_mo=slow_mo)
        try:
            page = browser.new_context(viewport={"width": 1366, "height": 868}).new_page()
            siradig = session.open_siradig(page, cuil.replace("-", ""), clave_fiscal)
            siradig.click("#btn_consulta")
            siradig.wait_for_load_state("load")
            available = siradig.eval_on_selector_all("#periodo option", "os => os.map(o => o.value)")
            wanted = [p for p in available if not years or int(p) in years]
            forms = [_download_period(siradig, period) for period in wanted]
        finally:
            browser.close()
    return [form for form in forms if form]
