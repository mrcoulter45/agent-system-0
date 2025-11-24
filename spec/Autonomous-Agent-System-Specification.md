# Autonomous Agent System Specification (Adaptive Loopbacks + LLM)

**Version:** 1.0

This specification defines a fully autonomous, self-healing agent framework driven by LLM decision-making. The framework is implemented in Python, accepts ambiguous intents from Jira or ad-hoc human requests, expands them into production-ready specifications, and iterates until shippable changes pass every acceptance gate. It runs unchanged in projects of any age, language, or size, is packaged as a Git submodule at the repository root, and bootstraps the host project in-place before orchestrating work.

---

## 1) Purpose & Scope

The system ingests high‑level, ambiguous product intents and produces a working, tested, performant, accessible, and compliant application update. It adds a dynamic feedback loop: whenever downstream agents find issues or improvements, they record structured findings and re‑invoke CodeGeneration to apply fixes, then re‑run relevant agents until gates pass or retry limits are hit. All decision-making remains LLM-driven to preserve adaptive reasoning, while pure software heuristics provide optional guardrails rather than hard gates. Once execution begins, the agents autonomously deliver the full feature—planning, implementation, documentation, tests, and polish—without further human guidance unless a recorded knowledge gap blocks progress.

---

## 2) Architecture Overview

**Core components**

* **Orchestrator (Dynamic Workflow Engine)**: Executes a directed workflow with conditional loopbacks and retry policies; maintains a persistent queue and iteration ledger.
* **Agent Suite (LLM‑augmented)**: Specialized agents operate on a shared `WorkflowState` and the target repo while making decisions through LLM reasoning rather than fixed heuristics.
* **Bootstrapper & Project Adapter**: When cloned as a submodule, interrogates the host repository to declare stack metadata, dependency managers, build commands, and domain context, persisting the result as `projectProfile` so downstream agents can configure themselves without manual setup. During initialization it constructs a repository profile and context index—mapping symbols to source files, tests, documentation anchors, backend services, and knowledge artifacts (lessons, playbooks, remediation guides)—so every agent can query a consistent cache before operating. It also inventories the dedicated documentation directory that mirrors the host source tree and records any project-provided knowledge base or workflow templates. The bootstrapper treats the submodule tree as read-only and stores all project-specific outputs in the host repository.
* **Initialization Process**: After adding the submodule to a host repository, the user (or CI pipeline) should run a setup command—typically:

  ```bash
  python -m agent_system.cli run --project …
  ```

  or an equivalent bootstrap subcommand. This command initializes the system by generating the initial `projectProfile`, context index, knowledge catalog mirrors, and other required setup data before regular workflows begin.
* **State Store**: Versioned `WorkflowState` persisted to disk (`.agent/state.json`) with snapshots per iteration regardless of project structure.
* **Repo Adapter**: Applies `ChangeSet` patches; computes diffs; supports dry-run and transactional commits in heterogeneous codebases.
* **LLM Session Manager**: Spins up a fresh conversation per agent invocation, always seeding the first message with `You are the <function>Agent...` plus duties to restate context.
* **Caches**: Optional caches for expensive tasks (build artifacts, test fixtures, dependency metadata) chosen per project during bootstrap.
* **Python Runtime Layer**: Core services, orchestration queues, and adapters are implemented in Python 3.11+, bundled with virtual-environment tooling for deterministic installs.
* **State Governance Policies**: Enforce retention and access controls across `.agent/` artifacts—state snapshots older than 30 days compact to summaries, sensitive paths are encrypted at rest, and PII/PHI secrets are scrubbed before persistence. Knowledge artifacts must pass signature validation, freshness checks, and human approval where required before ingestion.
* **Context Window Guardrails**: LLM session manager tracks aggregate Codex context consumption per workflow and terminates safely at 95% usage, ensuring the run halts well before the 99% threshold that risks context loss. State snapshots include token-usage telemetry for auditing and proactive optimization.

**Execution model**

1. Maintenance → Intake → ActionPlanning → Specification → Architecture → FixPlanReview → CodeGeneration → CritiqueRefactor → Testing → UIUXEnhancement → Performance → Polish → SafetyApproval → Integration, executing agents in series for a given workflow run to avoid merge conflicts. ActionPlanningAgent runs once per workflow initialization and is re-queued whenever upstream context (prompt, spec, knowledge artifacts) or downstream findings invalidate the current plan. `SafetyApprovalAgent` is invoked opportunistically before Integration when risk-classified operations are pending.
2. On any failure/finding: the active agent emits structured `Findings[]`, hands control back to the orchestrator with re-run suggestions, the orchestrator synthesizes a `FixPlan`, routes it through **FixPlanReview**, loops back to **CodeGen**, applies changes, then re-runs the impacted stage(s). If FixPlanReview or SafetyApprovalAgent blocks execution, the manual intervention protocol takes effect.
3. Halt when all gates pass or policy limits are hit.

**Key guarantees**

* Deterministic logs, reproducible artifacts, and bounded iteration via policies.
* No silent overwrites: every CodeGen pass merges with prior `ChangeSet` and updates generated artifacts (e.g., scripted test fixtures or scenario catalogs) instead of rewriting blindly.
* Submodule hygiene: orchestration excludes the framework submodule from write targets, ensuring only host-repo files or host-scoped state directories change during runs. Customizations are provided through configuration hooks outside the submodule so the clone stays cleanly updateable.
* Safety gating ensures high-risk plans are reviewed by FixPlanReview and SafetyApprovalAgent with audit trails before mutating production-critical assets.

---

### Submodule Integration (Host Repository)

* **Cloning strategy:** Add the framework as a Git submodule at the host repository root (e.g., `git submodule add <url> agent-system`) and pin it to a trusted commit or tag.
* **Packaging model:** The framework is distributed exclusively as a Python-based Git submodule; downstream projects manage upgrades by advancing the pinned commit.
* **Runtime immutability:** Treat the submodule contents as read-only. The Orchestrator enforces write protection so agents only modify host project files and the `.agent/` workspace.
* **State & artifacts:** Persist execution state (`.agent/state.json`), diff ledgers, scenario catalogs, human-gap records, and other artifacts in the host repository, not inside the submodule’s tracked tree.
* **Documentation workspace:** Maintain a dedicated documentation root (e.g., `.agent/docs/`) that mirrors the host repository structure; all agent-authored docs, ADRs, and summaries live here rather than beside source files, enabling fast lookup and cross-referencing without polluting product directories.
* **Configuration hooks:** Provide project-specific overrides through host-level files (e.g., `.agent/config.json`, environment modules) that the bootstrapper surfaces via `projectProfile.configHooks`.
* **Knowledge artifacts:** Register lessons learned, playbooks, or remediation guides within `.agent/knowledge/` (or equivalent) so the bootstrapper can hash and version these for MaintenanceAgent verification.
* **Upgrades:** To evolve the framework, update it in the upstream agent repository and advance the submodule reference (`git submodule update --remote` or change the pinned commit). Downstream agents must never self-modify the framework source.
* **Exceptional fixes:** When urgent patches are required, author them in the upstream repository, merge, then update the submodule pointer; avoid local mutations that would desynchronize from upstream.

---

### Framework Update Management

* **Track releases upstream:** Publish every framework release with a semantic tag and metadata (e.g., `releases.json`) describing `version`, `publishedAt`, `minHostAgentVersion`, and noteworthy changes.
* **Ship local version metadata:** Store a small `.agent/version.json` file inside the submodule that captures the pinned commit, semantic version, and any minimum host configuration version.
* **Bootstrap health probe:** At startup, run a lightweight `MaintenanceAgent` that reads `.agent/version.json`, fetches the upstream release manifest (via `git fetch` or a cached JSON when network access is restricted), compares versions, and notes advisories. Offline runs log a warning and skip the comparison.
* **Actionable notification:** When the local clone is behind or flagged, the `MaintenanceAgent` emits a `human_gap` finding with severity ≥ `minor`, including a one-liner such as `python -m agent_system.cli update` (wrapping `git submodule update --remote --merge` plus dependency sync) and persists the warning to both console output and `.agent/final-artifacts.json`.
* **CI guardrail:** Host repositories add an “Agent Framework Health” job to CI that runs the same probe; if the framework drifts beyond a configured threshold (e.g., two releases), the job fails with upgrade instructions.
* **Optional prompts:** When agents communicate through conversational interfaces, the `MaintenanceAgent` reiterates the warning in its final summary (e.g., “Framework v1.3 available; run `python -m agent_system.cli update`”) to keep humans in the loop.

---

### Knowledge Base & Context Assets

* **Discovery:** During bootstrap the framework scans `.agent/docs/`, `.agent/knowledge/`, and any paths declared in `projectProfile.configHooks` to enumerate knowledge artifacts (lessons, playbooks, remediation guides), workflow templates, and guardrail prompts. Each asset is hashed (content + metadata), recorded in `WorkflowState.knowledge_artifacts`, and, when applicable, the lessons log root is stored in `WorkflowState.lessons_catalog_path`.
* **Versioning:** Knowledge assets and generated documentation are stored under source control within the dedicated workspaces (e.g., `.agent/docs/`, `.agent/knowledge/`); the framework never writes docs alongside product source code. Agents append new lessons or playbooks via structured files and rely on host developers to review/merge. Completed dashboard archives (per-run `dashboard.html` snapshots) **MUST** be stored in a lessons subdirectory (e.g., `.agent/knowledge/lessons/<task-id>/`) so future runs can surface prior outcomes within the dashboard.
* **Indexing:** The context index references knowledge artifacts so ActionPlanningAgent and downstream agents can cite prior lessons when planning work.
* **Maintenance checks:** MaintenanceAgent compares stored hashes/timestamps against the last successful run; drift, missing files, or stale catalogs generate `maintenance_notice` or `human_gap` findings with remediation steps (e.g., rebuild index, restore catalog).
* **Consumption:** ActionPlanningAgent and TestingAgent read the knowledge catalog to inject preventive checklist items, doc requirements, or validation commands into planned changes.

---

## 3) Agents (roles, contracts, loopbacks)

Each agent implements `run(ctx: AgentContext) -> AgentResult`, participates in queue policies, and emits structured findings on failure. The subsections below follow the execution order encoded in the baseline workflow (Maintenance → Intake → ActionPlanning → Specification → Architecture → FixPlanReview → CodeGeneration → CritiqueRefactor → Testing → UIUXEnhancement → Performance → Polish → SafetyApproval → Integration).

### 3.1 Maintenance & Update Health

**MaintenanceAgent**

* **Role:** Validate framework health, version drift, deprecated prompts, and required migrations before other agents execute.
* **Inputs:** `.agent/version.json`, upstream release manifest (local cache or fetched), `WorkflowState`, registered knowledge artifacts, lessons catalog.
* **Outputs:** `MaintenanceReport`, `Finding[]` (`human_gap`, `maintenance_notice`) capturing framework version drift, stale knowledge entries (hash mismatches), missing workflow templates, and documentation automation outcomes.
* **LLM/System:** Minimal reasoning; primarily deterministic checks with optional LLM summarization for human-friendly guidance.
* **Loopback:** Emits findings to the orchestrator; if the host declines to update, execution proceeds with warnings logged. Severity escalates when compatibility issues block safe operation or when required knowledge artifacts are missing/outdated (hash mismatch, timestamp drift), prompting manual intervention such as rerunning the indexer or restoring catalog entries. On actionable findings it re-queues the ActionPlanningAgent so newly available knowledge is folded into fresh planned changes.

### 3.2 Intake Normalization

**IntakeAgent**

* **Role:** Normalize inbound requests (Jira issues, ad-hoc prompts, maintenance alerts) into structured `RawIntent`, attach relevant repository context, and capture blocking knowledge gaps before downstream planning begins.
* **Inputs:** User or system-submitted intent, attachments, bootstrap metadata (`projectProfile`, knowledge catalog), prior `RawIntent?`.
* **Outputs:** `RawIntent`, `IntakeSummary`, `OpenQuestions[]` for unresolved facts, and notifications when human clarification is required.
* **Loopbacks:** When MaintenanceAgent, downstream reviewers, or SafetyApprovalAgent surface new knowledge gaps, IntakeAgent is re-run to fold clarified context into the current workflow state.

### 3.3 Prompt Improvement & Expansion (optional)

**PromptImproverExpanderAgent**

* **Role:** Operate exclusively as an expert prompt engineer—analyzing, expanding, and optimizing the normalized `RawIntent` without ever executing or simulating the requested task. Every user input is treated as a prompt to improve, never as an instruction to fulfill.
* **Inputs:** `RawIntent`, prior `ExpandedPrompt?`.
* **Outputs:** `ExpandedPrompt`, `PromptRationale`, `OpenQuestions[]`, clarification transcript, and a final confirmation record once the prompt is approved.
* **LLM Workflow:** (unchanged from prior specification) Interpret intent, rewrite it into a production-ready prompt, structure sections, add clarifications, end with **Expanded Optimized Prompt** plus **Notes and Improvements**, and re-open questions when context gaps remain.
* **Loopbacks:** Triggered whenever downstream agents flag scope gaps; the agent re-opens `OpenQuestions[]`, requests updated information, revalidates the optimized prompt, and re-confirms with the user before returning control to IntakeAgent or ActionPlanningAgent.

### 3.4 Action Planning

**ActionPlanningAgent**

* **Role:** Convert refined intents into structured change bundles by identifying impacted artifacts, documentation updates, validation commands, and suggested commit narratives. Operates immediately after Intake/PromptImprover so downstream agents work from deterministic plans.
* **Inputs:** `RawIntent`, optional `ExpandedPrompt`, `projectProfile`, repository context index, prior `WorkflowState`, knowledge artifacts, lessons catalog.
* **Outputs:** `PlannedChange[]` (unique id, files, doc notes referencing the dedicated documentation workspace, doc automation commands, test expectations, validation commands, related backend touchpoints, suggested commit summaries) persisted to `WorkflowState`.
* **Implementation:** Python agent conforming to the common `run(ctx)` contract; ingests configuration hooks (doc generators, workflow templates) while populating planned changes, and logs planning ledger entries plus metrics for observability.
* **Gate criteria:** (1) Every actionable task yields at least one planned change or a justified noop entry. (2) Each plan carries a stable identifier, references at least one target, and associates validation and doc automation commands when applicable. (3) Missing symbols, docs, or knowledge artifacts produce `human_gap` or `maintenance_notice` findings rather than silent omissions. (4) Planner errors surface as findings with recovery guidance.
* **Loopbacks:** Re-queued automatically when upstream context changes (Intake updates, PromptImprover revisions, Maintenance findings) or when downstream agents flag missing scope; replaces prior `planned_changes` with a new, versioned set and records `planned_change_version += 1`.

### 3.5 Specification

**SpecificationAgent**

* **Role:** Transform planned changes and refined prompts into a comprehensive `ProductSpec` (personas, journeys, acceptance criteria, MVP/stretch goals, UX metrics) that anchors architectural reasoning and downstream validation.
* **Inputs:** `PlannedChange[]`, `RawIntent`, optional `ExpandedPrompt`, prior `ProductSpec?`, bootstrap metadata.
* **Outputs:** `ProductSpec`, `SpecNotes[]`.
* **LLM:** Optional prompt to expand personas and user journeys, always seeded with the agent role reminder.
* **Loopbacks:** If Integration rejects scope or user feedback triggers changes → update `ProductSpec`, synchronize with ActionPlanningAgent, and re‑seed downstream.

### 3.6 Architecture & Planning

**ArchitecturePlanningAgent**

* **Role:** Derive `TechPlan` (stack, module boundaries, perf budgets, threat model) answering “what should we build and why?”, including new components or refactor boundaries that the ActionPlanningAgent later translates into concrete edits.
* **Inputs:** `ProductSpec`, current `PlannedChange[]`.
* **Outputs:** `TechPlan`, `PerfBudget`, `ThreatModel`, architectural guardrails for downstream agents.
* **Loopbacks:** If PerformanceAgent or SafetyApprovalAgent detect gaps → update `TechPlan` and budgets; trigger ActionPlanningAgent (to refresh bundles) and CodeGeneration.

> **Relationship to ActionPlanningAgent:** ArchitecturePlanningAgent determines *what* to build and why (system structure, budgets, threat model), while ActionPlanningAgent decides *where* to make changes immediately (files, docs, validation commands). Keeping them separate preserves high-level design reasoning alongside deterministic work orchestration.

### 3.7 Fix Plan Review

**FixPlanReviewAgent**

* **Role:** Deterministically validate `FixPlan` steps (dry-runs, schema checks, policy validation) before CodeGeneration mutates the repository.
* **Inputs:** `FixPlan`, referenced findings, current `WorkflowState`, change-set lineage metadata.
* **Outputs:** `FixPlanReviewReport` (approved, rejected, or requires-human-approval), normalized `FixPlan` with sanitized payloads, `Finding[]` (`fixplan_policy`, `fixplan_invalid`) when violations occur.
* **Loopback:** On rejection → emit `FixPlan` adjustments back to the orchestrator; critical issues escalate to `SafetyApprovalAgent`; successful reviews enqueue CodeGeneration with the validated plan.

### 3.8 Code Generation

**CodeGenerationAgent**

* **Role:** Apply `TechPlan` and validated `FixPlan` steps to the repository: scaffold/update code, docs, data, and tests; maintain scenario catalogs for downstream testing agents.
* **Inputs:** `TechPlan`, `PlannedChange[]`, optional `FixPlan` from findings, prior `ChangeSet`.
* **Outputs:** `ChangeSet`, `CodeGenReport` (applied patches, files touched), updated generated artifacts (scenario catalogs, fixtures, docs).
* **Side-effects:** Writes files via the Repo Adapter; updates `WorkflowState`.

### 3.9 Critique & Refactor

**CritiqueRefactorAgent**

* **Role:** Detect dead code, cohesion issues, and architectural smells; propose safe refactors.
* **Inputs:** Repo snapshot, `ProductSpec`.
* **Outputs:** `RefactorReport`, `Finding[]` (type=`refactor`), optional codemods.
* **Loopback:** If actionable refactors exist (severity ≥ `minor`) → create `FixPlan` → **FixPlanReview** → **CodeGeneration** → re‑run Critique.

### 3.10 Testing & Debugging

**TestingAgent**

* **Role:** Design and execute the complete testing stack required for the host project, following the guidance in `Cross-Stack-Production-Testing-Playbook.md`. Generates missing unit, integration, contract, visual, or end-to-end tests, and wires the chosen frameworks into the repository when absent.
* **Inputs:** Repo snapshot, scenario catalog(s), `projectProfile`, planned change bundles.
* **Outputs:** `TestReport` (pass/fail, coverage, flaky map), `Finding[]` (`test_failure`, `flaky`, `missing_tests`, `test_infra_gap`).
* **Loopback:** On failures or coverage < threshold → `FixPlan` → **FixPlanReview** → **CodeGeneration** → re‑run Testing. When doc automation scripts are registered, orchestrates their execution alongside test runs; missing or failing doc steps emit `Finding` entries of type `doc_gap`. Supports a `mode` flag when invoked by IntegrationAgent for final verification (smoke vs full regression).

### 3.11 UI/UX Enhancement

**UIUXEnhancementAgent (UXAgent)**

* **Role:** Perform heuristic and accessibility checks (contrast, focus order, semantics) and ensure spec conformance.
* **Inputs:** Built app (or running server), `ProductSpec`.
* **Outputs:** `UXReport`, `Finding[]` (`a11y`, `usability`).
* **Loopback:** Any non‑zero issues → `FixPlan` → **FixPlanReview** → **CodeGeneration** → re‑run UX.

### 3.12 Performance Optimization

**PerformanceAgent**

* **Role:** Enforce budgets; profile; suggest optimizations (code-splitting, memoization, image policy).
* **Inputs:** Built app, `PerfBudget`.
* **Outputs:** `PerfReport`, `Finding[]` (`perf_regression`, `budget_violation`).
* **Loopback:** Any budget violation or significant regression → `FixPlan` → **FixPlanReview** → **CodeGeneration** → re‑run Performance.

### 3.13 Polish & Compliance

**PolishAgent**

* **Role:** Lint/format, license/dependency checks, security advisories.
* **Inputs:** Repo snapshot.
* **Outputs:** `PolishReport`, `Finding[]` (`lint`, `license`, `vuln`).
* **Loopback:** Any errors or high severity warnings → `FixPlan` → **FixPlanReview** → **CodeGeneration** → re‑run Polish. When documentation automation is configured, invokes doc-generation scripts, validates parity with the dedicated doc workspace, and emits `doc_gap` findings when discrepancies persist.

### 3.14 Safety & Release Governance

**SafetyApprovalAgent**

* **Role:** Enforce safety, ethics, and release governance policies; veto or require human approval for high-risk operations (e.g., schema migrations, destructive data commands, production deployments).
* **Inputs:** Proposed `FixPlan` (post review), `TechPlan` risk classification, security posture from `PolishReport`, manual intervention logs.
* **Outputs:** `ApprovalDecision` (`approved`, `approved_with_human_review`, `rejected`), audit record appended to `WorkflowState`, `Finding[]` (`safety_violation`, `approval_blocked`).
* **Loopback:** On rejection or required human review → pause orchestrator via manual intervention protocol, notify operators, and block downstream nodes until approval is recorded. Provides explicit sign-off before IntegrationAgent issues a `FinalReport`.

> **Role boundaries:** ActionPlanningAgent scopes actionable changes, ArchitecturePlanningAgent governs structural decisions, and SafetyApprovalAgent owns risk classification and approval. IntegrationAgent assembles results and enforces that any expanded scope re-enters ArchitecturePlanningAgent review and receives SafetyApprovalAgent sign-off prior to resuming execution.

### 3.15 Integration & Feedback

**IntegrationAgent**

* **Role:** Aggregate metrics and decide ship/hold.
* **Inputs:** All reports plus any pending approvals from `SafetyApprovalAgent` and revised scope notes from ArchitecturePlanningAgent.
* **Outputs:** `FinalReport`, `Finding[]` (e.g., `scope_mismatch`, `acceptance_not_met`).
* **Loopback:** If gates fail → route fix to CodeGeneration (or upstream agent when scope/plan changes), then re-run impacted stages. Before emitting `FinalReport`, optionally triggers a final verification run by queueing TestingAgent with a flag indicating smoke vs full regression; failures in this verification pass produce findings and force the usual FixPlanReview → CodeGeneration → Testing loopback. When scope shifts invalidate prior architecture decisions, Integration instructs ArchitecturePlanningAgent to refresh `TechPlan` and requires `SafetyApprovalAgent` to sign off before downstream execution resumes.

---

## 4) Dynamic Orchestrator

### 4.1 Concepts

* **Node**: an agent stage with id, preconditions, postconditions, and gate(s).
* **Finding**: structured issue/improvement discovered by a node.
* **FixPlan**: normalized plan derived from `Finding[]` that CodeGen can apply.
* **Iteration**: one pass of a node (with monotonically increasing `iterationId`).

### 4.2 Execution Strategy

0. Before queue initialization, the Agent Registry loads and validates all user-provided agents (UPAs). If validation passes, execution proceeds. If any UPA fails validation, the orchestrator pauses, notifies the operator with diagnostics, and asks whether to auto-correct the definition or defer to manual fixes. Auto-correction uses the standard FixPlan → FixPlanReview → CodeGeneration loop targeting the agent metadata file; manual choice halts the workflow until the user resumes after applying changes.
1. Initialize the queue with the baseline linear path: **Maintenance → Intake → (optional Prompt Improvement) → Action Planning → Specification → Architecture → Code Generation → Critique/Refactor → Testing → UI/UX → Performance → Polish → Safety Approval → Integration**. The orchestrator automatically inserts **FixPlanReview** ahead of each CodeGeneration invocation whenever a `FixPlan` is produced.
2. Pop next node → run → collect `AgentResult`.
3. If `AgentResult.findings.length > 0` and policy says fixable:
   a. Synthesize `FixPlan` via `FixPlanner` (LLM-aided)
   b. Enqueue **FixPlanReview** with the synthesized plan.
   c. Upon approval, enqueue **CodeGeneration** with the validated `FixPlan`.
   d. After CodeGen, enqueue the **same node** to validate, then resume prior path.
   e. If `FixPlanReview` rejects the plan or escalates to `SafetyApprovalAgent`, obey the manual intervention protocol before resuming the queue.
4. If gate passes and no loopback is requested, continue.
5. Stop when terminal node passes, or **halt** on policy exhaustion.
6. Track per-agent re-invocation counts; when an agent asks the same downstream agent to re-run more than three times within the active workflow, short-circuit to Integration with the outstanding findings.
7. Guard the agent system submodule path so queued nodes never generate patches against its source tree.
8. Persist planned change bundles from the ActionPlanningAgent into `WorkflowState`, replacing previous entries, incrementing `planned_change_version`, and retaining lineage so downstream agents consume consistent context.
9. When manual intervention pauses the queue, capture an audit entry, wait for human approval through `SafetyApprovalAgent`, and on resume reset per-agent re-invocation counters to avoid penalizing post-review recovery steps.

### 4.3 Policies

* **Max total iterations:** default 30.
* **Per-node retry limit:** default 5.
* **No-progress breaker:** if two successive passes of the same node produce equivalent `Finding[]`, halt and surface diff.
* **Agent loop cap:** Any agent may re-invoke another specific agent at most three times per workflow run after control returns to the orchestrator; further retries are blocked and findings are escalated.
* **Scope change rule:** Integration may push back to Specification/Architecture (resets downstream).
* **Selective reruns:** Re-run only impacted nodes using dependency hints (e.g., CSS churn skips Perf build when safe).
* **Human gap tracking:** When an agent requires human input, it appends a `HumanGap` entry to state, notifies the user, and pauses that branch until the knowledge gap is codified in system configuration.
* **Submodule immutability:** The orchestrator enforces write-protection for the framework submodule, restricting mutations to host project files and `.agent/` state directories.
* **Framework health checks:** The `MaintenanceAgent` executes once per run to compare local and upstream versions, issuing `human_gap` notices without blocking unless compatibility is at risk.
* **Planned change lifecycle:** Each ActionPlanningAgent run supersedes prior bundles, increments `planned_change_version`, and records provenance so downstream agents can detect stale plans before applying fixes.
* **Manual intervention resets:** After a human resumes execution from a pause recorded by `SafetyApprovalAgent`, reset loop counters and retry budgets for affected agents while retaining historical audit logs.
* **Exponential backoff:** Infra-related retries use exponential backoff (`base=15s`, `factor=2`, `max=5m`) before escalation to human review; product errors requeue only when remediation steps are identified.
* **Circuit breakers:** If three consecutive infra errors occur within a five-minute window for the same node, trigger a breaker that pauses the workflow and alerts operators via `SafetyApprovalAgent`.

### 4.4 State & Reconciliation

* Versioned `WorkflowState`: `v{n}` with `parent` pointer.
* `ChangeSet` merge policy: 3-way merge; conflicts recorded as findings (`merge_conflict`).
* Generated artifact updates (scenario catalogs, fixtures, docs) append/replace by id with audit trail.

### 4.5 Error Handling

* All agent errors include stdout/stderr context through the shared `exec.py` instrumentation.
* Classify as `infra_error` vs `product_error`; infra errors trigger standardized exponential backoff before halting or escalating.
* On crash, persist queue + state to resume.
* LLM session health checks: monitor token usage, latency, and response validity; on timeout or suspected hallucination, fall back to deterministic prompts or alternate provider according to configured policy.
* Partial rollback: when CodeGeneration applies an invalid patch detected by downstream agents, automatically revert the affected `ChangeSet` segment via the Repo Adapter before retrying.
* Manual escalation thresholds: exceeding circuit breaker limits or repeated `FixPlanReview` rejections escalates to `SafetyApprovalAgent` for human input and approval logging prior to resumption.

### 4.6 Manual Intervention & Concurrency

* **Pause / Inspect / Resume:** Any agent (typically `SafetyApprovalAgent`, `IntegrationAgent`, or `MaintenanceAgent`) may pause execution by emitting a `HumanGap` or `approval_blocked` finding. The orchestrator records the pause reason, captures a snapshot of `WorkflowState`, and prevents queue progression until an operator records a resolution via the CLI or configuration hooks.
* **Approval logging:** Every manual resume requires referencing the associated `ApprovalDecision` and operator identity; the log is appended to `.agent/state.json` and mirrored to the audit trail.
* **Reset semantics:** When execution resumes, per-agent loop counters and retry budgets reset, while iteration ids continue monotonically so auditors can trace progress.
* **Concurrent workflows:** The orchestrator locks the `.agent/` directory and target repo workspace per run to prevent concurrent mutation. Multi-branch runs use a namespace key (`project_id` + branch + workflow id); attempts to start overlapping runs in the same namespace are rejected unless explicitly overridden by an operator via the CLI with `--force-concurrency`, which enforces read-only mode for the secondary run.
* **Resource contention:** Shared resources (build caches, documentation workspace) employ advisory locks; long-running tasks must renew leases every 60 seconds or release them for other workflows.

### 4.7 State Governance & Knowledge Hygiene

* **Retention windows:** Persist full `WorkflowState` snapshots for 30 days, then compress to redacted summaries that retain findings, approvals, and metrics but omit secrets or large artifacts. Operators may override retention via policy packs stored in `projectProfile.configHooks`.
* **Access controls:** Restrict `.agent/state.json`, diff bundles, and cached artifacts to the agent runtime account; human access requires read-only audit tooling that redacts sensitive payloads.
* **Knowledge validation:** Each knowledge artifact or lessons catalog entry carries a signature, hash, timestamp, and approver. MaintenanceAgent blocks ingestion for entries that fail validation and emits `human_gap` findings until updated.
* **Refresh cadence:** MaintenanceAgent enforces configurable refresh intervals (default 14 days) for knowledge bases; stale entries trigger automated re-index jobs and require human approval before reuse.
* **Context retrieval:** Agents access knowledge through a bounded retrieval API that limits per-call token contributions and de-duplicates stale entries. The orchestrator enforces a global per-run token budget and halts workflows when cumulative usage reaches 95% of the provider limit to prevent Codex session context eviction.
* **Scrubbing:** Prior to persistence, pipelines scrub PII, credentials, and tenant-specific secrets using configurable regex/entropy detectors. Suspected spills immediately trigger an escalation to `SafetyApprovalAgent` and the security response playbook.

---

## 5) Data Contracts (Python)

```python
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


class Severity(str, Enum):
    INFO = "info"
    MINOR = "minor"
    MAJOR = "major"
    CRITICAL = "critical"


class FindingType(str, Enum):
    REFACTOR = "refactor"
    TEST_FAILURE = "test_failure"
    MISSING_TESTS = "missing_tests"
    FLAKY = "flaky"
    TEST_INFRA_GAP = "test_infra_gap"
    DOC_GAP = "doc_gap"  # documentation automation or parity issue
    A11Y = "a11y"
    USABILITY = "usability"
    PERF_REGRESSION = "perf_regression"
    BUDGET_VIOLATION = "budget_violation"
    LINT = "lint"
    LICENSE = "license"
    VULN = "vuln"
    MERGE_CONFLICT = "merge_conflict"
    SCOPE_MISMATCH = "scope_mismatch"
    ACCEPTANCE_NOT_MET = "acceptance_not_met"
    HUMAN_GAP = "human_gap"
    MAINTENANCE_NOTICE = "maintenance_notice"
    FIXPLAN_POLICY = "fixplan_policy"
    FIXPLAN_INVALID = "fixplan_invalid"
    SAFETY_VIOLATION = "safety_violation"
    APPROVAL_BLOCKED = "approval_blocked"


@dataclass
class Finding:
    id: str
    type: FindingType
    severity: Severity
    summary: str
    details: Optional[str] = None
    files: List[str] = field(default_factory=list)
    suggested_change: Optional[str] = None  # unified diff or instruction
    metadata: Dict[str, object] = field(default_factory=dict)


@dataclass
class FixPlanStep:
    description: str
    kind: str  # 'patch'|'codemod'|'config'|'content'|'package'
    target: str
    payload: Optional[str] = None


@dataclass
class FixPlan:
    id: str
    findings: List[str]
    steps: List[FixPlanStep]


@dataclass
class FixPlanReviewReport:
    status: str  # 'approved'|'rejected'|'needs_human'
    sanitized_fix_plan_id: str
    reviewer_agent: str
    notes: Optional[str] = None
    escalated_to_safety: bool = False


@dataclass
class ApprovalDecision:
    id: str
    risk_level: str  # 'low'|'medium'|'high'
    status: str  # 'approved'|'approved_with_human_review'|'rejected'
    approver: Optional[str] = None
    timestamp: str = ""
    notes: Optional[str] = None


@dataclass
class ScenarioDefinition:
    id: str
    title: str
    file_path: str
    driver: str  # e.g., 'playwright', 'cypress', 'vitest', 'custom'
    snippet: Optional[str] = None
    status: str = "active"  # 'active'|'skip'|'quarantine'


@dataclass
class PlannedChange:
    id: str
    files: List[str] = field(default_factory=list)
    rationale: str = ""
    validation: List[str] = field(default_factory=list)
    doc_notes: List[str] = field(default_factory=list)
    related_backend: List[str] = field(default_factory=list)
    suggested_commit_message: str = ""
    doc_commands: List[str] = field(default_factory=list)


@dataclass
class MaintenanceReport:
    framework_version: str
    latest_available_version: Optional[str] = None
    status: str = "ok"  # 'ok'|'update_available'|'action_required'
    actions: List[str] = field(default_factory=list)
    doc_automation_summary: Dict[str, str] = field(default_factory=dict)
    knowledge_catalog_hash: Optional[str] = None
    issues: List[str] = field(default_factory=list)


@dataclass
class HumanGap:
    id: str
    summary: str
    blocking_agent: str
    requested_by: str
    resolution_hint: str
    resolved: bool = False


@dataclass
class Reports:
    maintenance: Optional[MaintenanceReport] = None
    refactor: Optional["RefactorReport"] = None
    test: Optional["TestReport"] = None
    ux: Optional["UXReport"] = None
    perf: Optional["PerfReport"] = None
    polish: Optional["PolishReport"] = None
    final: Optional["FinalReport"] = None
    fixplan_review: Optional[FixPlanReviewReport] = None
    safety: Optional[ApprovalDecision] = None


@dataclass
class WorkflowState:
    version: int
    project_id: str
    project_profile: Dict[str, object]
    knowledge_artifacts: List[str] = field(default_factory=list)  # hashed entries from knowledge workspace
    lessons_catalog_path: Optional[str] = None  # root of lessons log mirrored by bootstrapper
    spec: Optional["ProductSpec"] = None
    plan: Optional["TechPlan"] = None
    perf_budget: Optional["PerfBudget"] = None
    change_set: Optional["ChangeSet"] = None
    scenario_catalog: List[ScenarioDefinition] = field(default_factory=list)
    planned_changes: List[PlannedChange] = field(default_factory=list)
    planned_change_version: int = 0
    reports: Reports = field(default_factory=Reports)
    findings: List[Finding] = field(default_factory=list)
    human_gaps: List[HumanGap] = field(default_factory=list)
    iteration: int = 0
    approvals: List[ApprovalDecision] = field(default_factory=list)
```

---

## 6) Orchestration Graph (Logical)

```
maintenance → intake → [prompt_improver] → action_planning → specification → architecture → [fixplan_review] → code_generation → critique_refactor → testing → uiux_enhancement → performance → polish → safety_approval → integration

Loopbacks (conditional):
critique_refactor ↺ code_generation ↻ critique_refactor
└→ testing ↺ code_generation ↻ testing
        └→ uiux_enhancement ↺ code_generation ↻ uiux_enhancement
                └→ performance ↺ code_generation ↻ performance
                        └→ polish ↺ code_generation ↻ polish
                                └→ safety_approval ↺ (code_generation | architecture | action_planning) ↻ safety_approval
                                        └→ integration ↺ (code_generation | specification | architecture | action_planning) ↻ integration
```

*Square brackets denote optional or conditional stages. `PromptImproverExpanderAgent` runs only when prompt expansion is enabled, `FixPlanReviewAgent` is inserted whenever a `FixPlan` is queued ahead of `CodeGenerationAgent`, and `SafetyApprovalAgent` gates release before `IntegrationAgent` finalizes the run.*

---

## 7) Build, Test, and Tooling

* **Build:** Use the commands registered by the Bootstrapper in `projectProfile.buildCommands`. These commands are stack-specific (examples: `npm run build`, `poetry run pytest`, `cargo test`, `bazel build //...`) and are invoked uniformly by CodeGeneration, Testing, and Integration regardless of language.
* **Performance sweeps:** Execute the runners enumerated in `PerfBudget.tooling` (e.g., Lighthouse, k6, Gatling, JMH, Locust). Agents treat these as interchangeable modules so any project—front-end, services, data pipelines—can plug in its preferred profiler before results flow into `PerfReport`.
* **Tests:** The TestingAgent composes the full stack defined in `projectProfile.testingStack`, scaffolds missing frameworks, and quarantines flaky scenarios consistently across drivers. Planned change bundles hint which validation commands or test suites (unit, integration, load, hardware-in-the-loop) to emphasize.
* **Documentation automation:** Optional scripts (e.g., API doc regenerators, UI snapshot diff tools) can be registered so Testing and Polish invoke them automatically, writing outputs into the dedicated documentation workspace (mirroring the host tree) and capturing results in `MaintenanceReport`.
* **Configuration hooks:** Project-specific overrides, secrets, workflow templates, guardrail prompts, documentation generators, hardware simulators, and custom scripts are surfaced via `projectProfile.configHooks` and stored outside the submodule (e.g., `.agent/config.json`, host-managed env files). Hooks may declare domain-specific agents, doc-generation pipelines (command name, working directory inside the documentation workspace, expected outputs, failure severity → `doc_gap` or `maintenance_notice`), and policy packs that ActionPlanningAgent and MaintenanceAgent consume.

**Gates (defaults)**

* Quality coverage ≥ **0.90** for the primary coverage metric (lines, branches, or domain-equivalent KPI recorded in `projectProfile.qualityMetrics`).
* No critical automation failures; flakies quarantined only if severity ≤ minor and documented.
* Perf metrics ≤ budget; regressions disallowed beyond tolerance bands declared in `PerfBudget`.
* UX or human-factor issues = 0 at severity ≥ minor (across accessibility, usability, ergonomics).
* Lint/licensing/security: zero errors across all active scanners registered in `projectProfile.policyChecks`.

---

## 8) CI/CD

* Extend CI/CD workflows (any orchestrator: GitHub Actions, GitLab, Jenkins, Buildkite, Azure DevOps, self-hosted) to persist `.agent/state.json` and artifacts across matrix jobs so runs can resume from checkpoints.
* Upload automation artifacts on failure (e.g., UI recordings, perf traces, telemetry packets, compliance reports) driven by the active frameworks.
* Add a job that enforces **no uncommitted changes** post run (idempotency check) regardless of VCS; changes must be confined to the planned change set.
* Schedule an **Agent Framework Health** job that runs the `MaintenanceAgent` probe in CI and fails with upgrade instructions when the submodule lags beyond the allowed threshold.
* Wire doc-generation commands into CI so `doc_gap` findings fail the pipeline when documentation parity is broken or automation scripts crash (applies to code, hardware specs, data schemas, SOPs, etc.).
* Optionally add a “Final Verification” stage that mirrors IntegrationAgent’s final-testing trigger (smoke vs full regression) before declaring the workflow green; the stage adapts to the project stack via `projectProfile.testingStack`.

---

## 9) Observability & Logs

* Structured JSON logs per node: start/end, inputs hash, outputs summary, findings count (identical schema across programming languages and runtime environments).
* `--write-artifacts` now writes `final-artifacts.json` with aggregated reports and the full findings ledger.
* Diff summary file per CodeGen pass (`.agent/diffs/iter-XX.patch`) regardless of whether underlying assets are code, infrastructure-as-code, data pipelines, or documentation.
* `MaintenanceReport` entries capture version drift checks, knowledge-catalog status, documentation automation outcomes, and recommended update commands for downstream consumers.
* KPI instrumentation: collect task success rate, average iterations-to-green, tool failure frequency, approval latency, coverage delta, and any domain metrics registered in `projectProfile.observability`. Publish via OpenTelemetry (or equivalent) exporters to dashboards with alert thresholds.
* Continuous evaluation pipeline: replay curated benchmarks on a schedule, compare against historical baselines, and surface drift scores to MaintenanceAgent and IntegrationAgent; benchmarks can include software regressions, hardware simulations, or data-quality suites.
* `FinalReport.metrics` now includes trend deltas and letter grades (A–D) for quality, velocity, and safety, plus optional domain scores supplied by project-specific evaluators.
* **Handoff summaries:** Every time an agent yields control (either by completing successfully, emitting findings, or triggering a loopback), it **MUST** append a structured entry to `./.agent/logs/handoff.jsonl` (JSON Lines). Entries include agent id, iteration id, elapsed time, files touched, findings summary, invoked tools, downstream target(s), and status. The Orchestrator ensures atomic writes and backfills missing entries on crash recovery.
* **Run dashboard:** The agent runtime emits a `dashboard.html` file under `./.agent/dashboards/<workflow-id>/dashboard.html`. At the start of each new task or feature implementation, prior dashboard data **MUST** be cleared. If the system executes multiple runs to complete the task, the dashboard **MUST** surface per-run tabs (e.g., **Run 1**, **Run 2**) containing the full record for each iteration. Upon completion, the finalized dashboard view **MUST** be archived into the Lessons Learned workspace for durable reference and linked alongside past runs in the knowledge catalog, irrespective of the tech stack.

---

## 10) Safety & Governance

* **Safety policy:** Maintain an allowlist/denylist of actions (e.g., schema migrations, production deployments, bulk data deletion). High-impact changes require explicit human approval captured by `SafetyApprovalAgent`.
* **Approval matrix:** `SafetyApprovalAgent` evaluates risk levels (low/medium/high). High-risk steps pause execution until a human operator signs off; medium risk may proceed with recorded justification; low risk auto-approves when policy criteria pass.
* **Prompt sanitization:** Inputs from Jira, chat, or tools are scrubbed (HTML stripping, allowlisted commands, profanity filters). Suspicious tokens trigger a red-team probe before inclusion in prompts.
* **Secret handling:** Secrets are injected at runtime via host-managed vaults, never persisted to `.agent/`. SafetyApprovalAgent verifies redaction in logs, diffs, and artifacts.
* **Adversarial review:** Optional `RedTeamCritic` mode runs adversarial prompts against planner and tool-selection agents to detect prompt-injection or exfiltration attempts. Findings flow through FixPlanReview and SafetyApprovalAgent before execution resumes.
* **Human fail-safe:** Attempts to push to protected branches, modify compliance-controlled directories, or touch regulated data halt the workflow and require human override recorded in the approval log.

---

## 11) Security & Compliance

* License allow/deny enforcement and SPDX validation are executed by Polish using the scanners declared in `projectProfile.policyChecks.licenses`, regardless of package ecosystem.
* Software bill of materials (SBOM) generation leverages the tool recorded in `projectProfile.policyChecks.sbom` (e.g., Syft, Trivy, Maven plugins). Generated manifests are attached to `PolishReport`.
* Threat modeling captured in `TechPlan` must be revisited pre-ship, with ArchitecturePlanningAgent and SafetyApprovalAgent ensuring the mitigations remain valid for the project’s domain (application, data, hardware, etc.).

---

## 12) Control Surfaces & Configuration

### 12.1 Codex-Conducted Sessions

* **Primary interaction:** End users initiate workflows by launching a Codex session (e.g., “You are Codex operating inside the `<project>` workspace with the autonomous agent framework installed. Orchestrate the system to deliver the requested outcome while honoring safety gates.”). The framework **MUST** fully support Codex as the orchestration conductor so humans remain in review/approval mode rather than direct operations.
* **Programmatic control surface:** The agent system **MUST** expose a stable programmatic interface (CLI, RPC endpoint, or equivalent) that Codex can call to start runs, poll status, refresh plugins, and resume paused workflows. This surface **MUST NOT** require bespoke integration per session.
* **Transcripts & dashboards:** Codex sessions **SHOULD** surface the structured handoff logs (`handoff.jsonl`) and per-run dashboards (`./.agent/dashboards/<run-id>/dashboard.html`) to provide auditors with a clear view of agent behavior without parsing raw terminal output.
* **Escape hatch:** A documented CLI or API **MUST** remain available for automation pipelines, CI jobs, or expert users who prefer to operate outside Codex-guided flows.

### 12.2 CLI Interface

```
python -m agent_system.cli run \
  --project <project-id> \
  --write-artifacts artifacts.json \
  --max-iterations 30 \
  --per-node-retries 5 \
  --no-progress-breaker 2
```

* `--resume` to continue from last `.agent/state.json`.
* `--since` git ref to scope analysis.
* `--config-hooks` (optional) to specify additional configuration modules outside the submodule if auto-discovery is insufficient.

---

## 13) Extensibility & Agent SDK

* **Agent SDK:** Provide a Python interface (`AgentPlugin` abstract base) defining `capabilities()`, `preconditions(state)`, `invoke(state, tools)`, and `produces()` contracts. Third-party agents implement this interface in host repositories without modifying the submodule.
* **Discovery mechanism:** Bootstrapper scans `projectProfile.configHooks.agentModules` for entry points. Discovered agents register metadata (id, version, risk class, required tools). SafetyApprovalAgent validates risk classes before they enter the workflow queue.
* **Lifecycle hooks:** Agents may declare `on_register`, `before_run`, and `after_run` hooks for initialization/cleanup. The orchestrator enforces idempotency and isolation via per-agent sandboxes.
* **Workflow integration:** ActionPlanningAgent and the orchestrator consult agent metadata to decide insertion points based on declared capabilities (e.g., `capability="security_scan"`). LLM reasoning still selects which optional agents to activate per run, but the orchestrator guarantees deterministic invocation order once selected.
* **Versioning & migrations:** Data contracts (e.g., `Finding`, `FixPlan`, `WorkflowState`) follow semantic versioning (`MAJOR.MINOR.PATCH`). Migration scripts live in `.agent/migrations/` and are applied automatically when the framework detects schema drift; custom agents must ship migration handlers for their own state extensions.
* **Security posture:** New agents declare security posture (`read-only`, `write`, `networked`). SafetyApprovalAgent enforces policy (e.g., forbidding networked agents without human approval) before activation.
* **Testing harness:** Provide a plugin test kit allowing projects to simulate orchestrator interactions with their custom agents, ensuring they emit valid findings and respect retry/approval policies.

---

## 13.1) User-Provided Agents (Plugin Model)

### 13.1.1 Concepts

* **User-Provided Agent (UPA):** An agent defined outside the core framework that adheres to the system’s agent contract and is discovered programmatically at runtime.
* **Agent Registry:** Runtime catalog that merges core agents and validated UPAs for consumption by the orchestrator and LLM decision layer.
* **Agent Definition File:** Declarative metadata (YAML or JSON) describing a UPA’s identity, capabilities, schemas, permissions, and runtime entry point.

### 13.1.2 Requirements

1. The core framework **MUST NOT** require source-code changes to integrate a UPA.
2. UPAs **MUST** implement the same request/response contract defined by the Agent SDK or a compatible wrapper.
3. UPA definition files **MUST** reside outside the framework submodule (e.g., `./.agent/plugins/`, `./config/agents.d/`, or paths declared via `projectProfile.configHooks.agentModules`).
4. Discovery **MUST** be deterministic: given a configuration, the system finds the same set of UPAs on every run.
5. Invalid or unsafe agent definitions **MUST** be rejected without affecting core agents.

---

### 13.1.3 Agent Metadata Schema

Agent definition files **MUST** conform to the following schema (YAML shown; JSON equivalent permitted):

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `spec_version` | string | Yes | Semantic version of the plugin schema (e.g., `1.0`). |
| `name` | string | Yes | Globally unique identifier. `core.*` namespace is reserved for built-in agents. |
| `version` | string | Yes | Agent semantic version. |
| `description` | string | Yes | Human- and LLM-readable summary of the agent’s purpose. |
| `capabilities` | list[string] | Yes | High-level tasks or domains (e.g., `code.review`, `security.scan`). |
| `input_schema` | object | Yes | JSON Schema describing request payload expected by the agent. |
| `output_schema` | object | Yes | JSON Schema describing agent responses. |
| `constraints` | object | No | Rate limits, resource budgets, hazardous action guardrails. |
| `runtime` | object | Yes | Entry-point descriptor (e.g., module path, CLI command, RPC endpoint). |
| `required_permissions` | list[string] | No | Permissions needed (e.g., `filesystem.read`, `network.outbound`). |
| `safety_posture` | string | No | `read-only` \| `write` \| `networked` \| custom tiers. Defaults to `read-only`. |
| `tags` | list[string] | No | Arbitrary labels for discovery or filtering. |
| `owner` | string | No | Contact or team responsible for upkeep. |
| `documentation` | string | No | Path or URL to detailed agent docs. |

Metadata files **MUST** be UTF-8 encoded and end with `.agent.yaml`, `.agent.yml`, `.agent.json`, or another suffix declared in configuration.

#### Runtime Descriptor

The `runtime` object **MUST** include:

* `type` (e.g., `python_callable`, `http`, `cli`, `container`).
* `entrypoint` (module path, URL, command).
* Optional `environment` (key/value map) or `args`.
* Optional `timeout_seconds` (default inherited from system policy).

---

### 13.1.4 Discovery & Registration

1. **Search Paths:** On initialization, the Agent Registry reads search roots in the following precedence order:
   1. Paths declared via CLI flags (e.g., `--agent-path plugins/`).
   2. Entries under `projectProfile.configHooks.agentModules`.
   3. Default directories: `./.agent/plugins/` and `./config/agents.d/`.
2. **File Matching:** Registry scans recursively for files matching the approved suffix set. Symlinks are resolved once; cycles must be ignored.
3. **Parsing & Validation:** Each file is parsed, then validated:
   * `spec_version` **MUST** be supported (see Compatibility).
   * `name` **MUST** be unique; collisions with core agent names cause rejection unless namespaced (e.g., `custom.<name>`).
   * Schemas **MUST** be valid JSON Schema Draft 2020-12 (or configured baseline).
   * Required permission strings **MUST** be known to the runtime policy engine; unknown entries trigger rejection.
4. **Failure Handling:** Invalid definitions immediately pause workflow startup and surface a `maintenance_notice` finding with explicit diagnostics (e.g., “UPA `custom.accessibility_audit` is invalid: `input_schema` missing required field `issues`”). The operator is prompted to choose between (a) letting the agent system auto-correct the definition or (b) applying fixes manually.
   * **Auto-correct:** The system drafts a `FixPlan` that mutates only the agent metadata or supporting files, routes it through `FixPlanReview`, applies via `CodeGeneration`, then re-runs validation.
   * **Manual:** Execution remains paused (status `upa_validation_pending`) until the operator resumes the workflow after fixing the definition externally; the orchestrator replays validation before continuing.
5. **Registration:** Valid agents are added to the Agent Registry with:
   * Assigned `agent_id`.
   * Resolved capability map.
   * Security posture classification for SafetyApprovalAgent.
   * Prompt summary prepared for LLM integration.
6. **Caching:** The Registry **MAY** persist a checksum of loaded definitions to skip re-validation when unchanged.

---

### 13.1.5 LLM Integration

* The Agent Registry exposes a unified inventory to the LLM Session Manager. Inventories include each agent’s `name`, `description`, `capabilities`, `constraints`, safety posture, and usage synopsis.
* LLM prompts **MUST** be updated whenever the registry changes (initial load or manual refresh). The orchestrator injects a “tool list” system message summarizing core and user agents.
* Agent selection remains LLM-driven. The orchestrator **MUST NOT** hardcode routing to UPAs; instead it supplies metadata and defers to LLM reasoning.
* When the LLM selects a UPA:
  * Input payloads are validated against `input_schema` before invocation.
  * Outputs are validated against `output_schema`. Validation failures emit a `fixplan_invalid` finding attributed to the agent.
* SafetyApprovalAgent uses the `safety_posture` and `required_permissions` metadata to enforce approvals before high-risk invocations.

---

### 13.1.6 Validation, Conflicts, and Errors

* Duplicate `name` values:
  * If both refer to core and user agents, the user agent **MUST** be rejected with `approval_blocked` finding.
  * If duplicates exist among UPAs, the system **MUST** retain only the highest precedence definition (closest search path) and warn about the remainder.
* Schema validation failures **MUST** block agent registration and produce actionable diagnostics.
* Runtime resolution failures (e.g., missing entrypoint) **SHOULD** be detected during a sandboxed `on_register` probe; failures mark the agent `inactive` and emit a warning.
* Agents marked `inactive` remain in the registry but excluded from LLM prompts until resolved.

---

### 13.1.7 Security & Permissions

* Permissions declared by a UPA **MUST** be intersected with host policy. Requested permissions not granted result in the agent being flagged `pending_approval`.
* SafetyApprovalAgent:
  * Evaluates `safety_posture` and `required_permissions` before allowing execution.
  * May require human approval for `write` or `networked` agents.
* Runtime sandboxes **MUST** enforce resource constraints (CPU, memory, timeouts) specified in `constraints` or inherited defaults.
* Sensitive metadata (secrets, tokens) **MUST NOT** be embedded in definition files; use host-managed secret stores referenced through environment keys.

---

### 13.1.8 Versioning & Compatibility

* `spec_version` corresponds to the plugin schema version published with the framework.
* When encountering an unsupported `spec_version`, the system **MUST** mark the agent `incompatible` and log an upgrade recommendation.
* Agents **MAY** declare `min_framework_version` / `max_framework_version`. Mismatches produce `maintenance_notice` findings.
* Deprecation workflow:
  * Framework releases announce upcoming incompatible changes.
  * MaintenanceAgent aggregates UPA compatibility diagnostics in `MaintenanceReport`.

---

### 13.1.9 Refresh & Hot Reload

* Operator may trigger `python -m agent_system.cli agents refresh` (or equivalent) to rescan without restarting the orchestrator.
* Refresh **MUST**:
  * Re-run validation for all definition files.
  * Update the Agent Registry and LLM prompt with additions/removals.
  * Preserve runtime state for unchanged agents where possible.

---

### 13.1.10 Example Definition (YAML)

```yaml
spec_version: "1.0"
name: "custom.accessibility_audit"
version: "0.3.1"
description: >
  Performs focused WCAG 2.1 accessibility checks on changed UI components and
  returns actionable remediation guidance.
capabilities:
  - "ux.audit"
  - "a11y.validation"
input_schema:
  type: object
  required: ["component_paths"]
  properties:
    component_paths:
      type: array
      items:
        type: string
    severity_threshold:
      type: string
      enum: ["minor", "major", "critical"]
      default: "minor"
output_schema:
  type: object
  required: ["issues"]
  properties:
    issues:
      type: array
      items:
        type: object
        required: ["id", "severity", "summary"]
        properties:
          id:
            type: string
          severity:
            type: string
            enum: ["minor", "major", "critical"]
          summary:
            type: string
          remediation:
            type: string
constraints:
  max_invocations_per_run: 3
  max_execution_seconds: 120
runtime:
  type: "python_callable"
  entrypoint: "plugins.accessibility.agent:run"
  timeout_seconds: 180
required_permissions:
  - "filesystem.read"
  - "sandbox.ui_runner"
safety_posture: "read-only"
tags:
  - "user"
  - "a11y"
owner: "Design Systems Guild"
documentation: "./docs/custom-accessibility-agent.md"
```

**Discovery Example:** Place this file at `.agent/plugins/custom.accessibility_audit.agent.yaml`. During startup or refresh, the Agent Registry loads the file, validates schemas and permissions, registers the agent, and adds an entry to the LLM tool list like:

> `custom.accessibility_audit` – Performs focused WCAG 2.1 accessibility checks on changed UI components. Capabilities: `ux.audit`, `a11y.validation`. Constraints: max 3 invocations/run, 120s per call. Safety posture: read-only.

LLM decision-making then considers this agent when addressing findings related to accessibility.

---

## 14) Implementation Roadmap

1. **Deliver the bootstrapper & initialization CLI** so `python -m agent_system.cli run --project …` (or equivalent) harvests `projectProfile`, context indexes, knowledge mirrors, and configuration hooks immediately after the submodule is added.
2. **Establish data contracts** (`Finding`, `FixPlan`, `WorkflowState`, etc.) and ship a reusable `FixPlanner` utility that all agents rely on.
3. **Implement the Agent Registry with UPA validation** including the startup pause, operator prompt (auto-correct vs manual), and FixPlan-driven repair path for invalid user-provided agents.
4. **Implement the orchestrator** as a queue-based executor honoring the retry, loopback, and manual-intervention policies defined in Sections 4 and 6.
5. **Equip CodeGeneration** to consume `FixPlan`, merge `ChangeSet`, update scenario catalogs, documentation workspaces, and other generated artifacts idempotently.
6. **Instrument agents** (Maintenance through Integration) to emit structured findings, reports, and audit logs aligned with the shared data contracts.
7. **Build TestingAgent adapters** so stack-specific validation suites (unit, integration, perf, hardware-in-the-loop, doc automation) execute from the scenario catalog and `projectProfile.testingStack`.
8. **Harden persistence** for `.agent/state.json`, diff bundles, caches, and doc mirrors; configure CI hooks to reuse dependencies discovered during bootstrap.
9. **Introduce MaintenanceAgent** to monitor framework health, knowledge catalog freshness, and doc automation outputs, surfacing advisories into the workflow.
10. **Add adaptive planning loops** that correlate recurring findings with upstream spec or architecture adjustments to tighten the feedback cycle.
11. **Integrate a knowledge base** that captures successful playbooks, remediation steps, and testing stacks; ensure MaintenanceAgent verifies catalog hashes/timestamps and prompts rebuilds on drift.
12. **Extend IntegrationAgent for policy-aware deployment** by evaluating organizational SLAs, change windows, dependency graphs, and SafetyApproval outcomes before shipping.
13. **Augment observability** by streaming MaintenanceReport metrics, run dashboards, and agent KPIs into centralized telemetry backends for alerting and ROI tracking.
14. **Expand pluggable agent support** via configuration hooks and SDK tooling so domain-specific modules (security, localization, hardware verification, data compliance) integrate without modifying the core framework.

---

## 15) Milestones

* **M0 (Bootstrap Foundations):** Deliver initialization CLI, bootstrapper outputs (`projectProfile`, context index, knowledge mirrors), and the Agent Registry with UPA validation + auto-correct/manual pause flow.
* **M1 (Loopback MVP):** Ship the queue-based orchestrator, Maintenance → Intake → ActionPlanning → Specification → Architecture → CodeGeneration → Testing path, FixPlan/Review cycle, Testing loopbacks, and baseline SafetyApproval gating.
* **M2 (Broadened Agents):** Add Critique, UX, Performance, Polish stages with targeted loopbacks, scenario catalog support, and per-node retry tuning aligned with Section 4 policies.
* **M3 (Planning Feedback):** Enable Integration-initiated scope rebounds to Specification/Architecture, ActionPlanning re-syncs, and documentation workspace updates to keep downstream agents consistent.
* **M4 (LLM Assist & Observability):** Roll out LLM-aided FixPlanner/spec prompts, structured findings/report logs, handoff summaries, dashboards, and telemetry exports.
* **M5 (Hardening & Compliance):** Enforce flake quarantine rules, idempotency checks, SBOM/license/threat-model validation via Polish and SafetyApproval, and CI hooks for artifact persistence.
* **M6 (Intelligence Expansion):** Activate adaptive planning loops, knowledge-base synchronization, policy-aware deployment heuristics, and broaden the pluggable agent SDK for domain-specific modules.

---

## 16) Open Questions/Risks

* **Infinite loop risk:** mitigated by no-progress breaker, per-agent loop caps, and iteration limits.
* **Merge conflicts:** require codemod strategy or, if unavoidable, a recorded `HumanGap`.
* **Determinism vs LLM variability:** cache prompts + temperature 0; persist decisions.
* **Automation driver brittleness:** enforce canonical selectors and retry policy per driver; quarantine policy remains LLM-guided.
* **Knowledge gaps surfaced mid-run:** rely on the `HumanGap` ledger to capture missing context and feed it back into bootstrap configuration.

---

## 17) Appendix

### 17.1 Orchestrator Pseudocode

```python
while queue and iterations < max_iterations:
    node = queue.popleft()
    # Orchestrator calls the agent via LLM decision layer; LLM selects tools/agents as needed.
    result = run_node(node, state)
    persist_result(result, state)

    if result.findings and policy.allows(node, result):
        fix_plan = plan_fixes(result.findings, state)
        queue.appendleft(node)  # re-validate after fixes
        queue.appendleft(Node(id="code_generation", reason="fix", payload=fix_plan))  # LLM delegates patch application.
        queue.appendleft(Node(id="fixplan_review", payload=fix_plan))
        continue

    if not gate_passed(result, node):
        break  # non-fixable failure
```

### 17.2 Example `Finding` → `FixPlan`

* **Finding (emitted by TestingAgent via LLM-guided reasoning):** `a11y` severity `major`, "Button lacks accessible name", file `ui/components/board.py`.
* **FixPlan step (LLM-generated):** codemod → add accessible label helper; regression test ensures `get_by_role("button", name="Add card")` passes.

### 17.3 Scenario Catalog Example (maintained by CodeGenerationAgent)

```python
project_scenario_catalog: list[ScenarioDefinition] = [
    ScenarioDefinition(
        id="drag-ticket-between-lanes",
        title="Drag ticket between Kanban lanes",
        file_path="tests/e2e/test_drag_ticket_between_lanes.py",  # extensions vary per project
        driver="playwright",
        snippet="source_issue_id = 'ENG-178'  # ...",
        status="active",
    )
]
```

### 17.4 Reports Summary Schema (LLM-informed IntegrationAgent output)

```python
@dataclass
class FinalReport:
    accepted: bool
    reasons: list[str]
    metrics: dict[str, object]  # e.g., coverage %, perf budgets, counts, domain KPIs
    final_verification_run: Optional[str] = None  # 'smoke', 'full', or None
    final_verification_status: Optional[str] = None  # 'pass' | 'fail' | None
    trend_metrics: Dict[str, object] = field(default_factory=dict)
    quality_grade: Optional[str] = None  # 'A' - 'D'
    velocity_grade: Optional[str] = None
    safety_grade: Optional[str] = None
```

---

## 18) What’s New vs Current

* Dynamic loopbacks from **Critique**, **Testing**, **UX**, **Performance**, **Polish**, **Integration**, and **SafetyApproval** → **CodeGeneration**.
* Structured **Findings** and **FixPlan** contracts.
* Queue-based Orchestrator with policies and resumability.
* CodeGen updates both repo files and bundle artifacts idempotently.
* Optional LLM assistance where beneficial (spec expansion, fix planning).

**Result:** A self‑healing pipeline that iterates until it passes all gates—or stops safely with a complete ledger of unresolved issues and diffs.
