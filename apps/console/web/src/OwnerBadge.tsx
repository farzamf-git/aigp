// T9.10: each displayed value names its owner plane and module from value-owners.yaml (GET /v1/value-owners).
// A view offers an edit only where its own plane owns the value; a value with no row reads UNKNOWN and is not editable.
import { Badge, Box } from "@cloudscape-design/components";
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type ValueOwner = { id: string; plane: string; module: string | null; what: string };
export const valueOwners = () => api<ValueOwner[]>("/v1/value-owners");
export const ownerOf = (rows: ValueOwner[] | undefined, id: string) => rows?.find(row => row.id === id);
export const ownedBy = (owner: ValueOwner | undefined, plane: string) => owner?.plane === plane;
export function useValueOwner(id: string) {
  const rows = useQuery({ queryKey: ["value-owners"], queryFn: valueOwners, staleTime: Infinity });
  return ownerOf(rows.data, id);
}
export function OwnerBadge({ owner }: { owner?: ValueOwner }) {
  return <span className="owner-badge" title={owner?.what}>
    <Badge color={owner ? "blue" : "grey"}>Owner: {owner?.plane ?? "UNKNOWN"}</Badge>
    {owner?.module && <Box variant="small" color="text-body-secondary" display="inline"> <code className="reference">{owner.module}</code></Box>}
  </span>;
}
