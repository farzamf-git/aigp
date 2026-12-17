// Console sign-in session: runtime config validation, OIDC redirect handling, safe return paths and the session context.
import { createContext, Fragment, useContext, useEffect, useRef, useState, type ReactNode } from "react";
// Session changes clear cached queries and pending mutations so no data crosses identities.
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { UserManager, WebStorageStateStore } from "oidc-client-ts";
import Alert from "@cloudscape-design/components/alert";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Spinner from "@cloudscape-design/components/spinner";
import { personaLabels } from "./navigation/personas";
import { clearPendingMutations, configureMutationIdentity, configureTokenProvider, invalidateSessionRequests } from "./api";
import { PlaneMark } from "./ConsoleVisuals";

// The /config.json the Console reads at start: sign-in mode, OIDC endpoints and the release version.
export type RuntimeConfig = {
  mode: "oidc" | "development";
  authority?: string;
  clientId?: string;
  scope?: string;
  authorizationEndpoint?: string;
  tokenEndpoint?: string;
  logoutEndpoint?: string;
  provider?: "generic_oidc" | "cognito" | "entra_id";
  version: string;
};

// Accept the runtime config only if it is complete and HTTPS (development mode only in a dev build); else throw.
export function validateRuntimeConfig(value: unknown): RuntimeConfig {
  const config = value as RuntimeConfig;
  if (!config || typeof config !== "object" || typeof config.version !== "string") {
    throw new Error("Console configuration is unavailable. Contact the console administrator.");
  }
  if (config.mode === "development" && import.meta.env.DEV) return config;
  if (config.mode !== "oidc" || !config.authority || !config.clientId) {
    throw new Error("Sign-in configuration is incomplete. Contact the console administrator.");
  }
  for (const url of [config.authority, config.authorizationEndpoint, config.tokenEndpoint, config.logoutEndpoint]) {
    if (url && new URL(url).protocol !== "https:") throw new Error("Sign-in requires HTTPS.");
  }
  return config;
}

// A same-origin path to return to after sign-in, or "/" for anything foreign, the callback, or credential parameters.
export function safeReturnPath(value: unknown, origin: string): string {
  if (typeof value !== "string" || !value.startsWith("/")) return "/";
  try {
    const url = new URL(value, origin);
    if (url.origin !== origin || isAuthenticationCallback(url.pathname)) return "/";
    const credentialParameters = ["code", "state", "error", "error_description", "session_state", "iss", "access_token", "id_token", "token_type", "expires_in"];
    const query = url.searchParams, fragment = new URLSearchParams(url.hash.slice(1));
    if (credentialParameters.some(name => query.has(name) || fragment.has(name))) return "/";
    return url.pathname + url.search + url.hash;
  } catch { return "/"; }
}

// The safe return path for the current bookmark.
export function signInReturnPath(bookmark: Pick<Location, "pathname" | "search" | "hash">): string {
  return safeReturnPath(bookmark.pathname + bookmark.search + bookmark.hash, "https://console.invalid");
}
// True for the /authenticate callback path.
export function isAuthenticationCallback(path: string): boolean {
  try { return /^\/authenticate\/?$/i.test(decodeURIComponent(path)); } catch { return false; }
}
// Run the OIDC callback once per attempt; later calls share the same promise.
export function completeCallbackOnce<T>(attempt: { current?: Promise<T> }, complete: () => Promise<T>): Promise<T> {
  // An authorization code is consumed once, including a failed attempt.
  return attempt.current ??= Promise.resolve().then(complete);
}
// Start the sign-in redirect at most once; a failed start can be tried again.
export async function startSignInOnce(attempt: { current: boolean }, start: () => Promise<void>): Promise<boolean> {
  if (attempt.current) return false;
  attempt.current = true;
  try { await start(); return true; } catch (error) { attempt.current = false; throw error; }
}

type SessionEpoch = { current: number };
// A check that stays true only while the session epoch is unchanged.
export function captureSessionOrigin(epoch: SessionEpoch) {
  const origin = epoch.current;
  return () => epoch.current === origin;
}
// End the session's data: new epoch, drop requests, the stored scope and token, and the query cache.
export function endSessionQueries(client: QueryClient, epoch: SessionEpoch) {
  epoch.current++;
  invalidateSessionRequests();
  if (typeof sessionStorage !== "undefined") {
    sessionStorage.removeItem("aigp.console.scope");
    sessionStorage.removeItem("aigp.console.access_token");
  }
  client.clear();
}
// A new identity ends the old session's data; the same identity only refreshes session and scopes.
export function refreshSessionQueries(client: QueryClient, previousIdentity: string | undefined, identity: string, epoch: SessionEpoch) {
  if (previousIdentity && previousIdentity !== identity) endSessionQueries(client, epoch);
  else if (previousIdentity === identity) {
    void client.invalidateQueries({ queryKey: ["session"] });
    void client.invalidateQueries({ queryKey: ["scopes"] });
  }
}

type Session = { name: string; config: RuntimeConfig; logout: () => Promise<void>; isCurrentSession: () => boolean };
const SessionContext = createContext<Session | null>(null);
// The current session; throws outside SessionProvider.
export function useSession() {
  const session = useContext(SessionContext);
  if (!session) throw new Error("Console session is unavailable");
  return session;
}

// Runs sign-in and provides the session to the Console once signed in.
export function SessionProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const sessionEpoch = useRef(0);
  const endingLogout = useRef(false);
  const callback = useRef<Promise<Awaited<ReturnType<UserManager["signinRedirectCallback"]>>>>(undefined);
  const signInAttempt = useRef(false);
  const [phase, setPhase] = useState<"loading" | "callback" | "redirect" | "idle">(
    isAuthenticationCallback(location.pathname) ? "callback" : "loading",
  );
  const [config, setConfig] = useState<RuntimeConfig>();
  const [manager, setManager] = useState<UserManager>();
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [ready, setReady] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const [principalIdentity, setPrincipalIdentity] = useState("development");
  useEffect(() => {
    let active = true;
    let previousIdentity: string | undefined;
    let cleanup = () => {};
    async function start() {
      const response = await fetch("/runtime-config.json", { cache: "no-store" });
      const runtime = validateRuntimeConfig(response.ok && response.headers.get("content-type")?.includes("application/json") ? await response.json() : (
        import.meta.env.DEV ? { mode: "development", version: "development" } : null
      ));
      if (!active) return;
      setConfig(runtime);
      if (runtime.mode === "development") {
        configureTokenProvider(async () => null);
        setName("Local operator");
        setPhase("idle");
        setReady(true);
        return;
      }
      const oidc = new UserManager({
        authority: runtime.authority!,
        client_id: runtime.clientId!,
        redirect_uri: `${location.origin}/authenticate/`,
        post_logout_redirect_uri: location.origin + "/",
        response_type: "code",
        scope: runtime.scope ?? "openid email profile",
        automaticSilentRenew: true,
        monitorSession: false,
        userStore: new WebStorageStateStore({ store: sessionStorage }),
        stateStore: new WebStorageStateStore({ store: sessionStorage }),
        ...(runtime.authorizationEndpoint && runtime.tokenEndpoint ? {
          metadata: {
            issuer: runtime.authority!,
            authorization_endpoint: runtime.authorizationEndpoint,
            token_endpoint: runtime.tokenEndpoint,
            revocation_endpoint: runtime.tokenEndpoint.replace(/\/oauth2\/token$/, "/oauth2/revoke"),
            userinfo_endpoint: runtime.authorizationEndpoint.replace(/\/oauth2\/authorize$/, "/oauth2/userInfo"),
          },
        } : {}),
      });
      setManager(oidc);
      const loaded = (user: { expired?: boolean; profile: { name?: string; email?: string; sub: string } }) => {
        if (!active) return;
        if (endingLogout.current) { void oidc.removeUser(); return; }
        if (user.expired) { expired(); return; }
        const identity = JSON.stringify([runtime.authority, runtime.clientId, user.profile.sub]);
        refreshSessionQueries(queryClient, previousIdentity, identity, sessionEpoch);
        previousIdentity = identity;
        setPrincipalIdentity(identity);
        configureMutationIdentity(identity);
        setName(String(user.profile.name ?? user.profile.email ?? user.profile.sub));
        setReady(!user.expired);
        setError("");
      };
      const expired = () => { if (active) { endSessionQueries(queryClient, sessionEpoch); setReady(false); if (!endingLogout.current) setError("Your session ended. Sign in to continue."); } };
      oidc.events.addUserLoaded(loaded);
      oidc.events.addUserUnloaded(expired);
      oidc.events.addAccessTokenExpired(expired);
      oidc.events.addSilentRenewError(expired);
      cleanup = () => {
        oidc.events.removeUserLoaded(loaded);
        oidc.events.removeUserUnloaded(expired);
        oidc.events.removeAccessTokenExpired(expired);
        oidc.events.removeSilentRenewError(expired);
        oidc.stopSilentRenew();
      };
      configureTokenProvider(async () => {
        if (endingLogout.current) throw new Error("Your session is signing out.");
        let user = await oidc.getUser();
        if (endingLogout.current) throw new Error("Your session is signing out.");
        if (!user) throw new Error("Sign in to continue.");
        if (user.expired || (user.expires_in ?? 0) < 60) user = await oidc.signinSilent();
        if (endingLogout.current) throw new Error("Your session is signing out.");
        if (!user || user.expired || !user.access_token) {
          expired();
          throw new Error("Your session ended. Sign in to continue.");
        }
        return user.access_token;
      });
      if (isAuthenticationCallback(location.pathname)) {
        setPhase("callback");
        const user = await completeCallbackOnce(callback, () => oidc.signinRedirectCallback());
        if (!active) return;
        const destination = safeReturnPath(user.state, location.origin);
        location.replace(destination);
      } else {
        const user = await oidc.getUser();
        if (user && !user.expired) loaded(user);
        else if (user?.refresh_token) {
          try { const renewed = await oidc.signinSilent(); if (renewed) loaded(renewed); } catch { expired(); }
        }
        if (active) setPhase("idle");
      }
    }
    start().catch(() => { if (active) { setReady(false); setPhase("idle"); setError("Sign-in could not be completed. Try again or contact the console administrator."); } });
    return () => { active = false; cleanup(); };
  }, [queryClient]);

  async function logout() {
    if (!manager || !config || endingLogout.current) return;
    endingLogout.current = true;
    manager.stopSilentRenew();
    clearPendingMutations();
    endSessionQueries(queryClient, sessionEpoch);
    setReady(false);
    setSigningOut(true);
    setError("");
    try {
      if (config.provider === "cognito" && config.logoutEndpoint) {
        try { await manager.revokeTokens(["refresh_token"]); } catch { /* Clear the local session even if revocation is unavailable. */ }
        await manager.removeUser();
        const endpoint = new URL(config.logoutEndpoint);
        endpoint.searchParams.set("client_id", config.clientId!);
        endpoint.searchParams.set("logout_uri", location.origin + "/");
        location.assign(endpoint.toString());
      } else await manager.signoutRedirect();
    } catch {
      await manager.removeUser().catch(() => {});
      setSigningOut(false);
      setError("Sign-out could not be completed. Try signing in again.");
    }
  }

  if (!ready || !config || phase === "callback") return <div className="sign-in-page">
    <div className="sign-in-brand">AIGP</div>
    <div className="sign-in-layout"><figure className="sign-in-mechanism"><figcaption>Your enterprise's agent lifecycle</figcaption>
      <ol>{[
        { id: "control", name: "Control", detail: "Define the authority and controls every agent system must retain." },
        { id: "build", name: "Build", detail: "Compose agents, contracts, and owner capabilities into a certified candidate." },
        { id: "execute", name: "Execute", detail: "Approve the exact plan, deploy, and inspect independent evidence." },
      ].map(item => <li key={item.id} data-plane={item.id}><PlaneMark plane={item.id} /><strong>{item.name}</strong><span>{item.detail}</span></li>)}</ol>
      <p>One inspectable lineage from enterprise controls to deployed systems. Your assigned roles and workspace determine which actions are available.</p>
    </figure><Container header={<Header variant="h1">Control. Build. Execute.</Header>}>
      <SpaceBetween size="l">
        <p>Review controls, build certified candidates, and execute approved changes in your authorized environment.</p>
        {!!error && <Alert type="error">{error}</Alert>}
        {signingOut ? <div role="status"><Spinner />Signing out…</div> : !config && !error ? <Spinner /> : !manager ? <Button onClick={() => {
          const destination = signInReturnPath(location);
          if (destination !== location.pathname + location.search + location.hash) location.replace(destination);
          else location.reload();
        }}>Reload sign-in</Button> : <>
          {phase === "callback" && <div role="status"><Spinner />Completing sign-in…</div>}
          <Button variant="primary" disabled={phase !== "idle"} loading={phase === "redirect"} onClick={() => {
            if (phase !== "idle") return;
            setError("");
            setPhase("redirect");
            void startSignInOnce(signInAttempt, () => manager.signinRedirect({ state: signInReturnPath(location) })).catch(() => {
              setPhase("idle"); setError("Unable to start sign-in. Try again.");
            });
          }}>Sign in</Button></>}
        <div className="sign-in-roles">{Object.values(personaLabels).join(" · ")}<br />Access uses your organization's configured identity provider.</div>
      </SpaceBetween>
    </Container></div>
  </div>;
  return <SessionContext.Provider value={{ name, config, logout, isCurrentSession: captureSessionOrigin(sessionEpoch) }}><Fragment key={principalIdentity}>{children}</Fragment></SessionContext.Provider>;
}
