---
name: docs-sync
description: Check and update aioafero's docs (docs/, README.rst, CHANGELOG.rst) so they match a code, workflow or behavior change. Use before committing or pushing any change to src/, .github/workflows/, pyproject.toml or tox.ini, when asked to review or audit the docs, and when a PR is described as done.
---

# Keep aioafero's docs in sync

A change is not finished until the docs describe it correctly. Do this before every commit or push that touches code, workflows or packaging, and when reviewing the docs.

## 1. List what changed

```bash
git diff --stat origin/main...HEAD
git diff origin/main...HEAD -- src/ .github/ pyproject.toml tox.ini
```

Note every public symbol, argument, default, event, error, log behavior, device type and workflow step that was added, removed or changed.

## 2. Find every page that mentions it

Grep for each name, not just the page you expect:

```bash
grep -rn "<symbol or option>" docs/ README.rst CHANGELOG.rst AGENTS.md .github/copilot-instructions.md
```

Where each kind of change is documented:

| Change in                                         | Pages to check                                                                          |
| ------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `v1/auth.py`, tokens, OTP, errors                 | `docs/user/auth.rst`, `docs/user/troubleshooting.rst`, `docs/user/examples.rst`         |
| `AferoBridgeV1` args, lifecycle, `open()`, events | `docs/user/bridge.rst`, `docs/user/overview.rst`, `docs/user/examples.rst`              |
| `v1/conclave/`                                    | `docs/user/conclave.rst`, `docs/user/bridge.rst` (Events)                               |
| A controller or model                             | `docs/user/controllers/<name>.rst`, `docs/user/controllers/index.rst` (table + toctree) |
| New controller / device type                      | also `docs/user/overview.rst`, `AGENTS.md` "Adding a device type"                       |
| Device splitting                                  | `docs/user/device_splitting.rst`                                                        |
| Features (`v1/models/features.py`)                | `docs/user/features.rst`, the controller page that uses it                              |
| `.github/workflows/`, tox, release, Read the Docs | `docs/testing.rst`, `docs/contributing.rst`, `AGENTS.md`                                |
| Anything user-visible                             | `CHANGELOG.rst` (current unreleased version at the top)                                 |

## 3. Check the claims, not just the names

For each hit, read the sentence and confirm it against the code:

-   signatures, defaults and which arguments are required;
-   what is raised vs. logged vs. emitted on `bridge.events`;
-   code examples still run as written (correct attributes, e.g. `light.is_on` not the `on` feature; every variable defined or explained);
-   version numbers ("added in X.Y") match `CHANGELOG.rst`;
-   no wording that only made sense on a branch ("this branch", "for now", "will be").

Do not document behavior you have not confirmed in the code.

## 4. Build

```bash
uv run tox -e docs   # warnings are errors, same as CI and Read the Docs
```

## 5. Report

Say which pages you updated, and anything you found wrong but left alone (and why).
