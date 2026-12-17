// Menu section "Platform view" (/observer), one file per section so the registry reads it as data. Listed for: executor.
import type { MenuSection } from "../registry";

// Plan WP OBS-1: the Execute persona's platform view across use cases (health, cost, quality, findings, links).
export const section: MenuSection = { id: "observer", label: "Platform view", group: "operate", order: 85, href: "/observer", access: "Read access", plane: "fleet",
  actions: ["fleet:read", "execute:read"],
  personas: ["executor"] };
