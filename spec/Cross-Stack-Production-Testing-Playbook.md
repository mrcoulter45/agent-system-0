# Cross-Stack Production Testing Playbook

*A practical, agent-ready reference for production-grade testing across languages, frameworks, and infrastructure.*

**Purpose.** Provide a concise, actionable catalog of test types, tools, and CI gates that the agent framework can apply consistently to any repository—hardware, firmware, client, server, data, or DevOps.

**Audience.** Engineers, tech leads, and autonomous agents that need to plan, generate, execute, and enforce testing for production projects.

**Scope.** Covers common and required testing practices for:
Verilog/SystemVerilog, VHDL, SystemC/TLM-2.0, Chisel (Scala), SVA/PSL, Tcl (EDA), MATLAB/Simulink, ARM Assembly (AArch64/AArch32), Python, C/C++, Rust, Go, Java/Kotlin/Scala, C#/.NET, Objective-C/Swift, TypeScript/JavaScript/HTML/CSS (Angular/React/Next.js, etc.), DevOps (Bash, Jenkins, Groovy, Docker), PowerShell, Terraform (HCL), Nix, Kubernetes/Helm/Ansible, GLSL/HLSL/WGSL, OpenCL C/SYCL, SPIR-V, R, Julia, and Sail.

**How to use this playbook (for agents and humans).**

1. **Detect stack** → identify languages/frameworks (file globs, manifests).
2. **Select test types** → map to the “Core test types” + stack-specific sections.
3. **Generate plan** → produce a test plan with tools, commands, and coverage goals.
4. **Execute & gate** → run tests in CI; enforce lint/type/security/coverage thresholds.
5. **Iterate** → apply property/fuzz/mutation/perf where applicable; quarantine flakies; re-run.
6. **Report** → emit artifacts (logs, coverage, SBOM, benchmarking), and next-steps.

**Core principles.**

* **Production first:** prefer tests that prevent regressions and reduce MTTR.
* **Fast feedback:** unit → integration → e2e pyramid; keep critical paths under strict time budgets.
* **Defense in depth:** static analysis, type checks, fuzzing, security scans, and performance budgets.
* **Determinism & reproducibility:** hermetic builds, pinned toolchains, stable seeds.
* **Accessibility & quality:** include a11y and UX checks where applicable.

**CI/CD gates (defaults).**

* Lint/format/type checks: **must pass**
* Unit + integration suites: **must pass**
* Coverage targets: **≥ 80–90%** (tune per repo)
* Security: dependency & image scan + secrets check: **must pass**
* Performance smoke budgets defined and enforced
* Release checks: build, signing/provenance, SBOM generation

**Conventions.** Uses RFC-2119 keywords (**MUST**, **SHOULD**, **MAY**) to indicate requirement levels.

**Change control.**

* **Owner:** *<team or person>*
* **Version:** *v0.1 (draft)*
* **Last updated:** *<YYYY-MM-DD>*
* **Changelog:** *<link or section>*

# Core test types (apply to all stacks)

* **Unit tests** (fast, isolated)
* **Integration tests** (module/service boundaries)
* **End-to-end / system tests**
* **Property-based / randomized tests**
* **Fuzzing** (inputs, parsers, file/network/kernel boundaries)
* **Static analysis & linters** (+ formatters, type checks)
* **Security scans** (SAST/DAST/dep & license audits, secrets scanning)
* **Performance & load** (benchmarks, throughput/latency/SLOs)
* **Concurrency/race detection** (where applicable)
* **Code coverage** (statements/branches/functions/MC/DC where relevant)
* **Mutation testing** (test quality)
* **Snapshot / golden-file tests** (outputs, images, binaries)
* **Contract tests** (API/schema backward-compat)
* **Config/IaC/pipelines tests** (for DevOps stacks)
* **Determinism & reproducibility** (seed control, hermetic builds)
* **Release/packaging/install tests** (artifacts, installers, SBOM)
* **CI gates & flaky-test control** (quarantine, retries, timeouts)

---

# Language / stack specifics

## Verilog / SystemVerilog

* **Simulation testbenches** (UVM), **constrained-random**, **scoreboards**, **reference models**
* **Assertions** (SVA), **functional + code coverage** (toggle/branch/cond), **coverage closure**
* **Formal verification** (property/model checking), **equivalence checking** (RTL ↔ netlist)
* **Lint/CDC/RDC/DFT checks**, **power-aware/UPF sims**, **gate-level sims**, **timing sign-off**
* **Emulation/FPGA prototyping** (HWIL)

## VHDL

* **Unit & regression** (e.g., VUnit), **OSVVM** (constrained-random/coverage)
* **Assertions/PSL**, **lint/synthesis rule checks**, **co-sim** with SystemVerilog/C

## SystemVerilog Assertions (SVA) / PSL

* **Property suites** (safety/liveness), **assume/guarantee**, **coverage of properties**, bind into sims

## SystemC / TLM-2.0

* **Module/unit tests** (host test frameworks)
* **Protocol compliance** (TLM timing/ordering), **golden-trace diffs**
* **Performance validation** vs. architectural targets; **determinism** under concurrency

## Chisel (Scala)

* **chiseltest** + **treadle/Verilator** sims, **ScalaTest/ScalaCheck** (property-based)
* **FIRRTL lint/coverage**, **formal** (SymbiYosys) when possible, RTL equivalence after emission

## MATLAB / Simulink

* **MATLAB Unit Test**, **Simulink Test** (suites, test harnesses)
* **Model coverage**, **SIL/PIL**, **fixed-point & codegen validation**, standards compliance checks

## Tcl (EDA scripting)

* **tcltest** unit tests, **lint/style**, **idempotency & reentrancy** tests for flows

## Python

* **pytest/unittest**, **Hypothesis** (property-based)
* **ruff/flake8**, **black/isort**, **mypy** (typing)
* **coverage.py**, **pytest-benchmark**, **Atheris** (fuzz), **Bandit/pip-audit** (security)
* **tox/nox** (matrix), **packaging/install tests** (wheel/ABI)

## C / C++

* **gtest/Catch2/CTest**, **libFuzzer/AFL/OSSFuzz** (fuzz)
* **Sanitizers** (ASan/UBSan/TSan/MSan), **Valgrind**
* **clang-tidy/cppcheck**, **coverage (gcov/lcov/llvm-cov)**
* **JMH-style microbenchmarks** (or Google Benchmark)
* **ABI/API stability**, **static/dynamic linking matrix**, **PVS-Studio** (optional)

## Rust

* **cargo test** (unit/integration/doc tests), **proptest/quickcheck**
* **cargo-fuzz**, **criterion** (bench), **clippy/rustfmt**
* **tarpaulin/llvm-cov**, **Miri** (UB), **Loom** (concurrency), **Kani/Prusti** (verification)

## Go

* **go test** (table-driven), **benchmarks** (`testing.B`)
* **built-in fuzzing**, **race detector**, **pprof**
* **go vet/staticcheck**, **coverage**, **gomock/testify**

## Java / Kotlin

* **JUnit 5/TestNG**, **Mockito/MockK**, **Spring Boot test slices**
* **Pact** (contract), **WireMock/Testcontainers** (integration)
* **JaCoCo** (coverage), **PIT** (mutation), **JMH** (bench)
* **SpotBugs/PMD/Checkstyle**, **jcstress** (concurrency), **dep-check**

## Scala

* **ScalaTest/Specs2**, **ScalaCheck** (property-based)
* **scoverage**, **scalafmt**, **WartRemover**
* **Akka TestKit** (if actor-based), **Testcontainers**

## C# / .NET

* **xUnit/NUnit/MSTest**, **Moq/NSubstitute**
* **coverlet** (coverage), **Stryker.NET** (mutation)
* **BenchmarkDotNet**, **Roslyn analyzers**, **Security/dep scans**

## Objective-C / Swift

* **XCTest/XCUITest**, **Quick/Nimble** (BDD), **snapshot tests**
* **Instruments** (perf/memory), **SwiftLint/clang-analyzer**, **code coverage in Xcode**
* **App signing/build/install tests**, **UI accessibility tests**

## ARM Assembly (AArch64/AArch32)

* **Harnessed unit/integration tests** via C runners
* **Emulator-based** (QEMU) and **on-target** tests; **ABI/ABI-compat suites**
* **Golden output & perf counter** checks; **diff tests** on instruction traces

## TypeScript / JavaScript / HTML / CSS (incl. Angular/React/Next.js)

* **Unit** (Jest/Vitest), **component** (Testing Library, Vue Test Utils), **integration**
* **E2E** (Playwright)
* **ESLint**, **TypeScript type-checks**, **Prettier**
* **Lighthouse/WebPageTest** (perf), **axe-core** (a11y), **i18n checks**
* **Visual regression** (Percy/Chromatic/Loki)
* **Contract tests** (Pact), **API mocks**, **bundle size/regression**

**TestingAgent contract:** For any workflow targeting this stack, the TestingAgent must:

1. Scaffold and maintain an automated unit suite (Jest, Vitest, or Testing Library wrappers) that exercises timer logic, scoring increments, component state transitions, and any stack-specific helpers. Execute the suite via `npm test` (or `npx vitest run`) and record the PASS result, command, and timestamp inside `TEST_PLAN.md`.
2. Build a Playwright end-to-end suite (TypeScript preferred) plus `playwright.config.ts` that drives the browser through representative flows (e.g., start round, interact with UI, submit data to backend, verify leaderboard/offline fallbacks). Run `npx playwright test` and capture PASS evidence.
3. Ensure smoke/API scripts defined by the project (e.g., curl-based health checks) are also executed and passing.
4. Block handoff to downstream agents until every required suite (unit, Playwright, smoke) has been created, run, and reported as passing. If any test fails, re-open a FixPlan loopback rather than progressing.

## DevOps (bash, Jenkins, Groovy, Docker, etc.)

* **Shell**: `bats`, **shellcheck**, **shfmt**
* **Dockerfiles/images**: **Hadolint**, **Trivy/Grype** (vulns), **SBOM** (Syft), **cosign** (signing)
* **Pipelines**: Jenkins **Pipeline Unit** (Groovy), dry-runs, task-level unit tests
* **Infra smoke/health checks**, **k6/JMeter/Locust** (load), **chaos tests** (where applicable)
* **Policy-as-code** gates (OPA/Conftest)

## PowerShell

* **Pester**, **PSScriptAnalyzer**, **Secure-by-default** checks (execution policy, secrets)

## Terraform (HCL)

* **terraform validate/plan** gates, **tflint**, **checkov/terrascan**
* **OPA/Conftest** policies, **Terratest** (Go), **module version pinning** tests

## Nix

* **nix flake check**, **nixpkgs-review**
* **NixOS VM tests** (service bring-up), **reproducibility** verification

## Kubernetes manifests / Helm / Ansible

* **kubeconform/kube-linter/kubesec**, **helm lint**, **chart-testing**
* **Ansible**: **ansible-lint**, **Molecule**
* **e2e smoke** in ephemeral clusters, **policy** (OPA/Gatekeeper/Kyverno)

## GLSL / HLSL / WGSL (shaders)

* **Compiler/validator** (glslangValidator, dxc, wgsl validator)
* **SPIR-V** validation/optimization, **golden image** diffs across GPUs/backends
* **RenderDoc** trace/replay, **performance** & **compatibility** matrices

## OpenCL C / SYCL

* **Conformance suites**, **kernel unit tests** (CPU/SwiftShader-like backends)
* **Profiling** (VTune/Nsight/rocprof), **precision/num-stability** tests
* **Device portability** matrices (vendors, drivers)

## SPIR-V (IR)

* **spirv-val/spirv-opt** passes, **cross-compile** checks (SPIRV-Cross)
* **Capability & version** compliance, **pipeline integration tests**

## Ruby / Perl / Lua

* **Unit tests** (RSpec/Minitest; Test::More; busted/LuaUnit)
* **linters** (RuboCop; Perl::Critic; luacheck), **coverage**, **property-based** (where available)

## Go (already above), plus **DevOps Terratest** crossover

## R

* **testthat**, **lintr**, **R CMD check**
* **covr** (coverage), **microbenchmark** (perf), **reproducible envs** (renv)

## Julia

* **Test stdlib**, **BenchmarkTools**
* **Coverage**, **doctests**, **type-stability** checks, **Pkg** reproducibility

## Sail (ISA semantics/spec modeling)

* **Model unit tests**, **ISA litmus tests**, **equivalence** vs. reference specs
* **Proof/translation checks** (e.g., to Coq/Isabelle/Lem), **determinism** under small-step semantics

---

## CI/CD gating (recommended defaults)

* Lint/format/type-check must pass
* Unit + integration tests must pass with **≥ 80–90%** target coverage (tune per repo)
* Mutation score threshold (where feasible)
* Security: deps scan + secrets scan + container scan
* Performance smoke (budget thresholds)
* Release checks: build, SBOM, signing, provenance
* Flaky-test quarantine policy + retry limits
