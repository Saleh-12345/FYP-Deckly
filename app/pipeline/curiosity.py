"""Ground deterministic questions in the concepts and tensions in the source."""
import re


GENERIC = re.compile(
    r"^(?:what (?:are|is) (?:the )?(?:main|key|core) (?:ideas|topics|concepts)|"
    r"what should (?:you|we) (?:understand|know|remember) about|"
    r"what (?:can|will) (?:we|you) learn (?:about|from)|"
    r"what (?:connects|ties together) these ideas)", re.I
)
WORDS = re.compile(r"[^\W_]+")
QUESTION_WORDS = set("a about an and are can do does for how in is of on the to we what when which".split())
ANSWER_FIRST = re.compile(r"\bby (?:using|applying|running|combining|incrementally|allowing|adding)\b", re.I)
PREDICTION = re.compile(r"\b(?:predict|guess|decide|choose|suppose|imagine|whether|what if)\b", re.I)


def opening(units):
    """Use a recognizable source puzzle without inventing an example or a premise."""
    titles = [unit.get("title", "").strip().split("\n")[0] for unit in units]
    text = "\n".join(unit["text"] for unit in units).casefold()
    headings = " ".join(titles).casefold()
    negative_weights = re.search(r"negative[- ]weight|negative edge", text)
    if "floyd" in headings and "johnson" in headings and "sparse" in text and negative_weights:
        return ("How can we find every shortest path when some edges are negative, and what changes when the graph is sparse?",
                "Predict whether a nearly empty graph and a graph full of edges call for the same strategy.")
    if "dijkstra" in text and ("reweight" in text or "johnson" in headings) and negative_weights:
        return ("How can we use Dijkstra when some edges have negative weights?",
                "Predict what could happen if we simply added the same number to every edge.")
    if ("shortest path" in text and "intermediate vert" in text
            and ("floyd" in headings or "all-pairs" in text or "every pair" in text)):
        return ("How can we find the shortest paths between every pair without listing all possible routes?",
                "Suppose only one more vertex is allowed as a stop. Which of the distances could improve?")
    topic = next((title for title in titles if title and not re.fullmatch(
        r"slide \d+|overview|introduction|agenda|outline|lecture roadmap", title, re.I)), "")
    return (question_for(topic, text), _prediction_setup(topic, text))


def _prediction_setup(topic, text):
    """A grounded 'think first' prompt for any subject, not only the sample decks."""
    if re.search(r"\b(?:advantage|benefit|trade[- ]?off|pros? and cons?|limitation|drawback|versus|compared? (?:to|with))\b", text):
        return "Before reading, predict which approach wins and where it falls short."
    if re.search(r"\b(?:cause|because|lead to|result(?:s|ed)? in|consequence|effect of|impact of)\b", text):
        return "Before the explanation, predict what causes this and what follows from it."
    if re.search(r"\b(?:step|process|procedure|algorithm|method|how to|stage|phase|pipeline)\b", text):
        return "Before the steps, predict which one is easiest to get wrong."
    topic = re.sub(r"\s+", " ", topic).strip(" .:")
    if topic and not re.fullmatch(r"slide \d+", topic, re.I):
        return f"Before the details, predict what makes {topic[:90]} harder than it first looks."
    return ""


def question_for(title, evidence=""):
    title = re.sub(r"\s+", " ", title).strip(" .:")
    if title.endswith("?") and not GENERIC.match(title):
        return title
    text = title.casefold()
    if "predecessor" in text or ("recover" in text and "path" in text):
        return "Once we know the shortest distance, how can we recover the actual path?"
    if "reweighting" in text and "preserv" in text:
        return "How can changing edge weights leave the shortest paths unchanged?"
    if "choosing h" in text:
        return "What values of h would make every reweighted edge nonnegative?"
    if "floyd" in text and "intermediate vert" in evidence:
        return "When would allowing one more intermediate vertex make a path shorter?"
    if "johnson" in text and "dijkstra" in evidence:
        return "What goes wrong if we run Dijkstra straight away?"
    if "bellman" in text and "relaxation" in text:
        return "What does another successful relaxation tell us after all the usual passes?"
    if "dijkstra" in text and "subroutine" in text:
        return "Why can Dijkstra commit to the nearest unvisited vertex once the weights are nonnegative?"
    if "recurrence" in text:
        return "What earlier results do we need to compute the next value in the recurrence?"
    if "pseudocode" in text:
        return "Which step in the pseudocode turns the rule into a result?"
    if "running time" in text or "complexity" in text:
        return "Which step sets the running time as the input grows?"
    if "properties" in text and "negative" in evidence and "cycle" in evidence:
        return "What in the result would tell us that a negative cycle exists?"
    if title and not re.fullmatch(r"slide \d+", title, re.I):
        return f"What problem does {title[:105]} help us solve?"
    return "What would we need to figure out before we could use this material?"


def _terms(text):
    return set(WORDS.findall(text.casefold())) - QUESTION_WORDS


def focus_questions(tree, units, *, keep_chapters=False):
    """Remove empty restatements and keep every placed source ID in the resulting tree."""
    source = {unit["id"]: unit for unit in units}
    root, setup = opening(units)
    question = tree["question"]
    if (not question.endswith("?") or GENERIC.match(question)
            or (setup and (ANSWER_FIRST.search(question) or len(question.split()) > 26))):
        tree["question"], tree["setup"] = root, setup
    else:
        proposed = tree.get("setup", "")
        if not proposed or ("?" not in proposed and not PREDICTION.search(proposed)):
            tree.pop("setup", None)
            if setup:
                tree["setup"] = setup

    def visit(node, depth=0):
        is_root = depth == 0
        ids = list(node["ids"])
        children = []
        for child in node["children"]:
            child, child_ids = visit(child, depth + 1)
            ids.extend(child_ids)
            children.append(child)
        node["children"] = children
        if not is_root and (not node["question"].endswith("?") or GENERIC.match(node["question"])):
            excerpts = [source[uid] for uid in ids if uid in source]
            node["question"] = question_for(excerpts[0].get("title", "") if excerpts else "",
                                            " ".join(unit["text"] for unit in excerpts).casefold())
        if not is_root and not (keep_chapters and depth == 1) and not node["ids"] and len(children) == 1:
            return children[0], ids
        if is_root and not node["ids"] and len(children) == 1:
            parent_terms = _terms(node["question"])
            child_terms = _terms(children[0]["question"])
            if len(parent_terms & child_terms) / max(1, len(parent_terms | child_terms)) >= .75:
                node["ids"] = children[0]["ids"]
                node["children"] = children[0]["children"]
        return node, ids

    return visit(tree)[0]
