import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from guetteur.config import Config, Endpoint, Task
from guetteur.rag_qa import _get_llm_response
from guetteur.web.app import create_app


class TestRAGQA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Config(
            llm_log=str(Path(self.tmp.name) / "llm.jsonl"),
            endpoints={"qa": Endpoint(base_url="http://localhost:9000/v1", model="qa-model")},
            tasks={"rag": Task(endpoint="qa", max_input_chars=1000)},
        )
        self.results = [
            {"document_id": 1, "title": "First", "url": "https://example.com/1",
             "language": "en", "summary": "First summary", "similarity": 0.9},
            {"document_id": 2, "title": "Second", "url": "https://example.com/2",
             "language": "fr", "summary": "Second summary", "similarity": 0.8},
        ]
        self.rag = MagicMock()
        self.rag.search.return_value = self.results
        self.search_patch = patch("guetteur.rag_qa.initialize_rag", return_value=self.rag)
        self.search_patch.start()
        self.addCleanup(self.search_patch.stop)
        self.session_patch = patch("guetteur.rag_qa.make_session_factory", return_value=MagicMock())
        self.session_patch.start()
        self.addCleanup(self.session_patch.stop)
        self.openai_patch = patch("guetteur.llm.client.OpenAI")
        self.openai = self.openai_patch.start()
        self.addCleanup(self.openai_patch.stop)
        self.completions = self.openai.return_value.chat.completions
        self.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Answer with sources"))],
            usage=None,
        )
        self.client = TestClient(create_app(self.cfg, MagicMock()))

    def test_api_sends_question_and_sources_to_configured_task(self):
        response = self.client.get("/api/rag/qa", params={"q": "What happened?", "lang": "fr"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["llm_response"], "Answer with sources")
        self.rag.search.assert_called_once_with("What happened?", language="fr")
        self.openai.assert_called_once_with(base_url="http://localhost:9000/v1", api_key="ollama")
        request = self.completions.create.call_args.kwargs
        self.assertEqual(request["model"], "qa-model")
        self.assertEqual(
            request["messages"][0]["content"].strip(),
            "you are a UFO expert, please answer the question with the provided summaries. "
            "Please quote the source as much as possible",
        )
        for value in ("What happened?", "First summary", "Second summary",
                      "https://example.com/1", "https://example.com/2"):
            self.assertIn(value, request["messages"][1]["content"])
        self.assertNotIn("response_format", request)

    def test_empty_results_and_search_only_do_not_call_llm(self):
        self.rag.search.return_value = []
        response = self.client.get("/api/rag/qa", params={"q": "question"})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["llm_response"])
        self.rag.search.return_value = self.results
        response = self.client.get("/api/rag/qa", params={"q": "question", "use_llm": "false"})
        self.assertEqual(response.json()["rag_results"], self.results)
        self.openai.assert_not_called()

    def test_empty_llm_answer_is_an_error(self):
        self.completions.create.return_value.choices[0].message.content = " "
        response = self.client.get("/api/rag/qa", params={"q": "question"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("empty LLM response", response.json()["detail"])

    def test_long_summary_is_truncated_to_context_limit(self):
        self.cfg.tasks["rag"].max_input_chars = 85
        self.results[0]["summary"] = "x" * 200
        _get_llm_response(self.cfg, "question", self.results)
        message = self.completions.create.call_args.kwargs["messages"][1]["content"]
        context = message.split("Article summaries:\n\n", 1)[1]
        self.assertEqual(len(context), 85)
        self.assertIn("https://example.com/1", context)
        self.assertNotIn("https://example.com/2", context)

    def test_context_limit_too_small_is_an_error(self):
        self.cfg.tasks["rag"].max_input_chars = 10
        response = self.client.get("/api/rag/qa", params={"q": "question"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("too small", response.json()["detail"])
        self.completions.create.assert_not_called()

    def test_llm_failure_is_reported(self):
        self.completions.create.side_effect = RuntimeError("LLM unavailable")
        response = self.client.get("/api/rag/qa", params={"q": "question"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("LLM unavailable", response.json()["detail"])

    def test_page_only_renders_answer(self):
        page = self.client.get("/qa")
        self.assertEqual(page.status_code, 200)
        self.assertIn("data.llm_response", page.text)
        self.assertNotIn("data.rag_results", page.text)
        self.assertNotIn("qa-use-llm", page.text)


if __name__ == "__main__":
    unittest.main()
