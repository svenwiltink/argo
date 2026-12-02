# THE GATE — `make check` before EVERY push (v3 law, kept).
# The walls that survive the twist: the build (the kustomize
# content renders), the ns wall (no namespace transformers), the
# sops round-trip (every enc file decrypts with the fleet key),
# and the appset-render (the appsets and the tree agree — the
# rs-render analog). The class walls are GONE by construction
# (DESIGN.md: the walls that die).

KUSTOMIZE ?= kustomize
SOPS      ?= sops
AGE_KEY    = .keys/flux.agekey

SPOKE_DIRS := $(shell ls spokes/clusters 2>/dev/null)

.PHONY: check build ns-check sops-verify appset-render

check: build ns-check sops-verify appset-render
	@echo "gate green"

build:
	$(KUSTOMIZE) build --load-restrictor LoadRestrictionsNone hub > /dev/null
	$(KUSTOMIZE) build --load-restrictor LoadRestrictionsNone spokes/platform > /dev/null
	$(KUSTOMIZE) build --load-restrictor LoadRestrictionsNone components/gateway-public > /dev/null
	@for d in hub/content/*/ base/certs/*/; do \
	  [ -f "$$d/kustomization.yaml" ] || continue; \
	  grep -q 'ksops' "$$d/kustomization.yaml" && continue; \
	  $(KUSTOMIZE) build --load-restrictor LoadRestrictionsNone "$$d" > /dev/null \
	    || { echo "build: FAIL $$d" >&2; exit 1; }; \
	done
	@echo "  (ksops dirs build only in ArgoCD's repo-server; sops-verify covers them)"
	@for d in $(SPOKE_DIRS); do \
	  p=spokes/clusters/$$d/plain; \
	  [ -f "$$p/kustomization.yaml" ] || continue; \
	  grep -q 'ksops' "$$p/kustomization.yaml" && continue; \
	  $(KUSTOMIZE) build --load-restrictor LoadRestrictionsNone "$$p" > /dev/null \
	    || { echo "build: FAIL $$p" >&2; exit 1; }; \
	done

# THE NS WALL — no kustomize-level namespace transformers; explicit
# metadata.namespace everywhere (v3 law, verbatim).
ns-check:
	@if grep -rn '^namespace:' --include='kustomization.yaml' . ; then \
	  echo "ns-check: FAIL a kustomization carries a namespace transformer" >&2; exit 1; \
	fi
	@echo "ns-check: no transformers"

sops-verify:
	@for f in $$(find . -name '*.enc.yaml' -not -path './.git/*' -not -path './.keys/*' -not -name '.decrypted~*'); do \
	  SOPS_AGE_KEY_FILE=$(AGE_KEY) $(SOPS) -d "$$f" > /dev/null \
	    || { echo "sops-verify: FAIL $$f does not decrypt" >&2; exit 1; }; \
	done
	@echo "sops-verify: every enc file decrypts"

appset-render:
	python3 scripts/appset-render.py
