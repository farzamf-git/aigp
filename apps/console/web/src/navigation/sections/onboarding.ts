import type { MenuSection } from "../registry";

export const section: MenuSection = { id: "onboarding", label: "Application onboarding", group: "govern", order: 40, href: "/onboarding", access: "Onboarding grants", plane: "build",
  actions: ["onboarding:read"],
  // BLD-3: the Builder onboards through Builder › Onboard a build; apply and bind stay with the Executor.
  personas: ["executor"] };
