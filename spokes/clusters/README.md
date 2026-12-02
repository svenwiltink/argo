# The spoke registrations

A spoke exists iff a directory exists here — `values.yaml` (the
appsets' anchor: `name` + the optional version pins) +
`cluster-secret.enc.yaml` (the ArgoCD destination) + the optional
`charts/`/`plain/` opt-ins. No registration files above, no edits
to the appsets. Empty = a hub-only fleet (the appsets' generators
match nothing); the first spoke's onboarding re-creates the
k8x0s-shaped dir with a FRESH credential.
