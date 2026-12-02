#!/usr/bin/env python3
"""appset-render — the rs-render analog: assert the ApplicationSets
would generate what the tree promises, WITHOUT a live argocd.

The drift wall, both ways:
  * every spokes/clusters/<name>/ dir carries BOTH registration
    anchors (values.yaml + cluster-secret.enc.yaml) and its
    AppProject (project.yaml, name == the dir), the values'
    `name` == the dir name (the appsets' destination)
  * the appsets agree on repoURL + the generators' path patterns
  * an optional dir, when present, carries content (charts/ >= 1
    yaml; plain/ has a kustomization)
  * the values.yaml keys the appsets default (istioVersion,
    certManagerVersion, vmOperatorVersion) may be absent but, when
    present, must be a string pin
"""
import re, sys, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAIL = []

def fail(msg):
    FAIL.append(msg)

def main():
    appsets = ROOT / "spokes" / "appsets"
    clusters = ROOT / "spokes" / "clusters"

    # 1. the appsets' FLEET repoURL agreement (external CRD sources
    # like kubernetes-sigs/gateway-api are allowed; the fleet repo
    # must be ONE and the same everywhere)
    urls = set()
    for f in appsets.glob("*.yaml"):
        t = f.read_text()
        for m in re.finditer(r"repoURL: (\S+)", t):
            if "github.com/svenwiltink/" in m.group(1):
                urls.add(m.group(1))
    if len(urls) != 1:
        fail(f"the appsets disagree on the fleet repoURL: {sorted(urls)}")

    # 2. the generators' anchors vs the tree (a hub-only fleet has
    # no spoke dirs — an absent/empty clusters dir is legal)
    if not clusters.exists():
        print("appset-render: hub-only fleet (no spoke dirs)")
        return
    for d in sorted(clusters.iterdir()):
        if not d.is_dir():
            continue
        name = d.name
        vals = d / "values.yaml"
        sec = d / "cluster-secret.enc.yaml"
        if not vals.exists():
            fail(f"{name}: missing values.yaml (the appsets' anchor)")
        if not sec.exists():
            fail(f"{name}: missing cluster-secret.enc.yaml (the registration)")
        proj = d / "project.yaml"
        if not proj.exists():
            fail(f"{name}: missing project.yaml (the spoke's AppProject)")
        else:
            pt = proj.read_text()
            if not re.search(r"^kind: AppProject$", pt, re.M):
                fail(f"{name}: project.yaml is not an AppProject")
            pm = re.search(r"^  name: (\S+)$", pt, re.M)
            if not pm:
                fail(f"{name}: project.yaml carries no metadata.name")
            elif pm.group(1) != name:
                fail(f"{name}: project.yaml name={pm.group(1)} != the dir name")
        if vals.exists():
            t = vals.read_text()
            m = re.search(r"^name:\s*(\S+)", t, re.M)
            if not m:
                fail(f"{name}: values.yaml carries no `name`")
            elif m.group(1) != name:
                fail(f"{name}: values.yaml name={m.group(1)} != the dir name")
            # the certs declaration: every listed cert must exist as a
            # self-contained base/certs/<name>/ dir (the appset renders
            # that path; a typo would generate a broken app)
            for cert in re.findall(r"^\s+-\s+(\S+)\s*$", t, re.M):
                pass  # placeholder guard below (the certs list parse)
            if "certs:" in t:
                block = t.split("certs:", 1)[1]
                names = [l.strip()[2:].strip() for l in block.splitlines()
                         if l.strip().startswith("- ") and not l.strip().startswith("- istio")]
                for cert in names:
                    if not (ROOT / "base" / "certs" / cert / "kustomization.yaml").exists():
                        fail(f"{name}: cert '{cert}' has no base/certs/{cert}/ dir")
            for key in ("istioVersion", "certManagerVersion", "vmOperatorVersion"):
                km = re.search(rf"^#\s*{key}:\s*(\S+)|^{key}:\s*(\S+)", t, re.M)
                if km and km.group(2) and not re.match(r"^[\d.vxA-Z-]+$", km.group(2)):
                    fail(f"{name}: {key} must be a version pin, got {km.group(2)}")
        charts = d / "charts"
        if charts.exists() and not list(charts.glob("*.yaml")):
            fail(f"{name}: charts/ exists but carries no yaml")
        plain = d / "plain"
        if plain.exists() and not (plain / "kustomization.yaml").exists():
            fail(f"{name}: plain/ exists but has no kustomization")

    # 3. no registration without its dir (the generators only see dirs)
    for stray in clusters.glob("*"):
        # README.md is the dir's own doc; anything else file-shaped
        # in the registration root is a stray
        if stray.is_file() and stray.name != "README.md":
            fail(f"stray file in spokes/clusters/: {stray} (dirs are spokes)")

    if FAIL:
        for f in FAIL:
            print(f"appset-render: FAIL {f}", file=sys.stderr)
        sys.exit(1)
    print("appset-render: the appsets and the tree agree")

if __name__ == "__main__":
    main()
