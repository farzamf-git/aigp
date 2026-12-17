"""Hermetic checks of the hook-up flow ASL (plan WP EXE-1): local schema validation plus a fake executor.

Step Functions Local is unsupported, so the isolated rung is this walker with faked task results;
the controlled rung is ``ValidateStateMachineDefinition`` and ``TestState`` with mocked integrations.
"""
import fnmatch
import importlib.util
import json
import re
from pathlib import Path

import pytest
from cfnlint.decode import decode

from apps.console.api.tests.contract_fixtures import load

TEMPLATE = Path(__file__).resolve().parents[2] / "infra/templates/hookup-flow.yaml"
TYPES = {"Task", "Pass", "Choice", "Wait", "Succeed", "Fail", "Parallel", "Map"}
MUTATING = {"CreateChangeSet", "ExecuteChangeSet", "DeleteFailedStack"}  # plain SDK writes; each needs an approval read before it
SELF_GUARDED = {"AttachSpokeMcpTargets", "WriteRateLimits", "ReadBack"}  # Lambda steps that read the approval themselves first
APPROVAL_STEPS = {"ApproveChangeSet", "ApproveExecute", "ApproveReadBack"}
GUARDS = APPROVAL_STEPS | {"Cleanup"}  # the cleanup step reads the approval itself before it can lead to a delete


def definition():
    """The hook-up flow state machine definition from the template."""
    template, errors = decode(str(TEMPLATE))
    assert not errors, errors
    # A JSON string, because CloudFormation rejects the nulls in "ResultPath": null.
    text = template["Resources"]["HookupFlow"]["Properties"]["DefinitionString"]
    timeout = template["Mappings"]["Flow"]["Limits"]["ExecutionTimeoutSeconds"]
    return json.loads(text.replace("${ExecutionTimeoutSeconds}", str(timeout)))  # as DefinitionSubstitutions does


def targets(state):
    """Every next state a state can move to."""
    found = [state.get("Next"), state.get("Default")]
    found += [item["Next"] for item in state.get("Choices", [])]
    found += [item["Next"] for item in state.get("Catch", [])]
    return [item for item in found if item]


def payload_step(state):
    """The Lambda step name a Task state sends, if any."""
    return ((state.get("Parameters") or {}).get("Payload") or {}).get("step")


def assert_sdk_requests(asl):
    """Step Functions rejects an aws-sdk Task without its request field: Parameters (JSONPath) or Arguments (JSONata)."""
    top = asl.get("QueryLanguage", "JSONPath")
    for name, state in asl["States"].items():
        if state["Type"] == "Task" and ":::aws-sdk:" in state["Resource"]:
            jsonata = state.get("QueryLanguage", top) == "JSONata"
            assert ("Arguments" if jsonata else "Parameters") in state, name
            if jsonata:
                assert not {"InputPath", "Parameters", "ResultSelector", "ResultPath", "OutputPath"} & set(state), name


# --- local ASL schema validation ------------------------------------------------------------------


def test_every_state_is_well_formed_and_reachable():
    asl = definition()
    states = asl["States"]
    assert asl["StartAt"] in states and asl["TimeoutSeconds"] == 7 * 24 * 3600
    for name, state in states.items():
        assert state["Type"] in TYPES, name
        assert len(name) <= 80
        if state["Type"] not in {"Succeed", "Fail", "Choice"}:
            assert "Next" in state or state.get("End") is True, name
        if state["Type"] == "Task":
            assert state["Resource"].startswith("arn:aws:states:::"), name
        assert all(target in states for target in targets(state)), name
    assert_sdk_requests(asl)
    seen, todo = set(), [asl["StartAt"]]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo += targets(states[name])
    assert seen == set(states), set(states) - seen


def test_every_mutating_state_is_preceded_by_an_approval_read_on_every_path():
    states = definition()["States"]
    for name, state in states.items():
        if payload_step(state) in {"mcp_targets", "rate_limits", "read_back"}:
            assert name in SELF_GUARDED
        if payload_step(state) == "approval":
            assert name in APPROVAL_STEPS
    # Walk with a flag "approved since the last write"; a write with the flag down fails.
    seen, todo = set(), [(definition()["StartAt"], False)]
    while todo:
        name, approved = todo.pop()
        if (name, approved) in seen:
            continue
        seen.add((name, approved))
        if name in MUTATING:
            assert approved, f"{name} is reachable without a fresh approval read"
        nxt_approved = (approved or name in GUARDS) and name not in MUTATING
        state = states[name]
        for catch in state.get("Catch", []):
            todo.append((catch["Next"], approved and name not in GUARDS and name not in MUTATING))
        for target in [state.get("Next"), state.get("Default"), *[c["Next"] for c in state.get("Choices", [])]]:
            if target:
                todo.append((target, nxt_approved))


def test_expiry_parks_on_a_task_token_and_returns_to_the_same_approval_step():
    states = definition()["States"]
    for name in APPROVAL_STEPS:
        (expired,) = [item["Next"] for item in states[name]["Catch"] if item["ErrorEquals"] == ["ApprovalExpired"]]
        park = states[expired]
        assert park["Resource"].endswith(".waitForTaskToken") and park["Next"] == name
        assert park["Parameters"]["Payload"]["task_token.$"] == "$$.Task.Token"
        assert park["TimeoutSeconds"] < definition()["TimeoutSeconds"]


def test_a_parked_run_past_8_h_still_holds_its_lease():
    from datetime import UTC, datetime, timedelta

    from agentic_harness.core.clock import FixedClock
    from aigp_console_api.onboarding import leases

    template, _errors = decode(str(TEMPLATE))
    bound = ["Flow", "Limits", "ExecutionTimeoutSeconds"]
    flow = template["Resources"]["HookupFlow"]["Properties"]
    variables = template["Resources"]["TaskFunction"]["Properties"]["Environment"]["Variables"]
    # One value: the state machine's TimeoutSeconds and the task function's lease bound (hookup_lambda.deps_from_environment).
    assert flow["DefinitionSubstitutions"]["ExecutionTimeoutSeconds"] == {"Fn::FindInMap": bound}
    assert variables["AIGP_HOOKUP_EXECUTION_TIMEOUT_SECONDS"] == {"Fn::FindInMap": bound}
    assert '"TimeoutSeconds": ${ExecutionTimeoutSeconds}' in flow["DefinitionString"]
    ttl = timedelta(seconds=int(template["Mappings"]["Flow"]["Limits"]["ExecutionTimeoutSeconds"]))
    documents, t0 = {}, datetime(2026, 1, 1, tzinfo=UTC)
    ids = {"use_case_ref": "use-case:probe", "stage": "dev", "kit_digest": "sha256:" + "a" * 64, "release_seq": 1}
    leases.acquire(documents, **ids, attempt_seq=1, clock=FixedClock(t0), ttl=ttl)
    with pytest.raises(leases.LeaseRefused, match="held by attempt 1"):
        leases.acquire(documents, **ids, attempt_seq=2, clock=FixedClock(t0 + timedelta(hours=9)), ttl=ttl)
    # The longest park still ends inside the lease.
    parks = [state["TimeoutSeconds"] for state in definition()["States"].values()
             if state.get("Resource", "").endswith(".waitForTaskToken")]
    assert parks and max(parks) < ttl.total_seconds()


def test_no_state_reads_an_approval_from_the_execution_input():
    text = TEMPLATE.read_text()
    assert "$.approval" not in text and "not_after" not in text


def test_the_flow_passes_only_the_stage_role_and_uses_no_window_value():
    states = definition()["States"]
    # The preflight task picks the one role the use case's record names for this stage (hookup_lambda.RecordStageRoles).
    assert states["CreateChangeSet"]["Parameters"]["RoleARN.$"] == "$.preflight.report.role_arn"
    assert "RoleARN" not in states["CreateChangeSet"]["Parameters"]
    spec = importlib.util.spec_from_file_location("asl_iam_render", TEMPLATE.parents[1] / "tools/iam_render.py")
    render = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(render)  # FlowRole is rendered from the IAM catalog (T3.5)
    template = json.loads(json.dumps(render.rendered(TEMPLATE, load=lambda item: decode(str(item))[0])))
    (passing,) = [item for item in template["Resources"]["FlowRole"]["Properties"]["Policies"][0]["PolicyDocument"]
                  ["Statement"] if item["Action"] == "iam:PassRole"]
    # T8.11: any aigp-np-stage-* role (the boundary lets only the provisioning role create one), to CloudFormation only.
    pattern = re.sub(r"\$\{[^}]+\}", "*", passing["Resource"]["Fn::Sub"])
    assert fnmatch.fnmatchcase("arn:aws:iam::111122223333:role/aigp-np-stage-second-dev-StageServiceRole-X", pattern)
    assert not fnmatch.fnmatchcase("arn:aws:iam::111122223333:role/aigp-np-live-check", pattern)
    assert passing["Condition"]["StringEquals"]["iam:PassedToService"] == "cloudformation.amazonaws.com"
    environment = template["Resources"]["TaskFunction"]["Properties"]["Environment"]["Variables"]
    assert "AIGP_HOOKUP_STAGE_SERVICE_ROLES" not in environment and "StageServiceRoleArns" not in template["Parameters"]
    assert environment["AIGP_HOOKUP_CONSOLE_STATE_TABLE"] == {"Ref": "ConsoleStateTableName"}
    # T10.4 part 3: the switches come from the hub head (hookup_lambda.head_switches); no env copy, no parameter.
    assert {"AIGP_ONBOARDING_WINDOW_HOURS", "AIGP_IAM_ANALYSIS"}.isdisjoint(
        {**environment, **template["Resources"]["RateLimitFunction"]["Properties"]["Environment"]["Variables"]})
    assert {"OnboardingWindowHours", "IamAnalysis"}.isdisjoint(template["Parameters"])
    assert (environment["AIGP_GUARDRAILS"], environment["AIGP_CONSOLE_STATE_TABLE"],
            environment["AIGP_CONTROL_BUNDLE_BUCKET"]) == ({"Ref": "ControlHubScopeRef"}, {"Ref": "ConsoleStateTableName"},
                                                           {"Ref": "ControlBundleBucketName"})
    statements = template["Resources"]["TaskRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    reads = [item for item in statements if item.get("Sid") in ("HubHead", "HubBundleObjects")]
    assert reads == [
        {"Sid": "HubHead", "Effect": "Allow", "Action": "dynamodb:GetItem",
         "Resource": {"Fn::Sub": "arn:${AWS::Partition}:dynamodb:${AWS::Region}:${AWS::AccountId}:table/"
                                 "${ConsoleStateTableName}"},
         "Condition": {"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["control-bundle-head"]}}},
        {"Sid": "HubBundleObjects", "Effect": "Allow", "Action": "s3:GetObject",
         "Resource": {"Fn::Sub": "arn:${AWS::Partition}:s3:::${ControlBundleBucketName}/control-bundles/*"}}]
    # Nothing else on the TaskRole reads the head partition or the bundle bucket.
    assert [item["Sid"] for item in statements if "ControlBundleBucketName" in json.dumps(item)
            or "control-bundle-head" in json.dumps(item)] == ["HubHead", "HubBundleObjects"]
    # The cleanup step returns the same stage role (hookup_lambda.step_cleanup); it deletes only as that role.
    assert states["DeleteFailedStack"]["Parameters"]["RoleARN.$"] == "$.cleanup.result.role_arn"
    assert "OnboardingWindowHours" not in str(definition())  # the window lives in the approval, not the ASL


# --- the fake executor (isolated rung) ---------------------------------------------------------------


MISSING = object()


def path_get(data, path):
    """Read a JSONPath value from the data."""
    if path == "$":
        return data
    value = data
    for part in re.findall(r"\.([A-Za-z_]+)|\[(\d+)\]", path[1:]):
        try:
            value = value[part[0]] if part[0] else value[int(part[1])]
        except (KeyError, IndexError, TypeError):
            return MISSING
    return value


def path_set(data, path, value):
    """Write a value at a JSONPath and return the new data."""
    if path is None:
        return data
    if path == "$":
        return value
    keys = path[2:].split(".")
    target = data
    for key in keys[:-1]:
        target = target.setdefault(key, {})
    target[keys[-1]] = value
    return data


def render(parameters, data):
    """Render a state's Parameters against the data, as Step Functions does."""
    out = {}
    for key, value in parameters.items():
        if key.endswith(".$"):
            if value.startswith("States.MathAdd("):
                inner, step = (part.strip() for part in value[len("States.MathAdd("):-1].split(","))
                out[key[:-2]] = path_get(data, inner) + int(step)
            elif value.startswith("$$") or value.startswith("States."):
                out[key[:-2]] = "<context>"
            else:
                out[key[:-2]] = path_get(data, value)
        else:
            out[key] = render(value, data) if isinstance(value, dict) else value
    return out


def matches(rule, data):
    """Whether a Choice rule matches the data."""
    if "Or" in rule:
        return any(matches(item, data) for item in rule["Or"])
    if "And" in rule:
        return all(matches(item, data) for item in rule["And"])
    value = path_get(data, rule["Variable"])
    if "IsPresent" in rule:
        return (value is not MISSING) == rule["IsPresent"]
    assert value is not MISSING, f"Step Functions fails the run on a missing Choice variable {rule['Variable']}"
    if "StringEquals" in rule:
        return value == rule["StringEquals"]
    if "StringMatches" in rule:
        return fnmatch.fnmatchcase(value, rule["StringMatches"])
    return value > rule["NumericGreaterThan"]


# Results a state always has in Step Functions, so a Choice on them never meets a missing variable.
DEFAULTS = {"DetectStack": [{"Stacks": [{"StackStatus": "UPDATE_COMPLETE"}]}],
            "Cleanup": [{"Payload": {"action": "left"}}]}


def run(fakes, data=None, start=None, limit=500):
    """Walk the ASL; ``fakes[state]`` is a list of results or error names, consumed in order."""
    states, visited = definition()["States"], []
    name, data = start or definition()["StartAt"], dict(data or {"use_case_ref": "u", "stage": "dev"})
    for _ in range(limit):
        state = states[name]
        visited.append(name)
        kind = state["Type"]
        if kind == "Succeed":
            return visited, "Succeeded", data
        if kind == "Fail":
            return visited, state.get("Error") or path_get(data, state["ErrorPath"]), data
        if kind == "Wait":
            name = state["Next"]
            continue
        if kind == "Choice":
            name = next((rule["Next"] for rule in state["Choices"] if matches(rule, data)), state.get("Default"))
            continue
        if kind == "Pass":
            source = path_get(data, state.get("InputPath", "$"))
            result = render(state["Parameters"], source) if "Parameters" in state else state.get("Result", source)
            data = path_set(data, state.get("ResultPath", "$"), result)
            name = state["Next"]
            continue
        queue = fakes.get(name, list(DEFAULTS.get(name, [{"Payload": {}}])))
        outcome = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(outcome, str):
            catch = next((item for item in state.get("Catch", []) if outcome in item["ErrorEquals"]
                          or "States.ALL" in item["ErrorEquals"]), None)
            if catch is None:
                return visited, outcome, data
            if state.get("QueryLanguage") == "JSONata":  # the only JSONata catcher used: merge errorOutput into input
                assert catch["Output"] == "{% $merge([$states.input, {'failure': $states.errorOutput}]) %}", name
                data = {**data, "failure": {"Error": outcome}}
            else:
                data = path_set(data, catch.get("ResultPath", "$"), {"Error": outcome})
            name = catch["Next"]
            continue
        if state.get("QueryLanguage") == "JSONata":  # the only JSONata Task output used: pass the input through
            assert state["Output"] == "{% $states.input %}", name
            name = state["Next"]
            continue
        if "ResultSelector" in state:
            outcome = render(state["ResultSelector"], outcome)
        data = path_set(data, state.get("ResultPath", "$"), outcome)
        name = state["Next"]
    raise AssertionError(f"no terminal state after {limit} steps: {visited[-10:]}")


HAPPY = {
    "Preflight": [{"Payload": {"stack_name": "s", "change_set_name": "c"}}],
    "DescribeChangeSet": [{"Status": "CREATE_PENDING"}, {"Status": "CREATE_COMPLETE", "Changes": []}],
    "DescribeStack": [{"Stacks": [{"StackStatus": "UPDATE_IN_PROGRESS"}]}, {"Stacks": [{"StackStatus": "UPDATE_COMPLETE"}]}],
    "AttachSpokeMcpTargets": [{"Payload": {"targets": []}}],
    "WriteRateLimits": [{"Payload": {"rate_limits": []}}],
    "ReadBack": [{"Payload": load("hookup-flow-output")["read_back"]["receipt"]}],  # the real step's payload (DR30)
}


def test_happy_path_runs_preflight_apply_read_back_and_test_call_in_order():
    visited, outcome, _data = run({key: list(value) for key, value in HAPPY.items()})
    assert outcome == "Succeeded"
    order = [name for name in visited if name in {"AcquireLease", "Preflight", "ApproveChangeSet", "CreateChangeSet",
                                                  "ApproveExecute", "ExecuteChangeSet", "WriteRateLimits", "ReadBack",
                                                  "TestCall", "ReleaseLease"}]
    assert order == ["AcquireLease", "Preflight", "ApproveChangeSet", "CreateChangeSet", "ApproveExecute",
                     "ExecuteChangeSet", "WriteRateLimits", "ReadBack", "TestCall", "ReleaseLease"]


def test_a_failed_preflight_stops_before_any_write():
    visited, outcome, _ = run({"Preflight": ["PreflightFailed"]})
    assert outcome == "PreflightFailed" and not MUTATING & set(visited)


def test_a_second_promotion_is_refused_by_the_lease():
    visited, outcome, _ = run({"AcquireLease": ["LeaseRefused"]})
    assert outcome == "LeaseRefused" and "Preflight" not in visited


def test_a_lost_change_set_response_continues_with_the_same_change_set():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["CreateChangeSet"] = ["CloudFormation.AlreadyExistsException"]
    visited, outcome, _ = run(fakes)
    assert outcome == "Succeeded" and visited.count("CreateChangeSet") == 1


def test_expiry_before_execute_waits_for_reapproval_and_continues_at_the_unfinished_step():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["ApproveExecute"] = ["ApprovalExpired", {"Payload": {}}]
    visited, outcome, _ = run(fakes)
    assert outcome == "Succeeded"
    assert visited.count("AcquireLease") == 1 and visited.count("CreateChangeSet") == 1  # nothing restarts
    i = visited.index("AwaitReapprovalExecute")
    assert visited[i + 1] == "ApproveExecute" and "ExecuteChangeSet" in visited[i:]


def test_expiry_inside_read_back_parks_and_resumes_read_back():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["ReadBack"] = ["ApprovalExpired", {"Payload": {}}]
    visited, outcome, _ = run(fakes)
    assert outcome == "Succeeded" and "AwaitReapprovalReadBack" in visited and visited.count("ExecuteChangeSet") == 1


def test_the_rate_limit_step_follows_the_targets_and_its_refusal_stops_before_read_back():
    states = definition()["States"]
    assert states["AttachSpokeMcpTargets"]["Next"] == "WriteRateLimits" and states["WriteRateLimits"]["Next"] == "ReadBack"
    for error in ("PreflightFailed", "RateLimitReadBackFailed"):
        fakes = {key: list(value) for key, value in HAPPY.items()}
        fakes["WriteRateLimits"] = [error]
        visited, outcome, _ = run(fakes)
        assert outcome == "RateLimitsFailed" and "ReadBack" not in visited
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["WriteRateLimits"] = ["ApprovalExpired", {"Payload": {"rate_limits": []}}]
    visited, outcome, _ = run(fakes)
    assert outcome == "Succeeded" and "AwaitReapprovalReadBack" in visited and visited.count("ExecuteChangeSet") == 1


def test_a_missing_approval_fails_and_a_reapproval_timeout_fails():
    assert run({"Preflight": [{"Payload": {}}], "ApproveChangeSet": ["ApprovalMissing"]})[1] == "ApprovalMissing"
    fakes = {"Preflight": [{"Payload": {}}], "ApproveChangeSet": ["ApprovalExpired"], "AwaitReapprovalChangeSet": ["States.Timeout"]}
    assert run(fakes)[1] == "ReapprovalTimedOut"


@pytest.mark.parametrize("status", ["UPDATE_ROLLBACK_COMPLETE", "CREATE_FAILED"])
def test_a_failed_stack_stops_before_read_back(status):
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DescribeStack"] = [{"Stacks": [{"StackStatus": status}]}]
    visited, outcome, _ = run(fakes)
    assert outcome == "StackFailed" and "ReadBack" not in visited


def test_a_no_change_change_set_skips_execute_and_continues_to_read_back():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DescribeChangeSet"] = [{"Status": "FAILED", "StatusReason": "The submitted information didn't contain changes."}]
    fakes["ChangeSetNoChanges"] = [{"Payload": {"no_changes": True}}]
    fakes["DescribeStack"] = [{"Stacks": [{"StackStatus": "UPDATE_COMPLETE"}]}]
    visited, outcome, _ = run(fakes)
    assert outcome == "Succeeded" and "ReadBack" in visited and "ApproveReadBack" in visited
    assert not {"ApproveExecute", "ExecuteChangeSet", "ChangeSetFailed"} & set(visited)


def test_any_other_failed_change_set_stays_a_failure():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DescribeChangeSet"] = [{"Status": "FAILED", "StatusReason": "Template format error"}]
    fakes["ChangeSetNoChanges"] = ["ChangeSetFailed"]
    visited, outcome, _ = run(fakes)
    assert outcome == "ChangeSetFailed" and not {"ExecuteChangeSet", "ReadBack"} & set(visited)
    assert visited[-2:] == [RELEASE, "Failed"]


def test_the_polling_loops_stop_under_the_history_event_limit():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DescribeChangeSet"] = [{"Status": "CREATE_IN_PROGRESS"}]
    visited, outcome, _ = run(fakes, limit=10_000)
    assert outcome == "PollBudgetExceeded"
    # A Task state writes about five history events, any other state two; the cap keeps a run under 25,000.
    states = definition()["States"]
    events = sum(5 if states[name]["Type"] == "Task" else 2 for name in visited)
    assert 15_000 < events < 25_000


# --- the stage lease is released on every failure, but never while the stack may be changing ---------------

RELEASE = "ReleaseLeaseOnFailure"
# States whose failure may leave the stack mid-update: they settle first and may end with the lease held.
STACK_MAY_CHANGE = {"ExecuteChangeSet", "DescribeStack", "SettleStack", "DescribeSettlingStack", "CountSettlePoll",
                    "StackSettled", "SettleBudget", "StackPollBudgetExceeded", "Cleanup", "CleanupTimedOut"}


def test_every_task_after_the_lease_catches_every_error_last():
    states = definition()["States"]
    for name, state in states.items():
        if state["Type"] == "Task" and name != "AcquireLease":
            assert state["Catch"][-1]["ErrorEquals"] == ["States.ALL"], name


def test_every_failure_after_the_lease_releases_it_or_ends_held_only_while_the_stack_may_change():
    states = definition()["States"]
    held = {name for name, state in states.items() if state["Type"] == "Fail" and name != "LeaseRefused"}
    assert held == {"Failed", "FailedLeaseHeld"}
    assert states[RELEASE]["Next"] == "Failed" and states[RELEASE]["Parameters"]["Payload"]["step"] == "release"
    for name in held:  # the original error and cause pass through unchanged
        assert states[name] == {"Type": "Fail", "ErrorPath": "$.failure.Error", "CausePath": "$.failure.Cause"}
    # Walk every path from the lease with a flag "released"; Failed needs it, FailedLeaseHeld only a stack-changing parent.
    seen, todo = set(), [(states["AcquireLease"]["Next"], False, "AcquireLease")]
    while todo:
        name, released, parent = todo.pop()
        if (name, released, parent) in seen:
            continue
        seen.add((name, released, parent))
        state = states[name]
        if name == "Failed":
            assert released, f"Failed is reachable from {parent} without {RELEASE}"
        if name == "FailedLeaseHeld":
            assert parent in STACK_MAY_CHANGE | {RELEASE, "ReleaseLease"}, parent
        assert name != "LeaseRefused", f"{parent} after the lease ends in LeaseRefused"
        for target in targets(state):
            todo.append((target, released or name == RELEASE, name))
    assert {name for name, *_ in seen} >= {RELEASE, "Failed", "FailedLeaseHeld"}


def test_release_passes_the_held_lease_owner_token():
    states = definition()["States"]
    for name in (RELEASE, "ReleaseLease"):
        assert states[name]["Parameters"]["Payload"]["owner_token.$"] == "$.lease.lease.owner_token"
    assert states["AcquireLease"]["Parameters"]["Payload"]["execution_arn.$"] == "$$.Execution.Id"


@pytest.mark.parametrize("state, error", [("CreateChangeSet", "CloudFormation.ValidationException"),
                                          ("DescribeChangeSet", "CloudFormation.CloudFormationException"),
                                          ("Preflight", "PreflightFailed"), ("TestCall", "Lambda.Unknown")])
def test_a_failure_before_execute_or_after_complete_releases_and_keeps_the_error(state, error):
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes[state] = [error]
    visited, outcome, _ = run(fakes)
    assert outcome == error and visited[-2:] == [RELEASE, "Failed"]


def test_a_rolling_back_stack_is_waited_for_before_the_lease_is_released():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DescribeStack"] = [{"Stacks": [{"StackStatus": "UPDATE_ROLLBACK_IN_PROGRESS"}]},
                              {"Stacks": [{"StackStatus": "UPDATE_ROLLBACK_COMPLETE"}]}]
    visited, outcome, _ = run(fakes)
    assert outcome == "StackFailed" and visited.count("DescribeStack") == 2 and visited[-2:] == [RELEASE, "Failed"]


def test_an_execute_error_settles_the_stack_first_and_a_changing_stack_keeps_the_lease():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["ExecuteChangeSet"] = ["CloudFormation.CloudFormationException"]
    fakes["DescribeSettlingStack"] = [{"Stacks": [{"StackStatus": "UPDATE_IN_PROGRESS"}]},
                                      {"Stacks": [{"StackStatus": "UPDATE_ROLLBACK_COMPLETE"}]}]
    visited, outcome, _ = run(fakes)
    assert outcome == "CloudFormation.CloudFormationException" and visited.count("DescribeSettlingStack") == 2
    assert visited[-2:] == [RELEASE, "Failed"]
    fakes["DescribeSettlingStack"] = ["CloudFormation.CloudFormationException"]
    visited, outcome, _ = run(fakes)
    assert outcome == "CloudFormation.CloudFormationException" and RELEASE not in visited
    assert visited[-1] == "FailedLeaseHeld"


# --- deploy readiness (track C): async-aware cleanup, receipt, doctor ---------------------------------------


def cleanup(*actions):
    """Fake cleanup step answers for the given actions."""
    return [{"Payload": {"action": action, "stack_id": "arn:stack/aigp-hookup-use-case-probe-dev/1"}} for action in actions]


def test_attempt_5_waits_for_creating_targets_then_deletes_the_rolled_back_stack_and_releases():
    # 2026-11-11T02:58Z: the create failed, GatewayTargets were CREATING, rollback ended ROLLBACK_FAILED.
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DescribeStack"] = [{"Stacks": [{"StackStatus": "ROLLBACK_FAILED"}]}]
    fakes["Cleanup"] = cleanup("wait", "wait", "delete", "settling", "gone")
    visited, outcome, data = run(fakes)
    assert outcome == "StackFailed" and data["failure"]["Error"] == "StackFailed"  # the original error passes through
    assert visited.count("DeleteFailedStack") == 1 and visited.count("Cleanup") == 5
    assert visited.index("DeleteFailedStack") > visited.index("WaitCleanup")  # waited before the delete
    assert visited[-3:] == ["Diagnose", RELEASE, "Failed"] and "ReadBack" not in visited


def test_the_cleanup_wait_is_bounded_and_holds_the_lease_only_while_the_stack_changes():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DescribeStack"] = [{"Stacks": [{"StackStatus": "ROLLBACK_FAILED"}]}]
    fakes["Cleanup"] = cleanup("wait")  # a target that never leaves CREATING: give up, leave the stack, release
    visited, outcome, _ = run(fakes, limit=2000)
    assert visited.count("Cleanup") == 92 and "DeleteFailedStack" not in visited
    assert outcome == "StackFailed" and visited[-3:] == ["Diagnose", RELEASE, "Failed"]
    fakes["Cleanup"] = cleanup("delete", "settling")  # a delete that never finishes: the stack may still change
    visited, outcome, _ = run(fakes, limit=2000)
    assert outcome == "StackFailed" and visited[-1] == "FailedLeaseHeld" and RELEASE not in visited


def test_a_refused_cleanup_or_delete_still_diagnoses_and_releases():
    for fake in (["ApprovalExpired"], ["CleanupRefused"], cleanup("delete", "left")):
        fakes = {key: list(value) for key, value in HAPPY.items()}
        fakes["DescribeStack"] = [{"Stacks": [{"StackStatus": "ROLLBACK_FAILED"}]}]
        fakes["Cleanup"] = list(fake)
        fakes["DeleteFailedStack"] = ["CloudFormation.CloudFormationException"]
        visited, outcome, _ = run(fakes)
        assert outcome == "StackFailed" and visited[-3:] == ["Diagnose", RELEASE, "Failed"], fake
    fakes["Cleanup"] = ["Lambda.Unknown"]  # an unknown error may follow a delete: keep the lease (#284 takes it over)
    visited, outcome, _ = run(fakes)
    assert outcome == "StackFailed" and visited[-1] == "FailedLeaseHeld"


def test_a_failed_diagnosis_still_releases_with_the_original_error():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DescribeStack"] = [{"Stacks": [{"StackStatus": "CREATE_FAILED"}]}]
    fakes["Diagnose"] = ["Lambda.Unknown"]
    visited, outcome, _ = run(fakes)
    assert outcome == "StackFailed" and visited[-2:] == [RELEASE, "Failed"]


@pytest.mark.parametrize("status", ["REVIEW_IN_PROGRESS", "ROLLBACK_FAILED", "ROLLBACK_COMPLETE"])
def test_a_dead_stack_from_an_earlier_attempt_is_cleaned_then_created_after_a_fresh_approval(status):
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DetectStack"] = [{"Stacks": [{"StackStatus": status}]}, "CloudFormation.CloudFormationException"]
    fakes["Cleanup"] = cleanup("delete", "settling", "gone")
    visited, outcome, data = run(fakes)
    assert outcome == "Succeeded" and data["change_set_type"] == "CREATE"
    i = visited.index("DeleteFailedStack")
    assert visited.index("ApproveChangeSet", i) < visited.index("CreateChangeSet") and "ExistingStack" not in visited


def test_a_dead_stack_that_cannot_be_cleaned_fails_before_any_change_set_and_releases():
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["DetectStack"] = [{"Stacks": [{"StackStatus": "ROLLBACK_FAILED"}]}]
    fakes["Cleanup"] = ["ApprovalExpired"]
    visited, outcome, _ = run(fakes)
    assert outcome == "StackNotCleaned" and "CreateChangeSet" not in visited and visited[-2:] == [RELEASE, "Failed"]


def test_ingestion_follows_read_back_retries_only_while_pending_and_its_failure_cleans_up_and_releases():
    states = definition()["States"]
    assert states["ReadBack"]["Next"] == "Ingest" and states["Ingest"]["Next"] == "TestCall"
    assert states["Ingest"]["Parameters"]["Payload"]["step"] == "ingest"
    (pending,) = [item for item in states["Ingest"]["Retry"] if item["ErrorEquals"] == ["IngestionPending"]]
    assert pending["IntervalSeconds"] * pending["MaxAttempts"] <= 15 * 60  # bounded wait, no unbounded poll
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["Ingest"] = ["IngestionFailed"]
    visited, outcome, _ = run(fakes)
    assert outcome == "IngestionFailed" and visited[-3:] == ["Diagnose", RELEASE, "Failed"] and "TestCall" not in visited


def test_the_doctor_ends_a_successful_run_and_its_failure_releases_with_its_error():
    visited, outcome, _ = run({key: list(value) for key, value in HAPPY.items()})
    assert outcome == "Succeeded" and visited[visited.index("TestCall") + 1] == "Doctor"
    assert visited[visited.index("Doctor") + 1] == "ReleaseLease"
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["Doctor"] = ["DoctorFailed"]
    visited, outcome, _ = run(fakes)
    assert outcome == "DoctorFailed" and visited[-3:] == ["Diagnose", RELEASE, "Failed"]


def test_a_successful_run_is_evidence_the_next_stage_can_bind():
    # The Console's prepare of the next stage reads "receipt_digest" at the top of the execution output.
    from aigp_console_api.onboarding import promotion

    _visited, outcome, data = run({key: list(value) for key, value in HAPPY.items()})
    digest = HAPPY["ReadBack"][0]["Payload"]["receipt_digest"]
    assert outcome == "Succeeded" and data["receipt_digest"] == digest
    evidence = promotion.stage_evidence(stage="dev", kit_digest="sha256:" + "a" * 64, status="SUCCEEDED",
                                        execution_arn="arn:aws:states:us-west-2:111122223333:execution:f:x",
                                        output=json.dumps(data))
    assert evidence is not None and evidence.facts_digest == digest


POLICY_TAGS = [{"Key": "aigp:stage", "Value": "dev"}]


def change_set_tags(detected):
    """Run the flow with the detected stack and return the change-set tags it sends."""
    fakes = {key: list(value) for key, value in HAPPY.items()}
    fakes["Preflight"] = [{"Payload": {"stack_name": "s", "change_set_name": "c", "stack_tags": POLICY_TAGS}}]
    fakes["DetectStack"] = [detected]
    _visited, outcome, data = run(fakes)
    assert outcome == "Succeeded"
    return data["change_set_type"], render(definition()["States"]["CreateChangeSet"]["Parameters"], data)["Tags"]


def test_a_create_passes_the_policy_tags():
    assert change_set_tags("CloudFormation.CloudFormationException") == ("CREATE", POLICY_TAGS)


def test_an_update_passes_the_current_tags_so_an_untagged_stack_gets_no_new_tags():
    # attempt 11: tagging an untagged stack on UPDATE made S3 Vectors and the KB storage Conditional replacement
    assert change_set_tags({"Stacks": [{"StackStatus": "UPDATE_COMPLETE"}]}) == ("UPDATE", [])
    current = [{"Key": "owner", "Value": "x"}]
    assert change_set_tags({"Stacks": [{"StackStatus": "UPDATE_COMPLETE", "Tags": current}]}) == ("UPDATE", current)


def test_a_redrive_or_retry_always_reruns_the_registry_gate():
    # Redrive reruns only the unsuccessful state, and re-enters a Fail state (Step Functions redrive behaviour): every
    # Task after the lease catches States.ALL into cleanup and a Fail state, so a redrive never resumes past Preflight;
    # a retry is a new attempt_seq that starts again at Init. AttachSpokeMcpTargets re-reads its records itself.
    states = definition()["States"]
    assert states["AcquireLease"]["Next"] == "Preflight" and payload_step(states["Preflight"]) == "preflight"
    for name, state in states.items():
        if state["Type"] == "Task" and name != "AcquireLease":
            assert any("States.ALL" in item["ErrorEquals"] for item in state.get("Catch", [])), name
