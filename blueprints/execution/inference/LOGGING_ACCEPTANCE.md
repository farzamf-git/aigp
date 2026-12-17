# Endpoint logging and delivery acceptance

R02 certifies one selected inference path. Record its account, Region, exact
endpoint, API, model/profile, running source/package digests, route and
correlation contract before choosing a logging mechanism. A configured
destination does not prove delivery, and another endpoint's logs cannot attest
the selected path.

## Select the provider plane

The following provider behavior was checked against AWS documentation on
27 October 2026. Recheck the selected API's current support before deployment.

| Selected path | Available evidence | Required boundary |
| --- | --- | --- |
| Bedrock Runtime | Model invocation logging to CloudWatch Logs/S3; Runtime metrics and CloudTrail; content-free host instrumentation | Invocation logging covers supported Runtime calls, including Converse/ConverseStream, InvokeModel/InvokeModelWithResponseStream and Runtime OpenAI-compatible Responses/Chat Completions. Account/Region logging is disabled by default |
| Bedrock Mantle | `AWS/BedrockMantle` metrics and explicitly configured host instrumentation | Runtime model invocation logging does not capture Mantle calls; do not report a Runtime destination as Mantle delivery proof |
| AgentCore Gateway inference target | Exact Gateway log/trace delivery source, destination and delivery join; target-provider evidence and content-free host instrumentation | Match the source's actual resource ARN and delivery configuration, rather than guessing a log-group name; independently join Gateway and selected model outcomes |
| Non-LLM Gateway tool | Gateway, Lambda and tool/accounting observations | Tool execution does not establish model inference logging coverage |

Primary references:

- [Bedrock model invocation logging](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html)
- [Bedrock Runtime monitoring](https://docs.aws.amazon.com/bedrock/latest/userguide/monitoring.html)
- [Bedrock Mantle metrics](https://docs.aws.amazon.com/bedrock/latest/userguide/monitoring-mantle-metrics.html)
- [AgentCore observability configuration](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html)

## Privacy and configuration recipe

1. Prefer content-free records: opaque request/journey reference, selected
   endpoint/API/model, admitted/dispatch/outcome timestamps, provider request
   reference, bounded outcome, token units and exporter status. Keep prompts,
   outputs, tool payloads, credentials and raw principal identifiers out of
   generic telemetry.
2. Read current native logging configuration. For Bedrock Runtime use
   `GetModelInvocationLoggingConfiguration` in the selected account/Region.
   Its invocation logging can collect full requests and responses; enabling it
   requires an explicit content/privacy decision and affects supported calls in
   that account/Region. Do not enable it automatically to fill a coverage gap.
3. If native content logging is selected, review same-account/Region
   destinations, exact writer/read permissions, encryption, retention,
   redaction/data protection and any S3 handling of image/document data.
   Deleting logging configuration is separate from destination retention.
4. For Gateway, read the real delivery source, destination and delivery records
   and join the selected resource ARN. Inspect exact configured log groups and
   trace destination. A saturated or incomplete inventory page cannot prove
   source absence.
5. Check the deployed host's instrumentation/exporter setup and flush behavior.
   SDK instrumentation alone does not install an exporter. Preserve original
   request deadlines and authorization; observation retention cannot extend
   dispatch permission.

## Measured delivery recipe

Use a new independently approved acceptance window and request identity. Retain
the exact admitted/denied request set before querying delivery. Never replay an
uncertain paid request for a log sample.

For each selected source, retain the complete finite query, its UTC start/end,
returned pages, status, native response metadata, ingestion timestamps and
bounded delivery deadline. Query exact owned log groups and exact metric
dimensions. Keep masked content masked. Report:

| Measure | Definition |
| --- | --- |
| Request denominator | Independently identified requests requiring evidence in the selected window; split admitted, denied and uncertain |
| Delivered numerator | Unique expected request references joined to the required endpoint/API/model and outcomes across every required hop |
| Coverage | Delivered / expected, only when the denominator is known and positive |
| Delivery latency | Ingestion timestamp minus the independently recorded emission time |
| Missing hops | Request identities and source/field/query failures; retain partial evidence on timeout |

Aggregate metrics establish aggregate observations, not per-request business
lineage. A `Complete` metric response with no samples is unavailable coverage,
not proof of zero traffic. A zero or unknown denominator yields no coverage
ratio. Logs in an unrelated group, stored-byte counts and a configured route
cannot substitute for matching request evidence.

## np destination (IaC)

np stack step `np-bedrock-invocation-logging` (template
`apps/console/infra/templates/bedrock-invocation-logging.yaml`) creates the CloudWatch log group on the platform
key and the role Bedrock assumes. CloudFormation has no resource for the account/Region setting, so the owner
applies the stack's `LoggingConfig` output (text and metadata only; no image, embedding or video data, no S3)
with `PutModelInvocationLoggingConfiguration`, after recording the `before` value and approval in the np.toml
`[[account_settings]]` row. The caller needs `iam:PassRole` on the role, passed to `bedrock.amazonaws.com`.

## Recorded AIGP/FinOps checkpoint

The read-only 27 October preparation made 12 finite native reads with no
provider writes or business calls. FinOps selects the Cost Explorer Lambda tool;
its configured `inference_endpoint` is null. The Console assistant's selected
Nova Lite model in `us-west-2` is a separate path, not FinOps inference
acceptance.

In that account/Region, Bedrock model invocation logging returned no
configuration. The tool and selected request/response receivers have encrypted,
30-day log groups. All nine selected Lambda metric queries completed but
returned no samples in the measured 24-hour window, and the platform-report-only
tool query returned no events. The captured delivery metadata pages each
returned their requested 50 rows; they are retained as bounded observations and
do not prove absence of Gateway delivery configuration. No admitted request
denominator or model delivery coverage was established.

The full private read packet and analysis remain with the owner. R02 remains
open for selection and measured acceptance. See the
[operating checkpoint](../../docs/OPERATING_CHECKPOINT_2026_10_27.md) and
[Observability](../../shared/observability/README.md).
