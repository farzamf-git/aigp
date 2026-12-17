// One AIGP helper agent on a Control screen (prototype "agent · advisory" box): ask, read the proposal, then Apply
// puts it into the screen's own editor or review. The agent only reviews, suggests and drafts; it never acts.
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Alert, Box, Button, Container, ExpandableSection, FormField, Header, SpaceBetween, Textarea } from "@cloudscape-design/components";
import type * as Wire from "./contracts.generated";
import { ErrorMessage, Ref } from "./ui";
import "./UniversalControls.css";

// Ask the helper agent, show its proposal, and hand an applicable proposal to the screen's onApply.
export function AgentProposal({ title, description, question: initial = "", ask, applyLabel = "Apply", onApply, disabled = false }: {
  title: string; description: string; question?: string; ask: (question: string) => Promise<Wire.Proposal>;
  applyLabel?: string; onApply?: (proposal: Wire.Proposal) => string; disabled?: boolean;
}) {
  const [question, setQuestion] = useState(initial), [applied, setApplied] = useState("");
  const run = useMutation({ mutationFn: () => ask(question.trim()), onMutate: () => setApplied("") });
  const proposal = run.data, hasDraft = !!proposal && proposal.status === "proposed" && Object.keys(proposal.proposed_configuration).length > 0;
  return <Container header={<Header variant="h3" description={description}>{title} agent · advisory</Header>}>
    <SpaceBetween size="s">
      <FormField label={`Ask the ${title} agent`}>
        <Textarea ariaLabel={`Ask the ${title} agent`} rows={2} value={question} disabled={disabled || run.isPending} onChange={({ detail }) => setQuestion(detail.value)} />
      </FormField>
      <div><Button disabled={disabled || !question.trim() || run.isPending} loading={run.isPending} onClick={() => run.mutate()}>Ask the agent</Button></div>
      <ErrorMessage error={run.error} />
      {proposal && <SpaceBetween size="xs">
        {proposal.status === "unavailable" && <Alert type="warning">The agent is unavailable: {proposal.summary}</Alert>}
        {proposal.status === "proposed" && <Box>{proposal.summary}</Box>}
        {!!proposal.answer && <Box color="text-body-secondary">{proposal.answer}</Box>}
        {proposal.recommendations.length > 0 && <ul className="agent-recommendations">{proposal.recommendations.map(item => <li key={item}>{item}</li>)}</ul>}
        {hasDraft && <ExpandableSection headerText="Proposed draft (JSON)" defaultExpanded><pre className="universal-code">{JSON.stringify(proposal.proposed_configuration, null, 2)}</pre></ExpandableSection>}
        <Box variant="small" color="text-body-secondary">Agent {proposal.agent_id}{proposal.model_ref ? <> · model <Ref value={proposal.model_ref} /></> : null}{proposal.cited_docs.length ? ` · cites ${proposal.cited_docs.join(", ")}` : ""}. Advisory: nothing changed.</Box>
        {onApply && proposal.status === "proposed" && <div><Button variant="primary" disabled={disabled} onClick={() => setApplied(onApply(proposal))}>{applyLabel}</Button></div>}
        {!!applied && <Alert type="info">{applied}</Alert>}
      </SpaceBetween>}
    </SpaceBetween>
  </Container>;
}
