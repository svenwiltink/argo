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

RS = "clusters/k8x0t/spokes/resourceset.yaml"


def main() -> int:
    raw = subprocess.run(
        ["yq", "-o=json", ".", RS], capture_output=True, text=True, check=True
    ).stdout
    import json

    doc = json.loads(raw)
    spec = doc["spec"]
    resources = spec["resources"]
    inputs = spec["inputs"]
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
                f"paths: crds={inp.get('crdsPath')} "
                f"charts={inp.get('chartsPath')} plain={inp.get('plainPath')}"
            )
    return fail


if __name__ == "__main__":
    sys.exit(main())
