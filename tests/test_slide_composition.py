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
        self.assertEqual([image["placement"] for image in receipts], ["beside", "above"])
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

    def test_legacy_source_ids_are_restored_and_model_choices_stay_in_their_section(self):
        result = self.fixture()
        for card in result["slides"]:
            for item in card["content"]:
                item.pop("source_id")
        invalid = {"section": "B2", "layout": "focus", "lead": "B2F1", "support": ["made-up-id"]}
        with patch("app.slide_composition.llm.ask_json", return_value={"slides": [invalid]}):
            scenes, repairs = compose(result, "hybrid", {})
        self.assertEqual(repairs, 1)
        _, quality = render_composition(result, scenes)
        self.assertEqual(quality["source_in_notes_or_on_slide"], 4)
        self.assertEqual(quality["images_with_same_page_context"], 2)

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

    def test_questions_frame_an_explanation_example_and_recap(self):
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
        self.assertEqual(cards[-1]["kind"], "recap")
        self.assertEqual(cards[-1]["question"], hook)
        payload, quality = render_composition(result, scenes)
        text = "\n".join(shape.text for slide in Presentation(BytesIO(payload)).slides for shape in slide.shapes
                         if shape.has_text_frame)
        for expected in (definition, recurrence, "2       run an update", "min(10, 7) = 7"):
            self.assertIn(expected, text)
        self.assertEqual(quality["worked_examples"], 1)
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
        self.assertIn("Source excerpt", [item.get("label") for item in previews])
        self.assertEqual(
            [line for item in previews if item.get("format") == "code" for line in item["text"].splitlines()],
            code_lines,
        )
        self.assertIn(long_claim, [note["text"] for card in cards for note in card.get("notes", [])])
        payload, quality = render_composition(result, scenes)
        self.assertEqual(quality["prose_over_budget"], 0)
        self.assertEqual(quality["code_over_budget"], 0)
        self.assertEqual(quality["fitted_overflow_boxes"], 0)
        deck = Presentation(BytesIO(payload))
        notes = "\n".join(slide.notes_slide.notes_text_frame.text for slide in deck.slides)
        self.assertIn(code, notes)
