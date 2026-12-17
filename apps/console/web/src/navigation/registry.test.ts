// Unit tests for the menu registry: order, groups, labels, visibility actions and refusals.
import { describe, expect, it } from "vitest";
import { buildRegistry, menuGroups, menuSections, type MenuSection, type Persona } from "./registry";
import { personaLabels } from "./personas";
import { personasOf } from "./personas";

const entry = (id: string, order: number, group?: MenuSection["group"]): { section: MenuSection } =>
  ({ section: { id, label: id, group, order, href: `/${id}`, access: "All roles", plane: "fleet", actions: [], personas: ["executor"] } });

describe("menu section registry", () => {
  it("keeps the menu order, groups and labels of the hand-written navigation", () => {
    const menu = menuGroups.map(group => [group.label, menuSections.filter(section => section.group === group.id).map(section => section.label)]);
    expect(menu).toEqual([
      ["Start and inspect", ["Assistant", "Dashboards"]],
      ["Govern and build", ["Control", "Controller overview", "Universal controls", "Spoke controls", "Registry", "Candidate reviews", "Application onboarding", "Blueprint catalogue", "Onboard a build", "Build"]],
      ["Operate", ["Execute", "Durable workflows", "Platform view", "Observability", "Human review", "Users", "Personas and spokes", "Identity providers", "Settings"]],
      ["Platform library", ["Releases"]],
    ]);
    expect(menuSections.find(section => section.id === "fleet")?.group).toBeUndefined();
  });

  it("keeps every section's visibility actions", () => {
    expect(Object.fromEntries(menuSections.map(section => [section.id, section.actions]))).toEqual({
      overview: [], dashboard: ["fleet:read", "execute:read", "build:read", "control:read"], control: ["control:read"],
      onboarding: ["onboarding:read"], catalogue: ["marketplace:read"], build: ["build:read"], "onboard-build": ["build:read"], execute: ["execute:read"],
      temporal: ["temporal:read"], observer: ["fleet:read", "execute:read"], observability: ["fleet:read", "execute:read"], hitl: ["fleet:read", "execute:read"],
      releases: ["releases:read", "build:read"], fleet: ["fleet:read", "execute:read"],
      "controller-overview": ["control:read"], "controller-universal": ["control:read"], "controller-spokes": ["control:read"],
      "controller-registry": ["control:read"], "controller-reviews": ["control:read"],
      "admin-users": ["identity:read"], "admin-personas": ["identity:read"], "admin-identity": ["identity:read"],
      "admin-settings": ["settings:read"],
    });
  });

  it("sorts by order and refuses duplicate ids, duplicate orders and unknown groups", () => {
    expect(buildRegistry({ b: entry("b", 2, "start"), a: entry("a", 1, "start") }).map(section => section.id)).toEqual(["a", "b"]);
    expect(() => buildRegistry({ a: entry("a", 1), b: entry("a", 2) })).toThrow("Duplicate menu section id");
    expect(() => buildRegistry({ a: entry("a", 1), b: entry("b", 1) })).toThrow("Duplicate menu section order");
    expect(() => buildRegistry({ a: entry("a", 1, "nowhere" as MenuSection["group"]) })).toThrow("Unknown menu group");
    expect(() => buildRegistry({ a: { section: { ...entry("a", 1, "start").section, personas: [] } } })).toThrow("Menu section has no persona");
    expect(() => buildRegistry({ a: { section: { ...entry("a", 1, "start").section, personas: ["nobody" as Persona] } } })).toThrow("Unknown persona");
  });
});

describe("menu per persona (plan WP CON-2)", () => {
  const menu = (persona: Persona) => menuSections.filter(section => section.group && section.personas.includes(persona)).map(section => section.label);

  it("shows each persona only its own sections, Assistant first", () => {
    expect(Object.fromEntries((Object.keys(personaLabels) as Persona[]).map(persona => [persona, menu(persona)]))).toMatchInlineSnapshot(`
      {
        "admin": [
          "Assistant",
          "Users",
          "Personas and spokes",
          "Identity providers",
          "Settings",
        ],
        "builder": [
          "Assistant",
          "Blueprint catalogue",
          "Onboard a build",
          "Build",
          "Releases",
        ],
        "controller": [
          "Assistant",
          "Control",
          "Controller overview",
          "Universal controls",
          "Spoke controls",
          "Registry",
          "Candidate reviews",
          "Blueprint catalogue",
        ],
        "executor": [
          "Assistant",
          "Dashboards",
          "Application onboarding",
          "Execute",
          "Durable workflows",
          "Platform view",
          "Observability",
          "Human review",
        ],
        "superuser": [
          "Assistant",
        ],
      }
    `);
  });

  it("maps today's session roles and the live console-* groups to personas, and unknown roles to none", () => {
    expect(personasOf(["admin", "builder", "operator"])).toEqual(["controller", "builder", "executor"]);
    expect(personasOf(["console-admin", "console-operator", "console-unknown"])).toEqual(["controller", "executor"]);
    expect(personasOf(["aigp-console-admin", "spoke-demo"])).toEqual([]);
    expect(personasOf(undefined)).toEqual([]);
    expect(personasOf(["identity-admin", "console-identity-admin"])).toEqual(["admin"]);
    expect(personasOf([], ["*"])).toEqual(["admin", "controller", "builder", "executor", "superuser"]);
    expect(personasOf(["superuser"])).toEqual(["admin", "controller", "builder", "executor", "superuser"]);
  });
});
