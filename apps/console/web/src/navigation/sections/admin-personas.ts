// Menu section "Personas and spokes" (/admin/personas), one file per section so the registry reads it as data. Listed for: admin.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "admin-personas", label: "Personas and spokes", group: "operate", order: 210, href: "/admin/personas", access: personaLabels.admin, plane: "control",
  actions: ["identity:read"],
  personas: ["admin"] };
