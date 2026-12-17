import type { MenuSection } from "../registry";

export const section: MenuSection = { id: "catalogue", label: "Blueprint catalogue", group: "govern", order: 50, href: "/catalogue", access: "Catalogue grants", plane: "build",
  actions: ["marketplace:read"],
  personas: ["controller", "builder"] };
