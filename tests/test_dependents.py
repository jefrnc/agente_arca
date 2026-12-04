import unittest
from unittest import mock

from agente_arca.browser import siradig_dependents
from agente_arca.engine.dependents import check_dependent
from agente_arca.models.dependent import DependentRequest, Relationship
from agente_arca.models.f572 import DependentModel

SPOUSE = "27042489943"
CHILD = "20517462706"
OTHER_PARENT = "20780009188"


def spouse(**overrides) -> DependentRequest:
    fields = {
        "document_number": SPOUSE,
        "relationship": Relationship.CONYUGE,
        "union_date": "2015-03-14",
        "month_from": 4,
    }
    return DependentRequest(**{**fields, **overrides})


class TestCheckDependent(unittest.TestCase):
    def test_spouse_is_prorated_by_months(self):
        check = check_dependent(spouse(annual_income=1_500_000), 2026)
        self.assertTrue(check.eligible)
        self.assertEqual(check.months, 9)
        self.assertEqual(check.annual_deduction, 5669323.06)
        self.assertEqual(check.estimated_deduction, round(5669323.06 * 9 / 12, 2))

    def test_income_over_the_limit_is_rejected(self):
        check = check_dependent(spouse(annual_income=6_100_000), 2026)
        self.assertFalse(check.eligible)
        self.assertIn("exceeds", check.errors[0])
        self.assertEqual(check.estimated_deduction, 0.0)

    def test_income_close_to_the_limit_warns(self):
        check = check_dependent(spouse(annual_income=5_900_000), 2026)
        self.assertTrue(check.eligible)
        self.assertTrue(any("10%" in w for w in check.warnings))

    def test_already_registered_and_second_partner(self):
        same = DependentModel(cuit=SPOUSE, first_name="ANA", last_name="GOMEZ", relationship="Cónyuge")
        self.assertFalse(check_dependent(spouse(), 2026, [same]).eligible)
        other = DependentModel(cuit=OTHER_PARENT, first_name="X", last_name="Y", relationship="Cónyuge")
        errors = check_dependent(spouse(), 2026, [other]).errors
        self.assertEqual(errors, ["A spouse or partner is already registered."])

    def test_partner_needs_union_date(self):
        check = check_dependent(spouse(union_date=""), 2026)
        self.assertEqual(check.errors, ["Marriage or union date is required for a spouse or partner."])

    def test_non_resident_and_invalid_document(self):
        check = check_dependent(spouse(resident=False, document_number="27042489940"), 2026)
        self.assertEqual(len(check.errors), 2)

    def test_child_rules(self):
        child = DependentRequest(document_number=CHILD, relationship=Relationship.HIJO_MENOR, birth_date="2015-06-01")
        check = check_dependent(child, 2026)
        self.assertTrue(check.eligible)
        self.assertEqual(check.estimated_deduction, 2859060.31)

        adult = child.model_copy(update={"birth_date": "2007-01-01"})
        self.assertFalse(check_dependent(adult, 2026).eligible)

        half = child.model_copy(update={"percentage": 50})
        self.assertIn("other parent", check_dependent(half, 2026).errors[0])
        half = half.model_copy(update={"other_parent_cuit": OTHER_PARENT})
        self.assertEqual(check_dependent(half, 2026).estimated_deduction, round(2859060.31 / 2, 2))

    def test_request_validation(self):
        with self.assertRaises(ValueError):
            spouse(month_from=8, month_to=3)
        with self.assertRaises(ValueError):
            spouse(percentage=70)


class TestDependentForm(unittest.TestCase):
    def page(self):
        page = mock.MagicMock()
        page.input_value.side_effect = lambda selector: {"#apellido": "GOMEZ", "#nombre": "ANA"}[selector]
        return page

    def test_spouse_with_income(self):
        page = self.page()
        person = siradig_dependents.fill_dependent_form(page, spouse(annual_income=1500000.5))
        self.assertEqual(person, "GOMEZ, ANA")
        page.fill.assert_any_call("#numeroDoc", SPOUSE)
        page.fill.assert_any_call("#fechaCasamiento", "14/03/2015")
        page.fill.assert_any_call("#montoIngresos", "1500000,50")
        selected = dict(call.args for call in page.select_option.call_args_list)
        self.assertEqual(selected["#idTipoDoc"], "86")
        self.assertEqual(selected["#idParentesco"], "1")
        self.assertEqual(selected["#ingresos"], "S")
        self.assertEqual((selected["#mesDesde"], selected["#mesHasta"]), ("4", "12"))
        self.assertNotIn("#porcentajeDed", selected)
        page.set_checked.assert_called_once_with("#proximosPeriodos", True)

    def test_child_at_half(self):
        page = self.page()
        child = DependentRequest(
            document_number=CHILD,
            relationship=Relationship.HIJO_MENOR,
            percentage=50,
            other_parent_cuit=OTHER_PARENT,
        )
        siradig_dependents.fill_dependent_form(page, child)
        selected = dict(call.args for call in page.select_option.call_args_list)
        self.assertEqual(
            (selected["#idParentesco"], selected["#porcentajeDed"], selected["#ingresos"]), ("3", "50", "N")
        )
        page.fill.assert_any_call("#cuitOtroDed", OTHER_PARENT)

    def test_unknown_document(self):
        page = self.page()
        page.wait_for_function.side_effect = TimeoutError()
        with self.assertRaises(RuntimeError):
            siradig_dependents.fill_dependent_form(page, spouse())

    def test_observation_is_not_confirmed(self):
        page = mock.MagicMock()
        page.expect_response.return_value.__enter__.return_value.value.json.return_value = {
            "estado": "error",
            "mensajeError": "Se detectaron posibles inconsistencias en los datos enviados",
            "camposObservaciones": {"numeroDoc": ["La persona se encuentra registrada en el Monotributo"]},
        }
        with self.assertRaises(RuntimeError) as raised:
            siradig_dependents.session.save_form(page)
        self.assertIn("Monotributo", str(raised.exception))
        page.click.assert_called_once()

        answer = page.expect_response.return_value.__enter__.return_value.value.json
        observed = answer.return_value
        answer.side_effect = [observed, {"estado": "ok"}]
        page.click.reset_mock()
        confirmed = siradig_dependents.session.save_form(page, accept_observations=True)
        self.assertEqual(page.click.call_count, 2)
        self.assertIn("Monotributo", confirmed[0])

    @mock.patch.object(siradig_dependents.session, "sync_playwright", mock.MagicMock())
    def test_missing_credentials(self):
        with self.assertRaises(RuntimeError):
            siradig_dependents.add_dependent("", "", spouse(), 2026)


if __name__ == "__main__":
    unittest.main()
