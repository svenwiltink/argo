# fluxcd-v3 — Flux GitOps: one hub, managed spokes

The hub-spoke rework of fluxcd-v2: ONE hub runs all of flux; spokes
run nothing but their workloads. v2 proved every wall live (the
evidence ledger: DESIGN.md + RUNBOOK §9); v3 is the shape that
accepts them by construction — the walls are enforced by the gate,
not by convention.

## The design

The experiment chained five Flux Kustomizations
(mesh → gateway-api-crds → network → operators → applications, via
`dependsOn`) to solve three problems that all have cheaper answers:

| Problem the levels solved | v2 answer |
|---|---|
| CRD-before-CR ordering (kiali, cert-manager, gateway-api CRDs) | flux retries unknown-kind applies until the CRD registers; HelmRelease ordering stays INSIDE helm-controller (`dependsOn` between HelmReleases) |
| SOPS decryption | each Kustomization CR that syncs encrypted files carries `spec.decryption` in git; nothing to patch at runtime |
| Deterministic bring-up on a fresh cluster | retry convergence — minutes on day one, zero ever after |

What the levels **cost** (all three live incidents from the reset
test): flux 2.10.x does not auto-trigger dependents when a dependency
flips (every bootstrap needed manual reconcile nudges); a failed
level blocks everything below it while the levels above stay green;
five Flux Kustomization manifests per cluster plus a root listing
them.

### The Kustomization layers

Three Kustomizations per cluster (plus `spokes` on the hub), one job
each:

| Kustomization | Declared where | Path | Prune | Decryption | Owns |
|---|---|---|---|---|---|
| `flux-system` (root) | the FluxInstance `spec.sync` — operator-generated | `clusters/<name>` | `true` | via the FluxInstance `kustomize.patches` (inert — no encrypted files ride the root build) | ONLY the layer CRs — a pure router |
| `base` | `clusters/<name>/base.yaml` | `clusters/<name>/base` | **`false`** | `sops-age` | the platform INSTALLS: the mandatory base build + the operator installs (installs only — the cold-boot rule) |
| `apps` | `clusters/<name>/apps.yaml` | `clusters/<name>/apps` | **`false`** | `sops-age` | the CR layer: everything whose kind an installed operator serves (the gateway profile, issuers, the VM stack, the app objects + their `.enc.yaml`) |
| `spokes` (hub only) | `clusters/k8x0t/spokes.yaml` | `clusters/k8x0t/spokes` | **`false`** | `sops-age` | the hub-spoke wiring: per-spoke hub namespace + sops'd kubeconfig + the spoke's layer KSs |

- **`base` is prune-protected on purpose**: a root-KS event (deletion,
  a bad transition, a self-prune accident) can never cascade into
  istio or the CRDs — a `prune: false` Kustomization's deletion
  leaves its objects in place (live-proven; see RUNBOOK §8). The
  flip side: an object *removed* from the base build is NOT
  auto-pruned — clean it up manually.
- The root build carries ONLY the layer CRs — no objects of its
  own, nothing to double-manage. Neither layer's path contains
  its own CR (no self-inclusion, no transition hazards).
- The operator (helm chart) + the FluxInstance own the sync; the
  FluxInstance's `spec.kustomize.patches` can still patch the
  generated root Kustomization (that is how a root-level change is
  rendered declaratively).

### Hub-and-spoke (managed spokes)

A spoke is managed ENTIRELY from the hub — the canonical flux
hub-spoke shape (upstream: `fluxcd/flux2-hub-spoke-example`):

- On the **hub**, a spoke owns a namespace **named after itself**
  (`k8x0s`): its layer Kustomizations, the sops-encrypted kubeconfig
  Secret, and the hub-side HelmRelease objects. The wiring rides the
  `spokes` layer (git: `clusters/k8x0t/spokes/<name>/`).
- On the **spoke**: zero flux. No controllers, no operator, no
  FluxInstance, no flux CRs, no secrets. The hub's controllers do
  all the work through the kubeconfig:
  - plain + CR content → Kustomizations with `spec.kubeConfig`
    (apply, health, prune against the spoke's API);
  - helm content → HelmReleases stay **hub-side**, patched with
    `spec.kubeConfig` — the HUB's helm-controller installs into the
    spoke. Hub-side placement is the KS's `targetNamespace` (the
    controller-injected namespace transformer — the canonical
    example's mechanism); each release's spoke-side placement is
    carried by the components themselves — explicit
    `storageNamespace`/`targetNamespace` equal to the component ns
    (no-ops on the hub, load-bearing for spokes). The only per-spoke
    patch left is the kubeConfig injection.
- The spoke platform is **defined once** — the shared profile
  (`clusters/k8x0t/spokes/_profile/{crds,base,components}`): the
  class-pure builds (namespaces + vendored CRDs; the helm files; the
  CR layer), their file-pick lists, and the kind-targeted kubeConfig
  injection with a FIXED secret name (the per-spoke namespace
  disambiguates). A platform change flows to every spoke with one
  edit.
- **All spoke KSs are `prune: false`**: no hub-side event can ever
  delete anything on a spoke; decommissioning is a manual procedure
  (RUNBOOK §10).
- Adding a spoke = create the cluster, sops its kubeconfig into the
  wiring (5 small files, KS paths → the shared profile), push. ZERO
  imperative steps on the spoke itself. A spoke needing different
  content gets thin per-spoke builds that include the profile and
  override (RUNBOOK §10).
- Alternatives ruled out empirically (RUNBOOK §9): a per-spoke
  FluxInstance (the operator watches only its RUNTIME_NAMESPACE),
  and a second operator (its instance finalizer deletes the
  cluster-scoped flux CRDs — an outage on the hub).

## The tree

```
fluxcd-v2/
├── .sops.yaml                  ONE creation rule, ONE recipient
├── .keys/flux.agekey           gitignored; the fleet private key
├── bootstrap.yaml              gitignored template: the FluxInstance
│                               (sed → <name>-bootstrap.yaml)
├── operator-values.yaml         gitignored template: the flux-operator
│                               release values (web UI via
│                               configSecretName — NO credentials)
├── Makefile                    build / ns-check / sops-verify /
│                               crds-refresh — `make check` gates
│                               every commit
├── RUNBOOK.md                  the bootstrap + cutover procedure +
│                               the spoke procedure (§10)
├── base/                       the MANDATORY parts — each cluster's
│   │                           base build includes them DIRECTLY
│   │                           (mesh, gateway-api-crds, cert-manager):
│   ├── mesh/                   istio ambient — the namespaces live
│   │   └── istio/              NEXT TO the charts (namespace.yaml +
│   │                           repository.yaml + release.yaml; a
│   │                           spoke picks the classes BY FILE)
│   ├── gateway-api-crds/      VENDORED plain-YAML CRDs (pinned
│   │                           v1.5.1; `make crds-refresh`)
│   └── cert-manager/           the same flat shape; the LE
│                               ClusterIssuer is a component
├── components/                 OPT-IN, cluster-agnostic
│   ├── gateway/{public,private}
│   │                           the gateway profiles: Gateway objects,
│   │                           the :80→:443 redirect, the
│   │                           filter-loadbalancer DENY (per-cluster
│   │                           lb-range.yaml patches the pool)
│   ├── acme-solver/            the ACME-solver ClusterNetworkPolicy
│   │                           (Admin tier) — LE clusters only, and
│   │                           the reason THEY need calico >= 3.32
│   ├── selfsigned-ca/           the self-signed CA chain (root
│   │                           issuer → CA cert → the working
│   │                           cluster-ca issuer) — test/spoke clusters
│   ├── victoriametrics/        the VM operator + stack
│   ├── kiali-operator/         operator-only HelmRelease (cr.create:
│   │                           false); the Kiali CR + exposure +
│   │                           SOPS'd oidc secret are per-cluster
│   ├── flux-web/               flux-web-admins CRB + the :9080
│   │                           NetworkPolicy; exposure + the SOPS'd
│   │                           web-config Secret are per-cluster
│   └── authservice/            the gate machinery (Namespace,
│                               SA/Role/Binding, Service, Deployment,
│                               empty-chains config)
└── clusters/
    └── k8x0t/                  the HUB: the root build =
        │                       base.yaml + apps.yaml + spokes.yaml
        ├── base/ apps/         its own layers
        └── spokes/
            ├── _profile/       ★ THE SPOKE PLATFORM, defined once:
            │   ├── crds/       namespaces + vendored CRDs (kubeConfig'd)
            │   ├── base/       the helm files + the kubeConfig injection
            │   │                (hub-side; targetNamespace-placed)
            │   └── components/  the CR layer (kubeConfig'd)
            └── k8x0s/          one spoke = 5 wiring files (the hub ns,
                                the sops'd kubeconfig (spoke-kubeconfig),
                                3 KS CRs → ../_profile/*)
```

## Component catalog

**Ships on every cluster (`base/`)**: the istio ambient mesh, the
gateway-api CRDs, cert-manager + the LE ClusterIssuer. Three
components, each included DIRECTLY by a cluster's base build (no
top-level assembly).

**Opt-in (`components/`)**: the gateway profiles (public/private),
victoriametrics, kiali-operator, flux-web, authservice, the
ACME-solver CNP (LE clusters only — they carry the calico >= 3.32
prerequisite), and the selfsigned-ca chain (test + no-calico
clusters). A cluster's layer builds include exactly what it runs; a
component not listed does not exist there (kiali's operator idles
without a CR; no gate without authservice). **Keycloak is never
shipped** — the apps authenticate against the fleet's existing
keycloak (an external IdP).

On k8x0t (the hub): the base layer opts into `gateway/public` +
`acme-solver` (it issues via Let's Encrypt); the apps layer opts
into `victoriametrics` + `kiali-operator` + `flux-web` and carries
the kiali + flux-web app objects. `clusters/test` (KIND,
self-signed CA): the base layer opts into `gateway/public` +
`selfsigned-ca`, no acme-solver, no calico needed. On the **spokes** (k8x0s is the first): the shared profile carries
the platform — crds = the namespace files + the vendored gateway-api
CRDs; base = the repository/release files (hub-side HRs,
kubeConfig-patched); components = `gateway/public` + `selfsigned-ca`
+ `vm-stack` (no kiali/flux-web on spokes — no keycloak clients).

**Prerequisites (imperative, per cluster — RUNBOOK §1–4)**: for LE
clusters calico >= 3.32 (the ACME-solver CNP); the flux-operator
helm release, the `flux-system-git-auth` secret, the `sops-age`
secret, one FluxInstance apply. **A spoke needs NONE of that** —
no operator, no secrets, no FluxInstance on the cluster; its only
credential is the kubeconfig, sops'd hub-side (RUNBOOK §10).

## Rules the tree encodes

- **No kustomize namespace transformers anywhere.** They killed the
  cluster-scoped CNP twice and clobbered kiali's ALLOW twice. Every
  object carries an explicit `metadata.namespace`; components that
  span namespaces carry their cross-ns objects as explicit-ns files.
  `make ns-check` enforces both directions on every build.
- **Cert + Secret live WITH the ListenerSet** (same-ns certRef — zero
  ReferenceGrants). A future SHARED wildcard cert is the one
  documented exception.
- **Gateway-targeted ALLOWs live with their app component**
  (explicit istio-ingress) — per the final experiment decision, not
  centralized.
- **The gateway is deny-by-default**: every exposed host is one ALLOW
  entry; the ACME :80 path is admitted by the same bare-host match.
- **Vendored CRDs** (gateway-api) — one less external source, one
  less Flux Kustomization.
- **The DENY's LB range is the FLEET'S verified pool** (the TransIP
  edge's SNAT range — an infra property, shipped as the component
  default, patched by NO cluster: even KIND rides it, its bridge-
  sourced gateway traffic DENY-blocked as the accepted cost. The
  bootstrap check stays per-cluster (a rebuilt LB can present
  outside the pool — RUNBOOK §5, the check the experiment skipped
  twice).
- **The spoke platform is the shared profile, and the walls are
  gate-enforced**: plain objects and CRs reach the spoke via
  kubeConfig'd Kustomizations; helm objects stay hub-side with
  `spec.kubeConfig` injected — the spoke runs zero flux. The
  components are FLAT (namespaces next to the charts), so the
  PROFILE picks the classes BY FILE, once, for every spoke (a file
  added to a component needs its line in the profile — the opt-in
  rule, at file granularity). `make spoke-class-check` FAILS the
  build if helm kinds appear in a spoke-targeted profile (the
  dry-run wall) or a Namespace appears in the hub-side one (the
  same-object wall).

The full lessons → rules table lives in RUNBOOK §9.

## Secrets

Every git-committed secret is a SOPS(age)-encrypted `.enc.yaml` with
ONE fleet recipient. Never hand-edit a `.enc.yaml` (the MAC covers
metadata); content changes go through the decrypt → edit → `sops -e`
round-trip via `.keys/` scratch, and NEVER redirect sops output
directly into the target file (a failed `sops -e` truncates it). The
procedure + the creation rule live in `.sops.yaml`.

## Commit discipline — never `git add -A`

The experiment leaked a flux deploykey to all three remotes with one
`git add -A`; recovery took git-filter-repo + force-pushes. The
credential files (deploykey*, known_hosts, .keys/, the derived
*-bootstrap.yaml, *-token, spoke-instance.yaml) sit at the root
GITIGNORED — stage EXPLICIT paths only, and run `make check` before
every commit: it renders EVERY kustomization, checks the namespace
rules, and verifies every `.enc.yaml` decrypts with the fleet key
(dotfile scratch like `.decrypted~*` is ignored on purpose).

## Bootstrapping

RUNBOOK.md — the ordered procedure (prerequisites → operator →
secrets → FluxInstance → verify → opt-ins), the SPOKE procedure
(§10: kubeconfig → sops → wiring → push — zero cluster-side steps),
the authservice gate recipe, and the cutover path for the experiment
clusters.
