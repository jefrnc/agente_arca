import os
import tempfile
import unittest
from unittest import mock

from agente_arca import history
from agente_arca.parser.f572_parser import parse_f572_pdf_text

F572_TEXT = """\
RÉGIMEN DE RETENCIONES
4ta. CATEGORÍA F.572 Web
Carácter de la presentación:
RECTIFICATIVACUIT: 20780009188
Apellido y Nombre: PEREZ, JUAN
Agente de Retención: 30200798909 - EMPLEADOR EJEMPLO S.A.
Apellido y Nombre Fecha Nac. Parentesco
CUIT 27042489943GOMEZ, ANA 01/08/1990 CónyugeEnero - Junio 100%
CUIL 20517462706PEREZ, MATEO 12/04/2008 Hijo/a menor de 18 añosEnero - Diciembre y próx. períodos hasta
12/04/2026
100%
3 - Deducciones y desgravaciones
Gastos de Educación $ 300.000,50
30117368544 - COLEGIO EJEMPLO S.R.L. 300.000,50Subtotal:    $
Febrero 100.000,00$
Marzo 100.000,00$
Abril 100.000,50$
Servicios con fines educativos - Familiar: CUIL 20517462706 - PEREZ, MATEO - Hijo/a menor de 18 años (100%)
Deducciones y desgravaciones $ (continuación)390.000,50
Alquiler de Inmuebles destinados a casa habitación $ 80.000,00
20123456786 - LOCADOR EJEMPLO
(SUCESION) 80.000,00Subtotal:    $
Enero - Febrero 80.000,00$2 x  $ 40.000,00
Donaciones $ 10.000,00
30711234566 - FUNDACION EJEMPLO 10.000,00Subtotal:    $
Mayo 10.000,00$
4 - Otras Retenciones, Percepciones y Pagos a Cuenta
Pago a Cuenta - Per. Tarjetas p. Compras en el Ext. - RG 5617/2024 $ 500,00
30500001735 - BANCO EJEMPLO S. A. 500,00Subtotal:    $
Junio 1.500,00$
Julio -1.000,00$
Pág. 1 de 1
Período 2025
31/03/2026
"""


class TestF572Text(unittest.TestCase):
    def setUp(self):
        self.form = parse_f572_pdf_text(F572_TEXT)

    def test_header(self):
        self.assertEqual(self.form.taxpayer_cuit, "20780009188")
        self.assertEqual(self.form.taxpayer_name, "PEREZ, JUAN")
        self.assertEqual(self.form.fiscal_year, 2025)
        self.assertEqual(self.form.presentation_type, "RECTIFICATIVA")
        self.assertEqual(self.form.presentation_date, "2026-03-31")
        self.assertEqual((self.form.employer_cuit, self.form.employer_name), ("30200798909", "EMPLEADOR EJEMPLO S.A."))

    def test_dependents(self):
        spouse, child = self.form.dependents
        self.assertEqual((spouse.relationship, spouse.period, spouse.valid_until), ("Cónyuge", "Enero - Junio", ""))
        self.assertEqual((child.first_name, child.last_name, child.birth_date), ("MATEO", "PEREZ", "2008-04-12"))
        self.assertEqual(
            (child.period, child.valid_until, child.percentage),
            ("Enero - Diciembre y próx. períodos", "2026-04-12", 100),
        )

    def test_amounts_follow_their_concept(self):
        self.assertEqual(self.form.warnings, [])
        self.assertEqual(len(self.form.loaded_invoices), 8)
        education = [i for i in self.form.loaded_invoices if i.category == "GASTOS_EDUCACION"]
        self.assertEqual([i.month for i in education], [2, 3, 4])
        self.assertTrue(all(i.dependent_cuit == "20517462706" for i in education))
        rent = [i for i in self.form.loaded_invoices if i.category == "ALQUILER_HABITACION"]
        self.assertEqual([(i.month, i.total_amount) for i in rent], [(1, 40000.0), (2, 40000.0)])
        self.assertEqual(rent[0].vendor_name, "LOCADOR EJEMPLO (SUCESION)")
        payments = [i for i in self.form.loaded_invoices if i.section == "PAYMENT_ON_ACCOUNT"]
        self.assertEqual(sum(i.total_amount for i in payments), 500.0)

    def test_mismatch_with_printed_total_is_reported(self):
        form = parse_f572_pdf_text(F572_TEXT.replace("Mayo 10.000,00$", "Mayo 9.000,00$"))
        self.assertEqual(len(form.warnings), 1)
        self.assertIn("Donaciones", form.warnings[0])


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"HISTORY_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.form = parse_f572_pdf_text(F572_TEXT)

    def test_save_and_load(self):
        history.save_year(self.form, pdf=b"%PDF-sample")
        self.assertEqual(history.list_years(), [2025])
        loaded = history.load_year(2025)
        self.assertEqual(loaded.concept_totals, self.form.concept_totals)
        self.assertEqual(loaded.source_pdf, "F572_2025.pdf")
        with self.assertRaises(ValueError):
            history.load_year(2019)

    def test_plan_next_year(self):
        plan = history.plan_next_year(self.form)
        self.assertEqual(plan["for_fiscal_year"], 2026)
        recurring = plan["recurring"]
        self.assertEqual([r["vendor_cuit"] for r in recurring], ["30117368544"])
        self.assertEqual(recurring[0]["dependents"], ["20517462706"])
        self.assertIn("Donaciones", plan["one_off_concepts"])
        spouse, child = plan["dependents"]
        self.assertTrue(any("Enero - Junio" in note for note in spouse["review"]))
        self.assertTrue(any("Turns 18" in note for note in child["review"]))
        self.assertTrue(any("2026-04-12" in note for note in child["review"]))

    def test_compare_years(self):
        other = parse_f572_pdf_text(
            F572_TEXT.replace("Período 2025", "Período 2026")
            .replace("Donaciones $ 10.000,00", "Donaciones $ 25.000,00")
            .replace("Mayo 10.000,00$", "Mayo 25.000,00$")
            .replace("CUIT 27042489943GOMEZ, ANA 01/08/1990 CónyugeEnero - Junio 100%\n", "")
        )
        diff = history.compare_years(self.form, other)
        self.assertEqual(diff["concept_totals"]["Donaciones"]["difference"], 15000.0)
        self.assertEqual(diff["dependents_removed"], ["ANA GOMEZ"])
        self.assertEqual(diff["vendors_only_in_other"], [])


if __name__ == "__main__":
    unittest.main()
