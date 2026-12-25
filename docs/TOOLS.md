# Project Agent Skills & Plugins

This document records the Antigravity plugins, agent personas, and skills used in **Wiki Chase** so teammates can reproduce the same tooling setup.

---

## 1. Project-Local Skills (`skills-lock.json`)

These **24 skills** from [`google/skills`](https://github.com/google/skills) are tracked in [`skills-lock.json`](../skills-lock.json) (commit `28e9c53a55d63aba90db1b675ed06f24278a6455`) and installed into `.agents/skills/`:

### General & Documentation
- `finding-google-skills`
- `retrieving-developer-knowledge`

### GCP Core, Auth & Well-Architected Framework
- `gcloud`
- `google-cloud-recipe-onboarding`
- `google-cloud-recipe-auth`
- `iam-helper-for-troubleshooting`
- `google-cloud-waf-cost-optimization`
- `google-cloud-waf-operational-excellence`
- `google-cloud-waf-reliability`
- `google-cloud-waf-security`

### Hosting, Storage, Databases & Identity
- `cloud-run-basics`
- `firebase-basics`
- `google-cloud-solution-n-tier-serverless-web-app`
- `google-cloud-storage-basics`
- `google-cloud-storage-bucket-architect`
- `cloud-databases-onboarding`
- `sign-in-with-google-web`

### Build, CI/CD, Infra & Observability
- `cloud-build-basics`
- `google-cicd-deploy`
- `google-cicd-pipeline-design`
- `google-cicd-terraform`
- `cloud-logging-configuration-basics`
- `cloud-logging-query-generation`
- `cloud-run-alert-configuration`

### Restore Project-Local Skills
From the repository root:
```bash
npx skills install
```

---

## 2. Global Standalone Skills (`~/.agents/.skill-lock.json`)

Installed globally via `npx skills add <package> -g`:

- **`find-skills`** (`vercel-labs/skills`) — Discover and install skills from `skills.sh`
- **`playwright-cli`** (`microsoft/playwright-cli`) — Browser automation and Playwright test workflows
- **`frontend-design`** (`anthropics/skills`) — Visual craft, typography, layout, and intentional aesthetic direction for web UIs
- **`web-design-guidelines`** (`vercel-labs/agent-skills`) — 100+ rule UI/UX audit checklist (forms, focus states, motion, dark mode, micro-interactions)

```bash
npx -y skills add vercel-labs/skills@find-skills -g -y
npx -y skills add microsoft/playwright-cli@playwright-cli -g -y
npx -y skills add anthropics/skills@frontend-design -g -y
npx -y skills add vercel-labs/agent-skills@web-design-guidelines -g -y
```

---

## 3. Global Antigravity Plugins (`~/.gemini/config/plugins/`)

### `agent-skills` ([`addyosmani/agent-skills`](https://github.com/addyosmani/agent-skills))
Provides **26 engineering workflow skills** and **4 specialist agent personas**:
- **Personas:** `code-reviewer`, `test-engineer`, `security-auditor`, `web-performance-auditor`
- **Skills:** `using-agent-skills`, `interview-me`, `idea-refine`, `spec-driven-development`, `planning-and-task-breakdown`, `constraint-driven-development`, `source-driven-development`, `doubt-driven-development`, `context-engineering`, `api-and-interface-design`, `frontend-ui-engineering`, `accessibility-engineering`, `incremental-implementation`, `test-driven-development`, `debugging-and-error-recovery`, `performance-optimization`, `code-review-and-quality`, `code-simplification`, `security-and-hardening`, `documentation-and-adrs`, `deprecation-and-migration`, `git-workflow-and-versioning`, `ci-cd-and-automation`, `observability-and-instrumentation`, `shipping-and-launch`, `browser-testing-with-devtools`

Install with the Antigravity CLI (`agy`):
```bash
agy plugin install https://github.com/addyosmani/agent-skills.git
```

### Antigravity Marketplace Plugins
Install these from the Antigravity **Plugins → Marketplace** tab (or search by catalog ID):

| Plugin | Catalog ID | Purpose |
| :--- | :--- | :--- |
| **Google Cloud Developer** | `antigravity-plugins-official/plugin/google-cloud-developer` | GCP onboarding, auth/credential selection, `gcloud` CLI validation, and Developer Knowledge docs (`finding-google-skills`, `gcloud`, `google-cloud-recipe-auth`, `google-cloud-recipe-onboarding`, `retrieving-developer-knowledge`). |
| **Chrome DevTools** | `antigravity-plugins-official/plugin/chrome-devtools-plugin` | Chrome DevTools MCP & debugging skills (`chrome-devtools`, `a11y-debugging`, `cookie-debugging`, `debug-optimize-lcp`, `inspect-in-devtools`, `memory-leak-debugging`, `troubleshooting`). |
| **Modern Web Guidance** | `antigravity-plugins-official/plugin/modern-web-guidance-plugin` | Current web platform best practices (`modern-web-guidance`, `chrome-extensions`). |
| **Context7** | `antigravity-plugins-partners/plugin/context7` | Version-specific library docs lookup via Context7 MCP (`context7-mcp`). |
| **Postman** | `antigravity-plugins-partners/plugin/postman` | API design, testing, mocking, simulation, monitoring, and Postman MCP (`api-engineer`, `api-testing`, `api-mocking`, `api-simulation`, `api-documentation`, `api-discovery`, `api-monitoring`, `ai-readiness`, `application-testing`, `ci-integration`, `cli-install`, `collection-schema-v3`, `datasets`, `flows`, `mcp-testing`, `performance-testing`, `postman-mcp-server`, `variables`, `webhook-testing`, `workspaces`). |

