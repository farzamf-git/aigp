// Menu section "Registry" (/controller/registry), one file per section so the registry reads it as data. Listed for: controller.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "controller-registry", label: "Registry", group: "govern", order: 34, href: "/controller/registry", access: personaLabels.controller, plane: "control",
  actions: ["control:read"],
  personas: ["controller"] };
