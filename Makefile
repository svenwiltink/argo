# fluxcd-v2 discipline gates. `make check` runs before EVERY commit
# (the pre-commit sweep renders EVERY kustomization — the
# experiment's CNP fix sat uncommitted through three ships because
# explicit-path commits skipped the file; nothing ships unrendered).
#
# NEVER `git add -A` in this repo — credential files live at the root,
# gitignored; stage EXPLICIT paths (see .gitignore for the story).

SHELL := /bin/bash

# The pinned gateway-api CRD bundle (vendored).
GATEWAY_API_VERSION ?= v1.5.1
CRDS_FILE := base/gateway-api-crds/crds.yaml
CRDS_URL := https://github.com/kubernetes-sigs/gateway-api/releases/download/$(GATEWAY_API_VERSION)/standard-install.yaml

# The ONE fleet key.
KEY := .keys/flux.agekey

# Every kustomization dir in the tree. Cluster roots render the whole
# assembly; component/base/cluster-subdirs render standalone — nothing
# skips the sweep.
KS_DIRS := $(shell find base components clusters -name kustomization.yaml -exec dirname {} \; 2>/dev/null | sort -u)
ENC_FILES := $(shell find base components clusters -name '*.enc.yaml' -not -name '.*' 2>/dev/null)

# Kinds that legitimately render WITHOUT a namespace (cluster-scoped
# objects + Namespace itself). Everything else must carry an explicit
# metadata.namespace — the no-transformers rule.
# CustomResourceDefinition: the vendored gateway-api bundle, which also
# ships its upstream "safe-upgrades" ValidatingAdmissionPolicies.
CLUSTER_SCOPED := Namespace|ClusterIssuer|ClusterRole|ClusterRoleBinding|ClusterNetworkPolicy|CustomResourceDefinition|ValidatingAdmissionPolicy|ValidatingAdmissionPolicyBinding

.PHONY: check build ns-check sops-verify crds-refresh

check: build ns-check sops-verify spoke-class-check rs-render-check  ## the pre-commit gate

build: ## render EVERY kustomization dir; non-zero on any failure
	@fail=0; for d in $(KS_DIRS); do \
	  echo "== build $$d"; \
	  kustomize build --load-restrictor LoadRestrictionsNone "$$d" >/dev/null \
	    || { echo "BUILD FAILED: $$d"; fail=1; }; \
	done; exit $$fail

ns-check: ## every namespaced object renders an EXPLICIT namespace; zero transformers
	@fail=0; \
	if grep -rn --include=kustomization.yaml '^namespace:' base components clusters; then \
	  echo "NS-CHECK FAILED: kustomization-level namespace transformer present (the kiali/CNP rule: explicit namespaces only)"; \
	  fail=1; \
	fi; \
	for d in $(KS_DIRS); do \
	  out=$$(kustomize build --load-restrictor LoadRestrictionsNone "$$d" 2>/dev/null \
	    | yq eval-all 'select(.kind != null) | select((.kind | test("^($(CLUSTER_SCOPED))$$")) | not) | select(.metadata.namespace == null) | {"kind": .kind, "name": .metadata.name}' 2>/dev/null); \
	  if [ -n "$$out" ]; then echo "NS-CHECK FAILED: $$d — namespace-less, non-cluster-scoped objects:"; echo "$$out"; fail=1; fi; \
	done; exit $$fail

sops-verify: ## every .enc.yaml decrypts with the ONE fleet key
	@test -f $(KEY) || { echo "SOPS-VERIFY FAILED: $(KEY) missing"; exit 1; }
	@fail=0; for f in $(ENC_FILES); do \
	  SOPS_AGE_KEY_FILE=$(KEY) sops -d "$$f" >/dev/null 2>&1 \
	    || { echo "DECRYPT FAILED: $$f"; fail=1; }; \
	done; exit $$fail

crds-refresh: ## re-vendor the gateway-api CRDs at GATEWAY_API_VERSION
	@mkdir -p $$(dirname $(CRDS_FILE))
	@curl -fsSL "$(CRDS_URL)" -o "$(CRDS_FILE).tmp"
	@grep -q 'listenersets.gateway.networking.k8s.io' "$(CRDS_FILE).tmp" \
	  || { echo "CRDS-REFRESH FAILED: bundle has no ListenerSet CRD — wrong channel/version?"; rm -f "$(CRDS_FILE).tmp"; exit 1; }
	@{ echo "# Vendored gateway-api CRDs (standard channel, pinned $(GATEWAY_API_VERSION))."; \
	   echo "# Refresh: make crds-refresh GATEWAY_API_VERSION=<tag>"; \
	   echo "# Plain YAML on purpose: no external Git source, no CRD level —"; \
	   echo "# the single cluster Kustomization applies them; flux retries unknown-kind"; \
	   echo "# CRs until they register. Do not hand-edit."; \
	   cat "$(CRDS_FILE).tmp"; } > $(CRDS_FILE)
	@rm -f "$(CRDS_FILE).tmp"
	@echo "vendored gateway-api $(GATEWAY_API_VERSION) -> $(CRDS_FILE)"

# THE STRUCTURAL WALLS, as code: a spoke-targeted (kubeConfig'd)
# profile build can never contain helm kinds (the spoke has no flux
# CRDs — the dry-run aborts); the hub-side profile builds (base =
# the platform, charts = the add-ons) can never contain Namespace
# kinds (they would co-manage the hub's own platform namespaces)
# and are otherwise KIND-ALLOWLISTED (helm + valuesFrom config
# only — anything else lands on the HUB where the spoke can't use
# it). Checked on the shared profile — the one place the spoke
# platform is defined.
SPOKE_PROFILE := clusters/k8x0t/spokes/_profile

.PHONY: spoke-class-check
spoke-class-check: ## the walls: no helm kinds in spoke-targeted builds; the hub-side ones are kind-allowlisted
	@fail=0; \
	  out=$$(kustomize build --load-restrictor LoadRestrictionsNone $(SPOKE_PROFILE)/crds 2>/dev/null \
	    | yq eval-all 'select(.kind == "HelmRelease" or .kind == "HelmRepository") | .kind + "/" + .metadata.name' 2>/dev/null); \
	  if [ -n "$$out" ]; then echo "SPOKE-CLASS FAILED: helm kinds in the crds profile (the dry-run wall):"; echo "$$out"; fail=1; fi; \
	  out=$$(kustomize build --load-restrictor LoadRestrictionsNone $(SPOKE_PROFILE)/plain 2>/dev/null \
	    | yq eval-all 'select(.kind == "HelmRelease" or .kind == "HelmRepository" or .kind == "Namespace") | .kind + "/" + .metadata.name' 2>/dev/null); \
	  if [ -n "$$out" ]; then echo "SPOKE-CLASS FAILED: helm/namespace kinds in the plain profile (the dry-run wall):"; echo "$$out"; fail=1; fi; \
	  for lvl in base charts; do \
	    out=$$(kustomize build --load-restrictor LoadRestrictionsNone $(SPOKE_PROFILE)/$$lvl 2>/dev/null \
	      | yq eval-all 'select(.kind == "Namespace") | .metadata.name' 2>/dev/null); \
	    if [ -n "$$out" ]; then echo "SPOKE-CLASS FAILED: Namespace kinds in the $$lvl profile (the same-object wall):"; echo "$$out"; fail=1; fi; \
	    out=$$(kustomize build --load-restrictor LoadRestrictionsNone $(SPOKE_PROFILE)/$$lvl 2>/dev/null \
	      | yq eval-all '.kind' 2>/dev/null | grep -vxF -e '---' -e 'null' | sort -u \
	      | grep -vxF -e HelmRelease -e HelmRepository -e ConfigMap -e Secret); \
	    if [ -n "$$out" ]; then echo "SPOKE-CLASS FAILED: kinds outside the $$lvl allowlist (helm + valuesFrom config only — anything else lands on the HUB where the spoke can't use it):"; echo "$$out"; fail=1; fi; \
	  done; \
	  exit $$fail
# THE RESOURCESET RENDER CHECK: substitute the << inputs.* >> template
# per input and run the SAME walls on the rendered wiring (every
# object namespaced to its input, no unresolved markers, objects > 0).
# NON-VACUOUS: the object count is asserted (== the template's
# resource count) and the count comes from a proven-per-doc yq
# expression — a merged-doc stream reads as 1 and FAILS the equality.
.PHONY: rs-render-check
rs-render-check: ## the ResourceSet template: render per input + explicit-ns walls
	@fail=0; \
	tmpl=$$(yq '.spec.resources | length' clusters/k8x0t/spokes/resourceset.yaml); \
	for name in $$(yq '.spec.inputs[].name' clusters/k8x0t/spokes/resourceset.yaml); do \
	  out=$$(sed "s/<< inputs.name >>/$$name/g" clusters/k8x0t/spokes/resourceset.yaml \
	    | yq eval-all '.spec.resources[] | select(.kind != null) | .kind + " ns=" + (.metadata.namespace // "MISSING")'); \
	  count=$$(printf '%s\n' "$$out" | grep -c . || true); \
	  unresolved=$$(printf '%s\n' "$$out" | grep -c '<<' || true); \
	  badns=$$(printf '%s\n' "$$out" | grep -vc "ns=$$name" || true); \
	  if [ "$$count" != "$$tmpl" ] || [ "$$unresolved" != "0" ] || [ "$$badns" != "0" ]; then \
	    echo "RS-RENDER FAILED for input $$name: objects=$$count (template=$$tmpl) unresolved=$$unresolved bad-ns=$$badns"; \
	    printf '%s\n' "$$out" | head -6; fail=1; \
	  else \
	    echo "rs-render $$name: $$count objects, all ns=$$name, no unresolved markers"; \
	  fi; \
	done; \
	exit $$fail
