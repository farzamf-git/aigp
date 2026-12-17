// Menu section "Human review" (/hitl), one file per section so the registry reads it as data. Listed for: executor.
import type { MenuSection } from "../registry";

export const section: MenuSection = { id: "hitl", label: "Human review", group: "operate", order: 100, href: "/hitl", access: "Review access", plane: "control",
  actions: ["fleet:read", "execute:read"],
  personas: ["executor"] };
