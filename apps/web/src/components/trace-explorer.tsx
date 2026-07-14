"use client";

import { Fragment, useMemo, useState } from "react";
import { AlertTriangle, Box, BrainCircuit, ChevronDown, ChevronRight, Database, Wrench } from "lucide-react";
import type { EvalResult, Span, TraceDetail } from "@/lib/api";

function formatDuration(ns: number) {
  if (ns < 1_000_000) return `${Math.round(ns / 1_000)} μs`;
  if (ns < 1_000_000_000) return `${(ns / 1_000_000).toFixed(1)} ms`;
  return `${(ns / 1_000_000_000).toFixed(2)} s`;
}

function OperationIcon({ type }: { type: string }) {
  if (type.startsWith("model.")) return <BrainCircuit size={15} />;
  if (type === "tool.execute") return <Wrench size={15} />;
  if (type.startsWith("retrieval.")) return <Database size={15} />;
  return <Box size={15} />;
}

type Node = { span: Span; children: Node[]; orphan: boolean };

export function buildTree(spans: Span[]): Node[] {
  const nodes = new Map<string, Node>(
    spans.map((span) => [span.span_id, { span, children: [], orphan: false }]),
  );
  const roots: Node[] = [];
  for (const node of nodes.values()) {
    if (!node.span.parent_span_id) roots.push(node);
    else {
      const parent = nodes.get(node.span.parent_span_id);
      if (parent) parent.children.push(node);
      else { node.orphan = true; roots.push(node); }
    }
  }
  const sort = (items: Node[]) => items.sort((a, b) => a.span.start_time.localeCompare(b.span.start_time)).forEach((item) => sort(item.children));
  sort(roots);
  return roots;
}

function TreeNode({ node, depth, selected, onSelect, traceStart, traceDuration }: { node: Node; depth: number; selected?: string; onSelect: (span: Span) => void; traceStart: number; traceDuration: number }) {
  const [open, setOpen] = useState(true);
  const start = new Date(node.span.start_time).getTime();
  const width = Math.max(1.5, (node.span.duration_ns / 1_000_000 / traceDuration) * 100);
  const left = ((start - traceStart) / traceDuration) * 100;
  return <Fragment>
    <button className={`tree-row ${selected === node.span.span_id ? "selected" : ""}`} onClick={() => onSelect(node.span)}>
      <span className="tree-label" style={{ paddingLeft: `${12 + depth * 18}px` }}>
        <span onClick={(event) => { event.stopPropagation(); setOpen(!open); }}>{node.children.length ? (open ? <ChevronDown size={14} /> : <ChevronRight size={14} />) : <span className="tree-spacer" />}</span>
        <OperationIcon type={node.span.operation_type} /><span className="operation-name">{node.span.operation_name}</span>
        {node.orphan ? <span className="orphan">orphan</span> : null}
        {node.span.status === "error" ? <AlertTriangle size={14} className="danger" /> : null}
      </span>
      <span className="waterfall"><i style={{ left: `${left}%`, width: `${width}%` }} /><em>{formatDuration(node.span.duration_ns)}</em></span>
    </button>
    {open ? node.children.map((child) => <TreeNode key={child.span.span_id} node={child} depth={depth + 1} selected={selected} onSelect={onSelect} traceStart={traceStart} traceDuration={traceDuration} />) : null}
  </Fragment>;
}

function JsonBlock({ value }: { value: unknown }) {
  return <pre>{JSON.stringify(value, null, 2)}</pre>;
}

function EvalBadge({ result }: { result: EvalResult }) {
  return <div className={`eval-card eval-${result.label}`}><div><strong>{result.metric_name.replaceAll("_", " ")}</strong><span>{result.metric_version}</span></div><b>{result.label}</b><p>{result.explanation}</p>{result.evidence.length ? <small>Evidence: {result.evidence.map((item) => item.reference).join(", ")}</small> : null}</div>;
}

export function TraceExplorer({ detail }: { detail: TraceDetail }) {
  const [selected, setSelected] = useState<Span | undefined>(detail.trace.spans[0]);
  const tree = useMemo(() => buildTree(detail.trace.spans), [detail.trace.spans]);
  const traceStart = Math.min(...detail.trace.spans.map((span) => new Date(span.start_time).getTime()));
  const traceEnd = Math.max(...detail.trace.spans.map((span) => new Date(span.end_time).getTime()));
  const duration = Math.max(1, traceEnd - traceStart);
  return <div className="explorer-grid">
    <section className="trace-tree panel">
      <header><div><p className="eyebrow">Trace timeline</p><h3>{detail.trace.trace_id.slice(0, 18)}…</h3></div><span>{detail.trace.spans.length} spans · {formatDuration(duration * 1_000_000)}</span></header>
      <div className="tree-head"><span>Operation</span><span>Timeline</span></div>
      {tree.map((node) => <TreeNode key={node.span.span_id} node={node} depth={0} selected={selected?.span_id} onSelect={setSelected} traceStart={traceStart} traceDuration={duration} />)}
    </section>
    <aside className="span-detail panel">
      {selected ? <>
        <header><div><p className="eyebrow">{selected.operation_type}</p><h3>{selected.operation_name}</h3></div><span className={`status status-${selected.status}`}>{selected.status}</span></header>
        <dl><div><dt>Span ID</dt><dd>{selected.span_id}</dd></div><div><dt>Duration</dt><dd>{formatDuration(selected.duration_ns)}</dd></div>{selected.model?.model ? <div><dt>Model</dt><dd>{selected.model.provider} / {selected.model.model}</dd></div> : null}{selected.tool?.name ? <div><dt>Tool</dt><dd>{selected.tool.name}</dd></div> : null}</dl>
        {selected.error ? <section><h4>Error</h4><div className="error-box">{selected.error.type}<br />{selected.error.message}</div></section> : null}
        {selected.input.length ? <section><h4>Input</h4><JsonBlock value={selected.input} /></section> : null}
        {selected.output.length ? <section><h4>Output</h4><JsonBlock value={selected.output} /></section> : null}
        {selected.model ? <section><h4>Model details</h4><JsonBlock value={selected.model} /></section> : null}
        {selected.tool ? <section><h4>Tool details</h4><JsonBlock value={selected.tool} /></section> : null}
        {selected.retrieval ? <section><h4>Retrieval</h4><JsonBlock value={selected.retrieval} /></section> : null}
        {selected.memory ? <section><h4>Memory</h4><JsonBlock value={selected.memory} /></section> : null}
        {selected.token_usage ? <section><h4>Token usage</h4><JsonBlock value={selected.token_usage} /></section> : null}
        {selected.cost ? <section><h4>Reported cost</h4><JsonBlock value={selected.cost} /></section> : null}
        {selected.streaming ? <section><h4>Streaming / TTFT</h4><JsonBlock value={selected.streaming} /></section> : null}
        <section><h4>Attributes</h4><JsonBlock value={{ span: selected.attributes, resource: selected.resource_attributes }} /></section>
        {selected.object_references.length ? <section><h4>External content</h4><JsonBlock value={selected.object_references} /></section> : null}
        <section><h4>Schema provenance</h4><JsonBlock value={{ source_format: selected.source_format, source_schema_version: selected.source_schema_version, canonical_schema_version: selected.canonical_schema_version, redaction: selected.redaction }} /></section>
      </> : <p>Select a span.</p>}
    </aside>
    {detail.eval_results.length ? <section className="eval-results panel"><header><div><p className="eyebrow">Native evaluations</p><h3>Trace evidence</h3></div></header><div className="eval-grid">{detail.eval_results.map((result, index) => <EvalBadge key={`${result.metric_name}-${index}`} result={result} />)}</div></section> : null}
  </div>;
}
