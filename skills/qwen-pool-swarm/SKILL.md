---
name: qwen-pool-swarm
description: Plan, delegate, and verify substantial coding work across an explicitly consented heterogeneous Qwen Pool inference fleet and an independent T3/OpenCode orchestrator. Use for decomposable multi-worker projects, not unrelated conversations, single trivial edits, or unapproved sharing.
---

<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->

# Qwen Pool swarm orchestration

The parent is the decision-maker, not a bulk code generator. The inference fleet runs separate resident local models; it is not a distributed GPU for one model. Model aliases are generic. The parent may be a trusted local planning model on a separate approved endpoint (for example, a qualified larger local model), or another already-authorized orchestrator. Never load it onto a weak worker, modify GPU/runtime settings, spend paid tokens, or send project data elsewhere just because a lane is unavailable.

## Before dispatch

- Verify current project consent, owner worker lane grants, approved project token, and availability from the local pool. Never connect additional computers, grant SSH access, change firewall, or transfer a repository yourself. The project's folder label is scope acknowledgment, not filesystem enforcement. No private/credential material or unrelated project files in worker prompts. Workers see the text they process and their local runtime may log it.
- Identify the dependency DAG, freeze interfaces and acceptance checks before asking workers to implement. Determine critical path and independent necessary work. Do not subdivide small tasks merely to use all hardware.
- Use owner-qualified model capabilities and prior measured task correctness, not GPU class or raw tokens/s, to decide who may handle difficult work. A slower but accurate model can do mechanical work. A faster but unreliable model should not own unverified architectural decisions.

## Dispatch lanes, not machines

- **Bulk — qwenpool/bulk:** bounded deterministic functions, fixtures, data conversion, exhaustive repetitive test cases, parser tables, straightforward documentation from supplied facts. Give the complete exact contract, examples, files allowed and acceptance conditions; minimize independent reasoning. Set output budget. Dispatch necessary longer low-difficulty tasks early so weaker workers finish alongside critical work. Bulk prefers a suitable lower-capacity or bulk-only node; a mixed node can contribute if it is idle and no higher-priority compatible request is queued.
- **Interactive — qwenpool/auto:** ordinary short iterative requests; fastest compatible available node.
- **Critical — qwenpool/critical:** architecture-dependent, latency-sensitive, correctness-critical integration or genuinely difficult reasoning; only workers whose owners confirmed independent quality checks and enabled this lane. Fastest estimated finish among eligible resources. A short wait for a known faster finishing slot may beat immediately assigning a very slow node.
- **Explicit model only if justified:** qwenpool/ALIAS, qwenpool/bulk.ALIAS, qwenpool/critical.ALIAS. Do not pick physical PCs or bypass output/context/time/tool/reasoning/project grants. Default Auto alone cannot classify semantic difficulty; the parent supplies the lane.
- Queue priority is critical, then interactive, then bulk on compatible free capacity. Existing user jobs are never preempted. No artificial quota requiring every node to work. When a bulk task is irrelevant or projected late, do not wait for it at the end.

For each item, use the contract and forecast example in [references/dispatch-contract.md](references/dispatch-contract.md). Estimate useful completion time as queue/approval + prefill/TTFT + generation + independent verification + expected repair and integration. If delegated total cost or latency approaches simply doing the task with the parent, choose a better bounded task or do it with an approved stronger lane. A GPU rate does not measure implementation correctness.

## Use local coding harness deliberately

- T3/OpenCode's project-scoped qwenpool provider addresses the local caller gateway only. The parent endpoint is separate and can remain resident independently. Use the example provider configuration rather than rewriting global settings. Do not hardcode one model, worker identity or hardware configuration.
- Keep the logical OpenCode session for a related bounded work item when supported; hand it precise deltas and the frozen contract instead of re-sending unrelated history. Keep long-lived model runtimes resident. Reuse logical task context, not assumptions of physical-worker/KV-cache affinity: individual calls may route to different peers. Start a clean small-context session only when scope changes or stale context would harm correctness.
- Text-only Bulk may return patch/code proposals when tools are not verified; actual tool-enabled work uses a verified capability and T3/OpenCode supervised local permissions. The remote worker predicts tool calls; tools, file edits and independent tests run locally on the caller in the approved project. The local orchestrator applies/merges only verified output.

## Acceptance and stopping

Freeze requirements and independent tests before delegation. Verify every output against them, preserve originals and isolate edits. Do not accept self-written tests as the only quality evidence. Track actual elapsed time, useful accepted output, model/parent tokens, failures and repair cost. Prefer a parent/orchestrator configuration that decomposes correctly, delegates meaningful work, catches integration errors and completes verified projects, even if its raw generation rate is lower.

If worker is paused/offline, route only to an authorized eligible available model. If dispatch outcome is uncertain, stop automatic replay and check/cancel; do not duplicate an accepted job on another computer. A recorded failure may receive one bounded correction if it is cheaper than parent completion; otherwise escalate to the already-authorized stronger lane or finish locally. Never silently use an external provider, new account, or unrelated project token. Report a genuine blocker rather than waiting for speculative weak tasks.
