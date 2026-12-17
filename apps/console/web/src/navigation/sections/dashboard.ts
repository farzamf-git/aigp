// Menu section "Dashboards" (/dashboard), one file per section so the registry reads it as data. Listed for: executor.
import type { MenuSection } from "../registry";

export const section: MenuSection = { id: "dashboard", label: "Dashboards", group: "start", order: 20, href: "/dashboard", access: "Scoped views", plane: "fleet",
  actions: ["fleet:read", "execute:read", "build:read", "control:read"],
  personas: ["executor"] };
