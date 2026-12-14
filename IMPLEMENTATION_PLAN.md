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
- [x] Added deterministic relevance selection, ambiguity retention, compact evidence, configured token budgeting with 512-token request-overhead reserve, diagnostics, and dedicated tests.

## Part 3E — Production Qwen
- [x] Production requirement analysis and proposal requests receive selected untrusted context; expected values remain sourced from requirements and proposals retain independent validation.
- [x] Added production-path mocked tests and `scripts/verify_qwen_context.py`; actual Qwen calls completed and invalid selectors were rejected.

## Part 3F — Dashboard and LangGraph
- [x] Dashboard preview accepts an optional PID, authorizes it before read-only runtime collection, falls back to static-only context, exposes diagnostics, and revalidates context identity before execution.
- [x] LangGraph inspection propagates unified context; dashboard/orchestration tests cover propagation, stale context, project isolation, approval, and single-use execution.

## Verification
- [x] Static, unified, selection, and production Qwen diagnostics executed. Runtime diagnostic correctly refused the non-visible process.
- [x] Full regression: 287 passed, 1 deselected. Ruff, mypy, JavaScript syntax, PowerShell AST, and `git diff --check` passed.
- [x] Final acceptance review completed; Part 4 not started.
