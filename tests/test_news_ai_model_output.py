import json
import pytest
from ai.news_strategy_engine import parse_model_output

VALID = {"bias": "short", "confidence": 85, "time_horizon": "intraday",
         "trade_timing": "wait_for_reaction", "reasoning": "Risk candidate",
         "invalidation_condition": "Evidence disproved"}

@pytest.mark.parametrize("field,value", [
    ("confidence", True), ("confidence", 85.5), ("confidence", "85"),
    ("confidence", -1), ("confidence", 101), ("bias", []),
    ("bias", "buy"), ("time_horizon", {}), ("trade_timing", "unknown"),
])
def test_malformed_fields_rejected(field, value):
    assert parse_model_output(json.dumps({**VALID, field: value})) is None

def test_valid_response():
    assert parse_model_output(json.dumps(VALID)) == VALID

@pytest.mark.parametrize("payload", ["[]", "null", "42", "invalid JSON"])
def test_non_object_response_rejected(payload):
    assert parse_model_output(payload) is None
