import * as api from "./api";
import type { ResourceInstance } from "./api";

/** Share the exact owner/principal cache entry between a bookmark and its inspector. */
export function resourceDetailQuery(instance: ResourceInstance, application: string,
  environment: string, allocated: boolean, identity: string, parentSignal?: AbortSignal) {
  return {
    queryKey: ["operation-resource", application, environment, instance.resource_ref,
      allocated ? "allocated" : "legacy", identity],
    staleTime: 15_000,
    retry: false,
    queryFn: async ({ signal }: { signal: AbortSignal }) => {
      const detail = await api.operationResource(instance.resource_ref,
        allocated ? application : undefined, allocated ? environment : undefined,
        parentSignal ? AbortSignal.any([signal, parentSignal]) : signal);
      if (detail.instance.resource_ref !== instance.resource_ref
        || ![instance.application_ref, application].includes(detail.instance.application_ref)
        || detail.instance.environment != null && detail.instance.environment !== environment)
        throw new Error("Resource evidence does not match this authorized workspace.");
      return detail;
    },
  };
}
