"""Baseline 1: one model call builds the whole pyramid."""
from app import llm
from app.pipeline.check_ids import is_tree
from app.pipeline.extract import units_text


def build_pyramid(units, stats):
    return llm.ask_json(llm.prompt("single.txt", UNITS=units_text(units)), "deck", stats, validate=is_tree)
