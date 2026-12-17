import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Link as RouterLink, useLocation, useSearchParams } from "react-router-dom";
import {
  Alert, Box, Button, Container, ExpandableSection, Header, Input,
  Popover, Select, SpaceBetween, Tabs,
} from "@cloudscape-design/components";
import {
  adoptionExample, CANONICAL_CAPABILITY_COUNT, CATALOG_AUTHORITY, filterHarnesses,
  HARNESS_DOMAINS, harnessHref, platformCatalog, PLATFORM_ENTRY_COUNT,
  type HarnessEntry,
} from "./platformCatalog";
import "./PlatformExplorer.css";

export const HarnessInspectionContext = createContext<((harness: string) => void) | null>(null);

export function HarnessLink({ harness, children }: { harness: string; children: ReactNode }) {
  const location = useLocation();
  const inspect = useContext(HarnessInspectionContext);
  if (!platformCatalog.some(entry => entry.name === harness)) return <span>{children}</span>;
  return <RouterLink className="harness-context-link" to={harnessHref(harness, location.search)}
    onClick={event => {
      if (inspect && location.pathname.replace(/\/+$/, "") !== "/releases"
        && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
        && !event.defaultPrevented) {
        event.preventDefault();
        inspect(harness);
      }
    }}>{children}</RouterLink>;
}

function NamedList({ title, values }: { title: string; values: string[] }) {
  return <section className="harness-named-list"><h3>{title}</h3><ul>{values.map(value => <li key={value}>{value}</li>)}</ul></section>;
}

function Dependencies({ entry }: { entry: HarnessEntry }) {
  const groups = [
    { title: "Package requirements", detail: "Dependencies needed by the capability package.", names: entry.package_requires },
    { title: "Profile requirements", detail: "Owners required when composing a governed profile.", names: entry.profile_requires },
    { title: "Integration seams", detail: "Optional composition partners, not automatic dependencies.", names: entry.integrates_with },
  ];
  return <ExpandableSection headerText="Dependencies and integration types">
    <div className="harness-dependency-groups">{groups.map(group => <section key={group.title}>
      <h3>{group.title}</h3><p>{group.detail}</p>
      {group.names.length ? <ul>{group.names.map(name => <li key={name}><HarnessLink harness={name}>{platformCatalog.find(item => item.name === name)?.title ?? name}</HarnessLink></li>)}</ul>
        : <Box color="text-body-secondary">None declared in the capability catalog.</Box>}
    </section>)}</div>
  </ExpandableSection>;
}

function Ownership({ entry }: { entry: HarnessEntry }) {
  return <SpaceBetween size="l">
    <div className="harness-ownership-grid">
      <NamedList title="This capability owns" values={entry.owns} />
      <NamedList title="Other owners retain" values={entry.excludes} />
    </div>
    <section className="harness-facets" aria-label={`${entry.title} capabilities`}>
      <h3>Inside this capability</h3><dl>{entry.facets.map(facet => <div key={facet.title}>
        <dt>{facet.title}</dt><dd>{facet.detail}</dd>
      </div>)}</dl>
    </section>
    <NamedList title="Adopter integration seams" values={entry.seams} />
    <Dependencies entry={entry} />
  </SpaceBetween>;
}

function SourceReferences({ entry }: { entry: HarnessEntry }) {
  return <ExpandableSection headerText="Public API and source references">
    <SpaceBetween size="m">
      <div><Box variant="awsui-key-label">Public import</Box><code className="harness-source-path">{entry.import_name}</code></div>
      <div><Box variant="awsui-key-label">Public API examples</Box><ul className="harness-api-symbols">{entry.api.map(symbol => <li key={symbol}><code>{symbol}</code></li>)}</ul></div>
      <dl className="harness-source-references">
        <div><dt>SDK source</dt><dd><code>{entry.sourcePath}</code></dd></div>
        <div><dt>Owner blueprint</dt><dd><code>{entry.blueprintPath}</code></dd></div>
        {entry.certificationPath && <div><dt>Certification declaration</dt><dd><code>{entry.certificationPath}</code></dd></div>}
        <div><dt>Distribution</dt><dd><code>{entry.distribution}</code></dd></div>
      </dl>
    </SpaceBetween>
  </ExpandableSection>;
}

function Adoption({ entry }: { entry: HarnessEntry }) {
  return <SpaceBetween size="l">
    <section className="harness-adoption-intro"><h3>Compose the owner, then supply its adapters</h3>
      <p>These are SDK examples. They select contracts and dependencies; they do not configure a provider, execute a workload, or certify an application.</p>
    </section>
    <div className="harness-code-workbench">
      <div className="harness-code-heading"><strong>Composition example</strong><span>Python · read-only reference</span></div>
      <pre tabIndex={0} aria-label={`${entry.title} composition example`}><code>{adoptionExample(entry)}</code></pre>
    </div>
    <ExpandableSection headerText="Import the capability's public contracts">
      <pre className="harness-import-code" tabIndex={0} aria-label={`${entry.title} public imports`}><code>{`from ${entry.import_name} import (\n${entry.api.map(symbol => `    ${symbol},`).join("\n")}\n)`}</code></pre>
    </ExpandableSection>
    <section className="harness-console-boundary"><h3>SDK → Console → adopter</h3>
      <dl>
        <div><dt>SDK owner</dt><dd>{entry.purpose}</dd></div>
        <div><dt>Console composition</dt><dd>{entry.console}</dd></div>
        <div><dt>Enterprise adopter</dt><dd>Supplies exact profiles, adapters, resources, application policy and evidence for its own workloads.</dd></div>
      </dl>
    </section>
    <SourceReferences entry={entry} />
  </SpaceBetween>;
}

const EVIDENCE_STAGES = [
  { title: "Installed", description: "The exact distribution and public imports resolve." },
  { title: "Configured", description: "Owner settings and application references validate." },
  { title: "Wired", description: "Required integrations have registered adopter adapters." },
  { title: "Tested", description: "Deterministic conformance probes pass for this adoption." },
  { title: "Live-certified", description: "Explicit provider and application obligations have matching live proof." },
];

function Evidence({ entry }: { entry: HarnessEntry }) {
  return <SpaceBetween size="l">
    <section className="harness-evidence-intro"><h3>Adoption is a progression of evidence</h3>
      <p>These stages explain what proof is required. This catalog reports no application adoption result or runtime health.</p>
    </section>
    <ol className="harness-evidence-stages" aria-label="Adoption evidence stages">{EVIDENCE_STAGES.map(stage => <li key={stage.title}>
      <strong>{stage.title}</strong><span>{stage.description}</span>
    </li>)}</ol>
    <ExpandableSection headerText={`Declared certification probes (${entry.declaredProbes.length})`}>
      {entry.declaredProbes.length ? <ul className="harness-probe-list">{entry.declaredProbes.map(probe => <li key={probe.id}>
        <span className="harness-probe-phase">{probe.phase}</span><div><strong>{probe.title}</strong><code>{probe.id}</code></div>
      </li>)}</ul> : <p>{entry.name === "testing" ? "Testing supplies the reusable plan, execution and evidence engine. Each capability and adopting application contributes its own probes." : "Core composes adoption stages and integration declarations. Capability and application conformance are certified through the Testing capability."}</p>}
    </ExpandableSection>
    <ExpandableSection headerText={`Provider-live requirements (${entry.providerLiveRequirements.length})`}>
      <p>Declarations are obligations, not executed results. An adopter must bind provider proof to the exact subject, plan and application.</p>
      {entry.providerLiveRequirements.length ? <pre className="harness-requirements-code" tabIndex={0} aria-label={`${entry.title} provider-live declarations`}>{JSON.stringify(entry.providerLiveRequirements, null, 2)}</pre>
        : <Box color="text-body-secondary">No provider-live requirements are declared in this capability manifest. Application conformance still requires its own evidence.</Box>}
    </ExpandableSection>
    <SourceReferences entry={entry} />
  </SpaceBetween>;
}

export function HarnessDetail({ entry }: { entry: HarnessEntry }) {
  const [activeTab, setActiveTab] = useState("ownership");
  const domain = HARNESS_DOMAINS.find(item => item.id === entry.domain)!;
  const help = (title: string, description: string) => <div className="capability-view-help">
    <span>{title}</span><Popover header={`${title}: ${entry.title}`} dismissButton
      content={description} triggerType="custom">
      <Button variant="inline-link" ariaLabel={`What is in ${title}?`}>?</Button>
    </Popover>
  </div>;
  return <Container className="harness-detail" header={<Header variant="h2" description={entry.purpose}>{entry.title}</Header>}>
    <SpaceBetween size="l">
      <div className="harness-detail-meta"><span data-domain={entry.domain}>{domain.title}</span>
        <span>{entry.required ? "Mandatory Core capability" : entry.domain === "platform" ? "Platform composition" : "Selectable capability"}</span>
        <span>Catalog documentation</span></div>
      <div className="harness-contract-flow" aria-label={`${entry.title} inputs and outputs`}>
        <section><h3>Inputs</h3><ul>{entry.inputs.map(value => <li key={value}>{value}</li>)}</ul></section>
        <section className="harness-flow-owner"><h3>{entry.title}</h3><ol>{entry.flow.map(step => <li key={step}>{step}</li>)}</ol></section>
        <section><h3>Outputs</h3><ul>{entry.outputs.map(value => <li key={value}>{value}</li>)}</ul></section>
      </div>
      <Tabs activeTabId={activeTab} onChange={({ detail }) => setActiveTab(detail.activeTabId)}
        i18nStrings={{ scrollLeftAriaLabel: "Show previous capability views", scrollRightAriaLabel: "Show next capability views" }}
        tabs={[
          { id: "ownership", label: "Ownership", content: <SpaceBetween size="m">
            {help("Ownership", `This view lists what ${entry.title} owns, what other components retain, its capability facets, adopter ports, and its package, profile, and integration dependencies.`)}
            <Ownership entry={entry} />
          </SpaceBetween> },
          { id: "adoption", label: "Adoption", content: <SpaceBetween size="m">
            {help("Adoption", `This view contains a read-only Python composition example, public imports (${entry.api.join(", ")}), SDK and blueprint source paths, and the SDK → Console → adopter responsibility boundary. Configure editable owner inputs in Control.`)}
            <Adoption entry={entry} />
          </SpaceBetween> },
          { id: "evidence", label: "Evidence", content: <SpaceBetween size="m">
            {help("Evidence", `This view explains Installed, Configured, Wired, Tested, and Live-certified evidence stages, with ${entry.declaredProbes.length} declared probes and ${entry.providerLiveRequirements.length} provider requirements. These are requirements; this catalog does not report application test results.`)}
            <Evidence entry={entry} />
          </SpaceBetween> },
        ]} />
    </SpaceBetween>
  </Container>;
}

export function HarnessExplorer() {
  const [params, setParams] = useSearchParams();
  const query = params.get("harnessSearch") ?? "";
  const requestedDomain = params.get("harnessDomain") ?? "all";
  const domain = HARNESS_DOMAINS.some(item => item.id === requestedDomain) ? requestedDomain : "all";
  const requestedHarness = params.get("harness");
  const selected = platformCatalog.find(entry => entry.name === (requestedHarness ?? "core"));
  const visible = filterHarnesses(query, domain);
  const explorer = useRef<HTMLDivElement>(null);
  const inspector = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Deep links and narrow-map selections bring their output into view.
    if (requestedHarness && (explorer.current?.clientWidth ?? 0) <= 960) {
      inspector.current?.focus();
    }
  }, [requestedHarness]);
  function update(values: Record<string, string | null>) {
    const next = new URLSearchParams(params);
    next.set("view", "harnesses");
    for (const [key, value] of Object.entries(values)) {
      if (value) next.set(key, value); else next.delete(key);
    }
    setParams(next);
  }
  const options = [{ label: "All domains", value: "all" }, ...HARNESS_DOMAINS.map(item => ({ label: item.title, value: item.id }))];
  return <div className="harness-explorer" ref={explorer}>
    <div className="harness-explorer-heading">
      <Header variant="h2" description="Explore each owner, its typed boundaries and the adapters an enterprise supplies.">Capabilities</Header>
      <p>{CANONICAL_CAPABILITY_COUNT} capabilities · Core composition · Testing</p>
    </div>
    <div className="harness-explorer-toolbar">
      <Input ariaLabel="Find a capability" type="search" placeholder="Find a capability, public API or integration"
        value={query} onChange={({ detail }) => update({ harnessSearch: detail.value })} />
      <Select ariaLabel="Capability domain" options={options} selectedOption={options.find(item => item.value === domain)!}
        onChange={({ detail }) => update({ harnessDomain: detail.selectedOption.value === "all" ? null : detail.selectedOption.value! })} />
      <Button disabled={!query && domain === "all"} onClick={() => update({ harnessSearch: null, harnessDomain: null })}>Clear filters</Button>
    </div>
    <div className="harness-explorer-wayfinding"><a href="#harness-inspector" onClick={event => { event.preventDefault(); inspector.current?.focus(); }}>Jump to selected capability</a></div>
    <div className="harness-workbench">
      <aside className="harness-domain-map" aria-label="Capability domain map">
        <p className="harness-result-count" role="status">{visible.length} of {PLATFORM_ENTRY_COUNT} entries</p>
        {HARNESS_DOMAINS.map(group => {
          const entries = visible.filter(entry => entry.domain === group.id);
          if (!entries.length) return null;
          return <section className="harness-domain-group" data-domain={group.id} key={group.id}>
            <div className="harness-domain-heading"><h3>{group.title}</h3><span>{entries.length}</span></div>
            <p>{group.description}</p>
            <ul>{entries.map(entry => <li key={entry.name}><button type="button" aria-label={`Inspect ${entry.title} ${entry.summary}`}
              aria-pressed={entry.name === selected?.name} onClick={() => update({ harness: entry.name })}>
              <span>{entry.title}</span>{" "}<small>{entry.summary}</small>
            </button></li>)}</ul>
          </section>;
        })}
        {!visible.length && <div className="harness-empty"><h3>No matching capabilities</h3><p>Try a capability name, public API or integration. Clear the filters to see all entries.</p></div>}
      </aside>
      <div className="harness-inspector" id="harness-inspector" ref={inspector} tabIndex={-1} role="region" aria-label={selected ? `${selected.title} details` : "Unknown capability details"}>
        {selected ? <HarnessDetail key={selected.name} entry={selected} /> : <Alert type="warning" header="Unknown capability">
          The linked capability “{requestedHarness}” is not in this catalog. Select an entry from the domain map or clear the filters.
        </Alert>}
      </div>
    </div>
    <div className="harness-catalog-provenance"><p>Names and dependency types come from the canonical SDK catalog. The same catalog and displayed public imports were checked against published SDK 0.2.1. Availability does not establish configuration, application adoption or live certification.</p>
      <ExpandableSection headerText="Catalog source authority"><code className="harness-source-path">{CATALOG_AUTHORITY.path}</code><code className="harness-source-path">SHA-256 {CATALOG_AUTHORITY.sha256}</code></ExpandableSection>
    </div>
  </div>;
}
