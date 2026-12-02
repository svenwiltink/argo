# =========================================================================
# THE GATE — `make check` before EVERY push.
#
# The walls that survive the ArgoCD twist, one target each:
#
#   build          EVERY kustomization in the tree renders locally
#                  (found by find, not hardcoded; ksops dirs excepted
#                  — the local kustomize lacks the exec plugin, so
#                  sops-verify covers their secrets instead)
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
# EVERY kustomization in the tree builds — found, not listed: new
# dirs join the gate automatically. The single exception: a
# kustomization that uses ksops can only render in ArgoCD's
# repo-server (the local kustomize lacks the exec plugin) — those
# are skipped (and said so), sops-verify covering their secrets.
# Progress prints one line per tree (sorted): a user watching the
# gate sees something cooking, and the full inventory is the
# output.

build:
	@for k in $$(find . -name kustomization.yaml -not -path './.git/*' | sort); do \
	  d=$$(dirname "$$k"); \
	  if grep -q 'ksops' "$$k"; then \
	    echo "build:   $$d — skipped (ksops: repo-server only)"; \
	    continue; \
	  fi; \
	  $(KUSTOMIZE) build --load-restrictor LoadRestrictionsNone "$$d" > /dev/null \
	    || { echo "build: FAIL $$d" >&2; exit 1; }; \
	  echo "build:   $$d"; \
	done
	@echo "build: every kustomization renders (ksops dirs excepted)"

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
	@python3 scripts/appset-render.py
