// Menu section "Users" (/admin/users), one file per section so the registry reads it as data. Listed for: admin.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "admin-users", label: "Users", group: "operate", order: 200, href: "/admin/users", access: personaLabels.admin, plane: "control",
  actions: ["identity:read"],
  personas: ["admin"] };
