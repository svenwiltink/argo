# flux2 / v4 — the fleet, ArgoCD-native

The fourth iteration of the hub-spoke GitOps experiment, IN THIS
REPO (reused — the old two clusters are being nuked; the flux
wiring is gone, the engine-agnostic content keeps its history).
ONE hub runs ArgoCD (the engine); spokes run ZERO engine — ArgoCD holds
each spoke's credential as a cluster secret and applies directly.
Git is the only truth; **registration is the directory tree**:
`spokes/clusters/<name>/` exists ⇔ the spoke is in the fleet.

The design, the translation table (v3 → v4), the walls that die by
construction, the new walls, and the migration path: **DESIGN.md**.

## The shape

```
bootstrap/    the engine install (argocd-values + the root app) —
              OUTSIDE git, like v3's FluxInstance
hub/          the root Application's payload (the app-of-apps)
spokes/appsets/   THE WIRING: identity / platform / base / charts /
              plain — git generators over spokes/clusters/*
spokes/platform/  the shared spoke-side platform (VERBATIM from v3)
spokes/clusters/<name>/  a spoke: values.yaml (the registration +
              the optional version pins) + cluster-secret.enc.yaml
              (the credential) + charts/ + plain/ (the opt-ins)
base/         the platform's helm VALUES (pure values — the spoke
              namespaces ride spokes/platform/namespaces/)
components/   gateway-public + ztunnel-relay (VERBATIM from v3)
```

## The two procedures

**Deploy the hub**: install ArgoCD per `bootstrap/argocd-values.yaml`
(the sops-age secret + the repo-creds secret + `helm install`), then
`kubectl apply -f bootstrap/root-app.yaml` — the root app applies
`hub/` (the appsets), and the appsets take it from there.

**Add a spoke**: `mkdir spokes/clusters/<name>/` + the identity
build (`values.yaml` with `name:`, the sops'd
`cluster-secret.enc.yaml` — the config is the JSON REST CONFIG —
the ksops `kustomization.yaml` + generator pair, and the spoke's
AppProject `project.yaml` — the per-spoke admission wall, applied
hub-side by the identity app) + the optional `charts/`/`plain/`
dirs → `make check` → push.
**No manual apply step** — the v3 cold-start deadlock (the RSIP
circle) is gone by construction: the ApplicationSet controller
reads the repo, not a provider object someone must apply. Expect
the cold-start race + the traps: RUNBOOK §3 (the k8x0s record).

**Decommission** = `git rm -r` the dir (the identity app dies → the
cluster secret dies → the spoke's apps lose their destination).

## The gate

`make check` — build / ns-check / sops-verify / appset-render —
before EVERY push. Never `git add -A`; stage explicit paths (the
v1 deploykey leak — `.gitignore` carries the discipline here from
birth).

The v3 record (flux wiring, RSs, the two old clusters) lives in
git history; the RUNBOOK is v4-shape: the procedures' detail, the
standing checks, the incident ledger.
