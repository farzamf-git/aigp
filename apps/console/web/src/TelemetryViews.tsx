// Telemetry views: the planned CloudWatch dashboards and sink subscriptions, and creating them bound to the plan digest.
import { useMutation, useQuery } from "@tanstack/react-query";
import { Alert, Box, Button, Container, Header, Link, SpaceBetween, Table } from "@cloudscape-design/components";
import * as observer from "./observerApi";
import { Empty, ErrorMessage, usePermission } from "./ui";

/** Execute > Overview (and read only in Deploy lifecycle > Observability wiring): the CloudWatch views per line of business and use case, and the log sinks they read. */
export function TelemetryViews({ readOnly = false }: { readOnly?: boolean }) {
  const canCreate = usePermission("execute:prepare");
  const plan = useQuery({ queryKey: ["telemetry-views"], queryFn: observer.telemetryViews });
  const create = useMutation({ mutationFn: () => observer.createTelemetryViews(plan.data!.digest) });
  return <Container header={<Header variant="h2" description="CloudWatch dashboards per line of business and per use case, and the log-group subscriptions that feed the approved sinks."
    actions={readOnly ? undefined : <Button disabled={!plan.data || !canCreate} loading={create.isPending} onClick={() => create.mutate()}>Create the views</Button>}>Telemetry to sinks</Header>}>
    <SpaceBetween size="m">
      <ErrorMessage error={plan.error ?? create.error} retry={plan.error ? () => { void plan.refetch(); } : undefined} />
      {readOnly && <Box variant="small">View only. Create the views from Execute › Overview.</Box>}
      {!readOnly && !canCreate && <Alert type="info">Creating the views needs the Executor prepare grant.</Alert>}
      {create.data && <Alert type="success" header={`${create.data.dashboards.length} views created`}>
        <SpaceBetween direction="horizontal" size="xs">{create.data.links.map(link => <Link key={link.url} href={link.url} external>{link.label}</Link>)}</SpaceBetween></Alert>}
      <Table variant="embedded" items={plan.data?.dashboards ?? []} trackBy="name" loading={plan.isLoading} ariaLabels={{ tableLabel: "Planned views" }} empty={<Empty>No use cases to view.</Empty>} columnDefinitions={[
        { id: "name", header: "Dashboard", cell: item => item.name },
        { id: "lob", header: "Line of business", cell: item => item.lob ?? "unassigned" },
        { id: "use", header: "Use case", cell: item => item.application_ref ?? "all in this line of business" },
      ]} />
      <Table variant="embedded" items={plan.data?.subscriptions ?? []} trackBy={item => `${item.application_ref}:${item.filter_name}`} loading={plan.isLoading} wrapLines ariaLabels={{ tableLabel: "Sink subscriptions" }}
        header={<Header variant="h3" counter={plan.data ? `(${plan.data.subscriptions.length})` : undefined}>Sink subscriptions</Header>}
        empty={<Empty>{plan.data?.subscription_reason ?? "No sink subscription is planned."}</Empty>} columnDefinitions={[
          { id: "use", header: "Use case", cell: item => item.application_ref },
          { id: "logs", header: "Log groups", cell: item => <code>{item.log_group_prefix}*</code> },
          { id: "filter", header: "Subscription filter", cell: item => item.filter_name },
          { id: "state", header: "State", cell: () => "Planned only" },
        ]} />
      {plan.data && plan.data.subscriptions.length > 0 && <Box variant="small">Planned only: {plan.data.subscription_reason}</Box>}
    </SpaceBetween>
  </Container>;
}
