# Local model configuration

DNA Phase 4 accepts only the local Ollama provider and the exact tag
`qwen3.5:4b-q4_K_M`. The repository environment used Ollama 0.40.21 and already had
`qwen3.5:4b` installed. Its API metadata identified Qwen 3.5, 4.2B parameters, and
Q4_K_M. The exact approved tag was made as a local alias with the same model digest;
the existing Gemma model was not removed and Ollama was not reinstalled.

Install the project dependencies in its virtual environment, then confirm the running
Ollama service and model:

```powershell
ollama --version
ollama list
ollama ps
python -m dna model status
python -m dna model test
```

If a compatible local tag already exists, inspect its details before creating an alias.
If it is absent, download only the exact approved tag with `ollama pull
qwen3.5:4b-q4_K_M`. Model installation needs internet access; inference uses loopback.
Do not run a second `ollama serve` while the existing service is active.

The default context is 2,048 tokens, maximum generated output 768 tokens, temperature
0.1, thinking off, timeout 180 seconds, concurrency one, one plan correction, and at
most three inference requests per batch. These settings are centrally configurable
through DNA-prefixed environment settings, with the provider and model pinned by
validation. The selected context is intentionally below the model's advertised maximum.

Example settings are in `.env.example`. Use `DNA_LLM_ENABLED=false` to disable model
planning. The CLI can inspect and test the model through `dna model status` and
`dna model test`.

The observed host had 16.64 GB RAM, about 1.17 GB available during measurement, an Intel
CPU identifier, and 14 logical processors. Ollama reported a CPU runner, 2,048 active
context tokens, and zero VRAM use. GPU inventory was inaccessible in the execution
environment, so a GPU's absence is not asserted. The SDK health check and structured
JSON inference completed locally. Generated plans for the temperature-conversion app
and a new greeting app executed successfully; the deliberately defective greeting app
failed against the protected oracle. The final regression had 127 passes, including
14 real Qt cases, at 85.10% coverage. See [phase_04.md](phase_04.md) for the results.
