"""Testes de model_lifecycle.py (só biblioteca padrão: python -m unittest)."""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import model_lifecycle as ml

TODAY = dt.date(2026, 12, 10)
SOURCE = "https://developers.openai.com/api/docs/deprecations"

CATALOG = """{
  "providers": [
    {
      "name": "OpenAI",
      "displayName": "OpenAI",
      "base_model_name": "openai",
      "credentials_needed": {
        "api_key": {
          "type": "string"
        }
      },
      "models": [
        {
          "displayName": "GPT-4o",
          "submodels": [
            "gpt-4o",
            "gpt-4o-2024-05-13"
          ],
          "input_cost_per_token": 0.0000025,
          "status": "active"
        },
        {
          "displayName": "GPT-5",
          "submodels": [
            "gpt-5"
          ],
          "status": "active"
        }
      ]
    }
  ]
}
"""


def lifecycle(**extra: str) -> dict:
    return {"state": "deprecated", "source_url": SOURCE, "checked_at": "2026-12-10", **extra}


class LifecycleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "models.json"
        self.path.write_text(CATALOG, encoding="utf-8")

    def tearDown(self) -> None:
        self.dir.cleanup()

    def models(self) -> list[dict]:
        return json.loads(self.path.read_text(encoding="utf-8"))["providers"][0]["models"]

    def test_schema_errors(self) -> None:
        self.assertEqual(ml.lifecycle_errors(lifecycle(shutdown_date="2027-01-14")), [])
        errors = ml.lifecycle_errors({"state": "gone", "shutdown_date": "14/01/2027", "x": 1})
        self.assertIn("campo desconhecido: x", errors)
        self.assertIn("shutdown_date precisa ser uma data AAAA-MM-DD", errors)
        self.assertIn("source_url é obrigatório", errors)
        self.assertTrue(any(e.startswith("state precisa") for e in errors))
        self.assertIn(
            "state redirected precisa de redirects_to",
            ml.lifecycle_errors({**lifecycle(), "state": "redirected"}),
        )

    def test_set_splits_group_and_keeps_formatting(self) -> None:
        ml.set_lifecycle(
            str(self.path),
            "openai",
            ["gpt-4o-2024-05-13"],
            {**lifecycle(), "state": "shutdown", "shutdown_date": "2026-10-23"},
            TODAY,
            display_name="GPT-4o (2024-05-13)",
        )
        text = self.path.read_text(encoding="utf-8")
        # Números e indentação do arquivo ficam como estavam.
        self.assertIn('"input_cost_per_token": 0.0000025,', text)
        self.assertIn('\n          "lifecycle": {\n            "state": "shutdown",', text)
        first, split, second = self.models()
        self.assertEqual(first["submodels"], ["gpt-4o"])
        self.assertNotIn("lifecycle", first)
        self.assertEqual(split["displayName"], "GPT-4o (2024-05-13)")
        self.assertEqual(split["status"], "inactive")
        self.assertEqual(second["displayName"], "GPT-5")

    def test_set_updates_and_removes(self) -> None:
        ml.set_lifecycle(str(self.path), "openai", ["gpt-5"], lifecycle(shutdown_date="2026-12-11"), TODAY)
        ml.set_lifecycle(str(self.path), "openai", ["gpt-5"], lifecycle(shutdown_date="2026-12-20"), TODAY)
        gpt5 = self.models()[1]
        self.assertEqual(gpt5["lifecycle"]["shutdown_date"], "2026-12-20")
        self.assertEqual(gpt5["status"], "active")
        ml.set_lifecycle(str(self.path), "openai", ["gpt-5"], None, TODAY)
        self.assertNotIn("lifecycle", self.models()[1])
        self.assertEqual(self.path.read_text(encoding="utf-8"), CATALOG)

    def test_check_flags_expired_model_still_active(self) -> None:
        ml.set_lifecycle(str(self.path), "openai", ["gpt-5"], lifecycle(shutdown_date="2026-12-11"), TODAY)
        self.assertEqual([f.level for f in ml.check_file(str(self.path), TODAY, None)], ["warning"])
        later = [f.level for f in ml.check_file(str(self.path), dt.date(2026, 12, 11), None)]
        self.assertIn("error", later)

    def test_unknown_submodel_is_rejected(self) -> None:
        with self.assertRaises(SystemExit):
            ml.set_lifecycle(str(self.path), "openai", ["gpt-9"], lifecycle(shutdown_date="2027-01-01"), TODAY)

    def test_discover_lists_only_models_outside_the_catalog(self) -> None:
        litellm = {
            "gpt-4o": {"litellm_provider": "openai", "mode": "chat", "input_cost_per_token": 1},
            "gpt-7": {"litellm_provider": "openai", "mode": "chat", "input_cost_per_token": 1},
            "gpt-old": {
                "litellm_provider": "openai",
                "mode": "chat",
                "input_cost_per_token": 1,
                "deprecation_date": "2026-01-01",
            },
            "text-embedding-9": {"litellm_provider": "openai", "mode": "embedding", "input_cost_per_token": 1},
        }
        names = [c["submodel"] for c in ml.discover([str(self.path)], litellm, {"openai"})]
        self.assertEqual(names, ["gpt-7"])


if __name__ == "__main__":
    unittest.main()
