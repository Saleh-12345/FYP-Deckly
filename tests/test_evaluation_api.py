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
        run_id = state["rows"][0]["run_id"]
        run_file = server.OUTPUTS / "evaluation" / str(self.owner) / f"{run_id}.json"
        result = json.loads(run_file.read_text(encoding="utf-8"))
        result.pop("slides")
        run_file.write_text(json.dumps(result), encoding="utf-8")
        saved = self.client.get(f"/api/evaluation/benchmarks/{benchmark_id}/plan/{run_id}")
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.json()["pyramid"]["question"].endswith("?"))
        self.assertTrue(saved.json()["slides"])
        self.assertEqual(saved.json()["slides"][0]["kind"], "opening")
        self.assertTrue(any(slide["content"] for slide in saved.json()["lesson_slides"]))
        count_questions = lambda tree: 1 + sum(count_questions(child) for child in tree.get("children", []))
        self.assertEqual(state["rows"][0]["question_count"], count_questions(saved.json()["pyramid"]))
        history = self.client.get("/api/history")
        self.assertEqual(history.status_code, 200, history.text)
        saved_run = next(run for run in history.json()["runs"] if run["id"] == run_id)
        self.assertEqual(saved_run["approach"], "local")
        reopened = self.client.get(f"/api/history/{run_id}")
        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.assertTrue(reopened.json()["slides"])
        return benchmark_id

    def test_benchmark_owner_can_download_powerpoint_for_a_method_run(self):
        benchmark_id = self.benchmark()
        url = f"/api/evaluation/benchmarks/{benchmark_id}"
        run_id = self.client.get(url).json()["rows"][0]["run_id"]
        export = f"{url}/plan/{run_id}/powerpoint"
        response = self.client.get(export)
        self.assertEqual(response.status_code, 200)
        deck = Presentation(io.BytesIO(response.content))
        text = "\n".join(shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)
        self.assertIn("Think first", text)
        self.assertIn("S1.1", text)
        self.owner = 8
        self.assertEqual(self.client.get(export).status_code, 404)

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

    def test_powerpoint_download_starts_with_the_saved_puzzle_and_retains_source_text(self):
        run_id = "saved-puzzle"
        (Path(self.directory.name) / f"{run_id}.json").write_text(json.dumps({
            "source_name": "recurrence.pptx",
            "pyramid": {"question": "Can a detour shorten a route?", "setup": "Make a prediction."},
            "slides": [{"title": "What changes?", "content": [{"text": "D = min(D, A + B)", "source_id": "S7.6"}]}],
        }), encoding="utf-8")
        url = f"/api/history/{run_id}"
        self.assertEqual(self.client.get(url).json()["slides"][0]["kind"], "opening")
        response = self.client.get(url + "/powerpoint")
        self.assertEqual(response.status_code, 200)
        self.assertIn('filename="recurrence-deckly.pptx"', response.headers["content-disposition"])
        deck = Presentation(io.BytesIO(response.content))
        pages = ["\n".join(shape.text for shape in slide.shapes if shape.has_text_frame) for slide in deck.slides]
        self.assertEqual(len(pages), 2)
        self.assertIn("Make a prediction.", pages[0])
        self.assertIn("D = min(D, A + B)", pages[1])
        self.assertIn("S7.6", pages[1])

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
