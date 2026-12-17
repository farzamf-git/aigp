"""Read-only bootstrap/parameter validation. No AWS clients, credentials or writes.

A receipt digest binds reviewed native read evidence; it is not a signature or
platform admission. The operator must collect/check the named evidence first.

The E1 flow (plan EXE-3, ``onboarding/e1_flow.py``) takes ``validate`` as the
``before_create`` hook of its fresh-account stack steps (bootstrap -> pinned -> final).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def digest(value):
    return "sha256:" + hashlib.sha256(canonical(value)).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def timestamp(value):
    require(isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value)),
            "Use an exact UTC receipt timestamp.")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def validate(role, gateway, receipt, *, now=None):
    """Validate the entire paired transition before IAM/CloudFormation mutation."""
    now = now or datetime.now(UTC)
    require(isinstance(role, dict) and isinstance(gateway, dict) and isinstance(receipt, dict), "Closed parameter/receipt objects required.")
    # T10.9 (decision Z3): no Gateway client list at any stage; final admits by scope and token_use, Cedar per client.
    require("ApprovedClientIds" not in gateway, "The Gateway client list is retired (T10.9): admission is by scope.")
    keys = {"schema_version", "account_id", "region", "gateway_name", "policy_engine_arn", "source_revision",
            "observed_at", "expires_at", "target_count", "permit_policy_count", "approved_configuration_present",
            "bootstrap_client_id", "existing_client_ids", "evidence_refs"}
    # The one optional key: the reviewed engine rotations (host.py rotate-receipt-engine), newest last.
    require(set(receipt) in (keys, keys | {"policy_engine_rotations"})
            and receipt["schema_version"] == "aigp.gateway-bootstrap.v1", "Closed bootstrap receipt schema required.")
    account, region, name = receipt["account_id"], receipt["region"], receipt["gateway_name"]
    require(isinstance(account, str) and bool(re.fullmatch(r"\d{12}", account)), "Receipt account must be exact.")
    require(isinstance(region, str) and bool(re.fullmatch(r"[a-z]{2}-[a-z]+-\d", region)), "Receipt region must be exact.")
    require(isinstance(name, str) and len(name) <= 48 and bool(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)), "Gateway name must match reviewed native name semantics.")
    require(role.get("GatewayName", "aigp-shared-gateway") == gateway.get("GatewayName", "aigp-shared-gateway") == name, "Gateway name differs from receipt.")
    revision = receipt["source_revision"]
    require(isinstance(revision, str) and bool(re.fullmatch(r"[a-f0-9]{40}", revision)), "Exact source revision required.")
    stage = role.get("Stage", "pinned")
    engine = receipt["policy_engine_arn"]
    require(isinstance(engine, str) and bool(re.fullmatch(fr"arn:aws:bedrock-agentcore:{region}:{account}:policy-engine/[A-Za-z0-9_-]+", engine)), "Policy engine must be exact same account/region.")
    rotations = receipt.get("policy_engine_rotations", [])
    engine_arn = fr"arn:aws:bedrock-agentcore:{region}:{account}:policy-engine/[A-Za-z0-9_-]+"
    require(isinstance(rotations, list) and len(rotations) <= 20 and all(
        isinstance(item, dict) and set(item) == {"from", "to", "rotated_at"} and item["from"] != item["to"]
        and all(isinstance(item[side], str) and re.fullmatch(engine_arn, item[side]) for side in ("from", "to"))
        and timestamp(item["rotated_at"]) for item in rotations)
        and (not rotations or rotations[-1]["to"] == engine), "Engine rotations must end at the receipt's engine.")
    require(role.get("PolicyEngineArn") == engine, "Policy engine differs from receipt.")
    role_arn = gateway.get("GatewayExecutionRoleArn", "")
    require(isinstance(role_arn, str) and bool(re.fullmatch(fr"arn:aws:iam::{account}:role/[A-Za-z0-9+=,.@_/-]+", role_arn)), "Dedicated execution role must be in the reviewed account.")
    for parameters in (role, gateway):
        key = parameters.get("PlatformEncryptionKeyArn", "")
        require(isinstance(key, str) and bool(re.fullmatch(fr"arn:aws:kms:{region}:{account}:key/[a-f0-9-]{{36}}", key)), "Encryption key must be exact same account/region.")
    require(role["PlatformEncryptionKeyArn"] == gateway["PlatformEncryptionKeyArn"], "Encryption key differs between paired parameters.")
    require(gateway.get("EnableGateway") == "true", "Reviewed bootstrap/final transition must explicitly enable Gateway.")
    observed, expires = timestamp(receipt["observed_at"]), timestamp(receipt["expires_at"])
    require(0 < (expires-observed).total_seconds() <= 900, "Original receipt must record a bootstrap deadline within 15 minutes.")
    require(type(receipt["target_count"]) is int and receipt["target_count"] == 0
            and type(receipt["permit_policy_count"]) is int and receipt["permit_policy_count"] == 0
            and receipt["approved_configuration_present"] is False, "Original bootstrap requires zero targets, zero permits and no approved configuration.")
    require(isinstance(receipt["evidence_refs"], list) and 3 <= len(receipt["evidence_refs"]) <= 100
            and all(isinstance(ref, str) and 0 < len(ref) <= 4096 for ref in receipt["evidence_refs"]), "Retain bounded target/policy/configuration read evidence references.")
    client = receipt["bootstrap_client_id"]
    require(isinstance(client, str) and bool(re.fullmatch(r"[a-z0-9]{1,128}", client)), "Reserved bootstrap client ID required.")
    require(isinstance(receipt["existing_client_ids"], list) and 0 < len(receipt["existing_client_ids"]) <= 10000
            and all(isinstance(ref, str) and 0 < len(ref) <= 128 for ref in receipt["existing_client_ids"])
            and client not in receipt["existing_client_ids"], "Bootstrap client must be absent from inventoried production/validation clients.")
    require(role.get("BootstrapExpiresAt") == receipt["expires_at"], "IAM deadline lineage differs from receipt.")
    require(role.get("BootstrapReceiptDigest") == gateway.get("BootstrapReceiptDigest") == digest(receipt), "Receipt digest differs from reviewed evidence.")
    prefix = f"arn:aws:bedrock-agentcore:{region}:{account}:gateway/{name}-"
    if stage == "bootstrap":
        require(0 <= (now - observed).total_seconds() <= 300 and 0 < (expires-now).total_seconds() <= 900
                and 0 < (expires-observed).total_seconds() <= 900, "Bootstrap receipt/deadline must be fresh and expire within 15 minutes.")
        require(gateway.get("GatewayStage") == "bootstrap" and gateway.get("BootstrapClientId") == client, "Foundation must use only the reserved bootstrap client.")
        require(role.get("ExactGatewayArn", "") == gateway.get("PinnedGatewayArn", "") == "", "Bootstrap cannot reuse an existing native Gateway.")
        require(all(parameters.get(field, "") == "" for parameters in (role, gateway)
                    for field in ("RequestInterceptorLambdaArn", "ResponseInterceptorLambdaArn")), "No interceptor effects during bootstrap.")
    else:
        require(stage in {"pinned", "final"}, "Unknown execution stage.")
        exact = role.get("ExactGatewayArn", "")
        require(isinstance(exact, str) and exact.startswith(prefix) and bool(re.fullmatch(re.escape(prefix)+r"[a-z0-9]+", exact)), "Observed native Gateway ARN must match exact reviewed account/region/name.")
        if stage == "pinned":
            require(gateway.get("GatewayStage") == "bootstrap" and gateway.get("BootstrapClientId") == client
                    and gateway.get("PinnedGatewayArn", "") == "", "Pin trust while the Gateway remains closed to all consumer clients.")
            require(all(parameters.get(field, "") == "" for parameters in (role, gateway)
                        for field in ("RequestInterceptorLambdaArn", "ResponseInterceptorLambdaArn")), "Pinning grants no invocation.")
        else:
            require(gateway.get("GatewayStage") == "final" and gateway.get("PinnedGatewayArn") == exact
                    and gateway.get("BootstrapClientId", "") == "", "Final Gateway must use its exact pin and remove bootstrap admission.")
            for field in ("RequestInterceptorLambdaArn", "ResponseInterceptorLambdaArn"):
                # DR35, T1.4: the role names the function (its grant is <function>:*), the Gateway that function's
                # alias (a name that is not all digits), so a code roll moves the alias and no Gateway parameter.
                qualified, function = gateway.get(field), role.get(field)
                require(isinstance(qualified, str) and isinstance(function, str)
                        and bool(re.fullmatch(fr"arn:aws:lambda:{region}:{account}:function:[A-Za-z0-9_-]+:[A-Za-z0-9_-]*[A-Za-z_-][A-Za-z0-9_-]*", qualified))
                        and qualified.rsplit(":", 1)[0] == function, "Final interceptor must be a same-account/region alias of the function the role grants.")
    return {"stage": stage, "bootstrap_receipt_digest": digest(receipt),
            "original_bootstrap_source_revision": revision,
            "gateway_trust": prefix+"*" if stage == "bootstrap" else role["ExactGatewayArn"],
            "native_acceptance": False, "cloud_mutations": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role-parameters", type=Path, required=True)
    parser.add_argument("--gateway-parameters", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(validate(*(json.loads(path.read_text()) for path in
                               (args.role_parameters, args.gateway_parameters, args.receipt))),
                     sort_keys=True))


if __name__ == "__main__":
    main()
