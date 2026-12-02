# fluxcd-v3 — Flux GitOps: one hub, dir-driven spokes

The hub-spoke rework of fluxcd-v2: ONE hub runs all of flux; spokes
carry ZERO flux — no controllers, no CRDs, no sources. The hub's
controllers apply into the spokes through kubeConfig'd
Kustomizations (plain objects) and per-object
`HelmRelease.spec.kubeConfig` (helm). Git is the only truth, and
registration is the DIRECTORY TREE: **a spoke exists iff
`spokes/clusters/<name>/` does.**

## The levels (every cluster: the hub and every spoke)

Platform pairs are prune-protected on purpose (a hub-side event can
never cascade into the platform); add-on pairs are pruned (git is the
source of truth for opt-ins).

| level | content | prune | side |
|---|---|---|---|
| identity (spokes, RS-rendered) | the hub Namespace + the sops'd kubeconfig secret + the REGISTRATION itself (via the `identity` KS, flux-system) | ns: RS; secret: **true** | hub |
| platform (spokes) / crds+base (hub) | namespaces + vendored gateway-api CRDs + the ztunnel relay + the kiali/radar reader RBAC | **false** | spoke / hub |
| base | the platform HELM — the `base/` build (istio + cert-manager + vm-operator) + the kubeConfig injection; a spoke declaring `baseOverride` swaps in its own overlay | **false** | hub |
| charts | opt-in helm | **true** | hub |
| plain | opt-in plain objects + CRs | **true** | spoke |

The root build (`hub/`) carries ONLY the layer CRs; the hub's levels
are `crds`/`base`/`charts`/`plain` (same semantics), plus the
`spokes` layer (the wiring chain — below).

## The wiring — THREE ResourceSets by concern, the fleet list in each

`spokes/rs-identity.yaml`, `rs-platform.yaml`, `rs-addons.yaml` are
the whole wiring, one file per concern, each rendering its slice per
fleet-list entry (2 + 3 + 2 objects): the identity (the hub
Namespace — a plain object, no chicken-and-egg — + the `identity` KS
decrypting the credential), the platform (the spoke-side platform KS
+ the base KS pointing at THE fleet build `./base` + the
`kiali-remote` HelmRelease — the upstream chart, NO vendored RBAC),
and the add-ons (the charts/plain KSs). The templates carry ONLY
per-input values (namespaces, targetNamespace, the istio clusterName
JSON-patches, the charts injection) + ONE generic conditional: the
base KS's path — `<< if inputs.baseOverride >>` the spoke's own
overlay `spokes/clusters/<name>/base` (which MUST build ON the fleet
`base/` first), `<< else >>./base`. The fleet list lives in the
spokes' OWN registration files (`spokes/clusters/<name>/input.yaml`
— Static providers, collected by ONE identical label selector in
all three RSs): the RS files NEVER change for membership, and
decommission = `rm -rf` the dir (the identity KS prunes the
provider; no orphans). NEVER delete an RS lightly — each GCs
exactly its own slice (deleting `rs-addons` alone = every spoke's
opt-ins, scoped).

Onboarding = the spoke's dir under `spokes/clusters/<name>/` (the
registration trio, RUNBOOK Procedure 2); the RS files are untouched.
`make check` renders every RS per registration and FAILS on any
mismatch — a registration without its dir, a dir without a
registration, an override without its key or the reverse (the drift
wall, both ways). THE INPUT ID IS PROVIDER-UID-DERIVED — anything
that recreates the provider (a rename, a delete + re-apply)
re-identifies it and the RS GCs + re-renders that spoke's wiring:
one add-on churn cycle, avoidable with the suspend-first recipe
(RUNBOOK §13).

(A generator-driven variant — the `source-watcher` component scanning
`spokes/clusters/` into labeled ExternalArtifacts feeding ONE fleet
provider — ran live for a day and was REMOVED by call: its artifacts
were fingerprints nothing consumed, and the automation it bought
(mkdir-only onboarding) was not worth a dedicated controller on the
hub. The full ledger + the probe evidence: RUNBOOK §13.)

## The tree

```
fluxcd-v3/
├── .sops.yaml                  ONE creation rule, ONE recipient
├── .keys/flux.agekey           gitignored; the fleet private key
├── Makefile                    build / ns-check / sops-verify /
│                               spoke-class-check / rs-render-check
│                               — `make check` gates every commit
├── RUNBOOK.md                  THE TWO PROCEDURES (hub / spoke),
│                               §10 the spoke detail, §13 the chain
├── base/                       THE FLEET PLATFORM: the helm library
│                              # (istio ambient, cert-manager, vm-operator)
│                              # + kustomization.yaml — the ONE platform
│                              # build the hub includes and every spoke's
│                              # base KS points at (namespaces UNPICKED
│                              # beside the charts)
├── components/                 the SHARED opt-in library:
│                               ├── ztunnel-relay (the spoke telemetry)
│                               └── gateway-public ★ the opt-in public
│                                   gateway (Gateway + provisioner
│                                   ConfigMap + redirect + LB DENY +
│                                   the istio-ingress ns)
├── hub/                        the HUB cluster (the FI syncs ./hub)
│   ├── crds/ base/ charts/ plain/   the four levels + the app
│   │                           objects (kiali, flux-web, relay)
│   └── kustomization.yaml      the root build: the layer CRs
└── spokes/
    ├── kiali-repository.yaml     the upstream kiali helm repo (the fetch)
    ├── rs-identity.yaml         ★ the wiring, by concern:
    ├── rs-platform.yaml         ★   identity (ns + sops KS) / platform
    ├── rs-addons.yaml           ★   (the KSs + the kiali HR) / add-ons
    ├── platform/               the shared spoke-side platform build
    │                           (namespaces + vendored CRDs + the
    │                           kiali/radar reader RBAC + the ztunnel
    │                           relay; kubeConfig'd)
    └── clusters/
        └── k8x0s/              ★ A SPOKE — exists iff this dir does:
            ├── input.yaml           the REGISTRATION (RSIP: the
            │                        name + optional baseOverride)
            ├── kubeconfig.enc.yaml  the sops'd admin kubeconfig
            ├── kustomization.yaml   the identity build (credential
            │                        + registration)
            ├── base/                the istio-1.31 OVERRIDE (the
            │                        baseOverride door; MUST include
            │                        ../../../../base first)
            ├── charts/              opt-in helm (podinfo)
            └── plain/               opt-in plain (the gateway
                                     component include (+ the replica
                                     patch), the LE issuer, the app
                                     exposures)
```

## Component catalog

**Ships on every cluster (`base/`)**: the istio ambient mesh,
cert-manager (the platform helm rides the hub's `base` and every
spoke's RS-rendered `base` KS); the vendored gateway-api CRDs ride
the spoke `platform` build.

**Opt-in**: hub-only content ships IN `hub/` (vm-stack,
kiali-operator's helm, flux-web folded into its app dir, acme-solver,
the LE issuer, radar — the gitops dashboard, read-only, in the mesh).
THE PUBLIC GATEWAY is components/gateway-public — an opt-in component
included by the hub (hub/plain/gateway/public) and by any spoke with
an ingress (spokes/clusters/<name>/plain/gateway — a thin include;
per-spoke deviations are patches there, e.g. k8x0s's replica
override). Host-specific ALLOWs and exposures stay with their apps.
`components/` also keeps ztunnel-relay (the spoke telemetry). The
kiali reader ships as THE UPSTREAM CHART (an RS-rendered HelmRelease
per spoke pulls kiali-server from kiali's own helm repo — no
vendored RBAC); the spoke-side reader RBAC for kiali AND radar rides
`spokes/platform`. Podinfo — k8x0s-only — lives in the spoke's own
dirs, exposure and all. RADAR (hub-only) is the gitops dashboard
behind its own OIDC login (keycloak, the flux-admin group gate) with
the merged-kubeconfig multi-cluster view (a reader file per spoke).
A cluster's layer builds include exactly what it runs.

**Fleet observability** (RUNBOOK §12): the hub Kiali observes every
spoke — disjoint meshes, zero coupling: the reader RBAC on each
spoke, the sops'd `kiali-multi-cluster-secret` on the hub, and each
spoke's PLATFORM ztunnel relay (the only telemetry a spoke runs:
the ambient L4 series, remote-written straight to the hub relay LB,
`cluster=<spoke>` stamped by the RS) — the hub vmsingle is Kiali's
single fleet-wide endpoint; spokes keep no local store.

**Prerequisites (imperative, HUB only — RUNBOOK §1–4)**: the
flux-operator helm release, the `flux-system-git-auth` secret, the
`sops-age` secret, ONE FluxInstance (the FI is bootstrapped outside
git; the four stock components — the `source-watcher` FI component
rode the removed generator experiment and is gone). **A spoke needs
NONE of that** — its only credential is the kubeconfig,
sops'd hub-side.

## Rules the tree encodes

- **No kustomize namespace transformers anywhere** (they killed the
  CNP and clobbered kiali's ALLOW — twice each). Explicit
  `metadata.namespace` on every object; `make ns-check` enforces it.
- **Helm never rides a spoke-targeted build** (the spoke has no flux
  CRDs — the pre-apply dry-run aborts the whole reconcile;
  live-proven twice). `make spoke-class-check` fails the build on
  helm kinds in spoke-targeted builds, a Namespace in hub-side ones,
  or a kind outside the hub-side allowlist (HelmRelease,
  HelmRepository, ConfigMap, Secret).
- **Mixed components route BY FILE** — helm + plain in one component
  is the expected case (istio is mixed): helm files +
  release-consumed config → the hub-side level they serve;
  spoke-consumed plain → `platform` (pre-install) or `plain`
  (post-operator).
- **`spec.values` is opaque** — HelmRelease value patches are
  JSON-patch form (`op: add` on the whole subtree); a strategic
  merge would REPLACE the values map (the meshConfig wipe risk).
- **No dependency chains between Kustomizations** — CRD-before-CR
  converges via retries.
- **The ResourceSet template carries ONLY per-input values + the one
  generic conditional** — the platform content stays in
  `spokes/platform` and the `base/` build (the single source of
  truth); per-spoke platform deviations ride the `baseOverride`
  overlay, never the template.
- **NEVER delete the `spokes` ResourceSet** — it renders EVERY
  spoke's wiring; its GC is fleet-wide. Decommissioning is per-dir
  (RUNBOOK §10).

The full lessons → rules table lives in RUNBOOK §9.

## Secrets

Every git-committed secret is a SOPS(age)-encrypted `.enc.yaml` with
ONE fleet recipient. Never hand-edit a `.enc.yaml` (the MAC covers
metadata); content changes go through the decrypt → edit → `sops -e`
round-trip via `.keys/` scratch, and NEVER redirect sops output
directly into the target file (a failed `sops -e` truncates it). The
sops EDITOR PLUGIN can skew nested kubeconfig blocks — the round-trip,
not in-place editing, is the rule.

## Commit discipline — never `git add -A`

The experiment leaked a flux deploykey to all three remotes with one
`git add -A`; recovery took git-filter-repo + force-pushes. The
credential files sit at the root GITIGNORED — stage EXPLICIT paths
only, and run `make check` before every commit: it renders EVERY
kustomization, checks the namespace rules, verifies every `.enc.yaml`
decrypts, renders the ResourceSet per spoke dir, and enforces the
class walls.

## Bootstrapping

RUNBOOK.md — THE TWO PROCEDURES (1: deploy a hub — prerequisites →
operator → secrets → FluxInstance → the cold-start break → verify →
opt-ins; 2: add a spoke — the registration trio → the opt-ins → the
ONE manual apply → the observability wiring), the spoke DETAIL
(§10), the input chain + its probe evidence (§13), and the incident
ledger (§9).
