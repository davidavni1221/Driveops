"""Step 4 of an investigation: check the model's answer against what it was shown.

Pure code. The model may write anything; this decides whether we trust it:
- every cited line was in the <logs> block, and its quote really is part of that line;
- every runbook id and past case id was among those retrieved;
- a root cause comes with evidence, and the failed stage is not also "ruled out".

An answer with problems gets one more try (the problems are sent back to the model).
If the second answer also has problems, the analysis is REJECTED.
"""

import re

from app.extraction import Extraction
from app.llm import Investigation
from app.prompt import neutralize

MIN_QUOTE = 8  # characters: "ok" or "copy" would match almost any line
PREFIX = re.compile(r"^(COPY|UPLOAD|PIPELINE) \d+ \| ")  # the numbering we add to lines


def _normal(text: str) -> str:
    return " ".join(text.split())


def validate(
    answer: Investigation,
    extraction: Extraction,
    runbook_refs: set[str],
    past_cases: set[str],
) -> list[str]:
    """The problems found; an empty list means the answer is valid."""
    # What the model saw, line by line (neutralized, exactly as in the prompt).
    shown = {(ex.stage, ex.line): _normal(neutralize(ex.text)) for ex in extraction.excerpts}
    problems = []

    for i, evidence in enumerate(answer.evidence, start=1):
        where = f"evidence {i} ({evidence.stage} line {evidence.line})"
        line = shown.get((evidence.stage, evidence.line))
        quote = _normal(PREFIX.sub("", evidence.quote.strip()))
        if line is None:
            problems.append(f"{where}: this line was not in the logs block")
        elif len(quote) < MIN_QUOTE:
            problems.append(f"{where}: quote is too short to check, copy more of the line")
        elif quote not in line:
            problems.append(f"{where}: the quote is not in that line")

    if answer.failed_stage != "UNKNOWN" and not answer.evidence:
        problems.append(f"failed_stage is {answer.failed_stage} but no evidence is cited")

    for item in answer.ruled_out:
        if item.stage == answer.failed_stage:
            problems.append(f"{item.stage} is both the failed stage and ruled out")

    for ref in answer.runbook_refs:
        if ref not in runbook_refs:
            problems.append(f"runbook ref {ref!r} was not given in <runbooks>")
    for case_id in answer.past_cases:
        if case_id not in past_cases:
            problems.append(f"past case {case_id!r} was not given in <past_cases>")
    return problems


def feedback(problems: list[str]) -> str:
    """Appended to the user message for the second try."""
    listed = "\n".join(f"- {p}" for p in problems)
    return (
        "\n\n<validation_feedback>\nYour previous answer was rejected by an automatic "
        f"check:\n{listed}\nAnswer again. Cite only lines from <logs>, with quotes copied "
        "exactly. If you cannot prove a cause, use UNKNOWN.\n</validation_feedback>"
    )
