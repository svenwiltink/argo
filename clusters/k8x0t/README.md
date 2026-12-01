# clusters/k8x0t — the first v2 cluster

Instantiated 2026-11-30; cut over from the experiment repo the same
day (RUNBOOK §8). **Copy this directory to add a cluster.**

## Shape

**Three Kustomizations** (all in `flux-system`):

- `flux-system` — the operator-generated root (FluxInstance
  `spec.sync`, path `clusters/k8x0t`). A pure router: its build is
  exactly `base.yaml` + `apps.yaml` — the two layer CRs.
- `base` — `base.yaml`, **prune: false**, decryption `sops-age`.
  Its build (`base/`) applies the mandatory base set +
  `components/gateway/public` + `components/acme-solver` (the LE
  solver hop), patched by `lb-range.yaml`
  (89.41.168.0/26, verified live). The platform survives any
  root-KS event.
- `apps` — `apps.yaml`, prune: true, decryption `sops-age`. Its
  build (`apps/`) applies `components/{victoriametrics,
  kiali-operator, flux-web}` + the kiali and flux-web app objects
  and their SOPS secrets.

## Apps and auth

- kiali + flux-web run CONFIDENTIAL OIDC clients against the
  existing `keycloak.banaan.svenwiltink.nl` (realm `k8xq5`) — an
  external IdP; this repo ships no keycloak. Clients:
  `cluster-k8x0t-kiali` / `cluster-k8x0t-flux-web` (the
  `groups` client scope is a DEFAULT on both); secrets live in
  `apps/*/{oidc-secret,web-config}.enc.yaml` under the fleet key.
- The authservice gate is PARKED — list `components/authservice` +
  add `apps/authservice` when the first gated app lands.

## History (2026-11-30, RUNBOOK §8)

Cutover from the experiment repo; VictoriaMetrics ported (now
`components/victoriametrics`); the decryption design's four-shape
journey (kubectl-patch → root-sync → the apps-KS self-prune
incident → the FluxInstance patch + git-declared layer CRs); the
base-KS split with zero churn.
