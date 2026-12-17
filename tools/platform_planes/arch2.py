"""Architecture tab in the AWS reference-architecture style, with lanes, steps and service pop-ups.

Usage: python3 arch2.py OUT.html
Facts come from the code inventory source/architecture-inventory.md (templates, core/capabilities.py, Console routes).
Solid group or node: an AIGP template creates it. Dashed: optional, adopter-provisioned or roadmap.
"""
import html
import json
import os
import re
import sys
import textwrap
from pathlib import Path

ICONS = Path(os.environ.get("AWS_ICONS_DIR", Path.home() / "Documents/ChatGPT/Generic/gf_workshop_v2/v4/assets/aws-icons/package"))
if not ICONS.is_dir():
    sys.exit(f"AWS Architecture Icons not found at {ICONS}; set AWS_ICONS_DIR to the unzipped icon package")
SVC = ICONS / "Architecture-Service-Icons_07312026"
GRP = ICONS / "Architecture-Group-Icons_07312026"
RES = ICONS / "Resource-Icons_07312026/Res_General-Icons/Res_48_Light"
ICON_FILES = {
    "cloudfront": SVC / "Arch_Networking-Content-Delivery/48/Arch_Amazon-CloudFront_48.svg",
    "waf": SVC / "Arch_Security-Identity/48/Arch_AWS-WAF_48.svg",
    "s3": SVC / "Arch_Storage/48/Arch_Amazon-Simple-Storage-Service_48.svg",
    "apigw": SVC / "Arch_Networking-Content-Delivery/48/Arch_Amazon-API-Gateway_48.svg",
    "lambda": SVC / "Arch_Compute/48/Arch_AWS-Lambda_48.svg",
    "eventbridge": SVC / "Arch_Application-Integration/48/Arch_Amazon-EventBridge_48.svg",
    "sqs": SVC / "Arch_Application-Integration/48/Arch_Amazon-Simple-Queue-Service_48.svg",
    "dynamodb": SVC / "Arch_Databases/48/Arch_Amazon-DynamoDB_48.svg",
    "kms": SVC / "Arch_Security-Identity/48/Arch_AWS-Key-Management-Service_48.svg",
    "secrets": SVC / "Arch_Security-Identity/48/Arch_AWS-Secrets-Manager_48.svg",
    "cognito": SVC / "Arch_Security-Identity/48/Arch_Amazon-Cognito_48.svg",
    "cloudwatch": SVC / "Arch_Management-Tools/48/Arch_Amazon-CloudWatch_48.svg",
    "cloudformation": SVC / "Arch_Management-Tools/48/Arch_AWS-CloudFormation_48.svg",
    "agentcore": SVC / "Arch_Artificial-Intelligence/48/Arch_Amazon-Bedrock-AgentCore_48.svg",
    "bedrock": SVC / "Arch_Artificial-Intelligence/48/Arch_Amazon-Bedrock_48.svg",
    "iam": SVC / "Arch_Security-Identity/48/Arch_AWS-Identity-and-Access-Management_48.svg",
    "codeartifact": SVC / "Arch_Developer-Tools/48/Arch_AWS-CodeArtifact_48.svg",
    "cloudtrail": SVC / "Arch_Management-Tools/48/Arch_AWS-CloudTrail_48.svg",
    "ecs": SVC / "Arch_Containers/48/Arch_Amazon-Elastic-Container-Service_48.svg",
    "rds": SVC / "Arch_Databases/48/Arch_Amazon-RDS_48.svg",
    "elb": SVC / "Arch_Networking-Content-Delivery/48/Arch_Elastic-Load-Balancing_48.svg",
    "app": RES / "Res_Generic-Application_48_Light.svg",
    "idc": SVC / "Arch_Security-Identity/48/Arch_AWS-IAM-Identity-Center_48.svg",
    "avp": SVC / "Arch_Security-Identity/48/Arch_Amazon-Verified-Permissions_48.svg",
    "appconfig": SVC / "Arch_Management-Tools/48/Arch_AWS-AppConfig_48.svg",
    "budgets": SVC / "Arch_Cloud-Financial-Management/48/Arch_AWS-Budgets_48.svg",
    "codepipeline": SVC / "Arch_Developer-Tools/48/Arch_AWS-CodePipeline_48.svg",
    "stepfn": SVC / "Arch_Application-Integration/48/Arch_AWS-Step-Functions_48.svg",
    "netfw": SVC / "Arch_Security-Identity/48/Arch_AWS-Network-Firewall_48.svg",
    "devops": SVC / "Arch_Management-Tools/48/Arch_AWS-DevOps-Agent_48.svg",
    "secagent": SVC / "Arch_Security-Identity/48/Arch_AWS-Security-Agent_48.svg",
    "users": RES / "Res_Users_48_Light.svg",
    "client": RES / "Res_Client_48_Light.svg",
    "dev": RES / "Res_Toolkit_48_Light.svg",
    "awscloud": GRP / "AWS-Cloud-logo_32.svg",
    "account": GRP / "AWS-Account_32.svg",
    "region": GRP / "Region_32.svg",
    "vpc": GRP / "Virtual-private-cloud-VPC_32.svg",
}


def symbol(name, path):
    if not path.exists():
        path = RES / "Res_Gear_48_Light.svg"
    s = path.read_text(encoding="utf-8")
    vb = re.search(r'viewBox="([^"]+)"', s).group(1)
    inner = s[s.index(">", s.index("<svg")) + 1 : s.rindex("</svg>")]
    inner = re.sub(r"<title>.*?</title>", "", inner, flags=re.S)
    inner = re.sub(r'\sid="([^"]+)"', lambda m: f' id="{name}-{re.sub(r"[^A-Za-z0-9_-]", "_", m.group(1))}"', inner)
    inner = re.sub(r"url\(#([^)]+)\)", lambda m: f'url(#{name}-{re.sub(r"[^A-Za-z0-9_-]", "_", m.group(1))})', inner)
    inner = re.sub(r'xlink:href="#([^"]+)"', lambda m: f'xlink:href="#{name}-{re.sub(r"[^A-Za-z0-9_-]", "_", m.group(1))}"', inner)
    return f'<symbol id="ax-i-{name}" viewBox="{vb}">{inner}</symbol>'


E = html.escape
TGT = "– (AWS service)"

# ---------------------------------------------------------------- nodes
# id: (icon, x, y, label, sub, dashed, details)
N = {}


def node(nid, icon, x, y, label, sub, details, dashed=False, aws=True):
    # aws=False: SDK-only item shown in the By plane view, not drawn on the AWS diagram.
    N[nid] = dict(icon=icon, x=x, y=y, label=label, sub=sub, dashed=dashed, aws=aws, **details)


def d(what, tpl, res, dp="Same in demo and production.", note="", ev=""):
    return dict(what=what, tpl=tpl, res=res, dp=dp, note=note, ev=ev)


node("users", "users", 85, 210, "Console people", "5 personas",
     d("People who use the Console in a browser, each in one persona group: Owner (platform), Control, Build, Execute or Super user.",
       "–", "Persona groups in the existing AIGP Cognito pool",
       ev="console.yaml (groups), shared-identity.yaml, EnterpriseShell.tsx"))
node("agents", "client", 85, 570, "Use-case agents", "adopter code, outside AIGP",
     d("The agents and clients of a use case. They call the shared Gateway with a Cognito machine token.",
       "– (adopter)", "Per-use-case machine client from the binding stack", ev="application-service-binding.yaml"), dashed=True)
node("dev", "dev", 85, 1005, "Maintainer", "runs the local gate",
     d("Runs the one local gate on a clean commit, then packaging and publication. There is no GitHub Actions workflow.",
       "– (laptop)", "tools/local_ci.py, agentic_harness_testing.packaging, manage_harness_packages",
       dp="The same full gate in demo and production, including release receipts, SDK build, detached signature verifier and browser checks (v23).",
       ev="tools/local_ci.py, production/hardening.toml"))
node("cf", "cloudfront", 255, 210, "CloudFront", "Console edge",
     d("Serves the Console web app and forwards v1/* to the API. A CloudFront Function rewrites SPA routes.",
       "console.yaml", "ConsoleDistribution, ConsoleOriginAccessControl, ConsoleRouteFunction, ConsoleSecurityHeaders",
       note="HTTP/2 and 3, PriceClass_100. Global service, outside the Region.", ev="console.yaml L864"))
node("waf", "waf", 255, 360, "AWS WAF", "optional",
     d("Optional web ACL on the distribution, passed in as WebACLId.", "console.yaml (HasWebAcl)", "WebACLId parameter, no ACL created",
       ev="console.yaml Conditions"), dashed=True)
node("s3web", "s3", 420, 360, "S3 web bucket", "static SPA",
     d("Holds the built React 19 + Cloudscape web app. Private; only CloudFront reads it through origin access control.",
       "console.yaml", "ConsoleWebBucket, ConsoleWebBucketPolicy",
       dp="Bucket versioning: Suspended in demo, Enabled in production. Deletion policy: Delete in demo, Retain in production.",
       ev="console.yaml, production/hardening.toml"))
node("apigw", "apigw", 560, 210, "HTTP API", "JWT authorizer",
     d("API Gateway HTTP API. The JWT authorizer checks issuer, audience and a required OAuth scope on v1/* before the Lambda runs.",
       "console.yaml", "ConsoleHttpApi", ev="console.yaml L648-669, L770-786"))
node("api", "lambda", 700, 210, "Console API", "FastAPI · AIGP agents (demo)",
     d("The Console API. Routes: /v1/control, /v1/build, /v1/execute, /v1/onboarding (57 operations), /v1/marketplace, /v1/operations, /v1/releases. "
       "Maps role to actions and group to scopes; can also call Amazon Verified Permissions.",
       "console.yaml", "ConsoleApiFunction, ConsoleApiRole (python3.12, arm64, 1024 MB, 29 s, reserved concurrency 50)",
       dp="Demo and production both use the KMS approval issuer: demo approvals are KMS-signed on the same path as prod (v15). Production has no onboarding factory. AIGP agents (v28): in the demo the five AIGP agents (Policy Drafting, Contradiction Check, Evidence Review, Deployment Planning, Observability Triage) run inside this Lambda with the Strands Agents SDK; they call their tools directly (an owner-approved exception), get the user's persona and spoke scope in the prompt and run under a read-only, least-privilege IAM role. In production they run on AgentCore Runtime with every model and tool call through the Gateway. Either way they never act: they review, suggest and draft.",
       note="Not in a VPC. The Assistant agents (one per persona, HasAssistantModel) call their model through the shared Gateway, never Bedrock InvokeModel directly (v23). In the demo the five AIGP agents also run here (Strands, read-only role, v28).",
       ev="console.yaml L678-786, production/hardening.toml"))
node("eb", "eventbridge", 840, 210, "EventBridge", "work requests",
     d("Console bus. A rule sends ci, promotion, review, execution and onboarding .requested events to the work queue.",
       "console.yaml", "ConsoleEventBus, ConsoleWorkRequestRule", ev="console.yaml L437-456"))
node("sqs", "sqs", 980, 210, "SQS", "work queue + DLQ",
     d("KMS-encrypted work queue (visibility 5400 s) with a dead-letter queue after 5 receives.",
       "console.yaml", "ConsoleWorkRequestQueue, ConsoleDeadLetterQueue, ConsoleWorkRequestQueuePolicy", ev="console.yaml"))
node("worker", "lambda", 1120, 210, "Worker", "one job at a time",
     d("Runs CloudFormation change sets, signs candidates and verifies approvals with KMS.",
       "console.yaml", "ConsoleWorkerFunction, ConsoleWorkerRole, ConsoleReferenceRole (900 s, reserved concurrency 1)",
       ev="console.yaml L1140-1218, providers/aws/reference.py"))
node("ddb", "dynamodb", 560, 372, "Console state", "DynamoDB",
     d("Shared Console state for every plane: control profiles and drafts, systems, nominations, job projections, resilience overrides and onboarding records. The API and the worker both write it.",
       "console.yaml", "ConsoleStateTable (pk/sk, on-demand, KMS)",
       dp="PITR off in demo, on in production. Deletion policy Delete in demo, Retain in production.", ev="console.yaml"))
node("s3man", "s3", 690, 372, "Manifest bucket", "shared Console store",
     d("Shared Console store: signed candidates (Build), onboarding artifacts, authorization and approved-platform config, large hosting templates. Versioning is always on because references pin a VersionId.",
       "console.yaml", "ConsoleManifestBucket (SSE-KMS)", dp="Versioning stays Enabled in both profiles.", note="Console deploy bundles use a separate <stack>-artifacts bucket.", ev="console.yaml L389, L1094-1104; reference.py L303-309; host.py L715-725, L888-898"))
node("kms", "kms", 820, 372, "KMS keys", "Control setup · Build keys",
     d("Control defines KMS as an approved service, creates the KMS setup (the platform signing key alias/control-signing) and the key policy baseline, and sets where encryption is required. Build (Package and keys) creates and rotates the use-case keys. Execution enforces encryption: the deployment gate refuses unencrypted or wrongly keyed resources, and runtime uses only approved keys. The Console stack holds the data key, the candidate signing key (the worker signs at CI) and the approval signing key (the API signs, the worker verifies).",
       "console.yaml", "ConsoleKey, ConsoleCandidateKey, ConsoleApprovalKey, ConsoleApprovalIssuerPolicy",
       dp="Demo: one customer-managed key per use case for data, memory and logs, with key rotation off. Production: the same one key per use case with rotation on (v32). Encryption, the gate's key check and KMS-signed approvals stay in both; keys are kept (Retain) in both (v24).",
       ev="console.yaml L949-991, L1107-1113, production/hardening.toml"))
node("secrets", "secrets", 950, 372, "Secrets Manager", "onboarding cursor",
     d("Holds the onboarding cursor secret (Build onboarding pagination); the API and the worker read it.", "console.yaml", "ConsoleOnboardingCursorSecret", dp="Kept in both profiles.", ev="console.yaml L287, L548, L1072"))
node("cfn", "cloudformation", 1120, 372, "CloudFormation", "change sets",
     d("The worker describes, creates, executes and deletes change sets. Separately, host.py refuses to lower Retain, PITR or deletion protection when it redeploys the Console stack.",
       "– (service)", "Change sets from the worker on the reference workload stack (platform account)",
       ev="console.yaml L1118-1121, host.py L127-139"))
node("cognito", "cognito", 1357, 210, "Amazon Cognito", "existing AIGP pool",
     d("Sign-in with OIDC authorization code + PKCE against the existing AIGP pool us-west-2_EXAMPLE11 (no new pool). Deletion protection is on. The pool is unmanaged since 30 Oct: through the demo a snapshot and a drift check run before every live batch, and np changes to the pool are Add-only (one np app client, spoke-* groups, the aigp-np resource server) through a service role; P0 imports the pool into a Retain stack (X-11).",
       "console.yaml (HasBuiltInCognito), shared-identity.yaml", "ConsoleUserPool, ConsoleClaimsFunction · BrowserClient, ResourceServer, 6 groups",
       dp="The same existing AIGP pool in demo and production; only the groups differ. Access control (persona and spoke scopes) is the same (v21).",
       note="The browser client issues 20-minute tokens.", ev="console.yaml L1297-1408, shared-identity.yaml"))
node("cw", "cloudwatch", 1357, 375, "CloudWatch", "logs + alarms",
     d("Log groups for the API, access logs, worker and claims Lambda, plus the interceptor and reconciler logs; alarms on API errors, worker errors, backlog and dead letters. Every component writes here.",
       "console.yaml, shared-interceptors.yaml", "ConsoleApiLogGroup, ConsoleWorkerLogGroup, interceptor log groups, 4 alarms",
       dp="Log retention: 7 days in demo, 30 in production.", ev="console.yaml, production/hardening.toml"))
node("gw", "agentcore", 420, 570, "AgentCore Gateway", "models · tools · A2A",
     d("The one front door for agents: every model call, tool call (MCP, retrieval, API) and A2A (agent-to-agent) call goes through this shared Gateway, in demo and production (v23, v24). CUSTOM_JWT authorizer: allowed client IDs, scope aigp-gateway/invoke and token_use=access. Off by default and rolled out in stages: disabled, bootstrap, final. Interceptors attach only in the final stage. In np this is the AIGP demo Gateway aigp-np-gw: one Gateway for all three stages (dev, test, prod), with one target and one Gateway client per stage, and the stage in the override key, the budget scope, the correlation row and the Cedar resource, so pausing dev leaves prod answering. A signed-in user outside the agent's spoke gets 403 from a Gateway customClaims rule.",
       "shared-services.yaml", "Gateway (Condition GatewayEnabled), GatewayResourceServer",
       dp="Always Retain; shared across demos.", ev="shared-services.yaml L13-20, L144-186"))
node("req", "lambda", 560, 570, "Request interceptor", "admit or deny",
     d("AIGP's RequestFunction. It re-verifies the machine token and scopes, allows only a closed MCP envelope, checks the tool is approved and its arguments match the schema, claims the request ID against replay, reserves budget and writes the correlation record. Then it calls the registered custom REQUEST Lambdas: hub first, then spoke, in list order. A replay returns 409 REQUEST_REPLAY, a budget refusal 403 BUDGET_EXCEEDED, any other failed check, or a custom Lambda that errors, times out or returns invalid output, 403 ADMISSION_DENIED (fail-closed). Denials go back through the Gateway to the caller.",
       "shared-interceptors.yaml", "RequestFunction + published version (30 s)",
       note="Code lives in the Console API package (providers/aws/shared_gateway.py).", ev="shared_gateway.py L412-470, L587-607; interceptor.py L279"))
node("pe", "agentcore", 700, 570, "Policy Engine", "Cedar · Dogwood",
     d("Control route policy: AgentCore Policy Engine (LOG_ONLY in demo, ENFORCE in production) with Cedar and Dogwood (temporal) policies and no implicit tool permits; forbid wins. The Controller shadow-tests each new policy as LOG_ONLY, then sets it ACTIVE (Enforce). The Gateway calls it on every request. The Executor loads the hub and spoke Cedar policies from Control's signed bundles.",
       "shared-services.yaml", "GatewayPolicyEngine (aigp_shared_routes)",
       dp="Demo: the engine runs LOG_ONLY (decisions logged, nothing refused). Production: ENFORCE. Each policy keeps its own ACTIVE or LOG_ONLY mode (v21).",
       note="AWS: the Gateway runs the request interceptor before the Cedar policy (AgentCore blog, “Secure AI agents with Policy and Lambda interceptors”).", ev="shared-services.yaml L131-143, L169-171"))
node("resp", "lambda", 840, 570, "Response interceptor", "settle, filter, answer",
     d("AIGP's ResponseFunction. Before the answer it settles the reservation in the ledger (else 503 SETTLEMENT_UNAVAILABLE: fail closed), filters tools/list to the approved tools, and calls the registered custom RESPONSE Lambdas the same way (hub, then spoke, fail-closed). Cost, request metric and trace are written after the answer: DynamoDB Streams on the usage outbox feeds the observations, with retries and a dead-letter alarm to Execute; a projection conflict raises an alarm instead of withholding the answer.",
       "shared-interceptors.yaml", "ResponseFunction + published version (60 s)", ev="shared_gateway.py L609-701"))
node("custom", "lambda", 700, 690, "Custom interceptors", "Lambda ARNs, chained",
     d("Custom REQUEST and RESPONSE Lambdas the Controller registers by ARN (stage, order), hub first, then spoke; a spoke adds after the hub and never removes or reorders. A Gateway takes one interceptor per point, so AIGP's RequestFunction and ResponseFunction invoke them and enforce order and fail-closed. They must be idempotent and stay under the 6 MB synchronous payload limit. Execution grants the AIGP interceptor role lambda:InvokeFunction on each ARN.",
       TGT, "Adopter Lambda functions, registered by ARN", dp="Built and enforced in demo and production alike: not a relaxation (v28).", note="Control defines, Execution wires, Build sees.", ev="source/JOURNEYS-MODEL.md (v8, v9 1, v28); shared-services.yaml L172-177"), dashed=True)
node("gwrole", "iam", 420, 690, "Gateway role", "invoke pinned versions only",
     d("Gateway execution role. In the final stage it can invoke only the two pinned interceptor versions; bootstrap explicitly denies effects.",
       "shared-gateway-execution-role.yaml", "GatewayExecutionRole", ev="shared-gateway-execution-role.yaml"))
node("route", "dynamodb", 560, 690, "Routing table", "replay claims",
     d("Shared table aigp-shared-gateway-request-routing: replay claim and route record per request ID. Deletion protection on.",
       "shared-services.yaml", "RequestRouting", dp="PITR follows the profile; always Retain.", ev="shared-services.yaml"))
node("recon", "lambda", 990, 690, "Reconciler", "every 5 minutes",
     d("Runs on an EventBridge rate(5 minutes) schedule. Finds expired, unsettled requests in the correlation table and settles their reservations in the ledger conservatively: charged in full, never released.",
       "shared-interceptors.yaml", "ReconcileFunction + published version (300 s), ReconciliationSchedule",
       ev="finops/integrations/gateway/interceptor.py L366-396, reservations/service.py L424-432, shared-interceptors.yaml L263-272"))
node("mclient", "cognito", 420, 850, "Machine client", "client_credentials",
     d("One Cognito machine client per use case, 5-minute access tokens, scope aigp-gateway/invoke.",
       "application-service-binding.yaml", "MachineClient", ev="application-service-binding.yaml"))
node("sign", "kms", 530, 850, "Signing key", "source admission",
     d("ECC_NIST_P256 sign/verify key for source admission signatures.", "application-service-binding.yaml", "SourceSigningKey",
       dp="Demo and production both KMS-sign, and the gate verifies. Production adds the full release chain: SBOM, SLSA provenance, Object Lock and release attestation (v24).", ev="application-service-binding.yaml"))
node("bsec", "secrets", 630, 850, "Secrets", "attribution, client",
     d("Attribution secret (correlation proof only, never authorization: Execution) and machine-client secret (Control identity).", "application-service-binding.yaml", "AttributionSecret, MachineClientSecret", ev="application-service-binding.yaml L69-85, L106"))
node("ledger", "dynamodb", 880, 850, "Budget ledger", "FinOps",
     d("aigp-<binding>-budget-ledger: reservations, settlements and the usage outbox. DynamoDB Streams on the usage outbox projects observations after the answer (async), with a dead-letter queue and an alarm to Execute.", "application-service-binding.yaml", "BudgetLedger (pk/sk, GSI runtime-timeout)",
       dp="Deletion policy, PITR and table deletion protection follow the profile.", ev="application-service-binding.yaml"))
node("corr", "dynamodb", 730, 850, "Correlation", "request ↔ response",
     d("aigp-<binding>-gateway-correlation: the request interceptor writes it, the response interceptor claims it to settle, the reconciler scans it for expired holds.",
       "application-service-binding.yaml", "GatewayCorrelation (GSI pending-expiry)", dp="Follows the profile.", ev="application-service-binding.yaml"))
node("obs", "dynamodb", 1080, 850, "Observations", "cost · metrics · traces",
     d("aigp-<binding>-observations: cost, metric and trace, projected after the answer from DynamoDB Streams on the usage outbox (dead-letter alarm to Execute); the Console dashboards (Control evidence) read it. TTL on.",
       "application-service-binding.yaml", "ObservationProjection", dp="Follows the profile.",
       ev="application-service-binding.yaml"))
node("targets", "agentcore", 1290, 570, "Gateway targets", "MCP · retrieval · A2A · models",
     d("Everything an agent calls sits behind the Gateway as a target: shared MCP servers (hub, attached once per hub in E1), spoke MCP servers (one LoB's own, attached per spoke in Execute spoke), retrieval tools (RAG), API and Lambda tools, other agents for A2A calls (on AgentCore Runtime) and model inference targets. Each target comes from the Control catalog by ARN or endpoint; inbound auth, outbound credentials, the policy-filtered tool list, tracing and budgets all come through the Gateway (v25).", "– (adopter)", "Target types in control_plane/gateway/targets",
       ev="sdk/runtime/.../control_plane/gateway/targets"), dashed=True)
node("runtime", "agentcore", 1430, 570, "AgentCore Runtime", "agents · AIGP agents (prod)",
     d("Hosts use-case agents. The SDK has the adapter; adopters provision it. In production it also hosts the five AIGP agents, with every model and tool call through the Gateway (v28). The runtime role has no bedrock:InvokeModel, so a direct model call gets AccessDenied.", "– (adopter)", "execution/runtime/agentcore",
       dp="Demo: use-case agents only; the AIGP agents run inside the Console API. Production: also the five AIGP agents (v28).",
       ev="sdk/runtime/.../execution/runtime/agentcore"), dashed=True)
node("bedrock", "bedrock", 1290, 690, "Amazon Bedrock", "models, Guardrails",
     d("Models only through the Control catalog, by ARN, in demo and production (v21), called only through the shared Gateway's inference targets, never directly (v23): the runtime role has no bedrock:InvokeModel. The fallback is a Control catalog route: Haiku 5.5 primary, Opus 5.5 fallback, one switch on throttling or a 5xx, never after a Guardrail block; Bedrock Guardrails through governance/guardrails (defined in Control, applied in Execution).",
       "– (adopter)", "execution/inference/providers/bedrock_runtime, governance/guardrails/managed/bedrock.py", ev="sdk/runtime"), dashed=True)
node("memory", "agentcore", 1430, 690, "Memory, Identity", "AgentCore",
     d("AgentCore Memory and Identity (workload identities, credential providers), created by SDK code or adopter stacks. Tools that act for a user get on-behalf-of credentials from the AgentCore Identity Token Vault, in demo and prod (EXE-3).",
       "– (adopter)", "execution/memory/providers/agentcore, shared/identity/integrations/agentcore", note="Memory is Execution; AgentCore Identity is Control identity.", ev="resources.py L543, token_vault.py L131, L364"), dashed=True)
node("kb", "bedrock", 1290, 850, "Retrieval tool", "RAG, a Gateway target",
     d("RAG is a tool, not a separate layer: an agent retrieves by calling a retrieval tool through the Gateway, like any other tool call. Build packages the retrieval tool and its index config (for example a Bedrock Knowledge Base with an S3 source and KMS keys), Control approves the tool and its data classification, and Execution attaches it as a Gateway target (v25).", "infra/cloudformation/rag/managed-knowledge-base.yaml (the index behind the tool)",
       "Retrieval tool target; index: KnowledgeBase, DataSource, SourceBucket, 2 KMS keys", note="Tool-level considerations only: no KB or RAG layer in the planes.", ev="source/JOURNEYS-MODEL.md (v25), managed-knowledge-base.yaml"), dashed=True)
node("mcp", "agentcore", 1430, 850, "Spoke MCP servers", "shared ones: hub, E1",
     d("MCP servers come at two levels, both Gateway targets. Shared (hub): available to every spoke the catalog allows, built by a platform or shared-services team, attached once per hub (E1). Spoke: one LoB's own servers, built by that spoke's Builders, attached per spoke (Execute spoke). Build packages the server (hosted on AgentCore Runtime, or an existing endpoint registered), signs it and proves it (gates, evals in production, security and IAM analysis). Control approves it into the hub or spoke catalog by ARN or endpoint (spoke additions never contradict the hub), sets per-tool Cedar or Dogwood policies, the Registry lifecycle and which spokes or use cases may use it.",
       TGT, "AgentCore Runtime (MCP hosting) or a registered endpoint; Gateway MCP targets; Agent Registry records",
       dp="Same in demo and production; evals run only in production (v24).", ev="source/JOURNEYS-MODEL.md (v25)"), dashed=True)
node("registry", "agentcore", 804, 1150, "AWS Agent Registry", "catalog, lifecycle",
     d("Control registry, at hub and spoke level: signed records for agents, tools, MCP servers and skills, entered by ARN and validated (format, Region allowed, resource exists) before Enforce. Each entry shows its lifecycle stage: draft, candidate, approved, deployed, deprecated, retired. Releases are registered with native AWS Agent Registry approval in demo and prod (CTL-4), after the evidence is approved. Build reads the approved catalog; the SDK has an AWS registry provider.",
       "– (SDK)", "control_plane/registry/providers/aws (control.py, discovery.py)", ev="sdk/runtime/.../control_plane/registry/providers/aws"), dashed=True)
node("guardrails", "bedrock", 0, 0, "Bedrock Guardrails", "Control defines, Execution enforces",
     d("Control defines Amazon Bedrock Guardrails at the hub (content filters, denied topics, sensitive information/PII, prompt attack, contextual grounding); spokes only add. Execution enforces the pinned guardrail version on every model route, and Dogwood policies can read the Guardrails score. Build inherits them, view only.",
       "– (SDK)", "governance/guardrails/managed/bedrock.py", dp="Demo: off by default; Control can turn them on per hub or spoke. Production: on by default (v21).",
       ev="sdk/runtime/.../governance/guardrails/managed/bedrock.py"), dashed=True, aws=False)
node("evals", "agentcore", 932, 1150, "AgentCore Evaluations", "quality bars",
     d("Control owns the quality bars: evaluators, datasets and thresholds. Build runs them in CI before hand-over; online evaluations watch production. The SDK has an AgentCore evaluation adapter.",
       "– (SDK)", "governance/evaluation/optimization/agentcore.py", dp="Demo: off by default. Production: on by default (an approved relaxation, v24).", ev="sdk/runtime/.../governance/evaluation/optimization/agentcore.py"), dashed=True)
node("idc", "idc", 420, 1150, "Other IdPs", "to be implemented",
     d("Cognito is the only identity provider. IAM Identity Center and every other IdP show as \"to be implemented\" on the Admin's Identity providers screen.",
       TGT, "Listed on the Identity providers screen only", note="Cognito only.", ev="source/JOURNEYS-MODEL.md (v5 Admin)"), dashed=True)
node("avp", "avp", 548, 1150, "Verified Permissions", "scopes",
     d("Which spokes, use cases and environments each group sees (Admin journey 5). Each scope has a Controller line: the hub or a named spoke. The Console API calls the policy store set in AvpPolicyStoreId.",
       "console.yaml (HasAvpPolicyStore, optional)", "AvpPolicyStoreId parameter (existing policy store)", ev="console.yaml L51-55, L1088-1092; auth.py L156-163"), dashed=True)
node("appconfig", "appconfig", 676, 1150, "AWS AppConfig", "signed control bundle",
     d("Home of the signed control bundle (with KMS and versioned S3) and of Console settings. It also carries the kill switches, the routing overrides and the bundle head pointer (a cache of the DynamoDB head), each with a JSON_SCHEMA validator and the zero-bake strategy; the interceptor refuses every call if its poll is more than 60 s stale. Build reads the approved catalog from it; the deployment gate checks every plan against it.",
       TGT, "Application, environment, configuration profile", note="Execution is bound by the bundle.", ev="source/JOURNEYS-MODEL.md (binding rules 1-3)"))
node("pipeline", "codepipeline", 1060, 1150, "CodePipeline", "submit, approve, promote",
     d("Release path: the Builder submits with conformance evidence, the Platform Controller approves (manual approval), the Executor deploys and promotes.",
       TGT, "Pipeline with a manual approval stage", note="Control qualifies every release.", ev="source/JOURNEYS-MODEL.md (Builder 5-7, Platform Controller 11-12, Executor 5-6)"))
node("budgets", "budgets", 1188, 1150, "AWS Budgets", "budgets, actions",
     d("Control sets budgets and quotas at five levels, account → LoB (spoke) → use case → agent → single session, each with a limit and the action on breach (warn, throttle, refuse). Execution enforces them with Gateway admission and Budgets actions; Build sees them. The interceptors hold every level in the ledger in one transaction: agent limits are keyed on workload identity, and session limits use the AIGP budget hold plus a Dogwood sum session policy.",
       TGT, "Budgets, budget actions", dp="The same five levels in demo and production; only the amounts differ (v21, v22).", ev="source/JOURNEYS-MODEL.md (Platform Controller 8, Executor 7, 9)"))
node("stepfn", "stepfn", 1316, 1150, "Step Functions", "hook-up per stage",
     d("One hook-up flow per stage (dev, test, prod): read-only preflight on live facts (ARNs, grants, keys), apply the change set from Build's signed hook-up kit, read back, then a test call, with the same kit digest at every stage. Test → prod waits for an Executor's approval (not the preparer). Also runs the Executor's lifecycle: roll back, pause or drain, retire, tear down.",
       TGT, "State machines", ev="source/JOURNEYS-MODEL.md (Executor 8)"))
node("netfw", "netfw", 1444, 1150, "Isolated network", "per use case",
     d("Dedicated network per use case: VPC, PrivateLink and Network Firewall, deployed by the Executor (Agent Island VPC).",
       TGT, "VPC, interface endpoints, Network Firewall", note="One Agent Island VPC per use case, in the platform account.", ev="source/JOURNEYS-MODEL.md (Executor 3)"))
node("omni", "cloudwatch", 420, 1278, "CloudWatch Omni", "roadmap",
     d("Roadmap (v28): not in demo or prod yet. Today the Console's Platform view gives the filters and clicks through to CloudWatch (Logs Insights, metrics), X-Ray (traces) and AgentCore Observability. Later: one platform-wide CloudWatch Omni view of all use cases, with LoB and use-case filters. The Executor wires each use case's telemetry into it (E4); Execute reads it and clicks through from AIGP's summary. Its AI investigation is powered by AWS DevOps Agent.",
       TGT, "Omni spaces, CloudWatch centralization rules, cross-account observability", note="On the roadmap (v28).", ev="source/JOURNEYS-MODEL.md (Executor E4, Execute, v28)"), dashed=True)
node("devops", "devops", 548, 1278, "AWS DevOps Agent", "investigation",
     d("An AWS agent AIGP connects to, not an AIGP agent. It is the investigation engine behind CloudWatch Omni. The Observability Triage agent asks it for a root-cause summary, then drafts a finding for the Platform Controller or the Executor; it changes nothing.",
       TGT, "AWS DevOps Agent investigations", note="The Observability Triage agent uses it.", ev="source/JOURNEYS-MODEL.md (Execute 5, AWS agents)"))
node("secagent", "secagent", 676, 1278, "AWS Security Agent", "preview, us-east-1",
     d("An AWS agent AIGP connects to, not an AIGP agent: security review and pen testing. The Platform Controller sets the security standards (C1); the Build Review agent hooks it in for design and code review, and the Evidence Review agent reads its findings (C3).",
       TGT, "AWS Security Agent design and code reviews, findings", note="Preview, us-east-1. The Build Review agent hooks it in.", ev="source/JOURNEYS-MODEL.md (Builder 4-5, Platform Controller C1 and C3)"))
node("accanalyzer", "iam", 804, 1278, "IAM Access Analyzer", "IAM analysis",
     d("The IAM analysis (v13) in Build and Execution: policy validation (ValidatePolicy), custom policy checks (CheckNoNewAccess, CheckAccessNotGranted against the hub's denied actions), and external and unused access findings. Build runs it to prove compliance before submit; Execution runs it as a preflight item on every plan, shared and per stage. The results go into the conformance evidence that Control reviews in C3. The IAM Review agent explains the findings and drafts least-privilege fixes; it never approves, and the deterministic checks are the gate.",
       TGT, "Access Analyzer analyzers (external, unused access), policy validation and custom policy checks",
       dp="Demo: validation errors, the permissions boundary and hub-denied actions (CheckAccessNotGranted) block; the advisory findings (unused, external, new access) are report-only and the IAM Review agent explains them. Production: everything blocks (validation, the custom checks, unused and external access) (v21).", ev="source/JOURNEYS-MODEL.md (v13, v21)"))
node("relkms", "kms", 420, 1005, "Release key", "signs candidates",
     d("KMS asymmetric key that signs the release candidate.", "infra/cloudformation/delivery/codeartifact.yaml", "ReleaseSigningKey (+ package and audit keys)",
       ev="codeartifact.yaml, cd/integrations/aws/kms_signing.py"))
node("ca", "codeartifact", 570, 1005, "CodeArtifact", "staging → release",
     d("Package domain with public, staging and release repositories; publish to staging, promote, verify. Consumers install AIGP from here.",
       "infra/cloudformation/delivery/codeartifact.yaml", "PackageDomain, StagingRepository, ReleaseRepository, Publisher/Promoter/Reader roles",
       ev="codeartifact.yaml, blueprints/release"))
node("trail", "cloudtrail", 720, 1005, "CloudTrail", "package audit",
     d("Audit trail for package actions, archived to S3 with an EventBridge rule.", "infra/cloudformation/delivery/codeartifact.yaml",
       "PackageAuditTrail, PackageAuditArchive, PackageAuditRule", ev="codeartifact.yaml"))
node("temporal", "stepfn", 1110, 1005, "Step Functions", "durable workflows",
     d("Durable workflow engine: AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap). Long-running use-case runs execute on it; the Executor's Durable workflows section shows running, waiting-for-a-human, failed and retried runs. Retry is RedriveExecution, Cancel is StopExecution, Drain is a start-path flag while running executions finish (EXE-9).",
       "– (managed service)", "Step Functions Standard state machines per environment", dp="Same in demo and production. Temporal Cloud or self-run Temporal is a roadmap adapter behind the same port.",
       ev="docs/ROADMAP.md (EXE-9, v28)"))

# ---------------------------------------------------------------- edges: id, path, label, (lx, ly), cls
EDGES = [
    ("e-u-cf", "M115 210 L225 210", "", None, "data"),
    ("e-cf-s3", "M285 222 L316 222 Q322 222 322 228 L322 366 Q322 372 328 372 L390 372", "SPA", (370, 364), "data"),
    ("e-u-cog", "M85 180 L85 98 Q85 92 91 92 L1351 92 Q1357 92 1357 98 L1357 180", "sign in (OIDC + PKCE)", (720, 86), "data"),
    ("e-cf-api", "M285 210 L530 210", "v1/*", (420, 202), "data"),
    ("e-apigw-api", "M590 210 L670 210", "JWT ok", (630, 202), "data"),
    ("e-api-state", "M700 272 L700 316", "read, write", (742, 300), "state"),
    ("e-api-eb", "M730 210 L810 210", "command", (770, 202), "data"),
    ("e-eb-sqs", "M870 210 L950 210", "", None, "data"),
    ("e-sqs-worker", "M1010 210 L1090 210", "", None, "data"),
    ("e-worker-cfn", "M1120 272 L1120 342", "change set", (1150, 312), "data"),
    ("e-worker-state", "M1100 272 L1100 290 Q1100 296 1094 296 L996 296 Q990 296 990 302 L990 316", "sign, store, project", (1040, 290), "state"),
    ("e-ag-gw", "M115 570 L390 570", "call + token", (250, 562), "data"),
    ("e-ag-mc", "M85 640 L85 844 Q85 850 91 850 L390 850", "client_credentials", (250, 842), "data"),
    ("e-gw-role", "M420 632 L420 662", "", None, "state"),
    ("e-gw-req", "M450 570 L530 570", "1 admit", (490, 562), "data"),
    ("e-gw-pe", "M420 542 L420 532 Q420 526 426 526 L694 526 Q700 526 700 532 L700 542", "2 Cedar", (632, 539), "data"),
    ("e-gw-resp", "M420 542 L420 532 Q420 526 426 526 L834 526 Q840 526 840 532 L840 542", "4 response", (780, 539), "data"),
    ("e-gw-tg", "M420 542 L420 532 Q420 526 426 526 L1284 526 Q1290 526 1290 532 L1290 542", "3 invoke target", (1060, 520), "data"),
    ("e-req-route", "M560 634 L560 662", "", None, "state"),
    ("e-req-corr", "M588 590 L614 590 Q620 590 620 596 L620 768 Q620 774 626 774 L724 774 Q730 774 730 780 L730 822", "correlate", (674, 768), "state"),
    ("e-req-ledger", "M588 590 L614 590 Q620 590 620 596 L620 768 Q620 774 626 774 L856 774 Q862 774 862 780 L862 822", "reserve", (800, 768), "state"),
    ("e-tg-rt", "M1320 570 L1400 570", "A2A", (1360, 562), "data"),
    ("e-tg-kb", "M1262 590 L1232 590 Q1226 590 1226 596 L1226 844 Q1226 850 1232 850 L1258 850", "", None, "data"),
    ("e-tg-mcp", "M1262 590 L1232 590 Q1226 590 1226 596 L1226 769 Q1226 775 1232 775 L1424 775 Q1430 775 1430 781 L1430 818", "MCP: shared, spoke", (1340, 769), "data"),
    ("e-tg-bed", "M1290 634 L1290 662", "model (inference target)", (1350, 652), "data"),
    ("e-rt-mem", "M1440 634 L1440 662", "", None, "data"),
    ("e-resp-ledger", "M852 634 L852 756 Q852 762 858 762 L874 762 Q880 762 880 768 L880 822", "settle", (826, 700), "state"),
    ("e-obs-stream", "M908 850 L1050 850", "async · Streams", (980, 842), "data"),
    ("e-obs-api", "M1108 850 L1194 850 Q1200 850 1200 844 L1200 172 Q1200 166 1194 166 L730 166 Q724 166 724 172 L724 180", "dashboards read", (1140, 484), "state"),
    ("e-recon-ledger", "M962 690 L904 690 Q898 690 898 696 L898 822", "charge in full", (944, 786), "state"),
    ("e-dev-kms", "M115 1005 L390 1005", "sign", (300, 997), "data"),
    ("e-dev-ca", "M85 977 L85 952 Q85 946 91 946 L586 946 Q592 946 592 952 L592 975", "publish, promote", (260, 940), "data"),
    ("e-ca-trail", "M600 1005 L690 1005", "audit", (645, 997), "state"),
    ("e-ctl-pe", "M572 436 L572 486", "bundle version + event → Execution (gate pins it)", (760, 484), "data"),
    ("e-prop-build", "M860 320 L860 272", "bundle → Build", (915, 308), "data"),
    ("e-req-cust", "M588 578 L640 578 Q646 578 646 584 L646 684 Q646 690 652 690 L670 690", "chain", (664, 650), "data"),
    ("e-resp-cust", "M812 578 L760 578 Q754 578 754 584 L754 684 Q754 690 748 690 L730 690", "chain", (738, 650), "data"),
]

GROUPS = [
    # cls, x, y, w, h, icon, label
    ("cloud", 170, 20, 1375, 1378, "awscloud", "AWS Cloud"),
    ("account", 184, 50, 1347, 1338, "account", "One platform account; a use case's dev, test and prod are environments in it (v10). Control in its own account: deferred (gap 29)"),
    ("region", 330, 110, 1188, 1264, "region", "Region (the stack Region; CloudFront and WAF are global)"),
    ("svc", 348, 150, 846, 320, None, "Console stack · console.yaml"),
    ("sub", 520, 320, 490, 128, None, "Console data · the API and the worker read and write it"),
    ("svc", 1210, 150, 296, 150, None, "Identity | console.yaml or shared-identity.yaml"),
    ("svc", 1210, 318, 296, 152, None, "Observability"),
    ("gw", 348, 490, 846, 280, None, "Shared governed Gateway · shared-services, shared-interceptors, gateway role"),
    ("svc", 348, 792, 846, 140, None, "Per-use-case binding · application-service-binding.yaml | one stack per use case"),
    ("adopter", 1210, 490, 296, 442, None, "Adopter-provisioned | Agent Island VPC per use case"),
    ("svc", 348, 950, 452, 132, None, "Release supply chain · codeartifact.yaml"),
    ("svc", 820, 950, 686, 132, None, "Durable workflows · Step Functions (Temporal: roadmap)"),
    ("tgt", 348, 1092, 1158, 268, None, "Services the persona journeys use"),
]

# ---------------------------------------------------------------- steps
# Lane order matters: other tabs deep-link to (lane, index), e.g. console 1, control 1-2, build 1-3, exec 1-3, governed 1-7, onboard 5.
# New journey steps are appended after those indexes. fns: journey rows (persona key, row index) the step lights in the By plane view.
S = []


def step(lanes, title, nodes, edges, by, say, pts, fns=()):
    S.append(dict(n=len(S) + 1, lanes=lanes, title=title, nodes=nodes, edges=edges, by=by, say=say, pts=pts, fns=[list(f) for f in fns]))
    return len(S)


def F(pl, *ix):
    return [(pl, i) for i in ix]


A1 = step(["admin"], "Admin hosts the Console (journey 1)", ["cf", "s3web", "apigw", "api", "waf", "cfn"], ["e-cf-s3", "e-cf-api", "e-apigw-api"],
          "console.yaml: CloudFront, S3, HTTP API, Lambda, optional WAF", "The Console is one CloudFormation stack: CloudFront and S3 serve the web app, the HTTP API checks the JWT, the API runs on Lambda.",
          ["console.yaml creates all of it; WAF is optional", "Every persona's menu starts with Assistant: one agent per persona, scoped to the user; it reads the Console state, manifest bucket, Observations, signed bundles and Agent Registry (read only), proposes changes the persona applies, and never acts"], F("adm", 0))
A2 = step(["admin"], "Connect sign-in (journey 2)", ["users", "cognito", "idc"], ["e-u-cog"],
          "Amazon Cognito; Identity providers screen", "The Admin connects sign-in to Cognito, the only identity provider. Every other IdP shows as \"to be implemented\".",
          ["Cognito only: the existing AIGP pool, deletion protection on", "OIDC + PKCE, 20-minute browser tokens"], F("adm", 1))
A3 = step(["admin"], "Manage users and assign personas in the UI", ["users", "api", "cognito"], [],
          "Users screen and Personas and scopes screen; the AIGP Cognito user pool (existing) and its groups", "The Admin adds users to the AIGP Cognito user pool (existing; no new pool) and puts each in a persona group from the Console UI, not from a terminal.",
          ["One group per persona: Owner (platform), Control, Build, Execute, Super user", "The Console API writes the Cognito users and groups"], F("adm", 2, 3))
A4 = step(["admin"], "Assign scopes and set the Console", ["api", "avp", "appconfig"], [],
          "Personas and scopes screen, Verified Permissions, AppConfig", "The Admin assigns users to personas and to the spokes the Controller created, and sets the profile, retention defaults and branding. The Admin does not create spokes.",
          ["Controller line: the hub Controller controls everything; a spoke Controller inherits the hub and may expand it, never contradict it",
           "Contradictions are checked deterministically, with the advisory Contradiction Check agent explaining",
           "The API maps group to scopes; Verified Permissions decides per spoke, use case and environment", "Settings live in AppConfig and Parameter Store"], F("adm", 4, 5))
C1 = step(["control"], "Platform Controller sets up the hub rules (C1)", ["users", "cf", "apigw", "api", "ddb", "registry", "bedrock", "pe", "guardrails", "custom", "kms", "budgets"], ["e-u-cf", "e-cf-api", "e-apigw-api", "e-api-state"],
          "Console API /v1/control, DynamoDB state", "The Platform Controller drafts the universal controls: models and tools entered by ARN and validated before Enforce, Cedar and Dogwood policies, Guardrails and custom interceptors by Lambda ARN, the KMS setup and where encryption is required, and budgets per account, LoB and use case.",
          ["Profiles are digest-bound", "Control defines, Execution enforces, Build sees and inherits", "Control sets the evaluation requirements",
           "Policy Drafting agent drafts Cedar and Dogwood policies with AgentCore policy generation, tested LOG_ONLY first; it never publishes"], F("ctl", *range(10)))
C2 = step(["control"], "Edit, then Enforce a control", ["api", "ddb", "pe"], ["e-api-state"],
          "Console API /v1/control, DynamoDB state", "Each control is one tab in the catalog (Universal controls, Spoke controls). Edit changes the underlying control; a new policy runs LOG_ONLY first, and Enforce sets it ACTIVE and records the new version and a control event. The Platform Controller can roll back.",
          ["A spoke control inherits the hub and may expand it, never contradict it; the deterministic contradiction check is the gate", "The Contradiction Check agent explains a conflict",
           "AIGP best practices (contracts, config) are a control area, hub-wide or per spoke", "Version history and a rollback screen", "One enforcement-mode vocabulary"], F("ctl", 10, 14))
C3 = step(["control"], "Publish and propagate the signed bundle", ["ddb", "appconfig", "eb", "worker", "pe", "req"], ["e-ctl-pe", "e-prop-build"],
          "KMS, versioned S3, AppConfig", "On activation, Control publishes the signed hub bundle, then one signed spoke bundle per LoB. Build and Execution both read and verify them: Build is gated on them, the deployment gate checks plans against them, and the Gateway enforces them.",
          ["Enforce or approve publishes a new signed bundle version plus an event, pushed to Build and to Execution",
           "Build: the Build Review agent re-checks open use cases; a rejection goes back to the Builder with reasons",
           "Execution: the deployment gate pins the new version; the Deployment Planning agent drafts update plans; the Executor approves (approver is not the preparer)",
           "Urgent tightening applies at once through E3", "The bundles carry the Cedar policies for the shared Policy Engine"], F("ctl", 10))
C4 = step(["control"], "Review the candidate's evidence (C3)", ["api", "evals", "secagent", "accanalyzer"], [],
          "Evaluations results, CodePipeline, S3", "The Platform Controller receives the signed artifacts and the conformance report, and checks per hub and spoke rule: met, how, or missing.",
          ["The candidate comes from the Builder, with its conformance report", "Evidence Review agent drafts the review from Evaluations results and AWS Security Agent findings; it never approves or rejects"], F("ctl", 11))
C5 = step(["control"], "Approve and register the release", ["api", "registry", "pipeline"], [],
          "AWS Agent Registry (native approval), CodePipeline manual approval", "Only an approved, registered release can be deployed: evidence first, then the candidate, then native Agent Registry approval (CTL-4).",
          ["Candidate approval appears only after the evidence is approved; the approver is not the submitter", "Each registry entry shows its lifecycle stage: draft, candidate, approved, deployed, deprecated, retired, with View, Sort and Filter"], F("ctl", 12))
C6 = step(["control"], "Watch and approve evidence, then tighten", ["obs", "api", "cw"], ["e-obs-api"],
          "Console dashboards, CloudTrail, policy decision logs, online evaluations", "Runtime evidence comes back to Control. The Platform Controller accepts it, or records a finding or exception, then tightens the rules and publishes again.",
          ["Dashboards read observations and offer accept, finding and exception actions", "Decision records keep audit retention"], F("ctl", 13, 14))
B1 = step(["build"], "Builder reads the hub and spoke controls", ["users", "cf", "apigw", "api", "ddb"], ["e-u-cf", "e-cf-api", "e-apigw-api", "e-api-state"],
          "Console API /v1/build/systems, DynamoDB state", "In Onboard a build, the Builder creates the use case, points at the repository and reads the hub and spoke rules (catalog, policies, bindings) as view only. Build is gated on both.",
          ["Onboard a build: create the use case, point at the repository, show the hub and spoke rules, agent review, ask for specific proofs, package, submit", "'Check composition' shows the combined hub and spoke controls", "Compose and validate run here; apply and bind run in Executor › Use-case lifecycle",
           "Build Review agent lists the required bindings; the Builder supplies them"], F("bld", 1, 2, 3))
B2 = step(["build"], "CI in Build: prove compliance, gated (Control baseline)", ["api", "eb", "sqs", "worker", "accanalyzer"], ["e-api-eb", "e-eb-sqs", "e-sqs-worker"],
          "Console API /v1/build, shared work path: EventBridge, SQS, worker", "A ci.requested event queues the CI run on the shared work path that Execution deploys also use. The build fails outside the catalog or with a missing binding. The IAM analysis (IAM Access Analyzer) runs before submit, and its results go into the conformance evidence.",
          ["CI is in Build: gates, evals (production; off by default in demo), security checks, IAM analysis, package and sign", "Build runs the resolved CI baseline from Control: hub gates plus spoke additions, none removed or weakened", "A candidate passes only on real evaluation results"], F("bld", 4))
B3 = step(["build"], "Package and keys (signed, immutable), submit to Control", ["worker", "kms", "s3man", "pipeline"], ["e-worker-state"],
          "Worker, KMS, manifest bucket, Amazon ECR, CodePipeline", "Build creates the use-case keys under the Control baseline, and generates the hook-up kit (template, per-stage parameters, IAM and KMS policies, check results). During the CI run the worker signs the package and the kit and stores them as immutable objects. The Builder submits it with conformance evidence to Control.",
          ["KMS-signed in demo and production, and the gate verifies; the gate refuses anything unsigned",
           "Production adds the full release chain: SBOM, SLSA provenance, S3 Object Lock and release attestation; demo has KMS signing only",
           "Keys: demo has one key per use case without rotation; production has the same one key with rotation on", "Execution consumes the exact package and kit and never rebuilds them"], F("bld", 5, 6))
X1 = step(["exec"], "Executor prepares the exact plan (E2)", ["users", "cf", "apigw", "api", "ddb"], ["e-u-cf", "e-cf-api", "e-apigw-api", "e-api-state"],
          "Console API /v1/execute/deployment-reviews", "The Executor prepares the deployment, runs readiness checks and reviews the exact plan.",
          ["A second person approves", "Deployment Planning agent drafts the plan and checks it against the bundles; it never approves"], F("exe", 4))
X2 = step(["exec"], "Approve at the deployment gate", ["api", "kms", "appconfig"], ["e-api-state"],
          "Console API, approval KMS key, the bundle check", "The Executor approves deploying the release to one environment. The approval is signed with the approval KMS key, in demo and production.",
          ["Only Control-approved releases pass", "The gate checks the plan against the hub and spoke bundles and refuses any addition, change or omission", "The gate refuses any unencrypted or wrongly keyed resource", "The approver is not the preparer"], F("exe", 4))
X3 = step(["exec"], "CD in Execution: deploy and promote (E2; Control baseline)", ["api", "eb", "sqs", "worker", "kms", "cfn"], ["e-api-eb", "e-eb-sqs", "e-sqs-worker", "e-worker-state", "e-worker-cfn"],
          "/v1/execute/promotions, shared worker, CloudFormation", "The worker verifies the approval, applies the approved change set and promotes the release. Results project back into the state table.",
          ["The worker deploys only the approved change set", "Execution runs the resolved CD baseline from Control: hub stages, flow, promotion and rollback rules plus spoke additions", "Execution runs in the platform account; the stage is an environment"], F("exe", 5))
X4 = step(["exec"], "Enforce at run time (E3)", ["agents", "gw", "req", "custom", "pe", "guardrails", "targets", "resp", "ledger", "obs"], ["e-ag-gw", "e-gw-req", "e-req-cust", "e-gw-pe", "e-gw-tg", "e-gw-resp", "e-resp-cust", "e-resp-ledger", "e-obs-stream"],
          "Shared governed Gateway, Control's Policy Engine, per-use-case binding", "The Gateway admits each model, tool and A2A call, asks Cedar, invokes the target, then settles and records it. The Governed request lane shows each check.",
          ["AIGP's RequestFunction and ResponseFunction chain the custom interceptors (hub, then spoke, in list order) and fail closed", "All five budget holds and the correlation record are written in one transaction, so every level holds or none does", "Observations are written after the answer, through a stream with a dead-letter alarm", "Executor overrides (Pause traffic) take effect at the Gateway through AppConfig, per stage; a poll older than 60 s refuses every call", "The rules come from Control's signed bundles"], F("exe", 6))
X5 = step(["exec"], "Deploy the shared platform once (E1)", ["gw", "req", "resp", "pe", "route", "gwrole", "recon", "cw"], [],
          "shared-services, shared-interceptors, gateway role stacks", "One shared version for every use case: the Gateway, the interceptors, the Policy Engine with the universal policies (the hub), the routing table and the sinks.",
          ["The Executor deploys the three shared stacks; the Gateway rolls out in stages", "Also Agent Registry, inference profiles and the shared MCP servers, attached once per hub as Gateway targets"], F("exe", 0))
X6 = step(["exec"], "Hook up per stage, deploy dedicated services (E2)", ["stepfn", "accanalyzer", "cfn", "mclient", "targets", "bsec", "ledger", "corr", "obs", "runtime", "memory", "netfw"], [],
          "Step Functions, CloudFormation change set, application-service-binding.yaml, Runtime, Memory, isolated network", "One Step Functions flow per stage (dev, test, prod) runs preflight, apply, read back and a test call with Build's signed hook-up kit, the same digest at every stage; prod waits for an Executor's promotion approval. The use case gets its own runtime, memory, secrets, state and network.",
          ["The preflight includes the IAM analysis (IAM Access Analyzer) on every plan, shared and per stage; the IAM Review agent explains its findings and drafts least-privilege fixes, and never approves",
           "The preflight is the gate; the Deployment Planning agent explains a failure and drafts the fix, and never deviates or approves",
           "Every kit and stage role carries the Control permissions boundary; a role without it, or a denied action, blocks the step in demo and prod", "The binding stack gives the client, key, secrets and tables; tools that act for a user get on-behalf-of credentials from the Token Vault", "Runtime, Memory and an isolated network per use case"], F("exe", 1, 2))
X7 = step(["exec"], "Deploy the spoke policies (hub and spoke)", ["pe"], [],
          "AgentCore Policy", "Universal policies are the hub. Each LoB is a spoke: it inherits the hub and adds only rules that don't contradict it. Control publishes the spoke bundle; the Executor loads it into the shared Policy Engine.",
          ["The Executor loads the hub policies first, then each spoke's", "Spoke MCP servers attach as Gateway targets per spoke (Execute spoke); shared ones once per hub (E1)", "A spoke inherits the hub and may expand it, never contradict it", "Overview shows what is enforced now: hub and spoke services and controls, pinned bundle versions and waiting plans"], F("exe", 3))
X8 = step(["exec"], "Run the lifecycle, apply Control's interventions (E2, E3)", ["api", "worker", "cfn", "stepfn", "budgets"], [],
          "Console API, worker, CloudFormation, Step Functions, Budgets actions", "Roll back, pause or drain, retire, tear down; and apply what Control decides on evidence.",
          ["Pause traffic takes effect at the Gateway", "Retire works in both Cognito pools", "Control's response actions reach the Executor"], F("exe", 7, 8))
O1 = step(["observe"], "Platform view: health, cost, quality", ["cw", "obs", "api", "omni", "budgets"], ["e-obs-api"],
          "CloudWatch, observations table, Console dashboards", "The top-line summary for all use cases: health, cost, quality and alarms, with LoB and use-case filters.",
          ["CloudWatch alarms and per-request cost in the observations table", "AWS Health, Cost Explorer, CUR 2.0, Budgets"], F("obv", 0, 1))
O2 = step(["observe"], "Logs and traces, quality in production", ["obs", "cw", "omni", "evals"], [],
          "CloudWatch Logs Insights, X-Ray, AgentCore Observability, online evaluations", "The latest few log lines and trace rows (span tree summary) inline, then click through to CloudWatch (Logs Insights, metrics), X-Ray (traces) or AgentCore Observability, in demo and prod. CloudWatch Omni is on the roadmap. Online evaluations score production quality.",
          ["One trace ID from the caller through the Gateway to the target", "X-Ray and Transaction Search"], F("obv", 2, 3))
O3 = step(["observe"], "Human review and findings", ["obs", "api", "temporal"], [],
          "Console API, EventBridge, SNS", "Human review is Execute's one action: approve, reject or escalate a run that waits for a human. Execute also raises a finding to the Platform Controller or the Executor.",
          ["Runs waiting for a human come from Durable workflows", "Everything else stays view only",
           "Observability Triage agent, connected to AWS DevOps Agent, drafts the finding; it never changes anything"], F("obv", 4, 5))
step(["console", "onboard"], "Sign in and load the Console", ["users", "cf", "s3web", "cognito", "waf"], ["e-u-cf", "e-cf-s3", "e-u-cog"],
     "CloudFront, S3, Amazon Cognito", "The browser loads the web app from S3 through CloudFront and signs in to Cognito with OIDC + PKCE.",
     ["The existing AIGP Cognito pool", "20-minute browser tokens", "Optional WAF on the distribution"])
step(["console", "onboard"], "Call the API with a JWT", ["cf", "apigw", "api"], ["e-cf-api", "e-apigw-api"],
     "CloudFront, API Gateway HTTP API, Console API Lambda", "v1/* goes through CloudFront to the HTTP API. The JWT authorizer checks issuer, audience and scope before the Lambda runs.",
     ["The API maps role to actions and group to scopes", "Optional Amazon Verified Permissions check"])
step(["console"], "Read and write Console state", ["api", "ddb", "s3man", "kms", "secrets"], ["e-api-state"],
     "Console API, DynamoDB, S3, KMS, Secrets Manager", "Drafts, projections and overrides live in the state table; candidates and config in the versioned manifest bucket.",
     ["Demo: PITR off, data deleted with the stack", "Production: PITR on, data retained"])
step(["console", "onboard"], "Send a command", ["api", "eb", "sqs"], ["e-api-eb", "e-eb-sqs"],
     "EventBridge, SQS", "Commands become .requested events on the Console bus and queue for the worker.",
     ["ci, promotion, review, execution, onboarding", "Dead-letter queue after 5 receives"])
step(["console", "onboard"], "The worker applies a change set", ["sqs", "worker", "cfn", "kms", "ddb"], ["e-sqs-worker", "e-worker-cfn", "e-worker-state"],
     "Worker Lambda, CloudFormation, KMS", "The worker runs the CloudFormation change set, signs candidates and verifies approvals.",
     ["One job at a time, 900 s", "Results project back into the state table"])
step(["console"], "Logs and alarms", ["api", "worker", "req", "resp", "recon", "cw"], [],
     "CloudWatch", "Every Lambda writes its own log group: API, worker, claims, interceptors and reconciler. Alarms cover errors, backlog and dead letters.",
     ["Retention 7 days in demo, 30 in production"])
step(["governed"], "Get a machine token", ["agents", "mclient"], ["e-ag-mc"],
     "Cognito machine client", "The use-case client uses client_credentials on its own machine client.", ["5-minute access token", "Scope aigp-gateway/invoke"])
step(["governed"], "Gateway checks the JWT", ["agents", "gw"], ["e-ag-gw"],
     "AgentCore Gateway", "The Gateway's CUSTOM_JWT authorizer checks the client ID, scope and token_use=access.",
     ["Gateway is off by default; staged rollout", "Interceptors attach only in the final stage"])
step(["governed"], "Request interceptor admits or denies", ["gw", "gwrole", "req", "route", "ledger", "corr"], ["e-gw-role", "e-gw-req", "e-req-route", "e-req-ledger", "e-req-corr"],
     "Gateway (execution role), request interceptor, routing table, ledger, correlation", "The Gateway calls the request interceptor. It checks identity, envelope, tool and arguments, claims the request ID, reserves budget and writes the correlation record.",
     ["Replay → 409 REQUEST_REPLAY; budget refused → 403 BUDGET_EXCEEDED", "Any other failed check or write → 403 ADMISSION_DENIED", "Denials return through the Gateway to the caller", "Executor overrides (Pause traffic) apply here"])
step(["governed"], "Cedar policy decides", ["gw", "pe"], ["e-gw-pe"],
     "Gateway, AgentCore Policy Engine (Control route policy)", "The Gateway asks the Policy Engine: Cedar in ENFORCE mode, no implicit tool permits.", ["Runs after the request interceptor (AWS-documented order)", "The Cedar policies come from Control's hub and spoke bundles"])
step(["governed"], "The target runs", ["gw", "targets", "mcp", "kb", "runtime", "bedrock", "memory"], ["e-gw-tg", "e-tg-mcp", "e-tg-kb", "e-tg-rt", "e-tg-bed", "e-rt-mem"],
     "Gateway targets: MCP servers, retrieval tools, other agents, Bedrock", "The Gateway invokes the target. Every model call, tool call and A2A call goes through the shared Gateway, in demo and production: models through Gateway inference targets, never a direct Bedrock call (v23, v24).",
     ["Tools: a shared MCP server (hub, E1) or a spoke MCP server (per spoke), each a Gateway target", "Retrieval (RAG) is a tool call to a retrieval tool target, not a separate layer", "A2A: an agent calls another agent through the Gateway, never directly", "Use cases provision Runtime, Memory and Identity"])
step(["governed"], "Response interceptor settles and records", ["gw", "resp", "corr", "ledger", "obs", "api"], ["e-gw-resp", "e-resp-ledger", "e-obs-stream", "e-obs-api"],
     "Gateway, response interceptor, budget ledger, DynamoDB Streams, observations", "With the target's result, the Gateway calls the response interceptor. It settles the reservation and filters tools/list before the answer; cost, metric and trace follow async from DynamoDB Streams on the usage outbox.",
     ["Settlement must succeed before the answer, else 503", "Observations: async, with a dead-letter alarm to Execute; the dashboards read them"])
step(["governed"], "Reconciler charges expired holds", ["recon", "corr", "ledger"], ["e-recon-ledger"],
     "Reconciler Lambda on an EventBridge 5-minute schedule", "Every 5 minutes it finds expired requests in the correlation table and settles their reservations in the ledger: charged in full, never released.", [])
step(["onboard"], "Register, compile, plan, approve", ["api", "ddb", "s3man", "kms", "secrets", "sign"], ["e-api-state"],
     "Console API onboarding routes", "Allocate the application and environment, send a signed source manifest, validate, compile, plan and approve.",
     ["Approvals are KMS-signed in demo and production", "One KMS chain, same path"], F("bld", 0))
step(["onboard"], "Apply and bind the use case", ["worker", "cfn", "mclient", "sign", "bsec", "ledger", "corr", "obs"], ["e-sqs-worker", "e-worker-cfn"],
     "Worker, approved provider adapter, binding stack", "Apply goes through the worker to the approved provider adapter. The binding stack gives the use case its client, key and tables.",
     ["Independent read-back after apply"], F("exe", 1))
step(["release"], "Run the local gate", ["dev"], [], "Maintainer, tools/local_ci.py", "One local gate on a clean commit: lock, secret scan, lint, tests, build, web and browser checks.",
     ["The same full gate in demo and production (v23)", "No GitHub Actions workflow"])
step(["release"], "Package and sign", ["dev", "relkms"], ["e-dev-kms"], "Maintainer tooling, KMS release key",
     "3 wheels and sdists, SHA256SUMS, an SBOM and a release manifest; the candidate is signed with the KMS release key.", [])
step(["release"], "Publish, promote, verify", ["dev", "ca", "trail"], ["e-dev-ca", "e-ca-trail"], "Maintainer tooling, CodeArtifact, CloudTrail",
     "Publish to staging, promote to release, verify; receipts and attestations go into blueprints/release (latest 0.4.4).",
     ["Consumers install releases, never repo paths"])
step(["exec"], "Durable workflows on Step Functions", ["temporal"], [], "Durable workflow engine: AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap)",
     "Long-running use-case runs execute on the Step Functions backend of the durable port, in demo and prod; Temporal is a roadmap adapter on the same port. The Executor's Durable workflows section shows running, waiting-for-a-human, failed and retried runs.",
     ["The Executor can retry, cancel or drain runs", "Runs waiting for a human feed Execute's Human review"], F("exe", 11))
# v2 journey steps, appended so existing lane indexes stay valid for deep links.
step(["control"], "Set up a spoke for an LoB (C2)", ["cognito", "pe", "appconfig", "budgets"], [],
     "Amazon Cognito, AgentCore Policy, AppConfig, AWS Budgets, KMS, S3", "The Platform Controller creates a spoke end to end: the Cognito group, the Console-enforced scope (role → actions, group → scopes; Verified Permissions optional), the owner and its controls. It picks what it may use from the hub catalog, adds rules that don't contradict the hub, sets budgets, and publishes the signed spoke bundle that references the hub version.",
     ["A spoke inherits the hub items (locked) and adds with Add; Confirm unlocks when the deterministic check passes", "The Contradiction Check agent is advisory: it explains a conflict and never confirms", "Model access is limited by IAM policies and Gateway route policies"])
step(["build"], "Agent review with AWS Security Agent", ["api", "secagent"], [],
     "Build Review agent, AWS Security Agent", "The Build Review agent reads the uploaded code against the hub and spoke controls, suggests fixes and lists the bindings the Builder must supply. AWS Security Agent reviews design and code against Control's security standards.",
     ["AWS Security Agent is in preview, us-east-1", "The Builder applies fixes in the repo; Build writes no code"])
step(["exec", "observe"], "Populate the observability plane (E4)", ["cw", "obs", "omni"], [],
     "CloudWatch, X-Ray, AgentCore Observability, observations table", "The Executor wires each use case's telemetry into the approved sinks; Execute's Platform view filters by LoB or use case and clicks through to CloudWatch, X-Ray and AgentCore Observability.",
     ["CloudWatch logs and alarms, and one observations table per use case", "X-Ray traces with one trace ID end to end", "CloudWatch Omni platform-wide spaces are on the roadmap (v28)"])
step(["observe"], "Investigate with AWS DevOps Agent", ["devops", "obs"], [],
     "CloudWatch Omni, AWS DevOps Agent, EventBridge, SNS", "The Observability Triage agent asks AWS DevOps Agent, the investigation engine behind CloudWatch Omni, for a root-cause summary, then drafts a finding for the Platform Controller or the Executor.",
     ["The agent changes nothing; Execute applies the finding"])

LANES = [("all", "All steps"), ("admin", "Admin"), ("control", "Platform Controller"), ("build", "Builder"), ("exec", "Executor"), ("observe", "Observability"), ("console", "Console request"), ("governed", "Governed request"), ("onboard", "Onboarding"),
         ("release", "Release"), ("roadmap", "Durable workflows")]


PLANES = {
    "adm": dict(name="Admin · runs the Console", color="#232f3e", letter="A", role="Hosts the Console; manages users, personas, scopes (each with a Controller line) and settings in the Console UI. Outside the planes.",
                ws="Assistant · Users · Personas and scopes · Identity providers · Settings",
                code="infra/cloudformation/console.yaml, shared-identity.yaml, apps/console auth",
                aws="CloudFront, S3, HTTP API, Lambda, optional WAF, CloudFormation; Cognito (other IdPs: to be implemented); optional Verified Permissions; 🎯 AppConfig and Parameter Store for settings.",
                status="Partial: the Console stack is complete; there is no Admin persona or Users and access screen yet (P7).", gaps=[18]),
    "ctl": dict(name="Platform Controller · Control plane", color="#6741ae", letter="C", role="Defines everything that is allowed at the hub and per spoke, publishes the signed bundles, approves use cases and evidence.",
                ws="Assistant · Overview · Universal controls · Spoke controls · Registry · Candidate reviews (/v1/control)",
                code="core/control_profiles.py, core/profiles.py",
                aws="Today, in the platform account: Cognito (identity), the AgentCore Policy Engine (no Cedar policies in any template), Console API /v1/control and control records in the state table. Agent Registry, Guardrails and Evaluations: SDK only. 🎯 AppConfig, KMS and S3 for the signed bundle; Control owns the customer-managed KMS keys that Build and Execution use; its own control account (P2).",
                status="Partial: profiles gate Build; no bundle reaches the runtime (gap 2); no release approval, registry lifecycle or response actions yet (P1, P4, P6).",
                gaps=[2, 3, 5, 7, 13, 14]),
    "bld": dict(name="Builder · Build plane", color="#006b70", letter="B", role="Uploads the code and proves compliance; Build checks it and hands it over. No coding.",
                ws="Assistant · My use cases · Onboard a build · Releases (/v1/build)",
                code="sdk/delivery ci + development, sdk/testing",
                aws="Console API /v1/build and /v1/onboarding, candidate KMS key, onboarding source key and cursor secret; CI runs on the shared work path (EventBridge → SQS → worker). 🎯 CodeBuild, CodePipeline, ECR, CodeArtifact.",
                status="Partial: the release gate refuses unevaluated candidates, but local candidates claim a synthetic pass (gap 4) and only the reference adoption certifies (gap 9).",
                gaps=[4, 6, 9, 10, 11]),
    "exe": dict(name="Executor · Execution plane", color="#9f4c08", letter="E", role="Bound by the hub and spoke bundles; cannot deviate. Sets up the shared platform, runs each use case, enforces, populates observability.",
                ws="Assistant · Overview · Execute universal · Execute spoke · Deploy lifecycle · Durable workflows (/v1/execute)",
                code="sdk/runtime execution, sdk/delivery deployment + cd + iam",
                aws="Per-stage environments in one account (dev, test, prod: environment:<id>), one Step Functions hook-up flow each. Approval KMS key, worker + CloudFormation deploys, the shared Gateway (which calls the Policy Engine), interceptors, routing table, per-use-case ledger, correlation and observations, reconciler; Runtime and Memory in the adopter account. 🎯 the deployment gate checks every plan against the bundle (P10); isolated network per use case (P3).",
                status="Partial: guarded change-set deploys and fail-closed interceptors, but overrides are stored, not enforced (gap 1), one person can prepare and approve (gap 8), and no gate checks the bundle (P10).",
                gaps=[1, 7, 8, 15, 26]),
    "obv": dict(name="Execute · Observability plane", color="#2c5d8f", letter="O", role="Execute watches all use cases on the platform: health, cost, traces and quality, filtered by LoB or use case; raises findings. View only.",
                ws="Assistant · Platform view · Logs and traces · Cost · Quality · Human review · Findings (Human review is the only action; the rest is view only)",
                code="apps/console dashboards, shared/observability",
                aws="CloudWatch logs and alarms, the observations table read by the Console dashboards. 🎯 AWS Health, Cost Explorer, CUR 2.0, AgentCore Observability, X-Ray, online evaluations, EventBridge and SNS.",
                status="Partial: alarms and dashboards work; no end-to-end correlation (gap 15).", gaps=[15]),
}
NODE_PLANES = {
    "api": ["ctl", "bld", "exe"], "ddb": ["ctl", "bld", "exe", "sh"], "pe": ["ctl", "exe"],
    "eb": ["bld", "exe", "sh"], "sqs": ["bld", "exe", "sh"], "worker": ["bld", "exe", "sh"], "kms": ["ctl", "bld", "exe", "sh"], "s3man": ["bld", "exe", "sh"],
    "cfn": ["exe"], "sign": ["bld"], "secrets": ["bld"],
    "gw": ["exe"], "req": ["exe"], "resp": ["exe"], "route": ["exe"], "gwrole": ["exe"], "recon": ["exe"],
    "mclient": ["ctl"], "bsec": ["ctl", "exe"], "ledger": ["exe"], "corr": ["exe"], "obs": ["ctl", "exe"],
    "targets": ["exe"], "runtime": ["exe"], "bedrock": ["ctl", "exe"], "memory": ["ctl", "exe"], "kb": ["ctl", "bld", "exe"], "mcp": ["ctl", "bld", "exe"], "temporal": ["exe"], "agents": ["exe"],
    "users": ["ctl", "bld", "exe"], "cognito": ["ctl"], "cf": ["sh"], "waf": ["sh"], "s3web": ["sh"], "apigw": ["sh"], "cw": ["sh"],
    "registry": ["ctl", "bld", "exe"], "guardrails": ["ctl", "exe"], "evals": ["ctl", "bld", "obv"],
    "idc": ["adm", "ctl"], "avp": ["adm"], "appconfig": ["ctl", "bld", "exe"], "pipeline": ["ctl", "bld", "exe"],
    "budgets": ["ctl", "exe", "obv"], "stepfn": ["exe"], "netfw": ["exe"],
    "dev": ["rel"], "relkms": ["rel"], "ca": ["rel"], "trail": ["rel"],
    "omni": ["exe", "obv"], "devops": ["obv"], "secagent": ["ctl", "bld"], "accanalyzer": ["ctl", "bld", "exe"], "custom": ["ctl", "exe"],
}
for _k in ("cf", "waf", "s3web", "apigw", "api", "cognito", "cfn"):
    NODE_PLANES[_k] = NODE_PLANES[_k] + ["adm"]
NODE_PLANES["users"] = ["adm", "ctl", "bld", "exe", "obv"]
NODE_PLANES["cw"] = ["sh", "exe", "obv"]
NODE_PLANES["obs"] = ["ctl", "exe", "obv"]
NODE_PLANES["mclient"] = ["ctl", "exe"]
for k in N:
    assert k in NODE_PLANES, k

S_GOV = [x["n"] for x in S if "governed" in x["lanes"]]  # [0] token, [1] JWT, [2] request check, [3] Cedar, [4] target, [5] response, [6] reconciler
# validate references
for s in S:
    for n in s["nodes"]:
        assert n in N, n
    for e in s["edges"]:
        assert e in {x[0] for x in EDGES}, e
edge_steps = {e[0]: [s["n"] for s in S if e[0] in s["edges"]] for e in EDGES}
node_steps = {k: [s["n"] for s in S if k in s["nodes"]] for k in N}
for k, v in edge_steps.items():
    assert v, f"edge {k} is in no step"

# ---------------------------------------------------------------- render
o = []
for cls, x, y, w, h, icon, label in GROUPS:
    if cls == "sub":
        o.append(f'<g class="ax-grp ax-grp-sub"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6"/><text x="{x + 10}" y="{y + 16}">{E(label)}</text></g>')
        continue
    o.append(f'<g class="ax-grp ax-grp-{cls}"><rect x="{x}" y="{y}" width="{w}" height="{h}"/>')
    tx = x + 10
    if icon:
        o.append(f'<use href="#ax-i-{icon}" x="{x + 1}" y="{y + 1}" width="24" height="24"/>')
        tx = x + 32
    label, _, foot = label.partition(" | ")  # foot: second line at the box bottom, so edges into the nodes do not cross the title
    o.append(f'<text x="{tx}" y="{y + 18}">{E(label)}</text>' + (f'<text x="{x + 10}" y="{y + h - 8}">{E(foot)}</text>' if foot else "") + "</g>")
o.append('<g id="ax-edges">')
for eid, path, label, lp, cls in EDGES:
    st = " ".join(map(str, edge_steps[eid]))
    o.append(f'<g class="ax-edge ax-e-{cls}" id="{eid}" data-steps="{st}"><path class="ln" d="{path}" marker-end="url(#ax-ah)"/><path class="fl" d="{path}"/>')
    if label:
        o.append(f'<text class="ax-elabel" x="{lp[0]}" y="{lp[1]}">{E(label)}</text>')
    o.append("</g>")
o.append("</g><g id=\"ax-nodes\">")
for nid, n in N.items():
    if not n["aws"]:
        continue
    st = " ".join(map(str, node_steps[nid]))
    x, y = n["x"], n["y"]
    dash = " is-dashed" if n["dashed"] else ""
    pls = NODE_PLANES[nid]
    badges = "".join(
        f'<g class="ax-pb"><circle cx="{x + 26 - i * 13}" cy="{y - 27}" r="6.5" fill="{PLANES[pk]["color"]}"/><text x="{x + 26 - i * 13}" y="{y - 24}">{PLANES[pk]["letter"]}</text></g>'
        for i, pk in enumerate([q for q in pls if q in ("ctl", "bld", "exe")][::-1]))
    o.append(
        f'<g class="ax-node{dash}" id="ax-n-{nid}" data-node="{nid}" data-planes="{" ".join(pls)}" data-steps="{st}" tabindex="0" role="button" aria-haspopup="dialog" aria-label="{E(n["label"])}, {E(n["sub"])}: details">'
        f'<rect class="ring" x="{x - 28}" y="{y - 28}" width="56" height="56" rx="10"/>'
        f'<use class="ico" href="#ax-i-{n["icon"]}" x="{x - 22}" y="{y - 22}" width="44" height="44"/>'
        f'<text x="{x}" y="{y + 42}">{E(n["label"])}</text><text class="sub" x="{x}" y="{y + 56}">{E(n["sub"])}</text>{badges}</g>'
    )
o.append("</g>")

symbols = "".join(symbol(k, v) for k, v in ICON_FILES.items())
svg = (
    '<svg viewBox="0 0 1560 1408" role="group" aria-label="AIGP reference architecture on AWS" id="ax-ref">' + "".join(o) + "</svg>"
)
# Shared defs live in an always-rendered SVG: markers and icons in a display:none SVG do not paint elsewhere.
defs_svg = ('<svg width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false"><defs>'
            '<marker id="ax-ah" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            '<path d="M0 0 L10 5 L0 10 z" class="ah"/></marker>' + symbols + "</defs></svg>")


# ---------------------------------------------------------------- plane view (default)
# How it works › Architecture, By plane: one box per plane with a count line; step lists live in the plane drawers.
# Content: source/JOURNEYS-MODEL.md v2 (hub and spoke, signed bundles, shared vs dedicated, observability plane, AWS agents).
GLY = {"ok": "✅", "part": "🟡", "lack": "❌", "tgt": "🎯"}
GLW = {"ok": "works", "part": "partial", "lack": "lacking", "tgt": "target only"}
SOFT = {"adm": "#f4f5f6", "ctl": "#f7f3fd", "bld": "#f2f9f9", "exe": "#fff8f0", "obv": "#f1f5fa"}
JN = {"C1": "Set up the hub (universal controls)", "C2": "Set up a spoke (LoB or department)", "C3": "Approve new use cases and their evidence",
      "E1": "Set up the shared platform, once per hub or Region", "E2": "Use-case lifecycle", "E3": "Enforce controls", "E4": "Populate the observability plane", "DW": "Durable workflows"}
# journey rows: (journey, title, status today, what they do, AWS services from the model, honest today).
# v4 rule: only title, what and AWS render here; the status fields stay as data for the Gaps view.
FN = {
    "adm": [("", "Host the Console", "ok", "Deploy and run the Console web app and API.", "CloudFront, S3, API Gateway, Lambda, AWS WAF, CloudFormation", "console.yaml creates all of it; WAF is optional (HasWebAcl)."),
            ("", "Connect sign-in", "part", "Connect sign-in to Cognito; every other IdP shows as “to be implemented”.", "Amazon Cognito", "Cognito only: the built-in Console pool or the shared AIGP pool. No Identity providers screen."),
            ("", "Add users", "lack", "Add the people who use the Console on the Users screen in the Console UI.", "Amazon Cognito (through the Console API)", "Users live in Cognito; the terminal tool account.py creates them; no Users screen (P7)."),
            ("", "Assign personas", "part", "Put each user in one of the five persona groups on the Personas and scopes screen.", "Cognito groups", "6 Cognito groups (console-*) map to roles, not to the 5 personas (P7, P8)."),
            ("", "Assign scopes", "part", "Decide which spokes, use cases and environments each group sees; each scope has a Controller line (the hub or a named spoke).", "Amazon Verified Permissions", "The Console API maps group to scopes; optional Verified Permissions when a policy store is passed in (HasAvpPolicyStore)."),
            ("", "Console settings", "tgt", "Profile, retention defaults, branding.", "AppConfig, Systems Manager Parameter Store", "Set at deploy time today: the demo or production profile (production/hardening.toml).")],
    "ctl": [("C1", "Identity", "part", "Approved IdPs, workload identity, on-behalf-of rules, and the identity granularity observability needs.", "Cognito (existing AIGP pool); others to be implemented; AgentCore Identity, IAM", "Cognito pools and per-use-case machine clients; AgentCore Identity through the SDK only."),
            ("C1", "Models", "lack", "Models entered by ARN (foundation model or inference profile, with Region) and validated before Enforce; cost, routing, fallback and quota policies.", "Bedrock model access, inference profiles, IAM policies and Gateway route policies, Gateway inference targets", "SDK only; models are adopter-provisioned and no screen takes a model ARN (P5)."),
            ("C1", "Tools and agents", "part", "An approved catalog entered by ARN (Gateway target, Lambda, MCP server, retrieval tool, Agent Registry record), validated before Enforce; each entry signed. MCP servers at two levels: shared (hub catalog) and spoke (spoke catalog, additions only), each with per-tool policies and which spokes or use cases may use it.", "AWS Agent Registry, Gateway target definitions, KMS", "SDK registry adapter and the Catalogue screen; no signed catalog, no lifecycle workflow (P4)."),
            ("C1", "Retrieval and memory", "lack", "Retrieval tools (RAG) are catalog tools: Control approves each one and its data classification. Memory on two levels: hub (tenant and actor namespaces, IAM access, retention, use-case memory key (Build-created, Control baseline)); use case (the Controller sets short-term and long-term strategies).", "AgentCore Gateway (retrieval tool targets), AgentCore Memory, Lake Formation", "SDK only: the memory package models namespaces, strategies, expiry and KMS; no hub or use-case level; an optional Knowledge Base template (P5)."),
            ("C1", "Storage", "part", "Encryption, retention, residency and deletion.", "KMS, S3 (Object Lock, lifecycle), DynamoDB PITR, AWS Backup", "KMS, PITR and deletion policy follow the demo or production profile at deploy time; no audit retention (gap 7)."),
            ("C1", "KMS setup and encryption rules", "part", "Define KMS as an approved service, create the KMS setup and key policy baseline, and set where encryption is required.", "AWS KMS", "Each stack creates its own keys (console.yaml, one SourceSigningKey per binding, Temporal); no Control baseline or encryption rules; no gate checks the key."),
            ("C1", "Observability sinks", "part", "Approved observability systems and sinks.", "CloudWatch, AgentCore Observability, X-Ray, CloudTrail, S3 audit archive", "CloudWatch logs and alarms in the templates; no X-Ray; no end-to-end correlation (gap 15)."),
            ("C1", "Policies and safety", "part", "Enforcement types: Cedar policies, Dogwood policies (temporal), Bedrock Guardrails, each LOG_ONLY then ACTIVE; custom interceptors by Lambda ARN (REQUEST or RESPONSE, order), chained by AIGP's interceptors, fail-closed.", "AgentCore Policy (Cedar), Dogwood policies, Bedrock Guardrails, Lambda", "The Policy Engine ships with no Cedar policies; Guardrails through the SDK only (gap 2); no custom interceptor ARN can be entered."),
            ("C1", "Guardrails", "part", "Amazon Bedrock Guardrails at the hub: content filters, denied topics, PII, prompt attack, contextual grounding; spokes only add. Execution enforces them on every model route; Dogwood can read the score; Build inherits, view only.", "Amazon Bedrock Guardrails, AgentCore Policy (Dogwood)", "Guardrails through the SDK only; no Control setting defines one (gap 2)."),
            ("C1", "Cost and resilience", "part", "Budgets and quotas at five levels (account, LoB, use case, agent, session), each with a breach action (warn, throttle, refuse); resilience rules.", "AWS Budgets, Service Quotas, AppConfig", "Budget limits from per-use-case config, enforced in the ledger; overrides stored, not enforced (gap 1)."),
            ("C1", "Quality bars", "lack", "Evaluators, datasets and thresholds; evaluations are off by default in demo, on in production.", "AgentCore Evaluations", "Set by the Builder in the manifest (gap 5)."),
            ("C1", "Security standards", "tgt", "Security requirements that reviews check against.", "AWS Security Agent (requirements)", "None today. AWS Security Agent is in preview, us-east-1."),
            ("C1", "Publish the hub bundle", "part", "One signed, versioned bundle of everything above; Enforce or approve publishes a new version plus an event to Build and Execution.", "KMS, S3 (versioned), AppConfig", "Profiles are versioned (draft, simulate, activate, roll back); no signed bundle is published (gap 2)."),
            ("C2", "Create the spoke", "lack", "Create the spoke as a Cognito group with a Console-enforced scope, and name its owner.", "Cognito groups, Console scopes, AgentCore Policy, AppConfig", "A parent control profile returns 422: no hub and spoke (gap 13). To be built: CTL-2."),
            ("C2", "Pick from the catalog", "tgt", "Pick what this LoB may use from the hub catalog.", "AppConfig", "Not built (P11)."),
            ("C2", "Add spoke rules", "lack", "See the inherited hub items (locked) and Add; Confirm unlocks when the deterministic check passes; the Contradiction Check agent explains.", "AgentCore Policy", "No spokes (gap 13); no Cedar policies in any template (gap 2)."),
            ("C2", "Spoke budgets", "tgt", "Set spoke budgets and quotas.", "AWS Budgets", "Budgets exist only per use case today (P11)."),
            ("C2", "Spoke guardrails", "lack", "Add guardrail filters or denied topics on top of the hub's; never remove or weaken one.", "Amazon Bedrock Guardrails", "No spokes (gap 13); guardrails are not a Control setting (gap 2)."),
            ("C2", "Publish the spoke bundle", "lack", "Signed, and it references the hub version.", "KMS, S3, AppConfig", "No bundle is published (gap 2); no spokes (gap 13)."),
            ("C3", "Receive the candidate", "tgt", "Immutable, signed artifacts plus a conformance report.", "CodePipeline, S3", "No candidate reaches Control; the Builder nominates to an Executor (P1)."),
            ("C3", "Agent drafts the review", "tgt", "Evidence Review agent: per rule, met / how / missing.", "AgentCore Evaluations results, AWS Security Agent findings", "Not built (P9)."),
            ("C3", "Approve or reject", "tgt", "A human decision, shown only after the evidence is approved.", "CodePipeline approval", "Not built (P1)."),
            ("C3", "Register the release", "tgt", "Register the approved release; each entry shows its lifecycle stage (draft, candidate, approved, deployed, deprecated, retired).", "AWS Agent Registry", "Not built (P1, P4)."),
            ("C3", "Keep accepting evidence", "part", "Accept evidence over time, or record findings and tighten the bundles.", "CloudTrail, Policy decision logs, Evaluations (online)", "Dashboards read observations; no accept, finding or exception actions (P6).")],
    "bld": [("", "Create a use case", "part", "Create a new use case in a spoke.", "AWS Agent Registry", "Console onboarding allocates the application and environment; no spokes (gap 13); without host adapters, compile, plan and approve return 503 (gap 11)."),
            ("", "Read the controls", "part", "Read the hub and the spoke bundle: view only. May add memory strategies within the hub rules.", "AppConfig, AWS Agent Registry", "The Builder sees locked universal controls; no signed bundle (gap 2)."),
            ("", "Bring the code", "part", "Link the repository.", "AWS CodeConnections", "Onboarding takes a signed source manifest; no repository link."),
            ("", "Agent review", "tgt", "Build Review agent checks the code against the controls and the AIGP best practices (contracts, config) and lists the bindings the Builder must supply; AWS Security Agent reviews design and code.", "AWS Security Agent (preview, us-east-1)", "Not built (P12); the Console assistant makes proposals."),
            ("", "Prove compliance", "part", "Gates, contract tests, evals and security checks pass, or the build fails.", "CodeBuild, CodePipeline, AgentCore Evaluations, AWS Security Agent", "CI on the shared worker; only the reference adoption certifies (gap 9); local candidates claim a synthetic pass (gap 4)."),
            ("", "Package and keys", "part", "Build creates and rotates the use-case keys (onboarding-agent-data, -memory, -logs) under the Control baseline. Signed with the Control KMS signing key (alias/control-signing), immutable versions (ECR tag immutability, S3 Object Lock) plus SBOM and provenance; the gate enforces it.", "Amazon ECR, CodeArtifact, S3 Object Lock, KMS", "The worker signs with the candidate KMS key and stores it in the manifest bucket; weak artifact contract (gap 6)."),
            ("", "Submit to Control", "tgt", "Hand over with the conformance report.", "CodePipeline", "Today the Builder nominates straight to an Executor (P1).")],
    "exe": [("E1", "Shared Gateway and checks", "part", "Shared Gateway, interceptors and Policy Engine.", "AgentCore Gateway, Lambda, AgentCore Policy, CloudFormation", "Three shared stacks, by hand: Gateway (off by default), interceptors, Policy Engine with no policies, routing table."),
            ("E1", "Registry, models, shared MCP", "lack", "Registry, model endpoints and routes, and the shared MCP servers attached once per hub as Gateway targets.", "AWS Agent Registry, Bedrock inference profiles, AgentCore Gateway MCP targets, AgentCore Runtime", "SDK adapters only; adopters provision them."),
            ("E1", "Load hub and spoke policies", "lack", "Load the hub policies, then each spoke's.", "AgentCore Policy", "No AIGP template or Console path creates Cedar policies."),
            ("E2", "Hook up the use case", "part", "A deterministic flow: the bundle plus the use-case manifest generate the CloudFormation change set, run by Step Functions (Gateway targets, model routes, retrieval tools). The Deployment Planning agent drafts only where the flow cannot decide.", "Step Functions, CloudFormation change sets, AgentCore Gateway, AgentCore Identity", "The binding stack, by hand: machine client, key, secrets, tables; targets are adopter data."),
            ("E2", "Deploy dedicated services", "part", "Runtime, memory, secrets, state, isolated network, encrypted with the use-case keys Build created.", "AgentCore Runtime and Memory, Secrets Manager, DynamoDB, KMS, VPC, PrivateLink, Network Firewall", "Secrets, tables and a per-binding KMS key (not a Control key) from the binding stack; Runtime and Memory adopter-provisioned; no isolated network (P3)."),
            ("E2", "Approve the exact plan", "part", "Approver is not the preparer; the gate checks the plan against the bundles and refuses any unencrypted or wrongly keyed resource.", "CloudFormation change sets, IAM Access Analyzer, CodePipeline", "Exact-plan approval (KMS-signed in demo and production); one person can prepare and approve (gap 8); no bundle check (P10)."),
            ("E2", "Deploy, promote, retire", "part", "Deploy, promote, roll back, pause or drain, retire, tear down.", "CloudFormation, CodePipeline, Step Functions", "Deploy and promote work on the reference workload stack; Pause traffic is stored, not enforced (gap 1); retire in the built-in pool only (gap 18)."),
            ("E3", "Every call through the Gateway", "part", "Every model, tool and A2A call: identity, tool signature, policy, model route, budget, guardrails (hub plus spoke Bedrock Guardrails at the pinned version on every model route; Dogwood can read the score); AIGP's interceptors chain the custom Lambdas; runtime uses only approved keys; enforce the budgets at all five levels: account, LoB, use case, agent and session.", "AgentCore Gateway, AgentCore Policy, Bedrock Guardrails, AgentCore Identity", "Interceptors enforce identity, scope, tool and argument schema, replay and budget; no rules come from Control (gap 2)."),
            ("E3", "Apply interventions", "tgt", "Disable a route, revoke a credential, tighten a limit.", "AgentCore Gateway, AWS Budgets actions, AgentCore Identity", "No Control response actions yet (P6); overrides are not read (gap 1)."),
            ("E4", "Wire telemetry to sinks", "part", "Each use case's telemetry into the approved sinks.", "CloudWatch (centralization rules, cross-account observability), AgentCore Observability, X-Ray, cost allocation tags, CUR 2.0", "CloudWatch logs and alarms; the response interceptor writes the observations table; no X-Ray (gap 15)."),
            ("E4", "Create the view", "tgt", "One platform-wide view, filtered by LoB and use case.", "Console Platform view with links to CloudWatch, X-Ray and AgentCore Observability (CloudWatch Omni on the roadmap)", "To be built: OBS-1 (P13)."),
            ("DW", "Durable workflows", "part", "Long-running runs on the durable workflow engine: running, waiting-for-a-human, failed and retried; retry, cancel or drain.", "AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap)", "temporal-production.yaml is implemented, not provisioned (owner-deferred); the /temporal screen exists, but no standard role holds temporal:read (gap 18).")],
    "obv": [("", "Health", "part", "Status, alarms, golden metrics.", "CloudWatch alarms and dashboards, AWS Health (CloudWatch Omni on the roadmap)", "4 CloudWatch alarms (API errors, worker errors, backlog, dead letters); Console dashboards."),
            ("", "Cost", "part", "Spend across the platform, per LoB, use case, agent and principal.", "Cost Explorer, CUR 2.0, AWS Budgets", "Per-request cost in the observations table, read by the Console dashboards; no platform or LoB roll-up."),
            ("", "Logs and traces", "lack", "The latest few log lines and a few trace rows (span tree summary) inline, then open CloudWatch Logs Insights, X-Ray or AgentCore Observability (CloudWatch Omni on the roadmap).", "CloudWatch Logs Insights, X-Ray / Transaction Search, AgentCore Observability", "The trace ID is a hash of the request ID; no end-to-end correlation (gap 15); no X-Ray."),
            ("", "Quality in production", "lack", "Online eval scores and drift.", "AgentCore Evaluations (online)", "None today."),
            ("", "Investigate, raise a finding", "tgt", "Observability Triage agent, connected to AWS DevOps Agent, drafts a root cause and a finding.", "AWS DevOps Agent, EventBridge, SNS", "None today (P6, P9)."),
            ("", "Human review", "part", "Execute's one action: approve, reject or escalate a run that waits for a human.", "Console API, durable workflows", "A Human review screen exists, but under the Executor: hitl:decide is granted to console-operator (gap 18), not to Execute.")],
}
# AIGP assistive agents (P9): (name, does, connects to, never)
AG = {"ctl": [("Policy Drafting agent", "Drafts Cedar and Dogwood policies from intent with AgentCore natural-language policy generation.", "AgentCore Policy (StartPolicyGeneration)", "publish"),
              ("Contradiction Check agent", "Advisory: runs after the deterministic check (the gate), uses the AgentCore automated-reasoning findings, and explains any conflict with the hub.", "AgentCore Policy, the hub and spoke bundles", "pass a spoke the check refuses, or confirm"),
              ("Evidence Review agent", "Drafts the conformance review, per rule: met / how / missing.", "AgentCore Evaluations, AWS Security Agent findings", "approve or reject")],
      "bld": [("Build Review agent", "Reviews uploaded code against hub and spoke controls, suggests fixes, lists the bindings the Builder must supply, explains gate failures.", "AWS Security Agent (design and code review)", "write code into the repo, or use anything outside the catalog"),
              ("IAM Review agent", "Explains the IAM Access Analyzer findings before submit and drafts least-privilege fixes for the Builder.", "IAM Access Analyzer", "approve; the deterministic checks are the gate")],
      "exe": [("IAM Review agent", "Explains the IAM Access Analyzer findings on each plan's preflight and drafts least-privilege fixes for the Executor.", "IAM Access Analyzer", "approve; the deterministic checks are the gate"),
              ("Deployment Planning agent", "Drafts the exact plan and the hook-up, and checks it against the bundles.", "CloudFormation change sets", "deviate from the bundles, or approve")],
      "obv": [("Observability Triage agent", "Correlates health, cost and trace anomalies and drafts a root cause and a finding.", "AWS DevOps Agent; CloudWatch, X-Ray, AgentCore Observability", "change anything")]}
ASST = {"adm": "Admin assistant", "ctl": "Controller assistant", "bld": "Builder assistant", "exe": "Executor assistant", "obv": "Execute assistant"}
LANE_OF = {"adm": "admin", "ctl": "control", "bld": "build", "exe": "exec", "obv": "observe"}
PID = {"adm": "admin", "ctl": "controller", "bld": "builder", "exe": "executor", "obv": "executor"}
WRAP = textwrap.wrap
W2 = 1200
po, PE, PN = [], [], []


def pe(eid, path, lab, lp, cls, *steps):
    PE.append((eid, path, lab, lp, cls, " ".join(str(x) for x in steps)))


def pn(pl, key, x, y, lab, sub):
    PN.append((pl, key, x, y, lab, sub))


sys.path.insert(0, str(Path(__file__).resolve().parent / "tabs"))
import journeys  # noqa: E402  the persona journeys are the one source for step counts

JLANE = {"adm": "ad", "ctl": "pc", "bld": "bu", "exe": "ex", "obv": "ob"}


def count(pl):
    n = sum(len(ss) for _, _, js in journeys.BLOCKS for j in js if j["lanes"] == [JLANE[pl]] for _, ss in j["phases"])
    return f"{n} journey steps"


def t(x, y, s, cls, anchor="", fill=""):
    a = f' text-anchor="{anchor}"' if anchor else ""
    f = f' fill="{fill}"' if fill else ""
    return f'<text class="{cls}" x="{x}" y="{y}"{a}{f}>{E(s)}</text>'


def chip(x, y, label, w=None, cls="ax-agc", dr="", node="", icon="", hy=-9):
    w = w or 18 + len(label) * 6.1 + (22 if icon else 0)
    tx = x + (30 if icon else 10)
    attr = f' data-node="{node}" data-planes="{" ".join(NODE_PLANES[node])}"' if node else f' data-dr="{dr}"'
    ic = f'<use href="#ax-i-{icon}" x="{x + 5}" y="{y + 3}" width="20" height="20"/>' if icon else ""
    nc = (" ax-node ax-mini" + (" is-dashed" if N[node]["dashed"] or node in ("secagent", "devops") else "")) if node else ""
    po.append(f'<g class="{cls}{nc}"{attr} tabindex="0" role="button" aria-label="{E(label)}: details">'
              f'<rect class="ax-hit" x="{x}" y="{y + hy}" width="{w}" height="44"/>'  # phone-only tap area; hy keeps stacked rows apart
              f'<rect class="ring" x="{x}" y="{y}" width="{w}" height="26" rx="13"/>{ic}{t(tx, y + 17, label, "agn")}</g>')
    return w


# 1. Admin band
po.append(f'<g class="ax-pbox" data-dr="ax-d-adm" data-lane="admin" tabindex="0" role="button" aria-label="Admin, outside the planes: open the journey">'
          f'<rect class="ax-hit" x="16" y="0" width="1168" height="48"/>'
          f'<rect class="bx" x="16" y="2" width="1168" height="42" rx="8" fill="{SOFT["adm"]}" stroke="#232f3e"/>'
          f'<circle cx="38" cy="23" r="11" fill="#232f3e"/><text class="pl" x="38" y="27">A</text>'
          + t(58, 28, "Admin", "ph2") + t(112, 28, "outside the planes: runs the Console", "pf")
          + t(1168, 28, count("adm"), "pcn", "end") + "</g>")
_ax = 470
for _k, _lab, _ic in [("cognito", "Amazon Cognito", "cognito"), ("idc", "Other IdPs: to be implemented", "idc"), ("avp", "Verified Permissions (scopes)", "avp")]:
    _ax += chip(_ax, 10, _lab, cls="ax-awc", node=_k, icon=_ic) + 8

# 2. Plane columns
CT, CH, CW, CG = 72, 134, 352, 56
CX = {"ctl": 16, "bld": 16 + CW + CG, "exe": 16 + 2 * (CW + CG)}
# Services each persona's journeys use, shown as chips in the plane column (v5-v9).
PSVC = {"ctl": [("registry", "ARN catalog"), ("pe", "Cedar, Dogwood"), ("kms", "KMS")],
        "bld": [("kms", "Use-case keys"), ("pipeline", "CodePipeline")],
        "exe": [("stepfn", "Step Functions"), ("temporal", "Durable runs")]}  # Budgets sits on row 2 so row 1 fits the card
PHEAD = {"ctl": ("Control plane", "Platform Controller", "", "Defines everything allowed", "C1 hub, C2 spoke, C3 approve"),
         "bld": ("Build plane", "Builder", "", "Uses only what Control approved", "CI: prove, sign, hand over"),
         "exe": ("Execution plane", "Executor", "", "Bound by the bundles", "CD: deploy, promote, lifecycle")}
for pl, x in CX.items():
    c = PLANES[pl]["color"]
    name, who, today, rule, jl = PHEAD[pl]
    po.append(f'<g class="ax-pbox" data-dr="ax-d-{pl}" data-lane="{LANE_OF[pl]}" tabindex="0" role="button" aria-label="{E(name)}, {E(who)}: open the journey">'
              f'<rect class="bx" x="{x}" y="{CT}" width="{CW}" height="{CH}" rx="10" fill="{SOFT[pl]}" stroke="{c}" stroke-width="1.5"/>'
              f'<path d="M{x} {CT + 32} V{CT + 10} Q{x} {CT} {x + 10} {CT} H{x + CW - 10} Q{x + CW} {CT} {x + CW} {CT + 10} V{CT + 32} Z" fill="{c}"/>'
              + t(x + 14, CT + 22, name, "ph") + t(x + CW - 14, CT + 22, who, "pr", "end")
              + t(x + 14, CT + 52, rule, "pws", fill=c) + t(x + 14, CT + 69, jl, "pf")
              + t(x + CW - 14, CT + 52, count(pl), "pcn", "end") + "</g>")
    cx_ = x + 14
    for k, lab in PSVC[pl]:
        cx_ += chip(cx_, CT + 76, lab, cls="ax-awc", node=k, icon=N[k]["icon"], hy=-18) + 6
    w = chip(x + 14, CT + 104, f"{len(AG[pl])} AIGP agents" if len(AG[pl]) > 1 else AG[pl][0][0], dr=f"ax-d-{pl}", hy=0)
    if pl == "bld":
        po.append(f'<path d="M{x + 14 + w} {CT + 117} h14" stroke="#0972d3" stroke-dasharray="3 3"/>')
        chip(x + 28 + w, CT + 104, "AWS Security Agent", cls="ax-awc", node="secagent", icon="secagent", hy=0)
    if pl == "ctl":
        bw = chip(x + 20 + w, CT + 104, "Budgets", cls="ax-awc", node="budgets", icon="budgets", hy=0)
        chip(x + 26 + w + bw, CT + 104, "Guardrails", cls="ax-awc", node="guardrails", icon="bedrock", hy=0)
    if pl == "exe":
        gw2 = chip(x + 20 + w, CT + 104, "Guardrails", cls="ax-awc", node="guardrails", icon="bedrock", hy=0)
        chip(x + 26 + w + gw2, CT + 104, "Budgets", cls="ax-awc", node="budgets", icon="budgets", hy=0)
cb, xb, xe = CX["ctl"] + CW, CX["bld"], CX["exe"]
pe("pe-bc", f"M{xb} {CT + 64} L{cb} {CT + 64}", "submit", ((cb + xb) / 2, CT + 58), "data", B3, C4)
cxm, exm = CX["ctl"] + CW / 2, CX["exe"] + CW / 2
pe("pe-ce", f"M{cxm} {CT} L{cxm} {CT - 8} Q{cxm} {CT - 14} {cxm + 6} {CT - 14} L{exm - 6} {CT - 14} Q{exm} {CT - 14} {exm} {CT - 8} L{exm} {CT}",
   "approved release", (600, CT - 19), "data", C5, X2)

# 3. Signed hub and spoke bundles: Build and Execution both verify them
BY, BH = CT + CH + 20, 46  # 20 px gaps: edge labels clear both borders
C7 = [x["n"] for x in S if x["title"].startswith("Set up a spoke")][0]
po.append(f'<g class="ax-pbox ax-bundle" data-dr="ax-d-bundle" data-steps="{C3} {C7} {X7}" tabindex="0" role="button" aria-label="Signed hub and spoke bundles: details">'
          f'<rect class="bx" x="16" y="{BY}" width="1168" height="{BH}" rx="8" fill="#fbf9fe" stroke="#6741ae" stroke-width="1.5" stroke-dasharray="6 4"/>'
          + t(150, BY + 20, "Signed hub and spoke bundles", "bxt", fill="#6741ae")
          + t(150, BY + 38, "Hub: universal. Spokes: one per LoB. Signed and versioned", "pf"))
hx, hy = 1010, BY + 23
for dx, dy in [(-70, -11), (-70, 11), (70, -11), (70, 11)]:
    po.append(f'<path d="M{hx} {hy} L{hx + dx} {hy + dy}" stroke="#6741ae" stroke-width="1"/>'
              f'<rect x="{hx + dx - 24}" y="{hy + dy - 9}" width="48" height="18" rx="9" fill="#fff" stroke="#6741ae" stroke-dasharray="3 2"/>'
              + t(hx + dx, hy + dy + 4, "LoB", "hbs", "middle"))
po.append(f'<circle cx="{hx}" cy="{hy}" r="20" fill="#f1ebfb" stroke="#6741ae" stroke-width="1.5"/>' + t(hx, hy + 4, "hub", "hbh", "middle") + "</g>")
pe("pe-pub", f"M{CX['ctl'] + 300} {CT + CH} L{CX['ctl'] + 300} {BY}", "publishes", (CX["ctl"] + 300 + 32, BY - 6), "data", C3, C7)
pe("pe-bv", f"M{CX['bld'] + 180} {BY} L{CX['bld'] + 180} {CT + CH}", "Build verifies", (CX["bld"] + 180 + 46, BY - 6), "data", B1, C3)

# 4. Execution: deployment gate → shared (once) and dedicated (per use case)
ES, EH = BY + BH + 20, 200
po.append(f'<g class="ax-grp ax-grp-exe"><rect x="16" y="{ES}" width="1168" height="{EH}" rx="10"/>'
          f'<text x="244" y="{ES + 18}">Execution: only what the bundles define</text></g>')
gx, gy, gw_, gh = 28, ES + 26, 196, 166
po.append(f'<g class="ax-pbox ax-gate" data-dr="ax-d-gate" data-steps="{X1} {X2}" tabindex="0" role="button" aria-label="Deployment gate: details">'
          f'<rect class="bx" x="{gx}" y="{gy}" width="{gw_}" height="{gh}" rx="8" fill="#fff" stroke="#9f4c08" stroke-width="2"/>'
          + t(gx + 12, gy + 20, "Deployment gate", "bxt", fill="#9f4c08")
          + "".join(t(gx + 12, gy + 40 + k * 15, l, "pf") for k, l in enumerate(WRAP("Checks every plan against the bundles; refuses any change.", 30)))  # noqa: E741
          + f'<rect x="{gx + 12}" y="{gy + 78}" width="{gw_ - 24}" height="22" rx="11" fill="#fff0f0" stroke="#d91515"/>'
          + t(gx + gw_ / 2, gy + 93, "Executor cannot deviate", "bxr", "middle")
          + t(gx + 12, gy + 128, "Approver is not the preparer", "pf") + "</g>")
pe("pe-ev", f"M{gx + 100} {BY + BH} L{gx + 100} {gy}", "Execution verifies", (gx + 100 + 58, ES - 6), "data", C3, X2)
SXL, SXW, DXL, DXW = 240, 476, 732, 440
po.append(f'<g class="ax-grp ax-grp-sub"><rect x="{SXL}" y="{gy}" width="{SXW}" height="{gh}" rx="8"/><text x="{SXL + 10}" y="{gy + 16}">Shared: once per hub or Region (E1)</text></g>')
po.append(f'<g class="ax-grp ax-grp-sub"><rect x="{DXL}" y="{gy}" width="{DXW}" height="{gh}" rx="8"/><text x="{DXL + 10}" y="{gy + 16}">Dedicated: per use case (E2)</text></g>')
r1, r2 = gy + 48, gy + 122  # label (y+37) clears the next row's ring (y-24) by >= 10 px
for i, (k, lab, sub) in enumerate([("gw", "Gateway", ""), ("req", "Request check", ""), ("pe", "Policy Engine", ""), ("resp", "Response check", "")]):
    pn("exe", k, SXL + 60 + i * 118, r1, lab, sub)
for i, (k, lab, sub) in enumerate([("registry", "Registry", ""), ("bedrock", "Models", ""), ("mcp", "Shared MCP", ""), ("custom", "Custom Lambdas", "")]):
    pn("exe", k, SXL + 60 + i * 118, r2, lab, sub)
for i, (k, lab, sub) in enumerate([("runtime", "Runtime", ""), ("memory", "Memory", ""), ("mclient", "Identity", ""), ("netfw", "Network", "")]):
    pn("exe", k, DXL + 55 + i * 110, r1, lab, sub)
for i, (k, lab, sub) in enumerate([("bsec", "Secrets", ""), ("ledger", "Budget", ""), ("corr", "Correlation", ""), ("obs", "Observations", "")]):
    pn("exe", k, DXL + 55 + i * 110, r2, lab, sub)
pe("pe-gsh", f"M{gx + gw_} {gy + 52} L{SXL} {gy + 52}", "", None, "data", X5, X2)
pe("pe-hook", f"M{DXL} {r1} L{SXL + SXW} {r1}", "", None, "data", X6, X4)

# 5. Observability plane (Execute); the Executor populates it (E4)
OY, OH = ES + EH + 20, 84
X9 = [x["n"] for x in S if x["title"].startswith("Populate the observability")][0]
O4 = [x["n"] for x in S if x["title"].startswith("Investigate with AWS DevOps")][0]
oc = PLANES["obv"]["color"]
po.append(f'<g class="ax-pbox" data-dr="ax-d-obv" data-lane="observe" tabindex="0" role="button" aria-label="Observability plane, Execute: open the journey">'
          f'<rect class="bx" x="16" y="{OY}" width="1168" height="{OH}" rx="10" fill="{SOFT["obv"]}" stroke="{oc}" stroke-width="1.5"/>'
          f'<path d="M16 {OY + 28} V{OY + 10} Q16 {OY} 26 {OY} H1174 Q1184 {OY} 1184 {OY + 10} V{OY + 28} Z" fill="{oc}"/>'
          + t(30, OY + 20, "Observability plane", "ph") + t(1170, OY + 20, "Execute: all use cases", "pr", "end")
          + t(30, OY + 46, count("obv"), "pcn") + t(30, OY + 62, "Platform view · Logs and traces · Cost", "pf")
          + t(30, OY + 77, "Quality · Human review · Findings", "pf") + "</g>")
for i, (lab, st_) in enumerate([("Platform-wide", "all use cases"), ("LoB filter", "per spoke"), ("Use-case filter", "per use case")]):
    x = 300 + i * 162
    po.append(f'<g class="ax-node ax-mini ax-scope" data-node="obs" data-planes="exe obv" tabindex="0" role="button" aria-label="Platform view, {E(lab)}: details">'
              f'<rect class="ring" x="{x}" y="{OY + 33}" width="156" height="44" rx="8"/><use href="#ax-i-cloudwatch" x="{x + 8}" y="{OY + 42}" width="26" height="26"/>'
              + t(x + 42, OY + 51, lab, "agn") + t(x + 42, OY + 68, st_, "pf") + "</g>")
_tw = chip(800, OY + 42, "Observability Triage agent", dr="ax-d-obv", hy=-9)  # side by side: the two chips no longer touch
po.append(f'<path d="M{800 + _tw} {OY + 55} h14" stroke="#0972d3" stroke-dasharray="3 3"/>')
chip(814 + _tw, OY + 42, "AWS DevOps Agent", cls="ax-awc", node="devops", icon="devops", hy=-9)
pe("pe-e4", f"M1100 {ES + EH} L1100 {OY}", "E4 populates", (1100 - 44, OY - 6), "data", X9, O4)

PH = OY + OH + 4

PCOUNT = {}
for _pl, _k, *_ in PN:
    PCOUNT[_k] = PCOUNT.get(_k, 0) + 1
for _pl, _k, *_ in PN:
    assert _pl in ("sh", "rel") or _pl in NODE_PLANES[_k], (_pl, _k)
pe_out = ['<g id="ax-pedges">']
for eid, path, lab, lp, cls, steps in PE:
    pe_out.append(f'<g class="ax-edge ax-e-{cls}" id="{eid}" data-steps="{steps}"><path class="ln" d="{path}" marker-end="url(#ax-ah)"/><path class="fl" d="{path}"/>')
    if lab:
        pe_out.append(f'<text class="ax-elabel" x="{lp[0]}" y="{lp[1]}">{E(lab)}</text>')
    pe_out.append("</g>")
pe_out.append('</g><g id="ax-pnodes">')
for pl, key, x, y, lab, sub in PN:
    n = N[key]
    dash = " is-dashed" if n["dashed"] else ""
    pe_out.append(f'<g class="ax-node ax-pn{dash}" id="ax-pn-{pl}-{key}" data-node="{key}" data-pl="{pl}" data-planes="{" ".join(NODE_PLANES[key])}" tabindex="0" role="button" aria-label="{E(lab)}, {E(sub)}: details">'
                  f'<rect class="ring" x="{x - 24}" y="{y - 24}" width="48" height="48" rx="9"/>'
                  f'<use class="ico" href="#ax-i-{n["icon"]}" x="{x - 18}" y="{y - 18}" width="36" height="36"/>'
                  f'<text x="{x}" y="{y + 37}">{E(lab)}</text>' + (f'<text class="sub" x="{x}" y="{y + 50}">{E(sub)}</text>' if sub else "") + "</g>")
pe_out.append("</g>")
psvg = (f'<svg viewBox="0 0 {W2} {PH}" role="group" aria-label="AIGP by plane: Admin, the Control, Build and Execution planes, the signed hub and spoke bundles, '
        f'the shared and dedicated Execution services, and the Observability plane" id="ax-pref">' + "".join(po) + "".join(pe_out) + "</svg>")


# ---------------------------------------------------------------- drawers (layer 3)
def gap_links(gs):
    return " ".join(f'<a href="#gap-{g}">Gap {g}</a>' for g in gs)


def plane_drawer(pl):
    P = PLANES[pl]
    out = [f'<div class="drawer-src ax-dr" id="ax-d-{pl}" data-title="{E(P["name"])}" hidden>', f'<p class="ax-dl">{E(P["role"])}</p>']
    groups = []
    for r in FN[pl]:
        if not groups or groups[-1][0] != r[0]:
            groups.append((r[0], []))
        groups[-1][1].append(r)
    for j, rows in groups:
        out.append(f'<h4>{E(j + ". " + JN[j]) if j else "Journey"}</h4><ol class="ax-fl">')
        for _, ti, st, does, svc, today in rows:
            out.append(f'<li><b>{E(ti)}</b><br>{E(does)}<br><small><b>AWS:</b> {E(svc)}</small></li>')
        out.append("</ol>")
    for name, does, conn, never in AG.get(pl, []):
        out.append(f'<p class="ax-agl"><b>{E(name)} (AIGP agent)</b><br>{E(does)}<br><small><b>Connects to:</b> {E(conn)}. <b>Never:</b> {E(never)}. It proposes; humans and gates decide.<br><b>Built:</b> demo, inside the Console API (Strands, direct tools, read-only role); prod, on AgentCore Runtime through the Gateway (v28).</small></p>')
    out.append(f'<p class="ax-agl"><b>{E(ASST[pl])} (AIGP agent)</b><br>The Assistant in this persona\'s menu: answers questions about each plane (config, use case, setup, dashboards), scoped to the user\'s persona and scopes.<br><b>Reads (read only):</b> Console state, Manifest bucket, Observations, the signed hub and spoke bundles (AWS AppConfig), AWS Agent Registry.<br><small><b>Never:</b> act. It proposes changes; the persona applies them.</small></p>')
    out.append(f'<h4>In the Console</h4><p><small><b>Menu:</b> {E(P["ws"])}<br><b>Code:</b> <code>{E(P["code"])}</code></small></p>')
    out.append(f'<p class="ax-da"><button type="button" class="ax-btn" data-ax-lane="{LANE_OF[pl]}">Walk these steps on the diagram</button> '
               f'<a href="#personas/{PID[pl]}">Open in Personas →</a></p></div>')
    return "".join(out)


def node_drawer(k):
    n = N[k]
    st = [s for s in S if k in s["nodes"]]
    rows = [("Template", f'<code>{E(n["tpl"])}</code>'), ("Resources", E(n["res"])), ("Demo vs production", E(n["dp"]))]
    if n["note"]:
        rows.append(("Note", E(n["note"])))
    rows.append(("Evidence", f'<code>{E(n["ev"])}</code>'))
    steps = "".join(f'<button type="button" class="ax-sn" data-ax-lane="all" data-ax-step="{s["n"]}" aria-label="Walk step {s["n"]}: {E(s["title"])}">{s["n"]}</button>' for s in st)
    tag = ' <span class="ax-tagd">optional, adopter or SDK</span>' if n["dashed"] else ""
    return (f'<div class="drawer-src ax-dr" id="ax-d-n-{k}" data-title="{E(n["label"])}" hidden><p class="ax-dl">{E(n["what"])}{tag}</p><dl class="ax-dd">'
            + "".join(f"<dt>{a}</dt><dd>{b}</dd>" for a, b in rows) + "</dl>"
            + (f'<p class="ax-dk">Used in steps</p><p class="ax-sns">{steps}</p>' if steps else "") + "</div>")


BUNDLE = ('<div class="drawer-src ax-dr" id="ax-d-bundle" data-title="Signed hub and spoke bundles" hidden>'
          '<p class="ax-dl">The hub is the enterprise: the Platform Controller defines the universal controls and the approved catalog (C1). '
          'A spoke is a line of business or department: a Cognito group with a Console-enforced scope. Each has many use cases and adds only controls that don\'t contradict the hub (C2).</p>'
          '<ul><li><b>Hub bundle:</b> universal controls and catalog.</li><li><b>Spoke bundle:</b> one per LoB, referencing the hub version it extends.</li>'
          '<li>Both are signed with KMS and versioned (S3, served by AppConfig).</li>'
          '<li><b>Build and Execution both read and verify them.</b> Build is gated on them; Execution deploys and enforces them, and its deployment gate checks every plan against them.</li></ul>'
          f'<p class="ax-da"><button type="button" class="ax-btn" data-ax-lane="all" data-ax-step="{C3}">Walk: publish the hub bundle</button> '
          f'<button type="button" class="ax-btn" data-ax-lane="all" data-ax-step="{C7}">Walk: set up a spoke</button></p></div>')
GATE = ('<div class="drawer-src ax-dr" id="ax-d-gate" data-title="Deployment gate" hidden>'
        '<p class="ax-dl">Execution is bound by the bundles and cannot deviate. The gate checks every plan against the hub and spoke bundles and refuses any addition, change or omission. '
        'The approver is not the preparer. The Executor never changes policies, catalogs or limits.</p>'
        '<p>Only a Control-approved release passes. The approval is signed with the approval KMS key, in demo and production.</p>'
        f'<p class="ax-da"><button type="button" class="ax-btn" data-ax-lane="all" data-ax-step="{X2}">Walk: approve at the gate</button></p></div>')
READ = ('<div class="drawer-src ax-dr" id="ax-d-read" data-title="How to read this view" hidden>'
        '<p class="ax-dl">This is the target design from the owner-approved persona journeys. What exists today and what is missing is in <a href="#gaps/scoreboard">Gaps</a>.</p>'
        '<ul><li><b>By plane:</b> the Admin runs the Console outside the planes. Each column is one plane and its persona, with a count of its journey steps. Select a plane for its steps.</li>'
        '<li>The signed hub and spoke bundles come from Control. Build and Execution both verify them.</li>'
        '<li>Execution shows what the Executor deploys: the deployment gate, the shared services (once per hub or Region) and the dedicated services (per use case).</li>'
        '<li>The Observability plane is platform-wide: Execute sees all use cases, with LoB and use-case filters. Execute populates it and reads it.</li>'
        '<li>AIGP agents only propose. AWS DevOps Agent and AWS Security Agent are AWS agents AIGP connects to.</li>'
        '<li>Dashed tile: SDK-only, adopter-provisioned or optional.</li>'
        '<li><b>On AWS:</b> the services by account and Region, from the templates, the code and the persona journeys.</li>'
        '<li><b>Walk the steps:</b> pick a lane and step through it; the diagram lights the services each step uses.</li></ul></div>')
PLNOTE = ('<div class="drawer-src ax-dr" id="ax-d-planes" data-title="Two meanings of “plane”" hidden>'
          '<p class="ax-dl">Control, Build and Execution are Console workspaces inside the Console API. In the SDK, the package <code>control_plane</code> is the Gateway, Registry and Routing. '
          'Evaluations belong to Governance. The Observability plane is the set of views Execute reads.</p></div>')
drawers = "".join(plane_drawer(pl) for pl in FN) + "".join(node_drawer(k) for k in N) + BUNDLE + GATE + READ + PLNOTE

steps_json = S

CSS = """
.ax-view .ax-tools{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin:0 0 12px}
.ax-seg{display:inline-flex;border:1px solid var(--bd);border-radius:8px;overflow:hidden}
.ax-seg button{all:unset;cursor:pointer;padding:6px 14px;font-size:13px;color:var(--tx)}
.ax-hit{display:none}
.ax-seg button[aria-pressed=true]{background:#232f3e;color:#fff;font-weight:600}
.ax-btn{all:unset;box-sizing:border-box;cursor:pointer;padding:6px 12px;border-radius:8px;border:1px solid var(--bd);font-size:13px;color:var(--tx);background:#fff}
.ax-btn:hover{border-color:#0972d3}.ax-btn.pri{background:#0972d3;border-color:#0972d3;color:#fff;font-weight:600}.ax-btn:disabled{opacity:.4;cursor:default}
.ax-lnk{all:unset;cursor:pointer;color:#0972d3;font-size:13px;margin-left:auto}.ax-lnk:hover{text-decoration:underline}
.ax-seg button:focus-visible,.ax-btn:focus-visible,.ax-lnk:focus-visible,.ax-walk select:focus-visible{outline:2px solid #0972d3;outline-offset:2px}
.ax-walk{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:8px 10px;border:1px solid var(--bd);border-radius:8px;background:#fff;margin:0 0 10px}
.ax-walk[hidden]{display:none}
.ax-walk select{font:inherit;font-size:13px;padding:5px 8px;border:1px solid var(--bd);border-radius:6px;background:#fff}
.ax-walk .of{font-size:13px;color:var(--mu);font-variant-numeric:tabular-nums;min-width:90px}
.ax-now{display:grid;grid-template-columns:30px minmax(0,1fr);gap:2px 12px;padding:10px 12px;border:1px solid #0972d3;border-radius:8px;background:#f8fbfe;margin:0 0 10px;font-size:13.5px}
.ax-now[hidden]{display:none}
.ax-now>*:not(.n){grid-column:2}.ax-now .n{grid-row:1/span 4;display:grid;place-items:center;width:28px;height:28px;border-radius:14px;background:#0972d3;color:#fff;font-weight:700;font-size:13px}
.ax-now h3{font-size:15px;margin:0}.ax-now p{margin:0;max-width:95ch}
.ax-now ul{margin:2px 0 0;padding-left:18px;font-size:13px}.ax-now .by{font-size:12px;color:var(--mu)}
.ax-scroll{overflow:auto;border:1px solid var(--bd);border-radius:8px;position:relative;background:#fff}
@media (max-width:760px){.ax-scroll,.ax-rg .tw,.ax-rg .ax-steps{-webkit-mask-image:linear-gradient(90deg,#000 calc(100% - 28px),#0000);mask-image:linear-gradient(90deg,#000 calc(100% - 28px),#0000);padding-right:28px}}  /* scroll cue: fade at the clipped edge */
.ax-scroll>svg{display:block;width:100%;height:auto;min-width:1100px}
.ax-cue{display:none;margin:0 0 4px;font-size:12px;color:var(--mu);text-align:right}@media (max-width:760px){.ax-cue{display:block}#ax-pscroll>svg{min-width:1200px}}  /* phones: By plane at natural size, scroll sideways */
#ax-scroll{max-height:600px}#ax-scroll>svg{width:1560px;max-width:none}
.ax-grp rect{fill:none;stroke-width:1.5}.ax-grp text{font-size:13px;font-weight:600;fill:#232f3e}
.ax-grp-cloud>rect{stroke:#232f3e}
.ax-grp-account>rect{stroke:#e7157b}.ax-grp-account text{fill:#b0105d}
.ax-grp-region>rect{stroke:#00a4a6;stroke-dasharray:6 4}.ax-grp-region text{fill:#007a7c}
.ax-grp-vpc>rect{stroke:#8c4fff;stroke-dasharray:6 4;fill:rgba(140,79,255,.03)}.ax-grp-vpc text{fill:#6b2fd6}
.ax-grp-svc>rect{stroke:#7d8998;stroke-dasharray:4 4}.ax-grp-svc text{fill:#545b64;font-weight:500;font-size:12px}
.ax-grp-gw>rect{stroke:#e7157b;stroke-dasharray:6 4;fill:rgba(231,21,123,.02)}.ax-grp-gw text{fill:#b0105d;font-size:12px}
.ax-grp-sub>rect{stroke:#c6ccd2;fill:rgba(35,47,62,.025)}.ax-grp-sub text{fill:#5f6b7a;font-weight:500;font-size:11px}
.ax-grp-tgt>rect{stroke:#0972d3;stroke-dasharray:6 4;fill:rgba(9,114,211,.025)}.ax-grp-tgt text{fill:#034b8c;font-weight:600;font-size:12px}
.ax-grp-adopter>rect{stroke:#7d8998;stroke-dasharray:2 4;fill:#fafafa}.ax-grp-adopter text{fill:#545b64;font-weight:500;font-size:12px}
.ax-grp-exe>rect{fill:#fffcf8;stroke:#9f4c08;stroke-dasharray:6 4}.ax-grp-exe text{fill:#9f4c08;font-size:13px;font-weight:700}
.ax-edge path{fill:none;stroke-linecap:round;stroke-linejoin:round}
.ax-edge .ln{stroke:#8d99a8;stroke-width:1.5;transition:stroke .24s,stroke-width .24s,opacity .24s}
.ax-e-state .ln{stroke-dasharray:4 3}.ax-e-gap .ln{stroke:#d91515;stroke-dasharray:6 4}.ax-e-gap .ax-elabel{fill:#a50e0e}
.ax-e-target .ln{stroke:#0972d3;stroke-dasharray:6 4}.ax-e-target .ax-elabel{fill:#034b8c;font-weight:600}
.ax-e-plane .ln{stroke:#161d26;stroke-width:2}.ax-e-plane .ax-elabel{font-weight:700;fill:#161d26}
.ax-edge .fl{stroke:#fff;stroke-width:2;opacity:0}
.ah{fill:#8d99a8}
.ax-elabel{font-size:11px;fill:#545b64;text-anchor:middle;paint-order:stroke;stroke:#fff;stroke-width:4px;stroke-linejoin:round}
.ax-edge.lit .ln{stroke:#0972d3;stroke-width:2.6}.ax-edge.lit .ax-elabel{fill:#034b8c;font-weight:600}
@media (prefers-reduced-motion:no-preference){.ax-edge.lit:not(.ax-e-state) .fl{opacity:.95;stroke-dasharray:1 13;animation:axflow 1.1s linear infinite}@keyframes axflow{to{stroke-dashoffset:-14}}}
.ax-node{cursor:pointer;outline:none;transition:opacity .24s}
.ax-node text{font-size:12px;font-weight:600;fill:#161d26;text-anchor:middle;paint-order:stroke;stroke:#fff;stroke-width:4px;stroke-linejoin:round}
.ax-node text.sub{font-weight:400;font-size:10.5px;fill:#545b64}
.ax-node .ring{fill:#fff;stroke:transparent;stroke-width:2;transition:stroke .24s,fill .24s}
.ax-node.is-dashed .ring{stroke:#a8b0ba;stroke-dasharray:3 3}
.ax-node:hover .ring,.ax-pbox:hover .bx{stroke:#0972d3;fill:#f2f8fd}
.ax-node:focus-visible .ring,.ax-pbox:focus-visible .bx,.ax-agc:focus-visible rect{stroke:#161d26;stroke-width:2.5}
.ax-node.lit .ring,.ax-pbox.lit .bx{stroke:#0972d3;stroke-width:3;fill:#eaf2fc}
.ax-root.ax-stepping .ax-node:not(.lit),.ax-root.ax-stepping .ax-edge:not(.lit){opacity:.3}
.ax-pb text{font-size:8px;font-weight:700;fill:#fff;text-anchor:middle;stroke:none}
.ax-pbox{cursor:pointer;outline:none}.ax-pbox .bx{transition:stroke .2s,fill .2s}

#ax-pref .ph{font-size:15px;font-weight:700;fill:#fff}#ax-pref .ph2{font-size:14px;font-weight:700;fill:#161d26}
#ax-pref .pr{font-size:12px;font-weight:600;fill:#fff}#ax-pref .pl{font-size:11px;font-weight:700;fill:#fff;text-anchor:middle}
#ax-pref .pws{font-size:12.5px;font-weight:700}#ax-pref .pf{font-size:11.5px;fill:#414d5c}#ax-pref .pcn{font-size:12.5px;font-weight:600;fill:#161d26}
#ax-pref .bxt{font-size:13px;font-weight:700}#ax-pref .bxr{font-size:11.5px;font-weight:700;fill:#a50e0e}
#ax-pref .hbh{font-size:12px;font-weight:700;fill:#6741ae}#ax-pref .hbs{font-size:10px;fill:#414d5c}
#ax-pref .agn{font-size:11.5px;font-weight:600;fill:#161d26;text-anchor:start;stroke:none}
.ax-agc{cursor:pointer;outline:none}.ax-agc rect{fill:#fff;stroke:#0972d3;stroke-dasharray:4 3}.ax-agc:hover rect{fill:#f2f8fd}
.ax-awc .ring{fill:#fff;stroke:#232f3e}.ax-awc.ax-mini:not(.is-dashed) .ring{stroke:#8c96a1;stroke-width:1}.ax-mini text{text-anchor:start;stroke:none}
.ax-scope .ring{fill:#fff;stroke:#2c5d8f;stroke-dasharray:4 3}
.ax-legend{display:flex;flex-wrap:wrap;gap:6px 22px;margin-top:10px;font-size:12px;color:var(--mu);align-items:center}
.ax-legend svg{width:36px;height:12px;vertical-align:-1px;margin-right:6px;overflow:visible}
.ax-dr .ax-dl{font-size:14px;margin:0 0 10px}.ax-dr h4{font-size:14px;margin:14px 0 4px}.ax-dr small{color:var(--mu)}
.ax-fl{margin:0;padding-left:20px;font-size:13px;display:grid;gap:6px}.ax-st{font-size:11px;color:var(--mu)}
.ax-agl{font-size:13px;border:1px dashed #0972d3;border-radius:8px;padding:6px 10px;margin:8px 0}
.ax-dd{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;font-size:13px;margin:0}.ax-dd dt{color:var(--mu);font-size:12px}.ax-dd dd{margin:0}
.ax-dk{font-size:12px;color:var(--mu);margin:12px 0 2px}.ax-sns{display:flex;flex-wrap:wrap;gap:4px;margin:0}
.ax-sn{all:unset;cursor:pointer;width:24px;height:24px;border-radius:12px;background:#232f3e;color:#fff;font-size:11px;font-weight:700;display:grid;place-items:center}
.ax-sn:focus-visible{outline:2px solid #0972d3;outline-offset:2px}
.ax-tagd{display:inline-block;font-size:11px;border:1px dashed #879596;border-radius:4px;padding:0 5px;color:var(--mu)}
.ax-da{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:14px 0 0}.ax-dg a{margin-right:8px}
.drawer-src.ax-fb{position:fixed;top:0;right:0;bottom:0;width:min(480px,100vw);overflow:auto;z-index:60;background:#fff;padding:44px 20px 20px;box-shadow:-8px 0 30px rgba(17,24,39,.18)}
.ax-fbx{all:unset;cursor:pointer;position:absolute;top:8px;right:10px;width:30px;height:30px;border-radius:15px;display:grid;place-items:center;font-size:20px}
.ax-fbh{position:absolute;top:12px;left:20px;font-weight:700;font-size:15px;margin:0}
@media print{.ax-tools,.ax-walk{display:none}.ax-panel[hidden]{display:block!important}.ax-node,.ax-edge{opacity:1!important}#ax-scroll{max-height:none}}
"""

REF_CSS = """
.ax-rg{border-top:1px solid var(--bd);padding:8px 0}.ax-rg>summary{cursor:pointer;font-weight:600;font-size:14px}
.ax-rg .tw,.ax-rg .ax-steps{margin-top:8px;overflow-x:auto;background:#fff}.ax-steps table{min-width:760px}
.ax-steps td b{display:block}.ax-num{all:unset;cursor:pointer;display:grid;place-items:center;width:24px;height:24px;border-radius:12px;background:#232f3e;color:#fff;font-size:12px;font-weight:700}
.ax-num:focus-visible{outline:2px solid #0972d3;outline-offset:2px}
.ax-steps .ln{display:inline-block;font-size:11px;border:1px solid var(--bd);border-radius:10px;padding:0 6px;margin:1px 2px 1px 0;color:var(--mu);white-space:nowrap}
@media print{.ax-rg{display:block}}
/* Phone tap targets (40 px or more); last so it wins over the all:unset rules above. */
@media (max-width:700px){.ax-seg button,.ax-btn{box-sizing:border-box;min-height:40px;display:inline-flex;align-items:center}.ax-lnk{padding:10px 0;margin-top:6px}#ax-pref .ax-hit{display:inline;fill:transparent;stroke:none}}
"""

JS = r"""
(function(){
  var root=document.getElementById('ax-root'); if(!root) return;
  var $=function(s){return document.getElementById(s);};
  var STEPS=JSON.parse($('ax-steps-data').textContent), LN=JSON.parse($('ax-lanes-data').textContent);
  var lane='all', idx=-1, timer=null, view='plane';
  var now=$('ax-now'), of=$('ax-of'), back=$('ax-back'), next=$('ax-next'), play=$('ax-play'), sel=$('ax-lane'), walk=$('ax-walk'), wbtn=$('ax-walkb');
  var panels={plane:$('ax-p-p'),aws:$('ax-p-d')};
  var lits=[].slice.call(root.querySelectorAll('.ax-node,.ax-edge,.ax-pbox'));
  function esc(s){return String(s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
  function laneSteps(){return STEPS.filter(function(s){return lane==='all'||s.lanes.indexOf(lane)>=0;});}
  function setView(v){view=v; [].forEach.call(root.querySelectorAll('[data-view-btn]'),function(b){b.setAttribute('aria-pressed',b.dataset.viewBtn===v?'true':'false');});
    panels.plane.hidden=v!=='plane'; panels.aws.hidden=v!=='aws';}
  function isLit(g,s){var st=(g.dataset.steps||'').split(' ').filter(Boolean).map(Number);
    return st.indexOf(s.n)>=0||(!!g.dataset.node&&s.nodes.indexOf(g.dataset.node)>=0)||(!!g.dataset.lane&&s.lanes.indexOf(g.dataset.lane)>=0);}
  function render(){
    var ls=laneSteps(), s=ls[idx];
    root.classList.toggle('ax-stepping',!!s);
    lits.forEach(function(g){g.classList.toggle('lit',!!s&&isLit(g,s));});
    if(s&&!panels[view].querySelector('.lit')){var o=view==='plane'?'aws':'plane'; if(panels[o].querySelector('.lit')) setView(o);}
    if(s&&view==='aws'){var g=panels.aws.querySelector('.ax-node.lit'),sc=$('ax-scroll'); if(g&&sc){var r=g.getBoundingClientRect(),w=sc.getBoundingClientRect(); sc.scrollTo({left:sc.scrollLeft+r.left-w.left-w.width/2,top:sc.scrollTop+r.top-w.top-w.height/2,behavior:'smooth'});}}
    now.hidden=!s;
    if(s) now.innerHTML='<span class="n">'+s.n+'</span><h3>'+esc(s.title)+'</h3><p>'+esc(s.say)+'</p>'+(s.pts.length?'<ul>'+s.pts.map(function(p){return '<li>'+esc(p)+'</li>';}).join('')+'</ul>':'')+'<p class="by">Done by: '+esc(s.by)+'</p>';
    of.textContent=s?'Step '+(idx+1)+' of '+ls.length:ls.length+' steps';
    next.textContent=!s?'Start':idx===ls.length-1?'Finish':'Next'; back.disabled=!s;
  }
  function go(i){var ls=laneSteps(); idx=Math.max(-1,Math.min(i,ls.length-1)); render();}
  function stop(){if(timer){clearInterval(timer);timer=null;play.textContent='Play';play.setAttribute('aria-pressed','false');}}
  function openWalk(o){walk.hidden=!o; wbtn.setAttribute('aria-expanded',o?'true':'false'); if(!o){stop();go(-1);}}
  wbtn.addEventListener('click',function(){openWalk(walk.hidden);});
  next.addEventListener('click',function(){var ls=laneSteps(); if(idx===ls.length-1){stop();go(-1);} else go(idx+1);});
  back.addEventListener('click',function(){stop();go(idx-1);});
  play.addEventListener('click',function(){
    if(timer){stop();return;}
    play.textContent='Pause'; play.setAttribute('aria-pressed','true');
    if(idx<0) go(0);
    timer=setInterval(function(){var ls=laneSteps(); if(idx>=ls.length-1){stop();} else go(idx+1);},3200);
  });
  sel.addEventListener('change',function(){stop(); lane=sel.value; go(-1);});
  [].forEach.call(root.querySelectorAll('[data-view-btn]'),function(b){b.addEventListener('click',function(){setView(b.dataset.viewBtn);});});
  // Layer 3: the shell drawer (AIGP.drawer); a minimal local panel until the shell provides it.
  var fb=null, fbFrom=null;
  function fbClose(){if(!fb)return; fb.classList.remove('ax-fb'); fb.hidden=true; var x=fb.querySelector('.ax-fbx'),h=fb.querySelector('.ax-fbh'); if(x)x.remove(); if(h)h.remove(); fb=null; if(fbFrom)fbFrom.focus();}
  function openD(id,from){
    if(window.AIGP&&AIGP.drawer){AIGP.drawer.open(id);return;}
    fbClose(); var d=$(id); if(!d) return; fb=d; fbFrom=from||document.activeElement;
    d.hidden=false; d.classList.add('ax-fb');
    d.insertAdjacentHTML('afterbegin','<p class="ax-fbh">'+esc(d.dataset.title||'')+'</p><button type="button" class="ax-fbx" aria-label="Close">×</button>');
    d.querySelector('.ax-fbx').addEventListener('click',fbClose); d.querySelector('.ax-fbx').focus();
  }
  document.addEventListener('keydown',function(e){if(e.key==='Escape') fbClose();});
  document.addEventListener('click',function(e){var b=e.target.closest('[data-drawer]'); if(b&&!(window.AIGP&&AIGP.drawer)&&$(b.dataset.drawer)&&$(b.dataset.drawer).classList.contains('ax-dr')){e.preventDefault(); openD(b.dataset.drawer,b);}});
  function act(g){
    if(g.dataset.node) openD('ax-d-n-'+g.dataset.node,g);
    else if(g.dataset.dr) openD(g.dataset.dr,g);
    else if(g.dataset.go) setView(g.dataset.go);
  }
  [].forEach.call(root.querySelectorAll('.ax-node,[data-dr],[data-go]'),function(g){
    g.addEventListener('click',function(e){e.stopPropagation(); act(g);});
    g.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault(); act(g);}});
  });
  document.addEventListener('keydown',function(e){
    if(walk.hidden||!root.offsetParent||e.target.closest('input,textarea,select,[role=tab],.drawer-src,#aigp-drawer')) return;
    if(e.key==='ArrowRight'&&!e.target.closest('.ax-node')) next.click();
    else if(e.key==='ArrowLeft'&&!e.target.closest('.ax-node')&&!back.disabled) back.click();
  });
  window.axGo=function(l,n){stop(); fbClose(); if(window.AIGP&&AIGP.drawer&&AIGP.drawer.close) AIGP.drawer.close();
    if(!LN[l]) l='all'; lane=l; sel.value=l; openWalk(true); go(n?n-1:-1);
    setTimeout(function(){root.scrollIntoView({block:'start'});},0);};
  setView('plane'); render();
})();
"""


def tr(s):
    lanes = "".join(f'<span class="ln">{E(dict(LANES)[l])}</span>' for l in s["lanes"])  # noqa: E741
    pts = "".join(f"<li>{E(p)}</li>" for p in s["pts"])
    return (f'<tr data-n="{s["n"]}"><td><button type="button" class="ax-num" data-ax-lane="all" data-ax-step="{s["n"]}" aria-label="Walk step {s["n"]} on the diagram">{s["n"]}</button></td>'
            f'<td><b>{E(s["title"])}</b>{E(s["say"])}{"<ul>" + pts + "</ul>" if pts else ""}</td><td>{E(s["by"])}</td><td>{lanes}</td></tr>')


opts = "".join(f'<option value="{k}">{E(v)}</option>' for k, v in LANES)
legend = (
    '<div class="ax-legend" aria-label="Legend">'
    '<span><svg viewBox="0 0 36 12"><path d="M2 6 H34" stroke="#8d99a8" stroke-width="1.6"/></svg>Request or data flow</span>'
    '<span><svg viewBox="0 0 36 12"><path d="M2 6 H34" stroke="#8d99a8" stroke-width="1.6" stroke-dasharray="4 3"/></svg>Reads and writes state</span>'
    '<span><svg viewBox="0 0 36 12"><rect x="10" y="0" width="16" height="12" rx="3" fill="none" stroke="#a8b0ba" stroke-dasharray="3 3"/></svg>Optional, adopter or SDK</span>'
    '<span><svg viewBox="0 0 44 14"><circle cx="7" cy="7" r="6.5" fill="#6741ae"/><circle cx="22" cy="7" r="6.5" fill="#006b70"/><circle cx="37" cy="7" r="6.5" fill="#9f4c08"/></svg>Plane badges: Control, Build, Execution</span>'
    "</div>"
)

frag = f"""<div class="view ax-root" data-view="architecture" id="ax-root"><h2>Architecture</h2>
<p class="lede">Control defines; Build and Execution verify the signed bundles; Execute watches.</p>
<div class="ax-tools">
<span class="ax-seg" role="group" aria-label="View"><button type="button" data-view-btn="plane" aria-pressed="true">By plane</button><button type="button" data-view-btn="aws" aria-pressed="false">On AWS</button></span>
<button type="button" class="ax-btn" id="ax-walkb" aria-expanded="false" aria-controls="ax-walk">Walk the steps ▾</button>
<button type="button" class="ax-lnk" data-drawer="ax-d-read">How to read this view</button>
</div>
<div class="ax-walk" id="ax-walk" role="group" aria-label="Walk the steps" hidden>
<label for="ax-lane" class="ax-st">Lane</label><select id="ax-lane">{opts}</select>
<button type="button" class="ax-btn" id="ax-back">Back</button><button type="button" class="ax-btn pri" id="ax-next">Start</button>
<button type="button" class="ax-btn" id="ax-play" aria-pressed="false">Play</button><span class="of" id="ax-of" aria-live="polite"></span>
</div>
<div class="ax-now" id="ax-now" aria-live="polite" hidden></div>
<figure class="ax-fig" id="ax-fig" style="margin:0">
{defs_svg}
<div class="ax-panel" id="ax-p-p"><p class="ax-cue" aria-hidden="true">Scroll sideways →</p><div class="ax-scroll" id="ax-pscroll">{psvg}</div></div>
<div class="ax-panel" id="ax-p-d" hidden>
<p class="ax-cue" aria-hidden="true">Scroll sideways →</p><div class="ax-scroll" id="ax-scroll">{svg}</div>
{legend}
<p class="cap">From templates and code, not a live account. Icons: AWS Architecture Icons.</p>
</div>
</figure>
{drawers}
<script type="application/json" id="ax-steps-data">{json.dumps(steps_json, ensure_ascii=False)}</script>
<script type="application/json" id="ax-lanes-data">{json.dumps(dict(LANES), ensure_ascii=False)}</script>
<style>{CSS}</style><script>{JS}</script></div>"""

# How › Reference: every step and the reference tables, one collapsed group each (arch.py writes the tables).
old = (Path(__file__).resolve().parent / "build" / "arch.html").read_text(encoding="utf-8")
tables = re.findall(r'<div class="tw"><table.*?</table></div>', old, re.S)
corr = re.search(r'<details class="old">.*?</details>', old, re.S).group(0)
def _rng(l):  # noqa: E741
    return f'{min(x["n"] for x in S if l in x["lanes"])}–{max(x["n"] for x in S if l in x["lanes"])}'
assert f"Console user</b> (steps {_rng('console')})" in old and f"Governed request</b> (steps {_rng('governed')})" in old, "arch.py step ranges are stale"
groups = "".join(f'<details class="ax-rg"><summary>{re.search(r"<caption>(.*?)</caption>", tb, re.S).group(1)}</summary>{tb}</details>' for tb in tables)
ref = (f'<div class="view ax-ref" data-view="reference" id="ax-refview"><h2>Reference</h2>'
       f'<p class="lede">Every architecture step, persona, template and path, from the code and the persona journeys.</p>'
       f'<details class="ax-rg" id="ax-p-s"><summary>All {len(S)} steps</summary><div class="ax-steps"><table><caption>Select a number to walk that step on the Architecture diagram.</caption>'
       f'<thead><tr><th scope="col">Step</th><th scope="col">What happens</th><th scope="col">Done by</th><th scope="col">Lanes</th></tr></thead>'
       f'<tbody id="ax-step-rows">{"".join(tr(s) for s in S)}</tbody></table></div></details>'
       f'<div id="ax-p-r">{groups}</div><style>{REF_CSS}</style></div>')
Path(sys.argv[1]).write_text(frag, encoding="utf-8")
refp = Path(__file__).resolve().parent / "tabs" / "arch-ref.html"  # build.py loads it for How › Reference
refp.write_text(ref, encoding="utf-8")
print("wrote", sys.argv[1], len(frag), "and", refp, len(ref), "steps", len(S), "nodes", len(N), "edges", len(EDGES))
