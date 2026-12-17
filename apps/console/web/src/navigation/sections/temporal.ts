import type { MenuSection } from "../registry";

export const section: MenuSection = { id: "temporal", label: "Durable workflows", group: "operate", order: 80, href: "/temporal", access: "Operations grants", plane: "fleet",
  actions: ["temporal:read"],
  personas: ["executor"] };
