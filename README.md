# flux2 / v4 — the fleet, ArgoCD-native

A hub-spoke GitOps fleet: ONE hub runs ArgoCD; spokes run ZERO
engine — ArgoCD holds each spoke's credential as a cluster secret
and applies directly. Git is the only truth; **registration is the
directory tree**: `spokes/clusters/<name>/` exists ⇔ the spoke is
in the fleet. v3 (flux-operator) and its clusters are git history.

Design rationale + the v3→v4 translation table: **DESIGN.md**.
From-zero bootstrap: **setup.md**. Races, traps, standing checks,
the incident ledger: **RUNBOOK.md**.

## The shape

```
bootstrap/    the engine install (argocd-values + the root app) —
              OUTSIDE git, like v3's FluxInstance
hub/          the root Application's payload (the app-of-apps)
spokes/appsets/   THE WIRING: identity / platform / base (×3) /
              charts / plain — git generators over spokes/clusters/*
spokes/platform/  the shared spoke-side platform
spokes/clusters/<name>/  a spoke: values.yaml +
              cluster-secret.enc.yaml + kustomization.yaml +
              ksops-generator.yaml + project.yaml + charts/ +
              plain/ (the opt-ins) + override-*.yaml (optional
              per-appset helm overrides)
base/         the platform's helm values
components/   gateway-public + ztunnel-relay
```

## The procedures

**Deploy the hub**: setup.md (engine install, secrets, root app —
verified end-to-end on the 12-02 clean reset).

**Add a spoke**: `mkdir spokes/clusters/<name>/` + the five files
(`values.yaml` with `name:`, the sops'd `cluster-secret.enc.yaml`
(config = the JSON REST CONFIG), the ksops `kustomization.yaml` +
generator pair, the AppProject `project.yaml` — the per-spoke
admission wall) + the optional `charts/`/`plain/` dirs + the
optional per-appset helm overrides (`override-<appset>.yaml` —
present = merged over the root's base values) →
`make check` → push. **No manual apply** — the ApplicationSet
controller reads the repo. Expect the cold-start races: RUNBOOK §3.

## The app patterns

**A workload = ONE app.** A multi-source Application owns the helm
chart AND its exposure: source 1 renders the chart, source 2
renders the exposure kustomize beside it (`charts/podinfo.yaml` +
`charts/podinfo/` — the labeled namespace, ListenerSet, cert,
route, policies) — ArgoCD merges both renders into one sync, so a
workload and its reachability live and die together. The wrapper's
build (`charts/kustomization.yaml`) lists only the app manifests;
a content dir is never a resource. The SHARED edge (gateway +
issuer) is the `plain/` opt-in.

**A helm override = a file.** `override-<appset>.yaml` in the
spoke dir (`override-istio` / `-certmanager` / `-vmoperator`)
merges ON TOP of the root's base values: present = applied,
absent = silently skipped (ignoreMissingValueFiles). The base
stays fleet law; the spoke file carries only the deltas.

**Decommission** = `git rm -r` the dir (the identity app dies → the
cluster secret dies → the spoke's apps lose their destination).

## The gate

`make check` — build / ns-check / sops-verify / appset-render —
before EVERY push. Never `git add -A`; stage explicit paths (the
v1 deploykey leak).
