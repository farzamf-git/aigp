// Menu section "Universal controls" (/controller/universal), one file per section so the registry reads it as data. Listed for: controller.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "controller-universal", label: "Universal controls", group: "govern", order: 32, href: "/controller/universal", access: personaLabels.controller, plane: "control",
  actions: ["control:read"],
  personas: ["controller"] };
