"""Exact-match check: every formula and defined term from the deck must appear in the plan."""
import re

from app.pipeline.extract import formulas


def _norm(s):
    return re.sub(r"\s+", " ", s).strip()


def find_missed(units, terms, plan_text):
    plan = _norm(plan_text)
    plan_low = plan.lower()
    missed = [f for f in formulas(units) if _norm(f) not in plan]
    missed += [t for t in terms if _norm(t).lower() not in plan_low]
    return list(dict.fromkeys(missed))