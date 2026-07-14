"""Optional LangGraph example exporting standard OTel without a RunSentry SDK."""

from __future__ import annotations

import json
import os
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


class State(TypedDict):
    question: str
    tool_result: int
    answer: str


def main() -> None:
    provider = TracerProvider(
        resource=Resource.create({"service.name": "langgraph-example", "service.version": "0.1.0"})
    )
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(
                endpoint=os.environ.get(
                    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
                    "http://localhost:4318/v1/traces",
                )
            )
        )
    )
    trace.set_tracer_provider(provider)
    tracer = trace.get_tracer("runsentry.langgraph.example", "1.0.0")

    def calculate(state: State) -> dict[str, int]:
        with tracer.start_as_current_span("langgraph.calculator") as span:
            span.set_attribute("langgraph.node", "calculate")
            span.set_attribute("runsentry.operation.type", "tool.execute")
            span.set_attribute("gen_ai.tool.name", "calculator")
            span.set_attribute("gen_ai.tool.call.arguments", '{"left":37,"right":58}')
            result = 37 + 58
            span.set_attribute("gen_ai.tool.call.result", json.dumps({"value": result}))
            return {"tool_result": result}

    def answer(state: State) -> dict[str, str]:
        with tracer.start_as_current_span("langgraph.answer") as span:
            span.set_attribute("langgraph.node", "answer")
            span.set_attribute("runsentry.operation.type", "agent.invoke")
            result = f"The sum of 37 and 58 is {state['tool_result']}."
            span.set_attribute("output.value", result)
            return {"answer": result}

    graph = StateGraph(State)
    graph.add_node("calculate", calculate)
    graph.add_node("answer", answer)
    graph.add_edge(START, "calculate")
    graph.add_edge("calculate", "answer")
    graph.add_edge("answer", END)
    try:
        result = graph.compile().invoke(
            {
                "question": "Use the calculator to add 37 and 58.",
                "tool_result": 0,
                "answer": "",
            }
        )
        print(result["answer"])
    finally:
        provider.force_flush(timeout_millis=10_000)
        provider.shutdown()


if __name__ == "__main__":
    main()
