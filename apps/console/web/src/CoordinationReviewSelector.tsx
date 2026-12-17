import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, Box, Button, ColumnLayout, ExpandableSection, FormField, Header, Input, SpaceBetween, StatusIndicator } from "@cloudscape-design/components";
import * as onboarding from "./onboardingApi";
import { coordinationReviewAvailability, type ReviewScope } from "./coordinationPlanModel";
import { Ref, useNow } from "./ui";

export function CoordinationReviewSelector({ scope, reference, onReferenceChange, onReviewChange, disabled }: {
  scope: ReviewScope; reference: string; onReferenceChange: (ref: string) => void;
  onReviewChange: (review: onboarding.CoordinationReview | null) => void; disabled: boolean;
}) {
  const [loadedRef, setLoadedRef] = useState(""), now = useNow();
  const review = useQuery({
    queryKey: ["onboarding-coordination-review", scope.ref, scope.applicationRef, scope.environmentRef, loadedRef],
    queryFn: () => onboarding.coordinationReview(scope.applicationRef, scope.environmentRef, loadedRef),
    enabled: Boolean(loadedRef), retry: false, staleTime: 0,
  });
  const selected = loadedRef === reference && !review.error && !review.isFetching ? review.data : undefined;
  const availability = coordinationReviewAvailability(selected, reference, scope, now);
  useEffect(() => { onReviewChange(selected ?? null); }, [selected, onReviewChange]);
  const load = () => {
    onReviewChange(null);
    if (loadedRef === reference) void review.refetch();
    else setLoadedRef(reference);
  };
  return <SpaceBetween size="m">
    <Header variant="h3" description="Optional: select an exact saved review supplied by the shared-resource owner. Leave this empty to use standard planning.">Shared-resource review</Header>
    <FormField label="Saved shared-resource review reference">
      <Input ariaLabel="Saved shared-resource review reference" value={reference} disabled={disabled}
        onChange={({ detail }) => { setLoadedRef(""); onReferenceChange(detail.value.trim()); onReviewChange(null); }} />
    </FormField>
    <SpaceBetween direction="horizontal" size="s">
      <Button disabled={disabled || !reference || review.isFetching} loading={review.isFetching} onClick={load}>Load saved review</Button>
      {Boolean(reference) && <Button disabled={disabled || review.isFetching} onClick={() => { setLoadedRef(""); onReferenceChange(""); onReviewChange(null); }}>Use standard planning</Button>}
    </SpaceBetween>
    {Boolean(reference) && review.error && loadedRef === reference && <Alert type="error">This review is unavailable with your current access. Check its reference and application scope, then load it again.</Alert>}
    {Boolean(reference) && !review.error && !review.isFetching && availability === "unavailable" && <Alert type="info">
      {selected ? "This review is unavailable for the selected application and environment. Load a matching current review."
        : "A current review for this application and environment must be loaded before planning with this reference."}
    </Alert>}
    {selected && availability !== "unavailable" && <SpaceBetween size="m">
      <StatusIndicator type={availability === "current" ? "success" : "warning"}>{availability === "current" ? "Review selected" : "Review expired"}</StatusIndicator>
      {availability === "expired" && <Alert type="warning">The saved review has expired. Ask the shared-resource owner for a fresh review, then load its exact reference.</Alert>}
      <ColumnLayout columns={2}>
        <SpaceBetween size="s"><Box variant="awsui-key-label">Shared resource</Box><Ref value={selected.owner_evidence.acceptance_binding.shared_resource_ref} />
          <Box variant="awsui-key-label">Application and environment</Box><Ref value={scope.applicationRef} /><Ref value={scope.environmentRef} />
          <Box variant="awsui-key-label">Owner</Box><Ref value={selected.owner_evidence.owner_ref} /></SpaceBetween>
        <SpaceBetween size="s"><Box variant="awsui-key-label">Review digest</Box><Ref value={selected.review_digest} />
          <Box variant="awsui-key-label">Expires</Box><Box>{new Date(selected.owner_evidence.expires_at).toLocaleString()}</Box>
          <Box>Original outcome remains unresolved. This selection does not authorize execution.</Box></SpaceBetween>
      </ColumnLayout>
      <ExpandableSection headerText="Review evidence and preserved lineage"><SpaceBetween size="s">
        <Box variant="awsui-key-label">Owner evidence</Box><Ref value={selected.owner_evidence.evidence_artifact.artifact_ref} />
        <Box variant="awsui-key-label">Original operation</Box><Ref value={selected.legacy.operation_ref} />
        <Box variant="awsui-key-label">Original effect</Box><Ref value={selected.legacy.effect_ref} />
        <Box variant="awsui-key-label">Preservation digest</Box><Ref value={selected.owner_evidence.legacy_snapshot_digest} />
      </SpaceBetween></ExpandableSection>
    </SpaceBetween>}
  </SpaceBetween>;
}
