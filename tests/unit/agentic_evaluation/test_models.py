"""Focused tests for immutable evaluation value objects."""

import pytest
from pydantic import ValidationError

from agentic_harness.governance.evaluation import EvaluationCase, EvaluationResult, EvaluationScore


def test_models_are_frozen_and_forbid_unknown_fields():
    case = EvaluationCase(case_id="c1", input={})
    with pytest.raises(ValidationError):
        case.case_id = "changed"
    with pytest.raises(ValidationError):
        EvaluationCase(case_id="c1", input={}, unknown=True)


def test_result_pass_flag_must_match_scores():
    score = EvaluationScore(name="quality", value=0, passed=False)
    with pytest.raises(ValidationError, match="passed flag"):
        EvaluationResult(
            case_id="c1",
            evaluator="quality",
            scores=(score,),
            passed=True,
        )
