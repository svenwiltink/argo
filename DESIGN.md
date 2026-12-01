# fluxcd-v3 — the hub-spoke fleet, designed from live evidence

v2 (the experiment this continues) proved every wall empirically on
k8x0t/k8x0s. v3 is the shape that accepts all of them by construction.

## The model

ONE hub runs all of flux. Spokes run nothing — no operator, no
controllers, no flux CRs, no secrets, no git credentials. A spoke's
entire credential surface is one kubeconfig, sops-encrypted in git,
landing in a hub namespace named after the spoke.

Two mechanisms, matched to where objects live:

| Objects | Mechanism | Why |
|---|---|---|
| plain + CR (namespaces, vendored CRDs, Gateway, issuers, CRs) | **KS-level `spec.kubeConfig`** — the whole build applies to the spoke | the spoke's own operators reconcile them there |
| helm (HelmRepository + HelmRelease) | **objects live hub-side, each HR carries `spec.kubeConfig`** — the HUB's helm-controller installs into the spoke | nothing on a spoke can reconcile a HelmRelease; the object must live where its controller lives |

## The walls (all live-proven on v2 — do not re-litigate)

1. **The dry-run wall**: a kubeConfig'd KS dry-runs its ENTIRE
   artifact against the SPOKE's API; unknown kinds abort the whole
   reconcile (no partial apply). A spoke has no flux CRDs → helm
   objects can never ride a spoke-targeted build. In-artifact
   vendored CRDs are dry-run-safe (the gateway-api bundle).
2. **The same-object wall**: the hub runs the same platform
   components it manages. A spoke's istiod HR and the hub's own are
   the same object unless separated → the spoke's helm objects MUST
   live in the spoke's own hub namespace; placement needs a rewrite
   (the KS's `targetNamespace` — the controller-injected namespace
   transformer; the per-object patch alternative is banned as the
   "dirty replace").
3. **The instance wall**: the FluxInstance is local-only (operator
   watches its RUNTIME_NAMESPACE; controllers watch all namespaces
   with no isolation). One operator, one instance, per cluster.
   A second operator on a hub deletes the cluster-scoped flux CRDs
   on teardown (GC wipes the primary's CRs) — NEVER again.
4. **The discovery wall**: kustomize-controller has no
   discovery/validation knob (v1.10 flag surface, verified); the
   dry-run follows the apply target by design. "Talk to the hub for
   discovery, the spoke for apply" does not exist at the build
   level — only per-object (HelmRelease.spec.kubeConfig).

## The tree

```
fluxcd-v3/
├── .sops.yaml / .keys/        ONE fleet key, ONE creation rule
├── Makefile                   the gate: build / ns-check / sops-verify
│                              + the NEW spoke-class checks (below)
├── RUNBOOK.md                 bootstrap, spoke onboarding, rotation
├── base/                      the MANDATORY platform parts — FLAT
│   ├── mesh/istio/            namespace.yaml + repository.yaml + release.yaml
│   ├── cert-manager/          (the namespaces live NEXT TO the charts;
│   │                          a cluster's own build includes the dir whole)
│   └── gateway-api-crds/      vendored, plain YAML
├── components/                OPT-IN units (gateway profiles, issuers,
│                              vm-stack, ...) — flat, cluster-agnostic
└── clusters/
    └── k8x0t/                  the hub (its dir = its cluster name)
        ├── base.yaml / apps.yaml / spokes.yaml     layer CRs (the root build)
        ├── base/ / apps/                          the hub's own builds
        └── spokes/
            ├── _profile/     ★ THE SPOKE PLATFORM, DEFINED ONCE —
            │   │                the same four levels as the hub:
            │   ├── crds/       the components' namespace files + the
            │   │                vendored gateway-api CRDs (prune: false)
            │   ├── base/       the PLATFORM repository/release files
            │   │                + the kubeConfig injection (prune: false)
            │   ├── charts/     the ADD-ON repository/release files +
            │   │                its kubeConfig injection (pruned)
            │   └── plain/      the add-on plain objects:
            │                    selfsigned-ca, vm-stack (pruned;
            │                    no ingress on spokes)
            └── <spoke>/        per-spoke wiring ONLY (7 small files):
                ├── namespace.yaml            the hub ns named after the spoke
                ├── kubeconfig.enc.yaml        sops'd; Secret name: spoke-kubeconfig
                ├── kustomization.yaml          the wiring assembly
                └── crds-ks / base-ks / charts-ks / plain-ks.yaml
                                               bare-named KS CRs, paths →
                                               ../_profile/*, ns <spoke>;
                                               the base/charts KSs carry
                                               targetNamespace: <spoke>
```

★ The profile is the v3 move: the file-pick lists live ONCE, not per
spoke. A standard spoke's KS CRs point straight at the shared
profile builds — zero per-spoke content. The platform changes in
one place and flows to every spoke. A spoke that needs different
content gets thin per-spoke build dirs that include the profile and
override (kustomize composition) — the escape hatch, documented.

Per-spoke values live on the KS CRs (namespace, targetNamespace,
kubeConfig.secretRef) — the profile itself needs NO per-spoke
templating. The injection uses a FIXED secret name
(`spoke-kubeconfig`); the per-spoke namespace disambiguates.

## The levels (per spoke, in its hub namespace)

| Level | Prune | Applies | Build | Contents |
|---|---|---|---|---|
| `crds` | false | spoke (kubeConfig'd) | `_profile/crds` | platform namespaces + vendored CRDs |
| `base` | false | HUB (`targetNamespace: <spoke>`) | `_profile/base` | the PLATFORM helm objects; each HR kubeConfig-injected |
| `charts` | true | HUB (`targetNamespace: <spoke>`) | `_profile/charts` | the ADD-ON helm objects; each HR kubeConfig-injected |
| `plain` | true | spoke (kubeConfig'd) | `_profile/plain` | the add-on plain objects + CRs; retry-converges after base/charts register |

The platform pair is `prune: false`: no hub-side event can ever
delete the platform on a spoke (proven through four v2
restructures — zero spoke churn every time). The add-on pair is
`prune: true`: git is the source of truth for what a spoke opted
in. Either way a deleted KS leaves its objects in place (flux
prunes on reconcile, not on KS deletion); decommission is a
documented manual procedure.

## The rules v3 encodes

- Every v2 rule survives: no namespace transformers in git
  (explicit ns on every object; `targetNamespace` is the ONE
  flux-injected use, scoped to a spoke's hub ns); the cold-boot rule
  (installs before CRs, retry convergence, no dependency chains);
  sops round-trips via `.keys/` scratch; explicit-path commits;
  `make check` before every commit.
- **The spoke-class gate (new)**: `make check` renders the profile
  builds and FAILS if — `_profile/crds` contains any
  HelmRelease/HelmRepository kind (the dry-run wall), or
  `_profile/base` contains any Namespace kind (the same-object
  wall). The two structural walls become code, not convention.
- The DENY's LB range ships as the component default (the edge's
  SNAT pool — an infra property); no cluster patches it.
- The components carry explicit `storageNamespace`/`targetNamespace`
  (== their ns: no-ops locally, load-bearing for spokes).

## Onboarding a spoke (the whole procedure)

1. Create the cluster; mint the kubeconfig (the KaaS customer-admin
   token — check the JWT `exp`).
2. `mkdir clusters/hub/spokes/<name>`; copy the 5 wiring files;
   sed the spoke name; sops the kubeconfig over
   `kubeconfig.enc.yaml` (the `.keys/` round-trip).
3. List the dir in `spokes/kustomization.yaml`; `make check`;
   commit; push.
4. Converges: ns → secret (decrypted in-flight by the spokes layer)
   → three KSs → platform on the spoke (~minutes, retry-driven).

Rotation = re-sops the kubeconfig, push. The fixed secret name and
`prune: false` keep the blast radius at one file.

## What v2 taught (the evidence ledger → RUNBOOK §9)

| Verdict | Consequence in v3 |
|---|---|
| FluxInstance is local-only; a foreign-ns instance is accepted by the API and silently ignored | one operator + one instance per cluster; spokes are never instances |
| A second operator's finalizer deletes the cluster-scoped flux CRDs; its watch-all controllers poison source artifact URLs | never a second operator on a hub; the recovery shape (FI reconcile → git re-applies → SSA adopts) is the incident path |
| Spoke actuators (vendored source+helm controllers) work but cost 2 flux pods per spoke | the symmetric design exists but is not the default; recorded as the alternative |
| Class shapes tried: class subdirs → fleet ns dir → flat + per-spoke file picks | v3: flat components + the shared profile (the file picks paid ONCE) |
| kubeConfig'd KS reads its decryption secret HUB-side | spokes never carry sops-age or git-auth |

## Open calls (yours)

1. **The spoke-content shape** — RESOLVED: the shared profile (the
   alternatives are recorded in RUNBOOK §9 / the skill).
2. **Seed v3** — RESOLVED: seeded from v2's live content (the
   components + hub layers as they stood at v2 ca44340).
3. The hub's cluster identity (keep k8x0t as the hub, or a fresh
   cluster when convenient — the design is cluster-agnostic).
