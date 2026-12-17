// Menu section "Observability" (/observability), one file per section so the registry reads it as data. Listed for: executor.
import type { MenuSection } from "../registry";

export const section: MenuSection = { id: "observability", label: "Observability", group: "operate", order: 90, href: "/observability", access: "Read access", plane: "fleet",
  actions: ["fleet:read", "execute:read"],
  personas: ["executor"] };
