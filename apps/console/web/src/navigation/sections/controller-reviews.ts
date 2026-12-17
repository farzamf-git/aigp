// Menu section "Candidate reviews" (/controller/reviews), one file per section so the registry reads it as data. Listed for: controller.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "controller-reviews", label: "Candidate reviews", group: "govern", order: 35, href: "/controller/reviews", access: personaLabels.controller, plane: "control",
  actions: ["control:read"],
  personas: ["controller"] };
