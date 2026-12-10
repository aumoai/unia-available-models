"""Testes de model_lifecycle.py (só biblioteca padrão: python -m unittest)."""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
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
        litellm["gpt-7-preview"] = {"litellm_provider": "openai", "mode": "chat", "input_cost_per_token": 1}
        names = [c["submodel"] for c in ml.discover([str(self.path)], litellm, {"openai"})]
        self.assertEqual(names, ["gpt-7"])
        unstable = ml.discover([str(self.path)], litellm, {"openai"}, include_unstable=True)
        self.assertEqual([c["submodel"] for c in unstable], ["gpt-7", "gpt-7-preview"])


    def test_add_appends_group_with_litellm_data(self) -> None:
        entry = {
            "litellm_provider": "openai",
            "mode": "chat",
            "input_cost_per_token": 2e-06,
            "output_cost_per_token": 1e-05,
            "cache_read_input_token_cost": 2e-07,
            "max_input_tokens": 1050000,
            "max_output_tokens": 128000,
            "supports_function_calling": True,
            "supports_vision": True,
        }
        model = ml.model_from_litellm("GPT 7", ["gpt-7"], entry)
        self.assertEqual(
            list(model),
            [
                "displayName",
                "submodels",
                "max_input_tokens",
                "max_output_tokens",
                "input_cost_per_token",
                "output_cost_per_token",
                "cache_read_input_token_cost",
                "supports_function_calling",
                "supports_vision",
                "status",
            ],
        )
        ml.add_model(str(self.path), "openai", model)
        text = self.path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(CATALOG.split('"status": "active"\n        }\n      ]')[0]))
        self.assertEqual([m["displayName"] for m in self.models()], ["GPT-4o", "GPT-5", "GPT 7"])
        self.assertIn('\n        {\n          "displayName": "GPT 7",', text)
        with self.assertRaises(SystemExit):
            ml.add_model(str(self.path), "openai", model)

    def test_add_requires_price_and_limits(self) -> None:
        with self.assertRaises(SystemExit):
            ml.model_from_litellm("X", ["x"], {"input_cost_per_token": 1e-06})


class ProposePrTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        for name in ("model_lifecycle.py", "validate_litellm_prices.py", "propose_pr.py"):
            (self.root / name).write_text(Path(name).read_text(encoding="utf-8"), encoding="utf-8")
        (self.root / "models.json").write_text(CATALOG, encoding="utf-8")
        for name in ("models_aws.json", "models_bees.json"):
            (self.root / name).write_text('{\n  "providers": []\n}\n', encoding="utf-8")
        git = ["git", "-C", str(self.root)]
        subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
        subprocess.run([*git, "remote", "add", "origin", "https://github.com/aumoai/unia-available-models.git"], check=True)
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run(
            [*git, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"], check=True
        )
        (self.root / "body.md").write_text("corpo", encoding="utf-8")

    def tearDown(self) -> None:
        self.dir.cleanup()

    def propose(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "propose_pr.py", "--title", "t", "--body-file", "body.md"],
            cwd=self.root,
            capture_output=True,
            text=True,
            env={**os.environ, "GITHUB_TOKEN": "token-de-teste"},
        )

    def test_without_changes_does_nothing(self) -> None:
        result = self.propose()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("nada a propor", result.stdout)

    def test_refuses_when_check_fails(self) -> None:
        # Desligado no passado mas ainda active: o check falha e nada é enviado.
        ml.set_lifecycle(
            str(self.root / "models.json"),
            "openai",
            ["gpt-5"],
            lifecycle(shutdown_date="2027-01-01"),
            TODAY,
        )
        text = (self.root / "models.json").read_text(encoding="utf-8")
        (self.root / "models.json").write_text(text.replace("2027-01-01", "2020-01-01"), encoding="utf-8")
        result = self.propose()
        self.assertEqual(result.returncode, 1)
        branches = subprocess.run(
            ["git", "-C", str(self.root), "branch", "--list"], capture_output=True, text=True
        ).stdout
        self.assertNotIn("agente/catalogo-modelos", branches)


    def test_pushes_branch_and_opens_then_updates_the_pr(self) -> None:
        import http.server
        import threading

        calls: list[tuple[str, str, dict]] = []
        state = {"open": []}

        class FakeGitHub(http.server.BaseHTTPRequestHandler):
            def _reply(self, payload: object) -> None:
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def _read(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(length) or b"{}")

            def do_GET(self) -> None:  # noqa: N802
                calls.append(("GET", self.path, {}))
                self._reply(state["open"])

            def do_POST(self) -> None:  # noqa: N802
                calls.append(("POST", self.path, self._read()))
                state["open"] = [{"number": 7, "html_url": "https://github.com/x/pull/7"}]
                self._reply(state["open"][0])

            def do_PATCH(self) -> None:  # noqa: N802
                calls.append(("PATCH", self.path, self._read()))
                self._reply(state["open"][0])

            def log_message(self, *args: object) -> None:
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), FakeGitHub)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        # O "GitHub" do push é um repositório local (insteadOf), e a API, o servidor falso.
        bare = self.root / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "config", f"url.{bare}.insteadOf",
             "https://github.com/aumoai/unia-available-models.git"],
            check=True,
        )
        env = {**os.environ, "GITHUB_TOKEN": "t", "GITHUB_API_URL": f"http://127.0.0.1:{server.server_port}"}

        def propose() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "propose_pr.py", "--title", "Catálogo: teste", "--body-file", "body.md"],
                cwd=self.root, capture_output=True, text=True, env=env,
            )

        ml.set_lifecycle(str(self.root / "models.json"), "openai", ["gpt-5"], lifecycle(shutdown_date="2027-01-01"), TODAY)
        first = propose()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("PR aberto: https://github.com/x/pull/7", first.stdout)
        pushed = subprocess.run(
            ["git", "-C", str(bare), "log", "--format=%an|%s", "agente/catalogo-modelos"],
            capture_output=True, text=True, check=True,
        ).stdout
        self.assertTrue(pushed.startswith("Agente de catálogo AUMO|Catálogo: teste"))
        post = [c for c in calls if c[0] == "POST"][0]
        self.assertEqual(post[1], "/repos/aumoai/unia-available-models/pulls")
        self.assertEqual(post[2]["head"], "agente/catalogo-modelos")
        # Segunda execução no mesmo dia: atualiza o PR aberto em vez de abrir outro.
        subprocess.run(["git", "-C", str(self.root), "checkout", "-q", "main"], check=True)
        ml.set_lifecycle(str(self.root / "models.json"), "openai", ["gpt-5"], lifecycle(shutdown_date="2027-02-01"), TODAY)
        second = propose()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("PR atualizado", second.stdout)
        self.assertEqual([c[0] for c in calls].count("POST"), 1)


if __name__ == "__main__":
    unittest.main()
