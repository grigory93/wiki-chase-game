# Implementation Plan: Public-Repository GCP Security, Supply-Chain & Abuse Hardening

Source spec: [SPEC.md](./SPEC.md)

## Overview

Implement defense-in-depth hardening across the repository's secret/IaC hygiene, GitHub Actions → GCP Workload Identity Federation supply chain, Cloud Run service-scoped deployer IAM, passcode access gate (grief-resistant global surge gate + zero-log `/#code=...` URL fragment unlock), WebSocket single-instance concurrency & pre-join timeout controls, and dual-environment FinOps/SRE observability.

## Dependency Graph & Implementation Order

```text
1. Repo & Secret Hygiene (.gitignore, .dockerignore, common.sh, cloudbuild.yaml)
        │
        ├── 2. Access Gate Hardening (config.py, access_gate.py, access_gate.html, access_gate.js, access-code.sh)
        │
        ├── 3. WebSocket Concurrency & Handshake Bounds (config.py, ws_manager.py, main.py)
        │
        └── 4. CI/CD Supply Chain, WIF/IAM, FinOps Monitoring & Docs
               (.github/workflows/*, dependabot.yml, infra/terraform/*, infra/gcp/*, bootstrap.sh, smoke-test.sh, ADR 002, docs/*)
                      │
                      └── 5. Multi-Axis Security & Code Review -> Push -> Live GitHub CI -> Open PR
```

## Architecture Decisions

1. **URL Fragment Magic Links (`/#code=...`) over Query-String (`/?code=...`):**
   - Cloud Run's Google Front End (GFE) unconditionally logs HTTP request URLs (including query parameters) to Cloud Logging (`_Default`). RFC 3986 URI fragments (`#code=...`) never leave the browser in the HTTP request line. A tiny CSP-compliant ES module (`/assets/<hash>/js/access_gate.js`) extracts `#code=...`, immediately scrubs `window.location.hash` via `history.replaceState`, and `POST`s the passcode in the TLS-encrypted JSON body to `/access/unlock`. Server-side `GET /?code=...` defaults to `allow_query_code_unlock = False` (`400` with guidance) so operators cannot accidentally leak passcodes into GFE logs.
2. **Coarse-Subnet (`/24` IPv4, `/48` IPv6) Anti-Griefing During Global Brute-Force Surges:**
   - Hard-blocking *all* IPs when global failures hit `100/60s` allowed an 11-IP bot (~1.7 req/s) to lock out the legitimate host and fail post-deploy `cd.yml` smoke tests. Replacing that blunt global `429` pre-check with: (a) strict per-IP/`/64` hard lockout at `10` failures / `300s` plus baseline `/24` & `/48` coarse-subnet lockout at `20` failures / `300s`, and (b) during global surge (`>= 100` failures / `60s`, accounting for in-flight verifications), a 1-strike `/24` & `/48` coarse-subnet gate + synchronous in-flight subnet deduplication defeats distributed botnets and single-VPS IPv6 `/48` sweeps while letting clean-subnet hosts and CI `smoke-test.sh` verify directly against cached in-memory SHA-256 (~2µs, zero starvable waiter queue).
3. **Service-Scoped `roles/run.admin` + Project-Level `roles/run.viewer` on `wiki-chase-deployer`:**
   - `deploy-env.sh` passes `--no-invoker-iam-check` and `--binary-authorization=default`, which require `run.services.setIamPolicy` / `roles/run.admin` on the target service (`cloud-run-basics`). Binding `roles/run.admin` **only on the two specific Cloud Run services** (`wiki-chase-game-staging` and `wiki-chase-game`) and granting read-only `roles/run.viewer` at the project level preserves 100% of `deploy-env.sh` and `rollback.sh` functionality while revoking `run.services.create` at the project level—preventing a compromised deployer token from spinning up unmonitored rogue Cloud Run services, jobs, or worker pools.
4. **Backward-Compatible WIF `attribute_condition` Tightening:**
   - Restricting WIF to `assertion.repository == 'grigory93/wiki-chase-game' && (assertion.ref == 'refs/heads/main' || assertion.ref.startsWith('refs/tags/v'))` matches all legitimate `cd.yml` triggers (`push` on `main`, `v*` tags, and `workflow_dispatch` targeting `main`) even when `deploy-prod` uses `environment: production` (which alters `assertion.sub` but preserves `assertion.repository` and `assertion.ref`), while blocking any accidental `id-token: write` workflow run on feature branches or PR refs.

## Risks and Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Annotated Git tag SHA vs commit SHA in GitHub Actions `uses:` | High (breaks CI/CD startup) | Dereferenced every tag object via GitHub Git Data API (`astral-sh/setup-uv` `v5` tag `e586...` → commit `d4b2f3b6ecc6e67c4457f6d3e41ec42d3d0fcb86`). |
| `test_html_templates_dom_contract_aria_and_js_element_id_parity` scans all `static/js/*.js` for `getElementById` against `index.html` + `room.html` only | Medium (test failure when adding `access_gate.js`) | Include gated `access_gate.html` in the DOM contract parity test so all 3 HTML templates (`index.html`, `room.html`, `access_gate.html`) are validated for asset hashing, ARIA landmarks, and `getElementById` parity. |
| `google_billing_budget` Terraform resource requires `billingbudgets.googleapis.com` and billing account permissions | Medium (`terraform plan` failure when billing account omitted) | Gate `google_billing_budget` and `billingbudgets.googleapis.com` behind `count = var.billing_account_id != "" ? 1 : 0` (`default = ""`) so default `terraform plan` works with zero extra org/billing privileges. |
| Greenfield `bootstrap.sh` runs before Cloud Run services exist | Medium (cannot bind service-level IAM on non-existent service) | Check `gcloud run services describe` for both `wiki-chase-game` and `wiki-chase-game-staging`; when both exist (live project), bind service-level `roles/run.admin` and remove project-level `roles/run.admin`; otherwise retain project-level `roles/run.admin` until services are created and re-bootstrapped. |
