import os
import tempfile
import unittest
from unittest import mock

from agente_arca.settings import get_settings


class TestSettings(unittest.TestCase):
    def test_reads_env_file_on_every_call(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True):
            env_path = os.path.join(tmp, ".env")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write("TAXPAYER_CUIT=20123456786\nFISCAL_YEAR=2025\nDEPENDENT_1_CUIT=20551234569\n")
            first = get_settings(env_path)
            self.assertEqual(first.fiscal_year, 2025)
            self.assertEqual([d.cuit for d in first.dependents], ["20551234569"])
            self.assertIsNone(first.annual_net_income)

            with open(env_path, "a", encoding="utf-8") as f:
                f.write("DEPENDENT_2_CUIT=27042489943\nTAXPAYER_ANNUAL_NET_INCOME=40000000\n")
            second = get_settings(env_path)
            self.assertEqual(len(second.dependents), 2)
            self.assertEqual(second.annual_net_income, 40000000.0)


if __name__ == "__main__":
    unittest.main()
