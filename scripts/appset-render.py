#!/usr/bin/env python3
"""appset-render — the fleet's drift wall, offline.

Asserts the ApplicationSets would generate exactly what the tree
promises, WITHOUT a live ArgoCD. `make check` runs this on every
push; every failure names the spoke and the reason.

The checks, in order:

  1. FLEET REPO AGREEMENT
     Every appset references the ONE fleet repo. External sources
     (the pinned CRD repos, chart repos) are legal seconds; the
     fleet repo must be identical in all of them.

  2. THE REGISTRATION ANCHORS (per spoke)
     Every spokes/clusters/<name>/ dir carries its three
     registration objects — values.yaml (the appsets' anchor),
     cluster-secret.enc.yaml (the ArgoCD destination) and
     project.yaml (the per-spoke admission wall) — and both the
     declared `name:` and the AppProject's `metadata.name` match
     the dir they live in.

  3. THE VERSION PINS (per spoke)
     istioVersion / certManagerVersion / vmOperatorVersion are
     optional; when set they must be version pins (the appsets
     feed them straight into chart targetRevisions).

  4. THE CERTS DECLARATION (per spoke)
     Every name in a cluster's `certs:` list must have a
     self-contained base/certs/<name>/ dir — the certs appset
     renders exactly that path, so a typo would generate a broken
     app. Declaring no certs at all is fine.

  5. THE OPT-IN DIRS (per spoke)
     charts/, when present, carries at least one yaml; plain/,
     when present, has a kustomization.yaml.

  6. NO STRAYS
     Nothing file-shaped in spokes/clusters/ except the
     registration README — dirs are spokes, files are mistakes.

stdlib only: the gate must run on any checkout.
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

APPSETS_DIR = ROOT / "spokes" / "appsets"
CLUSTERS_DIR = ROOT / "spokes" / "clusters"
CERTS_DIR = ROOT / "base" / "certs"

FLEET_REPO_MARKER = "github.com/svenwiltink/"
VERSION_PINS = ("istioVersion", "certManagerVersion", "vmOperatorVersion")
VERSION_PIN_SHAPE = re.compile(r"^[\d.vxA-Z-]+$")

failures = []


def fail(reason: str) -> None:
    """Record a drift-wall violation (printed at the end, exit 1)."""
    failures.append(reason)


# ----------------------------------------------------------------------
# Tiny line-based readers.
#
# The system python ships without a yaml module and the gate must run
# anywhere, so the registration files are read with purpose-built
# parsers. They rely on the shape we control: top-level `key: value`
# scalars and `key:` blocks of `- item` lines. Commented lines match
# none of the anchored patterns and are ignored naturally.
# ----------------------------------------------------------------------

def scalar(text: str, key: str):
    """The value of a top-level `key: value` line, None if absent."""
    match = re.search(rf"^{key}:\s*(\S+)", text, re.M)
    return match.group(1) if match else None


def list_block(text: str, key: str):
    """The items of a top-level `key:` block (the `- item` lines that
    follow it, up to the first line that is not a list item)."""
    match = re.search(rf"^{key}:\s*\n((?:\s+-\s+\S.*\n?)*)", text, re.M)
    if not match:
        return []
    return re.findall(r"^\s+-\s+(\S+)", match.group(1), re.M)


# ----------------------------------------------------------------------
# Check 1 — the whole repo's appsets must point at the same fleet repo.
# ----------------------------------------------------------------------

def check_fleet_repo_agreement():
    fleet_repos = set()
    for appset_file in sorted(APPSETS_DIR.glob("*.yaml")):
        for repo in re.findall(r"repoURL:\s*(\S+)", appset_file.read_text()):
            if FLEET_REPO_MARKER in repo:
                fleet_repos.add(repo)
    if len(fleet_repos) != 1:
        fail(f"the appsets disagree on the fleet repo: {sorted(fleet_repos)}")


# ----------------------------------------------------------------------
# Checks 2-5 — one spoke at a time.
# ----------------------------------------------------------------------

def check_registration(spoke_dir: pathlib.Path, values_text: str):
    """Both anchors present, every declared name == the dir name."""
    name = spoke_dir.name

    if not (spoke_dir / "values.yaml").exists():
        fail(f"{name}: missing values.yaml (the appsets' anchor)")
    if not (spoke_dir / "cluster-secret.enc.yaml").exists():
        fail(f"{name}: missing cluster-secret.enc.yaml (the destination)")
    if not (spoke_dir / "project.yaml").exists():
        fail(f"{name}: missing project.yaml (the per-spoke admission wall)")
        return
    project_text = (spoke_dir / "project.yaml").read_text()
    if not re.search(r"^kind: AppProject$", project_text, re.M):
        fail(f"{name}: project.yaml is not an AppProject")
    project_name = scalar(re.sub(r"^  ", "", project_text, flags=re.M), "name")
    if project_name is None:
        fail(f"{name}: project.yaml carries no metadata.name")
    elif project_name != name:
        fail(f"{name}: project.yaml name={project_name} != the dir name")

    declared = scalar(values_text, "name")
    if declared is None:
        fail(f"{name}: values.yaml carries no `name:`")
    elif declared != name:
        fail(f"{name}: declares name={declared}, but lives in the dir {name}")


def check_version_pins(spoke_dir: pathlib.Path, values_text: str):
    for key in VERSION_PINS:
        value = scalar(values_text, key)
        if value and not VERSION_PIN_SHAPE.match(value):
            fail(f"{spoke_dir.name}: {key} must be a version pin, got {value!r}")


def check_certs(spoke_dir: pathlib.Path, values_text: str):
    for cert in list_block(values_text, "certs"):
        if not (CERTS_DIR / cert / "kustomization.yaml").exists():
            fail(f"{spoke_dir.name}: enrolls in cert '{cert}' "
                 f"but base/certs/{cert}/ does not exist")


def check_opt_in_dirs(spoke_dir: pathlib.Path):
    name = spoke_dir.name
    charts = spoke_dir / "charts"
    if charts.exists() and not list(charts.glob("*.yaml")):
        fail(f"{name}: charts/ exists but carries no yaml")
    plain = spoke_dir / "plain"
    if plain.exists() and not (plain / "kustomization.yaml").exists():
        fail(f"{name}: plain/ exists but has no kustomization.yaml")


# ----------------------------------------------------------------------
# Check 6 — the registration root holds dirs (and its README).
# ----------------------------------------------------------------------

def check_no_strays():
    for entry in CLUSTERS_DIR.glob("*"):
        if entry.is_file() and entry.name != "README.md":
            fail(f"stray file in spokes/clusters/: {entry.name} "
                 f"(dirs are spokes)")


def main():
    check_fleet_repo_agreement()

    if not CLUSTERS_DIR.exists():
        # A hub-only fleet is legal: nothing to register, and the
        # generators match nothing. (An EMPTY dir is the same case.)
        print("appset-render: hub-only fleet (no spoke dirs)")
        return

    for spoke_dir in sorted(d for d in CLUSTERS_DIR.iterdir() if d.is_dir()):
        values_path = spoke_dir / "values.yaml"
        values_text = values_path.read_text() if values_path.exists() else ""
        check_registration(spoke_dir, values_text)
        check_version_pins(spoke_dir, values_text)
        check_certs(spoke_dir, values_text)
        check_opt_in_dirs(spoke_dir)

    check_no_strays()

    if failures:
        for reason in failures:
            print(f"appset-render: FAIL {reason}", file=sys.stderr)
        sys.exit(1)

    print("appset-render: the appsets and the tree agree")


if __name__ == "__main__":
    main()
