"""Closed, deployment-reviewed native permissions; never consumer policy JSON."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

NativeAction = Literal[
    "bedrock-agentcore:GetGateway", "bedrock-agentcore:GetGatewayTarget",
    "bedrock-agentcore:ListGatewayTargets", "bedrock-agentcore:ListTagsForResource",
    "bedrock-agentcore:InvokeGateway", "lambda:GetFunction", "lambda:GetFunctionConfiguration",
    "lambda:ListTags", "dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem",
    "dynamodb:UpdateItem", "dynamodb:TransactWriteItems", "secretsmanager:GetSecretValue",
    "secretsmanager:DescribeSecret", "sts:AssumeRole", "kms:Decrypt",
    "cognito-idp:DescribeUserPoolClient",
]


class NativePermission(ImmutableSchema):
    permission_ref: str = Field(min_length=1, max_length=512)
    actions: tuple[NativeAction, ...] = Field(min_length=1, max_length=16)
    resource_arns: tuple[str, ...] = Field(min_length=1, max_length=16)
    leading_keys: tuple[str, ...] = Field(default=(), max_length=32)
    leading_key_prefixes: tuple[str, ...] = Field(default=(), max_length=32)
    dynamodb_isolation: Literal["exact-partitions", "dedicated-table"] | None = None
    ownership_receipt_ref: str | None = Field(default=None, min_length=1, max_length=512)

    @model_validator(mode="after")
    def closed_native_authority(self):
        service = {action.partition(":")[0] for action in self.actions}
        if len(service) != 1 or len(set(self.actions)) != len(self.actions):
            raise ValueError("Native permission actions must have one exact owner service")
        if len(set(self.resource_arns)) != len(self.resource_arns):
            raise ValueError("Native permission resources must be unique exact ARNs")
        expected = "iam" if service == {"sts"} else next(iter(service))
        for arn in self.resource_arns:
            parts = arn.split(":", 5)
            if (len(parts) != 6 or not parts[0] == "arn" or not parts[1].startswith("aws")
                    or parts[2] != expected or not parts[4].isdigit() or len(parts[4]) != 12
                    or not parts[5] or any(c in arn for c in "*?\n\r\x00")):
                raise ValueError("Native permissions require exact owner resource ARNs")
            prefix = {"iam": "role/", "kms": "key/", "dynamodb": "table/",
                      "secretsmanager": "secret:", "lambda": "function:",
                      "bedrock-agentcore": "gateway/", "cognito-idp": "userpool/"}[expected]
            if not parts[5].startswith(prefix) or (expected == "dynamodb" and "/index/" in parts[5]):
                raise ValueError("Native permission resource differs from its exact owner type")
        for values in (self.leading_keys, self.leading_key_prefixes):
            if len(values) != len(set(values)) or any(not 1 <= len(v) <= 1024
                    or v != v.strip() or any(ord(c) < 32 or c in "*?" or ord(c) == 127 for c in v)
                    for v in values):
                raise ValueError("Native LeadingKeys must use bounded literal keys or reviewed prefixes")
        if expected == "dynamodb":
            if self.dynamodb_isolation == "exact-partitions":
                if bool(self.leading_keys) == bool(self.leading_key_prefixes):
                    raise ValueError("Scoped native tables require exactly one approved LeadingKeys fence")
            elif self.dynamodb_isolation == "dedicated-table":
                if self.leading_keys or self.leading_key_prefixes or self.ownership_receipt_ref is None:
                    raise ValueError("Dedicated native tables require a reviewed ownership receipt")
            else:
                raise ValueError("Native table permissions require explicit reviewed isolation")
        elif self.dynamodb_isolation is not None or self.leading_keys or self.leading_key_prefixes:
            raise ValueError("Only native DynamoDB permissions accept LeadingKeys conditions")
        return self
