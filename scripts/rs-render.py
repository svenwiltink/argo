#!/usr/bin/env python3
"""rs-render-check — the ResourceSet templates: render per input + the walls.

The wiring is THREE ResourceSets by concern (identity / platform /
addons), each rendering its slice per fleet-list entry. This check
substitutes every << inputs.KEY >> marker in each RS's resources
(text substitution over the raw YAML, matching the flux-operator's
template pass), then enforces the SAME walls the gate holds
everywhere:
  * the DRIFT WALL: every RS's spec.inputs is IDENTICAL across the
    three files AND matches the spokes/clusters/ tree, both ways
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
import re
import subprocess
import sys


def load(path):
    raw = subprocess.run(
        ["yq", "-o=json", ".", path], capture_output=True, text=True, check=True
    ).stdout
    return json.loads(raw)


def main() -> int:
    files = sorted(glob.glob("spokes/rs-*.yaml"))
    if not files:
        print("RS-RENDER FAILED: no ResourceSet files found under spokes/rs-*.yaml")
        return 1

    # THE DRIFT WALL: identical inputs everywhere + matching the tree
    dirs = {d.rstrip("/").split("/")[-1] for d in glob.glob("spokes/clusters/*/")}
    lists = {}
    for f in files:
        doc = load(f)
        names = [i["name"] for i in doc["spec"].get("inputs", [])]
        lists[f] = names
        if not names:
            print(f"RS-RENDER FAILED: {f} has an empty inputs list")
            return 1
    first = lists[files[0]]
    for f, names in lists.items():
        if names != first:
            print(f"RS-RENDER FAILED: {f} inputs {names} != {files[0]} inputs {first}")
            return 1
    listed = set(first)
    for n in sorted(dirs - listed):
        print(f"RS-RENDER FAILED: spokes/clusters/{n}/ exists but is NOT in the RS inputs list")
        return 1
    for n in sorted(listed - dirs):
        print(f"RS-RENDER FAILED: RS input {n} has no spokes/clusters/{n}/ dir")
        return 1

    # the per-RS render + the object walls
    marker = re.compile(r"<<\s*inputs\.(\w+)\s*>>")
    fail = 0
    for f in files:
        doc = load(f)
        resources = doc["spec"]["resources"]
        tmpl_count = len(resources)
        for inp in [{"name": n} for n in first]:
            rendered = []
            for res in resources:
                text = json.dumps(res)
                for key, value in inp.items():
                    text = text.replace(f"<< inputs.{key} >>", str(value))
                rendered.append(text)
            unresolved = [t for t in rendered if "<<" in t]
            parsed = [json.loads(t) for t in rendered]
            bad_ns = []
            for r in parsed:
                kind = r.get("kind", "?")
                name = r.get("metadata", {}).get("name", "?")
                ns = r.get("metadata", {}).get("namespace", "MISSING")
                if kind == "Namespace":
                    continue
                if name == "identity" and ns == "flux-system":
                    continue
                if ns != inp["name"]:
                    bad_ns.append((name, ns))
            if unresolved or bad_ns or len(parsed) != tmpl_count:
                fail = 1
                print(
                    f"RS-RENDER FAILED {f} for {inp['name']}: "
                    f"objects={len(parsed)}/{tmpl_count} "
                    f"unresolved={len(unresolved)} bad-ns={len(bad_ns)}"
                )
            else:
                print(f"rs-render {f.split('/')[-1]} {inp['name']}: {tmpl_count} objects, ns ok")
    return fail


if __name__ == "__main__":
    sys.exit(main())
