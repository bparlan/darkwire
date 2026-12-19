# `browser/`

- `provider.py`: `BrowserProvider`, a locked persistent Chromium profile per
  platform with a stable fingerprint.
- `session.py`: `session.json` per profile: who is signed in and when it was checked.
- `connect.py`: open a platform so the operator can sign in; revoke a profile.
- `health.py`: read-only liveness probes of connected profiles.

Profiles live under `runtime/browser_profiles/` (or `BROWSER_DATA_DIR`).
