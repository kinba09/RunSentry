import { describe, expect, it } from "vitest";
import { buildTree } from "./trace-explorer";
import type { Span } from "@/lib/api";

function span(id: string, parent: string | null): Span {
  const tenantId = "00000000-0000-0000-0000-000000000001";
  return {
    event_id: id,
    trace_id: "t",
    span_id: id,
    parent_span_id: parent,
    session_id: "t",
    organization_id: tenantId,
    project_id: tenantId,
    environment_id: tenantId,
    operation_type: "custom",
    operation_name: id,
    start_time: "2026-01-01T00:00:00Z",
    end_time: "2026-01-01T00:00:01Z",
    duration_ns: 1_000_000_000,
    status: "ok",
    input: [],
    output: [],
    source_format: "test",
    source_schema_version: "1",
    canonical_schema_version: "1.0.0",
    content_hashes: [],
    object_references: [],
    ingest_version: 1,
  };
}

describe("buildTree", () => {
  it("keeps missing parents as visible orphan roots", () => {
    const tree = buildTree([span("root", null), span("child", "root"), span("orphan", "missing")]);
    expect(tree).toHaveLength(2);
    expect(tree[0]?.children[0]?.span.span_id).toBe("child");
    expect(tree[1]?.orphan).toBe(true);
  });
});
