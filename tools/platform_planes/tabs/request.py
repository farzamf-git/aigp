"""Governed request tab: animated sequence, "What if" scenarios, controls panel, demo vs production.

Usage: python3 tools/platform_planes/tabs/request.py   (writes request.html next to this file)
Facts: source/architecture-inventory.md section 4b; apps/console/api/src/aigp_console_api/providers/aws/shared_gateway.py
(SharedGatewayHost.request/response/reconcile); sdk/runtime/.../finops/integrations/gateway/{interceptor,events}.py;
docs/platform-planes.md (gaps 1, 2, 7, 15, 16, 26; execution demo vs production).
Example values in the data blocks are illustrative; field names come from the code.
"""
import json
from pathlib import Path

OUT = Path(__file__).with_name("request.html")

# (id, line 1, line 2, plane, persona): c = Control, e = Execution, None = the use case's own (SERVICE-MAP.md).
# Persona per JOURNEYS-MODEL.md: the Executor deploys and runs every shared box and enforces the bundle; it cannot deviate.
EX = "deployed and run by the Executor (shared)"
ACTORS = [
    ("cl", "Use-case", "client", None, "the Builder's use case, hooked up by the Executor"),
    ("tg", "Target", "tool · agent", None, "a Gateway target: a shared or spoke MCP server, a retrieval tool, or another agent (A2A)"),
    ("cg", "Amazon", "Cognito", "c", "IdP approved by the Platform Controller"),
    ("cd", "Policy", "Engine", "c", "Cedar and Dogwood policies: hub and spoke rules by the Platform Controller, loaded by the Executor"),
    ("gw", "AgentCore", "Gateway", "e", EX), ("rq", "Request", "interceptor", "e", EX),
    ("cx", "Custom", "interceptors", "e", EX + "; Lambdas registered by the Platform Controller, hub then spoke, chained by AIGP"),
    ("rs", "Response", "interceptor", "e", EX), ("lg", "Ledger +", "routing", "e", EX), ("ob", "Observations", "table", "e", EX + "; an approved sink"),
    ("cn", "Console", "dashboards", "o", "read by Execute and the Platform Controller"),
]
# Column groups over the sequence diagram: (plane, persona, first actor, last actor). Order matches ACTORS.
AGROUPS = [("Use case", "Builder's code", "cl", "tg", "u"), ("Control", "Platform Controller", "cg", "cd", "c"),
           ("Execution", "Executor, cannot deviate", "gw", "ob", "e"), ("Observability", "Execute", "cn", "cn", "o")]

# Where each check's rule is defined (Control function, plane model) and where it comes from today.
# Enforcement is always here, in Execution. None = fixed in platform code, not a Control rule.
RULES = {
    "identity": ("Identity and delegation", "Cognito clients and scope in the stack templates", []),
    "envelope": (None, "fixed in shared_gateway.py", []),
    "tool": ("Route policy", "the approved artifact deployed with the stack", [2]),
    "replay": (None, "fixed in shared_gateway.py", []),
    "budget": ("Cost, capacity and resilience", "per-use-case binding config", []),
    "cedar": ("Route policy", "Policy Engine ships with the Gateway stack; no Cedar policies in AIGP templates", [2], "Execution: the Gateway applies the Policy Engine decision"),
    "settle": (None, "fixed in the FinOps interceptor", []),
    "list": ("Route policy", "the approved artifact deployed with the stack", [2]),
    "override": ("Cost, capacity and resilience", "stored in the Console, read by nothing", [1]),
    "audit": ("Evidence and response", "CloudWatch logs only", [7]),
    "bundle": ("Control profiles and bundle", "not published to the runtime", [2]),
    "trace": ("Evidence and response", "synthetic trace ID", [15]),
    "custom": ("Enforcement: custom interceptors", "Lambda ARNs in the hub and spoke bundles", []),
}

SG = "shared_gateway.py"
SDKI = "sdk/runtime/…/finops/integrations/gateway/interceptor.py"

# Controls: id -> (name, chip class, chip text, note, gap list)
CONTROLS = [
    ("identity", "Identity", "ok", "Live", "Gateway CUSTOM_JWT authorizer, then the request interceptor re-verifies the RS256 token.", []),
    ("envelope", "MCP envelope", "ok", "Live", "Closed JSON-RPC 2.0 envelope; only initialize, tools/list, ping, notifications/initialized, tools/call, and A2A message/send to an agent target.", []),
    ("tool", "Tool scope", "ok", "Live", "Tool must be in the client's approved list and target; arguments are validated against the JSON schema.", []),
    ("replay", "Replay", "ok", "Live", "Claim on the Gateway request ID in the routing table, plus a client RPC id alias.", []),
    ("budget", "Budget", "ok", "Live", "Holds at five levels before dispatch, in one transaction: account, LoB, use case, agent (workload identity) and session (with a Dogwood sum session policy). The same levels in demo and production.", []),
    ("custom", "Custom interceptors", "", "", "Hub, then spoke Lambdas, chained by AIGP. Read-only ones run in parallel; transforming ones run in order. Fail closed. Built in demo and prod (v28).", []),
    ("cedar", "Cedar", "part", "Live, after the interceptor", "Cedar permits say who may call what; no permit means denied. Dogwood counts tool calls per conversation (tool rate limiting). It runs after the request interceptor (AWS-documented order).", []),
    ("settle", "Settlement", "ok", "Live", "Response interceptor must reach 'settled', or the caller gets 503.", []),
    ("list", "tools/list filter", "ok", "Live", "On tools/list, the response is cut to the client's approved tools.", []),
    ("override", "Executor override", "", "", "'Pause traffic' publishes a Cedar forbid with an expiry; the policy engine refuses the call (DR18). Restore lifts it.", []),
    ("audit", "Audit retention", "", "", "Decision records go to CloudWatch logs and to an S3 audit archive with Object Lock.", []),
    ("bundle", "Control bundle", "", "", "The Executor deploys only what the signed bundle defines and cannot deviate; the runtime refuses a digest mismatch.", []),
    ("trace", "Correlation", "", "", "One conversation ID and the trace headers travel on every hop; the interceptor writes one join line per request.", []),
]

# Demo vs production rows that really differ on this path (docs/platform-planes.md, hardening.toml).
PROFILE = {
    "same": None,
    "rqlog": dict(what="Request interceptor log group (RequestLog)", demo="7 days; log group Retain", prod="30 days; log group Retain",
                  note="Decision records also go to the S3 audit archive.", gaps=[]),
    "rslog": dict(what="Response interceptor log group (ResponseLog)", demo="7 days; log group Retain", prod="30 days; log group Retain",
                  note="Decision records also go to the S3 audit archive.", gaps=[]),
    "rclog": dict(what="Reconciler log group (ReconcileLog)", demo="7 days; log group Retain", prod="30 days; log group Retain", note="", gaps=[]),
    "routing": dict(what="RequestRouting table (shared)", demo="Retain, deletion protection on, PITR off", prod="Retain, deletion protection on, PITR on",
                    note="Only point-in-time recovery follows the profile.", gaps=[]),
    "binding": dict(what="Binding tables: budget ledger, GatewayCorrelation, ObservationProjection", demo="Delete, PITR off, deletion protection off",
                    prod="Retain, PITR on, deletion protection on", note="Demo values apply with the generated override file. Demo stacks are torn down often.", gaps=[]),
    # v21 owner decisions (JOURNEYS-MODEL.md)
    "policy": dict(what="Gateway policy engine mode", demo="LOG_ONLY: decisions are logged, no call is refused", prod="ENFORCE: a forbid refuses the call",
                   note="Each policy still shows its own ACTIVE or LOG_ONLY mode (v21).", gaps=[]),
    "guard": dict(what="Bedrock Guardrails on model routes", demo="Off by default; Control can turn them on per hub or spoke", prod="On by default",
                  note="v21.", gaps=[]),
}

def S(id, frm, to, label, title, check, data, svc, tpl, fail, ctl=(), ax=None, prof="same", kind="msg", status="pass"):
    return dict(id=id, frm=frm, to=to, label=label, title=title, check=check, data=data, svc=svc, tpl=tpl,
                fail=fail, ctl=list(ctl), ax=ax, prof=prof, kind=kind, status=status, par=None)

def J(v):
    return json.dumps(v, indent=1)

TOKEN = J({"iss": "https://cognito-idp.<region>.amazonaws.com/<pool>", "client_id": "<binding machine client>",
           "token_use": "access", "scope": "aigp-gateway/invoke", "iat": 1762070400, "exp": 1762070700})
ENVELOPE = J({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
              "params": {"name": "<approved tool>", "arguments": {"<arg>": "<value>"}}})
ROUTE = J({"request_id": "<Gateway request ID>", "status": "pending", "client_id": "<client>", "method": "tools/call",
           "tool_name": "<approved tool>", "rpc_id_digest": "<sha256>", "client_rpc_ref": "<sha256>",
           "request_body_digest": "<sha256>", "configuration_digest": "<approved config digest>", "started_at": "<iso time>"})
RESERVE = J({"schema_version": 2, "protocol": "mcp", "request_id": "<Gateway request ID>", "request_digest": "<sha256>",
             "metadata": {"client_id": "<client>", "application_ref": "<app>", "scope_ref": "<scope>",
                          "evidence_class": "provider-live", "method": "tools/call",
                          "components": [{"component_ref": "<component>", "kind": "<kind>", "price_version": "<rate card>",
                                          "maximum_amount_usd": "<max>", "event_id": "usage:<sha256>"}]},
             "reservations": [{"reservation_id": "gateway-<sha256(request_id:index:name)>", "status": "reserved"}]})
RESULT = J({"jsonrpc": "2.0", "id": 7, "result": {"isError": False,
            "content": [{"type": "text", "text": "{\"<usage receipt>\": \"...\"}"}]}})
SETTLED = J({"correlation": {"request_id": "<Gateway request ID>", "status": "settled", "outcome": "success",
                             "settlement_ref": "usage:<sha256>"},
             "usage_event": {"event_id": "usage:<sha256>", "quantities": {"invocations": 1},
                             "estimate": {"amount": "<actual from receipt>"}, "outcome": "success",
                             "attributes": {"provider_billing_final": False}}})
OBS = J([{"event_type": "cost", "source": "aws:shared-gateway", "payload": {"kind": "priced-usage", "currency": "USD"}},
         {"event_type": "metric", "payload": {"metric": "requests", "value": 1}},
         {"event_type": "trace", "payload": {"trace_ref": "trace:<sha256(request_id)>", "status": "ok"}}])

def deny(code, status, rid="id"):
    return J({"statusCode": status, "body": {"jsonrpc": "2.0", rid: 7, "error": {"code": -32002, "message": code}}})

B = {}
def add(*steps):
    for s in steps:
        B[s["id"]] = s

add(
    S("tok", "cl", "cg", "Request token", "Get a machine token",
      "The use-case client signs in with its own per-binding machine client and asks for scope aigp-gateway/invoke.",
      "POST /oauth2/token  grant_type=client_credentials  scope=aigp-gateway/invoke",
      "Amazon Cognito (existing, separately owned pool); Secrets Manager holds the client secret", "application-service-binding.yaml (MachineClient, MachineClientSecret); shared-services.yaml (GatewayResourceServer)",
      "Cognito refuses the token request (no AIGP code involved).", ["identity"], 1),
    S("tokr", "cg", "cl", "Access token (5 min)", "Cognito returns an access token",
      "Access tokens for the machine client live 5 minutes.", TOKEN,
      "Amazon Cognito", "application-service-binding.yaml (MachineClient)", "None at this step.", ["identity"], 1, kind="ret"),
    S("call", "cl", "gw", "Call + token", "Send the call",
      "The client sends one JSON-RPC request with Authorization: Bearer <token>: a shared MCP tool, a spoke MCP tool, a retrieval tool or an A2A call. All take this path (see Call examples).", ENVELOPE,
      "AgentCore Gateway (ProtocolType MCP)", "shared-services.yaml (Gateway, Condition GatewayEnabled)", "None at this step.", ["envelope"], 2),
    S("jwt", "gw", "gw", "Check JWT", "Gateway checks the JWT",
      "CUSTOM_JWT authorizer on the Cognito discovery URL: client ID must be allowed, scope aigp-gateway/invoke, claim token_use=access.", TOKEN,
      "AgentCore Gateway CUSTOM_JWT authorizer", "shared-services.yaml:152-163", "The Gateway rejects the call before any interceptor runs: AWS Gateway refusal, passed through unchanged (code recorded from the np live call), with the Gateway request id and traceparent. A signed-in user outside the agent's spoke gets 403 from the Gateway customClaims rule on the spoke claim.", ["identity"], 2, kind="self"),
    S("fwd", "gw", "rq", "Forward request", "Gateway calls the request interceptor",
      "REQUEST interceptor with PassRequestHeaders. Attached only when GatewayStage=final, pinned version.",
      "event.mcp.gatewayRequest = { headers, body, targetId }  (context carries the Gateway request ID)",
      "AWS Lambda RequestFunction (shared_gateway.request_handler, 30 s)", "shared-interceptors.yaml; shared-services.yaml:172-178",
      "Any error inside the interceptor means deny: 403 ADMISSION_DENIED.", [], 3, prof="rqlog"),
    S("adm", "rq", "rq", "Admission checks", "Admission checks",
      "Re-verify the RS256 token (iss, exp, iat, client_id, token_use, scope; no aud). Client approved and the scope set exact. "
      "Closed envelope (jsonrpc, id, method, params only). tools/call: tool in the client's approved list and target; arguments validated against the JSON schema.",
      ENVELOPE, "AWS Lambda RequestFunction; CognitoMachineVerifier (JWKS cached 300 s)", f"{SG} SharedGatewayHost._request",
      "403 ADMISSION_DENIED (every exception in request() maps to it).", ["identity", "envelope", "tool"], 3, prof="rqlog"),
    S("rep", "rq", "lg", "Replay claim", "Claim the request ID",
      "Conditional put on the Gateway request ID (attribute_not_exists). A second request that reuses an RPC id with different input fails the alias claim.",
      ROUTE, "Amazon DynamoDB aigp-shared-gateway-request-routing; GatewayCorrelation (RPC alias)", f"shared-services.yaml (RequestRouting); {SG} DynamoDBGatewayRouting.claim",
      "409 REQUEST_REPLAY if the request ID is already claimed; 403 ADMISSION_DENIED if the RPC alias does not match.", ["replay"], 3, prof="routing"),
    S("res", "rq", "lg", "Reserve budget", "Reserve budget before dispatch",
      "One reservation per monetary component at its maximum amount, then the correlation record (TTL = correlation_ttl_seconds, default 900 s, allowed 120-3600).",
      RESERVE, "Amazon DynamoDB aigp-<binding>-budget-ledger and aigp-<binding>-gateway-correlation; SDK GatewayFinOpsInterceptor",
      f"application-service-binding.yaml; {SDKI} request()",
      "403 BUDGET_EXCEEDED when the budget guard refuses. 403 ADMISSION_DENIED for any other failure, including a ledger or correlation write (holds stay for the reconciler).", ["budget"], 3, prof="binding"),
    S("ok", "rq", "gw", "Admit", "Admit",
      "Routing status pending → admitted. The interceptor passes the canonical request through (arguments with metadata schemas are stripped).",
      J({"interceptorOutputVersion": "1.0", "mcp": {"transformedGatewayRequest": {"body": "<canonical body>"}}}),
      "AWS Lambda RequestFunction", f"{SG} request()", "None at this step.", [], 3, kind="ret", prof="rqlog"),
    S("az", "gw", "cd", "Cedar authorize", "Cedar decides",
      "AgentCore Policy Engine aigp_shared_routes (LOG_ONLY in demo, ENFORCE in production), no implicit tool permits. It runs after the request interceptor (AWS-documented order).",
      "principal = machine client, action = target operation, resource = Gateway target  (request shape is AgentCore's)",
      "AgentCore Policy Engine (Cedar); GatewayExecutionRole AuthorizeAction", "shared-services.yaml:169-171; shared-gateway-execution-role.yaml",
      "forbid: AWS Gateway refusal, passed through unchanged (code recorded from the np live call).", ["cedar"], 4, prof="policy"),
    S("pm", "cd", "gw", "Permit", "Permit", "No forbid matched and a permit exists for this tool.", "decision = ALLOW",
      "AgentCore Policy Engine", "shared-services.yaml", "None at this step.", ["cedar"], 4, kind="ret"),
    S("inv", "gw", "tg", "Invoke target", "Gateway invokes the target",
      "Target types: shared MCP server (hub, E1), spoke MCP server (per spoke), retrieval tool, API or Lambda tool, another agent for A2A (AgentCore Runtime) or a model (a Gateway inference target). Each comes from the Control catalog. Models are reached only this way: the agent's runtime role has no bedrock:InvokeModel, so a direct call gets AccessDenied. If the primary model (Haiku 5.5) throttles or returns a 5xx, the catalog route switches once to the fallback (Opus 5.5), never after a Guardrail block. Each stage (dev, test, prod) has its own target and Gateway client on the one AIGP demo Gateway.",
      ENVELOPE, "Use-case target (owned by the use case's own stacks)", "Not in AIGP templates",
      "Timeout or error: see the 'target times out' scenario.", [], 5),
    S("rt", "tg", "gw", "Result + receipt", "Target returns a result",
      "To be billable, a tools/call result needs isError=false and exactly one JSON text receipt or structuredContent.", RESULT,
      "Use-case target", "Not in AIGP templates", "None at this step.", [], 5, kind="ret"),
    S("rsp", "gw", "rs", "Response", "Gateway calls the response interceptor",
      "RESPONSE interceptor, pinned version, final stage only. It needs the original correlation record for every admitted request.",
      "event.mcp.gatewayResponse = { statusCode, body }", "AWS Lambda ResponseFunction (shared_gateway.response_handler, 60 s)",
      "shared-interceptors.yaml", "503 SETTLEMENT_UNAVAILABLE if the route or correlation record is missing.", [], 6, prof="rslog"),
    S("set", "rs", "lg", "Settle cost", "Settle the reservation",
      "Idempotent per request ID. Claim a settlement lease, then commit the usage event per reservation, then mark the correlation 'settled'. Settlement always runs before filtering and projections.",
      SETTLED, "Amazon DynamoDB budget ledger + usage outbox, GatewayCorrelation", f"{SG} response(); {SDKI} response()",
      "503 SETTLEMENT_UNAVAILABLE when settlement cannot be proven.", ["settle"], 6, prof="binding"),
    S("prj", "rs", "ob", "Record observations", "Record observations",
      "Only committed outbox facts become cost rows. Also a 'requests' metric, a trace whose ID is a hash of the request ID, and an 'errors' metric when success is unproven. "
      "Owner decision: settlement of the holds still runs before the answer; these evidence rows run after it (a stream or queue, with retries and a dead-letter alarm) and do not hold up the caller.",
      OBS, "Amazon DynamoDB aigp-<binding>-observations (TTL; retention 1-90 days, one platform value); DynamoDB Streams or Amazon SQS for the hand-off", f"{SG} _project",
      "Retried; a dead-letter alarm reaches Execute. A conflicting row raises an alarm, never a 503 and never a silent overwrite (owner decision).", ["trace", "audit"], 6, prof="binding"),
    S("flt", "rs", "rs", "tools/list filter", "Filter the tool list",
      "Only for tools/list: the response keeps only the client's approved tools (max 256). For tools/call this step passes.",
      J({"result": {"tools": ["<approved tools only>"]}}), "AWS Lambda ResponseFunction", f"{SG} response()",
      "503 SETTLEMENT_UNAVAILABLE if the tool catalogue is invalid.", ["list"], 6, kind="self", prof="rslog"),
    S("rok", "rs", "gw", "Settled response", "Response interceptor returns",
      "The interceptor hands the settled (and, for tools/list, filtered) response back to the Gateway.",
      J({"interceptorOutputVersion": "1.0", "mcp": {"transformedGatewayResponse": {"statusCode": 200, "body": "<result>"}}}),
      "AWS Lambda ResponseFunction", f"{SG} response()", "None at this step.", [], 6, kind="ret", prof="rslog"),
    S("back", "gw", "cl", "Answer to caller", "The caller gets the answer",
      "The Gateway returns the settled response to the caller.", RESULT, "AgentCore Gateway", "shared-services.yaml",
      "None at this step.", [], 6, kind="ret", status="done"),
    S("dash", "ob", "cn", "Console reads", "Execute sees the evidence",
      "Execute watches health, cost and traces through the sinks Control approved; the Platform Controller approves the evidence or tightens the rules. Console dashboards read the observations table; Control's response actions reach the Executor.",
      "GET /v1/operations/dashboard  ·  ConsumerProjectionReader reads aigp-<binding>-observations", "Console API Lambda; Amazon DynamoDB observations table",
      "console.yaml (ConsoleApiFunction); consumer_projection.py", "None at this step.", [], None),
)

CX = "AWS Lambda RequestFunction invokes each registered custom Lambda (lambda:InvokeFunction granted to the interceptor role)"
CXT = "Hub and spoke bundles: interceptor ARN, stage, order, fail-closed (JOURNEYS-MODEL v8, v9)"
CXF = "403 ADMISSION_DENIED: an error, a timeout, invalid output or a refusal from any custom Lambda denies the call."
HOLD = ("All holds and the correlation record are written in one DynamoDB transaction (TransactWriteItems), so either every level holds or none does. "
        "Reservation IDs are derived from the request ID, so a Gateway retry repeats the same holds.")
add(
    S("cxh", "rq", "cx", "Hub custom checks", "Hub custom interceptors (read-only)",
      "AIGP's request interceptor invokes each hub custom Lambda that only reads the request. Read-only checks are independent: the result is the AND of all of them, so they run at the same time. "
      "Custom Lambdas must be idempotent (the Gateway may retry) and stay under Lambda's 6 MB synchronous payload limit.",
      J({"stage": "REQUEST", "layer": "hub", "lambda_arn": "<registered ARN>", "mode": "read-only", "fail_closed": True}), CX, CXT, CXF, ["custom"], 3, prof="rqlog"),
    S("cxs", "rq", "cx", "Spoke custom checks", "Spoke custom interceptors (read-only)",
      "The spoke's read-only Lambdas run in the same parallel group as the hub ones. A spoke can add Lambdas after the hub ones but never remove or reorder them. Any refusal denies the call.",
      J({"stage": "REQUEST", "layer": "spoke", "lambda_arn": "<registered ARN>", "mode": "read-only", "fail_closed": True}), CX, CXT, CXF, ["custom"], 3, prof="rqlog"),
    S("cxm", "rq", "cx", "Transforming checks, in order", "Transforming custom interceptors (in order)",
      "A custom Lambda that changes the request gets the output of the one before it, so the order is part of the rule: hub ones first, then spoke ones, in list order. These cannot run in parallel.",
      J({"stage": "REQUEST", "order": ["<hub ARN 1>", "<hub ARN 2>", "<spoke ARN 1>"], "mode": "transform"}), CX, CXT, CXF, ["custom"], 3, prof="rqlog"),
    S("resA", "rq", "lg", "Hold: account", "Hold on the account budget",
      "One hold per monetary component at its maximum amount, on the account's budget. " + HOLD,
      J({"budget_ref": "account:<account>", "reservation_id": "gateway-<sha256>", "amount_usd": "<max>"}),
      "Amazon DynamoDB budget ledger (account level)", "Hub bundle: account budget and breach action", "403 BUDGET_EXCEEDED when this level has no room.", ["budget"], 3, prof="binding"),
    S("resL", "rq", "lg", "Hold: LoB", "Hold on the LoB (spoke) budget",
      "The same hold on the spoke's budget, which the spoke set inside the hub limit. " + HOLD,
      J({"budget_ref": "lob:<spoke>", "reservation_id": "gateway-<sha256>", "amount_usd": "<max>"}),
      "Amazon DynamoDB budget ledger (LoB level)", "Spoke bundle: LoB budget and breach action", "403 BUDGET_EXCEEDED when this level has no room.", ["budget"], 3, prof="binding"),
    S("resG", "rq", "lg", "Hold: agent", "Hold on the agent budget",
      "The same hold on the calling agent's budget, keyed on its workload identity (v22). " + HOLD,
      J({"budget_ref": "agent:<workload identity>", "reservation_id": "gateway-<sha256>", "amount_usd": "<max>"}),
      "Amazon DynamoDB budget ledger (agent level); AgentCore Identity (workload identity)", "Hub and spoke bundles: agent budget and breach action", "403 BUDGET_EXCEEDED when this level has no room.", ["budget"], 3, prof="binding"),
    S("resS", "rq", "lg", "Hold: session", "Hold on the session budget",
      "The same hold on the single session's budget (v22). A Dogwood session policy with sum over the session's call cost backs the same limit in the policy engine. " + HOLD,
      J({"budget_ref": "session:<session id>", "reservation_id": "gateway-<sha256>", "amount_usd": "<max>"}),
      "Amazon DynamoDB budget ledger (session level); AgentCore Policy (Dogwood sum)", "Hub and spoke bundles: session budget and breach action", "403 BUDGET_EXCEEDED when this level has no room.", ["budget"], 3, prof="binding"),
    S("rcx", "rs", "cx", "Response custom checks", "Response custom interceptors",
      "After settlement, AIGP invokes the response-stage Lambdas: read-only ones in parallel, transforming ones in order (hub, then spoke). Fail closed: any error withholds the answer.",
      J({"stage": "RESPONSE", "hub": ["<ARN>"], "spoke": ["<ARN>"]}), "AWS Lambda ResponseFunction invokes each registered custom Lambda", CXT,
      "AIGP refusal: its own code, a short reason and a docs link. SETTLEMENT_UNAVAILABLE is kept for settlement refusals only (v19).", ["custom"], 6, prof="rslog"),
)
B["res"].update(label="Hold: use case", title="Hold on the use-case budget", fail="403 BUDGET_EXCEEDED when this level has no room.",
                check="One reservation per monetary component at its maximum amount on the use case's ledger, then the correlation record (TTL = correlation_ttl_seconds, default 900 s, allowed 120-3600). " + HOLD + " Any other failure, including a ledger or correlation write, is 403 ADMISSION_DENIED; uncertain holds stay for the reconciler.")
B["set"]["check"] += " With several components, the per-reservation commits are independent and run in parallel; the 'settled' mark waits for all of them."

FAILS = {
    "rep_x": S("rep_x", "rq", "lg", "Already claimed", "Replay refused",
               "The conditional put on the Gateway request ID fails, so this request ID was already claimed.",
               ROUTE, B["rep"]["svc"], B["rep"]["tpl"], "409 REQUEST_REPLAY", ["replay"], 3, prof="routing", status="deny"),
    "rep_r": S("rep_r", "rq", "gw", "409 REQUEST_REPLAY", "Interceptor denies with 409",
               "reason=native_request_replay. No budget is reserved; the target is never called.",
               deny("REQUEST_REPLAY", 409), "AWS Lambda RequestFunction → AgentCore Gateway", f"{SG}:593 request()",
               "409 REQUEST_REPLAY", [], 3, kind="deny", prof="rqlog", status="deny"),
    "adm_x": S("adm_x", "rq", "rq", "Tool refused", "Admission refuses",
               "The tool is not in the client's approved list or target, or the arguments fail the JSON schema. Internal messages: "
               "'Tool route is outside the approved application boundary', 'Tool arguments must be a closed object', or a schema error.",
               J({"method": "tools/call", "params": {"name": "<tool not approved>", "arguments": {"<arg>": "<wrong type>"}}}),
               B["adm"]["svc"], B["adm"]["tpl"], "403 ADMISSION_DENIED", ["tool"], 3, kind="self", prof="rqlog", status="deny"),
    "adm_r": S("adm_r", "rq", "gw", "403 ADMISSION_DENIED", "Interceptor denies with 403",
               "reason=admission_unavailable. The caller sees only the code, never the internal message. Nothing is reserved.",
               deny("ADMISSION_DENIED", 403), "AWS Lambda RequestFunction → AgentCore Gateway", f"{SG}:605-607 request() except branch",
               "403 ADMISSION_DENIED", [], 3, kind="deny", prof="rqlog", status="deny"),
    "res_x": S("res_x", "rq", "lg", "Hold: LoB refused", "The LoB budget refuses",
               "The budget guard for the LoB (spoke) does not allow the hold. Any level can refuse: account, LoB, use case, agent or session. The transaction is cancelled, so no hold stays on any level. The SDK interceptor returns its own denial; the host passes it through unchanged.",
               J({"decision": {"allowed": False, "reason": "<budget policy reason>"}}), B["res"]["svc"], f"{SDKI} request(): deny(request, reason=decision.reason)",
               "403 BUDGET_EXCEEDED", ["budget"], 3, prof="binding", status="deny"),
    "res_r": S("res_r", "rq", "gw", "403 BUDGET_EXCEEDED", "Interceptor denies with 403",
               "A budget refusal is BUDGET_EXCEEDED, not ADMISSION_DENIED. ADMISSION_DENIED is returned for any other failed admission check (identity, scope, envelope, tool, arguments, RPC alias, custom interceptor) or a failed ledger or correlation write. Routing stays 'pending'.",
               deny("BUDGET_EXCEEDED", 403), "SDK GatewayFinOpsInterceptor → AgentCore Gateway", "sdk/runtime/…/gateway/events.py deny_protocol",
               "403 BUDGET_EXCEEDED", [], 3, kind="deny", prof="rqlog", status="deny"),
    "az_x": S("az_x", "cd", "gw", "Forbid", "Cedar forbids",
              "A forbid matched, or no permit exists (no implicit tool permits). Cedar runs after the request interceptor, so the budget is already reserved.",
              "decision = DENY", "AgentCore Policy Engine", "shared-services.yaml:169-171", "AWS Gateway refusal, passed through unchanged (code recorded from the np live call)", ["cedar"], 4, kind="ret", status="deny"),
    "az_r": S("az_r", "gw", "cl", "Policy denial", "Caller is refused",
              "The refusal comes from AgentCore Gateway, not AIGP code, and reaches the caller unchanged with the Gateway request id and traceparent. "
              "The np live call records the code and whether the response interceptor runs after a policy deny; if it does not, the reserved hold expires and the reconciler charges it in full.",
              "AWS Gateway refusal (passed through unchanged)", "AgentCore Gateway", "shared-services.yaml", "AWS Gateway refusal, passed through unchanged (code recorded from the np live call)", [], 4, kind="deny", status="deny"),
    "set_x": S("set_x", "rs", "lg", "Settlement unproven", "Settlement fails",
               "The settlement lease is held elsewhere, a ledger write fails, or the correlation does not reach 'settled'. "
               "A result without a valid receipt is classed UNKNOWN: holds are charged in full. If settlement cannot be proven, AIGP withholds the answer with 403 RESPONSE_WITHHELD (not retryable, so a retry never pays again), a short reason and a docs link. A response after the correlation expired is settled conservatively and the answer is returned (G-6). An AWS error status passes through unchanged; its holds are still charged in full.",
               J({"correlation": {"status": "reserved | settling", "outcome": None}}), B["set"]["svc"], B["set"]["tpl"],
               "403 RESPONSE_WITHHELD", ["settle"], 6, prof="binding", status="deny"),
    "set_r": S("set_r", "rs", "gw", "403 RESPONSE_WITHHELD", "Interceptor withholds with 403",
               "reason=settlement_unproven. The target already ran; the answer is withheld because its cost cannot be proven. Not retryable: a client retry with the same RPC id gets the cached answer only after a proven settlement.",
               deny("RESPONSE_WITHHELD", 403), "AWS Lambda ResponseFunction → AgentCore Gateway", f"{SG} response() except branch",
               "403 RESPONSE_WITHHELD", [], 6, kind="deny", prof="rslog", status="deny"),
    "to_x": S("to_x", "tg", "gw", "No answer (timeout)", "Target times out",
              "No result comes back. The caller sees the AgentCore Gateway timeout, passed through unchanged with the Gateway request id and traceparent. "
              "If the Gateway calls the response interceptor with an error status, the hold is charged in full at once; AIGP does not replace the Gateway's error.",
              "no gatewayResponse body", "Use-case target; AgentCore Gateway", "Not in AIGP templates", "AWS Gateway refusal, passed through unchanged (code recorded from the np live call)", [], 5, kind="ret", status="deny"),
    "to_w": S("to_w", "lg", "lg", "Hold waits (TTL)", "The hold stays reserved",
              "The correlation stays 'reserved' until correlation_ttl_seconds passes (default 900 s, allowed 120-3600). Nothing releases it.",
              J({"correlation": {"status": "reserved", "expires_at": "<started + ttl>"}}), "Amazon DynamoDB GatewayCorrelation (GSI pending-expiry)",
              "application-service-binding.yaml", "None at this step.", ["budget"], 7, kind="self", prof="binding", status="wait"),
    "to_rc": S("to_rc", "lg", "lg", "Reconciler charges hold", "Reconciler charges the hold",
               "Every 5 minutes, reconcile_expired settles each expired hold conservatively: it commits the full reserved amount. It never releases it.",
               J({"correlation": {"status": "settled", "outcome": "reconciled-conservative"}, "result": {"scanned": 1, "settled": 1, "skipped": 0, "failed": 0}}),
               "Amazon EventBridge rate(5 minutes) → AWS Lambda ReconcileFunction (300 s)", f"shared-interceptors.yaml (ReconciliationSchedule); {SDKI} reconcile_expired",
               "Lambda raises 'Shared Gateway reconciliation has incomplete native settlements' if any hold fails (error alarm path).", ["budget"], 7, kind="self", prof="rclog", status="done"),
    "ov_s": S("ov_s", "cn", "cn", "Pause stored", "An override is stored",
              "The Executor applies Control's intervention: POST /v1/execute/resilience/overrides stores a versioned, expiring override and deploys it through AWS AppConfig (JSON schema validator, zero-bake strategy). The override key includes the stage (dev, test or prod), so pausing dev leaves prod answering.",
              J({"override": {"target_ref": "<use case>", "action": "disable", "expires_at": "<time>", "version": 1}}),
              "Console API Lambda; AWS AppConfig (kill switches, routing overrides, bundle head)", "console.yaml:753; main.py:1541-1564", "None at this step.", ["override"], None, kind="self"),
    "ov_n": S("ov_n", "rq", "rq", "Override check", "The request interceptor reads the override",
              "The request interceptor reads the active override for the use case and stage from AWS AppConfig and refuses the call. Nothing is reserved; the target is never called. If the AppConfig poll is more than 60 s stale, every call is refused (fail closed); an alarm fires at 30 s.",
              "active(<use case>)  →  override: disable", "AWS Lambda RequestFunction", "routing/resilience/fleet.py",
              "Refused: the use case is paused.", ["override"], 3, kind="self", status="deny"),
    "ov_r": S("ov_r", "rq", "gw", "Paused: denied", "Interceptor denies the paused call",
              "The caller sees only the denial code, never the internal reason.",
              "denial with the pause reason", "AWS Lambda RequestFunction → AgentCore Gateway", "routing/resilience/fleet.py",
              "Refused: the use case is paused.", [], 3, kind="deny", prof="rqlog", status="deny"),
    "t_bundle": S("t_bundle", "rq", "rq", "Bundle digest check", "Check the control bundle",
                  "On activation, Control publishes a resolved bundle (profile ref, digest, mode, owner configurations). The runtime refuses a digest mismatch.",
                  J({"bundle": {"profile_ref": "<active profile>", "digest": "sha256:<…>", "mode": "enforce"}}), "AWS Lambda RequestFunction; signed bundle (KMS, S3, AppConfig)",
                  "Control bundle (hub and spoke)", "Refused on a digest mismatch", ["bundle"], 3, kind="self"),
    "t_trace": S("t_trace", "cl", "gw", "traceparent header", "Carry the caller's trace",
                 "AgentCore Observability for the Gateway; pass traceparent through passRequestHeaders; never log the Authorization header.",
                 "traceparent: 00-<trace-id>-<span-id>-01", "AgentCore Gateway, AgentCore Observability", "Gateway passRequestHeaders", "None at this step.", ["trace"], 2),
    "cx_x": S("cx_x", "rq", "cx", "Spoke checks: refused", "A spoke custom check refuses",
              "One spoke Lambda refuses, errors, times out or returns invalid output. It ran in parallel with the hub checks; one refusal is enough to deny, whatever the others return.",
              J({"layer": "spoke", "lambda_arn": "<registered ARN>", "result": "deny | error | timeout"}), CX, CXT, CXF, ["custom"], 3, prof="rqlog", status="deny"),
    "cx_r": S("cx_r", "rq", "gw", "403 ADMISSION_DENIED", "Interceptor denies with 403",
              "AIGP returns its refusal (transformedGatewayResponse). The replay claim and the budget holds have not run, so nothing is held and the target is never called.",
              deny("ADMISSION_DENIED", 403), "AWS Lambda RequestFunction → AgentCore Gateway", f"{SG} request() except branch",
              "403 ADMISSION_DENIED", [], 3, kind="deny", prof="rqlog", status="deny"),
    "t_triage": S("t_triage", "cn", "cn", "Triage agent drafts a finding", "The Observability Triage agent helps Execute",
                  "The agent correlates traces, cost and health anomalies and drafts a finding for the Platform Controller or the Executor. "
                  "It proposes only; Execute must Apply it, and it changes nothing.",
                  J({"finding": {"to": "Platform Controller | Executor", "evidence": ["<trace>", "<cost row>", "<alarm>"], "status": "proposal"}}),
                  "Observability Triage agent, AWS DevOps Agent; EventBridge, SNS for the hand-off", "AIGP assistive agent", "None: a proposal, never an action", [], None, kind="self"),
}
for _k in ("rep_r", "adm_r", "res_r", "set_r", "ov_r", "cx_r"):
    _s = FAILS[_k]
    FAILS[_k + "c"] = S(_k + "c", "gw", "cl", _s["label"], "Gateway returns the denial",
                        "The Gateway passes the interceptor's denial to the caller.", _s["data"], "AgentCore Gateway",
                        "shared-services.yaml", _s["fail"], [], _s["ax"], kind="deny", status="deny")
B.update(FAILS)

# Target order. Members of a parallel group (PARS) sit next to each other.
H = ["tok", "tokr", "call", "jwt", "fwd", "adm", "cxh", "cxs", "cxm", "rep", "resA", "resL", "res", "resG", "resS", "ok", "az", "pm", "inv", "rt",
     "rsp", "set", "rcx", "flt", "rok", "back", "prj", "dash"]
def pre(sid):
    return H[:H.index(sid)]
SCEN = [
    dict(id="happy", name="Happy path", out="200: answer returned, cost settled, evidence back to Control", k="ok", steps=H,
         layer="Hub, then spoke, then use case"),
    dict(id="replay", name="Replayed request", out="409 REQUEST_REPLAY at the replay claim; no budget held", k="deny", steps=pre("rep") + ["rep_x", "rep_r", "rep_rc"],
         layer="Hub: platform code, the same for every spoke"),
    dict(id="tool", name="Tool not approved or arguments invalid", out="403 ADMISSION_DENIED at the admission checks; nothing held", k="deny", steps=pre("adm") + ["adm_x", "adm_r", "adm_rc"],
         layer="Use case: its approved tools, inside the spoke and hub catalog"),
    dict(id="custom", name="Custom interceptor refuses", out="403 ADMISSION_DENIED at the custom checks; nothing held", k="deny",
         steps=pre("cxh") + ["cxh", "cx_x", "cx_r", "cx_rc"], layer="Spoke: a spoke Lambda refuses; the hub ones ran beside it"),
    dict(id="budget", name="Budget exhausted", out="403 BUDGET_EXCEEDED at the holds; no hold stays on any level", k="deny",
         steps=pre("resA") + ["resA", "res_x", "res", "resG", "resS", "res_r", "res_rc"], layer="Account, LoB, use-case, agent and session budgets: here the LoB budget refuses"),
    dict(id="cedar", name="Policy forbid", out="Refused by the policy engine (Cedar or Dogwood)", k="deny", steps=pre("pm") + ["az_x", "az_r"],
         layer="Hub and spoke policies in one engine; any forbid wins"),
    dict(id="settle", name="Settlement unavailable", out="503 SETTLEMENT_UNAVAILABLE at settlement; the target already ran", k="deny", steps=pre("set") + ["set_x", "set_r", "set_rc"],
         layer="Hub: platform code, the same for every spoke"),
    dict(id="timeout", name="Target times out", out="Hold stays, then the reconciler charges it in full", k="deny", steps=pre("rt") + ["to_x", "to_w", "to_rc"],
         layer="Use case target; the hub reconciler cleans up"),
    dict(id="pause", name="Executor “Pause traffic” (Control's intervention)", out="Refused at the request interceptor: the use case is paused; nothing held", k="deny",
         steps=["ov_s"] + pre("cxh") + ["ov_n", "ov_r", "ov_rc"], layer="Executor intervention on one use case"),
]
# Steps inserted after these steps in every scenario.
OVERLAY = {"call": "t_trace", "adm": "t_bundle", "dash": "t_triage"}

# One plain sentence per step; the longer text sits in the step's Details.
PLAIN = dict(
    tok="The use case asks Cognito for a short-lived machine token.", tokr="Cognito returns an access token that lives 5 minutes.",
    call="The use case sends one call with the token: a tool, a retrieval or another agent.", jwt="The Gateway checks the token before anything else runs.",
    fwd="The Gateway hands the request to AIGP's request interceptor.", adm="AIGP re-checks the token, the request shape and the tool.",
    cxh="AIGP runs the hub's read-only custom checks.", cxs="AIGP runs the spoke's read-only custom checks, beside the hub ones.",
    cxm="Custom checks that change the request run one by one: hub, then spoke.",
    rep="AIGP claims the request ID so the same call cannot run twice.",
    resA="Hold the maximum cost on the account budget.", resL="Hold the maximum cost on the LoB (spoke) budget.",
    res="Hold the maximum cost on the use-case budget.", resG="Hold the maximum cost on the agent budget (its workload identity).",
    resS="Hold the maximum cost on the session budget.", ok="AIGP admits the request and passes it on.",
    az="The policy engine checks the hub and spoke policies; a forbid wins.", pm="No policy forbids the call, so it may go ahead.",
    inv="The Gateway calls the target: an MCP tool, a retrieval tool or another agent.", rt="The target returns a result with a usage receipt.",
    rsp="The Gateway hands the result to AIGP's response interceptor.", set="AIGP turns the hold into the actual cost.",
    rcx="AIGP runs the response custom checks: hub, then spoke.", flt="For a tool list, AIGP removes tools the client may not use.",
    rok="AIGP hands the checked answer back to the Gateway.", back="The caller gets the answer.",
    prj="Cost, metric and trace rows are written after the answer goes out.", dash="Execute sees the evidence in the Console.",
    rep_x="The request ID was already claimed.", rep_r="AIGP refuses with 409 REQUEST_REPLAY; nothing is held.",
    adm_x="The tool is not approved, or its arguments are wrong.", adm_r="AIGP refuses with 403 ADMISSION_DENIED; nothing is held.",
    cx_x="A spoke custom check refuses the call.", cx_r="AIGP refuses with 403 ADMISSION_DENIED; nothing is held.",
    res_x="The LoB budget has no room for this call.", res_r="AIGP refuses with 403 BUDGET_EXCEEDED; no hold stays on any budget.",
    az_x="A policy forbids the call.", az_r="The Gateway refuses the caller.",
    set_x="AIGP cannot prove the cost.", set_r="AIGP withholds the answer with 503 SETTLEMENT_UNAVAILABLE.",
    to_x="The target does not answer in time.", to_w="The hold stays until its time limit.", to_rc="The reconciler charges the full hold.",
    ov_s="The Executor pauses the use case in the Console.", ov_n="AIGP sees the pause and refuses.", ov_r="AIGP refuses; the caller sees the code, not the reason.",
    t_bundle="AIGP checks that the running rules match the signed bundle.", t_trace="The caller's trace ID travels with the request.",
    t_triage="The Triage agent drafts a finding; Execute decides.",
)
for _k, _s in B.items():
    _s["plain"] = PLAIN.get(_k) or ("The Gateway passes the refusal to the caller." if _k.endswith("c") and _k[:-1] in FAILS else None)
    assert _s["plain"], _k
# Parallel groups (target): members are independent, so they run at the same time. Fail closed: any member's refusal denies.
PARS = {"call": "Call + trace header", "adm": "Admission + bundle checks (parallel)", "cx": "Hub + spoke checks (parallel)", "res": "Holds: account, LoB, use case, agent, session (parallel)", "out": "Answer + async evidence (decided)"}
for _g, _ids in {"call": ["call", "t_trace"], "adm": ["adm", "t_bundle"], "cx": ["cxh", "cxs", "cx_x"], "res": ["resA", "resL", "res", "resG", "resS", "res_x"], "out": ["back", "prj"]}.items():
    for _k in _ids:
        B[_k]["par"] = _g

DATA = dict(pars=PARS, rules=RULES, actors=ACTORS, agroups=AGROUPS, controls=CONTROLS, profile=PROFILE, steps=B, scen=SCEN, overlay=OVERLAY)

CSS = r"""
.rq-sel{font:inherit;font-size:13px;max-width:280px;padding:5px 8px;border:1px solid var(--ink);border-radius:6px;background:#fff;margin-right:8px}
.rq-sm{font-size:13px;margin:8px 0}
.rq-dtabs{display:flex;gap:2px;border-bottom:1px solid var(--bd);margin:12px 0 0}
.rq-dtabs button{font:inherit;font-size:12.5px;padding:6px 10px;border:0;border-bottom:2px solid transparent;background:none;color:var(--mu);cursor:pointer}
.rq-dtabs button[aria-selected="true"]{color:var(--ink);border-bottom-color:var(--or);font-weight:700}
.rq-dp{padding:8px 0 0;font-size:13px}
.rq-cap{margin:0 0 4px;font-size:11px;color:var(--mu)}
.rq-play{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:0 0 8px}
.rq-btn{font:inherit;font-size:13px;padding:5px 12px;border:1px solid var(--ink);border-radius:6px;background:#fff;color:var(--ink);cursor:pointer;min-width:64px}
.rq-btn.pri{background:#0972d3;border-color:#0972d3;color:#fff;font-weight:700}.rq-btn.pri:hover{background:#033160;border-color:#033160}
.rq-btn.ghost{border-color:var(--bd);color:var(--tx)}.rq-btn:not(:disabled):hover{background:#f2f8fd}.rq-btn.pri:not(:disabled):hover{background:#033160}
.rq-btn:disabled{opacity:.45;cursor:default}
.rq-play select{font:inherit;font-size:13px;padding:4px}
.rq-prog{flex:1;min-width:120px;height:6px;background:var(--bg);border-radius:3px;overflow:hidden}
.rq-prog i{display:block;height:100%;width:0;background:#0972d3;transition:width .2s}
.rq-tgl{display:inline-flex;gap:6px;align-items:center;font-size:13px;margin-left:8px}
.rq-seg{display:inline-flex;border:1px solid var(--ink);border-radius:6px;overflow:hidden}
.rq-seg button{font:inherit;font-size:12px;padding:4px 10px;border:0;background:#fff;color:var(--ink);cursor:pointer}
.rq-seg button[aria-pressed="true"]{background:var(--ink);color:#fff}
#rq-root :focus-visible,.rq-dsrc :focus-visible{outline:3px solid #0972d3;outline-offset:2px}
.rq-grid{display:grid;grid-template-columns:minmax(0,1fr) 400px;gap:24px;align-items:start;margin:12px 0 14px}
@media (max-width:1100px){.rq-grid{grid-template-columns:1fr}}
.rq-stage{border:1px solid var(--bd);border-radius:8px;padding:8px;overflow-x:auto;background:#fff}
@media (max-width:760px){.rq-stage{-webkit-mask-image:linear-gradient(90deg,#000 calc(100% - 28px),#0000);mask-image:linear-gradient(90deg,#000 calc(100% - 28px),#0000);padding-right:28px}}
.rq-stage svg{display:block;width:100%;min-width:700px;height:auto}
.rq-cue{display:none;margin:0 0 4px;font-size:12px;color:var(--mu);text-align:right}
@media (max-width:760px){.rq-stage svg{min-width:920px}.rq-cue{display:block}}  /* phones: keep labels about 12 px and scroll */
.rq-row{cursor:pointer}
.rq-row .ln{stroke:#c6cccc;stroke-width:1.3;fill:none}
.rq-row{opacity:.62;transition:opacity .2s}
svg:not(:has(.rq-row.cur)) .rq-row{opacity:1}
svg:not(:has(.rq-row.cur)) .rq-row text{fill:#414d5c}
.rq-row text{font-size:13.5px;fill:#5f6b7a;paint-order:stroke;stroke:#fff;stroke-width:3px;stroke-linejoin:round}
.rq-row.done{opacity:.85}.rq-row.done .ln{stroke:#5f6b7a}.rq-row.done text{fill:#414d5c}
.rq-row.cur{opacity:1}.rq-row:hover{opacity:1}
.rq-row.cur .ln{stroke:#0972d3;stroke-width:2.6}.rq-row.cur text{fill:#000;font-weight:700}
.rq-row.cur .hl{fill:#f2f8fd}
.rq-row.deny .ln{stroke:#d91515}.rq-row.deny text{fill:#a50e0e}
.rq-row.gap .ln{stroke:#ff9900;stroke-dasharray:4 3}.rq-row.gap text{fill:#6b4d03}
.rq-row.target .ln{stroke:#0972d3;stroke-dasharray:5 3}.rq-row.target text{fill:#034b8c;font-style:italic}
.rq-row.ret .ln{stroke-dasharray:5 4}
.rq-row .ln.dn,.rq-row.cur .ln.dn{stroke:#d91515}
.rq-row .pbg{fill:#fff7ee}.rq-row .pbar{fill:#e07b1a}
.rq-chip.par{background:#fff2e5;color:#9f4c08}
.rq-layer{display:block;font-weight:400;font-size:12.5px;color:var(--mu)}
.rq-row:hover .hl{fill:#f2f8fd}
.rq-act rect{fill:#232f3e}.rq-act text{fill:#fff;font-size:13.5px}
.rq-act.ic rect{fill:#fff2e5;stroke:#9f4c08}.rq-act.ic text{fill:#6b3305}
.rq-act.on rect{stroke:#0972d3;stroke-width:3}
.rq-pkt{fill:#0972d3;stroke:#fff;stroke-width:2}
.rq-pkt.deny{fill:#d91515}.rq-pkt.gap{fill:#ffd480}
.rq-fail{color:#a50e0e;font-weight:600}
.rq-prof{background:var(--bg);border-radius:6px;padding:6px 8px;font-size:13px}
.rq-ctl{margin:24px 0 0}.rq-ctl ul{margin-top:8px}
.rq-ctl h3,.rq-pv h3{font-size:15px;margin:0 0 6px}
.rq-ctl ul{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:6px}
.rq-ctl li{border:1px solid var(--bd);border-radius:6px;padding:6px 9px;font-size:13px;background:#fff}
.rq-ctl li b{display:block}
.rq-ctl li .rq-st{float:right;font-size:11px;font-weight:700;color:var(--mu)}
.rq-ctl li.acted{}.rq-ctl li.acted .rq-st{color:#035e09}
.rq-ctl li.now{border-color:#0972d3;background:#f2f8fd}
.rq-ctl li.denied{}.rq-ctl li.denied .rq-st{color:#a50e0e}
.rq-ctl li.flag{}.rq-ctl li.flag .rq-st{color:#8a3f06}
.rq-ctl li.tg{border-style:dashed}
.rq-ctl li.tgo{display:none}html.rq-ov .rq-ctl li.tgo{display:block}
.rq-ctl li small{color:var(--mu)}
.rq-pv{margin:8px 0 0}.rq-pv table{margin-top:8px}
.rq-pv table{border-collapse:collapse;width:100%;font-size:13px}
.rq-pv th,.rq-pv td{border:1px solid var(--bd);padding:5px 8px;text-align:left;vertical-align:top}
.rq-pv th{background:var(--ink);color:#fff}
html[data-profile="demo"] .rq-pv td.c-demo,html[data-profile="production"] .rq-pv td.c-prod{background:#f2f8fd;font-weight:600}
.rq-ax{margin-top:8px}
.rq-ax button{font:inherit;font-size:12.5px;color:var(--lk);background:none;border:1px solid var(--lk);border-radius:6px;padding:3px 9px;cursor:pointer}
.rq-all{margin:8px 0 0;border-top:1px solid var(--bd);padding-top:8px}
.rq-all summary{cursor:pointer;font-weight:600}
.rq-all ol{font-size:13px}
.rq-all h4{margin:10px 0 2px;font-size:14px}
.rq-pl{display:flex;flex-wrap:wrap;align-items:center;gap:8px;list-style:none;margin:0 0 12px;padding:0;font-size:13px}
.rq-pl li{padding:4px 10px;border-radius:6px;border:1px solid #c8b5e7;background:#f1ebfb;color:#6741ae}
.rq-pl li.exe{border-color:#e6bc90;background:#fff2e5;color:#9f4c08}.rq-pl li.obs{border-color:#d5dbdb;background:#f2f3f3;color:#414d5c}
.rq-pl li+li::before{content:"→";margin:0 10px 0 -18px;color:var(--mu)}
.rq-pl small{color:var(--mu)}
.rq-rl{font-size:13px}.rq-rl b.c{color:#6741ae}.rq-rl b.e{color:#9f4c08}
.rq-act.cp rect{fill:#6741ae}.rq-act.ep rect{fill:#9f4c08}.rq-act.ep.ic rect{fill:#fff2e5}.rq-act.op rect{fill:#2c5d8f}
.rq-grp rect{fill:#f2f3f3;stroke:#c6ccd2}.rq-grp text{font-size:13.5px;font-weight:700;fill:#232f3e}.rq-grp text.pp{font-size:13px;font-weight:400;fill:#414d5c}
.rq-grp.p-c rect{fill:#f1ebfb;stroke:#c8b5e7}.rq-grp.p-c text{fill:#6741ae}.rq-grp.p-e rect{fill:#fff2e5;stroke:#e6bc90}.rq-grp.p-e text{fill:#9f4c08}.rq-grp.p-o rect{fill:#eef3f9;stroke:#a9bfd8}.rq-grp.p-o text{fill:#2c5d8f}
.rq-grp text.pp{fill:#414d5c}.rq-grp.p-o text{font-size:12px}.rq-grp.p-o text.pp{font-size:12px}.rq-ev.p-o .rq-tag{background:#eef3f9;color:#2c5d8f}
.rq-drow{display:flex;flex-wrap:wrap;gap:6px 8px;align-items:center;margin:0;font-size:13px}.rq-drow .rq-btn{min-width:0}
.rq-dsrc .rq-isl{margin-top:0}.rq-alltx ol{font-size:13px}.rq-alltx h4{margin:10px 0 2px;font-size:14px}
.rq-isl{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:16px 0 0;font-size:13px}
.rq-isl .bx{padding:5px 10px;border:1px solid var(--bd);border-radius:6px;background:#fff}
.rq-isl .bx.vpc{border:1.5px dashed #0972d3}
.rq-isl .ar{color:var(--mu)}
.rq-isl small{flex-basis:100%;color:var(--mu)}
.rq-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}

.rq-play{gap:8px;margin:0}
.rq-lbl{font-weight:700;font-size:13px}
.rq-opts{position:relative}
.rq-opts summary{cursor:pointer;font-size:13px;padding:5px 10px;border:1px solid var(--bd);border-radius:6px;list-style:none}
.rq-opts summary::-webkit-details-marker{display:none}
.rq-opts summary::after{content:" ▾";color:var(--mu)}
.rq-optp{position:absolute;right:0;top:calc(100% + 6px);z-index:5;display:grid;gap:12px;padding:14px 16px;background:#fff;border:1px solid var(--bd);border-radius:8px;box-shadow:0 4px 16px rgba(0,7,22,.12);min-width:250px;font-size:13px}
.rq-optp .rq-tgl{margin:0}
.rq-tl{padding:0;margin:0;position:sticky;top:64px;max-height:calc(100vh - 88px);overflow:auto;border:1px solid var(--bd);border-radius:8px;background:#fff;scroll-behavior:smooth}
.rq-tlh{position:sticky;top:0;z-index:1;display:flex;justify-content:space-between;gap:8px;padding:12px 16px;background:#fff;border-bottom:1px solid var(--bd);font-size:14px}
.rq-tlh span{color:var(--mu);font-size:13px;font-variant-numeric:tabular-nums}
.rq-feed{list-style:none;margin:0;padding:12px;display:grid;gap:6px}
.rq-empty{padding:28px 12px;color:var(--mu);font-size:14px;line-height:1.55;text-align:center}
.rq-ev{min-width:0;border:1px solid var(--bd);border-radius:8px;background:#fff;animation:rq-in .25s cubic-bezier(.16,1,.3,1)}
.rq-ev.after{opacity:.55}
.rq-ev.on{border-color:#0972d3;box-shadow:0 1px 4px rgba(9,114,211,.15)}
.rq-evh{all:unset;box-sizing:border-box;display:flex;align-items:center;gap:8px;width:100%;padding:7px 10px;cursor:pointer;font-size:13px;border-radius:8px}
.rq-evh:hover{background:#f2f8fd}
.rq-evh:focus-visible{outline:3px solid #0972d3;outline-offset:-2px}
.rq-num{flex:none;min-width:20px;font-size:12px;color:var(--mu);font-variant-numeric:tabular-nums;text-align:right}
.rq-tag{flex:none;font-size:11px;font-weight:700;padding:1px 7px;border-radius:10px;background:#f2f3f3;color:#414d5c;max-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rq-ev.p-c .rq-tag{background:#f1ebfb;color:#6741ae}.rq-ev.p-e .rq-tag{background:#fff2e5;color:#9f4c08}
.rq-hd{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rq-ev.on .rq-hd{font-weight:700;white-space:normal}
.rq-chip{flex:none;font-size:11px;font-weight:700;padding:1px 7px;border-radius:10px}
.rq-chip.deny{background:#fff0f0;color:#a50e0e}.rq-chip.gap{background:#fff7e0;color:#6b4d03}.rq-chip.tgt{background:#f2f8fd;color:#034b8c}.rq-chip.wait{background:#f2f3f3;color:#414d5c}
.rq-evb{padding:0 12px 12px 38px;font-size:13.5px;line-height:1.5}
.rq-evb p{margin:0 0 8px}
.rq-route{font-size:12px;color:var(--mu)}
.rq-res{color:var(--mu);font-size:13px}.rq-res b{margin-right:4px;color:var(--tx)}.rq-res.rq-fail,.rq-res.rq-fail b{color:#a50e0e}
.rq-tech summary{cursor:pointer;font-size:13px;font-weight:600;color:#0972d3}
.rq-tech .rq-rl{margin:8px 0 0}
.rq-tech pre{margin:0;max-height:200px;overflow:auto;background:#0f1b2a;color:#e6edf3;font-size:11.5px;line-height:1.4;padding:8px;border-radius:6px;white-space:pre-wrap;word-break:break-word}
.rq-end{padding:10px 12px;border-radius:8px;font-size:13.5px;font-weight:600;border:1px solid}
.rq-end.ok{background:#e9f7ea;border-color:#9fd3a3;color:#035e09}.rq-end.deny{background:#fff0f0;border-color:#f2a9a9;color:#a50e0e}.rq-end.gap{background:#fff7e0;border-color:#e6cf86;color:#6b4d03}
@keyframes rq-in{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){.rq-ev{animation:none}.rq-tl{scroll-behavior:auto}}
@media (max-width:1100px){.rq-tl{position:static;max-height:70vh}}
@media print{.rq-play,.rq-ax,.rq-drow{display:none}.rq-tl{position:static;max-height:none;overflow:visible}.rq-grid{grid-template-columns:1fr}.rq-ctl li.tgo{display:block}}
"""

# Identity end to end and DR18 (plan jolly-swimming-dream, PRs #464 to #473). Plain words first; header names in Details.
def _tbl(head, rows):
    th = "".join(f"<th>{h}</th>" for h in head)
    return "<table><thead><tr>" + th + "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>"


IDS = [
    ("User", "Cognito, through the token checked at the first hop", "Cedar principal; then the interceptor sets the verified user header and drops any value the caller sent"),
    ("Client", "Cognito, at each hop", "Cedar tag; the interceptor sets the verified client header the same way"),
    ("Runtime", "AgentCore", "The workload token chain and Runtime spans. AWS handles the workload token; neither the agent nor AIGP touches it"),
    ("Conversation (session)", "The caller", "One ID is the policy session, the Runtime session and the Memory session. Sent in the session headers on every call"),
    ("Job (optional)", "The caller; never used to allow anything", "The job header"),
    ("Trace", "", "<code>traceparent</code> and <code>baggage</code>"),
]
TARGETS = [
    ("Agent Runtime (HTTP, MCP, A2A)", "Allowlisted headers on the target and the Runtime; the interceptor sets user and client", "Both allowlists present"),
    ("Remote MCP, OpenAPI, HTTP or A2A passthrough, API Gateway", "Allowlisted headers on the target", "Target allowlist present"),
    ("Lambda tool", "The interceptor adds an <code>_aigp</code> object (user, client, session, job, trace) to the tool arguments", "Tool schema accepts <code>_aigp</code>"),
    ("Smithy (AWS APIs)", "Not delivered; joined through the Gateway request ID", "None"),
    ("Model routes", "The agent sends request metadata on model calls; the ledger records it", "None"),
]
IDD = ('<div class="drawer-src rq-dsrc" id="rq-idd" data-title="Identity on every hop, and native enforcement (DR18)" hidden>'
       '<p class="rq-sm">A call goes Consumer → Gateway → agent Runtime → Gateway → tools and models. Every hop carries who is asking and which conversation it belongs to, so a policy can count per conversation and one search finds the whole conversation in the logs.</p>'
       + _tbl(["ID", "Who vouches for it", "How it travels"], IDS)
       + '<p class="rq-cap">Per target type</p>' + _tbl(["Target", "How the IDs arrive", "Build check"], TARGETS)
       + '<p class="rq-sm">The use case declares in its kit which way each target uses; the Build preflight (DR21) refuses a kit that does not match. JWT passthrough to the Runtime failed live on 12 Nov, so it is not used.</p>'
       '<details class="rq-tech"><summary>Details</summary><p class="rq-sm">Headers: <code>X-Amzn-Bedrock-AgentCore-Runtime-Session-Id</code>, and the custom '
       '<code>…-Custom-Policy-Session-Id</code>, <code>-User-Id</code>, <code>-Client-Id</code>, <code>-Job-Id</code>, defined once as <code>ENVELOPE_HEADERS</code> '
       '(<code>delegation/propagation.py</code>). The custom session header is there because AWS does not document whether the Gateway forwards the Runtime session header. '
       'Allowlists: the target <code>MetadataConfiguration</code> (10 at most) and the Runtime <code>RequestHeaderConfiguration</code> (20 at most).</p></details>')
DR18 = ('<p class="rq-cap" id="rq-dr18">Native enforcement (DR18)</p>'
        '<p class="rq-sm">AgentCore now does most admission natively. The interceptor keeps only what AWS cannot do.</p>'
        + _tbl(["Check", "Now done by"], [
            ("Who may call what", "Cedar permits: hook-up read-back creates them; no permit means denied"),
            ("Pause, disable a route, revoke", "A Cedar forbid with an expiry, published by the Console; restore lifts it"),
            ("Tool rate limiting", "A Dogwood count per conversation; Control sets the limit per use case (hub <code>tool_rate_limit</code>, default 50)"),
            ("Guardrails", "Guardrails in policy, one policy per guardrail on the model and Runtime targets"),
            ("Throttling", "Gateway rate limits per use case (fail open, so throttling only)"),
        ])
        + '<p class="rq-cap">Kept in the interceptor</p><ul class="rq-sm"><li>The money ledger: budget hold and settle, budget caps</li>'
        '<li>Verified user and client headers to targets</li><li><code>_aigp</code> for Lambda tools</li><li>One join line per request (session, user, trace, request ID, amounts)</li>'
        '<li>The head pin and version check, and quarantine (moving it to Cedar is on the prod roadmap)</li></ul>'
        '<p class="rq-sm">Only the platform deploy path may call <code>UpdateGateway</code> (one Deny in the np boundary), so nobody else can switch enforcement off.</p></div>')

HTML = """<div class="view rq-root" data-view="request" id="rq-root"><h2>One governed request</h2>
<p class="lede">One call (tool, retrieval or A2A) through every hub and spoke check.</p>
<div class="rq-play" role="group" aria-label="Sequence player">
 <label class="rq-lbl" for="rq-sel">Scenario</label><select id="rq-sel" class="rq-sel"></select>
 <button type="button" class="rq-btn pri" id="rq-playb" aria-label="Play">▶ Play</button>
 <button type="button" class="rq-btn" id="rq-step" aria-label="Step forward">Step ▶</button>
 <button type="button" class="rq-btn" id="rq-back" aria-label="Back one step">◀ Back</button>
 <button type="button" class="rq-btn ghost" id="rq-reset">Reset</button>
 <span class="rq-seg" role="group" aria-label="Timing"><button type="button" data-mode="seq" aria-pressed="false">Sequential</button><button type="button" data-mode="par" aria-pressed="true">Parallel (target)</button></span>
 <span class="rq-prog" aria-hidden="true"><i id="rq-bar"></i></span>
 <details class="rq-opts"><summary>Options</summary><div class="rq-optp">
  <label>Speed <select id="rq-speed"><option value="0.5">0.5×</option><option value="1" selected>1×</option><option value="2">2×</option></select></label>
  </div></details>
</div>
<div class="rq-grid">
 <p class="rq-cue" aria-hidden="true">Scroll sideways →</p><div class="rq-stage"><svg id="rq-svg" role="img" aria-labelledby="rq-svgt"><title id="rq-svgt">One governed request through the shared AgentCore Gateway: the Executor enforces the Platform Controller's rules, Execute reads the evidence</title></svg></div>
 <section class="rq-tl" id="rq-det" aria-label="Run timeline"><div class="rq-tlh" id="rq-tlh"></div><ol class="rq-feed" id="rq-feed" aria-live="polite"></ol></section>
</div>
<p class="rq-drow"><button type="button" class="rq-btn ghost" data-drawer="rq-ctld">Controls and open questions</button>
<button type="button" class="rq-btn ghost" data-drawer="rq-exd">Call examples</button>
<button type="button" class="rq-btn ghost" data-drawer="rq-agd">Agents</button>
<button type="button" class="rq-btn ghost" data-drawer="rq-tpd">Placement</button>
<button type="button" class="rq-btn ghost" data-drawer="rq-idd">Identity and DR18</button>
<button type="button" class="rq-btn ghost" data-drawer="rq-pvd">Demo vs production</button>
<button type="button" class="rq-btn ghost" data-drawer="rq-all">Every scenario as text</button>
<button type="button" class="rq-btn ghost" data-drawer="rq-arc">Architecture diagrams</button>
<a href="platform-planes.md#execution-plane">Details →</a>
<button type="button" class="rq-btn ghost" data-ax-lane="governed">See it in the architecture →</button></p>
<div class="drawer-src rq-dsrc rq-ctl" id="rq-ctld" data-title="Controls on this path and open questions" hidden>
<ol class="rq-pl" aria-label="Personas on this path"><li><b>Platform Controller</b> defines the hub and spoke rules <small>(Control)</small></li><li class="exe"><b>Executor</b> enforces them here, cannot deviate <small>(Execution)</small></li><li class="obs"><b>Execute</b> watches the evidence <small>(Observability)</small></li><li><b>Platform Controller</b> approves it or tightens</li></ol>
<p class="rq-sm">Control publishes the rules in the signed hub and spoke bundles; the Executor's overrides apply on this path.</p>
<p class="rq-sm">The request interceptor checks identity, envelope and tool, runs the hub, then spoke custom interceptors, then claims the request ID and holds the account, LoB, use-case, agent and session budgets; the policy engine decides; the response interceptor settles the cost or withholds the answer.</p>
<p class="rq-sm">AIGP's own refusals keep AIGP codes, each with a short reason and a docs link; AIGP never remaps Gateway codes.</p>
<div class="callrow">
  <div class="callout"><b>Order confirmed by AWS.</b> The Gateway validates the JWT, then runs the request interceptor, then evaluates Cedar (AgentCore blog, “Secure AI agents with Policy and Lambda interceptors in Amazon Bedrock AgentCore gateway”). AWS Gateway refusals (JWT failure, Cedar or Dogwood forbid, timeout) pass through unchanged, with the Gateway request id and traceparent. One np live call per case records the code and whether the response interceptor runs after a deny, and builds the error table (code or message → layer → likely cause → fix).</div>
  <div class="callout"><b>Reconciler.</b> Every 5 min it settles expired holds in full (conservative settle, never a release).</div>
</div>
<ul id="rq-ctls" aria-label="Controls on this path"></ul></div>
__IDD__<div class="drawer-src rq-dsrc" id="rq-exd" data-title="Call examples: the same path for every call" hidden>
<p class="rq-sm">In plain words: an agent asks the Gateway for something, and the Gateway runs every check before it passes the call on. A shared tool, a spoke tool, a search over documents and a call to another agent all take the same path, with the same token, budget, policy and trace.</p>
<p class="rq-sm">Technically: each is one JSON-RPC request to the shared AgentCore Gateway. The target is a Gateway target from the Control catalog; the Gateway prefixes each tool with its target name (<code>target___tool</code>).</p>
<p class="rq-cap">1. Shared MCP tool: a hub MCP server, attached once per hub (E1), that every spoke the catalog allows can use</p>
<pre>{"jsonrpc": "2.0", "id": 11, "method": "tools/call",
 "params": {"name": "hub-fx-rates___get_rate", "arguments": {"pair": "EURUSD"}}}</pre>
<p class="rq-cap">2. Spoke MCP tool: one LoB's own MCP server, attached per spoke (Execute spoke); other spokes cannot see it</p>
<pre>{"jsonrpc": "2.0", "id": 12, "method": "tools/call",
 "params": {"name": "lending-crm___find_customer", "arguments": {"customer_ref": "&lt;ref&gt;"}}}</pre>
<p class="rq-cap">3. Retrieval (RAG) is a tool call: a retrieval tool target, approved with its data classification</p>
<pre>{"jsonrpc": "2.0", "id": 13, "method": "tools/call",
 "params": {"name": "policy-docs___retrieve", "arguments": {"query": "early repayment fee", "top_k": 5}}}</pre>
<p class="rq-cap">4. A2A call: one agent asks another agent, through the Gateway, never directly</p>
<pre>{"jsonrpc": "2.0", "id": 14, "method": "message/send",
 "params": {"message": {"role": "user", "messageId": "&lt;uuid&gt;",
  "parts": [{"kind": "text", "text": "Check affordability for &lt;ref&gt;"}]}}}</pre>
<p class="rq-sm">The callee is an agent on AgentCore Runtime, registered as a Gateway target. Its own tool and model calls go back through the Gateway too.</p></div>
<div class="drawer-src rq-dsrc" id="rq-agd" data-title="AIGP agents around this request" hidden>
<div class="rq-isl" aria-label="Agents around this request"><span class="bx"><b>Before:</b> the Deployment Planning agent drafts the Executor’s plan and the hook-up to the shared Gateway, and checks the plan against the hub and spoke bundles. The deployment gate and a second approver decide.</span><span class="ar" aria-hidden="true">→</span><span class="bx"><b>This request</b> runs only what was deployed</span><span class="ar" aria-hidden="true">→</span><span class="bx"><b>After:</b> the Observability Triage agent, connected to AWS DevOps Agent, drafts a finding for Execute to Apply</span>
<small>Agents propose and explain; people and deterministic gates decide. They run under the same bundles.</small></div></div>
<div class="drawer-src rq-dsrc" id="rq-tpd" data-title="Placement" hidden>
<div class="rq-isl" aria-label="Placement"><span class="bx vpc">Agent runtime in an Agent Island VPC, no direct exits</span><span class="ar" aria-hidden="true">→</span><span class="bx">Gateway, the only exit</span><span class="ar" aria-hidden="true">→</span><span class="bx">MCP tools, retrieval tools, other agents, models</span>
<small>Each use case's runtime sits in its own Agent Island VPC; the shared Gateway is its only exit.</small></div></div>
<div class="drawer-src rq-dsrc rq-pv" id="rq-pvd" data-title="Demo vs production on this path" hidden><div id="rq-pvt"></div></div>
<div class="drawer-src rq-dsrc rq-alltx" id="rq-all" data-title="Every scenario as text" hidden><div id="rq-allb"></div></div>
<div class="drawer-src rq-dsrc" id="rq-arc" data-title="Architecture diagrams" hidden>
<p class="rq-sm">Each diagram is a draw.io source in <code>docs/architecture/</code> with its PNG and SVG exports and a doc. Facts come from the code on main.</p>
<ul class="rq-sm"><li><a href="architecture/gateway-interceptors.md">Gateway interceptors</a>: the four interceptor functions, their inputs and refusal codes</li><li><a href="architecture/governed-call.md">Governed call</a>: Console, Try the agent, Runtime, Gateway and targets, with the agentcore-wiring checks</li><li><a href="architecture/control-delivery.md">Control → Execution delivery</a>: publish to the interceptors, with the single owner and control-delivery check of each hop</li><li><a href="architecture/deploy-readiness.md">Deploy readiness</a>: CI, preflight and post-deploy tiers, check families, modes and doctor checks</li><li><a href="architecture/token-flow.md">Token flow</a>: which token each hop carries</li><li><a href="architecture/binding-lifecycle.md">Gateway binding lifecycle</a>: quarantined to verified</li><li><a href="architecture/client-versions.md">Client versions: N and N-1</a>: how a client version advances</li><li><a href="architecture/budget-hold-settle.md">Budget hold → settle → reconcile</a>: the budget states of one call</li><li><a href="architecture/overrides-pause.md">Executor Pause → Gateway overrides</a>: the kill switch path</li><li><a href="architecture/stage-lease.md">Hook-up stage lease</a>: one hook-up per stage at a time</li></ul></div>
</div>
"""

JS = r"""
(function(){
// The shared page API (window.AIGP) is defined after the tab markup, so start on DOMContentLoaded.
function init(){
var D=__DATA__;
var root=document.getElementById('rq-root'); if(!root) return;
var $$=function(id){return document.getElementById(id);}; // drawer sources may sit in the shell drawer, outside root
var $=function(s){return root.querySelector(s);};
var esc=function(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});};
var RM=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;
var NS='http://www.w3.org/2000/svg', W=1040, COL=W/D.actors.length, AT=36, TOP=AT+52, RH=24, SP=5, RY=[], LY=19;
var X={}; D.actors.forEach(function(a,i){X[a[0]]=COL*i+COL/2;});
var IC={rq:1,rs:1};
function rule(c){var r=D.rules[c]; if(!r) return '';
  return (r[0]?'<b class="c">Defined</b> Control · '+esc(r[0]):'<b class="c">Defined</b> platform code')+' · <b class="e">Enforced</b> '+esc(r[3]||'Execution');}
var sc=D.scen[0], seq=[], rows=[], RI=[], MODE='par', cur=-1, timer=null, playing=false, anim=null;
// rows: playback units. Parallel mode puts consecutive members of one group (step.par) in one row; cur and hi index rows.
function layout(par){var R=[],ri=[];seq.forEach(function(s,i){var r=R[R.length-1];
  if(par&&s.par&&r&&seq[r[0]].par===s.par)r.push(i);else R.push([i]);ri[i]=R.length-1;});return [R,ri];}
var CTL={}; D.controls.forEach(function(c){CTL[c[0]]=c;});
function gapLinks(g){return g.map(function(n){return '<a href="#gap-'+n+'">gap '+n+'</a>';}).join(', ');}
function build(s){var out=[];s.steps.forEach(function(id){out.push(D.steps[id]);if(D.overlay[id])out.push(D.steps[D.overlay[id]]);});return out;}
function el(t,a,p){var e=document.createElementNS(NS,t);for(var k in a)e.setAttribute(k,a[k]);if(p)p.appendChild(e);return e;}
function draw(){
  var svg=$('#rq-svg'); while(svg.lastChild&&svg.lastChild.tagName!=='title') svg.removeChild(svg.lastChild);
  // Each row: label on top, then its arrows (one per parallel member, SP apart); the row grows with its members so labels never sit on lines.
  // Fixed row budget (560): Sequential (more rows) gets shorter rows, down to about 19, where the label still clears its line.
  var ex=0;rows.forEach(function(M){ex+=(M.length-1)*SP;});RH=Math.min(24,(560-ex)/rows.length);LY=Math.min(19,RH-2.5);
  RY=[];var acc=TOP;rows.forEach(function(M){RY.push(acc);acc+=RH+(M.length-1)*SP;});
  var H=acc+14; svg.setAttribute('viewBox','0 0 '+W+' '+H);
  var defs=el('defs',{},svg);
  [['a','#8d99a8'],['d','#232f3e'],['c','#0972d3'],['r','#d91515'],['g','#ff9900'],['t','#0972d3']].forEach(function(m){
    var mk=el('marker',{id:'rq-m'+m[0],viewBox:'0 0 10 10',refX:9,refY:5,markerWidth:7,markerHeight:7,orient:'auto-start-reverse'},defs);
    el('path',{d:'M0,0L10,5L0,10z',fill:m[1]},mk);});
  D.agroups.forEach(function(G){var x1=X[G[2]]-COL/2+2,x2=X[G[3]]+COL/2-2,g=el('g',{'class':'rq-grp p-'+G[4]},svg);
    el('rect',{x:x1,y:2,width:x2-x1,height:32,rx:4},g);
    var t=el('text',{x:(x1+x2)/2,y:15,'text-anchor':'middle'},g);t.textContent=G[0];
    var t2=el('text',{x:(x1+x2)/2,y:29,'text-anchor':'middle','class':'pp'},g);t2.textContent=G[1];});
  D.actors.forEach(function(a){var x=X[a[0]];
    el('line',{x1:x,y1:AT+44,x2:x,y2:H-6,stroke:'#d5dbdb','stroke-dasharray':'3 4'},svg);
    var g=el('g',{'class':'rq-act'+(IC[a[0]]?' ic':'')+(a[3]?' '+a[3]+'p':''),'data-a':a[0]},svg);
    el('title',{},g).textContent=a[1]+' '+a[2]+': '+({c:'Control plane',e:'Execution plane',o:'Observability plane'}[a[3]]||'the use case’s own')+' · '+a[4];
    el('rect',{x:x-COL/2+2,y:AT,width:COL-4,height:44,rx:5},g);
    var t1=el('text',{x:x,y:AT+19,'text-anchor':'middle','font-weight':700},g);t1.textContent=a[1];
    var t2=el('text',{x:x,y:AT+36,'text-anchor':'middle'},g);t2.textContent=a[2];});
  rows.forEach(function(M,r){var top=RY[r], k=M.length, rh=RH+(k-1)*SP, y=top+LY+(k-1)*SP/2, g=el('g',{'class':'rq-row','data-r':r},svg);
    if(k>1){el('rect',{'class':'pbg',x:2,y:top+1,width:W-4,height:rh},g);el('rect',{'class':'pbar',x:2,y:top+1,width:3,height:rh},g);}
    el('rect',{'class':'hl',x:2,y:top+1,width:W-4,height:rh,fill:'transparent'},g);
    var tx,anc='start';
    M.forEach(function(i,j){var s=seq[i],yy=y+(j-(k-1)/2)*SP,x1=X[s.frm],x2=X[s.to],a;
      if(s.frm===s.to){var L=x1>W-170?-1:1;a=el('path',{d:'M'+x1+','+(yy-6)+' h'+(18*L)+' v'+(k>1?6:8)+' h'+(-16*L)},g);if(!j){tx=x1+22*L;if(L<0)anc='end';}}
      else{var dir=x2>x1?1:-1;a=el('line',{x1:x1,y1:yy,x2:x2-dir*4,y2:yy},g);if(!j)tx=Math.min(x1,x2)+(x2<x1&&s.to==='cl'?14:6);}
      a.setAttribute('class','ln');a.setAttribute('data-i',i);});
    var s0=seq[M[0]],t=el('text',{x:tx,y:top+12,'text-anchor':anc},g);
    t.textContent=(r+1)+' '+(k>1?(D.pars[s0.par]||s0.label):s0.label);
    g.addEventListener('click',function(){stop();go(r);});});
  var pk=el('g',{id:'rq-pkts'},svg);
}
function mark(s,r){var m=r<cur?'d':'a';if(r===cur)m='c';if(r<=cur){if(s.status==='deny')m='r';else if(s.status==='gap')m='g';}if(s.kind==='target')m='t';return 'url(#rq-m'+m+')';}
function paint(){
  root.querySelectorAll('.rq-row').forEach(function(g){var r=+g.dataset.r,M=rows[r].map(function(i){return seq[i];}),c='rq-row';
    var any=function(f){return M.some(f);},all=function(f){return M.every(f);};
    if(r<cur)c+=' done';if(r===cur)c+=' cur';if(r<=cur&&all(function(s){return s.status==='deny';}))c+=' deny';if(r<=cur&&any(function(s){return s.status==='gap';}))c+=' gap';
    if(all(function(s){return s.kind==='target';}))c+=' target';if(all(function(s){return s.kind==='ret'||s.kind==='deny';}))c+=' ret';g.setAttribute('class',c);
    g.querySelectorAll('.ln').forEach(function(l){var s=seq[+l.dataset.i];l.setAttribute('class','ln'+(r<=cur&&s.status==='deny'?' dn':''));l.setAttribute('marker-end',mark(s,r));});});
  root.querySelectorAll('.rq-act').forEach(function(g){var M=cur<0?[]:rows[cur];g.classList.toggle('on',M.some(function(i){return g.dataset.a===seq[i].frm||g.dataset.a===seq[i].to;}));});
  $('#rq-bar').style.width=(rows.length?((cur+1)/rows.length*100):0)+'%';
  $('#rq-back').disabled=cur<=0; $('#rq-step').disabled=cur>=rows.length-1;
  detail(); controls(); movePkt();
}
function movePkt(){var G=$('#rq-pkts'); if(!G) return; if(anim){cancelAnimationFrame(anim);anim=null;}
  while(G.firstChild)G.removeChild(G.firstChild); if(cur<0) return;
  var M=rows[cur],k=M.length,P=M.map(function(i,j){var s=seq[i];
    return {s:s,y:RY[cur]+LY+(k-1)*SP/2+(j-(k-1)/2)*SP,c:el('circle',{'class':'rq-pkt'+(s.status==='deny'?' deny':s.status==='gap'?' gap':''),r:k>1?5:7},G)};});
  function at(p,e){var x1=X[p.s.frm],x2=X[p.s.to];p.c.setAttribute('cx',x1===x2?x1+Math.sin(e*Math.PI)*18:x1+(x2-x1)*e);p.c.setAttribute('cy',p.y);}
  if(RM){P.forEach(function(p){at(p,1);});return;}
  P.forEach(function(p){at(p,0);});
  var t0=null,dur=650/spd();
  function f(ts){if(!t0)t0=ts;var q=Math.min(1,(ts-t0)/dur),e=q<.5?2*q*q:1-Math.pow(-2*q+2,2)/2;
    P.forEach(function(p){at(p,e);}); if(q<1)anim=requestAnimationFrame(f);else anim=null;}
  anim=requestAnimationFrame(f);
}
function spd(){return +$('#rq-speed').value||1;}
function profRow(key){var r=D.profile[key]; if(!r) return '<div class="rq-prof"><b>Same in both</b> demo and production at this step.</div>';
  var p=(window.AIGP&&AIGP.profile)?AIGP.profile.get():'demo', v=p==='production'?r.prod:r.demo, o=p==='production'?r.demo:r.prod;
  return '<div class="rq-prof"><b>'+esc(r.what)+'</b><br>'+(p==='production'?'Production':'Demo')+': '+esc(v)+'<br><small>Other profile: '+esc(o)+'</small>'+
    (r.note?'<br><small>'+esc(r.note)+(r.gaps.length?' '+gapLinks(r.gaps):'')+'</small>':'')+'</div>';}
var DT='data', TECH=false, hi=-1, AN={};
D.actors.forEach(function(a){AN[a[0]]=[a[1]+' '+a[2],a[3],a[4]];});
var CH={deny:['Refused','deny'],gap:['Gap','gap'],target:['🎯 Target','tgt'],wait:['Waiting','wait']};
function card(s,i){var r=RI[i],M=rows[r],on=r===cur,f=AN[s.frm],t=AN[s.to],ch=CH[s.status];
  var n=(r+1)+(M.length>1?'abcdefgh'[M.indexOf(i)]:'');
  var h='<li class="rq-ev p-'+(f[1]||'u')+(on?' on':'')+(r>cur?' after':'')+'" data-i="'+i+'">'+
   '<button type="button" class="rq-evh" aria-expanded="'+on+'" aria-label="Step '+n+': '+esc(s.title)+'">'+
   '<span class="rq-num">'+(s.kind==='target'?'🎯':n)+'</span><span class="rq-tag">'+esc(f[0])+'</span>'+
   '<span class="rq-hd">'+esc(s.title)+'</span>'+(M.length>1?'<span class="rq-chip par">parallel</span>':'')+(ch?'<span class="rq-chip '+ch[1]+'">'+ch[0]+'</span>':'')+'</button>';
  if(!on) return h+'</li>';
  var cl=s.ctl.map(function(c){return '<span class="chip">'+esc(CTL[c][1])+'</span>';}).join(' ');
  var T=[['data','Data'],['ctl','Controls'],['prof','Demo vs prod'],['code','Code']].filter(function(x){return x[0]!=='ctl'||cl;});
  if(!T.some(function(x){return x[0]===DT;}))DT='data';
  var body={data:'<p class="rq-cap">'+(s.kind==='target'?'Target shape':'Example values')+'</p><pre>'+esc(s.data)+'</pre>',ctl:cl,prof:profRow(s.prof),code:'<code>'+esc(s.tpl)+'</code>'}[DT];
  return h+'<div class="rq-evb"><p>'+esc(s.plain)+'</p>'+
   (s.status==='deny'||!/^None/.test(s.fail)?'<p class="rq-res'+(s.status==='deny'?' rq-fail':'')+'"><b>'+(s.status==='deny'?'Result':'If it fails')+'</b> '+esc(s.fail)+'</p>':'')+
   '<details class="rq-tech"'+(TECH?' open':'')+'><summary>Details</summary>'+
   '<p class="rq-route">'+esc(f[0])+(s.frm===s.to?'':' → '+esc(t[0]))+'<br><small>'+esc(f[2])+'</small></p><p>'+esc(s.check)+'</p>'+
   (s.ctl.length?'<p class="rq-rl"><b>Rule</b> '+s.ctl.map(function(c){return '<b>'+esc(CTL[c][1])+'</b>: '+rule(c);}).join('<br>')+'</p>':'')+
   '<p class="rq-rl"><b>Services</b> '+esc(s.svc)+'</p>'+
   '<div class="rq-dtabs" role="tablist" aria-label="Step details">'+T.map(function(x){var o=x[0]===DT;
     return '<button type="button" role="tab" id="rq-dt-'+x[0]+'" data-dt="'+x[0]+'" aria-selected="'+o+'" aria-controls="rq-dp" tabindex="'+(o?0:-1)+'">'+x[1]+'</button>';}).join('')+'</div>'+
   '<div class="rq-dp" id="rq-dp" role="tabpanel" aria-labelledby="rq-dt-'+DT+'">'+body+'</div>'+
   '<div class="rq-ax">'+(s.ax?'<button type="button" data-ax-lane="governed" data-ax-step="'+s.ax+'">See it in the architecture (step '+s.ax+') →</button>':'<button type="button" data-ax-lane="governed">See the governed lane in the architecture →</button>')+'</div>'+
   '</details></div></li>';}
function detail(){var f=$('#rq-feed'),hd=$('#rq-tlh');
  hd.innerHTML='<b>'+esc(sc.name)+'<small class="rq-layer">Layer: '+esc(sc.layer)+'</small></b><span>'+(cur<0?rows.length+' steps'+(MODE==='par'?' ('+seq.length+' one by one)':''):'Step '+(cur+1)+' of '+rows.length)+'</span>';
  if(hi<0){f.innerHTML='<li class="rq-empty">Nothing has run yet. Press <b>Play</b> or <b>Step</b>, or click an arrow in the diagram. Each event appears here in order.</li>';return;}
  var h=seq.map(function(s,i){return RI[i]<=hi?card(s,i):'';}).join('');
  if(hi===rows.length-1)h+='<li class="rq-end '+sc.k+'" role="status"><b>'+(sc.k==='ok'?'✓ Outcome':sc.k==='gap'?'⚠ Outcome':'✕ Outcome')+'</b> '+esc(sc.out)+'</li>';
  f.innerHTML=h;
  var c=f.querySelector('.rq-ev.on'),box=$('#rq-det');
  if(c&&box.scrollHeight>box.clientHeight){var top=c.offsetTop-box.offsetTop-48;box.scrollTop=cur===rows.length-1?box.scrollHeight:Math.max(0,top);}
}
$('#rq-feed').addEventListener('click',function(e){var b=e.target.closest('[data-dt]');
  if(b){DT=b.dataset.dt;detail();$('#rq-dt-'+DT).focus();return;}
  var h=e.target.closest('.rq-evh');if(h){var i=+h.parentNode.dataset.i;stop();go(RI[i]);var n=root.querySelector('.rq-ev[data-i="'+i+'"] .rq-evh');if(n)n.focus();}});
$('#rq-feed').addEventListener('toggle',function(e){if(e.target.classList&&e.target.classList.contains('rq-tech'))TECH=e.target.open;},true);
$('#rq-feed').addEventListener('keydown',function(e){var b=e.target.closest('[data-dt]');if(!b||!/^Arrow(Left|Right)$|^Home$|^End$/.test(e.key))return;
  var bs=[].slice.call(root.querySelectorAll('[data-dt]')),i=bs.indexOf(b);
  i=e.key==='Home'?0:e.key==='End'?bs.length-1:(i+(e.key==='ArrowRight'?1:-1)+bs.length)%bs.length;
  DT=bs[i].dataset.dt;detail();$('#rq-dt-'+DT).focus();e.preventDefault();e.stopPropagation();});
function controls(){var acted={},denied={},flag={},now={};
  seq.forEach(function(s,i){var r=RI[i];s.ctl.forEach(function(c){if(r<=cur){if(s.status==='deny')denied[c]=1;else if(s.status==='gap')flag[c]=1;else acted[c]=1;}if(r===cur)now[c]=1;});});
  var inSc={};seq.forEach(function(s){s.ctl.forEach(function(c){inSc[c]=1;});});
  $$('rq-ctls').innerHTML=D.controls.map(function(c){var id=c[0],st='not reached',k='';
    if(denied[id]){st='denied here';k='denied';}else if(flag[id]){st='did not act';k='flag';}else if(acted[id]){st='passed';k='acted';}
    if(id==='audit'){st='archived';k='acted';}
    if(id==='override'&&sc.id!=='pause')st='not on this path';
    if(!inSc[id]&&id!=='audit'&&id!=='override')st='not on this path';
    return '<li class="'+k+(now[id]?' now':'')+(id==='bundle'?' tgo':'')+'"><span class="rq-st">'+esc(st)+'</span><b>'+esc(c[1])+'</b><small>'+esc(c[4])+'<br>'+rule(id)+'</small></li>';}).join('');
}
function go(i){cur=Math.max(-1,Math.min(rows.length-1,i));if(cur>hi)hi=cur;if(cur<0)hi=-1;paint();}
function stop(){playing=false;clearTimeout(timer);$('#rq-playb').textContent='▶ Play';$('#rq-playb').setAttribute('aria-label','Play');}
function tick(){if(!playing)return; if(cur>=rows.length-1){stop();return;} go(cur+1); timer=setTimeout(tick,(RM?1600:1700)/spd());}
function play(){if(cur>=rows.length-1){cur=-1;hi=-1;}playing=true;$('#rq-playb').textContent='❚❚ Pause';$('#rq-playb').setAttribute('aria-label','Pause');tick();}
function pick(id,auto){stop();sc=D.scen.filter(function(s){return s.id===id;})[0];seq=build(sc);
  var L=layout(MODE==='par');rows=L[0];RI=L[1];cur=-1;hi=-1;
  $('#rq-sel').value=id;

  draw();paint();if(auto)play();}
$('#rq-reset').addEventListener('click',function(){stop();go(-1);});
$('#rq-sel').innerHTML=D.scen.map(function(s){return '<option value="'+s.id+'">'+esc(s.name)+'</option>';}).join('');
// No autoplay on change: keyboard arrows on a closed select fire change.
$('#rq-sel').addEventListener('change',function(){pick(this.value,false);});
root.querySelectorAll('[data-mode]').forEach(function(b){b.addEventListener('click',function(){MODE=b.dataset.mode;
  root.querySelectorAll('[data-mode]').forEach(function(x){x.setAttribute('aria-pressed',String(x===b));});pick(sc.id,false);});});
$('#rq-playb').addEventListener('click',function(){playing?stop():play();});
$('#rq-step').addEventListener('click',function(){stop();go(cur+1);});
$('#rq-back').addEventListener('click',function(){stop();go(cur-1);});
root.addEventListener('keydown',function(e){if(!root.contains(e.target)||/INPUT|SELECT/.test(e.target.tagName))return;
  if(e.key==='ArrowRight'&&e.target.closest('.rq-play,.rq-stage')){stop();go(cur+1);e.preventDefault();}
  if(e.key==='ArrowLeft'&&e.target.closest('.rq-play,.rq-stage')){stop();go(cur-1);e.preventDefault();}});
root.querySelector('.rq-stage').setAttribute('tabindex','0');
root.querySelector('.rq-stage').setAttribute('aria-label','Sequence diagram. Left and right arrow keys step through it.');
// The header profile switch (shell) sets AIGP.profile; this view only listens.
document.addEventListener('aigp:profile',function(){detail();controls();});
// Demo vs production table: only rows that really differ, plus one 'same in both' row.
var rows=['policy','guard','rqlog','rslog','rclog','routing','binding'].map(function(k){var r=D.profile[k];return '<tr><td>'+esc(r.what)+'</td><td class="c-demo">'+esc(r.demo)+'</td><td class="c-prod">'+esc(r.prod)+'</td><td>'+esc(r.note)+'</td></tr>';});
rows.push('<tr><td>Decision records (interceptor and policy)</td><td class="c-demo">CloudWatch logs, 7 days</td><td class="c-prod">CloudWatch logs, 30 days, plus the S3 audit archive</td><td>Decision records are exported to S3 with Object Lock for audit retention.</td></tr>');
rows.push('<tr><td>Gateway, interceptors, the policy engine, FinOps reservation at five budget levels, reconciler, machine token (5 min), observation retention (1-90 days, one platform value)</td><td colspan="2">Same in both: always on</td><td>The Console shows which profile is active.</td></tr>');
$$('rq-pvt').innerHTML='<table><thead><tr><th>On this path</th><th class="c-demo">Demo</th><th class="c-prod">Production</th><th>Why</th></tr></thead><tbody>'+rows.join('')+'</tbody></table>';
// Text version of every scenario (print and screen readers).
$$('rq-allb').innerHTML='<p class="rq-sm">“Parallel” marks calls that run at the same time in the target design.</p>'+D.scen.map(function(s){return '<h4>'+esc(s.name)+': '+esc(s.out)+'</h4><p class="rq-sm">'+esc(s.layer)+'</p><ol>'+build(s).map(function(t){
  return '<li>'+(t.par?'(Parallel) ':'')+'<b>'+esc(t.title)+'.</b> '+esc(t.plain)+(t.status==='deny'||!/^None/.test(t.fail)?' <i>If it fails: '+esc(t.fail)+'</i>':'')+'</li>';}).join('')+'</ol>';}).join('');
window.addEventListener('beforeprint',function(){root.querySelectorAll('details').forEach(function(d){d.open=true;});});
pick('happy',false);
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
"""

HTML = HTML.replace("__IDD__", IDD + DR18)


def main():
    data = json.dumps(DATA, ensure_ascii=False).replace("</", "<\\/")
    OUT.write_text(f"<style>{CSS}</style>\n{HTML}\n<script>{JS.replace('__DATA__', data)}</script>\n")
    print("wrote", OUT, OUT.stat().st_size, "bytes")

if __name__ == "__main__":
    main()
