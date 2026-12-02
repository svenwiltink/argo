# flux2 / v4 — the fleet, ArgoCD-native (design)

v3 (flux-operator + ResourceSets) proved the walls live; v4
re-derives the same fleet on ArgoCD 3.6 — not a port but a
re-expression: some v3 walls survive verbatim, several DIE by
construction (they existed only because of flux's hub-side dry-run
coupling), the engine brings new ones. v3's live state is git
history; the v4 fleet runs clean-bootstrapped (setup.md).

## The model (unchanged from v3)

ONE hub runs the engine. Spokes run ZERO engine — no ArgoCD CRDs,
no controllers: ArgoCD holds each spoke's credential as a CLUSTER
SECRET and applies to the destination directly. Git is the only
truth; **a spoke exists iff `spokes/clusters/<name>/` does.**

## Why the layers survive the twist

The v3 layers were FLUX PLUMBING (the identity KS fed the kubeConfig
injection; the base KS carried the hub-side HelmReleases; prune:false
existed because the input-identity churn GC'd prune:true
inventories). In v4 none of that plumbing exists — the layers stay
as POLICY BOUNDARIES. Each layer is one (prune,
preserveResourcesOnDeletion, destination) triple; the Application —
not the Kustomization — is the failure domain:

- **identity** (prune:true + cascade DELIBERATE): the destination
  gate; it must die with the spoke.
- **platform + base** (prune:false + preserveResourcesOnDeletion:
  true + selfHeal:false): automated.prune:false protects ONLY
  sync-time removal — the app-deletion path (appset change, spoke
  rename) cascades through the resources-finalizer unless the
  APPSET sets preserveResourcesOnDeletion:true. THE WALL IS TWO
  KNOBS. They stay separate apps deliberately: a bad istio chart
  render must not desync the CRD/RBAC app, and a version bump and
  an RBAC change must not share one sync history.
- **apps** (prune:true + cascade deliberate): ONE opt-in dir. The
  wrapper applies its Application manifests to the hub; each App
  carries its own destination — a workload (helm → the spoke) or
  a content-dir carrier (apps/edge → the spoke). The v3-era
  charts/plain split (two destinations → two dirs → two appsets)
  died with the carrier pattern.

Died with the twist: the kubeConfig injection ordering, the hub ns
per spoke, the input-identity churn (the generators key on the
dir, not a provider UID), the cold-start apply, the CRD-before-CR
dry-run wall (ArgoCD validates against the DESTINATION's API and
health-gates CRD establishment between waves).

## The translation table (v3 → v4)

| v3 (flux-operator) | v4 (argocd 3.6) |
|---|---|
| FluxInstance + 4 controllers | the argo-cd helm install (bootstrap/, OUTSIDE git) |
| root Kustomization → ./hub | the ROOT APPLICATION (app-of-apps: the hub apps + the wiring ApplicationSets) |
| GitRepository + deploykey | ArgoCD's repo connection (the same SSH deploykey) |
| the RSIP registration + the ONE manual apply | GONE: the git-directory ApplicationSet generator scans the repo — the dir IS the registration |
| three ResourceSets (identity/platform/addons) | six ApplicationSets (identity / platform / base ×3 / apps) over `spokes/clusters/*`, go-templated per level |
| the spoke's kubeconfig → kubeConfig'd KSs | the kubeconfig → the CLUSTER SECRET (the destination); apps target `{{.path.basename}}` |
| hub-side HelmReleases + spec.kubeConfig | GONE: ArgoCD renders helm → manifests → applies; no HelmRelease objects exist |
| `<< if inputs.baseOverride >>` | the spoke's `values.yaml` + go-template conditionals in the appset |
| the istio 1.31 kustomize patches | the spoke's values.yaml keys (istioVersion → the app's chart version) |
| sops: native decrypt + sops-age secret | sops: the repo-server PLUGIN (the age key mounted — a moving part the twist costs) |
| dependsOn + retry convergence | sync WAVES + health gates on the hub (across appsets NOTHING gates — RUNBOOK §3) |
| prune walls | syncPolicy.automated {prune, selfHeal} per app + the appsets' preserveResourcesOnDeletion |
| make check: build / ns-check / class walls / rs-render | make check: build / ns-check / sops-verify / appset-render |
| kiali/radar readers, the ztunnel relay, the gateway component | VERBATIM — engine-agnostic kustomize; only the APPLICATION WRAPPERS changed |

## The walls that die (flux dry-ran on the hub's API; ArgoCD validates against the destination)

- "helm never rides a spoke-targeted build" — no hub-side dry-run
  exists in v4.
- the hub-side kind allowlist — those kinds no longer exist in the
  repo (helm = source config inside Applications).
- the kubeConfig injection patch + the hub-side-helm vehicle.

## The walls that survive verbatim

- No kustomize namespace transformers — explicit
  `metadata.namespace` everywhere (`make ns-check`).
- The sops round-trip rules — scratch ends `.enc.yaml`; never
  `sops -e > target` (truncation); never hand-edit `.enc.yaml`.
- NEVER `git add -A` — stage EXPLICIT paths (the v1 deploykey leak).
- The prune asymmetry, TWO KNOBS (above).
- The components/base split + per-FILE routing for plain content.
- Registration = the dir; decommission = `git rm -r`.

## The new walls (argo-native)

- **Per-spoke AppProjects** — each spoke dir carries its
  `project.yaml` (applied hub-side by the identity app):
  destinations pinned to [the spoke (any ns) + the hub's argocd
  ns] — a spoke app can never target another cluster; sourceRepos
  = the platform repos + the spoke's chart repos. The `fleet`
  project is HUB-ONLY (in-cluster destinations); the identity
  appset (the registrar) stays in it — a project cannot bootstrap
  itself.
- **The selfHeal discipline** — platform/base: selfHeal:false
  (drift VISIBLE, not auto-reverted); add-ons: selfHeal:true.
- **The ApplicationSet blast radius** — an appset's go-template is
  FLEET LAW (only per-spoke values); deleting one = every spoke's
  slice of that concern.
- **The repo-server is the trust boundary** — the sops key mounts
  there; a broken plugin = the fleet's secrets render as ciphertext.

## The costs, honestly

- No helm release history on the spokes (render-apply; rollback =
  git-revert + re-sync). Acceptable for istio; a real semantic
  change for helm-heavy apps.
- SOPS via plugin (flux decrypted natively).
- A stateful-ish control plane: redis + repo-server to protect.
- The UI — the win the twist buys.

## The levels

| level | source | prune | destination |
|---|---|---|---|
| identity (appset) | the spoke dir: the sops'd cluster secret + project.yaml | true | hub |
| platform (appset) | kustomize: spokes/platform | false | the spoke |
| base (appsets ×3) | helm: istio / cert-manager / vm-operator (base/ values) | false | the spoke |
| apps (appset) | the WRAPPER applies the spoke's Application manifests to the hub; each inner App targets the spoke (a workload or a content carrier) | true | hub → spoke |
| the hub's own apps | hand-written Applications (hub/apps) + payloads (hub/content) | mixed | the hub |

## The tree

```
flux2 (v4)
├── .sops.yaml / .keys/     the fleet key
├── Makefile                 build / ns-check / sops-verify / appset-render
├── bootstrap/               argocd-values.yaml + project.yaml + root-app.yaml
├── base/                    the platform's helm values per chart
├── components/              gateway-public + ztunnel-relay (engine-agnostic)
├── hub/                     the hub's apps (hub/apps) + payloads (hub/content)
└── spokes/
    ├── appsets/             ★ THE WIRING: identity / platform / base (×3) /
    │                        apps — git generators over
    │                        spokes/clusters/*
    └── clusters/<name>/     ★ A SPOKE:
        ├── values.yaml             name + optional version pins
        ├── cluster-secret.enc.yaml the sops'd cluster secret (JSON rest config)
        ├── kustomization.yaml + ksops-generator.yaml    the identity build
        ├── project.yaml            the spoke's AppProject
        └── apps/                   ★ THE opt-in: Application manifests
            ├── kustomization.yaml  (lists the App files ONLY — a content
            │                        dir is never a resource here)
            ├── <workload>.yaml     an App: helm or path → the spoke
            ├── edge.yaml          the carrier App → apps/edge/
            └── edge/              the content dir (gateway, issuer, routes)
                                   — reachable ONLY via the carrier's source
```

## The registration

A spoke = a dir with FIVE files + one optional dir:

1. `cluster-secret.enc.yaml` — the kubeconfig, sops'd, shaped as
   the ArgoCD cluster secret (`argocd.argoproj.io/secret-type:
   cluster`; config = the JSON REST CONFIG — the full-yaml form is
   rejected).
2. `values.yaml` — at minimum `name: <name>`; optionally the pins
   that were v3's baseOverride (`istioVersion:` etc.).
3. `kustomization.yaml` + `ksops-generator.yaml` — the identity
   build (KRM-file ksops; the inline form dies in the repo-server).
4. `project.yaml` — the spoke's AppProject (the admission wall).
5. `apps/` — the opt-in: Application manifests (workloads +
   content carriers) + content dirs, each reachable only via its
   carrier App. The appset's generator skips an absent dir
   natively.

Onboarding = the five files + `make check` + push. NO manual apply.
The step-by-step: setup.md; the races to expect: RUNBOOK §3.
