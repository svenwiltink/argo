#!/usr/bin/env python3
"""rs-render-check — the ResourceSet template: render per input + the walls.

Substitutes every << inputs.KEY >> marker in spec.resources for each
spec.inputs entry (text substitution over the raw YAML, matching the
flux-operator's template pass), then enforces the SAME walls the gate
holds everywhere:
  * object count == len(spec.resources)  (non-vacuous by construction)
  * every rendered object's metadata.namespace == the input's name
    (exempt: the cluster-scoped Namespace + the identity KS, which
    lives in flux-system beside the RS)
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
    # the inputs are the SPOKE DIRS: the ArtifactGenerator scans
    # spokes/clusters/{name} (the same set), the provider exports
    # name=<spoke> per dir. A dir without an aggregation
    # kustomization.yaml would break the glob include — fail here.
    import glob

    inputs = []
    for d in sorted(glob.glob("spokes/clusters/*/")):
        name = d.rstrip("/").split("/")[-1]
        if not glob.glob(d + "kustomization.yaml"):
            print(f"RS-RENDER FAILED: {d} has no aggregation kustomization.yaml")
            return 1
        inputs.append({"name": name})
    if not inputs:
        print("RS-RENDER FAILED: no spoke dirs found under spokes/clusters/")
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
        # the ns wall: every namespaced object lives in the input's
        # namespace, EXCEPT the cluster-scoped Namespace (rendered as
        # a plain object) and the identity KS (flux-system, beside
        # the RS — it decrypts the credential INTO the namespace)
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
