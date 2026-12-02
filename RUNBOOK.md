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

# 2b. the HELM repos — DECLARATIVE repo secrets (clean-run verified
#     12-02: no `argocd repo add` CLI dance needed — ArgoCD ingests
#     helm repos from labeled secrets exactly like the git one;
#     the metadata path breaks without them: "error acquiring repo
#     lock: ... repository not found" on every helm-URL app page):
for r in "istio https://istio-release.storage.googleapis.com/charts" \
         "jetstack https://charts.jetstack.io" \
         "victoria-metrics https://victoriametrics.github.io/helm-charts" \
         "kiali https://kiali.org/helm-charts"; do
  set -- $r
  kubectl -n argocd create secret generic repo-helm-$1 \
    --from-literal=type=helm --from-literal=name=$1 \
    --from-literal=url=$2 --from-literal=enableOCI=false
  kubectl -n argocd label secret repo-helm-$1 \
    argocd.argoproj.io/secret-type=repository
done

# 2c. SSO — the banaan keycloak (references/oidc.md): the client
#     cluster-k8x0t-argo on realm k8xq5 (CONFIDENTIAL, Standard
#     flow ON, direct grants OFF, redirect
#     https://argo.k8x0t.svenwiltink.nl/auth/callback, webOrigins
#     the bare host, `groups` as a DEFAULT client scope, 1h token
#     lifespan). AFTER the helm install (argocd-secret must exist
#     first), the clientSecret rides argocd-secret's DOTTED KEY —
#     the values reference it via the NO-COLON default form
#     ($oidc.keycloak.clientSecret; the named-secret $ref form is
#     flaky, see the argocd-fleet reference):
kubectl -n argocd patch secret argocd-secret --type merge \
  -p '{"stringData":{"oidc.keycloak.clientSecret":"<the Credentials-tab secret>"}}'
#     The local admin stays enabled (break-glass). Verify: the boot
#     log "sso: true" + GET /auth/login → 303 to keycloak with
#     client_id=cluster-k8x0t-argo.

# 3. the engine + the root app (PIN the live-proven chart version)
helm install argocd argo/argo-cd -n argocd \
  --version 10.20.4 -f bootstrap/argocd-values.yaml --wait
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
6. **The telemetry relay VIP** (BEFORE the first spoke): the spoke
   vmagents remote-write to the HUB relay's LB — a fresh hub mints
   a fresh VIP. Dig it and pin it in the component, then push:

```bash
kubectl -n victoriametrics get svc vmsingle-relay \
  -o jsonpath='{.status.loadBalancer.ingress[0].hostname}'
# → components/ztunnel-relay/vmagent.yaml's remoteWrite URL
```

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

## 3. Add a spoke (the k8x0s record — every step live-proven 12-02)

The registration is FIVE files in `spokes/clusters/<name>/`:

```text
values.yaml             name: <name> (+ optional pins: istioVersion /
                        certManagerVersion / vmOperatorVersion — the
                        v3 baseOverride door; EXACT versions only, a
                        range never matches prereleases)
cluster-secret.enc.yaml the ArgoCD cluster secret, sops'd
kustomization.yaml      the identity build: generators: [ksops-generator.yaml]
                        + resources: [project.yaml]
ksops-generator.yaml    the ksops KRM config (files: [cluster-secret.enc.yaml])
project.yaml            the spoke's AppProject — the per-spoke ADMISSION
                        wall, applied hub-side by the identity app beside
                        the secret: destinations pinned to [the spoke (any
                        ns) + the hub's argocd ns] — a spoke app can never
                        target another cluster; sourceRepos = the platform
                        repos + the spoke's chart repos. Copy k8x0s's, set
                        the name, add your chart repos. The identity app
                        itself (the registrar) stays in `fleet`.
```

**THE CLUSTER SECRET'S config IS THE JSON REST CONFIG.** ArgoCD
REJECTS a full-kubeconfig YAML ("failed to unmarshal cluster config:
invalid character 'a'" — live-proven; the cb4dd78 registration was
broken twice over: a newline-flattened kubeconfig AND the inline
ksops form). Extract from the spoke's kubeconfig and shape:

```yaml
stringData:
  name: <name>
  server: <the kubeconfig's server URL>
  config: |
    {
      "tlsClientConfig": {
        "insecure": false,
        "caData": "<certificate-authority-data>",
        "certData": "<client-certificate-data>",
        "keyData": "<client-key-data>"
      }
    }
```

In doubt, PROBE before shipping: apply a throwaway secret
(`name: <name>-probe`, same label) → `argocd login <hub> --grpc-web`
→ `argocd cluster list` → delete it — an unparseable config fails
there in seconds, not mid-onboarding.

Then the sops round-trip (the `.keys/` law), `make check`, commit
the EXPLICIT paths, push. **No manual apply** — the claim held live.

### The cold-start race (expected, self-healing)

- The identity appset (destination: in-cluster) generates + syncs
  immediately. The DESTINATION-targeting appsets FAIL their first
  generation pass — "application destination spec is invalid: there
  are no clusters with this name" — until the identity app's secret
  is ingested; they heal on the next appset reconciliation (the
  ~3min git poll; force it with a no-op
  `kubectl annotate applicationset <name> x=now`). This is v3's
  cold-start deadlock MINUS the manual apply.
- THE PROJECT-FLIP RACE (live-paid at the AppProjects ship): the
  appsets re-render the spoke apps' SPECS quickly, but the spoke's
  AppProject arrives via the identity app's CONTENT refresh — an
  app may briefly error "application references project <name>
  which does not exist". Close it: refresh=hard on the identity
  app + the no-op-annotation nudge on the appsets; both halves
  converge green.
- **ACROSS APPSETS NOTHING GATES**: the sync-wave annotations are
  per-appset constants — base apps install concurrently with (even
  before) platform. Cold-boot correctness survives on four props:
  `CreateNamespace=true`, DYNAMIC ambient enrollment (a namespace
  labeled after its pods run still captures them — no restart),
  CRDs-before-CRs WITHIN one app, and the app retry loop.
- The platform app's relay CRs fail their first sync(s) until the
  vmoperator app registers the vm CRDs — the app retry (15s×2,
  limit 10) covers the minutes gap. ONE writer for the vm CRDs: the
  vmoperator app (the operator chart EMBEDS newer CRDs — a second
  writer elsewhere drifts ~1500 lines OutOfSync forever,
  live-caught via `argocd app diff`).
- **THE VERSION ALIGNMENT**: the appsets' defaults must match the
  fleet's values files — the stale `certManagerVersion` default
  v1.18.x CRASHED on the v1.21-shaped values file ("unknown field
  gatewayAPI", CrashLoopBackOff). The spoke appset also needed the
  CRD git source (the chart crds/ wall) — it now mirrors the hub
  app exactly.

### The traps this onboarding paid for (see also §4)

- **THE STALE-PAYLOAD TRAP**: a crash-looping deployment keeps the
  sync operation Running ("waiting for healthy state") replaying
  the manifests captured when it STARTED — the fix never enters.
  On an APPSET-OWNED app the fresh-operation recipe is one step:
  `kubectl -n argocd delete app <name>` — the appset re-creates it
  from the current template within seconds (strip finalizers FIRST
  if any show; none did here).
- **THE UPGRADE ORPHANS**: a chart upgrade across versions drops
  objects (the v1.18 tokenrequest Role + RoleBinding under v1.21);
  prune:false never reaps them — manual cleanup, the platform
  wall's documented price.
- The istio appset carries the SAME runtime-injection
  ignoreDifferences as the hub's app (istiod's webhook caBundle /
  rev-selector / failurePolicy) — without it the spoke app sits
  permanently OutOfSync and selfHeal fights the injection.

### The verification checklist (all live-proven)

```bash
# hub: all apps Synced/Healthy; the destination registered
kubectl -n argocd get applications | grep <name>
argocd cluster list            # <name> shows VERSION + Successful

# spoke: platform up, ambient-enrolled, stamped, engine-free
kubectl -n istio-system get pods
kubectl get ns --show-labels   # ambient on cert-manager +
                                # victoriametrics, NOT istio-system
kubectl -n victoriametrics get vmagent ztunnel-relay \
  -o jsonpath='{.spec.externalLabels}'   # {"cluster":"<name>"}
kubectl get crd | grep -cE 'argoproj.io|fluxcd'   # 0 — no engine

# telemetry: the spoke's series land on the hub STAMPED
kubectl run -n victoriametrics --rm -i --image=curlimages/curl \
  --restart=Never vms-probe -- curl -s \
  'http://vmsingle-internalmetrics:8429/prometheus/api/v1/query?query=count(%7Bcluster%3D%22<name>%22%7D)'
```

STILL OPEN (the observability opt-in, not the registration): the
kiali spoke reader — the spoke-side reader objects + the hub-side
multi-cluster-secret (TokenRequest-minted, UID-bound — the ledger's
rows); v3's `kiali-remote` HelmRelease has no v4 wrapper yet; the
spoke's `charts/` opt-in is the natural shape. The spoke's gateway/
issuer/exposures are the `plain/` opt-ins (the cb4dd78 k8x0s dir in
git history carries the full v3-era set to port).

## 4. The standing checks

| after | check |
|---|---|
| any layering/content change | the secrets hold REAL values, never ciphertext: `kubectl -n istio-system get secret kiali-token -o jsonpath='{.data.oidc-secret}' \| base64 -d \| grep -q 'ENC\[' && echo BROKEN \|\| echo OK` |
| any object rename | grep the OLD name: a rename sweeps EVERY reference; verify the ALLOW policies still BIND (the targetRef must match the live object — a policy matching NOTHING is NO authz at all) |
| a stuck app ("Retrying attempt #N") | the sync replays the manifests captured when the operation STARTED — a fix pushed mid-retry never enters it. Fresh operation: strip the finalizer, delete the app, re-apply its manifest (orphans untouched; SSA re-adopts). On an APPSET-OWNED app: just delete the app — the appset re-creates it from the current template (§3). A crash-looping workload keeps a sync Running forever the same way |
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
