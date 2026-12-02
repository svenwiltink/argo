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
# ABSOLUTE: kustomize's exec plugins run from a temp cwd — a
# relative key path would leave ksops' sops invocation keyless
# ("0 successful groups", live-proven).
AGE_KEY    = $(CURDIR)/.keys/flux.agekey

SPOKE_DIRS := $(shell ls spokes/clusters 2>/dev/null)

.PHONY: check build ns-check sops-verify appset-render

check: build ns-check sops-verify appset-render
	@echo "gate green"

# --- ksops-install -------------------------------------------------------
# ksops, LOCALLY (v4.5.1, the pinned version the repo-server runs):
# the binary lands in kustomize's plugin-home layout —
# <XDG_CONFIG_HOME>/kustomize/plugin/<group>/<version>/<Kind>/<Kind>
# — which is how kustomize's --enable-exec discovers KRM functions.
# After this, the gate builds the ksops dirs TOO (decrypted with the
# fleet key, output to /dev/null): no more repo-server-only skips.
# Without the plugin installed the gate still passes — those dirs
# fall back to skipped (the gate runs on any checkout).

KSOPS_VERSION ?= v4.5.1
KSOPS_PLUGIN  = $(HOME)/.config/kustomize/plugin/ksops.io/v1alpha1/ksops/ksops

ksops-install:
	@mkdir -p $$(dirname $(KSOPS_PLUGIN))
	@case "$$(uname -s)-$$(uname -m)" in \
	  Darwin-arm64)  KSOPS_ASSET=ksops_4.5.1_Darwin_arm64.tar.gz ;; \
	  Darwin-x86_64) KSOPS_ASSET=ksops_4.5.1_Darwin_x86_64.tar.gz ;; \
	  Linux-x86_64)  KSOPS_ASSET=ksops_4.5.1_Linux_x86_64.tar.gz ;; \
	  *) echo "ksops-install: unsupported platform $$(uname -s)-$$(uname -m)" >&2; exit 1 ;; \
	esac; \
	wget -qO /tmp/ksops.tgz \
	  "https://github.com/viaduct-ai/kustomize-sops/releases/download/$(KSOPS_VERSION)/$$KSOPS_ASSET" \
	  && tar -xzf /tmp/ksops.tgz -C /tmp ksops \
	  && chmod +x /tmp/ksops && mv /tmp/ksops $(KSOPS_PLUGIN) \
	  && rm /tmp/ksops.tgz \
	  && echo "ksops installed: $(KSOPS_PLUGIN)"

# --- build --------------------------------------------------------------
# EVERY kustomization in the tree builds — found, not listed: new
# dirs join the gate automatically. ksops dirs build wherever the
# plugin is installed (the same exec-plugin flags + the plugin-home
# layout the repo-server uses, plus the fleet key for decryption);
# where it is not, they are skipped and said so (the gate runs on
# any checkout, plugin or not).
# Progress prints one line per tree (sorted): a user watching the
# gate sees something cooking, and the full inventory is the
# output.

build:
	@for k in $$(find . -name kustomization.yaml -not -path './.git/*' | sort); do \
	  d=$$(dirname "$$k"); \
	  if grep -A2 '^generators:' "$$k" | grep -q 'ksops'; then \
	    if [ -x "$(KSOPS_PLUGIN)" ]; then \
	      SOPS_AGE_KEY_FILE=$(AGE_KEY) $(KUSTOMIZE) build --enable-alpha-plugins --enable-exec \
	        --load-restrictor LoadRestrictionsNone "$$d" > /dev/null \
	        || { echo "build: FAIL $$d (ksops)" >&2; exit 1; }; \
	      echo "build:   $$d (ksops: decrypted locally)"; \
	    else \
	      echo "build:   $$d — skipped (no local ksops: make ksops-install)"; \
	    fi; \
	    continue; \
	  fi; \
	  $(KUSTOMIZE) build --load-restrictor LoadRestrictionsNone "$$d" > /dev/null \
	    || { echo "build: FAIL $$d" >&2; exit 1; }; \
	  echo "build:   $$d"; \
	done
	@echo "build: every kustomization renders"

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
