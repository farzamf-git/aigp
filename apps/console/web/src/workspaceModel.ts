import type { ScopeRef } from "./api";

export function uniqueScopeRefs(scopes: ScopeRef[]) {
  const descriptors = new Map<string, ScopeRef[]>();
  for (const scope of scopes) descriptors.set(scope.safe_ref, [...descriptors.get(scope.safe_ref) ?? [], scope]);
  return [...descriptors.values()].flatMap(items =>
    new Set(items.map(item => JSON.stringify(item))).size === 1 ? [items[0]] : []);
}

export function applicationEnvironment(scopes: ScopeRef[], application?: ScopeRef) {
  if (!application) return undefined;
  const environments = uniqueScopeRefs(scopes).filter(item => item.scope_type === "environment"
    && item.security_domain_ref === application.security_domain_ref);
  if ("environment_ref" in application)
    return environments.find(item => item.safe_ref === application.environment_ref);
  const parent = application.parent_ref && environments.find(item => item.safe_ref === application.parent_ref);
  if (parent) return parent;
  if (!application.environment) return undefined;
  const exact = environments.find(item => item.safe_ref === application.environment);
  if (exact) return exact;
  const named = environments.filter(item => item.environment === application.environment);
  return named.length === 1 ? named[0] : undefined;
}

export function workspaceOptions(scopes: ScopeRef[]) {
  scopes = uniqueScopeRefs(scopes);
  const applications = scopes.filter(item => item.scope_type === "application");
  const pairs = applications.map(item => {
    const environment = applicationEnvironment(scopes, item);
    const label = environment?.display_name === item.display_name ? `${item.display_name} — application` : item.display_name;
    return { value: item.safe_ref, label, description: environment?.display_name ?? item.environment ?? "Environment unassigned" };
  });
  const standalone = scopes.filter(item => item.scope_type === "environment"
    && !applications.some(application => applicationEnvironment(scopes, application)?.safe_ref === item.safe_ref));
  return [...pairs, ...standalone.map(item => ({ value: item.safe_ref, label: `${item.display_name} — environment`, description: "No application assigned" }))];
}
