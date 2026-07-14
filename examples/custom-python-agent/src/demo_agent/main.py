from __future__ import annotations

import json
import os
import re
from pathlib import Path
from uuid import uuid4

import httpx
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode


def visible_model_text(text: str) -> str:
    """Remove provider-specific hidden-reasoning blocks before telemetry capture."""
    return re.sub(r"<think>[\s\S]*?</think>\s*", "", text, flags=re.IGNORECASE).strip()


def configure_tracing() -> tuple[trace.Tracer, TracerProvider]:
    provider = TracerProvider(
        resource=Resource.create(
            {
                "service.name": "runsentry-custom-python-example",
                "service.version": "0.1.0",
                "deployment.environment.name": "development",
            }
        )
    )
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    return trace.get_tracer("runsentry.example", "1.0.0"), provider


def call_model(tracer: trace.Tracer, messages: list[dict[str, str]], operation: str) -> str:
    base_url = os.environ.get("DEMO_MODEL_BASE_URL", "http://ollama:11434/v1").rstrip("/")
    model = os.environ.get("DEMO_MODEL", "qwen3:0.6b")
    with tracer.start_as_current_span("openai-compatible.chat") as span:
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.system", "openai-compatible")
        span.set_attribute("gen_ai.request.model", model)
        span.set_attribute("gen_ai.input.messages", json.dumps(messages))
        span.set_attribute("demo.stage", operation)
        try:
            response = httpx.post(
                f"{base_url}/chat/completions",
                json={"model": model, "messages": messages, "temperature": 0},
                timeout=120,
            )
            response.raise_for_status()
            body = response.json()
            text = visible_model_text(body["choices"][0]["message"]["content"])
            if not text:
                raise ValueError("model returned no visible response")
            usage = body.get("usage", {})
            span.set_attribute("gen_ai.response.model", body.get("model", model))
            span.set_attribute(
                "gen_ai.output.messages", json.dumps([{"role": "assistant", "content": text}])
            )
            span.set_attribute("gen_ai.usage.input_tokens", int(usage.get("prompt_tokens", 0)))
            span.set_attribute("gen_ai.usage.output_tokens", int(usage.get("completion_tokens", 0)))
            span.set_status(Status(StatusCode.OK))
            return text
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise


def calculator(operation: str, left: float, right: float) -> float:
    if operation == "add":
        return left + right
    if operation == "subtract":
        return left - right
    if operation == "multiply":
        return left * right
    if operation == "divide" and right != 0:
        return left / right
    raise ValueError("unsupported or invalid calculator operation")


def main() -> None:
    tracer, provider = configure_tracing()
    session_id = str(uuid4())
    question = "Use the calculator tool to add 37 and 58, then explain the result in one sentence."
    try:
        with tracer.start_as_current_span("demo-agent.run") as root:
            root.set_attribute("runsentry.operation.type", "agent.invoke")
            root.set_attribute("runsentry.session.id", session_id)
            root.set_attribute("input.value", question)
            knowledge_path = Path(__file__).resolve().parents[2] / "knowledge" / "calculator.md"
            with tracer.start_as_current_span("local-knowledge.search") as retrieval:
                retrieval.set_attribute("runsentry.operation.type", "retrieval.query")
                retrieval.set_attribute("retrieval.query", "calculator tool usage")
                context = knowledge_path.read_text()
                retrieval.set_attribute("retrieval.collection", "example-knowledge")
                retrieval.set_attribute("retrieval.result.count", 1)
                retrieval.set_attribute("output.value", context)
            plan = call_model(
                tracer,
                [
                    {
                        "role": "system",
                        "content": f"{context}\nReturn only JSON with operation, left, and right.",
                    },
                    {"role": "user", "content": question},
                ],
                "plan",
            )
            match = re.search(r"\{[\s\S]*?\}", plan)
            proposed = json.loads(match.group(0)) if match else {}
            operation = str(proposed.get("operation", "add"))
            left = float(proposed.get("left", 37))
            right = float(proposed.get("right", 58))
            arguments = {"operation": operation, "left": left, "right": right}
            with tracer.start_as_current_span("calculator.execute") as tool:
                tool.set_attribute("gen_ai.tool.name", "calculator")
                tool.set_attribute("gen_ai.tool.call.id", str(uuid4()))
                tool.set_attribute("gen_ai.tool.call.arguments", json.dumps(arguments))
                result = calculator(operation, left, right)
                tool.set_attribute("gen_ai.tool.call.result", json.dumps({"value": result}))
                tool.set_attribute("output.value", json.dumps({"value": result}))
                tool.set_status(Status(StatusCode.OK))
            answer = call_model(
                tracer,
                [
                    {
                        "role": "system",
                        "content": "Answer using the trusted calculator result. Be concise.",
                    },
                    {"role": "user", "content": question},
                    {"role": "tool", "content": json.dumps({"value": result})},
                ],
                "final",
            )
            root.set_attribute("output.value", answer)
            root.set_status(Status(StatusCode.OK))
            print(json.dumps({"session_id": session_id, "answer": answer}))
    finally:
        provider.force_flush(timeout_millis=10_000)
        provider.shutdown()


if __name__ == "__main__":
    main()
