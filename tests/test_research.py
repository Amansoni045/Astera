"""Exercise the real workflow with local stand-ins for external services."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import app
from backend import cache, config, limits, providers, research, sources


class ResearchTests(TestCase):
    def setUp(self):
        cache._reports.clear()
        self.model = self.enterContext(patch("backend.research.get_model")).return_value
        self.search = self.enterContext(patch("backend.sources.search"))
        self.scrape = self.enterContext(patch("backend.sources.scrape_url"))
        self.enterContext(patch.dict("os.environ", TAVILY_API_KEY="test"))
        self.search.return_value = [
            {"title": "Blog", "url": "https://blog.example", "snippet": "Blog"},
            {"title": "Study", "url": "https://science.edu", "snippet": "Study"},
        ]
        self.scrape.side_effect = lambda url: f"Page from {url}"

    def test_full_research_and_cache(self):
        self.model.ask.side_effect = ["one\none\ntwo", "Report"]
        events = list(research.stream_research_pipeline("New question"))
        self.assertEqual(
            [event["event"] for event in events],
            [
                "search_started",
                "search_completed",
                "reader_started",
                "reader_completed",
                "writer_started",
                "writer_completed",
                "finished",
            ],
        )
        result = events[-1]["data"]
        self.assertIn("SOURCE [1]:\nTitle: Study", result["search_results"])
        self.assertIn("SOURCE [1] (https://science.edu)", result["scraped_content"])
        self.assertEqual(self.scrape.call_count, 2)
        self.assertEqual(research.run_research_pipeline("NEW  question")["report"], "Report")
        self.assertEqual(self.search.call_count, 3)
        self.assertEqual(self.model.ask.call_count, 2)

    def test_greeting_and_direct_followup_skip_search(self):
        self.model.ask.return_value = "Reply"
        for topic in ("Hello!", "Summarize this"):
            result = research.run_research_pipeline(topic, previous_report="Earlier report")
            self.assertEqual(result["report"], "Reply")
        self.search.assert_not_called()

    def test_fresh_followup_uses_one_query_and_custom_key(self):
        self.model.ask.side_effect = ["NEED_SEARCH: current prices", "Updated report"]
        result = research.run_research_pipeline(
            "Any updates?", previous_report="Earlier report", api_keys={"tavily": "custom"}
        )
        self.search.assert_called_once_with("current prices", "custom")
        self.assertEqual(result["report"], "Updated report")
        self.assertIsNone(cache.lookup("Any updates?"))

    def test_no_evidence_stops_writing(self):
        self.search.return_value = []
        self.model.ask.return_value = "one"
        with self.assertRaisesRegex(RuntimeError, "No web sources"):
            research.run_research_pipeline("topic")
        self.model.ask.assert_called_once()

    def test_writer_limit(self):
        context = sources.writer_context("a" * 20000, "b" * 20000, 12, 4)
        self.assertEqual(len(context), config.MAX_RESEARCH_CONTEXT_CHARS)
        self.assertIn("bbb", context)


class ProviderTests(TestCase):
    def test_retry_then_failover_and_cooldown(self):
        model = providers.Model({"groq": "first", "gemini": "second"})
        model.clients["groq"] = Mock()
        model.clients["groq"].invoke.side_effect = TimeoutError()
        model.clients["gemini"] = Mock()
        model.clients["gemini"].invoke.return_value = SimpleNamespace(
            content=[{"text": "<think>hidden</think>Answer"}]
        )
        with patch("backend.providers.time.sleep"):
            self.assertEqual(model.ask([]), "Answer")
        self.assertEqual(model.clients["groq"].invoke.call_count, 2)
        self.assertEqual(model.candidates(), ["gemini"])

    def test_custom_model_is_isolated(self):
        custom = providers.get_model({"mistral": "personal", "tavily": "search"})
        self.assertEqual(custom.keys, {"mistral": "personal"})
        self.assertIsNot(custom, providers.get_model({"mistral": "personal"}))


class ApiTests(TestCase):
    def setUp(self):
        self.client = self.enterContext(TestClient(app))
        self.model = self.enterContext(patch("backend.research.get_model")).return_value
        self.model.ask.return_value = "Hello"
        limits._LAST_REQUEST_AT.clear()
        limits._IP_REQUEST_TIMESTAMPS.clear()

    def test_health_validation_and_cors(self):
        self.assertEqual(self.client.get("/health").json()["status"], "ok")
        self.assertEqual(self.client.post("/research", json={"topic": " "}).status_code, 422)
        origin = "http://localhost:3000"
        response = self.client.options(
            "/research/stream",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertEqual(response.headers["access-control-allow-origin"], origin)

    def test_json_and_cooldown(self):
        body = {"topic": "hello"}
        self.assertEqual(self.client.post("/research", json=body).json()["report"], "Hello")
        self.assertEqual(self.client.post("/research", json=body).status_code, 429)

    def test_stream_error_releases_slot_and_custom_keys_bypass_quota(self):
        self.model.ask.side_effect = [providers.RateLimitError("quota"), "Hello"]
        stream = self.client.get("/research/stream?topic=hello")
        self.assertIn('"code": "rate_limit"', stream.text)
        response = self.client.post(
            "/research/stream",
            json={
                "topic": "hello",
                "api_keys": {"groq": "g", "tavily": "t"},
            },
        )
        self.assertIn("event: finished", response.text)
        self.assertIn('"report": "Hello"', response.text)
        self.assertFalse(limits._ACTIVE_IPS)
