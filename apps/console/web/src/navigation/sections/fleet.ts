import type { MenuSection } from "../registry";

export const section: MenuSection = { id: "fleet", label: "Dashboards", order: 120, href: "/fleet", access: "Read access", plane: "fleet", actions: ["fleet:read", "execute:read"],
  personas: [] };
