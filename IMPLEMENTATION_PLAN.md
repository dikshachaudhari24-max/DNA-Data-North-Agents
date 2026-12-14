# Part 3 Implementation Checklist

## Part 3A — Static perception
- [x] Preserved inventory/provenance and verified the production static diagnostic on `D:\QTAutoTest` (7 controls, complete).

## Part 3B — Runtime perception
- [x] Canonical project candidate authorization precedes inspection; executable and start identity are rechecked before and after.
- [x] Bounded control traversal (500), hierarchy depth (16), metadata (512 chars), and inspection deadline (6 seconds) report truncation/partial status.
- [x] Added authorization, identity, malformed data, and bounds tests; runtime diagnostic now requires project and PID.
- [ ] Live UIA remains externally unverified: the observed `QTAutoTest` PID had `MainWindowHandle=0` and was correctly excluded as a candidate.

## Part 3C — Unified context
- [x] Reproduced and corrected dynamic-text and parent-hierarchy failures; 13 dedicated tests pass.
- [x] Deterministic global candidate evaluation, conservative roles, evidence metadata, ambiguity accounting, and stable semantic fingerprints are covered.

## Part 3D — Relevance and token budgeting
- [x] Relevance is action/observation aware; exact labels and numeric identity outrank generic terms. Expected and live output values do not affect output identity selection.
- [x] Model requests use compact selector records with stable evidence refs, ambiguity links, exact-list token accounting, role coverage, missing evidence, and explicit insufficient-context status.
- [x] Dedicated tests cover competing labels, numeric names, dynamic values, compact records, ref resolution, small budgets, semantic completeness, ambiguity, multiple actions and multiple observations.

## Part 3E — Production Qwen
- [x] Production requirement analysis and proposal requests receive selected untrusted context; expected values remain sourced from requirements and proposals retain independent validation.
- [x] Added production-path tests and `scripts/verify_qwen_context.py`; actual Qwen requests carried the selected compact controls and response diagnostics retain parsed output plus validation outcome.
- [x] Native model diagnostic accepted REQ_2 (`pushButton_2`, `outputLabel`) and rejected REQ_1 because Qwen returned the visible label `Button 1` instead of selector `pushButton`; selector validation was preserved.

## Part 3F — Dashboard and LangGraph
- [x] Dashboard preview accepts an optional PID, authorizes it before read-only runtime collection, falls back to static-only context, exposes diagnostics, and revalidates context identity before execution.
- [x] LangGraph inspection propagates unified context; dashboard/orchestration tests cover propagation, stale context, project isolation, approval, and single-use execution.

## Verification
- [x] Requirement diagnostics selected `pushButton` + `outputLabel` for Button 1 and `pushButton_2` + `outputLabel` for Button 2. Each used 150–151 selected tokens against 768 available; semantic coverage was complete.
- [x] Qwen and native-context diagnostics used PID 15428, but runtime authorization reported no visible project candidate; `Get-Process` showed `MainWindowHandle=0`, so these runs used static evidence only.
- [x] Full regression: 293 passed, 1 deselected. The sole deselection is covered by `pyproject.toml`'s default `-m 'not real_qt'` marker filter.
- [x] Ruff, mypy, dashboard JavaScript syntax, PowerShell AST, and `git diff --check` passed. After the final dead-variable cleanup, Ruff and the 10 focused selector/production-request tests passed again.
- [x] Final acceptance review completed; Part 4 not started.
