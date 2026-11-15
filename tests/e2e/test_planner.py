"""Runs inside the test orchestrator container; OpenAI calls are stubbed."""
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import main


class PlannerTests(unittest.TestCase):
    def test_fixture_is_pinned_and_allowlisted(self):
        commit = Path("/app/fixture-commit.txt").read_text(encoding="utf-8").strip()
        context = main.fixture_context(commit)
        self.assertIn("--- app.py ---", context)
        self.assertIn("--- tests/test_app.py ---", context)
        with self.assertRaises(ValueError):
            main.fixture_context("0" * 40)

    def test_provider_output_validated_without_external_call(self):
        result = {
            "userStory": "Add the endpoint",
            "acceptanceCriteria": ["A test verifies the endpoint"],
            "assumptions": [],
            "proposedFiles": ["app.py"],
            "proposedTests": ["python -m unittest"],
            "risks": [],
            "executionBudget": "No execution",
        }
        response = {"choices": [{"message": {"content": json.dumps(result)}}]}
        commit = Path("/app/fixture-commit.txt").read_text(encoding="utf-8").strip()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "OPENAI_MODEL": "test-model"}):
            with patch("main.urllib.request.urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as send:
                plan = main.openai_plan("Add a tested endpoint", commit)
                self.assertEqual(plan.source, "openai")
                self.assertEqual(plan.acceptanceCriteria, result["acceptanceCriteria"])
                self.assertEqual(send.call_count, 1)

            result["acceptanceCriteria"] = []
            response["choices"][0]["message"]["content"] = json.dumps(result)
            with patch("main.urllib.request.urlopen", return_value=io.BytesIO(json.dumps(response).encode())):
                with self.assertRaises(ValueError):
                    main.openai_plan("Add a tested endpoint", commit)

    def test_missing_provider_configuration_fails(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "OPENAI_MODEL": ""}):
            with self.assertRaises(ValueError):
                main.openai_plan("Add a tested endpoint", "0" * 40)


if __name__ == "__main__":
    unittest.main()
