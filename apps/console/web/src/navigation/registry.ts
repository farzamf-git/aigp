// Console menu registry: persona and section types, menu groups, and the section list loaded from ./sections.
import { personaLabels } from "./personas";

// Menu as data (plan WP CON-1 PR 1, section 8.4): each menu section is one file in ./sections,
// so a new section adds a file and never edits EnterpriseNavigation.tsx or this registry.
export type MenuGroup = "start" | "govern" | "operate" | "library";
// The five personas (docs/platform-planes.md, Console menus per persona); personas.ts maps session roles to them.
// Owner decision 12 Dec: Control, Execute, Build, Owner (platform; key `admin`) and the super user, who sees every menu.
// Their display names live once, in personas.ts `personaLabels`.
export type Persona = "admin" | "controller" | "builder" | "executor" | "superuser";

// One left-menu entry, declared in its own ./sections file.
export type MenuSection = {
  id: string;
  label: string;
  // Omitted for routes that exist but are not in the left menu (the legacy fleet redirect).
  group?: MenuGroup;
  // Position inside the menu; unique across all sections.
  order: number;
  href: string;
  access: string;
  plane: string;
  // Any one of these actions makes the section visible to a principal.
  actions: string[];
  // The personas whose left menu lists this section (plan WP CON-2); actions still gate the route.
  personas: Persona[];
};

// The left menu's groups, in display order.
export const menuGroups: { id: MenuGroup; label: string }[] = [
  { id: "start", label: "Start and inspect" },
  { id: "govern", label: "Govern and build" },
  { id: "operate", label: "Operate" },
  { id: "library", label: "Platform library" },
];

// The left menu groups sections by the persona that owns them (prototype Console tab, owner decision 12 Dec, B0):
// a section sits under the first persona in its `personas` list that the reader holds. The super user has no group
// of its own; it holds every persona, so it sees every group.
export const personaGroups: { persona: Exclude<Persona, "superuser">; label: string; plane: string }[] = ([
  ["admin", "admin"], ["controller", "control"], ["builder", "build"], ["executor", "execute"],
] as const).map(([persona, plane]) => ({ persona, label: personaLabels[persona], plane }));

// Sort the sections by order and refuse duplicate ids or orders, unknown groups and unknown or missing personas.
export function buildRegistry(modules: Record<string, { section: MenuSection }>): MenuSection[] {
  const sections = Object.values(modules).map(module => module.section).sort((left, right) => left.order - right.order);
  const ids = new Set<string>(), orders = new Set<number>();
  for (const section of sections) {
    if (ids.has(section.id)) throw new Error(`Duplicate menu section id: ${section.id}`);
    if (orders.has(section.order)) throw new Error(`Duplicate menu section order: ${section.order} (${section.id})`);
    if (section.group && !menuGroups.some(group => group.id === section.group)) throw new Error(`Unknown menu group: ${section.group} (${section.id})`);
    if (section.group && !section.personas.length) throw new Error(`Menu section has no persona: ${section.id}`);
    for (const persona of section.personas) if (!(persona in personaLabels)) throw new Error(`Unknown persona: ${persona} (${section.id})`);
    ids.add(section.id); orders.add(section.order);
  }
  return sections;
}

// Every section file under ./sections, checked once at load; menuSection finds one by id.
export const menuSections = buildRegistry(import.meta.glob<{ section: MenuSection }>("./sections/*.ts", { eager: true }));
export const menuSection = (id: string) => menuSections.find(section => section.id === id);
