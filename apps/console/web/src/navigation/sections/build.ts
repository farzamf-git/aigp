// Menu section "Build" (/build), one file per section so the registry reads it as data. Listed for: builder.
import type { MenuSection } from "../registry";
import { personaLabels } from "../personas";

export const section: MenuSection = { id: "build", label: "Build", group: "govern", order: 60, href: "/build", access: personaLabels.builder, plane: "build", actions: ["build:read"],
  personas: ["builder"] };
