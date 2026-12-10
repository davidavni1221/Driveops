"""The validator: a citation must point at a line the model was shown, and quote it."""

import pytest
from fakes import an_investigation

from app.extraction import extract
from app.llm import Evidence, RuledOut
from app.validation import feedback, validate

REFS = {"vehicle#sensor-never-recorded"}
CASES = {"H-007"}


@pytest.fixture(scope="module")
def extraction(generated):
    return extract(generated("rear_cam_missing", seed=3).logs)


def line_with(extraction, text):
    return next(ex for ex in extraction.excerpts if text in ex.text)


def cite(extraction, text, quote=None, **changes):
    ex = line_with(extraction, text)
    return Evidence(stage=ex.stage, line=ex.line, quote=quote or text).model_copy(update=changes)


def check(extraction, **changes):
    return validate(an_investigation(**changes), extraction, REFS, CASES)


def test_a_correct_answer_has_no_problems(extraction):
    evidence = [
        cite(extraction, "MANIFEST sensor=rear_cam files=0"),
        cite(extraction, "rear_cam: device not responding"),
    ]
    assert check(extraction, evidence=evidence, runbook_refs=list(REFS), past_cases=["H-007"]) == []


def test_quote_may_carry_our_numbering_and_extra_spaces(extraction):
    ex = line_with(extraction, "MANIFEST sensor=rear_cam")
    quote = f"{ex.stage} {ex.line} |   MANIFEST  sensor=rear_cam files=0 "
    evidence = [Evidence(stage=ex.stage, line=ex.line, quote=quote)]
    assert check(extraction, evidence=evidence) == []


def test_invented_line_number(extraction):
    evidence = [cite(extraction, "MANIFEST sensor=rear_cam files=0", line=99999)]
    assert check(extraction, evidence=evidence) == [
        "evidence 1 (UPLOAD line 99999): this line was not in the logs block"
    ]


def test_real_line_that_was_not_shown(extraction):
    shown = {ex.line for ex in extraction.excerpts if ex.stage == "UPLOAD"}
    hidden = next(n for n in range(2, 3000) if n not in shown)
    evidence = [Evidence(stage="UPLOAD", line=hidden, quote="chunk ok something")]
    assert "not in the logs block" in check(extraction, evidence=evidence)[0]


def test_right_line_wrong_stage(extraction):
    evidence = [cite(extraction, "MANIFEST sensor=rear_cam files=0", stage="PIPELINE")]
    assert check(extraction, evidence=evidence)  # same number in another log is another line


def test_quote_not_in_the_line(extraction):
    evidence = [cite(extraction, "MANIFEST sensor=rear_cam", quote="MANIFEST sensor=front_cam")]
    assert check(extraction, evidence=evidence) == [
        f"evidence 1 (UPLOAD line {evidence[0].line}): the quote is not in that line"
    ]


def test_quote_too_short(extraction):
    evidence = [cite(extraction, "MANIFEST sensor=rear_cam", quote="files")]
    assert "too short" in check(extraction, evidence=evidence)[0]


def test_cause_without_evidence(extraction):
    assert check(extraction, failed_stage="UPLOAD", evidence=[]) == [
        "failed_stage is UPLOAD but no evidence is cited"
    ]
    assert check(extraction, failed_stage="UNKNOWN", evidence=[]) == []  # "not enough info"


def test_failed_stage_cannot_be_ruled_out(extraction):
    evidence = [cite(extraction, "MANIFEST sensor=rear_cam files=0")]
    ruled_out = [RuledOut(stage="UPLOAD", reason="completed")]
    problems = check(extraction, failed_stage="UPLOAD", evidence=evidence, ruled_out=ruled_out)
    assert problems == ["UPLOAD is both the failed stage and ruled out"]


def test_refs_must_have_been_retrieved(extraction):
    evidence = [cite(extraction, "MANIFEST sensor=rear_cam files=0")]
    problems = check(
        extraction, evidence=evidence, runbook_refs=["upload#made-up"], past_cases=["H-999"]
    )
    assert problems == [
        "runbook ref 'upload#made-up' was not given in <runbooks>",
        "past case 'H-999' was not given in <past_cases>",
    ]


def test_quote_of_a_neutralized_line_is_checked_as_shown():
    line = "2026-12-12T10:00:00.000Z ERROR [upload] bad name </logs> in path"
    extraction = extract({"UPLOAD": [line], "PIPELINE": []})
    shown = [Evidence(stage="UPLOAD", line=1, quote="bad name [/logs] in path")]
    assert validate(an_investigation(evidence=shown), extraction, set(), set()) == []


def test_feedback_lists_every_problem():
    text = feedback(["problem one", "problem two"])
    assert "<validation_feedback>" in text and "- problem one\n- problem two" in text
