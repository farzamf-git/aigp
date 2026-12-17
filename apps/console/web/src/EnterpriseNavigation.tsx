// Console side navigation: the persona-grouped menu and the selected scope.
import { Link } from "react-router-dom";
import { menuSection, personaGroups, type Persona } from "./navigation/registry";
import "./EnterpriseNavigation.css";

// One menu link: its section id, label and route.
export type WorkspaceNavigationItem = {
  section: string;
  label: string;
  href: string;
};

// Persona-grouped side navigation (prototype Console tab): Start holds the assistant, then one group per persona the
// reader holds, each section under the first of its personas the reader has. The footer names the selected scope.
export function EnterpriseNavigation({ items, personas, scope, currentPath, onNavigate }: {
  items: WorkspaceNavigationItem[];
  personas: Persona[];
  scope: string;
  currentPath: string;
  onNavigate: () => void;
}) {
  const owner = (item: WorkspaceNavigationItem) => menuSection(item.section)?.personas.find(persona => personas.includes(persona));
  const groups = [
    { key: "start", label: "Start", plane: "start", entries: items.filter(item => item.section === "overview") },
    ...personaGroups.map(group => ({ key: group.persona, label: group.label, plane: group.plane,
      entries: items.filter(item => item.section !== "overview" && owner(item) === group.persona) })),
  ];
  return <nav className="enterprise-navigation" aria-label="AIGP workspaces">
    <Link className="enterprise-navigation-brand" to="/" onClick={onNavigate}>
      <strong>AIGP</strong><span>Enterprise agent platform</span>
    </Link>
    {groups.map(group => group.entries.length ? <section key={group.key} aria-label={group.label}>
      <h2 data-plane={group.plane}>{group.label}</h2>
      <ul>{group.entries.map(item => <li key={item.section}>
        <Link to={item.href} aria-label={item.label}
          aria-describedby={`nav-access-${item.section}`}
          aria-current={item.href === currentPath ? "page" : undefined}
          data-plane={menuSection(item.section)?.plane ?? item.section}
          onClick={event => {
            if (!event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) onNavigate();
          }}>
          <span className="enterprise-navigation-dot" aria-hidden="true" />
          <span className="enterprise-navigation-label">{item.label}</span>
        </Link>
        <span id={`nav-access-${item.section}`} className="enterprise-navigation-access">{menuSection(item.section)?.access}</span>
      </li>)}</ul>
    </section> : null)}
    <p className="enterprise-navigation-scope">Scope: {scope}</p>
  </nav>;
}
