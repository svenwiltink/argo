# =========================================================================
# THE GATE — `make check` before EVERY push.
#
# The walls that survive the ArgoCD twist, one target each:
#
#   build          every kustomize tree that ArgoCD would render,
#                  renders locally too (ksops dirs excepted — the
#                  local kustomize lacks the exec plugin; sops-verify
#                  covers their secrets instead)
#   ns-check       no kustomize-level namespace transformers —
#                  explicit metadata.namespace everywhere
#   sops-verify   every *.enc.yaml decrypts with the fleet key
#                  (a ciphertext-applied-as-a-secret is the v4 trap)
#   appset-render  the appsets and the tree agree — the drift wall,
#                  fully documented in scripts/appset-render.py
#
# The flux-era class walls are GONE by construction (DESIGN.md:
# "the walls that die").
# =========================================================================

KUSTOMIZE ?= kustomize
SOPS      ?= sops
AGE_KEY    = .keys/flux.agekey

SPOKE_DIRS := $(shell ls spokes/clusters 2>/dev/null)

.PHONY: check build ns-check sops-verify appset-render

check: build ns-check sops-verify appset-render
	@echo "gate green"

# --- build --------------------------------------------------------------
# The fixed trees first (fast, order-independent), then the loops:
# every app-content dir with a kustomization builds — unless it is
# a ksops dir, which only ArgoCD's repo-server can render.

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
	@for d in $(SPOKE_DIRS); do \
	  p=spokes/clusters/$$d/plain; \
	  [ -f "$$p/kustomization.yaml" ] || continue; \
	  grep -q 'ksops' "$$p/kustomization.yaml" && continue; \
	  $(KUSTOMIZE) build --load-restrictor LoadRestrictionsNone "$$p" > /dev/null \
	    || { echo "build: FAIL $$p" >&2; exit 1; }; \
	done
	@echo "  (ksops dirs build only in ArgoCD's repo-server; sops-verify covers them)"

# --- ns-check -----------------------------------------------------------
# A top-level `namespace:` in any kustomization.yaml is the
# transformer — the thing that broke the kiali policy twice (v3's
# ledger). Objects carry their own metadata.namespace.

ns-check:
	@if grep -rn '^namespace:' --include='kustomization.yaml' . ; then \
	  echo "ns-check: FAIL a kustomization carries a namespace transformer" >&2; exit 1; \
	fi
	@echo "ns-check: no transformers"

# --- sops-verify ---------------------------------------------------------
# Every encrypted file in the tree must decrypt with the fleet key.
# The find deliberately skips .keys/ (local scratch), .git/ and
# .decrypted~* leftovers (a decrypted copy in the tree is a LEAK,
# not a gate input — delete it, never verify it).

sops-verify:
	@for f in $$(find . -name '*.enc.yaml' -not -path './.git/*' -not -path './.keys/*' -not -name '.decrypted~*'); do \
	  SOPS_AGE_KEY_FILE=$(AGE_KEY) $(SOPS) -d "$$f" > /dev/null \
	    || { echo "sops-verify: FAIL $$f does not decrypt" >&2; exit 1; }; \
	done
	@echo "sops-verify: every enc file decrypts"

# --- appset-render --------------------------------------------------------
# The full drift wall: six checks, one script, documented at the
# top of scripts/appset-render.py.

appset-render:
	python3 scripts/appset-render.py
