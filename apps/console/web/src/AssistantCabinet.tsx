import { useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Alert, Button, ExpandableSection, FormField, Header, HelpPanel, SpaceBetween, Textarea } from "@cloudscape-design/components";
import * as api from "./api";
import { useSession } from "./session";
import { ErrorMessage, Ref } from "./ui";
import "./AssistantCabinet.css";

type Message = { text: string; proposal?: api.AssistantProposal };
export function assistantSection(path: string, search = ""): api.AssistantRequest["section"] {
  const section = path.split("/")[1];
  if (section === "dashboard") {
    const tab = new URLSearchParams(search).get("dashboard");
    return tab === "health" || tab === "finops" || tab === "models" ? tab : "dashboard";
  }
  return section === "catalogue" ? "build" : section === "observability" ? "traces" : section === "fleet" ? "dashboard"
    : ["control", "build", "execute", "hitl", "releases", "onboarding", "temporal"].includes(section)
      ? section as api.AssistantRequest["section"] : "welcome";
}

export function AssistantCabinet({ section, applicationRef, environment, systemRef, controlMode, controlCapability, onReview }: {
  section: api.AssistantRequest["section"];
  applicationRef: string;
  environment: string;
  systemRef?: string;
  controlMode?: "enterprise" | "application";
  controlCapability?: string | null;
  onReview: (proposal: api.AssistantProposal) => string | void;
}) {
  const session = useSession();
  const mounted = useRef(false);
  const [message, setMessage] = useState("");
  const [conversation, setConversation] = useState<Message[]>([]);
  const [reviewError, setReviewError] = useState("");
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const request = useMutation({
    mutationFn: ({ input, isCurrentSession }: { input: api.AssistantRequest; isCurrentSession: () => boolean }) => {
      if (!isCurrentSession()) throw new Error("Your session changed. Ask again in your current workspace.");
      return api.assistantProposal(input);
    },
    onSuccess: (proposal, origin) => {
      if (mounted.current && origin.isCurrentSession()) {
        setConversation(items => [...items, { text: proposal.summary, proposal }].slice(-12));
      }
    },
  });
  function ask() {
    const text = message.trim();
    if (!text || !applicationRef || request.isPending) return;
    setReviewError("");
    setConversation(items => [...items, { text }].slice(-12));
    setMessage("");
    request.mutate({ input: { section, application_ref: applicationRef, environment: environment || null,
      system_ref: section === "build" ? systemRef ?? null : null, control_mode: controlMode ?? "application",
      control_capability: section === "control" ? controlCapability ?? null : null, message: text }, isCurrentSession: session.isCurrentSession });
  }
  const topics = section === "control"
    ? ["Explain the exact configuration inputs and required fields for this blueprint.", "Show the current identity provider, OAuth clients, groups, users and scoped access.", "How does the inherited gateway enforce contracts, authorization and tool routing?", "What configuration is missing, and which changes require fresh CI and deployment?"]
    : section === "build" ? ["Help me choose registered runtime, SDK, orchestration, identity and budget.", "How do agent routes and tool capability bindings map to AIGP source contracts?", "Which CI gates and evaluations are required before nomination?", "Explain generated bundle lineage and the adapters still needing implementation."]
    : section === "execute" ? ["Explain this candidate's exact gates, setup, lineage and deployment readiness.", "What is running, nominated or retiring, and which operator action is allowed?"]
    : section === "onboarding" ? ["Which manifest fields, schemas, identity bindings, and API ports must this application provide?", "Which inherited controls and shared services are allocated?", "What blocks configuration compilation, certification, or activation?", "Explain this plan's effects, approval, current grants, and retained dependencies."]
    : section === "temporal" ? ["Which services, namespaces, and queues are allocated to this application?", "Explain the difference between compute running, poller presence, and worker usability.", "How are exact workflow runs pinned to their release and downstream bindings?", "What do partial, stale, and unavailable observations mean?"]
    : section === "dashboard" ? ["Which assets and relationships are registered in this application and environment?", "Distinguish console users, workload identity, delegated end users, and downstream identity.", "Which governed route boundaries have current enforcement evidence?", "What requires attention, and what telemetry coverage is missing?"]
    : section === "finops" ? ["Separate reservations, priced usage, shared infrastructure, and reconciled billing.", "Which budget actions are supported and actually enforced on this route?", "Explain cost attribution, coverage, price versions, and observation freshness.", "Which release and trace produced this recorded usage?"]
    : ["Explain this workspace and the scope of the evidence shown.", "Which health, cost or human-review items need attention?", "Show the next safe step and the authority required."];
  return <HelpPanel header={<Header variant="h2">AIGP assistant</Header>}>
    <SpaceBetween size="m">
      <p>Describe the outcome you want. Review the proposed configuration in your editor before applying it.</p>
      <div className="assistant-context"><strong>{section === "traces" ? "Observability" : section.charAt(0).toUpperCase() + section.slice(1)}{controlCapability && section === "control" ? ` · ${controlCapability}` : ""}</strong><Ref value={applicationRef} />{systemRef && section === "build" && <Ref value={systemRef} />}</div>
      <ExpandableSection headerText="Ask about this workspace"><div className="assistant-topic-list">{topics.map(topic => <button key={topic} type="button" disabled={request.isPending || !applicationRef} onClick={() => setMessage(topic)}>{topic}</button>)}</div><p className="assistant-topic-note">Answers use your authorized scope, current configuration schemas and registered choices. A missing provider observation remains missing evidence.</p></ExpandableSection>
      <div className="assistant-conversation" role="log" aria-live="polite" aria-label="Assistant conversation">
        {!conversation.length && <div className="assistant-empty"><strong>Work through the next decision</strong><p>Ask about inherited controls, runtime choices, CI gates, deployment readiness, or a health concern.</p></div>}
        {conversation.map((item, index) => <article key={index} className={item.proposal ? "assistant-reply" : "assistant-question"}>
          <strong>{item.proposal ? "AIGP assistant" : "You"}</strong><p>{item.text}</p>
          {item.proposal && <SpaceBetween size="s">
            <small>{item.proposal.source === "bedrock" ? `Model: ${item.proposal.model_ref}` : "Guided response"}</small>
            {!!item.proposal.limitation && <Alert type="info">{item.proposal.limitation}</Alert>}
            {!!item.proposal.answer && <p className="assistant-answer">{item.proposal.answer}</p>}
            {!!item.proposal.cited_docs?.length && <small>Sources (AIGP docs pack): {item.proposal.cited_docs.join(", ")}</small>}
            <ul>{item.proposal.recommendations.map((value, i) => <li key={i}>{value}</li>)}</ul>
            <ExpandableSection headerText="Review proposed configuration"><pre className="assistant-configuration">{JSON.stringify(item.proposal.proposed_configuration, null, 2)}</pre>
              <p>Bound to context <Ref value={item.proposal.context_digest} />. This response has not changed any resource.</p></ExpandableSection>
            {["control", "build"].includes(item.proposal.section) && <Button disabled={!item.proposal.can_apply || request.isPending} onClick={() => setReviewError(onReview(item.proposal!) || "")}>Review in {item.proposal.section === "control" ? "Control" : "Build"}</Button>}
            {!item.proposal.can_apply && <small>Your assigned role can inspect this proposal. Applying configuration requires {item.proposal.required_action ?? "the relevant workspace authority"}.</small>}
          </SpaceBetween>}
        </article>)}
      </div>
      <ErrorMessage error={request.error} />
      {!!reviewError && <Alert type="warning">{reviewError}</Alert>}
      <FormField label="What would you like to set up?" constraintText="Up to 4,000 characters. Suggestions do not apply automatically.">
        <Textarea value={message} rows={4} disabled={request.isPending || !applicationRef} onChange={({ detail }) => setMessage(detail.value.slice(0, 4000))} />
      </FormField>
      <Button variant="primary" loading={request.isPending} disabled={!message.trim() || !applicationRef} onClick={ask}>Ask assistant</Button>
    </SpaceBetween>
  </HelpPanel>;
}
