# RUNBOOK — the fleet runbook (v4, ArgoCD-native)

README.md = the shape + the two procedures in brief; DESIGN.md = the
why; THIS file is the ops detail: the procedures step by step, the
standing checks, the recipes, the incident ledger. The v3 record
(flux wiring, ResourceSets, the cutover ledgers, the generator
history) is git history: `git log --follow -- RUNBOOK.md`.

> **Keycloak mutations: in-pod kcadm** (supersedes the console-only
> era, live-proven). `KUBECONFIG=~/.kube/fluxtest-k8xq5` (the
> keycloak cluster, ns `keycloak`); the admin creds live in the
> operator secret `keycloak-initial-admin` (user `temp-admin`); the
> keycloak image has NO `tar` — `kubectl cp` fails, feed JSON via
> `exec -i ... -f -`; authenticate once with
> `--config /tmp/kc.config` (persists in the pod's tmpfs). THE
> `groups` client scope is NOT in the realm's new-client defaults —
> add it per client
> (`kcadm update clients/<id>/default-client-scopes/<groups-scope-id>`)
> or the OIDC groups claim stays empty and every group-gated binding
> matches nothing.

---

## 1. Deploy a hub

Zero → a serving hub (the k8x0t shape). The engine installs OUTSIDE
git (bootstrap/ — it cannot manage its own first bootstrap).

- [ ] **Prereqs**: a TransIP cluster + its kubeconfig, the fleet sops
      key (`.keys/flux.agekey`), and — on any cluster that issues via
      Let's Encrypt — **calico >= 3.32** (the acme-solver admission
      is a ClusterNetworkPolicy; verify:
      `kubectl get crd clusternetworkpolicies.policy.networking.k8s.io`).
- [ ] **Keycloak clients** for the self-authenticating apps (external
      IdP; per client: CONFIDENTIAL, Standard flow ON, direct grants
      OFF, the `groups` scope as a DEFAULT scope — the block above).
- [ ] DNS wildcard `*.<name>.svenwiltink.nl` — created only AFTER
      the gateway LB exists (step 5); nothing needs DNS before the
      first cert.

```bash
# 1. the sops key (the repo-server mounts it at render time)
kubectl create namespace argocd
kubectl -n argocd create secret generic sops-age \
  --from-file=.keys/flux.agekey

# 2. the repo credential — REQUIRES the discovery label (a bare
#    secret is INVISIBLE: apps fall back to anonymous ssh and die
#    "error creating SSH agent")
kubectl -n argocd create secret generic argocd-repo-flux2 \
  --from-file=sshPrivateKey=deploykey \
  --from-literal=url=ssh://git@github.com/svenwiltink/flux2.git \
  --from-literal=type=git --from-file=sshKnownHosts=known_hosts
kubectl -n argocd label secret argocd-repo-flux2 \
  argocd.argoproj.io/secret-type=repository

# 3. the engine + the root app
helm install argocd argo/argo-cd -n argocd \
  -f bootstrap/argocd-values.yaml --wait
kubectl apply -f bootstrap/project.yaml -f bootstrap/root-app.yaml
```

4. **Converge**: the root app applies the repo root → `hub/` — the
   five wiring appsets + the hub's own apps, wave-ordered (platform 1
   → CRD-dependent 2 → gateway/issuer 3 → exposures 4). One Degraded
   wave-1 appset blocks every later wave (the app-of-apps wave
   gating). `kubectl -n argocd get applications` — all Synced/Healthy
   within a few minutes.
5. **The gateway + the first cert**: the LB-range probe (§2), then
   the DNS wildcard, then the exposures verify —
   `curl -kI https://argo.<name>.svenwiltink.nl` → 200, kiali → its
   keycloak login.

## 2. The LB-range probe — BEFORE the first cert

```bash
curl -s -o /dev/null -w "%{http_code}\n" \
  http://<host>/.well-known/acme-challenge/probe
```

- **403** = the edge presents OUTSIDE the DENY's SNAT pool
  (89.41.168.0/26 — an INFRA property every real TransIP cluster
  presents, shipped as the component default; a REBUILT LB can
  drift) — everything 403s, browser + Let's Encrypt alike. Same
  policy + different outcome between clusters = compare what the
  EDGE presents, not the policy.
- anything else = fine.

A fresh TransIP HA-IP accepts NO traffic until its health checks
pass (~75-90s from Service creation) — a probe that times out in
the warmup window is not a failure; wait and re-probe. A released
VIP never comes back: every Gateway delete/recreate mints a fresh
VIP + needs a DNS update.

## 3. Add a spoke

`mkdir spokes/clusters/<name>/` + the two anchors (`values.yaml` with
`name:` + the optional version pins `istioVersion` /
`certManagerVersion` / `vmOperatorVersion`; the sops'd
`cluster-secret.enc.yaml`) + the optional `charts/`/`plain/` opt-ins
→ `make check` → push. **No manual apply** — the appsets read the
repo; the dir IS the registration.

**OPEN AT THE FIRST SPOKE** (deliberately unsolved while the fleet
is hub-only — do not discover these mid-onboarding):

- the vmagent `cluster=<name>` stamp: v3's RS patch is gone and no
  v4 vehicle exists yet (candidate: the platform appset's kustomize
  patch — verify against the live ArgoCD). An unstamped spoke cannot
  be boxed in the fleet graph.
- `components/ztunnel-relay/vmagent.yaml` pins the HUB relay's VIP
  in its remoteWrite URL — re-point it after any hub LB rebuild.
- the kiali spoke reader: the spoke-side reader objects + the
  hub-side multi-cluster-secret (TokenRequest-minted, UID-bound —
  the ledger's rows); v3's `kiali-remote` HelmRelease has no v4
  wrapper yet — the spoke's `charts/` opt-in is the natural shape.

## 4. The standing checks

| after | check |
|---|---|
| any layering/content change | the secrets hold REAL values, never ciphertext: `kubectl -n istio-system get secret kiali-token -o jsonpath='{.data.oidc-secret}' \| base64 -d \| grep -q 'ENC\[' && echo BROKEN \|\| echo OK` |
| any object rename | grep the OLD name: a rename sweeps EVERY reference; verify the ALLOW policies still BIND (the targetRef must match the live object — a policy matching NOTHING is NO authz at all) |
| a stuck app ("Retrying attempt #N") | the sync replays the manifests captured when the operation STARTED — a fix pushed mid-retry never enters it. Fresh operation: strip the finalizer, delete the app, re-apply its manifest (orphans untouched; SSA re-adopts) |
| a content-only fix (the app's spec.path unchanged) | annotate `argocd.argoproj.io/refresh=hard` + give the repo-server fetch cycle (~3min) one round before re-diagnosing |
| a diff question | `argocd app diff <app> --grpc-web` — log the CLI in against the REAL URL (the port-forward + --insecure dance fails dial EOF) |

## 5. Kiali ops

- Verify the **POD**, not the CR:
  `kubectl -n istio-system get pods -l app.kubernetes.io/name=kiali`.
  If the CR was ever pruned and re-created:
  `kubectl -n istio-system rollout restart deploy/kiali-operator`
  (the ansible operator's watch misses the re-created CR; its
  startup resync reconciles everything). The operator is SLOW
  (~3-8 min per change) — watch the pod's creationTimestamp, don't
  call the change failed.
- Config-only CR changes update the ConfigMap WITHOUT rolling the
  pod; kiali reads config at startup — verify the LIVE value and
  `rollout restart deploy/kiali` if stale.
- 5-minute logouts = the keycloak client's Access Token Lifespan
  (the realm default is 300s; the session is bound to the token's
  expiry and kiali does not refresh). The CR's
  `authentication_timeout` is the login-FLOW window, NOT the
  session — raising it changes nothing user-visible.

## 6. Fleet observability (disjoint meshes)

ONE hub kiali observes every spoke WITHOUT mesh coupling: only API
reads + telemetry cross the boundary (no shared CA, no east-west,
no cross-cluster routing — the explicit boundary). The telemetry
path: each spoke's ztunnel relay (components/ztunnel-relay, riding
the spoke platform build) scrapes ONLY the ambient L4 series and
remote-writes STRAIGHT to the hub relay LB
(hub/content/vm-stack/relay-service.yaml, source-ranged to the SNAT
pool); the hub vmsingle is the fleet's single metrics endpoint;
spokes keep NO local store. Accepted caveats: the relay LB is
semi-public if the CCM ignores `loadBalancerSourceRanges` (the
production shape is a gateway route + auth); only L4 series come off
a spoke — its control-plane series stay local, so kiali's spoke
detail degrades to the data-plane edges.

## 7. The incident ledger — every rule this repo encodes

| Lesson (how we learned it) | Rule |
|---|---|
| `git add -A` committed the deploykey to every remote (filter-repo + force-push recovery) | credential files live at the root gitignored; commits stage EXPLICIT paths; `make check` before every push |
| a batch died at `make check` before its `git add` — the pushed commits carried only part of the work (three times in one day) | run the gate BARE (never `make check \| tail`), then audit `git status` against the intended list |
| a namespace transformer clobbered the kiali ALLOW into istio-system — TWICE; a level transformer injected a namespace into the cluster-scoped CNP | no kustomize namespace transformers anywhere; explicit `metadata.namespace` on every object (`make ns-check`) |
| calico 3.31 did not enforce the CNP kind its policies assumed (a silent enforcement gap) | calico >= 3.32 is a hard prerequisite on any LE-issuing cluster |
| helm pruned the chart-created Kiali CR; the ansible operator never re-reconciles the re-created CR (a 2.5-day outage) | after any CR prune/recreate: `rollout restart deploy/kiali-operator` + verify the POD |
| kiali config-only changes update the ConfigMap without rolling the pod | verify the LIVE value; `rollout restart` if stale |
| the realm's `groups` scope carried a CLIENT-ROLE mapper — the claim held client roles, never memberships; every group-gated binding matched nothing | the scope carries ONE `oidc-group-membership` mapper (claim.name=groups, full.group.path=false); verify with a throwaway user + a real token |
| a failed `sops -e > target` truncates the file; the MAC covers metadata too | the `.keys/` round-trip law (the full recipe: .sops.yaml) |
| a rebuilt cluster's fresh LB presented outside the DENY's SNAT pool — everything 403'd | the LB-range probe BEFORE the first cert (§2) |
| a wildcard record was a CNAME-to-apex placeholder — the ACME self-check died with a confusing `EOF` | DNS IS THE GATE: `dig` the wildcard before trusting it; an apex's http→https redirect swallows the challenge |
| a fresh HA-IP accepts nothing for ~75-90s; a released VIP never returns | wait + re-probe before debugging; Gateway delete/recreate = fresh VIP + DNS update |
| the PROXY-protocol annotation is inert on this istio build (listeners show enableProxyProtocol: false) | reason about DENY sources as the raw TCP peer (the LB's SNAT address), never a restored client IP |
| the kiali CRD has no auth.openid.client_secret | `deployment.secret_name` IS the mount path (the confidential-client recipe) |
| the issuer's solver + every per-host ALLOW carried a dead Gateway name — an AuthorizationPolicy targetRef matching NOTHING = NO authz (the deny-by-default was theater) | a rename sweeps EVERY reference; verify the ALLOW BINDS |
| the reader token binds the SA's UID — a chart upgrade replaced the reader SA and the old token 401'd at the spoke's apiserver (kiali's startup FATAL was the REMOTE client's discovery) | after ANY reader-object replacement: re-mint (`kubectl create token kiali -n istio-system --audience=<spoke-URL> --duration=8760h`) + ship via the sops round-trip; name-match "adoption" is worthless |
| a CAPTURED gateway cannot reach captured backends ("no healthy upstream" on every mesh-enrolled app); captured→un-captured worked all along | the gateway stays OUT of ambient capture — plain envoy outbound → the target's captured inbound |
| cross-ns route→ListenerSet attachment does not work on this istio build | ListenerSet + route always same-ns (the app component owns both) |
| Gateway API demands the ReferenceGrant in the SECRET's namespace | same-ns certRefs only |
| a version range like `1.31.x` never matches prereleases (istio 1.31 exists only as `1.31.0-rc.0`; chart resolution dies "no chart with version matching") | check the chart index for prereleases; pin the EXACT version for a canary |
| one instance's blind `git revert HEAD` tore down another's live spoke-gateway mid-verification (concurrent editors + prune) | `git fetch` + read the REMOTE before diagnosing anything that "went away"; never revert HEAD blind — name the SHA |
