import unittest

from agente_arca.models.f572 import DependentModel
from agente_arca.models.invoice import InvoiceData, ReceiptType, SiRADIGCategory
from agente_arca.validator.legal_validator import validate_cuit, validate_invoice_detailed


class TestLegalValidator(unittest.TestCase):
    def test_cuit_modulo_11_all_prefixes(self):
        # Valid Argentine CUITs with prefixes: 20, 23, 24, 27, 30, 33, 34
        valid_cuits = [
            "20123456786",  # 20
            "27123456780",  # 27
            "30711234566",  # 30
            "33611969959",  # 33
            "23123456785",  # 23
            "24123456781",  # 24
        ]
        for cuit in valid_cuits:
            self.assertTrue(validate_cuit(cuit), f"Expected valid CUIT: {cuit}")

        # Invalid CUITs
        invalid_cuits = [
            "12345678901",  # Invalid prefix 12
            "20123456789",  # Wrong checksum
            "30711234560",  # Wrong checksum
            "abc12345678",  # Non-numeric
            "20123",  # Too short
        ]
        for cuit in invalid_cuits:
            self.assertFalse(validate_cuit(cuit), f"Expected invalid CUIT: {cuit}")

    def test_education_dependent_age_limit(self):
        # Beneficiary older than 24 years old (using valid CUIT 20456789014)
        invoice = InvoiceData(
            vendor_cuit="30711234566",
            receipt_type=ReceiptType.FACTURA_B,
            point_of_sale=1,
            receipt_number=100,
            issue_date="2026-05-10",
            total_amount=50000.0,
            beneficiary_cuil="20456789014",
            suggested_category=SiRADIGCategory.GASTOS_EDUCACION,
        )
        dependents = [
            DependentModel(
                first_name="Adult",
                last_name="Child",
                cuit="20456789014",
                birth_date="1998-01-01",  # Age 28 in 2026 (> 24)
            )
        ]
        res = validate_invoice_detailed(invoice, dependents, 2026)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("24" in err for err in res.errors))

    def test_unregistered_beneficiary_fails(self):
        invoice = InvoiceData(
            vendor_cuit="30711234566",
            receipt_type=ReceiptType.FACTURA_B,
            point_of_sale=1,
            receipt_number=100,
            issue_date="2026-05-10",
            total_amount=50000.0,
            beneficiary_cuil="20123456786",  # Not in dependents
            suggested_category=SiRADIGCategory.GASTOS_EDUCACION,
        )
        dependents = [
            DependentModel(first_name="Mateo", last_name="Perez", cuit="20551234569", birth_date="2018-04-12")
        ]
        res = validate_invoice_detailed(invoice, dependents, 2026)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("not registered" in err.lower() for err in res.errors))

    def _invoice(self, **overrides) -> InvoiceData:
        data = {
            "vendor_cuit": "30711234566",
            "point_of_sale": 1,
            "receipt_number": 100,
            "issue_date": "2026-05-10",
            "total_amount": 50000.0,
            "suggested_category": SiRADIGCategory.MEDICO_PARAMEDICO,
        }
        return InvoiceData(**{**data, **overrides})

    def test_taxpayer_own_expense_is_valid(self):
        dependents = [DependentModel(cuit="20551234569", birth_date="2018-04-12")]
        res = validate_invoice_detailed(
            self._invoice(beneficiary_cuil="20123456786"), dependents, 2026, taxpayer_cuit="20-12345678-6"
        )
        self.assertTrue(res.is_valid, res.errors)

    def test_unknown_category_is_rejected(self):
        res = validate_invoice_detailed(self._invoice(suggested_category=SiRADIGCategory.UNKNOWN), [], 2026)
        self.assertFalse(res.is_valid)
        self.assertEqual([d.error_code for d in res.details if d.severity == "ERROR"], ["UNKNOWN_CATEGORY"])

    def test_education_requires_a_dependent(self):
        own = self._invoice(suggested_category=SiRADIGCategory.GASTOS_EDUCACION, beneficiary_cuil="20123456786")
        self.assertFalse(validate_invoice_detailed(own, [], 2026, taxpayer_cuit="20123456786").is_valid)
        missing = self._invoice(suggested_category=SiRADIGCategory.GASTOS_EDUCACION)
        res = validate_invoice_detailed(missing, [], 2026)
        self.assertTrue(res.is_valid)
        self.assertEqual(len(res.warnings), 2)

    def test_verifier_digit_ten_is_invalid(self):
        self.assertFalse(validate_cuit("20100000059"))
        self.assertFalse(validate_cuit("20100000050"))


if __name__ == "__main__":
    unittest.main()
