import { useEffect, useState } from "react";
import { getReviewerState, subscribeReviewer, type ReviewerState } from "../api/client";

/** Live reviewer sign-in state (token present / verified reviewer id). */
export function useReviewer(): ReviewerState {
  const [state, setState] = useState<ReviewerState>(getReviewerState);
  useEffect(() => subscribeReviewer(setState), []);
  return state;
}

/** Tooltip/reason shown on reviewer-only buttons when they cannot be used yet. */
export function reviewerBlockReason(state: ReviewerState, readOnly: boolean): string | null {
  if (readOnly) return "Read-only public demo: review actions are disabled on the server.";
  if (!state.hasToken) return "Reviewer sign-in required: paste your reviewer token in the sidebar.";
  return null;
}
