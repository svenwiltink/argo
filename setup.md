# setup.md — the from-zero bootstrap

The linear path: two bare clusters → the full fleet. This file is
the order you execute; the RUNBOOK is the deep reference (races,
probes, the ledger). Verified end-to-end on the 12-02 clean reset.

## 0. What survives a reset — and what does not

| survives | dies with the clusters |
|---|---|
| the git repo (HEAD = the whole fleet) | the LB VIPs (fresh LBs) |
| `.keys/flux.agekey`, `deploykey`, `known_hosts` (gitignored, repo-local) | the DNS wildcard targets (stale A records) |
| keycloak on k8xq5 (realm, client, groups) | the hub's imperative secrets — re-created below |
| the helm repo `argo` on the laptop | the spoke's sops'd credential (fresh CA — re-mint, §2) |

- The kubeconfig FILES arrive fresh after a reset (same paths, new
  credentials): `kubectl --kubeconfig ~/.kube/config-k8x0t.yml get nodes`.
- Any LE-issuing cluster needs **calico >= 3.32** (the acme-solver
  admission is a ClusterNetworkPolicy).

## 1. The hub engine (k8x0t)

```bash
cd ~/code/k8s/fluxcd-v3
export KUBECONFIG=~/.kube/config-k8x0t.yml

# 1a. the namespace + the sops key (the repo-server mounts it)
kubectl create namespace argocd
kubectl -n argocd create secret generic sops-age \
  --from-file=.keys/flux.agekey

# 1b. the git repo credential — REQUIRES the discovery label (a
#     bare secret is INVISIBLE: apps fall back to anonymous ssh)
kubectl -n argocd create secret generic argocd-repo-flux2 \
  --from-file=sshPrivateKey=deploykey \
  --from-literal=url=ssh://git@github.com/svenwiltink/flux2.git \
  --from-literal=type=git --from-file=sshKnownHosts=known_hosts
kubectl -n argocd label secret argocd-repo-flux2 \
  argocd.argoproj.io/secret-type=repository

# 1c. the four HELM repos, DECLARATIVELY (no `argocd repo add`
#     dance; without them every helm-URL app page dies: "error
#     acquiring repo lock … repository not found")
for r in "istio https://istio-release.storage.googleapis.com/charts" \
         "jetstack https://charts.jetstack.io" \
         "victoria-metrics https://victoriametrics.github.io/helm-charts" \
         "kiali https://kiali.org/helm-charts"; do
  set -- $r
  kubectl -n argocd create secret generic repo-helm-$1 \
    --from-literal=type=helm --from-literal=name=$1 \
    --from-literal=url=$2 --from-literal=enableOCI=false
  kubectl -n argocd label secret repo-helm-$1 \
    argocd.argoproj.io/secret-type=repository
done

# 1d. the engine — PIN the chart version (reproducible bootstrap)
helm install argocd argo/argo-cd -n argocd \
  --version 10.20.4 -f bootstrap/argocd-values.yaml --wait

# 1e. SSO — the client (on the surviving keycloak, realm k8xq5):
#     CONFIDENTIAL, Standard flow ON, direct grants OFF, redirect
#     https://argo.k8x0t.svenwiltink.nl/auth/callback, webOrigins
#     the bare host, `groups` as a DEFAULT client scope, 1h token
#     lifespan. The clientSecret rides argocd-secret's DOTTED KEY
#     (the values reference it via the NO-COLON form; the
#     named-secret $ref form is flaky — RUNBOOK's keycloak block).
#     kcadm.sh is at /opt/keycloak/bin/ (NOT on the in-pod PATH);
#     the value goes pipe-to-patch, never printed, never in git:
PW=$(kubectl --kubeconfig ~/.kube/fluxtest-k8xq5 -n keycloak \
  get secret keycloak-initial-admin -o jsonpath='{.data.password}' | base64 -d)
CS=$(kubectl --kubeconfig ~/.kube/fluxtest-k8xq5 exec -i -n keycloak keycloak-0 -- \
  /opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 \
  --realm master --user temp-admin --password "$PW" --config /tmp/kc.config >/dev/null 2>&1 && \
  kubectl --kubeconfig ~/.kube/fluxtest-k8xq5 exec -i -n keycloak keycloak-0 -- \
  /opt/keycloak/bin/kcadm.sh get clients/<client-uuid>/client-secret \
  -r k8xq5 --config /tmp/kc.config | jq -r .value)
kubectl -n argocd patch secret argocd-secret --type merge \
  -p "{\"stringData\":{\"oidc.keycloak.clientSecret\":\"$CS\"}}"
unset CS PW
```

## 2. The spoke credential — BEFORE the root app

A reset mints a fresh cluster identity: the sops'd
`cluster-secret.enc.yaml` in git is the DEAD cluster's credential.
Re-mint so the FIRST converge is clean. The shape: **the JSON REST
CONFIG** (`tlsClientConfig` only — the full kubeconfig-YAML form is
rejected: "failed to unmarshal cluster config").

```bash
KC=~/.kube/config-k8x0s.yml
# the kubeconfig's server line is SINGLE-QUOTED — strip the quotes
# or the secret ships broken
SRV=$(grep -m1 'server: ' $KC | awk '{print $2}' | tr -d "'")
CA=$(grep -m1 'certificate-authority-data:' $KC | awk '{print $2}')
CERT=$(grep -m1 'client-certificate-data:' $KC | awk '{print $2}')
KEY=$(grep -m1 'client-key-data:' $KC | awk '{print $2}')

# decrypt the committed secret as the template, swap the four
# values, encrypt IN PLACE at the repo path — sops creation rules
# match the TARGET path, not /tmp ("no matching creation rules
# found" is the symptom):
SOPS_AGE_KEY_FILE=.keys/flux.agekey sops -d \
  spokes/clusters/k8x0s/cluster-secret.enc.yaml > /tmp/cs.yaml
sed -i '' -E "s|\"caData\": \".*\"|\"caData\": \"$CA\"|; \
  s|\"certData\": \".*\"|\"certData\": \"$CERT\"|; \
  s|\"keyData\": \".*\"|\"keyData\": \"$KEY\"|; \
  s|server: .*|server: $SRV|" /tmp/cs.yaml
cp /tmp/cs.yaml spokes/clusters/k8x0s/cluster-secret.enc.yaml
SOPS_AGE_KEY_FILE=.keys/flux.agekey sops -e -i \
  spokes/clusters/k8x0s/cluster-secret.enc.yaml
rm -f /tmp/cs.yaml
# verify: sops -d round-trips + the server line is unquoted, then
make check && git add <explicit path> && git commit && git push
```

## 3. The root app → converge

```bash
export KUBECONFIG=~/.kube/config-k8x0t.yml
kubectl apply -f bootstrap/project.yaml -f bootstrap/root-app.yaml
```

The root app applies the repo root → the seven appsets + the hub
apps, wave-ordered on the HUB. With the spoke credential already
valid (§2), the spoke apps register + converge in the same pass.
Expect the two self-healing races (RUNBOOK §3): the cold-start
appset pass and the project-flip — force with refresh=hard on the
identity app + the no-op appset annotation.

**The cold-hub webhook race**: hub-vm-stack's first sync dies
against the vm-operator's not-yet-ready validating webhook ("failed
calling webhook vmpodscrapes…"); the content level has NO selfHeal,
so the app sits OutOfSync with `VMAgent/internalmetrics` missing.
ONE manual re-sync (the app page → top-right SYNC → SYNCHRONIZE)
once the operator pod is up closes it.

## 4. DNS — the wildcards (tipctl)

A fresh cluster = a fresh LB. After the hub converges, dig the
gateway LB and re-point the zone's `*.k8x0t` A record (then the
same for `*.k8x0s` after the spoke's gateway exists):

```bash
# the stale records (they point at the DEAD VIPs after a reset):
tipctl domain:dns:getbydomainname svenwiltink.nl
# the fresh LB — the k8s-product LBs report a HOSTNAME, not an IP
# (.ip is EMPTY); the hostname ENCODES the VIP:
# 89-41-171-208.haip.transip.net → 89.41.171.208
kubectl -n istio-ingress get svc istio-public-istio \
  -o jsonpath='{.status.loadBalancer.ingress[0].hostname}'
# the update — positional: DomainName Name Expire Type Content
tipctl domain:dns:updatednsentry svenwiltink.nl '*.k8x0t' 60 A <fresh ip>
tipctl domain:dns:updatednsentry svenwiltink.nl '*.k8x0s' 60 A <fresh ip>
```

Then the LB-range probe before the first cert (RUNBOOK §2), then
`curl -sI https://argo.k8x0t.svenwiltink.nl/auth/login` → 303 to
keycloak (200 after a flux-admin login).

## 5. The telemetry relay VIP

The spoke vmagents remote-write to the HUB relay's LB — pin the
fresh hostname in `components/ztunnel-relay/vmagent.yaml`, push:

```bash
kubectl -n victoriametrics get svc vmsingle-relay \
  -o jsonpath='{.status.loadBalancer.ingress[0].hostname}'
```

## 6. Verify E2E

```bash
kubectl -n argocd get applications   # all Synced/Healthy
# argo UI behind keycloak (login as a flux-admin member)
# podinfo — HEAD is 405 on podinfo, use GET:
curl -s -o /dev/null -w '%{http_code}\n' \
  https://podinfo.k8x0s.svenwiltink.nl          # 200
# telemetry: port-forward svc/vmsingle-internalmetrics 8428:8428,
#   then query up{cluster="k8x0s"} — 3 series (the ztunnel relay)
```
