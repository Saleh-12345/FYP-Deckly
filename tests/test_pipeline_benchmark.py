import unittest
from unittest.mock import patch

import httpx

from app import llm
from app.metrics import measure, summarize
from app.pipeline import hybrid
from app.pipeline.check_ids import ensure_all_placed
from app.pipeline.curiosity import focus_questions
from app.pipeline.run_deck import run_extracted
from evaluation.score_structure import score


class PipelineBenchmarkTests(unittest.TestCase):
    source = (
        [
            {"id": "S6.1", "slide": 6, "title": "Floyd–Warshall", "text": "Find all pairs shortest paths."},
            {"id": "S7.1", "slide": 7, "title": "Recurrence", "text": "D = min(D, A + B)"},
        ],
        ["shortest paths"],
        [],
        None,
    )

    def test_local_pipeline_and_quality_metrics(self):
        stats = {}
        with patch.object(llm, "ask_json", side_effect=AssertionError("unexpected LLM call")):
            result = run_extracted(self.source, "local", stats)
        quality = score(result, self.source)
        self.assertEqual(quality["source_coverage"], 1)
        self.assertEqual(quality["formulas_preserved"], 1)
        self.assertEqual(result["meta"]["metrics"]["request_count"], 0)
        self.assertEqual(result["meta"]["metrics"]["planner"], "local")

    def test_hybrid_preserves_groups_the_model_omits_and_ignores_duplicate_group_ids(self):
        groups = [[slide] for slide in hybrid._source_slides(self.source[0])]
        answer = {"question": "How do we find paths?", "children": [{
            "question": "How does the algorithm work?",
            "groups": [{"id": "G1"}, {"id": "G1"}, {"id": "G99"}],
        }]}
        tree = hybrid._hydrate(answer, groups)
        stats = {}
        tree, missing = ensure_all_placed(tree, self.source[0], stats, tries=0)
        self.assertEqual(missing, [])
        self.assertEqual(tree["children"][-1]["ids"], ["S7.1"])
        self.assertEqual(stats["coverage_cleanup"]["duplicate_ids"], 0)

    def test_hybrid_hydrates_nested_branches_and_preserves_the_opening_setup(self):
        groups = [[slide] for slide in hybrid._source_slides(self.source[0])]
        answer = {"question": "Can a detour make a route shorter?", "setup": "Predict when it might help.",
                  "children": [{"question": "When are detours useful?", "children": [
                      {"question": "What do earlier distances tell us?", "groups": [
                          {"id": "G1", "question": "Which routes compete for the shortest distance?"},
                          {"id": "G2", "question": "Which values determine the next update?"}]}]}]}
        self.assertTrue(hybrid._has_hierarchy(answer, {"G1", "G2"}))
        tree = focus_questions(hybrid._hydrate(answer, groups), self.source[0])
        self.assertEqual(tree["setup"], answer["setup"])
        self.assertEqual([leaf["ids"] for leaf in tree["children"][0]["children"]], [["S6.1"], ["S7.1"]])

    def test_local_floyd_plan_starts_with_a_concrete_source_puzzle(self):
        source = ([
            {"id": "S6.1", "slide": 6, "title": "Floyd–Warshall",
             "text": "A shortest path can use only the first k intermediate vertices."}
        ], [], [], None)
        result = run_extracted(source, "local", {})
        self.assertIn("without listing all possible routes", result["pyramid"]["question"])
        self.assertIn("Think first:", result["plan_text"])
        self.assertIn(source[0][0]["text"], result["plan_text"])

    def test_an_opening_that_gives_away_the_technique_is_replaced(self):
        units = [{"id": "S6.1", "slide": 6, "title": "Floyd–Warshall",
                  "text": "Find a shortest path by considering one more intermediate vertex."}]
        tree = {"question": "How can we find shortest paths by allowing intermediate vertices?",
                "setup": "Use Floyd–Warshall for shortest paths.", "ids": ["S6.1"], "children": []}
        result = focus_questions(tree, units)
        self.assertIn("without listing all possible routes", result["question"])
        self.assertEqual(result["ids"], ["S6.1"])

    def test_coverage_repair_cannot_duplicate_already_placed_ids(self):
        tree = {"question": "Why?", "ids": ["S6.1", "S6.1", "S55.1"], "children": [
            {"question": "How?", "ids": [], "children": []}
        ]}
        stats = {}
        with patch.object(llm, "ask_json", return_value={"S6.1": "How?", "S7.1": "How?"}):
            cleaned, missing = ensure_all_placed(tree, self.source[0], stats)
        self.assertEqual(missing, [])
        self.assertEqual(cleaned["children"][0]["ids"], ["S7.1"])
        self.assertEqual(stats["coverage_cleanup"], {"invalid_ids": 1, "duplicate_ids": 1, "repaired_ids": 1})

    def test_pinned_run_rejects_a_substituted_model_and_bypasses_cache(self):
        response = httpx.Response(200, request=httpx.Request("POST", "https://example.com"),
                                  json={"model": "another-model", "choices": []})
        stats = {}
        with patch.dict(llm.os.environ, {"GROQ_API_KEY": "test"}), patch.object(llm.httpx, "post", return_value=response):
            with llm.use_pinned_model(llm.PinnedModel("groq", "expected-model")):
                with self.assertRaises(llm.ModelMismatch):
                    llm.ask_json("Return JSON", stats=stats)
        self.assertEqual(len(stats["requests"]), 1)
        self.assertEqual(stats["requests"][0]["served_model"], "another-model")
        self.assertEqual(stats.get("cache_hits", 0), 0)

    def test_pinned_model_waits_through_multiple_rate_limits(self):
        request = httpx.Request("POST", "https://example.com")
        errors = [httpx.Response(429, headers={"Retry-After": str(delay)}, request=request,
                                 json={"error": {"message": "Rate limit reached"}})
                  for delay in (6, 29, 14)]
        response = httpx.Response(200, request=request, json={
            "model": "expected-model", "choices": [{"message": {"content": "Valid answer."}}],
        })
        stats = {}
        with patch.dict(llm.os.environ, {"GROQ_API_KEY": "test"}), \
                patch.object(llm.httpx, "post", side_effect=[*errors, response]), \
                patch.object(llm.time, "sleep") as sleep:
            with llm.use_pinned_model(llm.PinnedModel("groq", "expected-model")):
                self.assertEqual(llm.ask_text("Write a plan", stats=stats), "Valid answer.")
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [6, 29, 14])
        self.assertEqual([attempt["status"] for attempt in stats["requests"]], ["failed"] * 3 + ["success"])
        self.assertEqual([attempt["model"] for attempt in stats["requests"]], ["expected-model"] * 4)

    def test_request_over_its_entire_quota_does_not_wait(self):
        response = httpx.Response(429, request=httpx.Request("POST", "https://example.com"),
                                  json={"error": {"message": "Request too large for model; lower max_tokens."}})
        with patch.dict(llm.os.environ, {"GROQ_API_KEY": "test"}), \
                patch.object(llm.httpx, "post", return_value=response), \
                patch.object(llm.time, "sleep") as sleep:
            with llm.use_pinned_model(llm.PinnedModel("groq", "expected-model")):
                with self.assertRaisesRegex(llm.LLMError, "lower max_tokens"):
                    llm.ask_text("Write a plan", stats={})
        sleep.assert_not_called()

    def test_bottleneck_distinguishes_rate_limit_wait_from_request_time(self):
        stats = {"stage_seconds": {"extraction": 0.5, "question_tree": 4.0}}
        stats["requests"] = [{"stage": "question_tree", "seconds": 1, "status": "failed",
                              "http_status": 429, "started_at": "2026-01-01T00:00:00+00:00"},
                             {"stage": "question_tree", "seconds": 0.3, "status": "success",
                              "started_at": "2026-01-01T00:00:04+00:00"}]
        stats["retry_waits"] = [{"stage": "question_tree", "reason": "rate_limit", "seconds": 2.5}]
        metrics = summarize(stats, 4.5)
        self.assertEqual(metrics["bottleneck"]["stage"], "question_tree")
        self.assertEqual(metrics["bottleneck"]["component"], "retry_wait_seconds")
        self.assertEqual(metrics["rate_limited_requests"], 1)
        self.assertEqual(metrics["rate_limit_wait_seconds"], 2.5)
        self.assertEqual(metrics["failed_request_seconds"], 1)
        self.assertEqual(metrics["successful_request_seconds"], 0.3)
        self.assertEqual(metrics["avg_seconds_per_request"], 0.3)
        self.assertEqual(metrics["total_seconds"], 4.5)
        self.assertEqual(metrics["latency_seconds"], 1)
        with measure(stats, "slide_plan"):
            pass
        self.assertIn("slide_plan", stats["stage_seconds"])
