import base64
import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from app.pipeline.run_deck import make_slides
from app.pptx_export import render_composition
from app.slide_composition import compose, lesson_cards


def visual(uid, size):
    image = BytesIO()
    Image.new("RGB", size, "white").save(image, format="PNG")
    return {"id": uid, "data_url": "data:image/png;base64," + base64.b64encode(image.getvalue()).decode()}


class SlideCompositionTests(unittest.TestCase):
    def fixture(self):
        units = [
            {"id": "S1.1", "text": "Interest increases the amount owed.\nA budget tracks monthly income and expenses."},
            {"id": "S1.2", "text": "Interest balances shown in the diagram."},
            {"id": "S2.1", "text": "Revenue enters the account when customers pay."},
            {"id": "S2.2", "text": "The chart shows revenue over time."},
        ]
        visuals = [visual("S1.2", (160, 240)), visual("S2.2", (360, 120))]
        tree = {"question": "How can we track cash?", "setup": "Predict when the balance changes.",
                "ids": [], "children": [{"question": "How does the balance change?",
                                          "ids": [unit["id"] for unit in units], "children": []}]}
        return {"pyramid": tree, "ids": [unit["id"] for unit in units], "visuals": visuals,
                "slides": make_slides(tree, units, visuals)}

    def test_images_keep_aspect_ratio_and_related_context_in_editable_deck(self):
        result = self.fixture()
        scenes, _ = compose(result, "rules", {})
        pptx, quality = render_composition(result, scenes)
        receipts = quality["image_placements"]
        self.assertEqual([image["placement"] for image in receipts], ["beside", "full"])
        self.assertEqual([image["caption_source"] for image in receipts], ["S1.1", "S2.1"])
        self.assertEqual(quality["source_in_notes_or_on_slide"], 4)
        self.assertEqual(quality["image_bounds_violations"], 0)
        self.assertEqual(quality["images_embedded"], 2)
        self.assertLess(quality["max_image_aspect_error"], 0.001)
        deck = Presentation(BytesIO(pptx))
        pictures = [shape for slide in deck.slides for shape in slide.shapes
                    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
        self.assertEqual([picture.name for picture in pictures], ["Source visual S1.2", "Source visual S2.2"])
        notes = "\n".join(slide.notes_slide.notes_text_frame.text for slide in deck.slides)
        self.assertIn("A budget tracks monthly income and expenses.", notes)

    def test_legacy_ids_are_restored_and_author_citation_and_number_issues_are_flagged(self):
        result = self.fixture()
        for card in result["slides"]:
            for item in card["content"]:
                item.pop("source_id")
        scenes, _ = compose(result, "rules", {})
        _, quality = render_composition(result, scenes)
        self.assertEqual(quality["source_in_notes_or_on_slide"], 4)
        self.assertEqual(quality["images_with_same_page_context"], 2)
        authored = {"slides": [{"kind": "explain", "title": "When does cash move?",
                                "sources": ["B999"], "blocks": [{"text": "Cash moves after 99 days."}]}]}
        def respond(prompt, lane, stats, *, validate, validation_feedback):
            self.assertTrue(validate(authored))
            return authored
        stats = {}
        with patch("app.slide_orchestration.llm.ask_json", side_effect=respond) as send:
            scenes, _ = compose(result, "hybrid", stats)
        send.assert_called_once()
        self.assertFalse(scenes[0]["section_refs"])
        self.assertIn("numbers", {item["code"] for item in stats["composition_review_notes"]})
        self.assertIn("citations", {item["code"] for item in stats["composition_review_notes"]})
        pptx, quality = render_composition(result, scenes)
        self.assertEqual(quality["source_in_notes_or_on_slide"], 4)
        slide = Presentation(BytesIO(pptx)).slides[0]
        self.assertIn("Cash moves after 99 days.", " ".join(shape.text for shape in slide.shapes if shape.has_text_frame))
        self.assertIn("99", slide.notes_slide.notes_text_frame.text)
        self.assertIn("Review notes", slide.notes_slide.notes_text_frame.text)

    def test_long_author_explanations_move_to_notes_without_multiplying_slides(self):
        result = self.fixture()
        text = ("Track interest separately from cash receipts. Check which event changed the balance before "
                "deciding how to update the forecast. A budget gives you a place to compare these effects.")
        story = {"deck": [{"role": "explanation", "headline": "Cash", "source": "s1.1",
                           "body": [text for _ in range(5)], "visuals": ["unavailable-chart"]}]}
        def send(_, __, ___, *, validate, validation_feedback):
            self.assertTrue(validate(story), validation_feedback())
            return story

        with patch("app.slide_orchestration.llm.ask_json", side_effect=send):
            scenes, _ = compose(result, "hybrid", {})
        self.assertEqual(len(scenes), 1)
        self.assertEqual(len(scenes[0]["authored_blocks"]), 2)
        self.assertIn(text, scenes[0]["presenter_notes"])
        self.assertEqual(scenes[0]["section_refs"], ["B2"])
        payload, quality = render_composition(result, scenes)
        self.assertIn(text, Presentation(BytesIO(payload)).slides[0].notes_slide.notes_text_frame.text)
        self.assertLessEqual(quality["authored_max_body_words"], 44)
        self.assertEqual(quality["images_embedded"], 0)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)
        self.assertEqual(quality["source_in_notes_or_on_slide"], 4)

    def test_dense_group_preserves_distinct_source_pages(self):
        units = [{"id": f"S{page}.{index}", "title": f"Source topic {page}",
                  "text": f"Page {page} contains source detail {index}."}
                 for page in (1, 2) for index in range(1, 8)]
        ids = [unit["id"] for unit in units]
        pyramid = {"question": "How does the algorithm work?", "ids": ids, "children": []}
        result = {"pyramid": pyramid, "ids": ids, "slides": make_slides(pyramid, units, [])}
        scenes, _ = compose(result, "rules", {})
        self.assertEqual([scene["title"] for scene in scenes if scene["role"] == "explanation"
                          and not scene["title"].endswith("(continued)")], ["Source topic 1", "Source topic 2"])
        payload, quality = render_composition(result, scenes)
        self.assertEqual(len(Presentation(BytesIO(payload)).slides), len(scenes))
        self.assertEqual(quality["source_in_notes_or_on_slide"], len(ids))

    def test_source_pages_split_across_questions_still_share_one_slide(self):
        units = [{"id": f"S{page}.{index}", "title": f"Topic {page}",
                  "text": f"Page {page} contains detail {index}."}
                 for page in range(1, 38) for index in range(1, 5)]
        ids = [unit["id"] for unit in units]
        pyramid = {"question": "How does the algorithm work?", "ids": [], "children": [
            {"question": f"What happens in part {index + 1}?", "ids": ids[index::2], "children": []}
            for index in range(2)
        ]}
        result = {"pyramid": pyramid, "ids": ids, "slides": make_slides(pyramid, units, [])}
        for method in ("linear", "rules"):
            with self.subTest(method=method):
                scenes, _ = compose(result, method, {})
                self.assertEqual(len(scenes), 38)
                self.assertEqual({uid for scene in scenes for uid in scene.get("notes", {})}, set(ids))

    def test_questions_frame_the_source_without_extra_teaching_pages(self):
        definition = "Let dij(k) be the best distance using only the first k intermediate vertices."
        recurrence = "dij(k) = min(dij(k−1), dik(k−1) + dkj(k−1))"
        code = "FLOYD(W)\n1   for k = 1 to n\n2       run an update\n3   return D"
        units = [
            {"id": "S1.1", "title": "Distance table", "text": definition},
            {"id": "S2.1", "title": "The recurrence", "text": recurrence},
            {"id": "S3.1", "title": "Pseudocode", "text": code},
            {"id": "S3.2", "title": "Pseudocode", "text": "Compute the distance matrix after considering each intermediate vertex."},
        ]
        ids = [unit["id"] for unit in units]
        hook = "Can a route through another vertex shorten a distance?"
        transition = "How does the distance table change when we allow one more stop?"
        pyramid = {"question": hook, "ids": [],
                   "children": [{"question": transition, "ids": ids, "children": []}]}
        result = {"pyramid": pyramid, "ids": ids, "slides": make_slides(pyramid, units, [])}
        scenes, _ = compose(result, "rules", {})
        cards = lesson_cards(scenes)
        self.assertEqual(cards[0]["title"], hook)
        self.assertEqual(sum(card.get("question") == transition for card in cards), 1)
        self.assertTrue(all(not card["title"].endswith("?") for card in cards[1:]))
        self.assertEqual(len(cards), 4)
        self.assertEqual(cards[-1]["kind"], "procedure")
        payload, quality = render_composition(result, scenes)
        text = "\n".join(shape.text for slide in Presentation(BytesIO(payload)).slides for shape in slide.shapes
                         if shape.has_text_frame)
        for expected in (definition, recurrence, "2       run an update"):
            self.assertIn(expected, text)
        self.assertEqual(quality["recap_slides"], 0)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)

    def test_density_budget_preserves_full_source_and_keeps_code_readable(self):
        long_claim = ("A path can be stored with a predecessor table that keeps the previous vertex for each source "
                      "and destination and then allows the program to recover the full route by tracing those links "
                      "from the destination back to the source.")
        code_lines = ["TRACE(p, i, j)"] + [f"{index}    execute step {index}" for index in range(1, 14)]
        code = "\n".join(code_lines)
        units = [{"id": "S1.1", "title": "Predecessors", "text": long_claim},
                 {"id": "S2.1", "title": "Trace a path", "text": code}]
        ids = [item["id"] for item in units]
        pyramid = {"question": "How do we recover a route?", "ids": ids, "children": []}
        result = {"pyramid": pyramid, "ids": ids, "slides": make_slides(pyramid, units, [])}
        scenes, _ = compose(result, "rules", {})
        cards = lesson_cards(scenes, include_notes=True)
        previews = [item for card in cards for item in card["content"]]
        self.assertTrue(any(item["text"].endswith("…") for item in previews))
        displayed_code = [line for item in previews if item.get("format") == "code" for line in item["text"].splitlines()]
        self.assertEqual(displayed_code, code_lines[:len(displayed_code)])
        self.assertGreater(len(displayed_code), 0)
        self.assertLessEqual(len(displayed_code), 6)
        self.assertEqual(len(cards), 3)
        self.assertIn(long_claim, [note["text"] for card in cards for note in card.get("notes", [])])
        payload, quality = render_composition(result, scenes)
        self.assertEqual(quality["prose_over_budget"], 0)
        self.assertEqual(quality["code_over_budget"], 0)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)
        deck = Presentation(BytesIO(payload))
        notes = "\n".join(slide.notes_slide.notes_text_frame.text for slide in deck.slides)
        self.assertIn(code, notes)

    def test_author_controls_slide_sequence_and_keeps_exact_source_in_notes(self):
        result = self.fixture()
        story = {"pyramid": {"answer": "Cash changes when money moves",
                             "pillars": ["Separate sales from receipts", "Track interest separately"],
                             "sources": ["B2", "B3"]}, "slides": [
            {"kind": "challenge", "title": "Did today's sale change the cash balance?",
             "sources": ["B3"], "hypothetical": True,
             "blocks": [{"text": "A client has accepted an invoice, but has not paid it yet."}]},
            {"kind": "reveal", "title": "An invoice is not a cash payment",
             "sources": ["B3"], "hypothetical": True,
             "blocks": [{"text": "The balance changes when money actually arrives. Check the payment date before counting the sale as cash."}]},
            {"kind": "compare", "title": "Track cash and debt separately",
             "sources": ["B2", "B3"],
             "blocks": [{"label": "Cash", "text": "Look for when the customer pays."},
                        {"label": "Debt", "text": "Look for how interest changes what you owe."}]},
        ]}
        for method in ("single", "hybrid", "teaching"):
            with self.subTest(method=method), patch("app.slide_orchestration.llm.ask_json", return_value=story) as author:
                scenes, _ = compose(result, method, {})
                self.assertIn("How can we track cash?", author.call_args.args[0])
                self.assertEqual([scene["role"] for scene in scenes], ["challenge", "reveal", "compare"])
                self.assertIn("Lesson pyramid", scenes[0]["presenter_notes"])
                self.assertEqual(lesson_cards(scenes)[0]["content"][0]["text"],
                                 story["slides"][0]["blocks"][0]["text"])
                payload, quality = render_composition(result, scenes)
                slides = Presentation(BytesIO(payload)).slides
                self.assertEqual(quality["authored_slides"], 3)
                self.assertEqual(quality["pyramid_maps"], 0)
                self.assertEqual(quality["relationship_diagrams"], 1)
                self.assertEqual(quality["challenge_slides"], 1)
                self.assertEqual(quality["source_in_notes_or_on_slide"], 4)
                self.assertEqual(quality["fitted_overflow_boxes"], 0)
                self.assertEqual(quality["images_embedded"], 0)
                self.assertIn("Revenue enters the account when customers pay.", slides[0].notes_slide.notes_text_frame.text)
                visible = " ".join(" ".join(shape.text.split()) for shape in slides[1].shapes if shape.has_text_frame)
                self.assertIn("The balance changes when money actually arrives.", visible)
                self.assertIn(story["slides"][1]["blocks"][0]["text"], slides[1].notes_slide.notes_text_frame.text)
        story["slides"][0]["hypothetical"] = False
        stats = {}
        with patch("app.slide_orchestration.llm.ask_json", return_value=story):
            scenes, _ = compose(result, "teaching", stats)
        self.assertEqual(len(scenes), 3)
        self.assertTrue(any(note["code"] == "teaching" and note["slide"] == 2
                            for note in stats["composition_review_notes"]))

import base64
import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from app.pipeline.run_deck import make_slides
from app.pptx_export import render_composition
from app.slide_composition import compose, lesson_cards


def visual(uid, size):
    image = BytesIO()
    Image.new("RGB", size, "white").save(image, format="PNG")
    return {"id": uid, "data_url": "data:image/png;base64," + base64.b64encode(image.getvalue()).decode()}


class SlideCompositionTests(unittest.TestCase):
    def compose_body(self, result, method, stats=None):
        """Compose an authored lesson and return the slides between its opening and closing bookends."""
        scenes, _ = compose(result, method, {} if stats is None else stats)
        self.assertEqual(scenes[0]["layout"], "opening")
        return scenes[1:-1] if scenes[-1]["role"] == "argument" else scenes[1:]

    def fixture(self):
        units = [
            {"id": "S1.1", "text": "Interest increases the amount owed.\nA budget tracks monthly income and expenses."},
            {"id": "S1.2", "text": "Interest balances shown in the diagram."},
            {"id": "S2.1", "text": "Revenue enters the account when customers pay."},
            {"id": "S2.2", "text": "The chart shows revenue over time."},
        ]
        visuals = [visual("S1.2", (160, 240)), visual("S2.2", (360, 120))]
        tree = {"question": "How can we track cash?", "setup": "Predict when the balance changes.",
                "ids": [], "children": [{"question": "How does the balance change?",
                                          "ids": [unit["id"] for unit in units], "children": []}]}
        return {"pyramid": tree, "ids": [unit["id"] for unit in units], "visuals": visuals,
                "slides": make_slides(tree, units, visuals)}

    def test_images_keep_aspect_ratio_and_related_context_in_editable_deck(self):
        result = self.fixture()
        scenes, _ = compose(result, "rules", {})
        pptx, quality = render_composition(result, scenes)
        receipts = quality["image_placements"]
        self.assertEqual([image["placement"] for image in receipts], ["beside", "full"])
        self.assertEqual([image["caption_source"] for image in receipts], ["S1.1", "S2.1"])
        self.assertEqual(quality["source_in_notes_or_on_slide"], 4)
        self.assertEqual(quality["image_bounds_violations"], 0)
        self.assertEqual(quality["images_embedded"], 2)
        self.assertLess(quality["max_image_aspect_error"], 0.001)
        deck = Presentation(BytesIO(pptx))
        pictures = [shape for slide in deck.slides for shape in slide.shapes
                    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
        self.assertEqual([picture.name for picture in pictures], ["Source visual S1.2", "Source visual S2.2"])
        notes = "\n".join(slide.notes_slide.notes_text_frame.text for slide in deck.slides)
        self.assertIn("A budget tracks monthly income and expenses.", notes)

    def test_legacy_ids_are_restored_and_author_citation_and_number_issues_are_flagged(self):
        result = self.fixture()
        for card in result["slides"]:
            for item in card["content"]:
                item.pop("source_id")
        scenes, _ = compose(result, "rules", {})
        _, quality = render_composition(result, scenes)
        self.assertEqual(quality["source_in_notes_or_on_slide"], 4)
        self.assertEqual(quality["images_with_same_page_context"], 2)
        authored = {"slides": [{"kind": "explain", "title": "When does cash move?",
                                "sources": ["B999"], "blocks": [{"text": "Cash moves after 99 days."}]}]}
        def respond(prompt, lane, stats, *, validate, validation_feedback):
            self.assertTrue(validate(authored))
            return authored
        stats = {}
        with patch("app.slide_orchestration.llm.ask_json", side_effect=respond) as send:
            scenes = self.compose_body(result, "hybrid", stats)
        send.assert_called_once()
        self.assertFalse(scenes[0]["section_refs"])
        self.assertIn("numbers", {item["code"] for item in stats["composition_review_notes"]})
        self.assertIn("citations", {item["code"] for item in stats["composition_review_notes"]})
        pptx, quality = render_composition(result, scenes)
        self.assertEqual(quality["source_in_notes_or_on_slide"], 4)
        slide = Presentation(BytesIO(pptx)).slides[0]
        self.assertIn("Cash moves after 99 days.", " ".join(shape.text for shape in slide.shapes if shape.has_text_frame))
        self.assertIn("99", slide.notes_slide.notes_text_frame.text)
        self.assertIn("Review notes", slide.notes_slide.notes_text_frame.text)

    def test_long_author_explanations_move_to_notes_without_multiplying_slides(self):
        result = self.fixture()
        text = ("Track interest separately from cash receipts. Check which event changed the balance before "
                "deciding how to update the forecast. A budget gives you a place to compare these effects.")
        story = {"deck": [{"role": "explanation", "headline": "Cash", "source": "s1.1",
                           "body": [text for _ in range(5)], "visuals": ["unavailable-chart"]}]}
        def send(_, __, ___, *, validate, validation_feedback):
            self.assertTrue(validate(story), validation_feedback())
            return story

        with patch("app.slide_orchestration.llm.ask_json", side_effect=send):
            scenes = self.compose_body(result, "hybrid")
        self.assertEqual(len(scenes), 1)
        self.assertEqual(len(scenes[0]["authored_blocks"]), 2)
        self.assertIn(text, scenes[0]["presenter_notes"])
        self.assertEqual(scenes[0]["section_refs"], ["B2"])
        payload, quality = render_composition(result, scenes)
        self.assertIn(text, Presentation(BytesIO(payload)).slides[0].notes_slide.notes_text_frame.text)
        self.assertLessEqual(quality["authored_max_body_words"], 44)
        self.assertEqual(quality["images_embedded"], 0)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)
        self.assertEqual(quality["source_in_notes_or_on_slide"], 4)

    def test_visible_points_keep_complete_sentences_without_ellipses(self):
        result = self.fixture()
        sentence = ("Ownership states clearly who bears the risk and who shares the reward when the venture grows, "
                    "admits new investors, hires employees, raises debt, or changes its ownership structure over "
                    "the coming years.")
        story = {"deck": [{"role": "explanation", "headline": "Ownership", "source": "s1.1",
                           "body": [sentence]}]}
        with patch("app.slide_orchestration.llm.ask_json", return_value=story):
            scenes = self.compose_body(result, "hybrid")
        self.assertEqual(scenes[0]["authored_blocks"][0]["text"], sentence)
        payload, quality = render_composition(result, scenes)
        slide = Presentation(BytesIO(payload)).slides[0]
        visible = " ".join(" ".join(shape.text for shape in slide.shapes if shape.has_text_frame).split())
        self.assertIn(sentence, visible)
        self.assertNotIn("…", visible)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)

    def test_dense_group_preserves_distinct_source_pages(self):
        units = [{"id": f"S{page}.{index}", "title": f"Source topic {page}",
                  "text": f"Page {page} contains source detail {index}."}
                 for page in (1, 2) for index in range(1, 8)]
        ids = [unit["id"] for unit in units]
        pyramid = {"question": "How does the algorithm work?", "ids": ids, "children": []}
        result = {"pyramid": pyramid, "ids": ids, "slides": make_slides(pyramid, units, [])}
        scenes, _ = compose(result, "rules", {})
        self.assertEqual([scene["title"] for scene in scenes if scene["role"] == "explanation"
                          and not scene["title"].endswith("(continued)")], ["Source topic 1", "Source topic 2"])
        payload, quality = render_composition(result, scenes)
        self.assertEqual(len(Presentation(BytesIO(payload)).slides), len(scenes))
        self.assertEqual(quality["source_in_notes_or_on_slide"], len(ids))

    def test_source_pages_split_across_questions_still_share_one_slide(self):
        units = [{"id": f"S{page}.{index}", "title": f"Topic {page}",
                  "text": f"Page {page} contains detail {index}."}
                 for page in range(1, 38) for index in range(1, 5)]
        ids = [unit["id"] for unit in units]
        pyramid = {"question": "How does the algorithm work?", "ids": [], "children": [
            {"question": f"What happens in part {index + 1}?", "ids": ids[index::2], "children": []}
            for index in range(2)
        ]}
        result = {"pyramid": pyramid, "ids": ids, "slides": make_slides(pyramid, units, [])}
        for method in ("linear", "rules"):
            with self.subTest(method=method):
                scenes, _ = compose(result, method, {})
                self.assertEqual(len(scenes), 38)
                self.assertEqual({uid for scene in scenes for uid in scene.get("notes", {})}, set(ids))

    def test_questions_frame_the_source_without_extra_teaching_pages(self):
        definition = "Let dij(k) be the best distance using only the first k intermediate vertices."
        recurrence = "dij(k) = min(dij(k−1), dik(k−1) + dkj(k−1))"
        code = "FLOYD(W)\n1   for k = 1 to n\n2       run an update\n3   return D"
        units = [
            {"id": "S1.1", "title": "Distance table", "text": definition},
            {"id": "S2.1", "title": "The recurrence", "text": recurrence},
            {"id": "S3.1", "title": "Pseudocode", "text": code},
            {"id": "S3.2", "title": "Pseudocode", "text": "Compute the distance matrix after considering each intermediate vertex."},
        ]
        ids = [unit["id"] for unit in units]
        hook = "Can a route through another vertex shorten a distance?"
        transition = "How does the distance table change when we allow one more stop?"
        pyramid = {"question": hook, "ids": [],
                   "children": [{"question": transition, "ids": ids, "children": []}]}
        result = {"pyramid": pyramid, "ids": ids, "slides": make_slides(pyramid, units, [])}
        scenes, _ = compose(result, "rules", {})
        cards = lesson_cards(scenes)
        self.assertEqual(cards[0]["title"], hook)
        self.assertEqual(sum(card.get("question") == transition for card in cards), 1)
        self.assertTrue(all(not card["title"].endswith("?") for card in cards[1:]))
        self.assertEqual(len(cards), 4)
        self.assertEqual(cards[-1]["kind"], "procedure")
        payload, quality = render_composition(result, scenes)
        text = "\n".join(shape.text for slide in Presentation(BytesIO(payload)).slides for shape in slide.shapes
                         if shape.has_text_frame)
        for expected in (definition, recurrence, "2       run an update"):
            self.assertIn(expected, text)
        self.assertEqual(quality["recap_slides"], 0)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)

    def test_density_budget_preserves_full_source_and_keeps_code_readable(self):
        long_claim = ("A path can be stored with a predecessor table that keeps the previous vertex for each source "
                      "and destination and then allows the program to recover the full route by tracing those links "
                      "from the destination back to the source.")
        code_lines = ["TRACE(p, i, j)"] + [f"{index}    execute step {index}" for index in range(1, 14)]
        code = "\n".join(code_lines)
        units = [{"id": "S1.1", "title": "Predecessors", "text": long_claim},
                 {"id": "S2.1", "title": "Trace a path", "text": code}]
        ids = [item["id"] for item in units]
        pyramid = {"question": "How do we recover a route?", "ids": ids, "children": []}
        result = {"pyramid": pyramid, "ids": ids, "slides": make_slides(pyramid, units, [])}
        scenes, _ = compose(result, "rules", {})
        cards = lesson_cards(scenes, include_notes=True)
        previews = [item for card in cards for item in card["content"]]
        self.assertTrue(any(item["text"].endswith("…") for item in previews))
        displayed_code = [line for item in previews if item.get("format") == "code" for line in item["text"].splitlines()]
        self.assertEqual(displayed_code, code_lines[:len(displayed_code)])
        self.assertGreater(len(displayed_code), 0)
        self.assertLessEqual(len(displayed_code), 6)
        self.assertEqual(len(cards), 3)
        self.assertIn(long_claim, [note["text"] for card in cards for note in card.get("notes", [])])
        payload, quality = render_composition(result, scenes)
        self.assertEqual(quality["prose_over_budget"], 0)
        self.assertEqual(quality["code_over_budget"], 0)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)
        deck = Presentation(BytesIO(payload))
        notes = "\n".join(slide.notes_slide.notes_text_frame.text for slide in deck.slides)
        self.assertIn(code, notes)

    def test_author_controls_slide_sequence_and_keeps_exact_source_in_notes(self):
        result = self.fixture()
        story = {"pyramid": {"answer": "Cash changes when money moves",
                             "pillars": ["Separate sales from receipts", "Track interest separately"],
                             "sources": ["B2", "B3"]}, "slides": [
            {"kind": "challenge", "title": "Did today's sale change the cash balance?",
             "sources": ["B3"], "hypothetical": True,
             "blocks": [{"text": "A client has accepted an invoice, but has not paid it yet."}]},
            {"kind": "reveal", "title": "An invoice is not a cash payment",
             "sources": ["B3"], "hypothetical": True,
             "blocks": [{"text": "The balance changes when money actually arrives. Check the payment date before counting the sale as cash."}]},
            {"kind": "compare", "title": "Track cash and debt separately",
             "sources": ["B2", "B3"],
             "blocks": [{"label": "Cash", "text": "Look for when the customer pays."},
                        {"label": "Debt", "text": "Look for how interest changes what you owe."}]},
        ]}
        for method in ("single", "hybrid", "teaching"):
            with self.subTest(method=method), patch("app.slide_orchestration.llm.ask_json", return_value=story) as author:
                scenes = self.compose_body(result, method)
                self.assertIn("How can we track cash?", author.call_args.args[0])
                self.assertEqual([scene["role"] for scene in scenes], ["challenge", "reveal", "compare"])
                self.assertIn("Lesson pyramid", scenes[0]["presenter_notes"])
                self.assertEqual(lesson_cards(scenes)[0]["content"][0]["text"],
                                 story["slides"][0]["blocks"][0]["text"])
                payload, quality = render_composition(result, scenes)
                slides = Presentation(BytesIO(payload)).slides
                self.assertEqual(quality["authored_slides"], 3)
                self.assertEqual(quality["pyramid_maps"], 0)
                self.assertEqual(quality["relationship_diagrams"], 1)
                self.assertEqual(quality["challenge_slides"], 1)
                self.assertEqual(quality["source_in_notes_or_on_slide"], 4)
                self.assertEqual(quality["fitted_overflow_boxes"], 0)
                self.assertEqual(quality["images_embedded"], 0)
                self.assertIn("Revenue enters the account when customers pay.", slides[0].notes_slide.notes_text_frame.text)
                visible = " ".join(" ".join(shape.text.split()) for shape in slides[1].shapes if shape.has_text_frame)
                self.assertIn("The balance changes when money actually arrives.", visible)
                self.assertIn(story["slides"][1]["blocks"][0]["text"], slides[1].notes_slide.notes_text_frame.text)
        story["slides"][0]["hypothetical"] = False
        stats = {}
        with patch("app.slide_orchestration.llm.ask_json", return_value=story):
            scenes = self.compose_body(result, "teaching", stats)
        self.assertEqual(len(scenes), 3)
        self.assertTrue(any(note["code"] == "teaching" and note["slide"] == 2
                            for note in stats["composition_review_notes"]))

    def test_overview_map_and_embedded_bridge_explain_the_claim_dependencies(self):
        result = self.fixture()
        story = {"pyramid": {"answer": "Cash changes when money moves", "pillars": [
            {"claim": "Separate sales from receipts", "question": "Why are they different?",
             "relation": "only if", "parts": ["Find the payment date", "Exclude unpaid invoices"],
             "return": "This keeps cash timing visible."},
            {"claim": "Track interest separately", "question": "Why?",
             "relation": "because", "parts": ["Interest changes debt", "Cash does not change"],
             "return": "This explains the remaining balance."},
        ], "sources": ["B2", "B3"]}, "slides": [
            {"kind": "explain", "title": "Cash changes when money moves", "sources": ["B2"],
             "map": {"claim": "Cash changes when money moves",
                     "parts": ["Separate sales from receipts", "Track interest separately"]},
             "blocks": [{"text": "Revenue enters the account only when customers pay."}]},
            {"kind": "explain", "pillar": 1, "title": "Separate sales from receipts", "sources": ["B2"],
             "bridge": {"parent": "Cash changes when money moves", "link": "only if",
                        "claim": "Separate sales from receipts",
                        "parts": ["Find the payment date", "Exclude unpaid invoices"],
                        "return": "This keeps cash timing visible."},
             "blocks": [{"label": "Executive summary",
                         "text": "The executive summary summarizes all sections in 2-3 pages and must be precise and compelling."},
                        {"label": "Ownership",
                         "text": "Ownership states the type of business and equity positions for owners, employees and financiers."}]},
        ]}
        with patch("app.slide_orchestration.llm.ask_json", return_value=story):
            scenes = self.compose_body(result, "teaching")
        self.assertEqual(scenes[0]["overview"]["parts"],
                         ["Separate sales from receipts", "Track interest separately"])
        self.assertEqual(scenes[1]["bridge"]["parent"], "Cash changes when money moves")
        self.assertEqual(scenes[1]["pillar"], "Separate sales from receipts")
        self.assertIn("Claim map: Cash changes when money moves", scenes[1]["presenter_notes"])
        payload, quality = render_composition(result, scenes)
        self.assertEqual(quality["overview_maps"], 1)
        self.assertEqual(quality["embedded_bridges"], 1)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)
        slides = list(Presentation(BytesIO(payload)).slides)
        overview = " ".join(" ".join(shape.text for shape in slides[0].shapes if shape.has_text_frame).split())
        bridge = " ".join(" ".join(shape.text for shape in slides[1].shapes if shape.has_text_frame).split())
        self.assertIn("Separate sales from receipts", overview)
        self.assertIn("ONLY IF", bridge)
        self.assertIn("Exclude unpaid invoices", bridge)
        self.assertIn("executive summary summarizes all sections", bridge)
        self.assertIn("equity positions for owners", bridge)
        self.assertNotIn("…", bridge)
        rendered_bridge = slides[1]
        self.assertGreaterEqual(sum(shape.name == "Subtopic bullet" for shape in rendered_bridge.shapes), 2)
        self.assertEqual(sum(shape.name == "Subtopic divider" for shape in rendered_bridge.shapes), 1)
        self.assertEqual(lesson_cards(scenes)[1]["bridge"]["link"], "only if")

        # If the author omitted the bridge, the stored spine attaches it to the first branch slide.
        story["slides"][1].pop("bridge")
        with patch("app.slide_orchestration.llm.ask_json", return_value=story):
            fallback = self.compose_body(result, "teaching")
        self.assertEqual(fallback[1]["bridge"]["parent"], "Cash changes when money moves")
        self.assertEqual(fallback[1]["bridge"]["parts"],
                         ["Find the payment date", "Exclude unpaid invoices"])

    def test_diagrams_follow_pyramid_levels_instead_of_every_slide(self):
        result = self.fixture()
        answer = "A strong idea can still fail without a written plan"
        story = {"pyramid": {"answer": answer, "pillars": [
            {"claim": "Separate sales from receipts", "relation": "only if",
             "parts": ["Find the payment date", "Exclude unpaid invoices"]},
            {"claim": "Track interest separately", "relation": "because",
             "parts": ["Interest changes debt", "Cash does not change"]},
        ], "sources": ["B2", "B3"]}, "slides": [
            {"kind": "explain", "title": "Cash changes when money moves", "sources": ["B2"],
             "map": {"claim": answer, "parts": ["Separate sales from receipts", "Track interest separately"]},
             "blocks": [{"text": "Revenue enters the account only when customers pay."}]},
            {"kind": "explain", "title": "Revenue is recognized before cash arrives", "sources": ["B2"],
             "map": {"claim": answer, "parts": ["Separate sales from receipts", "Track interest separately"]},
             "blocks": [{"text": "An invoice records a sale before the customer pays."}]},
            {"kind": "explain", "pillar": 1, "title": "Separate sales from receipts", "sources": ["B2"],
             "bridge": {"parent": answer, "link": "only if", "claim": "Separate sales from receipts",
                        "parts": ["Find the payment date", "Exclude unpaid invoices"]},
             "blocks": [{"text": "Check the payment date before counting a sale as cash."}]},
            {"kind": "explain", "pillar": 1, "title": "The payment date decides the receipt", "sources": ["B2"],
             "bridge": {"parent": answer, "link": "only if", "claim": "Separate sales from receipts",
                        "parts": ["Find the payment date", "Exclude unpaid invoices"]},
             "blocks": [{"text": "A card receipt can settle later than the sale date."}]},
            {"kind": "explain", "pillar": 2, "title": "Track interest separately", "sources": ["B2"],
             "blocks": [{"text": "Interest changes the debt balance without moving cash."}]},
            {"kind": "explain", "pillar": 2, "title": "Interest accrues without a cash payment", "sources": ["B2"],
             "bridge": {"parent": answer, "link": "because", "claim": "Track interest separately",
                        "parts": ["Interest changes debt", "Cash does not change"]},
             "blocks": [{"text": "Accrued interest raises the debt on the balance sheet."}]},
        ]}
        with patch("app.slide_orchestration.llm.ask_json", return_value=story):
            scenes = self.compose_body(result, "teaching")
        self.assertEqual([bool(scene["overview"]) for scene in scenes], [True, False, False, False, False, False])
        self.assertEqual([bool(scene["bridge"]) for scene in scenes], [False, False, True, False, True, False])
        self.assertNotIn("Claim map:", scenes[3]["presenter_notes"])
        self.assertNotIn("Claim map:", scenes[5]["presenter_notes"])
        self.assertEqual(scenes[0]["overview"]["claim"], answer)
        payload, quality = render_composition(result, scenes)
        self.assertEqual(quality["overview_maps"], 1)
        self.assertEqual(quality["embedded_bridges"], 2)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)
        first = " ".join(shape.text for shape in list(Presentation(BytesIO(payload)).slides)[0].shapes
                         if shape.has_text_frame)
        self.assertIn(answer, first)

    def test_authored_lesson_opens_on_the_question_restores_diagrams_and_closes_on_the_answer(self):
        units = [
            {"id": "S1.1", "title": "Business Life Cycle", "text": "Business Life Cycle"},
            {"id": "S1.2", "title": "Business Life Cycle", "text": "[Text recognized in image]\nSeed\nStart-Up\nGrowth\nMature\nExit"},
            {"id": "S2.1", "title": "Executive Summary", "text": "The executive summary is read first and written last."},
            {"id": "S2.2", "title": "Executive Summary", "text": "[Image or diagram on slide 2; visual preserved.]"},
        ]
        cycle = {**visual("S1.2", (400, 300)), "slide": 1, "ocr_text": "Seed\nStart-Up\nGrowth\nMature\nExit"}
        portrait = {**visual("S2.2", (300, 400)), "slide": 2, "ocr_text": ""}
        tree = {"question": "Why can a great product still fail without a written plan?",
                "setup": "Predict which planning gap is most dangerous.",
                "ids": [], "children": [{"question": "What does a plan cover?",
                                          "ids": [unit["id"] for unit in units], "children": []}]}
        result = {"pyramid": tree, "ids": [unit["id"] for unit in units], "visuals": [cycle, portrait],
                  "slides": make_slides(tree, units, [cycle, portrait])}
        answer = ("A great product can still fail without a written plan because a plan forces clear direction, "
                  "tests the market and secures the resources to deliver")
        story = {"pyramid": {"answer": answer, "pillars": [
            {"claim": "A plan turns an idea into a testable direction", "relation": "only if",
             "parts": ["Purpose and direction are stated explicitly", "Goals and objectives make progress measurable"]},
            {"claim": "A plan secures the resources to deliver", "relation": "requires",
             "parts": ["Financials show funding needs", "The team defines who delivers"]},
        ], "sources": ["B2", "B3"]}, "slides": [
            {"kind": "explain", "title": "A business moves through predictable stages", "sources": ["B2"],
             "blocks": [{"text": "A venture moves from seed and start-up through growth to maturity and exit."}]},
            {"kind": "explain", "title": "The executive summary is written last", "sources": ["B3"],
             "blocks": [{"text": "Readers see the summary first, so it is written once every section is settled."}]},
        ]}
        stats = {}
        with patch("app.slide_orchestration.llm.ask_json", return_value=story):
            scenes, _ = compose(result, "teaching", stats)
        self.assertEqual([scene["role"] for scene in scenes], ["opening", "explain", "explain", "argument"])
        self.assertEqual(scenes[0]["title"], tree["question"])
        self.assertEqual(scenes[0]["setup"], tree["setup"])
        # The labelled cycle diagram returns to its slide; the unlabelled portrait does not decorate the lesson.
        self.assertEqual([image["id"] for image in scenes[1]["images"]], ["S1.2"])
        self.assertEqual(scenes[2]["images"], [])
        # Long claims end at a complete clause instead of an ellipsis.
        self.assertEqual(scenes[-1]["title"], "A great product can still fail without a written plan")
        self.assertEqual([block["text"] for block in scenes[-1]["authored_blocks"]],
                         ["A plan turns an idea into a testable direction", "A plan secures the resources to deliver"])
        self.assertEqual(stats["authored_slides"], 3)
        cards = lesson_cards(scenes)
        self.assertEqual(cards[0]["kind"], "opening")
        payload, quality = render_composition(result, scenes)
        deck = list(Presentation(BytesIO(payload)).slides)
        self.assertEqual(len(deck), 4)
        self.assertEqual(quality["images_embedded"], 1)
        self.assertEqual(quality["pyramid_maps"], 1)
        visible = " ".join(shape.text for slide in deck for shape in slide.shapes if shape.has_text_frame)
        self.assertIn("Predict which planning gap is most dangerous.", visible)
        self.assertNotIn("…", visible)
