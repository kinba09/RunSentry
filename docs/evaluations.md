# Native evaluations

An evaluation case records input, expected output/behavior, reference context, metadata, and provenance. Results record metric/version, score/label/pass state, confidence, evidence references, latency, token metadata, provider model, prompt version, and execution errors.

Built-in deterministic evaluators are:

- `tool_called`: expected tool name and positive minimum count.
- `no_tool_error`: rejects tool status, exception, or tool-result failures.
- `maximum_latency`: requires a case or policy threshold in milliseconds.
- `no_repeated_tool_call`: compares normalized names and canonical JSON arguments in trace or parent scope.

`task_completion` uses an OpenAI-compatible HTTP provider. Its default deployment target is local Ollama; hosted compatible endpoints require only base URL, model, and optional key changes. It requests strict JSON, retries invalid structured output according to policy, validates cited span IDs, and abstains when evidence is missing. Prompts, invalid outputs, and chain-of-thought are not stored.

Run `make eval` for the required deterministic gates. After `make demo` has installed the local model, run `make eval-judge` to add the optional evidence-linked task-completion result to the latest trace.
