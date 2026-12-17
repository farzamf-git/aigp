"""The 5.6 eval pass bar: all items cite an expected document, at least 9 of 10 give the expected fact.

The fact is compared as a parsed JSON field, never by text match. The record pins the model and the
inference parameters; there is no automatic rerun, and a failure keeps its output digest.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

EVAL_SET = Path(__file__).with_name("eval-set.json")


def load_eval_set(path: Path = EVAL_SET) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if len(data["items"]) != 10 or len({item["id"] for item in data["items"]}) != 10:
        raise ValueError("the eval set has exactly ten unique items")
    return data


def run_evals(ask: Callable[[dict[str, Any]], dict[str, Any]], *, model_arn: str,
              inference: dict[str, Any], eval_set: dict[str, Any] | None = None) -> dict[str, Any]:
    data = eval_set or load_eval_set()
    rows = []
    for item in data["items"]:
        reply = ask(item)
        cited = bool(set(reply.get("citations") or ()) & set(item["expected_doc_ids"]))
        fact = reply.get("fact") == item["expected_fact"]
        digest = hashlib.sha256(json.dumps(reply, sort_keys=True).encode()).hexdigest()
        rows.append({"id": item["id"], "cited": cited, "fact": fact, "output_sha256": digest})
    bar = data["pass_bar"]
    passed = (sum(row["cited"] for row in rows) >= bar["cite_expected"]
              and sum(row["fact"] for row in rows) >= bar["fact_match"])
    return {"passed": passed, "model_arn": model_arn, "inference": inference, "items": rows}
