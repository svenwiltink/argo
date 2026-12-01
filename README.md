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
| identity (spokes, RS-rendered) | the hub Namespace + the sops'd kubeconfig secret (via the `identity` KS, flux-system) | ns: RS; secret: **true** | hub |
| platform (spokes) / crds+base (hub) | namespaces + vendored gateway-api CRDs (+ the kiali reader on spokes) | **false** | spoke / hub |
| base | the platform HELM — FILE picks of `base/` + `components/vm-operator`, the kubeConfig injection | **false** | hub |
| charts | opt-in helm | **true** | hub |
| plain | opt-in plain objects + CRs | **true** | spoke |

The root build (`hub/`) carries ONLY the layer CRs; the hub's levels
are `crds`/`base`/`charts`/`plain` (same semantics), plus the
`spokes` layer (the wiring chain — below).

## The wiring chain — ArtifactGenerator → provider → ResourceSet

Three objects in `spokes/`, NOTHING per-spoke:

1. **`artifact-generator.yaml`** — the `source-watcher` (an extra
   FluxInstance component) decomposes the repo:
   `pathPattern: "@fleet/spokes/clusters/{name}"` turns every spoke
   dir into ONE ExternalArtifact, auto-labeled `name=<spoke>` +
   `fleet.transip.dev/spoke=true` (commonMetadata).
2. **`input-provider.yaml`** — ONE fleet ResourceSetInputProvider
   (type `ExternalArtifact`) selects the artifacts by that label and
   exports one input per artifact (the labels at the root, plus
   `id`/`name`/`namespace`/`revision`).
3. **`resourceset.yaml`** — the opinionated template;
   `inputsFrom: spokes`. Per input it renders SIX objects: the hub
   Namespace (a plain object — no chicken-and-egg), the `identity`
   KS (flux-system; decrypts the credential into the namespace), and
   the four layer KSs. The template carries ONLY per-input values
   (namespaces, targetNamespace, the istio clusterName
   JSON-patches, the charts injection).

**Identity is stable** (probe-proven): the input `id` is
`adler32("<ns>/<artifact-name>")` — derived from the artifact's
name, NOT its revision. Spoke CONTENT changes re-digest the artifact
but never re-identify the input: the wiring is untouched. Only
creating/removing a spoke dir changes wiring. Adding a spoke =
`mkdir spokes/clusters/<name>` + the sops'd kubeconfig; onboarding
and decommission are both pure git (RUNBOOK §10).

## The tree

```
fluxcd-v3/
├── .sops.yaml                  ONE creation rule, ONE recipient
├── .keys/flux.agekey           gitignored; the fleet private key
├── Makefile                    build / ns-check / sops-verify /
│                               spoke-class-check / rs-render-check
│                               — `make check` gates every commit
├── RUNBOOK.md                  §10 the spoke procedure, §13 the chain
├── base/                       the MANDATORY platform charts (istio
│   │                           ambient, cert-manager) — flat: the
│                               namespaces live NEXT TO the charts
├── components/                 OPT-IN, cluster-agnostic, routed
│                               BY FILE (helm → hub-side levels;
│                               plain → spoke-side levels)
├── hub/                        the HUB cluster (the FI syncs ./hub)
│   ├── crds/ base/ charts/ plain/   the four levels + the app
│   │                           objects (kiali, flux-web, relay)
│   └── kustomization.yaml      the root build: the layer CRs
└── spokes/
    ├── artifact-generator.yaml ★ the scanner (above)
    ├── input-provider.yaml     ★ the fleet provider (above)
    ├── resourceset.yaml         ★ the template (above)
    ├── platform/               the shared spoke-side platform build
    │                           (namespaces + vendored CRDs + the
    │                           kiali reader; kubeConfig'd)
    ├── base/                    the shared platform-HELM build (the
    │                           base/ file picks + the kubeConfig
    │                           injection; hub-side, prune: false)
    └── clusters/
        └── k8x0s/              ★ A SPOKE — exists iff this dir does:
            ├── kubeconfig.enc.yaml   the sops'd admin kubeconfig
            ├── kustomization.yaml    the identity build (credential)
            ├── charts/               opt-in helm (podinfo)
            └── plain/                opt-in plain (selfsigned-ca,
                                     vm-stack, kiali-remote)
```

## Component catalog

**Ships on every cluster (`base/`)**: the istio ambient mesh,
cert-manager (the platform helm rides the hub's `base` and every
spoke's RS-rendered `base` KS); the vendored gateway-api CRDs ride
the spoke `platform` build.

**Opt-in (`components/`)**: the gateway profiles (hub-only — spokes
are mesh-internal: no ingress, no LB), victoriametrics, kiali (the
hub's operator + CR; the spokes carry only the reader RBAC via
`kiali-remote`), flux-web, authservice, selfsigned-ca, podinfo (a
k8x0s-only chart — the per-spoke `charts/` opt-in). A cluster's
layer builds include exactly what it runs.

**Fleet observability** (RUNBOOK §12): the hub Kiali observes every
spoke — disjoint meshes, zero coupling: the reader RBAC on each
spoke, the sops'd `kiali-multi-cluster-secret` on the hub, and each
spoke's vmagent dual-writing to the hub relay LB with
`cluster=<spoke>` external labels — the hub vmsingle is Kiali's
single fleet-wide endpoint.

**Prerequisites (imperative, HUB only — RUNBOOK §1–4)**: the
flux-operator helm release, the `flux-system-git-auth` secret, the
`sops-age` secret, ONE FluxInstance (+ the `source-watcher`
component — patched live; the FI is bootstrapped outside git). **A
spoke needs NONE of that** — its only credential is the kubeconfig,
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
- **The ResourceSet template carries ONLY per-input values** — the
  platform content stays in `spokes/platform` + `spokes/base` (the
  `base/` file picks — the single source of truth).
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

RUNBOOK.md — the ordered procedure (prerequisites → operator →
secrets → FluxInstance → verify → opt-ins), the SPOKE procedure
(§10: mkdir + kubeconfig + push — zero registration), the input
chain + its probe evidence (§13), and the incident ledger (§9).
