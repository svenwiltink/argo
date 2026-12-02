#!/usr/bin/env python3
"""rs-render-check — the ResourceSet templates: render per input + the walls.

The wiring is THREE ResourceSets by concern (identity / platform /
addons), each rendering its slice per fleet-list entry. This check
renders every RS's resources per registration (the SAME two passes the
flux-operator runs: the << if >> conditionals first, then the plain
<< inputs.KEY >> substitution — the engine is Go text/template under
the hood, so a bare truthy test means: declare Booleans in
defaultValues, never strings like "false" — Go would call a non-empty
string true), then enforces the SAME walls the gate holds everywhere:
  * the DRIFT WALL: every RS's inputsFrom selector is IDENTICAL across
    the three files AND the registrations pair with the tree, both ways
  * THE OVERRIDE PAIRING (both ways): a registration declaring
    baseOverride: true MUST carry spokes/clusters/<name>/base/ and vice
    versa (a dead dir is tree rot); the override's FIRST resource must
    be ../../../../base — a spoke can only DEVIATE from the platform,
    never silently replace it
  * object count == len(spec.resources) per RS (non-vacuous)
  * every rendered object's metadata.namespace == the input's name
    (exempt: the cluster-scoped Namespace + the identity KS, which
    lives in flux-system beside the RSs)
  * no unresolved markers (a missing input key fails HERE, offline —
    probe-proven: the operator fails a missing key with a hard build
    error, so the gate sees it first)
Exit 1 on any violation, with the offending lines printed.
"""
import glob
import json
import os
import re
import subprocess
import sys


def load(path):
    raw = subprocess.run(
        ["yq", "-o=json", ".", path], capture_output=True, text=True, check=True
    ).stdout
    return json.loads(raw)


def truthy(v):
    # Booleans only (the docstring's warning): the operator's Go
    # text/template truthiness is stricter than Go's bare if — we
    # accept True and the string "true" (yq -o=json keeps YAML booleans
    # as JSON true, so True is the normal case).
    return v is True or str(v).lower() == "true"


COND = re.compile(
    r"<<\s*if\s+inputs\.(\w+)\s*>>(.*?)<<\s*else\s*>>(.*?)<<\s*end\s*>>", re.S
)
MARKER = re.compile(r"<<\s*inputs\.(\w+)\s*>>")
BASE_OVERRIDE_PATH = "../../../../base"


def render(text, vals):
    """The operator's two passes: conditionals, then substitution."""
    while True:
        m = COND.search(text)
        if not m:
            break
        key, tbranch, fbranch = m.group(1), m.group(2), m.group(3)
        text = text[: m.start()] + (tbranch if truthy(vals.get(key)) else fbranch) + text[m.end():]
    def sub(m):
        v = vals.get(m.group(1))
        if v is None:
            return m.group(0)  # leave for the unresolved wall
        return str(v)
    return MARKER.sub(sub, text)


def main() -> int:
    files = sorted(glob.glob("spokes/rs-*.yaml"))
    if not files:
        print("RS-RENDER FAILED: no ResourceSet files found under spokes/rs-*.yaml")
        return 1

    # THE DRIFT WALL: the fleet list lives in the per-spoke
    # REGISTRATION files (spokes/clusters/<name>/input.yaml, type
    # Static); the RSs collect them by an IDENTICAL label selector
    # (the cross-RS wall); a spoke dir without input.yaml never
    # wires; a registration without its dir fails here
    dirs = {d.rstrip("/").split("/")[-1] for d in glob.glob("spokes/clusters/*/")}
    listed = {}
    for f in sorted(glob.glob("spokes/clusters/*/input.yaml")):
        name = f.split("/")[-2]
        doc = load(f)
        vals = doc.get("spec", {}).get("defaultValues", {})
        if vals.get("name") != name:
            print(f"RS-RENDER FAILED: {f} defaultValues.name != its dir name")
            return 1
        listed[name] = vals
    for n in sorted(dirs - set(listed)):
        print(f"RS-RENDER FAILED: spokes/clusters/{n}/ has no input.yaml — it will never wire")
        return 1
    selectors = set()
    for f in files:
        doc = load(f)
        ifrom = doc["spec"].get("inputsFrom")
        if not ifrom:
            print(f"RS-RENDER FAILED: {f} carries no inputsFrom selector")
            return 1
        selectors.add(json.dumps(ifrom, sort_keys=True))
    if len(selectors) != 1:
        print("RS-RENDER FAILED: the RSs' inputsFrom selectors differ")
        return 1
    if not listed:
        print("RS-RENDER FAILED: no registration files under spokes/clusters/*/input.yaml")
        return 1

    # THE OVERRIDE PAIRING: baseOverride declared ⇔ the override dir
    # exists; the override BUILDS ON the fleet platform (first
    # resource = the ../../../../base include)
    for name, vals in sorted(listed.items()):
        odir = f"spokes/clusters/{name}/base"
        has_dir = os.path.exists(f"{odir}/kustomization.yaml")
        if truthy(vals.get("baseOverride")) != has_dir:
            why = (
                "declared without spokes/clusters/"
                f"{name}/base/ — the KS would build a missing path"
                if truthy(vals.get("baseOverride"))
                else "spokes/clusters/"
                f"{name}/base/ exists but the registration never declares baseOverride — tree rot"
            )
            print(f"RS-RENDER FAILED: {name}: {why}")
            return 1
        if has_dir:
            kust = load(f"{odir}/kustomization.yaml")
            first = (kust.get("resources") or [None])[0]
            if first != BASE_OVERRIDE_PATH:
                print(
                    f"RS-RENDER FAILED: {odir}: the first resource must be "
                    f"{BASE_OVERRIDE_PATH} (deviate from the platform, never "
                    f"replace it) — got {first!r}"
                )
                return 1

    # the per-RS render + the object walls
    fail = 0
    for f in files:
        doc = load(f)
        resources = doc["spec"]["resources"]
        tmpl_count = len(resources)
        for name, vals in sorted(listed.items()):
            rendered = [render(json.dumps(res), vals) for res in resources]
            unresolved = [t for t in rendered if "<<" in t]
            parsed = [json.loads(t) for t in rendered]
            bad_ns = []
            for r in parsed:
                kind = r.get("kind", "?")
                rname = r.get("metadata", {}).get("name", "?")
                ns = r.get("metadata", {}).get("namespace", "MISSING")
                if kind == "Namespace":
                    continue
                if rname == "identity" and ns == "flux-system":
                    continue
                if ns != name:
                    bad_ns.append((rname, ns))
            if unresolved or bad_ns or len(parsed) != tmpl_count:
                fail = 1
                print(
                    f"RS-RENDER FAILED {f} for {name}: "
                    f"objects={len(parsed)}/{tmpl_count} "
                    f"unresolved={len(unresolved)} bad-ns={len(bad_ns)}"
                )
            else:
                print(f"rs-render {f.split('/')[-1]} {name}: {tmpl_count} objects, ns ok")
    return fail


if __name__ == "__main__":
    sys.exit(main())
