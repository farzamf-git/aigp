// Spoke controls (prototype Console › Control › Spoke controls): create a spoke end to end, then add to the hub
// controls. A spoke inherits every hub row (locked) and may add budgets, guardrails, MCP servers and CI/CD steps,
// never weaken them. Confirm publishes through the server's deterministic contradiction gate; the Contradiction
// Check agent only explains a refusal and may suggest a fix you apply to the draft.
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Alert, Box, Button, Container, FormField, Header, Input, SpaceBetween, Spinner, Table, Tabs, Textarea } from "@cloudscape-design/components";
import * as controller from "./controllerApi";
import type * as Wire from "./contracts.generated";
import { addPick, currentPicks, lockedItems } from "./controllerModel";
import { AgentProposal } from "./AgentProposal";
import { Empty, ErrorMessage, Ref, usePermission, useScope } from "./ui";
import { rows, valueText } from "./universalControlsModel";
import { SPOKE_ADDITIONS, additionsError, additionsOf, mergeSuggestion } from "./spokeControlsModel";
import "./UniversalControls.css";

function CreateSpoke({ hub, onCreated }: { hub: string; onCreated: (record: Wire.SpokeRecord) => void }) {
  const canActivate = usePermission("control:activate");
  const [form, setForm] = useState({ spoke_id: "", display_name: "", owner_ref: "" });
  const create = useMutation({ mutationFn: () => controller.createSpoke({ ...form, hub_scope_ref: hub }), onSuccess: onCreated });
  const valid = /^[a-z][a-z0-9-]{1,40}[a-z0-9]$/.test(form.spoke_id) && form.display_name.trim() && form.owner_ref.trim();
  const field = (key: keyof typeof form, label: string, description: string) => <FormField label={label} description={description}>
    <Input ariaLabel={label} value={form[key]} disabled={!canActivate || create.isPending} onChange={({ detail }) => setForm(previous => ({ ...previous, [key]: detail.value }))} /></FormField>;
  return <Container header={<Header variant="h2" description="One line of business. Creation makes its Cognito group and Console scope; it inherits the hub's controls and stages, which it may add to but never override. The Owner then assigns users to it.">Create a spoke</Header>}>
    <SpaceBetween size="m">
      <div className="spoke-form">
        {field("spoke_id", "New spoke ID", "Lowercase letters, digits and hyphens, 3 to 42 characters.")}
        {field("display_name", "Display name", "Shown in menus, for example Retail Banking.")}
        {field("owner_ref", "Spoke owner", "The Controller accountable for this spoke.")}
        <FormField label="Hub"><Ref value={hub} /></FormField>
      </div>
      <ErrorMessage error={create.error} />
      <div><Button variant="primary" disabled={!canActivate || !valid || create.isPending} loading={create.isPending} onClick={() => create.mutate()}>Create spoke</Button></div>
    </SpaceBetween>
  </Container>;
}

// The Spoke controls screen.
export function SpokeControls() {
  const canActivate = usePermission("control:activate"), { applicationRef } = useScope();
  const [spokeId, setSpokeId] = useState(""), [loaded, setLoaded] = useState(""), [added, setAdded] = useState<string[]>(), [pick, setPick] = useState(""), [notice, setNotice] = useState("");
  const [tab, setTab] = useState<string>(SPOKE_ADDITIONS[0].id), [text, setText] = useState<string>();
  const record = useQuery({ queryKey: ["spoke", loaded], queryFn: () => controller.spoke(loaded), enabled: Boolean(loaded) });
  // A spoke with no published bundle has no effective controls yet (409); it starts with no picks.
  const effective = useQuery({ queryKey: ["spoke-effective", loaded], queryFn: () => controller.effectiveSpoke(loaded), enabled: Boolean(record.data), retry: false });
  const hub = useQuery({ queryKey: ["control-bundle-head", record.data?.hub_scope_ref], queryFn: () => controller.bundleHead(record.data!.hub_scope_ref), enabled: Boolean(record.data) });
  const picks = added ?? currentPicks(effective.data);
  const current = additionsOf(effective.data), currentText = JSON.stringify(current, null, 2);
  const error = text === undefined ? "" : additionsError(text), draft = text !== undefined && !error ? JSON.parse(text) as Record<string, unknown> : current;
  const open = (id: string) => { setLoaded(id); setAdded(undefined); setText(undefined); setNotice(""); confirm.reset(); };
  const confirm = useMutation({
    mutationFn: () => controller.publishSpoke(loaded, hub.data!, picks, text === undefined ? undefined : { ...effective.data!.bundle, ...draft } as Wire.ControlBundle_Input_3705bea2a3042441),
    onSuccess: head => { setAdded(undefined); setText(undefined); setNotice(`Spoke bundle version ${head.version} published.`); void effective.refetch(); },
  });
  const changed = added !== undefined || text !== undefined;
  const section = SPOKE_ADDITIONS.find(item => item.id === tab)!;
  return <SpaceBetween size="l">
    <CreateSpoke hub={applicationRef} onCreated={created => { setSpokeId(created.spoke_id); open(created.spoke_id); setNotice(`Spoke ${created.display_name} created with group ${created.group_name ?? "none"}.`); }} />
    <Container header={<Header variant="h2">Open a spoke</Header>}>
      <SpaceBetween direction="horizontal" size="s">
        <FormField label="Spoke ID"><Input ariaLabel="Spoke ID" value={spokeId} onChange={({ detail }) => setSpokeId(detail.value)} /></FormField>
        <Box padding={{ top: "xl" }}><Button disabled={!spokeId.trim()} onClick={() => open(spokeId.trim())}>Open spoke</Button></Box>
      </SpaceBetween>
    </Container>
    <ErrorMessage error={record.error ?? hub.error} />
    {!!notice && <Alert type="success">{notice}</Alert>}
    {(record.isLoading || effective.isLoading) && <Spinner />}
    {record.data && <SpaceBetween size="l">
      <dl className="control-binding-details spoke-facts">
        <div><dt>Spoke</dt><dd>{record.data.display_name} <Ref value={record.data.scope_ref} /></dd></div>
        <div><dt>Owner</dt><dd><Ref value={record.data.owner_ref} /></dd></div>
        <div><dt>Cognito group</dt><dd>{record.data.group_name ? <Ref value={record.data.group_name} /> : "No group recorded"}</dd></div>
        <div><dt>Bundle</dt><dd>{effective.data ? <><Ref value={effective.data.spoke_ref} /> on <Ref value={effective.data.hub_ref} /></> : hub.data ? `No spoke bundle yet · hub version ${hub.data.version}` : "No hub bundle published"}</dd></div>
      </dl>
      {effective.error && <Alert type="info">{effective.error.message}</Alert>}
      <Table header={<Header variant="h2" description="Hub items the spoke keeps. A spoke can add to them, never remove them.">Inherited (locked)</Header>}
        items={effective.data ? lockedItems(effective.data) : []} columnDefinitions={[
          { id: "kind", header: "Kind", cell: item => item.kind }, { id: "id", header: "Item", cell: item => <Ref value={item.id} /> },
          { id: "lock", header: "Status", cell: () => "Locked by the hub" },
        ]} empty={<Empty>No inherited items to show until the spoke bundle is published.</Empty>} />
      <Container header={<Header variant="h2" description="Pick models, tools and MCP servers from the hub catalog.">Spoke picks</Header>}>
        <SpaceBetween size="m">
          <Box>{picks.length ? picks.map(item => <div key={item}><Ref value={item} /></div>) : "No picks yet."}</Box>
          <SpaceBetween direction="horizontal" size="s">
            <FormField label="Hub item ID"><Input ariaLabel="Hub item ID" value={pick} disabled={!canActivate} onChange={({ detail }) => setPick(detail.value)} /></FormField>
            <Box padding={{ top: "xl" }}><Button disabled={!canActivate || !pick.trim()} onClick={() => { setAdded(addPick(picks, pick)); setPick(""); setNotice(""); confirm.reset(); }}>Add</Button></Box>
          </SpaceBetween>
        </SpaceBetween>
      </Container>
      <Container header={<Header variant="h2" description="Budgets, guardrails and CI/CD steps the spoke adds. The tables and the JSON are the same draft.">Spoke additions</Header>}>
        {effective.data ? <div className="universal-studio">
          <div className="universal-typed">
            <Tabs activeTabId={tab} onChange={({ detail }) => setTab(detail.activeTabId)} ariaLabel="Spoke additions"
              tabs={SPOKE_ADDITIONS.map(item => ({ id: item.id, label: item.title, content: null }))} />
            {section.id === "mcp" ? <Table variant="embedded" items={effective.data.mcp_servers} wrapLines columnDefinitions={[
              { id: "id", header: "MCP server", cell: item => <Ref value={item.server_id} /> },
              { id: "detail", header: "Entry", cell: item => <pre className="universal-code">{JSON.stringify(item, null, 2)}</pre> },
            ]} empty={<Empty>No MCP servers picked. Add a hub MCP server ID under Spoke picks.</Empty>} />
              : <Table variant="embedded" items={section.fields.flatMap(field => rows(draft[field], field))} wrapLines columnDefinitions={[
                { id: "path", header: "Setting", cell: item => <code className="reference">{item.path}</code>, width: 260 },
                { id: "value", header: "Value", cell: item => valueText(item.value) },
              ]} empty={<Empty>No {section.title.toLowerCase()} in this spoke.</Empty>} />}
          </div>
          <aside className="universal-json">
            <FormField label="Edit spoke additions" errorText={error} description="Budgets, guardrails, stages and evaluations. The server refuses any that weaken the hub.">
              <Textarea ariaLabel="Edit spoke additions" rows={14} value={text ?? currentText} disabled={!canActivate || confirm.isPending} onChange={({ detail }) => { setText(detail.value); setNotice(""); confirm.reset(); }} />
            </FormField>
            <div><Button disabled={text === undefined} onClick={() => setText(undefined)}>Discard edit</Button></div>
          </aside>
        </div> : <Box color="text-body-secondary">Additions are edited once the spoke bundle is published with its picks.</Box>}
      </Container>
      <ErrorMessage error={confirm.error} />
      <AgentProposal title="Contradiction Check" description="Explains whether the draft widens or reverses a hub rule and suggests a fix. Confirm stays gated by the deterministic check."
        disabled={!canActivate} question="Does this spoke draft contradict the hub?"
        ask={question => controller.contradictionCheck(record.data!.scope_ref, `${question}\nPicks: ${JSON.stringify(picks)}\nAdditions: ${JSON.stringify(draft)}${confirm.error ? `\nThe deterministic check refused: ${confirm.error.message}` : ""}`)}
        applyLabel="Apply suggested fix" onApply={proposal => {
          const next = mergeSuggestion(proposal.proposed_configuration, draft);
          if (next.picks) setAdded(next.picks);
          if (next.additions) setText(JSON.stringify(next.additions, null, 2));
          confirm.reset();
          return next.applied.length ? `Applied to the draft: ${next.applied.join(", ")}. Confirm runs the check again.` : "The suggestion has no picks or additions to apply.";
        }} />
      <div><Button variant="primary" disabled={!canActivate || !hub.data || !changed || !!error || confirm.isPending} loading={confirm.isPending} onClick={() => confirm.mutate()}>Confirm</Button>
        <Box variant="small" color="text-body-secondary" padding={{ top: "xs" }}>Confirm runs the deterministic contradiction check before anything is written. The agent only explains.</Box></div>
    </SpaceBetween>}
  </SpaceBetween>;
}
