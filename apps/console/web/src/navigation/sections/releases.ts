import type { MenuSection } from "../registry";

export const section: MenuSection = { id: "releases", label: "Releases", group: "library", order: 110, href: "/releases", access: "Read access", plane: "releases",
  actions: ["releases:read", "build:read"],
  personas: ["builder"] };
