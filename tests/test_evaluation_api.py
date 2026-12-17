import csv
import hashlib
import io
import json
import time
import unittest
import httpx
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from pptx import Presentation
from starlette.requests import Request

from app import llm, server
from web import server as legacy_server


class EvaluationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        replacement = patch.object(server, "OUTPUTS", Path(self.directory.name))
        replacement.start()
        self.addCleanup(replacement.stop)
        uploads = patch.object(server, "UPLOADS", Path(self.directory.name) / "uploads")
        uploads.start()
        self.addCleanup(uploads.stop)
        evaluation = patch.object(server, "EVALUATION_OUTPUTS", Path(self.directory.name) / "evaluation")
        evaluation.start()
        self.addCleanup(evaluation.stop)
        self.owner = 7
        server.app.dependency_overrides[server.current_user] = lambda: {"id": self.owner}
        self.addCleanup(server.app.dependency_overrides.pop, server.current_user)
        self.client = TestClient(server.app)
        self.addCleanup(self.client.close)

    def test_local_sign_in_accepts_any_credentials_for_one_shared_account(self):
        database = Path(self.directory.name) / "guest.db"
        local = Request({"type": "http", "method": "GET", "scheme": "http", "path": "/",
                         "query_string": b"", "headers": [], "client": ("127.0.0.1", 1234),
                         "server": ("127.0.0.1", 8000)})
        remote = Request({"type": "http", "method": "GET", "scheme": "http", "path": "/",
                          "query_string": b"", "headers": [], "client": ("192.0.2.10", 1234),
                          "server": ("192.0.2.1", 8000)})
        with patch.object(server.accounts, "DB_PATH", database), patch.object(legacy_server.accounts, "DB_PATH", database):
            server.accounts.init()
            legacy_server.accounts.init()
            with self.assertRaises(HTTPException):
                server.current_user(local, None)
            login_response = Response()
            signed_in = server.login(server.Creds(email="not-an-email", password="anything"), login_response, local)
            self.assertTrue(signed_in["guest"])
            self.assertEqual(signed_in["email"], "guest@deckly.invalid")
            token = login_response.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]
            local_user = server.current_user(local, token)
            self.assertEqual(local_user["id"], signed_in["id"])
            self.assertTrue(local_user["dev_admin"])
            with self.assertRaises(HTTPException):
                server.current_user(remote, token)
            register_response = Response()
            registered = server.register(server.Creds(email="another-name", password="different"), register_response, local)
            self.assertEqual(registered["id"], signed_in["id"])
            with TestClient(legacy_server.app, base_url="http://localhost", client=("127.0.0.1", 1234)) as legacy_client:
                response = legacy_client.post(
                    "/api/auth/login",
                    json={"email": "any-username", "password": "another-password"},
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["id"], signed_in["id"])
                self.assertEqual(legacy_client.get("/api/auth/me").json()["id"], signed_in["id"])
            with self.assertRaises(HTTPException):
                server.login(server.Creds(email="missing@example.invalid", password="anything"), Response(), remote)
            with self.assertRaises(HTTPException):
                legacy_server.login(legacy_server.Creds(email="missing@example.invalid", password="anything"), Response(), remote)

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
        run_file = server.EVALUATION_OUTPUTS / str(self.owner) / f"{run_id}.json"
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
        self.assertNotIn(run_id, {run["id"] for run in history.json()["runs"]})
        reopened = self.client.get(f"/api/history/{run_id}")
        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.assertTrue(reopened.json()["slides"])
        return benchmark_id

    def test_blind_slide_pairs_save_once_and_reveal_results_only_to_owner(self):
        batch_id = self.benchmark()
        output = server.EVALUATION_OUTPUTS / str(self.owner)
        folder = output / "benchmarks" / batch_id
        report = folder / "results.json"
        row = json.loads(report.read_text(encoding="utf-8"))[0]
        original_plan = (output / f'{row["run_id"]}.json').read_text(encoding="utf-8")
        variants = [row]
        for approach, repeat in (("hybrid", row["repeat"]), ("embedding", row["repeat"] + 1)):
            (output / f"{approach}.json").write_text(original_plan, encoding="utf-8")
            variants.append({**row, "approach": approach, "run_id": approach, "repeat": repeat})
        report.write_text(json.dumps(variants), encoding="utf-8")
        url = f"/api/evaluation/benchmarks/{batch_id}/pair-review"
        retained = folder / "original.pptx"
        payload = retained.read_bytes()
        retained.unlink()
        self.assertEqual(self.client.post(url).status_code, 428)
        self.assertEqual(self.client.post(url, files={"file": ("topic.pptx", b"wrong")}).status_code, 400)

        def rasterize(source, target, tools, selected_pages=None):
            target.mkdir()
            (target / "1.png").write_bytes(b"slide preview")
            self.assertEqual(source.suffix, ".pptx")
            if selected_pages is not None:
                self.assertEqual(tuple(selected_pages), (1, 1))
                self.assertEqual(source.read_bytes(), payload)
            return 1

        with patch("app.pair_review.shutil.which", return_value="/bin/tool"), patch("app.pair_review.rasterize", rasterize):
            created = self.client.post(url, files={"file": ("topic.pptx", payload)})
            self.assertEqual(created.status_code, 202, created.text)
            study_id = created.json()["id"]
            owner_url = f"/api/evaluation/pair-reviews/{study_id}"
            for _ in range(100):
                state = self.client.get(owner_url).json()
                if state["status"] != "rendering":
                    break
                time.sleep(.02)
        self.assertEqual(state["status"], "ready", state)
        self.assertEqual(len(state["counts"]), 3)
        self.assertEqual(retained.read_bytes(), payload)
        join_url = f"/api/evaluation/pair-reviewer/{study_id}/join"
        self.assertEqual(self.client.post(join_url).status_code, 404)
        session = self.client.post(join_url, headers={"Authorization": "Bearer " + state["share"]})
        self.assertEqual(session.status_code, 201, session.text)
        headers = {"Authorization": "Bearer " + session.json()["token"]}
        reviewer_url = "/api/evaluation/pair-reviewer"
        review = self.client.get(reviewer_url, headers=headers).json()
        self.assertEqual(set(review["pairs"][0]), {"id", "pages"})
        self.assertEqual(len(review["pairs"]), 2)
        pair = review["pairs"][0]["id"]
        slide_url = f"{reviewer_url}/{pair}/slide/0/1"
        self.assertEqual(self.client.get(slide_url).status_code, 404)
        self.assertEqual(self.client.get(slide_url, headers=headers).content, b"slide preview")
        vote = {"engagement": "a", "clarity": "b", "study_preference": "tie", "comment": "=1+1"}
        last = review["pairs"][1]["id"]
        self.assertEqual(self.client.put(f"{reviewer_url}/{last}", json=vote, headers=headers).status_code, 409)
        for _ in range(2):
            self.assertEqual(self.client.put(f"{reviewer_url}/{pair}", json=vote, headers=headers).status_code, 200)
        self.assertEqual(self.client.get(owner_url).json()["votes"], [])
        self.assertEqual(self.client.put(f"{reviewer_url}/{last}", json=vote, headers=headers).status_code, 200)
        self.assertTrue(self.client.get(reviewer_url, headers=headers).json()["submitted"])
        self.assertEqual([item["group"] for item in self.client.get(owner_url).json()["votes"]],
                         ["Original vs variant", "Variant vs variant"])
        self.assertIn("'=1+1", self.client.get(owner_url + "/results.csv").text)
        self.owner += 1
        self.assertEqual(self.client.get(owner_url).status_code, 404)

    def test_home_deck_job_reports_provider_wait_and_is_account_scoped(self):
        def transform(path, approach, stats, *, planner=None):
            # Home runs the same local planner as a benchmark method run.
            self.assertEqual(planner, "local")
            stats["on_provider_wait"]("groq", 3, "provider_http")
            job = Path(self.directory.name) / "deck-jobs" / f"{path.stem}.json"
            progress = json.loads(job.read_text(encoding="utf-8"))
            self.assertEqual(progress["status"], "running")
            self.assertIn("Waiting for Groq", progress["message"])
            self.assertGreater(progress["retry_at"], time.time())
            stats["on_provider_wait"]("groq", None, "provider_http")
            return {"slides": []}

        with patch.object(server, "run_deck", side_effect=transform):
            queued = self.client.post("/api/deck-jobs", data={"approach": "hybrid"},
                                      files={"file": ("topic.pptx", b"source")})
        self.assertEqual(queued.status_code, 202, queued.text)
        url = f'/api/deck-jobs/{queued.json()["id"]}'
        state = self.client.get(url).json()
        self.assertEqual(state["status"], "finished")
        self.assertIsNone(state["retry_at"])
        self.owner += 1
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_paid_run_requires_fresh_approval_and_reports_router_charge(self):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = "Shortest paths"
        slide.placeholders[1].text = "A detour can yield a shorter path."
        upload = io.BytesIO()
        deck.save(upload)
        model = llm.provider_model(llm.PAID_OPENROUTER)
        provider_body = {"question": "When can a detour improve a route?",
                         "groups": [{"id": "G1", "question": "When is a detour shorter?"}]}
        response = httpx.Response(200, request=httpx.Request("POST", "https://openrouter.ai"),
                                  json={"model": model, "provider": "DeepSeek",
                                        "usage": {"prompt_tokens": 30, "completion_tokens": 20, "cost": .00012},
                                        "choices": [{"message": {"content": json.dumps(provider_body)}}]})
        with patch.dict(llm.os.environ, {"OPENROUTER_PAID_API_KEY": "fixture-key"}), patch(
            "app.llm.httpx.post", return_value=response
        ) as send:
            def queue(password, composer="rules"):
                return self.client.post("/api/deck-jobs",
                                        data={"provider": llm.PAID_OPENROUTER, "approval": password, "composer": composer},
                                        files={"file": ("fixture.pptx", upload.getvalue())})
            for password in ("", "wrong"):
                self.assertEqual(queue(password).status_code, 403)
            send.assert_not_called()
            accepted = queue("approve")
            self.assertEqual(accepted.status_code, 202, accepted.text)
            run_id = accepted.json()["id"]
            state = self.client.get(f"/api/deck-jobs/{run_id}").json()
            self.assertEqual(state["status"], "finished", state)
            self.assertAlmostEqual(state["paid_openrouter_cost_pkr"], .033)
            self.assertEqual(send.call_args.kwargs["json"]["provider"], {"only": ["deepseek"], "allow_fallbacks": False})
            self.assertEqual(send.call_args.kwargs["json"]["usage"], {"include": True})
            self.assertEqual(queue("").status_code, 403)
            send.assert_called_once()
            written = {"slides": [{"kind": "explain", "title": "Check the detour before committing",
                                   "sources": ["B2"], "blocks": [{"text": "A different route can be shorter even if it adds a stop."}]}]}
            authored = httpx.Response(200, request=httpx.Request("POST", "https://openrouter.ai"),
                                      json={"model": model, "provider": "DeepSeek",
                                            "usage": {"prompt_tokens": 30, "completion_tokens": 20, "cost": .00014},
                                            "choices": [{"message": {"content": json.dumps(written)}}]})
            send.side_effect = [response, authored]
            queued = queue("approve", "teaching")
            self.assertEqual(queued.status_code, 202, queued.text)
            authored_id = queued.json()["id"]
            job = self.client.get(f"/api/deck-jobs/{authored_id}").json()
            self.assertEqual(job["status"], "finished", job)
            self.assertAlmostEqual(job["paid_openrouter_cost_pkr"], (.00012 + .00014) * 275)
            result = self.client.get(f"/api/history/{authored_id}").json()
            # The lesson opens on the pyramid's governing question before the authored slides.
            self.assertEqual(result["lesson_slides"][0]["kind"], "opening")
            self.assertEqual(result["lesson_slides"][1]["title"], written["slides"][0]["title"])
            export = self.client.get(f"/api/history/{authored_id}/powerpoint")
            self.assertEqual(export.status_code, 200)
            self.assertEqual(len(Presentation(io.BytesIO(export.content)).slides), 2)
            self.assertEqual(send.call_count, 3)
            settings = {"first_slide": 1, "last_slide": 1, "provider": llm.PAID_OPENROUTER,
                        "model": model, "endpoint": "deepseek", "methods": ["hybrid"]}
            self.assertEqual(self.client.post("/api/evaluation/benchmarks",
                                              data={"settings": json.dumps(settings)}).status_code, 403)
            settings["provider"] = "openrouter"
            with patch.dict(llm.os.environ, {"OPENROUTER_API_KEY": "free-key"}):
                self.assertEqual(self.client.post("/api/evaluation/benchmarks",
                                                  data={"settings": json.dumps(settings)}).status_code, 400)

    def test_benchmark_owner_can_download_powerpoint_for_a_method_run(self):
        benchmark_id = self.benchmark()
        url = f"/api/evaluation/benchmarks/{benchmark_id}"
        run_id = self.client.get(url).json()["rows"][0]["run_id"]
        export = f"{url}/plan/{run_id}/powerpoint"
        response = self.client.get(export)
        self.assertEqual(response.status_code, 200)
        deck = Presentation(io.BytesIO(response.content))
        text = "\n".join(shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)
        self.assertIn("intermediate vertex", text)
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
        saved_upload = next(server.UPLOADS.glob("*.pptx"))
        self.assertEqual(saved_upload.read_bytes(), payload)

        fingerprint = hashlib.sha256(payload).hexdigest()
        checked = self.client.post("/api/uploads/check", json={"sha256": fingerprint})
        self.assertEqual(checked.status_code, 200, checked.text)
        self.assertEqual(checked.json(), {"duplicate": True})

        different = self.client.post("/api/uploads/check", json={"sha256": hashlib.sha256(b"different").hexdigest()})
        self.assertEqual(different.json(), {"duplicate": False})

    def test_main_upload_defaults_to_title_hybrid(self):
        with patch.object(server, "run_deck", return_value={"slides": []}) as run_deck:
            response = self.client.post(
                "/api/run",
                files={"file": ("lecture.pptx", b"test source")},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(run_deck.call_args.args[1], "hybrid")

        legacy_upload = legacy_server.UploadFile(filename="lecture.pptx", file=io.BytesIO(b"test source"))
        with patch.object(legacy_server, "run_deck", return_value={"slides": []}) as legacy_run, \
                patch.object(legacy_server.accounts, "save_run", return_value="shared-run", create=True):
            legacy_server.run(file=legacy_upload, user={"id": self.owner})
        self.assertEqual(legacy_run.call_args.args[1], "hybrid")

    def test_main_history_lists_every_method_from_main_storage_only(self):
        created_at = "2026-01-01T00:00:00+00:00"
        entries = [
            (server.OUTPUTS, "main-hybrid", "hybrid-deck.pptx", "hybrid"),
            (server.OUTPUTS, "main-single", "single-deck.pptx", "single"),
            (server.EVALUATION_OUTPUTS / str(self.owner), "evaluation-hybrid", "evaluation.pptx", "hybrid"),
        ]
        for root, run_id, filename, approach in entries:
            root.mkdir(parents=True, exist_ok=True)
            (root / f"{run_id}.json").write_text(json.dumps({
                "run_id": run_id,
                "source_name": filename,
                "transformed_at": created_at,
                "slides": [{"title": "Saved slide"}],
                "meta": {"approach": approach},
            }), encoding="utf-8")
            (root / f"{run_id}.meta.json").write_text(json.dumps({
                "id": run_id, "filename": filename, "transformed_at": created_at,
            }), encoding="utf-8")

        response = self.client.get("/api/history")
        self.assertEqual(response.status_code, 200, response.text)
        runs = {run["id"]: run["approach"] for run in response.json()["runs"]}
        self.assertEqual(runs, {"main-hybrid": "hybrid", "main-single": "single"})
        self.assertEqual(self.client.get("/api/history/main-single").status_code, 200)
        self.assertEqual(self.client.get("/api/history/evaluation-hybrid").status_code, 200)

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


class PreferredCompositionTests(unittest.TestCase):
    def test_newest_current_teaching_deck_is_shared_and_stale_or_failed_runs_are_ignored(self):
        from app.evaluation_api import preferred_composition
        from evaluation.compose_benchmark import COMPOSITION_REVISION

        with TemporaryDirectory() as directory:
            batch = Path(directory)
            def run(execution, started, **row):
                folder = batch / "composition" / "plan1" / "runs" / execution
                folder.mkdir(parents=True)
                (folder / "teaching.pptx").write_bytes(b"deck")
                entry = {"method": "teaching", "status": "success", "artifact": "teaching.pptx",
                         "composition_revision": COMPOSITION_REVISION, "started_at": started, **row}
                (folder / "results.json").write_text(json.dumps([entry]), encoding="utf-8")
                return folder

            self.assertIsNone(preferred_composition(batch, "plan1"))
            run("aaaaaaaaaaaa", "2026-01-01T00:00:00", composition_revision=COMPOSITION_REVISION - 1)
            run("bbbbbbbbbbbb", "2026-01-03T00:00:00", status="failed")
            self.assertIsNone(preferred_composition(batch, "plan1"))
            older = run("cccccccccccc", "2026-01-02T00:00:00")
            newest = run("dddddddddddd", "2026-01-04T00:00:00")
            folder, row = preferred_composition(batch, "plan1")
            self.assertEqual(folder, newest)
            self.assertNotEqual(folder, older)
            self.assertEqual(row["artifact"], "teaching.pptx")
