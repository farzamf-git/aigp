// Menu section "Execute" (/execute), one file per section so the registry reads it as data. Listed for: executor.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "execute", label: "Execute", group: "operate", order: 70, href: "/execute", access: personaLabels.executor, plane: "execute", actions: ["execute:read"],
  personas: ["executor"] };
