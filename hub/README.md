# clusters/k8x0t — the hub

The fleet's hub: ALL flux runs here (one FluxInstance); the spokes
are managed remotely through per-spoke kubeconfigs (RUNBOOK §10).

## Shape

**Six Kustomizations** (all in `flux-system`) — the four levels
every cluster shares, plus the root and the spokes wiring:

- `flux-system` — the operator-generated root (FluxInstance
  `spec.sync`, path `clusters/k8x0t`). A pure router: its build is
  the five layer CRs (`crds.yaml`, `base.yaml`, `charts.yaml`,
  `plain.yaml`, `spokes.yaml`).
- `crds` — **prune: false**. The platform prerequisites: every
  namespace (the components' namespace.yaml picks) + the vendored
  gateway-api CRDs.
- `base` — **prune: false**. The platform helm: istio +
  cert-manager (the repository/release picks; the namespace files
  ride crds, the CRs ride plain — the cold-boot rule).
- `charts` — **prune: true**. The add-on helm: `vm-operator` +
  `kiali-operator` (installs only; their CRs ride plain).
- `plain` — **prune: true**, decryption `sops-age`. The add-on
  plain objects: `gateway/public` + `issuer-letsencrypt` +
  `acme-solver` (k8x0t issues via Let's Encrypt) + `vm-stack` +
  `flux-web` (np/rbac) + the kiali and flux-web app objects and
  their SOPS'd secrets.
- `spokes` — **prune: false**, decryption `sops-age`. The hub-spoke
  wiring: per-spoke hub namespace + sops'd kubeconfig + the spoke's
  four layer KSs (`spokes/<name>/`).

## Apps and auth

- kiali + flux-web run CONFIDENTIAL OIDC clients against the
  existing `keycloak.banaan.svenwiltink.nl` (realm `k8xq5`) — an
  external IdP; this repo ships no keycloak. Clients:
  `cluster-k8x0t-kiali` / `cluster-k8x0t-flux-web` (the `groups`
  client scope is a DEFAULT on both); secrets live in
  `plain/*/{oidc-secret,web-config}.enc.yaml` under the fleet key.
- The authservice gate is PARKED — list `components/authservice` +
  add `plain/authservice` when the first gated app lands.

## History

Instantiated 2026-11-30 (the v2 cutover, RUNBOOK §8); re-leveled to
the four-level v3 model (crds / base / charts / plain) 2026-12-01.
