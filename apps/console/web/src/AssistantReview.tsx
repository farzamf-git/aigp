import { createContext, useContext } from "react";
import type { AssistantProposal } from "./api";

export type AssistantBuildContext = {
  systemRef: string;
  systemDigest: string;
  setupDigest: string | null;
  governanceDigest: string | null;
};
export type AssistantControlContext = {
  mode: "enterprise" | "application";
  governanceDigest: string | null;
  capability?: string | null;
};

/** A proposal is editor input, never execution authority or a persisted mutation. */
export const AssistantReviewContext = createContext<{
  proposal: AssistantProposal | null;
  clear: () => void;
  setBuildContext: (context: AssistantBuildContext | null) => void;
  setControlContext: (context: AssistantControlContext | null) => void;
}>({ proposal: null, clear: () => {}, setBuildContext: () => {}, setControlContext: () => {} });
export const useAssistantReview = () => useContext(AssistantReviewContext);
