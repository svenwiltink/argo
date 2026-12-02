# RUNBOOK — the fleet GitOps runbook

The fleet has exactly TWO procedures — everything else is the
mechanics (§1–§6), the detail (§10–§12), the wiring inputs (§13) or
the incident ledger (§9) behind them. `make check` gates EVERY push
in both. (This file superseded the v2-era "copy clusters/k8x0t/"
bootstrap; the v2 record survives in git history — tag v1.)

> **Keycloak mutations: in-pod kcadm** (supersedes the console-only era,
> 2026-12-01 — live-proven with radar's client). `KUBECONFIG=~/.kube/fluxtest-k8xq5`
> (the keycloak cluster, ns `keycloak`); the admin creds live in the
> operator secret `keycloak-initial-admin` (user `temp-admin`); the keycloak
> image has NO `tar` — `kubectl cp` fails, feed JSON via `exec -i ... -f -`;
> authenticate once with `--config /tmp/kc.config` (persists in the pod's tmpfs).
> THE `groups` client scope is NOT in the realm's new-client defaults — add it
> per client (`kcadm update clients/<id>/default-client-scopes/<groups-scope-id>`)
> or the OIDC groups claim stays empty and every group-gated binding matches nothing.
> writes in the bootstrap path — every client/redirect/scope change
> is admin-console work.

---

## THE TWO PROCEDURES

### Procedure 1 — Deploy a hub

Zero → a serving fleet hub (the k8x0t shape). The mechanics are §1–§4
(the operator, the two secrets, the FluxInstance); this is the order.

1. **Prereqs** (§1): a TransIP cluster + its kubeconfig
   (`~/.kube/config-<name>.yml`), the fleet sops key
   (`.keys/flux.agekey`), the repo (github svenwiltink/flux2, main).
2. **flux-operator** (§2) + **the two secrets** (§3: the deploykey +
   `known_hosts`; `sops-age` from `.keys/flux.agekey`).
3. **The FluxInstance** (§4) — the operator generates the ROOT at
   path `./hub`: the hub's levels (`crds` → `base` → `charts` →
   `plain`) + `spokes/` (the three ResourceSets + the shared builds).
4. **The cold start** (§13's deadlock): with ZERO registrations the
   RSs go Ready vacuously and GC everything they render — including
   the identity KS that applies registrations. A hub-only boot is
   fine (nothing to GC); if the tree already carries registrations,
   apply ONE by hand (`kubectl -n flux-system apply -f
   spokes/clusters/<name>/input.yaml`) and the loop self-sustains —
   every further spoke rides Procedure 2.
5. **Converge + smoke** (§5): every hub KS True; istiod, cert-manager
   and vm-operator up; the gateway: the LB IP allocated, then THE
   LB-RANGE PROBE BEFORE THE FIRST CERT (§5 — 403 through the
   gateway = the pool drifted). The public gateway itself is the
   opt-in component (components/gateway-public) included by
   `hub/plain/gateway/public` — nothing to wire.
6. **The opt-ins** as needed: kiali (§12: the operator chart, the CR,
   the MC secret + the reader), radar (the chart + the OIDC + the
   kubeconfig-dir). The hub-only `TOKEN_AUDIENCES` widening rides
   `hub/base` (§9's row) — already in the tree.

### Procedure 2 — Add a spoke

A registered spoke → a wired spoke (the k8x0s shape). ONE manual
step. The detail — convergence, verification, decommission, reset —
is §10; this is the flow.

1. `mkdir spokes/clusters/<name>/` with the registration trio (§10):
   `input.yaml` (the RSIP: `name: <name>`; `baseOverride: true`
   ONLY if the spoke carries a platform overlay — Booleans only),
   `kubeconfig.enc.yaml` (the sops'd admin kubeconfig — §3's
   round-trip; the scratch MUST end `.enc.yaml`, never redirect
   `sops -e > target`), `kustomization.yaml` (the identity build).
2. The opt-ins: `charts/` (the spoke's helm, hub-side), `plain/`
   (the spoke-side: the gateway component include (+ any per-spoke
   patch, e.g. the replica override), the LE issuer, the app
   exposures), `base/` (ONLY with baseOverride: the
   `../../../../base` include FIRST, then the patches — the gate
   enforces both rules).
3. `make check` (renders every build + every RS per registration),
   commit the EXPLICIT paths (never `git add -A`), push.
4. **THE ONE MANUAL APPLY** (§10): `kubectl -n flux-system apply -f
   spokes/clusters/<name>/input.yaml` — the cold-start break. The
   RSs then render SEVEN objects (§10) and the platform installs
   through the kubeConfig-injected helm (the fleet version, or the
   spoke's own overlay).
5. **Verify** (§10): the five KSs True; ZERO flux on the spoke; the
   platform pods; the ztunnel relay (fresh `cluster=<name>` series
   on the hub vmsingle); the LB-range probe BEFORE the first cert.
6. **The observability wiring** (the reader rules, §9/§12): the
   RS-rendered kiali-remote HR creates the reader SA — MINT the
   reader token (`kubectl --kubeconfig <spoke> -n istio-system create
   token kiali --audience=<the spoke's API URL> --duration=8760h`)
   and ship it via the kiali-multi-cluster-secret round-trip;
   RE-MINT ON ANY READER-OBJECT CHANGE (the uid-binding row). Radar:
   the same reader as a file in radar-kubeconfigs. The BOTH-halves
   RBAC (the reader's impersonate + the flux-admin group binding)
   rides `spokes/platform` automatically.
7. **Decommission** = `git rm -r` the dir (§10) + drop the kiali
   secret's key + the radar kubeconfig file.

---

## 1. Prerequisites

Do these before anything else:

- [ ] **calico >= 3.32** — required ONLY if the cluster issues via
      Let's Encrypt (its base build includes
      `hub/plain/acme-solver`, the ACME-solver
      ClusterNetworkPolicy `policy.networking.k8s.io/v1alpha2`,
      which calico 3.32+ ships AND enforces). Verify:

      ```bash
      kubectl get crd clusternetworkpolicies.policy.networking.k8s.io
      ```

      On older calico the bootstrap wedges: the kustomize-controller
      retries the unknown kind forever. A self-signed-CA cluster
      (no acme-solver) needs NO calico — a KIND cluster runs the
      default CNI.
- [ ] **The v2 repo remote + its deploykey** (github, private).
- [ ] **Keycloak clients** for the self-authenticating apps, on the
      fleet's existing `keycloak.banaan.svenwiltink.nl`, realm
      `k8xq5` (external IdP; this repo ships no keycloak). Per
      client: CONFIDENTIAL, Standard flow ON, direct grants OFF, the
      `groups` client scope as a **DEFAULT** scope, redirect URIs per
      app (see §6). Copy each client secret into the SOPS round-trip
      (§6).
- [ ] **DNS wildcard** `*.<name>.svenwiltink.nl` — but the LB address
      only exists after the gateway lands (§5), so the DNS record is
      created there. Nothing needs DNS before the first cert.

## 2. Install the flux-operator

```bash
export KUBECONFIG=~/.kube/<name>
helm install flux-operator \
  oci://ghcr.io/controlplaneio-fluxcd/charts/flux-operator \
  --version 0.64.0 -n flux-system --create-namespace --wait
```

**No `-f operator-values.yaml` here.** The `flux-web-config` Secret
cannot exist yet; mounting it would wedge the operator pod. The Web
UI go-live upgrade happens in §6.

## 3. Seed the two secrets

```bash
# git auth — SSH REQUIRES known_hosts (source-controller has NO
# builtin fallback); from the repo root, deploykey = the identity:
ssh-keyscan -t ecdsa,ed25519 github.com > known_hosts
kubectl -n flux-system create secret generic flux-system-git-auth \
  --from-file=identity=./deploykey \
  --from-file=identity.pub=./deploykey.pub \
  --from-file=known_hosts=./known_hosts

# SOPS — THE one fleet key (same key on every cluster):
kubectl -n flux-system create secret generic sops-age \
  --from-file=age.agekey=.keys/flux.agekey
```

`sops-age` **must pre-exist the first reconcile** — both layer
Kustomizations decrypt against it from their very first apply.

## 4. Apply the FluxInstance — the operator generates the root

```bash
sed -e "s/<cluster>/<name>/g" \
    -e "s|<repo-url>|ssh://git@github.com/sven-wiltink/<repo>.git|g" \
    bootstrap.yaml > <name>-bootstrap.yaml
kubectl apply -f <name>-bootstrap.yaml
```

The operator deploys the flux controllers **and** generates the root
GitRepository + root Kustomization — at path `./hub` since the v3
flatten (the v2-era `clusters/<name>` path is history; the root is
cluster-agnostic now, one repo one root). Zero imperative steps
beyond this apply.

### What the root applies

The root build (`clusters/<name>/kustomization.yaml`) is a pure
router — ONLY the two layer CRs, nothing else:

- `base.yaml` — the git-declared **base** Kustomization:
  `prune: false`, decryption `sops-age`, path `clusters/<name>/base`
  (the mandatory base build + this cluster's gateway profile + the
  lb-range patch). The platform can never be nuked by a root-KS
  event; anything removed from the base build needs manual cleanup.
- `apps.yaml` — the git-declared **apps** Kustomization:
  `prune: true`, decryption `sops-age`, path `clusters/<name>/apps`
  (the opt-in components + the app objects + their `.enc.yaml`
  secrets).

Every Kustomization that syncs encrypted files carries its own
`spec.decryption` in git — nothing is patched at runtime.

### The FluxInstance's own patch surface

`spec.kustomize.patches` renders INTO the operator-generated root
Kustomization (the operator docs' "Cluster sync SOPS decryption"
example). The bootstrap template carries the decryption patch for
the root; today the root build holds no encrypted files, so it is
inert — but it is the declarative way to change the root KS spec:

```yaml
spec:
  kustomize:
    patches:
      - target:
          kind: Kustomization
        patch: |
          - op: add
            path: /spec/decryption
            value:
              provider: sops
              secretRef:
                name: sops-age
```

The kustomize-controller decrypts as its own identity (the operator
binds the controllers to cluster-admin via `cluster-reconciler`);
scoping that read is future hardening (`cluster.multitenant` +
`tenantDefaultDecryptionServiceAccount`).

### Migrating an existing cluster onto the base layer

The base objects start inside the root KS's inventory — a naive
push would prune istio mid-flight. The safe transition renders the
root `prune: false` **through the FluxInstance** (the operator is
the single writer of the root KS spec — no kubectl field-races):

1. Add a second kustomize patch
   (`- op: add / path: /spec/prune / value: false`, array-replace,
   keep the decryption patch alongside).
2. Verify `kubectl -n flux-system get ks flux-system -o
   jsonpath='{.spec.prune}'` is `false`.
3. Push. The root applies the new artifact with the prune skipped;
   the base KS SSA-adopts the platform — **zero churn** (istiod's
   uptime is the proof).
4. The root's new inventory no longer holds the moved objects.
   Remove the `/spec/prune` patch — the operator re-renders
   `prune: true` and there is nothing left to prune.

## 5. Verify

**Source first, then the Kustomization** — `--with-source`
reconciles race the artifact fetch (three stale-artifact failures in
one experiment afternoon):

```bash
flux reconcile source git flux-system
flux get sources git          # artifact revision = the commit you pushed
flux reconcile kustomization flux-system
```

### Flux objects

```bash
flux get kustomizations
# expect THREE: flux-system (root) + base + apps — all Ready
kubectl -n flux-system get kustomization base -o jsonpath='{.spec.prune}'   # false — the platform is protected
kubectl -n flux-system get kustomization apps -o jsonpath='{.spec.decryption.secretRef.name}'   # sops-age
```

CRD races (gateway-api vendored CRDs, cert-manager CRDs, kiali CRD)
converge via flux's unknown-kind retries — minutes on a fresh
cluster, zero ever after. If something sits NotReady:
`kubectl -n flux-system describe kustomization flux-system`.

### The invariants

```bash
kubectl -n istio-system get pods                  # istiod, ztunnel, cni DS
kubectl -n istio-ingress get gateway public \
  -o jsonpath='{.status.addresses[0].value}'      # the LB address

# LB-RANGE VERIFY — BEFORE expecting the first cert:
curl -s -o /dev/null -w "%{http_code}\n" \
  http://<host>/.well-known/acme-challenge/probe
#   anything but 403 = the LB's source is inside lb-range.yaml's pool
#   403 = the DENY eats everything (incl. ACME) — fix lb-range.yaml,
#         commit, reconcile. Same policy, different outcome between
#         clusters = compare what the EDGE presents, not the policy.

kubectl -n cert-manager get clusterissuer letsencrypt-prod   # Ready True

# DECRYPTION — the secrets hold REAL values, never ciphertext
# (this check caught two live breaks):
kubectl -n istio-system get secret kiali-token \
  -o jsonpath='{.data.oidc-secret}' | base64 -d \
  | grep -q 'ENC\[' && echo BROKEN || echo OK
kubectl -n flux-system get secret flux-web-config \
  -o jsonpath='{.data.config\.yaml}' | base64 -d \
  | grep -q 'ENC\[' && echo BROKEN || echo OK
```

Create the DNS wildcard now (if not done): `*.<name>.svenwiltink.nl`
→ the LB address. The first LE cert issues once DNS lands — the CNP
covers the solver hop.

## 6. Opt-ins

### kiali

1. The console client (§1) + its secret into
   `apps/kiali/oidc-secret.enc.yaml` via the SOPS round-trip.
2. The CR lands with the cluster sync. Verify the **POD**, not the
   CR:

   ```bash
   kubectl -n istio-system get pods -l app.kubernetes.io/name=kiali
   ```

3. If the CR was ever pruned/recreated:
   `kubectl -n istio-system rollout restart deploy/kiali-operator`
   (the ansible operator's watch misses the recreated CR; the
   startup resync reconciles everything).

### flux-web (Secret FIRST, helm SECOND)

The SOPS'd `flux-web-config` Secret must exist before the release
mounts it:

```bash
# 1. console client cluster-<name>-flux-web (§1) → the secret into
#    apps/flux-web/web-config.enc.yaml via the round-trip;
#    commit + push + reconcile (the Secret lands via the apps KS).
#    The config must be the operator v0.64 Config envelope
#    (apiVersion web.fluxcd.controlplane.io/v1, kind Config, fields
#    under spec) — the old flat schema makes the operator's
#    web-config-watcher reject it and the UI never loads.
# 2. ONLY THEN:
helm upgrade flux-operator \
  oci://ghcr.io/controlplaneio-fluxcd/charts/flux-operator \
  --version 0.64.0 -n flux-system -f operator-values.yaml --wait
```

## 7. Gating a host (authservice)

> The authservice COMPONENT is retired to git history
> (`git log -- components/authservice`) — nothing gated ever
> landed. This procedure stays as the recipe for the day a gate
> is needed; the component resurrection is a git checkout away.

Three sync points, all three or the login dies at the callback:

1. **The chain** — `apps/authservice/config.json`: match the
   `:authority` prefix `<host>`, the realm's openid-configuration
   URI, callback `https://<host>/_callback`, client_id
   `authservice`, client_secret_ref
   `{namespace: authservice, name: authservice-client-secret}`. The
   configMapGenerator hash rolls the pod.
2. **The policies** — the app's `policies.yaml`: bare-host ALLOW +
   the CUSTOM ext_authz AuthorizationPolicy pinned to `["443"]`
   (provider `authservice-grpc`) so :80 keeps the 301/ACME.
3. **The keycloak client** — the `authservice` client's Valid
   Redirect URIs += `https://<host>/_callback`, Web Origins += the
   host — ADMIN CONSOLE.

Verify: `curl -I http://<host>` → 301; `curl -I https://<host>` →
302 to keycloak authorize with `redirect_uri=.../_callback`.

## 8. Cutover (an experiment cluster already on flux 2.10.x)

**k8x0t** was the live test of this procedure.

> The naive sequence — "delete the old level KSs, SSA converges" —
> is DANGEROUS and was never the procedure. Deletion-prune ignores
> other Kustomizations' inventories (probe-verified): deleting the
> old levels with pruning enabled cascade-deletes everything they
> applied. The cutover disables pruning on the old Kustomizations
> first — then it is additive-only.

### Probe evidence (k8x0t, kustomize-controller v1.10.2)

- A `prune: false` KS deleted → its objects **survive**, the KS
  deletes cleanly (the finalizer releases). This is the mechanism
  the base layer relies on.
- A `prune: true` KS deleted while another KS manages the same
  object → the object is **deleted anyway**; the surviving manager
  re-creates it only on its next reconcile (1m in the probe; the
  root KS's interval is 10m — a full-workload outage window).
- A kubectl-patched `spec.decryption` on the root KS survived
  ROUTINE operator reconciles but was STRIPPED by any FluxInstance
  `spec.sync` change (live-proven: the first v2 apply shipped the
  Secrets as ciphertext until re-patched). Superseded by the
  git-declared layer CRs (§4).
- The `gateway-api-crds` KS CR (v1) shipped IN GIT, applied by the
  root KS — a kubectl patch on it is reverted by the next root
  reconcile (artifact SSA beats Update). Git commit or it does not
  exist.

### Phase A — disarm the old KSs (reversible, do first)

1. v1 repo, `clusters/k8x0t/levels.yaml`: `prune: false` on ALL
   FOUR level KSs (mesh, network, operators, applications).
   Commit + push, reconcile source → root KS, verify live:

   ```bash
   kubectl -n flux-system get kustomizations \
     -o custom-columns='NAME:.metadata.name,PRUNE:.spec.prune'
   ```

2. v1 repo, `base/gateway-api-crds.yaml`: flip the
   `gateway-api-crds` KS CR to `prune: false` **in the file**,
   commit + push + reconcile (the same shared-base note as §4's
   migration applies; deleting this KS with pruning on takes the
   CRDs — and via CRD garbage collection every
   Gateway/HTTPRoute/ListenerSet object — with it).
3. Swap `sops-age` to the fleet key:

   ```bash
   kubectl -n flux-system create secret generic sops-age \
     --from-file=age.agekey=.keys/flux.agekey \
     --dry-run=client -o yaml | kubectl apply -f -
   ```

### Phase B — switch

4. Recreate the git auth secret from the V2 repo's deploykey:

   ```bash
   kubectl -n flux-system create secret generic flux-system-git-auth \
     --from-file=identity=./deploykey \
     --from-file=identity.pub=./deploykey.pub \
     --from-file=known_hosts=./known_hosts \
     --dry-run=client -o yaml | kubectl apply -f -
   ```

5. Patch the sync block (never re-apply a fresh FluxInstance) and
   add the decryption patch (§4) if the instance lacks it:

   ```bash
   kubectl -n flux-system patch fluxinstance flux --type=merge \
     -p '{"spec":{"sync":{"kind":"GitRepository","url":"<repo-url>","ref":"refs/heads/main","path":"clusters/<name>","pullSecret":"flux-system-git-auth"}}}'
   ```

6. Reconcile the SOURCE, verify the artifact revision, then the
   root KS (the `--with-source` race lesson). The root applies the
   new tree and prunes its old inventory (the four level KS CRs +
   the gateway-api-crds KS CR + the old gateway-api
   GitRepository — all disarmed in Phase A, so they die WITHOUT
   cascading). The app objects the dying levels leave behind are
   SSA-adopted — zero churn, secrets decrypted on the way in.

### Phase C — verify + cleanup

7. THREE Kustomizations (flux-system + base + apps), all Ready; the
   old level KS CRs and the gateway-api-crds KS CR gone (root-pruned
   from the old inventory, disarmed — no cascade, no manual
   deletion); kiali POD up; the flux-web UI answers; issuer Ready;
   the ACME probe passes; the old repo is no longer pulled.
8. The decryption checks (§5) — mandatory.
9. **Orphan sweep** — objects the old levels applied that v2 does
   not re-apply persist unmanaged; decide per object. On k8x0t the
   sweep resolved same-day (VictoriaMetrics ported — now
   `components/victoriametrics`, applied by the base KS). The
   adoption lesson (cost a parallel stack, not an outage): verify
   EVERY identity field against the LIVE objects before an
   adoption apply — the first port took the namespace from the v1
   files' `name:` field instead of the live one and minted a
   silent parallel stack (fresh helm releases, a second operator,
   an empty PVC). The VM CRDs survived only because the charts ship
   them with `helm.sh/resource-policy: keep`.

### Design history: the decryption design's four shapes (Nov 30)

All live-tested on k8x0t the same day:

1. **kubectl-patched root KS** — stripped by any sync change.
2. **git-declared root-sync.yaml pair** (flux bootstrap style,
   self-included) — declarative, but costs a controllers-only
   FluxInstance + one imperative apply post-deploy. The operator
   deletes its generated pair within ~15s of `spec.sync` removal.
3. **the apps-KS split** — died live: disarming a SELF-INCLUDED
   root KS from outside is worthless (the artifact's force-apply
   re-asserts `spec.prune` before the prune runs); the KS pruned
   itself and its deletion-finalizer tore the platform down
   mid-flight. **Never disarm a CR whose own artifact re-asserts
   its spec.**
4. **final** — the FluxInstance `kustomize.patches` for the root +
   git-declared layer CRs carrying their own decryption: the
   operator is the single writer, git owns every layer's spec.

### The base-KS split (Nov 30)

The permanent incident-proofing after shape 3: the platform moved
to `clusters/<name>/base/` under the git-declared `base`
Kustomization (`prune: false`), transitioned via the
operator-rendered prune:false dance (§4's migration recipe) with
zero churn (istiod's uptime unchanged throughout).

### k8xq5 — parked by decision

"Only VM; the old cluster stays as is." k8xq5 keeps pulling the v1
repo indefinitely; the experiment repo therefore stays live. If
ever reversed: upgrade calico to >= 3.32 FIRST (the CNP — its
flux-system NPs are an enforcement gap on 3.31), then the same
Phase A→C.

## 9. Rules — every incident this design encodes

| Lesson (how we learned it) | Rule |
|---|---|
| `git add -A` committed the deploykey to all three remotes (filter-repo + force-push recovery) | credential files live at the root gitignored; commits stage EXPLICIT paths; `make check` before every commit |
| The CNP from→list fix sat uncommitted through three ships | the pre-commit sweep renders EVERY kustomization; nothing ships unrendered |
| A namespace transformer clobbered kiali-allow into istio-system — TWICE | no transformers anywhere; explicit namespaces; Gateway-targeted ALLOWs in explicit-ns files |
| The level transformer injected a namespace into the cluster-scoped CNP | same rule; cluster-scoped objects render namespace-free (ns-check enforces both) |
| The operator-generated flux-system NPs deny the ACME solver; calico 3.31 did not enforce them, 3.32 does | the Admin-tier CNP ships in base; calico >= 3.32 is a hard prerequisite |
| helm prunes the chart-created Kiali CR; the ansible operator never re-reconciles the flux-recreated CR (2.5-day outage) | kiali is a per-cluster OPT-IN CR; after any CR prune/recreate: `rollout restart deploy/kiali-operator` + verify the POD |
| kiali config-only changes update the ConfigMap without rolling the pod | verify the LIVE value empirically; `rollout restart deploy/kiali` if stale |
| flux 2.10.x doesn't auto-trigger dependents on dependency flips | GONE with the layered design — no dependency chain exists |
| `--with-source` reconciles race the artifact fetch (three stale-artifact failures in one afternoon) | reconcile the SOURCE, verify the artifact revision, THEN the Kustomization |
| SOPS MAC covers metadata; a failed `sops -e > target` truncates the file | decrypt → edit → re-encrypt via `.keys/` scratch; dotfile scratch is gate-ignored, tree scratch breaks the gate |
| A layer KS without `spec.decryption` applied the `.enc.yaml` secrets as ciphertext (live-caught twice) | every KS that syncs encrypted files carries its own decryption in its CR; the C9 grep is mandatory after any layering change |
| New cluster = new LB address (dead DNS; ACME starves) + the DENY range hardcoded an old pool (403s) | verify the LB in range BEFORE the first cert; the DENY range is a per-cluster value (lb-range.yaml) |
| The PROXY-protocol annotation chain is inert on this istio build | documented as-is; reason about DENY sources as the raw TCP peer |
| The kiali CRD has no auth.openid.client_secret — deployment.secret_name IS the mount path | the confidential-client recipe rides the component |
| A bare `ghcr.io/...` URL is an invalid HelmRepository spec — the charts KS stuck False on validation | OCI chart repos always carry the `oci://` scheme |
| Stripping a KS finalizer does NOT survive a source revision bump: the reconcile re-adds it before the RS's input-id GC → the prune:true KSs finalized-pruned anyway (paid twice) | for an input-identity migration: SUSPEND the prune:true KSs first, THEN strip their finalizers, migrate, unsuspend (§13) |
| The STALE-NAME CLASS (2026-12-01, twice in one day): a renamed object leaves refs behind — the issuer's http01 solver pointed at Gateway `public` (every ACME order pended: solver routes attached to nothing, parents: []) and EVERY per-host ALLOW policy carried the same dead name — INERT (an AuthorizationPolicy targetRef that matches nothing = the workload has NO authz = everything passes; the "deny-by-default" was theater until the names matched) | a rename sweeps EVERY reference (grep the old name); verify the ALLOW BINDS (the policy's targetRef must match the live object) |
| The READER TOKEN binds the SA's UID (12-01): the chart upgrade replaced the vendored kiali-reader SA (new uid) and the Nov-30 TokenRequest token 401'd at the spoke's apiserver — kiali's startup FATAL ("failed to get server groups") was the REMOTE client's discovery, not the home cluster; "the adoption kept the SA" (name-match) was a worthless check | after ANY reader-object replacement: re-mint (`kubectl create token kiali -n istio-system --audience=<spoke-url> --duration=8760h`) and ship via the sops round-trip; NEVER `sops -e > target` (a failed run truncates the git secret — the mv-form + the gate save it) |
| A CAPTURED GATEWAY cannot reach captured backends (2026-12-01, live-proven): gateway(ambient)+app(ambient) = "no healthy upstream" (the envoy's own outbound hijacked by the node's ztunnel breaks its upstream connects); gateway(captured)+un-captured apps worked all along (flux-web, kiali) | the gateway stays OUT of ambient capture (istiod's default) — the standard north-south path: plain envoy outbound → the target's captured inbound (the app's ztunnel still sees the traffic; the app keeps the mesh) |
| The `groups` client scope must be a DEFAULT scope on every keycloak client | the console checklist per client (§1) |
| THE SCOPE'S MAPPER IS THE LOAD-BEARING PART (12-01 night): the realm's `groups` scope carried a flux-web-era CLIENT-ROLE mapper — the `groups` claim held client roles (manage-account/view-profile), never the memberships, so EVERY group-gated k8s binding matched nothing (radar's empty views). The proper shape: ONE `oidc-group-membership-mapper` (claim.name=groups, full.group.path=false — the leaf names the k8s Group bindings expect). kcadm: the scope's mappers live under `client-scopes/<id>/protocol-mappers/models` (the generic delete path 404s); VERIFY with a throwaway user + a real ROPC token (needs firstName/lastName — keycloak 26's user-profile — + directAccessGrantsEnabled temporarily on the client; clean up after). The change is realm-wide: every client's tokens change shape | the radar/OIDC flows: re-login required for existing sessions |
| Cross-ns route→ListenerSet attachment does not work on this istio build | ListenerSet + route always same-ns (the app component owns both) |
| Gateway API demands the ReferenceGrant in the SECRET's namespace | same-ns certRefs only (the one documented exception: a future shared wildcard cert) |
| Dotted-URL keys break under flux SSA | openid via real DNS, always |
| A FluxInstance in a foreign namespace is accepted by the API (the CEL pins only the NAME to `flux`) and silently ignored — the operator watches only its RUNTIME_NAMESPACE (3-minute live demo, zero status) | one operator, one instance, one namespace: remote clusters are managed by kubeConfig'd resources, never by extra FluxInstances |
| The second-operator experiment: its FluxInstance finalizer deleted the CLUSTER-SCOPED flux CRDs (its components' set) → CRD garbage-collection wiped the hub's Kustomizations + source objects mid-flight, and its `--watch-all-namespaces` controllers had rewritten the root GitRepository's artifact URL to their own (dead) service; the hub self-recovered via the FI re-render + the git-declared layers re-applying (zero churn — istiod uptime unchanged) | NEVER a second flux-operator or FluxInstance on the hub; the recovery shape (trigger the FI reconcile, git re-applies the layers, SSA adopts the live objects) is the design's own incident path |

## 10. Add a spoke — the DETAIL behind Procedure 2
(hub-managed — zero flux on the spoke)

The canonical flux hub-spoke shape: everything the spoke owns on
the hub lives in a namespace named after it; the spoke itself gets
namespaces, helm releases and CRs — never a flux object.
Registration is the DIRECTORY TREE (§13): a spoke exists iff
`spokes/clusters/<name>/` does — no inputs entry, no layer listing,
no wiring content.

### Git (the whole bootstrap — nothing to run on the spoke)

1. Create `spokes/clusters/<name>/` with:
   - `kubeconfig.enc.yaml` — the spoke admin kubeconfig, sops'd
     via the `.keys/` round-trip (mint the KaaS `customer-admin`
     token; check its JWT `exp` — rotate by re-sopsing over the
     same file);
   - `input.yaml` — the spoke's REGISTRATION (a ResourceSetInputProvider,
     type Static, `defaultValues: {name: <name>}`, labeled
     `app.kubernetes.io/part-of: spoke-wiring`): the three RSs
     collect every provider with that label — the RS FILES NEVER
     CHANGE for fleet membership;
   - `kustomization.yaml` — the identity build (the credential +
     the registration; the hub Namespace is rendered by the
     ResourceSet);
   - optionally `charts/` + `plain/` — the spoke's opt-in builds:
     thin per-spoke dirs. A spoke needing DIFFERENT content does
     not fork anything — the file picks + patches are local to
     its dirs (routing rule: helm + `valuesFrom` config →
     `charts`; spoke-consumed plain → pre-install ns/CRD files →
     `plain`).
2. **THE BOOTSTRAP (one imperative step)**: `kubectl --context <hub>
   -n flux-system apply -f spokes/clusters/<name>/input.yaml` —
   ONCE. The registration's vehicle is the identity KS, which the
   RS renders FROM the registration's input: at COLD START the
   circle must be broken by hand (live-proven 2026-12-01: without
   this apply the RSs go Ready with ZERO inputs and GC everything).
   After the apply the identity KS owns the provider (SSA) and
   the loop is self-sustaining.
3. `make check` (renders every build + the RS per registration),
   commit the EXPLICIT paths, push. The chain (§13) wires the
   spoke; the ResourceSets render SEVEN objects per spoke: the hub
   Namespace + the `identity` KS (flux-system — decrypts the
   kubeconfig secret into the namespace) + the `kiali-remote`
   HelmRelease (the upstream kiali-server chart, reader-only) + the
   platform pair `platform`/`base` (prune: false) + the add-on pair
   `charts`/`plain` (prune: true).

### Convergence + verification

- `platform` applies the spoke's namespaces + vendored CRDs + the
  kiali reader (kubeConfig'd). `base` + `charts` apply hub-side —
  the HUB's helm-controller installs the releases into the spoke
  through the injected `spec.kubeConfig`. `plain` applies
  spoke-side and retry-converges once the operators register
  their CRDs (~minutes on a cold spoke).
- Hub: `kubectl -n <name> get ks` (four, Ready) +
  `kubectl -n flux-system get ks identity` + the chain states
  (§13: the AG, the provider, the RS — all Ready).
- Spoke: the platform pods (istiod/cni/ztunnel, cert-manager,
  vm-operator), the CRs — and ZERO flux objects:
  `kubectl get gitrepository,ocirepository,helmrelease,kustomization -A`
  returns nothing.
- The first exposed host: verify the DENY admits the LB's SNAT pool
  (403 through the gateway = the pool drifted — fix the component
  default; no per-cluster patches exist; RUNBOOK §5).

### Decommission + rotation

- Decommissioning a spoke = `git rm -r spokes/clusters/<name>`,
  push. The chain GCs in order (§13): the identity KS prunes the
  provider → the ResourceSet garbage-collects
  exactly that input's rendered objects (live-proven: the removed
  input's objects go, the others survive). The `charts`/`plain`
  KS deletions FINALIZE-PRUNE their inventories (the add-ons
  uninstall from the spoke); the `platform`/`base` KS deletions
  leave the spoke's platform in place (prune: false — the mesh
  is a manual cleanup or dies with the cluster); the hub Namespace
  deletion takes the credential secret with it. Then the spoke
  cluster itself. NEVER delete the `spokes` ResourceSet object —
  that deletes EVERY spoke's wiring at once (the same GC,
  fleet-wide).
- Rotating the kubeconfig = sops the new one over the same
  `kubeconfig.enc.yaml`, push — the identity KS re-applies the
  secret and the controllers pick it up on their next reconcile.

### Resetting a spoke cluster (live-proven 2026-12-01, k8x0s)

A reset is NOT a clean boot by itself: the hub-side HelmReleases
keep their stale "Helm install succeeded" state and NEVER
re-attempt against the fresh cluster (only a spec change re-triggers
— during the test the istio releases reinstalled solely because of
the clusterName patches; cert-manager never did, and `plain`
deadlocked on its missing CRDs). The clean reset:

1. `kubectl --context <hub> delete ns <name>` — the spoke's entire
   hub-side footprint goes (wiring, KSs, HRs, secret).
2. The prune:true KS's finalizer may HANG: its kubeconfig secret
   dies with the namespace, so the final prune cannot run. Strip it:
   `kubectl -n <name> patch kustomization plain --type json -p
   '[{"op":"remove","path":"/metadata/finalizers"}]'` (the prune is
   moot — the fresh cluster holds none of its inventory).
3. Trigger a source reconcile; git re-applies the wiring → the KSs
   are NEW objects → they recreate the HRs as NEW objects →
   helm-controller does FRESH installs. Full convergence
   (crds→base→charts→plain, all four True): ~2 minutes.
4. Re-mint the kiali reader token (TokenRequest against the fresh
   cluster's `kiali` SA) into `kiali-multi-cluster-secret` — the
   reset brings a new CA; the old kubeconfig in the secret is dead.
   The kiali operator auto-restarts on the secret change.

Caveat: a sops EDITOR PLUGIN can skew the nested kubeconfig block
(one leading space from line 2 on) — the secret then decrypts fine
but its kubeconfig is invalid YAML and every kubeConfig'd KS fails
with a kubeconfig parse error. Rebuild the manifest via the
`.keys/tmp.enc.yaml → sops -e → mv` round-trip instead of editing
the .enc.yaml in place; `.decrypted~*` leftovers are gitignored.

## 11. Cutover from v2 — EXECUTED 2026-12-01

The cutover turned out even simpler than planned: v3 force-pushed
OVER v2's remote (same URL, same branch, same sync path) — the
FluxInstance needed NO re-pointing at all. One `git push --force`
+ one source reconcile = the whole migration.

- The root KS re-synced the new build: created `crds`/`charts`/
  `plain`, pruned the old `apps` KS (it was prune: false — its
  objects survived), SSA-updated `base` + `spokes`. Every level
  True at 99bc459 within ONE poll.
- Zero churn, verified: hub istiod created 2026-11-30T16:17:37Z,
  spoke istiod 2026-12-01T12:32:19Z — untouched through the
  migration; all hub-side HRs True, and the spoke's 7 flipped
  `kubeConfig.secretRef` to the renamed secret with no reinstall.
- Manual cleanup (the spokes layer is prune: false BY DESIGN — git
  can never delete spoke wiring): deleted the orphaned
  `k8x0s/components` KS (its path died with the v2 tree) and the
  old `spoke-k8x0s-kubeconfig` secret (renamed to
  `spoke-kubeconfig`).
- v2 is archived locally: ~/code/k8s/fluxcd-v2, tagged `v2-final`
  (ca44340). The remote now serves v3 only.
## 12. Fleet observability — the Kiali multi-cluster view (disjoint meshes)

The hub Kiali (kiali.k8x0t.svenwiltink.nl) observes every spoke
alongside the hub — WITHOUT any mesh coupling: the meshes stay
disjoint (no shared CA, no east-west, no cross-cluster routing);
only API reads + telemetry cross the boundary. Three pieces, all
riding the four-level model:

- **Reader RBAC** (spoke-side): the vendored kiali-server-chart
  view-only SA + ClusterRole + binding (`components/kiali-remote`)
  — every standard spoke accepts the hub Kiali's read-only API
  access. DELIVERY: NO vendored RBAC — the RS renders a
  `kiali-remote` HelmRelease per spoke pulling the kiali-server
  chart from kiali's own helm repo (spokes/kiali-repository.yaml),
  rendered with exactly the flags kiali's
  kiali-prepare-remote-cluster.sh passes to helm template
  (deployment.remote_cluster_resources_only etc.). The chart's
  object names (the kiali SA, the kiali-viewer role) match the
  live reader — the install SSA-adopts it.
- **The kubeconfig** (hub-side, `plain/kiali/`): the
  `kiali-multi-cluster-secret` (sops'd), stringData keyed by the
  cluster name, TokenRequest-minted 365d exactly like the spoke
  kubeconfigs — ROTATE the same way (§10-style) before it expires.
  The kiali operator auto-detects the secret (name + label) and
  restarts the server on change.
- **The telemetry relay**: each spoke's PLATFORM ztunnel relay
  (`components/ztunnel-relay`, riding spokes/platform for every
  standard spoke) scrapes ONLY the ambient L4 data plane (the
  ztunnel pods' per-pod traffic stats) and remote-writes STRAIGHT
  to the hub relay LB (`hub/plain/relay/`, source-ranged to the
  SNAT pool) — every series stamped `cluster=<name>` by the RS's
  platform-KS patch (the per-input `spec.externalLabels`; the HUB
  stamps itself via its own vmagent). The hub vmsingle is then
  Kiali's single fleet-wide metrics endpoint; spokes keep NO
  local store (deliberate — a spoke relays only what the fleet
  graph needs). NOTE the coverage change: only ztunnel (L4) series
  come off a spoke now — its control-plane series (istiod health
  etc.) stay local-only, so Kiali's spoke detail degrades to the
  data-plane edges. The vm selector fields are standard
  LabelSelectors (the operator's admission WEBHOOK rejects unknown
  fields — live-proven with matchNames — the CRD is lax but the
  webhook is the real schema).

Live-proven (2026-12-01): kiali 2.35 discovered `k8x0s
Accessible=true` + `k8x0t IsKialiHome=true`, health refreshing
across both clusters; the spoke's istio_tcp series on the hub
vmsingle cluster-labeled, zero remote-write errors; spoke→relay
answers in ~20ms.

Caveats (accepted):
- The relay LB is semi-public if the TransIP CCM ignores
  `loadBalancerSourceRanges` (the production shape: a gateway route
  + auth).
- vmsingle has two selecting services now (ClusterIP + relay) —
  kiali logs a cosmetic waypoint-capture warning for that workload.
- The MESH page renders both clusters' control planes (each istiod
  its own — a fair picture of two independent meshes); the unified
  mesh map is an istio-multi-cluster feature deliberately not built.
- The vm-operator DROPS unknown per-remoteWrite fields silently
  (lax CRD, strict Go API — live-proven with per-target
  `relabelConfigs`): use `spec.externalLabels`.

## 13. The wiring inputs — the fleet list (and the generator ledger)

The wiring is THREE ResourceSets by concern (rs-identity /
rs-platform / rs-addons), each carrying the SAME `spec.inputs` —
ONE ENTRY PER SPOKE. The gate's drift wall: all three lists
IDENTICAL + matching `spokes/clusters/*/` both ways. Onboarding =
the dir + the line in each RS; decommission = the reverse (each RS
GCs exactly its input's slice — probe-proven). NEVER delete an RS
lightly; each GCs its own slice (rs-addons alone = the opt-ins).

THE REGISTRATION CHAIN (live 12-01, the full circle): the fleet
list moved from the RSs' spec.inputs into the spokes' OWN
registration files (input.yaml — Static providers, collected by
ONE identical label selector in all three RSs; the identity KS
applies each provider hub-side, prune: true → decommission =
rm the dir, no orphans, no RS edits). THE COLD-START DEADLOCK
(live-proven the hard way): the provider's vehicle is the RS-
rendered identity KS — at cold start NOTHING applies the
provider, the RSs go Ready with ZERO inputs and GC EVERYTHING;
the unlock = ONE manual `kubectl apply` of the registration
(the §10 bootstrap step), after which the identity KS owns it.
The strips held through the GC: istiod/podinfo/the reader SA
ages unchanged — the spoke never noticed the unmanaged window.
The input id is now PROVIDER-UID-DERIVED (not
adler32(rs-ns/name)): stable while the provider object lives
(a spoke re-registration = a new uid = one churn cycle).

The RS-SPLIT MIGRATION (live-proven 2026-12-01, zero churn): the
old single RS's GC deletes everything it rendered before the new
RSs re-render — the recipe held it: SUSPEND the prune:true KSs,
strip charts/plain/identity + the kiali-remote HR (they die
without pruning/uninstalling; the new RSs SSA-adopt the live
objects), then delete the old RS. The only residue: the hub ns +
credential churn once (a seconds gap the kubeConfig'd KSs retry
through; the spoke's workloads never notice — they run no flux).
The split itself verified zero-churn: istiod/podinfo/the reader SA
ages unchanged. The input identity is the id =
`adler32("<namespace>/<name>")` — for a static entry the RS's ns +
the input's name. Live-proven at the generator removal: the
AG-era artifact (flux-system/k8x0s) and the static entry
(flux-system/k8x0s) derived the SAME id, so the input-source swap
GC'd NOTHING — zero churn, the KSs kept their ages. A spoke RENAME
always re-identifies → the RS GCs and re-renders that spoke →
the prune:true KSs' deletion finalizers PRUNE their inventories
(the add-ons churn once and self-heal from git; the platform pair
is immune). The ZERO-CHURN recipe for such a swap (suspend-first,
live-proven 2026-12-01):
SUSPEND the prune:true KSs (a suspended KS never reconciles, so a
source revision bump cannot re-add the finalizer) → strip their
finalizers → swap → the RS GC deletes them WITHOUT pruning → the
new KSs SSA-adopt the live add-ons. The RS also re-creates the hub
Namespace + the credential secret in the same re-render (a brief
credential gap, self-healed in seconds — the spoke's workloads
never notice).

### The generator ledger

The AG ran twice, retired twice (2026-12-01): the input-discovery
use (below) and a composition use for the kiali reader. The
composition died on a probed fact: our helm-controller 2.10.x has
NO artifact-chart consumption (spec.chart.artifact and
spec.sourceRef are unknown fields — a newer-flux shape), and an
unrendered chart in an artifact is useless to a Kustomization.
THE FINAL SHAPE: no generator at all — the kiali reader ships as
THE UPSTREAM HELM CHART (an RS-rendered HelmRelease per spoke; the
chart IS the artifact, the fleet's own helm machinery renders it).
The source-watcher FI component came off with it.

### The generator experiment (REMOVED 2026-12-01, by call)

The `source-watcher` FI component + an ArtifactGenerator
(`pathPattern: "@fleet/spokes/clusters/{name}"` — one labeled
ExternalArtifact per spoke dir) + ONE ExternalArtifact-type
provider fed the RS. What it bought: mkdir-only onboarding +
fully git-native decommission (the AG GC'd its artifacts).
What it cost: a dedicated controller on the hub, two extra object
types in the wiring chain, artifact storage churn — and the
artifacts themselves were FINGERPRINTS NOTHING CONSUMED (the KSs
read the repo by path; the RS consumed existence + labels only;
the copy was reduced to one manifest before the removal). Probe
evidence it leavee behind: the AG is content-addressed (an
unrelated repo change re-digests nothing; a spoke-dir change
re-digests only that spoke); the AG-chain input id was
`adler32("<ns>/<artifact-name>")` — stable across revisions.
kustomize v5.8.3 does NOT glob resource paths (directory or file
globs — `evalsymlink failure on '*'`): the dir-driven include had
to ride the RS render, never a kustomization.

### Identity + churn (probe-proven 2026-12-01)

- The input identity is `id = adler32("<ns>/<artifact-name>")` —
  computed: `adler32("flux-system/k8x0s") = 1021511295`, matching
  the export. STABLE across artifact revisions (name-derived, not
  digest-derived).
- **Content-bump probe**: a spoke-dir-only change → the artifact
  digest moved (`sha256:155747… → a77ed3c…`), the id did NOT, the
  four KS ages kept growing, the pods untouched. Spoke content
  changes NEVER touch the wiring.
- **No-op probe**: an unrelated repo change → no artifact revision
  change at all (content-addressed decomposition).
- **The migration cost (paid twice, then understood)**: changing
  the input IDENTITY (the provider-type switches: inline → Static
  → ExternalArtifact) makes the RS treat the spoke as a NEW input:
  the old input's rendered KSs are GC'd, and the prune:true KSs'
  deletion-finalizers PRUNE their inventories (the add-ons
  uninstall; the platform survives — prune: false). Stripping the
  KS finalizers does NOT prevent it: the source revision bump
  re-triggers every KS reconcile, which RE-ADDS the finalizer
  before the GC runs. THE RECIPE for a future identity migration:
  SUSPEND the prune:true KSs (`spec.suspend: true`) → strip their
  finalizers → migrate → unsuspend. (The finalizer strip DOES work
  on QUIESCENT objects — it saved the platform during the
  inline→base-KS helm migration.)
- kustomize v5.8.3 does NOT glob resource paths (directory or
  file globs — both fail with `evalsymlink failure on '*')`; the
  dir-driven include had to ride the RS render instead.
