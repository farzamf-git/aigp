import { Link } from "react-router-dom";
import { ExpandableSection } from "@cloudscape-design/components";
import { HarnessLink } from "./PlatformExplorer";
import { CANONICAL_CAPABILITY_COUNT } from "./platformCatalog";
import "./ConsoleVisuals.css";

const marks: Record<string, string> = {
  control: "M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6l-8-3ZM8 12l3 3 5-6",
  build: "M3 4h6v6H3V4ZM15 14h6v6h-6v-6ZM9 7h9v7M6 10v7h9",
  execute: "M5 3h14v18H5V3ZM9 8l6 4-6 4V8",
  fleet: "M3 3h7v7H3V3ZM14 3h7v7h-7V3ZM3 14h7v7H3v-7ZM14 14h7v7h-7v-7",
  releases: "M4 7l8-4 8 4v10l-8 4-8-4V7ZM4 7l8 4 8-4M12 11v10",
};

export function PlaneMark({ plane }: { plane: string }) {
  return <svg className="plane-mark" viewBox="0 0 24 24" aria-hidden="true" fill="none"
    stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <path d={marks[plane] ?? marks.control} />
  </svg>;
}

const requestGroups = [
  { name: "Enter", role: "control", purpose: "Authenticate the network boundary", harnesses: [["gateway", "Gateway"]] },
  { name: "Authorize", role: "control", purpose: "Validate authority and contracts", harnesses: [["identity", "Identity"], ["contracts", "Contracts"], ["policies", "Policies"]] },
  { name: "Prepare", role: "build", purpose: "Compile an authorized context view", harnesses: [["context", "Context"], ["prompts", "Prompts"], ["rag", "RAG"], ["memory", "Memory"]] },
  { name: "Select", role: "build", purpose: "Describe targets; choose an eligible route", harnesses: [["registry", "Registry"], ["health", "Health"], ["routing", "Routing"]] },
  { name: "Run", role: "execute", purpose: "Invoke the selected target and sequence work", harnesses: [["agentcore_runtime", "Runtime"], ["inference", "Inference"], ["orchestration", "Orchestration"], ["durable", "Durable"]] },
] as const;

export function RequestMap({ compact = false }: { compact?: boolean }) {
  return <figure className={`request-map${compact ? " request-map-compact" : ""}`}>
    <figcaption>
      <strong>How an agent request is governed</strong>
      <span>Capability relationships · select a capability for details</span>
    </figcaption>
    <ol className="request-map-path" aria-label="Governed agent request">
      {requestGroups.map(group => <li key={group.name} data-plane={group.role}>
        <span className="request-map-step">{group.name}</span>
        <p>{group.purpose}</p>
        <div className="harness-link-list">{group.harnesses.map(([harness, name]) =>
          <HarnessLink key={harness} harness={harness}>{name}</HarnessLink>)}</div>
      </li>)}
    </ol>
    <div className="request-map-rail">
      <span>Across the journey</span>
      <div className="harness-link-list">{[
        ["observability", "Evidence"], ["cache", "Authorized caching"], ["finops", "Budget"],
        ["guardrails", "Safety"], ["hitl", "Human review"], ["evaluation", "Quality"],
      ].map(([harness, name]) => <HarnessLink key={harness} harness={harness}>{name}</HarnessLink>)}</div>
    </div>
    <ExpandableSection headerText="Inspect request boundaries">
      <p>Authorization precedes context inclusion, cache access, and provider work. Registry describes targets; Routing chooses them.
        FinOps reserves budget before uncached dispatch. Runtime invokes the selected host; Orchestration sequences steps;
        Durable owns checkpoint, replay, and resumed authority checks.</p>
      <p>This map explains composition. It does not report an agent running, a provider connection, or a passing certification.</p>
    </ExpandableSection>
  </figure>;
}

export function DeliveryMap() {
  return <figure className="delivery-map">
    <figcaption><strong>From source to an observed release</strong></figcaption>
    <ol aria-label="Governed delivery flow">
      <li><HarnessLink harness="ci">CI certification</HarnessLink><span>Tests · evaluation · signed digest</span></li>
      <li><HarnessLink harness="cd">CD approval</HarnessLink><span>Exact candidate · current authority</span></li>
      <li><HarnessLink harness="deployment">Deployment</HarnessLink><span>Readiness · effects · guarded execution</span></li>
      <li><HarnessLink harness="health">Verification</HarnessLink><span>Data path · observations · freshness</span></li>
    </ol>
    <div className="harness-link-list"><HarnessLink harness="iam">Least-privilege IAM</HarnessLink>
      <HarnessLink harness="testing">Testing and certification evidence</HarnessLink></div>
  </figure>;
}

export function PortfolioLink() {
  return <Link className="portfolio-link" to="/releases?view=harnesses">
    <div><strong>Explore the complete AIGP platform</strong><span>{CANONICAL_CAPABILITY_COUNT} capabilities, composition core, and Testing · ownership, flows, adoption, and evidence</span></div>
    <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M4 12h16M14 6l6 6-6 6" /></svg>
  </Link>;
}
