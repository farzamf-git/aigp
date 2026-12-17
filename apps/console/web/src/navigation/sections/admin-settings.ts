// Menu section "Settings" (/admin/settings), one file per section so the registry reads it as data. Listed for: admin.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "admin-settings", label: "Settings", group: "operate", order: 230, href: "/admin/settings", access: personaLabels.admin, plane: "control",
  actions: ["settings:read"],
  personas: ["admin"] };
