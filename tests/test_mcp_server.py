import asyncio
import unittest

try:
    from agente_arca import mcp_server
except ImportError:
    mcp_server = None

from agente_arca.models.invoice import InvoiceData, SiRADIGCategory

INVOICE = InvoiceData(
    vendor_cuit="30711234566",
    point_of_sale=4,
    receipt_number=12890,
    issue_date="2026-03-15",
    total_amount=50000.00,
    suggested_category=SiRADIGCategory.GASTOS_EDUCACION,
)


@unittest.skipIf(mcp_server is None, "mcp SDK not installed")
class TestMCPServer(unittest.TestCase):
    def test_tools_are_registered_with_typed_schemas(self):
        tools = {t.name: t for t in asyncio.run(mcp_server.server.list_tools())}
        self.assertEqual(
            set(tools),
            {
                "parse_and_extract_invoice",
                "validate_deduction_eligibility",
                "compute_deductions_engine",
                "compute_annual_summary",
                "generate_siradig_payload",
                "list_deduction_categories",
                "list_fiscal_history",
                "get_fiscal_year_form",
                "plan_next_fiscal_year",
                "compare_fiscal_years",
                "check_dependent_eligibility",
                "add_dependent_to_draft",
            },
        )
        schema = tools["compute_deductions_engine"].input_schema
        self.assertIn("invoice", schema["required"])
        self.assertIn("InvoiceData", schema["$defs"])

    def test_compute_tools(self):
        single = mcp_server.compute_deductions_engine(INVOICE, fiscal_year=2026)
        self.assertEqual(single.computable_deduction, 50000.00)
        summary = mcp_server.compute_annual_summary([INVOICE, INVOICE], fiscal_year=2026)
        self.assertEqual(summary.total_computable_deductions, 100000.00)

    def test_parse_requires_input(self):
        with self.assertRaises(mcp_server.ToolError):
            mcp_server.parse_and_extract_invoice()
        parsed = mcp_server.parse_and_extract_invoice(raw_text="FACTURA C\nCUIT: 30-71123456-6\nImporte Total: $ 1.500")
        self.assertEqual(parsed.invoice.total_amount, 1500.00)

    def test_categories_listing(self):
        categories = {c["code"]: c for c in mcp_server.list_deduction_categories(2026)}
        self.assertNotIn("UNKNOWN", categories)
        self.assertEqual(categories["MEDICO_PARAMEDICO"]["rate"], 0.40)

    def test_history_tools(self):
        import os
        import tempfile
        from unittest import mock

        from agente_arca import history
        from agente_arca.parser.f572_parser import parse_f572_pdf_text
        from tests.test_history import F572_TEXT

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HISTORY_DIR": tmp}):
            with self.assertRaises(mcp_server.ToolError):
                mcp_server.plan_next_fiscal_year()
            history.save_year(parse_f572_pdf_text(F572_TEXT))
            self.assertEqual([y["fiscal_year"] for y in mcp_server.list_fiscal_history()], [2025])
            self.assertEqual(mcp_server.get_fiscal_year_form(2025).employer_cuit, "30200798909")
            self.assertEqual(mcp_server.plan_next_fiscal_year()["for_fiscal_year"], 2026)


if __name__ == "__main__":
    unittest.main()
