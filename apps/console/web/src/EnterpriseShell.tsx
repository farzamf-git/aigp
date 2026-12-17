// Console shell: the routes, scope picker, side navigation and access guards around every screen.
import { useEffect, useState, type ReactNode } from "react";
import { useIsMutating, useQuery } from "@tanstack/react-query";
import { Link as RouterLink, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { Alert, AppLayout, Box, BreadcrumbGroup, Button, Container, ExpandableSection, Header, HelpPanel, Popover, SpaceBetween, Spinner, TopNavigation, Select } from "@cloudscape-design/components";
import * as api from "./api";
import { useSession } from "./session";
import { ControlPlane, BuildPlane } from "./ControlBuild";
import { ExecutePlane, Releases, Lineage } from "./Execution";
import { OperationsDashboard, Observability, HumanReviewPlane } from "./OperationsDashboard";
import { AssistantCabinet, assistantSection } from "./AssistantCabinet";
import { AssistantReviewContext, type AssistantBuildContext, type AssistantControlContext } from "./AssistantReview";
import { ScopeContext, Empty, ErrorMessage, usePermission, useScope } from "./ui";
import { DeliveryMap, PlaneMark, PortfolioLink, RequestMap } from "./ConsoleVisuals";
import { HarnessDetail, HarnessInspectionContext, HarnessLink } from "./PlatformExplorer";
import { platformCatalog } from "./platformCatalog";
import { applicationEnvironment, uniqueScopeRefs, workspaceOptions } from "./workspaceModel";
import { EnterpriseNavigation, type WorkspaceNavigationItem } from "./EnterpriseNavigation";
import { ObserverPlatform } from "./ObserverPlatform";
import { menuSection, menuSections, type Persona } from "./navigation/registry";
import { personaLabels, personasOf } from "./navigation/personas";
import { RecentWorkAndHandoffs, Retention } from "./WorkspaceActivity";
import { OnboardingWorkspace } from "./OnboardingWorkspace";
import { OnboardBuild } from "./OnboardBuild";
import { TemporalWorkspace } from "./TemporalWorkspace";
import { MarketplaceWorkspace } from "./MarketplaceWorkspace";
import { ControllerWorkspace, type ControllerView } from "./ControllerWorkspace";
import { AdminWorkspace } from "./AdminWorkspace";
import { UseCasesContext } from "./UseCases";
import "./EnterpriseShell.css";
import "./PlaneTheme.css";

const controllerViews: ControllerView[] = ["overview", "universal", "spokes", "registry", "reviews"];
// Section ids come from the menu registry (navigation/sections), so a new section is a new file.
type Section = string;
export function visibleSections(principal: Awaited<ReturnType<typeof api.session>> | undefined): Section[] {
  if (!principal) return [];
  const actions = new Set(principal.actions);
  const result: Section[] = principal.visible_sections?.length
    ? principal.visible_sections.filter(section => ["overview", "control", "build", "execute", "fleet", "releases", "dashboard", "observability", "hitl"].includes(section)) as Section[]
    : ["overview", "releases"];
  if (!principal.visible_sections?.length) {
    if (actions.has("*") || actions.has("control:activate")) result.push("control");
    if (actions.has("*") || actions.has("build:edit")) result.push("build");
    if (actions.has("*") || actions.has("execute:prepare")) result.push("execute");
  }
  if (actions.has("*") || actions.has("control:read")) result.push("control", ...controllerViews.map(view => `controller-${view}`));
  if (actions.has("*") || actions.has("build:read")) result.push("build", "onboard-build");
  if (actions.has("*") || actions.has("execute:read")) result.push("execute");
  if (actions.has("*") || actions.has("execute:read") || actions.has("fleet:read")) result.push("fleet", "dashboard", "observer", "observability", "hitl");
  if (actions.has("*") || actions.has("build:read") || actions.has("control:read")) result.push("dashboard");
  if (actions.has("*") || actions.has("onboarding:read") || actions.has("onboarding:allocate")) result.push("onboarding");
  if (actions.has("*") || actions.has("temporal:read")) result.push("temporal");
  if (actions.has("*") || actions.has("marketplace:read")) result.push("catalogue");
  if (actions.has("*") || actions.has("identity:read")) result.push("admin-users", "admin-personas", "admin-identity");
  if (actions.has("*") || actions.has("settings:read")) result.push("admin-settings");
  return [...new Set(result)];
}
function Guard({ allowed, children, unscoped = false }: { allowed: boolean; children: ReactNode; unscoped?: boolean }) {
  const scope = useScope();
  if (!scope.ref && !unscoped) return <Alert type="info">No authorized scopes are assigned. Ask a platform administrator to assign application access.</Alert>;
  return allowed ? children : <Container header={<Header variant="h1">Access restricted</Header>}><SpaceBetween size="m">
    <div className="restricted-journey"><PlaneMark plane="control" /><div><strong>This workspace requires an assigned role</strong><span>Your role does not include this workspace. No privileged data was requested.</span></div></div>
    <RouterLink to="/">Return to overview</RouterLink>
  </SpaceBetween></Container>;
}
// Each section's start-page card; the persona menu decides which cards show (plan WP CON-2).
const destinationText: Record<string, { description: string; action: string }> = {
  onboarding: { description: "Register a use case, inherit enterprise controls, and bind verified shared services.", action: "Onboard an application" },
  temporal: { description: "Inspect approved Temporal services, queues, worker versions, and exact workflow runs.", action: "Inspect durable workflows" },
  dashboard: { description: "Explore your fleet architecture, health, costs, and models.", action: "Inspect the fleet" },
  control: { description: "Inspect enterprise controls and configure the universal baseline.", action: "Manage controls" },
  build: { description: "Compose a use case under inherited controls, certify, and nominate.", action: "Build an agent system" },
  "onboard-build": { description: "Create a use case or MCP server, link its repository, submit it, and try the agent.", action: "Onboard a build" },
  catalogue: { description: "Inspect approved reusable components and generate an editable project under inherited controls.", action: "Explore approved blueprints" },
  execute: { description: "Review nominated versions, promote exact plans, and verify outcomes.", action: "Review nominations" },
  observability: { description: "Follow resource events, evidence, and connected telemetry.", action: "Investigate activity" },
  hitl: { description: "Inspect requests waiting for a human decision and escalations.", action: "Open the review queue" },
  releases: { description: "Connect AIGP packages and agent releases to registered deployments.", action: "Inspect releases" },
  "admin-users": { description: "Invite users and assign their personas and spokes in the AIGP sign-in pool.", action: "Manage users" },
  "admin-settings": { description: "Set retention defaults and branding; inspect the hardening profile.", action: "Open settings" },
};
// The start page is the persona's Assistant (Welcome replaced, gap 37): the chat, then the persona's own sections.
function AssistantStart({ items, personas, assistant }: { items: WorkspaceNavigationItem[]; personas: Persona[]; assistant: ReactNode }) {
  const destinations = items.filter(item => item.section !== "overview" && destinationText[item.section]);
  const names = personas.map(persona => personaLabels[persona]).join(", ");
  return <SpaceBetween size="l"><Header variant="h1" description={names ? `Your assistant for ${names} work. It reads AIGP configuration and data read only, proposes changes, and never acts.`
    : "No persona is assigned. Ask a platform administrator to assign one."}>Assistant</Header>
    <section aria-label="AIGP assistant" className="assistant-start">{assistant ?? <Alert type="info">Select a use case to ask the assistant.</Alert>}</section>
    {destinations.length > 0 && <Container header={<Header variant="h2">Your sections</Header>}>
      <nav className="welcome-destinations" aria-label="AIGP destinations">{destinations.map(item => <RouterLink key={item.href} to={item.href} data-plane={menuSection(item.section)?.plane}>
        <PlaneMark plane={menuSection(item.section)?.plane ?? item.section} /><div><strong>{item.label}</strong><p>{destinationText[item.section].description}</p><span>{destinationText[item.section].action}</span></div>
      </RouterLink>)}</nav>
    </Container>}
  </SpaceBetween>;
}
function ArchitectureCabinet() {
  const [view, setView] = useState("lifecycle");
  return <HelpPanel header={<Header variant="h2">Architecture</Header>}><SpaceBetween size="l">
    <div className="cabinet-tabs" aria-label="Architecture views">{[
      ["lifecycle", "Lifecycle"], ["request", "Request"], ["evidence", "Evidence"],
    ].map(([id, label]) => <button type="button" key={id} aria-pressed={view === id} onClick={() => setView(id)}>{label}</button>)}</div>
    {view === "lifecycle" && <><ol className="architecture-flow" aria-label="AIGP architecture">
      <li data-plane="control"><strong>Control</strong><span>Enterprise bindings, application profiles, approvals</span></li>
      <li data-plane="build"><strong>Build</strong><span>Agent composition, contracts, validation, signed CI</span></li>
      <li data-plane="execute"><strong>Execute</strong><span>Nomination, reviewed plan, deployment, verification</span></li>
      <li data-plane="fleet"><strong>Fleet</strong><span>Verified releases and adopter runtime observations</span></li>
    </ol><DeliveryMap /></>}
    {view === "request" && <RequestMap compact />}
    {view === "evidence" && <SpaceBetween size="m"><Header variant="h3">Separate evidence planes</Header>
      <ol className="architecture-flow">
        <li><HarnessLink harness="observability">Operational telemetry</HarnessLink><span>Linked traces, logs, metrics, and freshness</span></li>
        <li><HarnessLink harness="identity">Authority audit</HarnessLink><span>Unsampled authentication, authorization, delegation, and review facts</span></li>
        <li><HarnessLink harness="testing">Certification evidence</HarnessLink><span>Capability, artifact, scenario, and provider-bound proofs</span></li>
        <li><HarnessLink harness="aws">Provider activity</HarnessLink><span>Service API actors and bounded resource/request references</span></li>
      </ol><p>A trace or journey reference does not grant authority. An installed capability does not prove configuration, wiring, testing, or a live provider outcome.</p></SpaceBetween>}
    <div className="architecture-foundation"><strong>Provider-neutral SDK and adopter ports</strong><p>Identity · authorization · capability profiles · CI · deployment · evidence · runtime inventory</p></div>
    <ExpandableSection headerText="Inspect ownership and adoption">
      <p>The Console composes owner capabilities. AWS hosting and the reference worker are adapters; they do not define the enterprise's agents.</p>
      <div className="harness-link-list"><HarnessLink harness="core">Composition core</HarnessLink><HarnessLink harness="config">Configuration</HarnessLink>
        <HarnessLink harness="testing">Certification</HarnessLink></div>
    </ExpandableSection><PortfolioLink />
  </SpaceBetween></HelpPanel>;
}
function GuidesCabinet({ section }: { section: string }) {
  const content: Record<string, { title: string; steps: string[] }> = {
    control: { title: "Govern a capability", steps: ["Select a capability and its owner profile references.", "Save the universal controls that application profiles must retain.", "Create, resolve, and simulate an application profile draft.", "Activate its exact digest. Existing builds must rebind and recertify."] },
    build: { title: "Build and nominate", steps: ["Inspect the locked inherited controls.", "Apply a use case, owner, registered runtime, SDK, orchestration, identity, budget and required gates.", "Compose agents, connections and their contracts.", "Review editable configuration and the starter bundle.", "Validate and submit to CI. Certification binds the applied setup and every required gate.", `Nominate the signed candidate for a target. The ${personaLabels.executor} persona owns execution.`] },
    execute: { title: "Deploy an exact plan", steps: ["Select a nominated candidate and its target.", "Prepare and inspect readiness, effects, source, and controls.", "Approve the exact unexpired plan.", "Execute and inspect independent verification.", "Use Dashboards to distinguish deployment evidence from current activity.", "Retire an unused nomination to withdraw it from promotion; existing deployments remain in the lineage."] },
    dashboard: { title: "Inspect architecture and health", steps: ["Choose a dashboard. Fleet architecture starts with no group selected.", "Choose an architectural group, then a capability.", "Select an instance to inspect its version, original owner, use case and cost provenance.", "Follow linked events and evidence in the resource inspector.", "Switch to Health & attention, FinOps or Models for focused observations.", "Missing or expired evidence requires an adopter observation; it is not a healthy result."] },
    observability: { title: "Follow operational evidence", steps: ["Find an authorized resource by name, capability or reference.", "Inspect persisted events, bounded trace spans, redacted logs and verification evidence.", "Follow source, observation time and lineage before interpreting a result.", "Native traces and logs require an adopter telemetry adapter."] },
    hitl: { title: "Resolve human decisions", steps: ["Inspect waiting reviews, expiry and escalation.", "Select a review and inspect its exact digest and lineage.", "Review a reason and decision before applying it.", `The ${personaLabels.executor} persona needs explicit decision authority and a configured adopter resolver.`, "A stale decision requires a fresh review; no helper response resolves it automatically."] },
    fleet: { title: "Inspect a deployment", steps: ["Identify the current release, target, owner, and source.", "Check observation time and freshness.", "Inspect the certified setup and immutable lineage.", "Unknown runtime activity requires an adopter inventory connection."] },
    releases: { title: "Inspect platform and agents", steps: ["AIGP platform lists immutable signed SDK packages.", "Deployed agents shows verified system releases and superseded versions.", "Inspect source, controls, owner, environment, and evidence."] },
  };
  const guide = content[section] ?? { title: "Choose your workspace", steps: [`${personaLabels.admin}: manage users, personas, spokes, identity providers and settings.`, `${personaLabels.controller}: govern universal controls, spoke controls and candidate reviews.`, `${personaLabels.builder}: compose, validate, certify, and nominate.`, `${personaLabels.executor}: review, approve, promote, execute, and verify.`, `${personaLabels.superuser}: sees every persona menu; each action still needs its grant.`, "Choose one application/environment pair. Your granted scopes determine access."] };
  const harnesses: Record<string, string[]> = {
    control: ["gateway", "identity", "policies", "contracts", "guardrails", "context", "finops", "hitl", "observability", "health"],
    build: ["core", "config", "registry", "prompts", "orchestration", "inference", "memory", "rag", "ci", "testing"],
    execute: ["cd", "deployment", "iam", "health", "testing"],
    fleet: ["health", "observability", "agentcore_runtime"],
    dashboard: ["core", "gateway", "registry", "identity", "health", "finops", "inference"],
    observability: ["observability", "health", "testing"],
    hitl: ["hitl", "identity", "policies"],
    releases: ["ci", "cd", "testing"],
  };
  return <HelpPanel header={<Header variant="h2">Guides</Header>}><SpaceBetween size="m"><Header variant="h3">{guide.title}</Header><ol className="guide-steps">{guide.steps.map(step => <li key={step}>{step}</li>)}</ol>
    <ExpandableSection headerText="Explore the owning capabilities"><div className="harness-link-list">{(harnesses[section] ?? ["core", "identity", "testing"]).map(harness =>
      <HarnessLink key={harness} harness={harness}>{harness.replaceAll("_", " ")}</HarnessLink>)}</div></ExpandableSection>
  </SpaceBetween></HelpPanel>;
}
function LineageCabinet() {
  return <HelpPanel header={<Header variant="h2">Lineage</Header>}><SpaceBetween size="m">
    <Lineage refs={[{ label: "Source", value: "Exact revision" }, { label: "Controls", value: "Active profile + universal digest" }, { label: "Build", value: "Certified system snapshot" }, { label: "Nomination", value: "Builder + target" }, { label: "Decision", value: "Human approval + exact plan" }, { label: "Execution", value: "Provider operation + evidence" }]} />
    <ExpandableSection headerText="Inspect lineage rules"><p>Select a deployment in Execute or Fleet to inspect its actual references, certified setup, actor, and evidence. Cleanup preserves this history.</p>
      <div className="harness-link-list"><HarnessLink harness="ci">Artifact binding</HarnessLink><HarnessLink harness="cd">Promotion history</HarnessLink><HarnessLink harness="identity">Decision authority</HarnessLink></div>
    </ExpandableSection>
  </SpaceBetween></HelpPanel>;
}
// The profile banner above the top bar (prototype Console tab). The text restates docs/production-hardening.md;
// the values themselves stay on Settings, which needs settings:read.
function ProfileBanner({ profile, canReadSettings }: { profile: "demo" | "production"; canReadSettings: boolean }) {
  const demo = profile === "demo";
  return <div className="profile-banner" data-profile={profile} role="note" aria-label="Active profile">
    <strong>{demo ? "Demo profile" : "Production profile"}</strong>
    <span>{demo ? "Approved demo relaxations are on. Production hardening is off." : "Production hardening is on."}</span>
    <Popover header={demo ? "Why the demo profile" : "Why the production profile"} position="bottom" size="medium" triggerType="custom" dismissAriaLabel="Close"
      content={<SpaceBetween size="s">
        <p>{demo ? "The demo profile keeps every Control, Build and Execution feature. It only lowers what a hardened production service needs and a demo does not: archived data, immutable and signed artifacts, and release ceremony."
          : "The production profile turns on archived data, immutable and signed artifacts, and release ceremony."}</p>
        <p>Security checks do not change between profiles. One file, production/hardening.toml, holds the active profile and every difference between the two.</p>
        {canReadSettings && <RouterLink to="/admin/settings">See the profile values in Settings</RouterLink>}
      </SpaceBetween>}>
      <button type="button" className="profile-banner-why">Why?</button>
    </Popover>
  </div>;
}
// The signed-in Console: loads scopes and the session, then renders the shell and routes.
export function App() {
  const location = useLocation(), navigate = useNavigate(), session = useSession();
  const scopes = useQuery({ queryKey: ["scopes"], queryFn: api.scopes });
  const principal = useQuery({ queryKey: ["session"], queryFn: api.session });
  const [selected, setSelected] = useState(new URLSearchParams(location.search).get("application") ?? sessionStorage.getItem("aigp.console.scope") ?? "");
  const [navigationOpen, setNavigationOpen] = useState(window.innerWidth >= 688);
  const [drawerId, setDrawerId] = useState<string | null>(null);
  const [inspectedHarness, setInspectedHarness] = useState("core");
  const [assistantReview, setAssistantReview] = useState<api.AssistantProposal | null>(null);
  const [assistantBuildContext, setAssistantBuildContext] = useState<AssistantBuildContext | null>(null);
  const [assistantControlContext, setAssistantControlContext] = useState<AssistantControlContext | null>(null);
  const dispatching = useIsMutating() > 0;
  const sections = visibleSections(principal.error ? undefined : principal.data);
  const authorizedScopes = uniqueScopeRefs(scopes.data ?? []);
  const options = workspaceOptions(authorizedScopes);
  const selectedScope = authorizedScopes.find(item => item.safe_ref === selected);
  const selectedApplication = selectedScope?.scope_type === "application" ? selectedScope : selectedScope?.scope_type === "environment"
    ? authorizedScopes.find(item => item.scope_type === "application" && applicationEnvironment(authorizedScopes, item)?.safe_ref === selectedScope.safe_ref)
    : undefined;
  const scope = selectedApplication ?? authorizedScopes.find(item => item.safe_ref === options[0]?.value);
  const application = scope?.scope_type === "application" ? scope : undefined;
  const environment = applicationEnvironment(authorizedScopes, application) ?? (scope?.scope_type === "environment" ? scope : undefined);
  const allocated = application && "application_ref" in application && "environment_ref" in application
    ? application as typeof application & { application_ref: string; environment_ref: string } : undefined;
  const canonicalApplication = allocated?.application_ref ?? application?.safe_ref ?? "";
  const canonicalEnvironment = allocated?.environment_ref ?? environment?.safe_ref ?? "";
  const current = location.pathname.split("/")[1] || "overview";
  const legacyFleetParameters = new URLSearchParams(location.search);
  if (!legacyFleetParameters.has("dashboard")) legacyFleetParameters.set("dashboard", "fleet");
  const actions = new Set((principal.error ? [] : principal.data?.actions ?? []).filter(action => {
    const grants = principal.data?.action_scope_refs;
    if (!grants) return true;
    const onboardingAction = action.startsWith("onboarding:") || action.startsWith("contracts:") || action.startsWith("configuration:");
    const allocatedAction = onboardingAction || action.startsWith("health:") || action.startsWith("observability:")
      || action.startsWith("registry:") || action.startsWith("asset:") || action.startsWith("marketplace:") || action === "fleet:read";
    const required = allocatedAction && allocated ? [allocated.safe_ref]
      : action.startsWith("execute:") || action.startsWith("hitl:") || action.startsWith("temporal:") || onboardingAction || action === "fleet:read" || action === "build:nominate"
        ? [application?.safe_ref, canonicalEnvironment] : [application?.safe_ref ?? scope?.safe_ref];
    return required.every(ref => ref && (grants[action]?.includes(ref) || grants[action]?.includes("*")));
  }));
  const canAllocate = !principal.error && Boolean(principal.data
    && (principal.data.actions.includes("*") || principal.data.actions.includes("onboarding:allocate"))
    && (!principal.data.action_scope_refs || (principal.data.action_scope_refs["onboarding:allocate"] ?? principal.data.action_scope_refs["*"] ?? []).some(ref => ref === "*" || ref.startsWith("organisation:"))));
  function selectUseCase(safeRef: string) {
    if (dispatching || principal.error || scopes.error || !options.some(item => item.value === safeRef)) return;
    if (safeRef === scope?.safe_ref) {
      setSelected(safeRef);
      sessionStorage.setItem("aigp.console.scope", safeRef);
      return;
    }
    setAssistantReview(null);
    setAssistantBuildContext(null);
    setAssistantControlContext(null);
    setDrawerId(null);
    setSelected(safeRef);
    sessionStorage.setItem("aigp.console.scope", safeRef);
    const query = new URLSearchParams(location.search);
    const nextApplication = authorizedScopes.find(item => item.safe_ref === safeRef);
    const nextEnvironment = applicationEnvironment(authorizedScopes, nextApplication)?.safe_ref
      ?? (nextApplication && "environment_ref" in nextApplication ? String(nextApplication.environment_ref) : "");
    query.set("application", safeRef);
    if (nextEnvironment) query.set("environment", nextEnvironment); else query.delete("environment");
    for (const field of ["resource", "asset", "review", "nomination", "service", "namespace", "queue", "workflow", "run", "system"])
      query.delete(field);
    if (query.toString() !== new URLSearchParams(location.search).toString())
      navigate({ pathname: location.pathname, search: query.toString(), hash: location.hash }, { replace: true });
  }
  const principalActions = new Set(principal.error ? [] : principal.data?.actions ?? []);
  const allowed = (section: Section) => {
    // Unscoped workspaces (their API reads take no scope) check the session's actions, not the selected scope's grants.
    const sectionAuthority = section === "dashboard" || section.startsWith("admin-") ? principalActions : actions;
    return sections.includes(section) && (section === "overview" || section === "onboarding" && canAllocate
      || sectionAuthority.has("*") || (menuSection(section)?.actions ?? []).some(action => sectionAuthority.has(action)));
  };
  // The hardening profile banner (gap 24); hidden only when the session does not report a profile.
  const profile = principal.error ? undefined : principal.data?.hardening_profile;
  const personas = personasOf(principal.error ? [] : principal.data?.console_roles, principal.error ? [] : principal.data?.actions);
  useEffect(() => {
    const root = document.querySelector("main");
    if (!root) return;
    const correctNavigation = () => root.querySelectorAll("nav[aria-orientation]").forEach(node => node.removeAttribute("aria-orientation"));
    correctNavigation(); const observer = new MutationObserver(correctNavigation);
    observer.observe(root, { childList: true, subtree: true }); return () => observer.disconnect();
  }, []);
  useEffect(() => { setAssistantReview(null); }, [scope?.safe_ref, session.name]);
  // A persona's left menu lists only its own sections; the action grants still decide each route.
  const navigation = menuSections.filter(section => section.group && allowed(section.id)
    && section.personas.some(persona => personas.includes(persona))).map(section => ({ section: section.id, label: section.label, href: section.href }));
  useEffect(() => { setDrawerId(null); }, [location.pathname, location.search]);
  const harnessEntry = platformCatalog.find(entry => entry.name === inspectedHarness)!;
  const helperSection = assistantSection(location.pathname, location.search);
  const helperApplication = ["dashboard", "health", "finops", "models", "traces"].includes(helperSection)
    ? allocated?.safe_ref ?? canonicalApplication : canonicalApplication;
  const assistant = application && !principal.error ? <AssistantCabinet key={`${scope?.safe_ref}:${helperSection}:${assistantBuildContext?.systemRef}:${assistantBuildContext?.systemDigest}:${assistantBuildContext?.setupDigest}:${assistantBuildContext?.governanceDigest}:${assistantControlContext?.mode}:${assistantControlContext?.capability}:${assistantControlContext?.governanceDigest}:${session.name}`} section={helperSection} applicationRef={helperApplication} environment={canonicalEnvironment} systemRef={assistantBuildContext?.systemRef} controlMode={assistantControlContext?.mode} controlCapability={assistantControlContext?.capability} onReview={proposal => {
          if (!proposal.can_apply || !["control", "build"].includes(proposal.section) || proposal.application_ref !== canonicalApplication)
            return "This proposal is not applicable to your current workspace. Ask again in the selected application.";
          if (proposal.section === "build" && (!assistantBuildContext || proposal.system_ref !== assistantBuildContext.systemRef
            || proposal.system_digest !== assistantBuildContext.systemDigest || proposal.build_setup_digest !== assistantBuildContext.setupDigest
            || proposal.governance_digest !== assistantBuildContext.governanceDigest))
            return "The selected system, delivery setup or inherited controls changed. Request a fresh Build proposal.";
          if (proposal.section === "control" && (!assistantControlContext || proposal.control_mode !== assistantControlContext.mode
            || proposal.governance_digest !== assistantControlContext.governanceDigest
            || (proposal.control_capability ?? null) !== (assistantControlContext.capability ?? null)))
            return "The selected Control editor or baseline changed. Request a fresh Control proposal.";
          setAssistantReview(proposal); setDrawerId(null);
          navigate(proposal.section === "control" && proposal.control_capability
            ? `/control?view=configure&capability=${encodeURIComponent(proposal.control_capability)}`
            : `/${proposal.section}?workflow=${proposal.section === "control" ? "configure" : "bundle"}`);
        }} /> : null;
  return <HarnessInspectionContext.Provider value={allowed("releases") ? harness => {
    setInspectedHarness(harness); setDrawerId("harness");
  } : null}><div className="enterprise-console" data-plane={current}><div id="console-header">{profile && <ProfileBanner profile={profile} canReadSettings={allowed("admin-settings")} />}<TopNavigation identity={{ href: "/", title: "AIGP", onFollow: event => { event.preventDefault(); navigate("/"); } }}
    i18nStrings={{ overflowMenuTriggerText: "More options", overflowMenuTitleText: "Console options", overflowMenuDismissIconAriaLabel: "Close options", overflowMenuBackIconAriaLabel: "Back to options" }}
    utilities={[{ type: "button", text: session.config.mode === "development" ? "Local development" : `Console ${session.config.version}`, href: "/releases", onFollow: event => { event.preventDefault(); navigate("/releases"); } },
      ...(session.config.mode === "development" ? [] : [{ type: "menu-dropdown" as const, text: session.name, ariaLabel: `Account menu ${session.name}`, iconName: "user-profile" as const, items: [{ id: "logout", text: "Sign out" }], onItemClick: () => { void session.logout(); } }])]} /></div>
    <AppLayout headerSelector="#console-header" minContentWidth={0} navigationOpen={navigationOpen} onNavigationChange={({ detail }) => setNavigationOpen(detail.open)}
      ariaLabels={{ navigation: "Console navigation", navigationToggle: "Open navigation", navigationClose: "Close navigation", drawers: "Knowledge cabinets", drawersOverflow: "More cabinets" }}
      activeDrawerId={drawerId} onDrawerChange={({ detail }) => setDrawerId(detail.activeDrawerId)}
      drawers={[
        ...(assistant && current !== "overview" ? [{ id: "assistant", content: assistant, trigger: { iconName: "gen-ai" as const }, defaultSize: 430, resizable: true, ariaLabels: { drawerName: "AIGP assistant", triggerButton: "AIGP assistant", closeButton: "Close AIGP assistant", resizeHandle: "Resize AIGP assistant" } }] : []),
        { id: "architecture", content: <ArchitectureCabinet />, trigger: { iconName: "share" }, defaultSize: 360, resizable: true, ariaLabels: { drawerName: "Architecture cabinet", triggerButton: "Architecture cabinet", closeButton: "Close architecture cabinet", resizeHandle: "Resize architecture cabinet" } },
        { id: "guides", content: <GuidesCabinet section={current} />, trigger: { iconName: "status-info" }, defaultSize: 360, resizable: true, ariaLabels: { drawerName: "Guides cabinet", triggerButton: "Guides cabinet", closeButton: "Close guides cabinet", resizeHandle: "Resize guides cabinet" } },
        { id: "lineage", content: <LineageCabinet />, trigger: { iconName: "search" }, defaultSize: 360, resizable: true, ariaLabels: { drawerName: "Lineage cabinet", triggerButton: "Lineage cabinet", closeButton: "Close lineage cabinet", resizeHandle: "Resize lineage cabinet" } },
        ...(allowed("releases") ? [{ id: "harness", content: <div className="harness-cabinet"><HarnessDetail key={harnessEntry.name} entry={harnessEntry} /></div>, trigger: { iconName: "folder" as const }, defaultSize: 500, resizable: true, ariaLabels: { drawerName: "Capability details cabinet", triggerButton: "Capability details cabinet", closeButton: "Close capability details cabinet", resizeHandle: "Resize capability details cabinet" } }] : []),
      ]}
      navigation={<EnterpriseNavigation items={navigation} personas={personas} scope={application && !principal.error && !scopes.error ? `${application.display_name} · ${environment?.display_name ?? allocated?.environment_ref ?? application.environment ?? "unassigned"}` : "no use case selected"}
        currentPath={location.pathname} onNavigate={() => { if (window.innerWidth < 688) setNavigationOpen(false); }} />}
      breadcrumbs={<BreadcrumbGroup ariaLabel="Breadcrumbs" items={current === "overview" ? [{ text: "Assistant", href: "/" }] : [{ text: "AIGP", href: "/" }, { text: menuSection(current)?.label ?? current, href: location.pathname }]} onFollow={event => { event.preventDefault(); navigate(event.detail.href); }} />}
      content={<SpaceBetween className="console-content" size="l">
        {location.pathname !== "/dashboard" && <div className="enterprise-workspace-bar" aria-label="Selected use case"><div><Box variant="awsui-key-label">Selected use case</Box><Select ariaLabel="Authorized scope" filteringType="auto" disabled={dispatching || Boolean(principal.error || scopes.error)} selectedOption={options.find(item => item.value === scope?.safe_ref) ?? null} options={principal.error || scopes.error ? [] : options}
        onChange={({ detail }) => selectUseCase(detail.selectedOption.value!)}
        loadingText="Loading workspaces" statusType={scopes.isLoading ? "loading" : "finished"} placeholder="Select an application" /></div>
        <div className="use-case-context" aria-label="Use case context">
          {application && !principal.error && !scopes.error ? <><strong>{application.display_name}</strong>
            <span className="use-case-context-environment">Environment: {environment?.display_name ?? allocated?.environment_ref ?? application.environment ?? "unassigned"}</span>
            <small>{canonicalApplication}</small></> : <strong>No use case selected</strong>}
          {allowed("dashboard") && <RouterLink to="/dashboard?dashboard=usecases">View use cases</RouterLink>}
        </div>
        {principal.data && <div className="role-label"><span>Persona</span><div className="role-assignments">{personas.map(persona => <strong key={persona} data-role={persona}>{personaLabels[persona]}</strong>)}</div></div>}</div>}
        <ErrorMessage error={scopes.error ?? principal.error} retry={() => { void scopes.refetch(); void principal.refetch(); }} />
        {scopes.isLoading || principal.isLoading ? <Spinner /> : scopes.error || principal.error ? null :
          <ScopeContext.Provider value={{ ref: allocated?.safe_ref ?? environment?.safe_ref ?? scope?.safe_ref ?? "", applicationRef: canonicalApplication,
            authorityApplicationRef: allocated?.safe_ref ?? canonicalApplication, environmentRef: canonicalEnvironment, actions }}>
            <UseCasesContext.Provider value={{ scopes: authorizedScopes, selectedScopeRef: scope?.safe_ref ?? "", onSelect: selectUseCase, disabled: dispatching, principal: principal.data }}>
            <AssistantReviewContext.Provider value={{ proposal: assistantReview, clear: () => setAssistantReview(null), setBuildContext: setAssistantBuildContext, setControlContext: setAssistantControlContext }}><Routes key={scope?.safe_ref ?? "allocation"}>
              <Route path="/" element={<Guard allowed={allowed("overview")} unscoped><AssistantStart items={navigation} personas={personas} assistant={assistant} /></Guard>} />
              <Route path="/onboarding" element={<Guard allowed={allowed("onboarding")} unscoped={canAllocate}><OnboardingWorkspace canAllocate={canAllocate} /></Guard>} />
              <Route path="/temporal" element={<Guard allowed={allowed("temporal")}><TemporalWorkspace /></Guard>} />
              <Route path="/dashboard" element={<Guard allowed={allowed("dashboard")} unscoped><OperationsDashboard activitiesContent={<RecentWorkAndHandoffs />} maintenanceContent={<Retention />} /></Guard>} />
              <Route path="/control" element={<Guard allowed={allowed("control")}><ControlPlane /></Guard>} />
              {controllerViews.map(view => <Route key={view} path={`/controller/${view}`}
                element={<Guard allowed={allowed(`controller-${view}`)}><ControllerWorkspace view={view} /></Guard>} />)}
              <Route path="/build" element={<Guard allowed={allowed("build")}><BuildPlane /></Guard>} />
              <Route path="/build/onboard" element={<Guard allowed={allowed("onboard-build")} unscoped><OnboardBuild /></Guard>} />
              <Route path="/catalogue" element={<Guard allowed={allowed("catalogue")}><MarketplaceWorkspace /></Guard>} />
              <Route path="/execute" element={<Guard allowed={allowed("execute")}><ExecutePlane /></Guard>} />
              <Route path="/fleet" element={<Guard allowed={allowed("fleet")}><Navigate replace to={{ pathname: "/dashboard", search: legacyFleetParameters.toString(), hash: location.hash }} /></Guard>} />
              <Route path="/observer" element={<Guard allowed={allowed("observer")}><ObserverPlatform /></Guard>} />
              <Route path="/observability" element={<Guard allowed={allowed("observability")}><Observability /></Guard>} />
              <Route path="/hitl" element={<Guard allowed={allowed("hitl")}><HumanReviewPlane /></Guard>} />
              <Route path="/releases" element={<Guard allowed={allowed("releases")}><Releases /></Guard>} />
              {(["users", "personas", "identity", "settings"] as const).map(view => <Route key={view} path={`/admin/${view}`}
                element={<Guard allowed={allowed(`admin-${view}`)} unscoped><AdminWorkspace view={view} /></Guard>} />)}
              <Route path="*" element={<Container><Empty>This page does not exist. <RouterLink to="/">Open the overview</RouterLink>.</Empty></Container>} />
            </Routes></AssistantReviewContext.Provider>
            </UseCasesContext.Provider>
          </ScopeContext.Provider>}
      </SpaceBetween>} />
  </div></HarnessInspectionContext.Provider>;
}
