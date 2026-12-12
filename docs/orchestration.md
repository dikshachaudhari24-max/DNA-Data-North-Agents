# DNA Orchestration

DNA uses a finite LangGraph `StateGraph` to sequence preflight, application inspection, planner routing, one requirement batch, and finalization. State is defined in `dna.orchestration.state.AgentState`. Graph construction sets a recursion limit of 12 and uses an in-memory saver for the active process. The process consumes LangGraph's `values` stream; node-generated `ProgressEvent` values are created only after their operations complete.

`select_planner` selects deterministic planning when every selected requirement has complete structured instructions and assertions. Otherwise, the existing requirement service and bounded local Model Gateway are used. The existing dependency scheduler, build cache, Qt test batching, assertion engine, and report service are reused.

The graph does not run each GUI operation as a separate model or MCP request. It delegates one planned requirement batch to the existing service. The service independently validates expected values and actual execution evidence. A functional failure is terminal functional evidence, not a planning correction request.

Each completed run may write a compact atomic JSON terminal checkpoint under `workspace_dir/agent_checkpoints`. Status verification recomputes source and requirement fingerprints and confirms oracle integrity. Active graph state is not durable after process exit, and there is intentionally no resume command that might replay an uncertain UI operation. MCP tool calls have operation-length read timeouts based on the existing model/build/test settings; a timed-out operation is recorded as unknown and is not retried. See [Phase 5 status](phase_05.md) for the open end-to-end blocker and verification results.
