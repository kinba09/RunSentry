"""Emit golden OTLP fixtures through a Collector with timestamps shifted to now."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from pathlib import Path

import grpc
import httpx
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2_grpc import TraceServiceStub


def shifted_fixture(name: str) -> bytes:
    path = Path(__file__).parents[1] / "tests" / "golden-traces" / f"{name}.otlp.pb"
    request = ExportTraceServiceRequest()
    request.ParseFromString(path.read_bytes())
    spans = [
        span
        for resource in request.resource_spans
        for scope in resource.scope_spans
        for span in scope.spans
    ]
    earliest = min(span.start_time_unix_nano for span in spans)
    target = int(datetime.now(UTC).timestamp() * 1_000_000_000)
    shift = target - earliest
    for span in spans:
        span.start_time_unix_nano += shift
        span.end_time_unix_nano += shift
        for attribute in span.attributes:
            if attribute.key == "gen_ai.response.first_token_time_unix_nano":
                attribute.value.int_value += shift
    return request.SerializeToString(deterministic=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--protocol", choices=("http", "grpc"), default="http")
    parser.add_argument("--endpoint")
    parser.add_argument("fixtures", nargs="+", default=["basic_chat"])
    args = parser.parse_args()
    if args.protocol == "grpc":
        endpoint = args.endpoint or "localhost:4317"
        with grpc.insecure_channel(endpoint) as channel:
            client = TraceServiceStub(channel)
            for fixture in args.fixtures:
                request = ExportTraceServiceRequest()
                request.ParseFromString(shifted_fixture(fixture))
                client.Export(request, timeout=30, wait_for_ready=True)
                print(f"emitted {fixture} over OTLP/gRPC")
        return

    endpoint = args.endpoint or "http://localhost:4318/v1/traces"
    with httpx.Client(timeout=30) as client:
        for fixture in args.fixtures:
            response = client.post(
                endpoint,
                content=shifted_fixture(fixture),
                headers={"Content-Type": "application/x-protobuf"},
            )
            response.raise_for_status()
            print(f"emitted {fixture} over OTLP/HTTP")


if __name__ == "__main__":
    main()
