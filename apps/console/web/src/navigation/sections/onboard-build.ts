// Menu section "Onboard a build" (/build/onboard), one file per section so the registry reads it as data. Listed for: builder.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

// Builder › Onboard a build (plan WP BLD-3, gap 60): replaces "Application onboarding" in the Builder's menu.
export const section: MenuSection = { id: "onboard-build", label: "Onboard a build", group: "govern", order: 55, href: "/build/onboard", access: personaLabels.builder, plane: "build",
  actions: ["build:read"],
  personas: ["builder"] };
