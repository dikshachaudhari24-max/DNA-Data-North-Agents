# Local inference security policy

> For DNA 0.4 desktop testing use the [dashboard guide](dashboard.md) and [Qt Creator installer](qtcreator.md). The older CLI, build and Test IR details below describe development workflows. Desktop runs never stage sources or invoke a build.


## Application-level controls

- The only accepted provider is Ollama at exactly `http://127.0.0.1:11434`.
- The only accepted model identifier is `qwen3.5:4b-q4_K_M`.
- The SDK client disables environment proxy discovery and redirects.
- No external provider, cloud fallback, model tools, arbitrary shell, source edits, or
  oracle edits are available through the gateway.
- Context is assembled by Python from the selected, inspected project under canonical
  root checks. Model output can reference only discovered widget IDs and allowlisted
  actions; Python validates it before Test IR compilation.
- The model cannot submit expected values. Required assertion references and their
  values/operators/tolerances are constructed from the source requirement and compared
  with the protected oracle. The deterministic assertion engine produces verdicts.
- Original source and requirement fingerprints are checked by the established testing
  pipeline. Model output is not used to rewrite runtime observations or evidence.
- Common credential patterns and configured sensitive filename patterns are excluded
  or redacted from selectively retrieved context. Full prompts are not written to logs.

## Ollama server and network boundary

DNA's client is loopback-only and never selects a remote model or external inference
provider. The active TCP listener was observed on `127.0.0.1:11434` only. The running
server did not expose whether Ollama cloud is disabled, and its `OLLAMA_NO_CLOUD=1`
process setting could not be verified. Before an approved server
start/restart, set `OLLAMA_NO_CLOUD=1` in the Ollama server process environment and
keep `OLLAMA_HOST` bound to loopback. DNA does not restart or terminate the user's
running Ollama processes. Initial model download is a separate internet-requiring
operation.

These controls constrain DNA's application behavior; they do not create an OS sandbox.
The Qt build/test child process runs with the user's operating-system privileges. For
industrial deployment, use a restricted execution identity, filesystem ACLs, isolated
workspaces, OS-level process/container isolation, outbound network egress controls, and
organization-approved retention and access policies. Local inference by itself does
not establish compliance or eliminate prompt injection. Application files and model
responses remain untrusted data, and every executable action must pass deterministic
validation.
