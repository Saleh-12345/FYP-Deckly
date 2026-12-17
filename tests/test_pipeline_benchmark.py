import json
import re
import unittest
from unittest.mock import patch

import httpx

from app import llm
from app.metrics import measure, summarize, with_latency_breakdown
from app.pipeline import hybrid
from app.pipeline.chaptered import _parallel_retry_time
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

    def test_chaptered_pipeline_keeps_chapters_and_pin_across_workers(self):
        units = [{"id": f"S{slide}.1", "slide": slide,
                  "title": "Chapter 2 Allocating memory" if slide == 7 else
                           "Stack frames" if slide < 7 else "Heap allocation",
                  "text": "Stack frames retain local values." if slide < 7 else "Heap allocation reserves memory."}
                 for slide in range(1, 13)]
        pin = llm.PinnedModel("gemini", "expected-model")
        source = (units, [], [], None)

        def answer(prompt, lane, stats, validate):
            self.assertEqual(llm.PINNED.get(), pin)
            if "Chapters:\n" in prompt:
                chapters = json.loads(prompt.split("Chapters:\n", 1)[1])
                self.assertEqual([chapter["slides"] for chapter in chapters], [[1, 6], [7, 12]])
                response = {"question": "Where does a program keep its data?",
                            "chapters": [{"id": "C1", "question": "When is a stack frame needed?"},
                                         {"id": "C2", "question": "When should a program use the heap?"}]}
            else:
                groups = re.findall(r"^(G\d+) \(slides ", prompt, re.M)
                response = {"question": "Which values need to survive?",
                            "children": [{"question": "When can these values be released?",
                                          "groups": [{"id": uid, "question": "What changes as values are stored?"}
                                                     for uid in groups]}]}
            self.assertTrue(validate(response))
            return response

        with llm.use_pinned_model(pin), patch.dict(llm.os.environ, {"DECKLY_CHAPTER_WORKERS": "2"}), \
                patch.object(llm, "ask_json", side_effect=answer) as calls:
            result = run_extracted(source, "chaptered", {})
        self.assertEqual(calls.call_count, 3)
        metrics = result["meta"]["metrics"]
        self.assertEqual((metrics["chapter_count"], metrics["chapter_workers"], metrics["chapter_fallback_count"]), (2, 2, 0))
        self.assertEqual([child["question"] for child in result["pyramid"]["children"]],
                         ["When is a stack frame needed?", "When should a program use the heap?"])
        self.assertEqual(result["missing"], [])

    def test_one_chapter_falls_back_without_a_synthesis_call(self):
        with patch.object(llm, "ask_json", side_effect=llm.LLMError("provider unavailable")) as calls:
            result = run_extracted(self.source, "chaptered", {})
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(result["missing"], [])
        metrics = result["meta"]["metrics"]
        self.assertEqual(metrics["chapter_fallback_count"], 1)
        self.assertEqual(metrics["chapter_fallback_reason"], "provider unavailable")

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

    def test_pinned_model_recovers_from_server_error_and_transport_timeout(self):
        request = httpx.Request("POST", "https://example.com")
        outage = httpx.Response(503, headers={"Retry-After": "3"}, request=request)
        success = httpx.Response(200, request=request, json={
            "model": "same-model", "choices": [{"message": {"content": "Recovered."}}],
        })
        progress = []
        stats = {"on_provider_wait": lambda *args: progress.append(args)}
        with patch.dict(llm.os.environ, {"GROQ_API_KEY": "test"}), \
                patch.object(llm.httpx, "post", side_effect=[outage, httpx.ReadTimeout("timed out"), success]), \
                patch.object(llm.random, "uniform", return_value=0), patch.object(llm.time, "sleep"):
            with llm.use_pinned_model(llm.PinnedModel("groq", "same-model", retry_wait_limit=9)):
                self.assertEqual(llm.ask_text("Write a plan", stats=stats), "Recovered.")
        self.assertEqual(progress, [("groq", 3, "provider_http"), ("groq", None, "provider_http"),
                                    ("groq", 4, "provider_transport"), ("groq", None, "provider_transport")])
        self.assertEqual([row["model"] for row in stats["requests"]], ["same-model"] * 3)
        self.assertEqual([row["status"] for row in stats["requests"]], ["failed", "failed", "success"])

    def test_rate_limit_beyond_budget_and_auth_are_provider_outcomes(self):
        request = httpx.Request("POST", "https://example.com")
        for response in (httpx.Response(429, headers={"Retry-After": "30"}, request=request),
                         httpx.Response(401, request=request)):
            with self.subTest(status=response.status_code), patch.dict(llm.os.environ, {"GROQ_API_KEY": "test"}), \
                    patch.object(llm.httpx, "post", return_value=response) as post, patch.object(llm.time, "sleep") as sleep:
                with llm.use_pinned_model(llm.PinnedModel("groq", "same-model", retry_wait_limit=10)):
                    with self.assertRaises(llm.ProviderUnavailable):
                        llm.ask_text("Write a plan", stats={})
                post.assert_called_once()
                sleep.assert_not_called()
        self.assertIsNone(with_latency_breakdown({"status": "provider_unavailable", "total_seconds": 10})["latency_seconds"])

    def test_parallel_latency_excludes_only_time_all_chapters_are_blocked(self):
        failed = {"status": "failed", "seconds": 4}
        work, wall = _parallel_retry_time([
            {"_window": (0, 10), "_timeline": [(1, 5, failed)]},
            {"_window": (0, 10), "_timeline": [(3, 7, None)]},
        ])
        self.assertEqual((work, wall), (8, 2))
        row = {"status": "success", "total_seconds": 10, "chapter_workers": 2, "requests": [failed],
               "retry_wait_seconds": 4, "parallel_retry_work_seconds": work, "parallel_retry_wall_seconds": wall}
        self.assertEqual(with_latency_breakdown(row)["latency_seconds"], 8)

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
