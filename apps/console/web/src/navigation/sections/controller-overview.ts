// Menu section "Controller overview" (/controller/overview), one file per section so the registry reads it as data. Listed for: controller.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "controller-overview", label: "Controller overview", group: "govern", order: 31, href: "/controller/overview", access: personaLabels.controller, plane: "control",
  actions: ["control:read"],
  personas: ["controller"] };
