import unittest

from agente_arca.engine.deduction_calculator import (
    compute_batch_deductions,
    compute_deduction,
    generate_siradig_payload,
)
from agente_arca.engine.fiscal_parameters import get_fiscal_caps
from agente_arca.models.deduction import FiscalYearCaps

CAPS = FiscalYearCaps(fiscal_year=2026, mni_anual=5000000.00, seguros_anual=700000.00)


def invoice(amount: float, category: str, number: int = 1, **extra) -> dict:
    return {
        "vendor_cuit": "30711234566",
        "point_of_sale": 4,
        "receipt_number": number,
        "issue_date": "2026-03-15",
        "total_amount": amount,
        "suggested_category": category,
        **extra,
    }


class TestComputeDeduction(unittest.TestCase):
    def test_education_cap_is_40_percent_of_mni(self):
        res = compute_deduction(invoice(100000, "GASTOS_EDUCACION"), custom_caps=CAPS)
        self.assertEqual(res.applied_annual_cap, 2000000.00)
        self.assertEqual(res.computable_deduction, 100000.00)
        self.assertFalse(res.cap_exceeded)

    def test_cap_applies_to_the_remainder_of_the_year(self):
        res = compute_deduction(
            invoice(120000, "GASTOS_EDUCACION"), cumulative_category_total=1950000.00, custom_caps=CAPS
        )
        self.assertEqual(res.computable_deduction, 50000.00)
        self.assertTrue(res.cap_exceeded)
        self.assertEqual(len(res.warnings), 1)

    def test_medical_rate_and_reimbursement(self):
        res = compute_deduction(invoice(50000, "MEDICO_PARAMEDICO", reimbursed_amount=10000), custom_caps=CAPS)
        self.assertEqual(res.net_out_of_pocket, 40000.00)
        self.assertEqual(res.deductible_rate, 0.40)
        self.assertEqual(res.computable_deduction, 16000.00)

    def test_net_income_cap_needs_the_net_income(self):
        inv = invoice(3000000, "CUOTA_MEDICO_ASSIST")
        unknown = compute_deduction(inv, custom_caps=CAPS)
        self.assertIsNone(unknown.applied_annual_cap)
        self.assertTrue(unknown.requires_employer_cap_check)
        self.assertEqual(unknown.computable_deduction, 3000000.00)

        known = compute_deduction(inv, annual_net_income=40000000.00, custom_caps=CAPS)
        self.assertEqual(known.applied_annual_cap, 2000000.00)
        self.assertEqual(known.computable_deduction, 2000000.00)
        self.assertFalse(known.requires_employer_cap_check)

    def test_fixed_and_insurance_caps(self):
        self.assertEqual(
            compute_deduction(invoice(500000, "INTERES_HIPOTECARIO"), custom_caps=CAPS).computable_deduction, 20000.00
        )
        self.assertEqual(
            compute_deduction(invoice(500000, "GASTOS_SEPELIO"), custom_caps=CAPS).computable_deduction, 996.23
        )
        self.assertEqual(
            compute_deduction(invoice(900000, "SEGUROS_VIDA_RETIRO"), custom_caps=CAPS).computable_deduction, 700000.00
        )

    def test_explicit_category_overrides_the_suggested_one(self):
        res = compute_deduction(invoice(1000, "UNKNOWN"), "ALQUILER_HABITACION", custom_caps=CAPS)
        self.assertEqual(res.computable_deduction, 400.00)

    def test_unknown_or_invalid_category_is_rejected(self):
        with self.assertRaises(ValueError):
            compute_deduction(invoice(1000, "UNKNOWN"), custom_caps=CAPS)
        with self.assertRaises(ValueError):
            compute_deduction(invoice(1000, "GASTOS_EDUCACION"), "NO_EXISTE", custom_caps=CAPS)

    def test_credit_note_subtracts(self):
        res = compute_deduction(invoice(30000, "GASTOS_EDUCACION", receipt_type="NOTA_DE_CREDITO_B"), custom_caps=CAPS)
        self.assertEqual(res.computable_deduction, -30000.00)


class TestBatch(unittest.TestCase):
    def test_totals_and_breakdown(self):
        summary = compute_batch_deductions(
            [
                invoice(100000, "GASTOS_EDUCACION", 1),
                invoice(50000, "MEDICO_PARAMEDICO", 2, reimbursed_amount=10000),
                invoice(20000, "GASTOS_EDUCACION", 3),
                invoice(20000, "GASTOS_EDUCACION", 4, receipt_type="NOTA_DE_CREDITO_B"),
            ],
            custom_caps=CAPS,
        )
        self.assertEqual(summary.total_invoices_evaluated, 4)
        self.assertEqual(summary.total_gross_amount, 150000.00)
        self.assertEqual(summary.total_reimbursed_amount, 10000.00)
        self.assertEqual(summary.total_computable_deductions, 116000.00)
        self.assertEqual(summary.category_breakdown["GASTOS_EDUCACION"].count, 3)
        self.assertEqual(summary.category_breakdown["GASTOS_EDUCACION"].computable_total, 100000.00)
        self.assertEqual(summary.category_breakdown["MEDICO_PARAMEDICO"].computable_total, 16000.00)

    def test_cap_accumulates_across_invoices(self):
        summary = compute_batch_deductions(
            [invoice(1900000, "GASTOS_EDUCACION", 1), invoice(500000, "GASTOS_EDUCACION", 2)], custom_caps=CAPS
        )
        self.assertEqual(summary.total_computable_deductions, 2000000.00)
        self.assertEqual(summary.category_breakdown["GASTOS_EDUCACION"].cap_limit, 2000000.00)
        self.assertEqual(len(summary.warnings), 1)

    def test_payload(self):
        payload = generate_siradig_payload("20-12345678-9", 2026, [invoice(45000, "GASTOS_EDUCACION", 12890)])
        self.assertEqual(payload["taxpayer_cuit"], "20123456789")
        self.assertEqual(payload["presentation_type"], "DRAFT")
        self.assertEqual(payload["deductions"][0]["siradig_code"], "GASTOS_EDUCACION")
        self.assertEqual(payload["deductions"][0]["computable_deduction"], 45000.00)


class TestFiscalParameters(unittest.TestCase):
    def test_published_values(self):
        self.assertEqual(get_fiscal_caps(2025).mni_anual, 4507505.52)
        self.assertEqual(get_fiscal_caps(2026).mni_anual, 6019671.36)
        self.assertEqual(get_fiscal_caps(2026).seguros_anual, 753472.14)

    def test_unknown_year_is_an_error(self):
        with self.assertRaises(ValueError):
            get_fiscal_caps(2019)


if __name__ == "__main__":
    unittest.main()
