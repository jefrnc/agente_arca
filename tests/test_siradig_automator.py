import unittest
from types import SimpleNamespace
from unittest import mock

from agente_arca.browser.siradig_automator import SiRADIGAutomator
from agente_arca.models.invoice import InvoiceData, SiRADIGCategory


def _valid_invoice_dict(category: str = "GASTOS_EDUCACION") -> dict:
    return {
        "vendor_cuit": "30117368544",
        "point_of_sale": 4,
        "receipt_number": 12890,
        "issue_date": "2026-03-15",
        "total_amount": 145250.50,
        "receipt_type": "FACTURA_B",
        "suggested_category": category,
        "beneficiary_cuil": "20517462706",
    }


def _save_answers(page, answer: dict) -> None:
    page.expect_response.return_value.__enter__.return_value.value.json.return_value = answer


class TestSiRADIGAutomator(unittest.TestCase):
    def _make_automator(self, cuil: str = "20780009188", clave: str = "secret123") -> SiRADIGAutomator:
        return SiRADIGAutomator(cuil=cuil, clave_fiscal=clave, headless=True, slow_mo=0)

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright", None)
    def test_missing_playwright_returns_error(self):
        res = self._make_automator().run_draft_upload(fiscal_year=2026, deductions=[_valid_invoice_dict()])
        self.assertFalse(res.success)
        self.assertIn("Playwright is not installed", res.error)

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright")
    def test_missing_credentials_returns_error(self, _mock_pw):
        automator = self._make_automator(cuil="", clave="")
        res = automator.run_draft_upload(fiscal_year=2026, deductions=[_valid_invoice_dict()])
        self.assertFalse(res.success)
        self.assertIn("Missing CUIL or Clave Fiscal", res.error)

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright")
    def test_unknown_category_rejected(self, mock_pw):
        """UNKNOWN categories must fail the item, never be filed as education."""
        page = mock.MagicMock()
        page.url = "https://siradig.example/radig/jsp/verMenuEmpleado.do"
        page.inner_text.return_value = "Período 2026"
        _save_answers(page, {"estado": "ok"})
        new_page_info = SimpleNamespace(value=page)
        context = mock.MagicMock()
        context.new_page.return_value = page
        page.expect_popup.return_value.__enter__.return_value = new_page_info
        browser = mock.MagicMock()
        browser.new_context.return_value = context
        session = mock.MagicMock()
        session.chromium.launch.return_value = browser
        mock_pw.return_value.__enter__.return_value = session

        item = _valid_invoice_dict(category=SiRADIGCategory.UNKNOWN.value)
        res = self._make_automator().run_draft_upload(fiscal_year=2026, deductions=[item])

        self.assertEqual(res.failed_count, 1)
        self.assertEqual(res.saved_count, 0)
        self.assertFalse(res.success)
        self.assertEqual(res.items[0].status, "FAILED")
        self.assertIn("UNKNOWN", res.items[0].error)
        # The education form must never be reached for an unknown category.
        click_args = [c.args for c in page.click.call_args_list]
        self.assertNotIn(("text=Gastos de Educación",), click_args)
        self.assertNotIn(("input[value='Alta de Comprobante']",), click_args)

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright")
    def test_valid_education_item_saves_draft(self, mock_pw):
        page = mock.MagicMock()
        page.url = "https://siradig.example/radig/jsp/verMenuEmpleado.do"
        page.inner_text.return_value = "Período 2026"
        _save_answers(page, {"estado": "ok"})
        new_page_info = SimpleNamespace(value=page)
        context = mock.MagicMock()
        context.new_page.return_value = page
        page.expect_popup.return_value.__enter__.return_value = new_page_info
        browser = mock.MagicMock()
        browser.new_context.return_value = context
        session = mock.MagicMock()
        session.chromium.launch.return_value = browser
        mock_pw.return_value.__enter__.return_value = session

        item = _valid_invoice_dict(category="GASTOS_EDUCACION")
        res = self._make_automator().run_draft_upload(fiscal_year=2026, deductions=[item])

        self.assertTrue(res.success)
        self.assertEqual(res.saved_count, 1)
        self.assertEqual(res.failed_count, 0)
        self.assertEqual(res.items[0].status, "DRAFT_SAVED")
        page.click.assert_any_call("#btn_guardar", timeout=6000)
        page.goto.assert_any_call("https://siradig.example/radig/jsp/verGastosEducacion.do")
        page.fill.assert_any_call("#cmpFechaEmision", "15/03/2026")
        page.fill.assert_any_call("#cmpMontoFacturado", "145250,50")
        selected = dict(call.args for call in page.select_option.call_args_list)
        self.assertEqual((selected["#idTipoGasto"], selected["#mesDesde"], selected["#cmpTipo"]), ("1", "3", "6"))

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright")
    def test_dry_run_fills_without_saving(self, mock_pw):
        page = mock.MagicMock()
        page.url = "https://siradig.example/radig/jsp/verMenuEmpleado.do"
        page.inner_text.return_value = "Período 2026"
        page.expect_popup.return_value.__enter__.return_value = SimpleNamespace(value=page)
        browser = mock.MagicMock()
        browser.new_context.return_value.new_page.return_value = page
        mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = browser

        automator = SiRADIGAutomator(cuil="20780009188", clave_fiscal="secret123", slow_mo=0, dry_run=True)
        res = automator.run_draft_upload(fiscal_year=2026, deductions=[_valid_invoice_dict()])

        self.assertEqual(res.items[0].status, "DRY_RUN")
        self.assertNotIn(("#btn_guardar",), [c.args for c in page.click.call_args_list])

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright")
    def test_rejected_save_and_entries_already_in_draft(self, mock_pw):
        page = mock.MagicMock()
        page.url = "https://siradig.example/radig/jsp/verMenuEmpleado.do"
        page.inner_text.return_value = "Período 2026"
        page.expect_popup.return_value.__enter__.return_value = SimpleNamespace(value=page)
        page.eval_on_selector_all.return_value = [
            ["30117368544", "COLEGIO EJEMPLO", "Servicios", "PEREZ, MATEO", "Marzo", "145250.50", "", ""]
        ]
        _save_answers(page, {"estado": "error", "camposErrores": {"mesDesde": ["Período inconsistente"]}})
        browser = mock.MagicMock()
        browser.new_context.return_value.new_page.return_value = page
        mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = browser

        other = {**_valid_invoice_dict(), "receipt_number": 12999, "issue_date": "2026-04-10"}
        res = self._make_automator().run_draft_upload(2026, [_valid_invoice_dict(), other])

        self.assertEqual([i.status for i in res.items], ["ALREADY_IN_DRAFT", "FAILED"])
        self.assertIn("Período inconsistente", res.items[1].error)
        self.assertFalse(res.success)

    def test_medical_and_equipment_forms(self):
        from agente_arca.browser.siradig_automator import _fill_medical, _fill_work_equipment

        page = mock.MagicMock()
        page.url = "https://siradig.example/radig/jsp/verMenuDeducciones.do"
        _fill_medical(page, {**_valid_invoice_dict("MEDICO_PARAMEDICO"), "receipt_type": "FACTURA_C"})
        page.goto.assert_called_once_with("https://siradig.example/radig/jsp/verGastosMedicos.do")
        page.fill.assert_any_call("#cmpMontoReintegrado", "0,00")
        self.assertEqual(dict(c.args for c in page.select_option.call_args_list), {"#mesDesde": "3", "#cmpTipo": "11"})

        page = mock.MagicMock()
        page.url = "https://siradig.example/radig/jsp/verMenuDeducciones.do"
        _fill_work_equipment(page, _valid_invoice_dict("INDUMENTARIA_EQUIPAMIENTO"))
        page.goto.assert_called_once_with("https://siradig.example/radig/jsp/verGastosInduEquip.do")
        self.assertEqual(dict(c.args for c in page.select_option.call_args_list)["#idConcepto"], "2")

        with self.assertRaises(ValueError):
            _fill_medical(mock.MagicMock(), {**_valid_invoice_dict(), "receipt_type": "FACTURA_A"})

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright")
    def test_medical_entry_in_draft_is_matched_by_its_deductible_share(self, mock_pw):
        page = mock.MagicMock()
        page.url = "https://siradig.example/radig/jsp/verMenuEmpleado.do"
        page.inner_text.return_value = "Período 2026"
        page.expect_popup.return_value.__enter__.return_value = SimpleNamespace(value=page)
        page.eval_on_selector_all.return_value = [["30117368544", "CONSULTORIO", "Marzo", "58100.20", "", ""]]
        browser = mock.MagicMock()
        browser.new_context.return_value.new_page.return_value = page
        mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = browser

        res = self._make_automator().run_draft_upload(2026, [_valid_invoice_dict("MEDICO_PARAMEDICO")])
        self.assertEqual(res.items[0].status, "ALREADY_IN_DRAFT")

    def test_education_needs_the_family_member(self):
        from agente_arca.browser.siradig_automator import _fill_education

        with self.assertRaises(ValueError):
            _fill_education(mock.MagicMock(), {**_valid_invoice_dict(), "beneficiary_cuil": ""})

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright")
    def test_accepts_invoice_data_models_and_dicts(self, mock_pw):
        page = mock.MagicMock()
        page.url = "https://siradig.example/radig/jsp/verMenuEmpleado.do"
        page.inner_text.return_value = "Período 2026"
        _save_answers(page, {"estado": "ok"})
        new_page_info = SimpleNamespace(value=page)
        context = mock.MagicMock()
        context.new_page.return_value = page
        page.expect_popup.return_value.__enter__.return_value = new_page_info
        browser = mock.MagicMock()
        browser.new_context.return_value = context
        session = mock.MagicMock()
        session.chromium.launch.return_value = browser
        mock_pw.return_value.__enter__.return_value = session

        invoice_model = InvoiceData(
            vendor_cuit="30117368544",
            point_of_sale=4,
            receipt_number=12891,
            beneficiary_cuil="20517462706",
            issue_date="2026-03-15",
            total_amount=20000.00,
            receipt_type="FACTURA_B",
            suggested_category=SiRADIGCategory.GASTOS_EDUCACION,
        )
        res = self._make_automator().run_draft_upload(fiscal_year=2026, deductions=[invoice_model])

        self.assertTrue(res.success)
        self.assertEqual(res.saved_count, 1)
        self.assertEqual(res.items[0].invoice_id, "30117368544-0004-00012891")

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright")
    def test_unsupported_category_is_not_loaded_as_education(self, mock_pw):
        page = mock.MagicMock()
        page.inner_text.return_value = "Período 2026"
        context = mock.MagicMock()
        context.new_page.return_value = page
        page.expect_popup.return_value.__enter__.return_value = SimpleNamespace(value=page)
        browser = mock.MagicMock()
        browser.new_context.return_value = context
        mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = browser

        res = self._make_automator().run_draft_upload(2026, [_valid_invoice_dict(category="DONACIONES")])

        self.assertEqual(res.failed_count, 1)
        self.assertNotIn(("text=Gastos de Educación",), [c.args for c in page.click.call_args_list])

    @mock.patch("agente_arca.browser.siradig_automator.sync_playwright")
    def test_wrong_period_stops_before_loading(self, mock_pw):
        page = mock.MagicMock()
        page.inner_text.return_value = "Período 2025"
        page.expect_popup.return_value.__enter__.return_value = SimpleNamespace(value=page)
        context = mock.MagicMock()
        context.new_page.return_value = page
        browser = mock.MagicMock()
        browser.new_context.return_value = context
        mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = browser

        res = self._make_automator().run_draft_upload(2026, [_valid_invoice_dict()])

        self.assertFalse(res.success)
        self.assertIn("fiscal period 2026", res.error)
        self.assertNotIn(("#btn_carga",), [c.args for c in page.click.call_args_list])


class TestOpenDraftForm(unittest.TestCase):
    def test_draft_is_created_when_missing(self):
        from agente_arca.browser.siradig_session import open_draft_form

        page = mock.MagicMock()
        page.inner_text.return_value = "Período 2026"
        page.locator.return_value.is_visible.return_value = False
        open_draft_form(page, 2026)
        self.assertEqual([c.args[0] for c in page.click.call_args_list], ["#btn_nuevo_borrador", "#btn_carga"])

        page = mock.MagicMock()
        page.inner_text.return_value = "Período 2026"
        open_draft_form(page, 2026)
        self.assertEqual([c.args[0] for c in page.click.call_args_list], ["#btn_carga"])


if __name__ == "__main__":
    unittest.main()
