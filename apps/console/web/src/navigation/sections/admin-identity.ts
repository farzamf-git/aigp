// Menu section "Identity providers" (/admin/identity), one file per section so the registry reads it as data. Listed for: admin.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "admin-identity", label: "Identity providers", group: "operate", order: 220, href: "/admin/identity", access: personaLabels.admin, plane: "control",
  actions: ["identity:read"],
  personas: ["admin"] };
