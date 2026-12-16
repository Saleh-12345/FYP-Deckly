import csv
import hashlib
import io
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from pptx import Presentation

from app import server


class EvaluationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        replacement = patch.object(server, "OUTPUTS", Path(self.directory.name))
        replacement.start()
        self.addCleanup(replacement.stop)
        self.owner = 7
        server.app.dependency_overrides[server.current_user] = lambda: {"id": self.owner}
        self.addCleanup(server.app.dependency_overrides.pop, server.current_user)
        self.client = TestClient(server.app)
        self.addCleanup(self.client.close)

    def benchmark(self):
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = "Floyd–Warshall recurrence"
        slide.placeholders[1].text = "Introduce intermediate vertices before applying the recurrence."
        file = io.BytesIO()
        presentation.save(file)
        created = self.client.post("/api/evaluation/benchmarks", data={
            "settings": '{"first_slide":1,"last_slide":1,"methods":["local"]}'
        }, files={"file": ("topic.pptx", file.getvalue())})
        self.assertEqual(created.status_code, 202, created.text)
        benchmark_id = created.json()["id"]
        for _ in range(100):
            state = self.client.get(f"/api/evaluation/benchmarks/{benchmark_id}").json()
            if state["status"] not in {"queued", "running"}:
                break
            time.sleep(0.02)
        self.assertEqual(state["status"], "finished", state)
        self.assertEqual(state["rows"][0]["quality"]["placed_units"], 2)
        saved = self.client.get(f"/api/evaluation/benchmarks/{benchmark_id}/plan/{state['rows'][0]['run_id']}")
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.json()["pyramid"]["question"].endswith("?"))
        return benchmark_id

    def test_blind_ratings_unlock_only_after_every_reviewer_submits(self):
        benchmark_id = self.benchmark()
        created = self.client.post("/api/evaluation/reviews", json={
            "title": "Algorithms",
            "reviewers": ["Reviewer 1", "Reviewer 2"],
            "topics": [{"title": "Recurrence", "benchmark_id": benchmark_id,
                        "concepts": ["Intermediate vertices"], "dependencies": ["Define vertices before using them"]}],
        })
        self.assertEqual(created.status_code, 201, created.text)
        path = "/api/evaluation/reviews/" + created.json()["id"]
        reviewers = self.client.get(path).json()["reviewers"]
        self.assertEqual(self.client.get(path + "/results").status_code, 409)
        for index, reviewer in enumerate(reviewers):
            headers = {"Authorization": "Bearer " + reviewer["token"]}
            tasks = self.client.get("/api/evaluation/reviewer", headers=headers).json()["tasks"]
            self.assertNotIn("method", tasks[0])
            task_url = "/api/evaluation/reviewer/tasks/" + tasks[0]["id"]
            task = self.client.get(task_url, headers=headers).json()
            self.assertIn("S1.1", task["plan_text"])
            self.assertNotIn("meta", task)
            rating = {"fidelity": "none", "grouping": "mixed", "answers": ["full"] * len(task["questions"]),
                      "concepts": ["full"], "dependencies": ["met"], "evidence": ""}
            if index == 0:
                rating["curiosity"] = "mixed"
            self.assertEqual(self.client.put(task_url, headers=headers, json=rating).status_code, 400)
            rating["evidence"] = "S1.1 has a broad question."
            self.assertEqual(self.client.put(task_url, headers=headers, json=rating).status_code, 200)
            self.assertEqual(self.client.post("/api/evaluation/reviewer/submit", headers=headers).status_code, 200)
            self.assertEqual(self.client.put(task_url, headers=headers, json=rating).status_code, 409)
            self.assertEqual(self.client.get(path + "/results").status_code, 409 if index == 0 else 200)
        self.assertIn("S1.1", self.client.get(path + "/results.csv").text)
        self.assertEqual(self.client.get(path + "/results").json()["results"][0]["counts"]["curiosity"], {"mixed": 1})
        self.assertEqual(self.client.get(f"/api/evaluation/benchmarks/{benchmark_id}/results.csv").status_code, 200)
        self.owner = 8
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(f"/api/evaluation/benchmarks/{benchmark_id}").status_code, 404)

    def test_unpinned_route_is_rejected_for_model_benchmarks(self):
        with patch("app.evaluation_api.llm.providers_status", return_value={"openrouter": True}):
            response = self.client.post("/api/evaluation/benchmarks", data={
                "settings": '{"first_slide":1,"last_slide":1,"methods":["hybrid"],'
                            '"model":"openrouter/free","provider":"openrouter","endpoint":"fallback"}'
            })
        self.assertEqual(response.status_code, 400)
        self.assertIn("explicit model", response.json()["detail"])

    def test_deepseek_estimates_for_saved_benchmarks_match_csv(self):
        batch_id = "a123456789ab"
        folder = Path(self.directory.name) / "benchmarks" / batch_id
        folder.mkdir(parents=True)
        row = {"phase": "methods", "approach": "hybrid", "source_name": "topic.pptx", "slides": [1, 1],
               "benchmark_model": "gemini-example", "benchmark_provider": "gemini", "started_at": "2026-12-16",
               "stages": {}, "bottleneck": None}
        cached = {"provider": "gemini", "input_tokens": 1000, "cached_input_tokens": 400,
                  "output_tokens": 400, "reasoning_tokens": 100}
        historical = {"provider": "groq", "input_tokens": 1000, "output_tokens": 500, "reasoning_tokens": 100}
        unknown = {"provider": "gemini", "http_status": 503}
        attempts = [[cached], [historical], [cached, unknown], [unknown], []]
        rows = [{**row, "requests": requests, "request_count": len(requests)} for requests in attempts]
        (folder / "results.json").write_text(json.dumps(rows), encoding="utf-8")

        url = f"/api/evaluation/benchmarks/{batch_id}"
        saved = self.client.get(url).json()["rows"]
        exported = list(csv.DictReader(io.StringIO(self.client.get(url + "/results.csv").text)))
        off_peak = "deepseek_flash_expected_pkr"
        self.assertEqual([item[off_peak] for item in saved], [0.10758, 0.12375, 0.10758, None, 0])
        self.assertEqual([item["deepseek_flash_attempts_without_usage"] for item in saved], [0, 0, 1, 1, 0])
        self.assertEqual([float(item[off_peak]) if item[off_peak] else None for item in exported],
                         [item[off_peak] for item in saved])

    def test_exactly_repeated_upload_is_detected_by_content_hash(self):
        payload = b"same uploaded presentation"
        with patch.object(server, "run_deck", return_value={"slides": []}):
            transformed = self.client.post("/api/run", data={"approach": "local"},
                                           files={"file": ("lecture.pptx", payload)})
        self.assertEqual(transformed.status_code, 200, transformed.text)

        fingerprint = hashlib.sha256(payload).hexdigest()
        checked = self.client.post("/api/uploads/check", json={"sha256": fingerprint})
        self.assertEqual(checked.status_code, 200, checked.text)
        self.assertEqual(checked.json(), {"duplicate": True})

        different = self.client.post("/api/uploads/check", json={"sha256": hashlib.sha256(b"different").hexdigest()})
        self.assertEqual(different.json(), {"duplicate": False})

    def test_upload_route_accepts_each_supported_extension_and_rejects_others(self):
        for extension in (".ppt", ".pptx", ".pdf", ".docx"):
            with self.subTest(extension=extension), patch.object(server, "run_deck", return_value={"slides": []}):
                response = self.client.post(
                    "/api/run",
                    data={"approach": "local"},
                    files={"file": (f"lecture{extension}", b"test source")},
                )
                self.assertEqual(response.status_code, 200, response.text)

        rejected = self.client.post(
            "/api/run", data={"approach": "local"}, files={"file": ("lecture.txt", b"test source")}
        )
        self.assertEqual(rejected.status_code, 400)

    def test_docx_benchmark_requires_single_document_range(self):
        response = self.client.post(
            "/api/evaluation/benchmarks",
            data={"settings": '{"first_slide":1,"last_slide":2,"methods":["local"]}'},
            files={"file": ("lecture.docx", b"test source")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("range 1–1", response.json()["detail"])
