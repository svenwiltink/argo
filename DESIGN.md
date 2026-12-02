# flux2 / v4 — the fleet, ArgoCD-native

The fourth iteration of the hub-spoke fleet experiment, IN THIS REPO
(github svenwiltink/flux2 — reused, not forked: the old clusters are
being nuked, so v3's live state no longer matters; the engine-agnostic
content keeps its git history and the flux wiring died in one commit).
v3 (the flux-operator + ResourceSets) proved the walls live; v4
re-derives the SAME fleet on ArgoCD 3.5 — not a port but a
re-expression: some v3 walls survive verbatim, several DIE by
construction (they existed only because of flux's hub-side dry-run
coupling), and the engine brings new ones of its own.

## The model (unchanged from v3)

ONE hub runs the engine (ArgoCD: api/server + repo-server +
application-controller + applicationset-controller). Spokes run
ZERO engine — no ArgoCD CRDs, no controllers: ArgoCD holds each
spoke's credential as a CLUSTER SECRET and applies Applications to
the destination directly. Git is the only truth; registration is
the DIRECTORY TREE: **a spoke exists iff `spokes/clusters/<name>/`
does.**

## Why the layers SURVIVE the twist (investigated live against the
ArgoCD deletion docs)

The v3 layers were FLUX PLUMBING: the identity KS fed the
kubeConfig injection, the base KS carried the hub-side HelmReleases,
the prune:false wall existed because the input-identity churn GC'd
prune:true inventories. In v4 none of that plumbing exists — but
the layers stay, as POLICY BOUNDARIES. Each layer is one
(prune, preserveResourcesOnDeletion, destination) triple, and the
Application — not the Kustomization — is the failure domain:

- **identity** (cluster secret; prune:true + cascade DELIBERATE):
  the destination gate; it must die with the spoke. Its v3
  freight (the hub ns, the RSIP bootstrap) is gone.
- **platform + base** (prune:false + preserveResourcesOnDeletion:
  true + selfHeal:false): the docs are explicit that
  automated.prune:false protects ONLY sync-time removal — the
  app-deletion path (appset template change, generator change,
  spoke rename) cascades through the resources-finalizer unless
  the APPSET sets preserveResourcesOnDeletion:true. THE WALL IS
  TWO KNOBS. They stay separate apps deliberately: one app =
  one failure domain — a bad istio chart render must not desync
  the CRD/RBAC app, and a version bump and an RBAC change must
  not share one sync history.
- **charts/plain** (prune:true + cascade deliberate): different
  DESTINATIONS (the charts wrapper targets the hub, plain targets
  the spoke) — they cannot merge even if we wanted to; the churn
  on an appset accident is the accepted one-cycle v3 law.

What died with the twist: the kubeConfig injection ordering, the
hub ns per spoke, the input-identity churn (v4's generators key on
the dir, not a provider UID), the cold-start apply, and the
CRD-before-CR dry-run wall (ArgoCD validates against the
DESTINATION's API and health-gates CRD establishment between
waves).

## The translation table (v3 → v4)

| v3 (flux-operator) | v4 (argocd 3.5) |
|---|---|
| FluxInstance + 4 controllers | the argo-cd helm install (bootstrap/, OUTSIDE git — same as the FI) |
| root Kustomization → ./hub | the ROOT APPLICATION (app-of-apps: the hub levels + the wiring ApplicationSets) |
| GitRepository + deploykey | ArgoCD's repo connection (the same SSH deploykey, a repo credential) |
| **the RSIP registration + the ONE manual apply (the cold-start deadlock)** | **GONE**: the git-directory ApplicationSet generator scans the repo — the dir IS the registration, no provider object, no bootstrap circle |
| three ResourceSets (identity/platform/addons) rendering per input | five ApplicationSets (identity/platform/base/charts/plain) over `spokes/clusters/*`, go-templated per level |
| the spoke's kubeconfig → kubeConfig'd KSs | the spoke's kubeconfig → the CLUSTER SECRET (the destination); Applications target `{{.path.basename}}` |
| hub-side HelmReleases + `spec.kubeConfig` (the injection vehicle) | **GONE**: ArgoCD renders helm → manifests → applies to the destination; NO HelmRelease objects exist anywhere |
| `<< if inputs.baseOverride >>` (the RS conditional path) | the spoke's `values.yaml` + go-template conditionals in the appset ({{ if .values.istioVersion }} …) |
| the istio 1.31 override (kustomize patches on HelmRelease objects) | the spoke's values.yaml keys (istioVersion) → the helm-source app's chart version; no kustomize needed |
| sops: kustomize-controller native decrypt + sops-age secret | sops: the repo-server PLUGIN (the age key mounted, bootstrap/argocd-values.yaml) — a moving part the twist costs |
| dependsOn + retry convergence | sync WAVES + health gates (ArgoCD waits for CRD health before the wave's next apps) |
| prune:false (platform) / prune:true (addons) | syncPolicy.automated: {prune: false|true} + selfHeal per app |
| make check: build / ns-check / class walls / rs-render | make check: build (the kustomize dirs that remain) / ns-check (VERBATIM) / sops-verify (verbatim) / **appset-render** (render the appsets' go-templates per spoke dir) |
| kiali/radar readers, the ztunnel relay, the gateway component | VERBATIM — the observability and the gateway content are engine-agnostic (plain kustomize objects); only their APPLICATION WRAPPERS change |

## The walls that DIE (they existed only because flux dry-runs on the
hub's API — ArgoCD validates against the DESTINATION's API)

- **"helm never rides a spoke-targeted build"** — v3's dry-run wall
  (the spoke has no flux CRDs → the pre-apply dry-run aborts). In v4
  there is no hub-side dry-run: the rendered manifests validate
  against the spoke itself.
- **the hub-side kind allowlist** (HelmRelease/HelmRepository/
  ConfigMap/Secret on hub-side builds) — those KINDS no longer exist
  in the repo at all (helm = source config inside Applications).
- **the kubeConfig injection patch** + the whole hub-side-helm
  vehicle.

## The walls that SURVIVE verbatim

- **No kustomize namespace transformers** — explicit
  `metadata.namespace` everywhere (`make ns-check`).
- **The sops round-trip rules** — the scratch must end `.enc.yaml`;
  never `sops -e > target` (truncation); never hand-edit `.enc.yaml`.
- **NEVER `git add -A`** — stage EXPLICIT paths (the v1 deploykey
  leak; .gitignore carries the discipline from birth in this repo).
- **The prune asymmetry, TWO KNOBS** — platform: prune:false (the
  sync-time wall) + the APPSET's preserveResourcesOnDeletion:true
  (the deletion-time wall — prune:false does NOT stop the
  app-deletion cascade); add-ons: prune:true with the cascade
  deliberate.
- **The components/base split** + per-FILE routing for plain content.
- **The registration = the dir** + the decommission = `rm -rf`.

## The NEW walls (argo-native)

- **AppProject guardrails** — destinations/namespaces/repositories
  allowlists per project (the fleet project: hub + registered spokes
  only; nothing may target an unregistered destination).
- **The selfHeal discipline** — platform apps: automated+prune:false+
  selfHeal:false (drift is VISIBLE, not auto-reverted — a hub-side
  event must not fight a live fix); add-ons: selfHeal:true (git is
  the truth for opt-ins).
- **The ApplicationSet blast radius** — deleting an appset = every
  spoke's slice of that concern (v3's "never delete an RS lightly",
  same shape); the generator-level wall: an appset's go-template may
  carry ONLY per-spoke values (the template is fleet law).
- **The repo-server is the trust boundary** — the sops key mounts
  there; the plugin config is load-bearing (a broken plugin = the
  fleet's secrets render as ciphertext).

## The costs, honestly

- **No helm release history on the spokes** — ArgoCD renders +
  kubectl-applies; the v3's real helm upgrades (istio-base.v3…)
  become render-apply. Rollback = ArgoCD's own history (git-revert
  + re-sync), not `helm rollback`. For istio this is acceptable
  (the charts are apply-clean); for helm-heavy apps it is a real
  semantic change.
- **SOPS via plugin** — flux decrypts natively; here the repo-server
  plugin (or helm `secrets://` valuesFiles) is a moving part.
- **A stateful-ish control plane** — redis + repo-server to protect
  (flux's controllers are stateless).
- **The UI** — the win the twist buys: the diff/history/resource
  tree the fleet never had.

## The levels (unchanged semantics, argo wrappers)

| level | app source | prune | destination |
|---|---|---|---|
| identity (spokes, appset) | the spoke's cluster secret (sops'd → decrypted at render); cascade DELIBERATE | **true** | hub |
| platform (spokes) | kustomize: spokes/platform; **prune:false + preserve:true** | **false** | the spoke |
| base (spokes) | helm: the istio/cert-manager/vm-operator charts (base/ values files); **prune:false + preserve:true** | **false** | the spoke |
| charts (spokes) | the spoke's opt-in helm | **true** | the spoke |
| plain (spokes) | the spoke's opt-in kustomize (incl. components/gateway-public) | **true** | the spoke |
| the hub's own apps | hand-written Applications (hub/apps/{platform,content}.yaml) + payloads in hub/content/* | prune:false (platform) / prune:true (content) | the hub (in-cluster) |

## The tree

```
flux2 (v4)
├── .sops.yaml / .keys/          the fleet key (unchanged)
├── Makefile                      build / ns-check / sops-verify /
│                                 appset-render — `make check` gates
├── bootstrap/
│   ├── argocd-values.yaml        the engine install (OUTSIDE git, like the FI):
│   │                             the repo-server sops plugin + the age-key mount
│   └── root-app.yaml             the ROOT APPLICATION (app-of-apps)
├── base/                         THE platform, reshaped: helm VALUES per chart
│   └── istio/{istio-base,istiod,istio-cni,ztunnel}.yaml
│                                 (no HelmRelease objects — the apps carry
│                                 the chart source; the values files are
│                                 fleet law)
├── components/                   engine-agnostic, PORTS VERBATIM from v3
│   └── gateway-public/           (the Gateway + provisioner ConfigMap + ...)
├── hub/                          the hub's levels (as the root app's children)
└── spokes/
    ├── appsets/                  ★ THE WIRING: identity / platform / base /
    │                             addons — git-directory generators over
    │                             spokes/clusters/*, go-templated per level
    └── clusters/
        └── <name>/               ★ A SPOKE (empty = a hub-only fleet):
            ├── cluster-secret.enc.yaml  the sops'd kubeconfig AS an ArgoCD
            │                          cluster secret (the destination)
            ├── values.yaml             the spoke's REGISTRATION VALUES
            │                          (name + the optional version pins that
            │                          were v3's baseOverride)
            ├── charts/                opt-in helm (app: this dir, helm source)
            └── plain/                 opt-in kustomize (the gateway component
                                       include, the issuer, the apps)
```

## The registration, v4 shape

A spoke = a dir with TWO files + optional dirs:

1. `cluster-secret.enc.yaml` — the kubeconfig, sops'd, shaped as the
   ArgoCD cluster secret (`argocd.argoproj.io/secret-type: cluster`).
   Applied by the identity appset → ArgoCD knows the destination.
2. `values.yaml` — the spoke's declared values: at minimum
   `name: <name>`; optionally the pins that were v3's baseOverride
   (`istioVersion: …` — a version pin is now a VALUE, not a
   kustomize patch on an object that no longer exists).
3. `charts/` and/or `plain/` — the opt-ins; the appsets' git
   generators skip absent dirs NATIVELY (v3 needed the conditional
   path door for base; v4's opt-ins never needed a door at all).

**Onboarding = mkdir + the two files + push. NO manual apply** — the
v3 cold-start deadlock (the RSIP circle) is gone by construction:
the ApplicationSet controller reads the REPO, not a provider object
someone must apply.

## The rebuild path (the old clusters are being nuked)

1. The NEW hub: install ArgoCD (bootstrap/) + the root app; the
   hub's own app levels (radar/kiali/the gateway on the hub) port
   from v3's deleted hub/ (in git history) as plain Applications
   when the new hub exists.
2. The NEW spokes: `mkdir spokes/clusters/<name>/` + the two anchors
   (a FRESH cluster secret — k8x0s's carried credential below is the
   PRE-NUKE one, kept as the working shape example) + the opt-ins.
3. The readers/relay/gateway content ports VERBATIM — only the
   wrappers change (the spoke's plain/ already rode the gateway
   component + the replica patch through the v3→v4 reshape
   untouched).
