// Menu section "Spoke controls" (/controller/spokes), one file per section so the registry reads it as data. Listed for: controller.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "controller-spokes", label: "Spoke controls", group: "govern", order: 33, href: "/controller/spokes", access: personaLabels.controller, plane: "control",
  actions: ["control:read"],
  personas: ["controller"] };
