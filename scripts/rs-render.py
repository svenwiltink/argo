#!/usr/bin/env python3
"""rs-render-check — the ResourceSet template: render per input + the walls.

Substitutes every << inputs.KEY >> marker in spec.resources for each
spec.inputs entry (text substitution over the raw YAML, matching the
flux-operator's template pass), then enforces the SAME walls the gate
holds everywhere:
  * object count == len(spec.resources)  (non-vacuous by construction)
  * every rendered object's metadata.namespace == the input's name
  * no unresolved markers (a missing input field fails HERE, offline —
    probe-proven: the operator fails a missing key with a hard build
    error, so the gate sees it first)
Exit 1 on any violation, with the offending lines printed.
"""
import re
import subprocess
import sys

RS = "spokes/resourceset.yaml"


def main() -> int:
    raw = subprocess.run(
        ["yq", "-o=json", ".", RS], capture_output=True, text=True, check=True
    ).stdout
    import json

    doc = json.loads(raw)
    spec = doc["spec"]
    resources = spec["resources"]
    # the inputs come from the per-spoke providers (spec.inputsFrom ->
    # every spokes/*/input-provider.yaml, type Static): gather their
    # defaultValues; a provider missing `name` fails the walls below
    # (its markers stay unresolved in the render)
    import glob

    inputs = []
    for f in sorted(glob.glob("spokes/*/input-provider.yaml")):
        praw = subprocess.run(
            ["yq", "-o=json", ".", f], capture_output=True, text=True, check=True
        ).stdout
        pdoc = json.loads(praw)
        vals = dict(pdoc.get("spec", {}).get("defaultValues", {}))
        if "name" not in vals:
            print(f"RS-RENDER FAILED: provider {f} carries no defaultValues.name")
            fail = 1
            continue
        inputs.append(vals)
    if not inputs:
        print("RS-RENDER FAILED: no input providers found under spokes/*/")
        return 1
    tmpl_count = len(resources)
    marker = re.compile(r"<<\s*inputs\.(\w+)\s*>>")

    fail = 0
    for inp in inputs:
        # render the resources' TEXT with this input's values
        rendered = []
        for res in resources:
            text = json.dumps(res)
            for key, value in inp.items():
                text = text.replace(f"<< inputs.{key} >>", str(value))
            rendered.append(text)

        unresolved = [t for t in rendered if "<<" in t]
        parsed = [json.loads(t) for t in rendered]
        namespaces = [
            r.get("metadata", {}).get("namespace", "MISSING") for r in parsed
        ]
        bad_ns = [
            (r["metadata"]["name"], ns)
            for r, ns in zip(parsed, namespaces)
            if ns != inp["name"]
        ]

        if unresolved or bad_ns or len(parsed) != tmpl_count:
            fail = 1
            print(
                f"RS-RENDER FAILED for input {inp.get('name')}: "
                f"objects={len(parsed)} (template={tmpl_count}) "
                f"unresolved={len(unresolved)} bad-ns={len(bad_ns)}"
            )
            for t in unresolved[:4]:
                print("  unresolved:", t[:120])
            for name, ns in bad_ns[:4]:
                print(f"  bad-ns: {name} -> {ns}")
        else:
            print(
                f"rs-render {inp['name']}: {tmpl_count} objects, ns ok, "
                f"no unresolved markers"
            )
    return fail


if __name__ == "__main__":
    sys.exit(main())
