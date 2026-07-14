"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, AlertTriangle, BrainCircuit, CircleDollarSign, Clock3, Gauge, LogOut, RefreshCw, Search, ShieldCheck, Waypoints, Wrench } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, Auth } from "@/lib/api";
import { Login } from "@/components/login";
import { MetricCard } from "@/components/metric-card";
import { TraceExplorer } from "@/components/trace-explorer";

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const money = new Intl.NumberFormat("en", { style: "currency", currency: "USD", maximumFractionDigits: 4 });
const formatMs = (ns: number) => `${(ns / 1_000_000).toFixed(ns > 1_000_000_000 ? 0 : 1)} ms`;

export function RunSentryApp() {
  const queryClient = useQueryClient();
  const [auth, setAuth] = useState<Auth | null>(null);
  const [authError, setAuthError] = useState<string>();
  const [projectId, setProjectId] = useState("");
  const [environmentId, setEnvironmentId] = useState("");
  const [releaseId, setReleaseId] = useState("");
  const [traceId, setTraceId] = useState<string>();
  const [offset, setOffset] = useState(0);
  const [timeAnchor, setTimeAnchor] = useState(() => Date.now());
  const [hours, setHours] = useState("24");
  const [status, setStatus] = useState("");
  const [model, setModel] = useState("");
  const [tool, setTool] = useState("");

  useEffect(() => { api.me().then(setAuth).catch(() => undefined); }, []);
  const projects = useQuery({ queryKey: ["projects", auth?.user_id], queryFn: api.projects, enabled: Boolean(auth) });
  const activeProjectId = projectId || projects.data?.[0]?.id || "";
  const project = projects.data?.find((item) => item.id === activeProjectId);
  const filters = useMemo(() => {
    const result: Record<string, string> = {
      limit: "50",
      offset: String(offset),
      start_time: new Date(timeAnchor - Number(hours) * 3_600_000).toISOString(),
    };
    if (environmentId) result.environment_id = environmentId;
    if (releaseId) result.release_id = releaseId;
    if (status) result.status = status;
    if (model) result.model = model;
    if (tool) result.tool = tool;
    return result;
  }, [environmentId, releaseId, status, model, tool, hours, offset, timeAnchor]);
  const overview = useQuery({ queryKey: ["overview", activeProjectId, environmentId, hours], queryFn: () => api.overview(activeProjectId, environmentId || undefined, Number(hours)), enabled: Boolean(auth && activeProjectId), refetchInterval: 15_000 });
  const traces = useQuery({ queryKey: ["traces", activeProjectId, filters], queryFn: () => api.traces(activeProjectId, filters), enabled: Boolean(auth && activeProjectId), refetchInterval: 10_000 });
  const detail = useQuery({ queryKey: ["trace", activeProjectId, traceId], queryFn: () => api.trace(activeProjectId, traceId!), enabled: Boolean(auth && activeProjectId && traceId) });

  if (!auth) return <Login error={authError} onLogin={async (email, password) => { setAuthError(undefined); try { setAuth(await api.login(email, password)); } catch (error) { setAuthError(error instanceof Error ? error.message : "Login failed"); } }} />;
  const metrics = overview.data;
  const environment = project?.environments.find((item) => item.id === environmentId);
  const releases = environment?.releases ?? project?.environments.flatMap((item) => item.releases ?? []) ?? [];
  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><Activity size={21} /> RunSentry</div>
      <nav><button className="active"><Gauge size={17} />Overview</button><button><Waypoints size={17} />Traces</button><button><ShieldCheck size={17} />Evaluations</button></nav>
      <div className="sidebar-footer"><div className="avatar">{auth.email.slice(0, 1).toUpperCase()}</div><div><strong>{auth.email}</strong><span>{auth.role}</span></div><button aria-label="Sign out" onClick={async () => { await api.logout(auth.csrf_token); queryClient.clear(); setAuth(null); }}><LogOut size={16} /></button></div>
    </aside>
    <main className="workspace">
      <header className="topbar"><div><p className="eyebrow">Production intelligence</p><h1>Agent overview</h1></div><div className="context-selects"><select value={activeProjectId} onChange={(e) => { setProjectId(e.target.value); setEnvironmentId(""); setReleaseId(""); setTraceId(undefined); setOffset(0); }}>{projects.data?.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}</select><select value={environmentId} onChange={(e) => { setEnvironmentId(e.target.value); setReleaseId(""); setOffset(0); }}><option value="">All environments</option>{project?.environments.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}</select><select value={releaseId} onChange={(e) => { setReleaseId(e.target.value); setOffset(0); }}><option value="">All releases</option>{releases.map((item) => <option value={item.id} key={item.id}>{item.version}</option>)}</select><select value={hours} onChange={(e) => { setHours(e.target.value); setTimeAnchor(Date.now()); setOffset(0); }}><option value="1">Last hour</option><option value="24">Last 24 hours</option><option value="168">Last 7 days</option></select><button className="icon-button" aria-label="Refresh" onClick={() => { setTimeAnchor(Date.now()); queryClient.invalidateQueries(); }}><RefreshCw size={17} /></button></div></header>
      {overview.error ? <div className="banner danger"><AlertTriangle size={17} />{overview.error.message}</div> : null}
      <section className="metrics-grid">
        <MetricCard label="Sessions" value={compact.format(metrics?.sessions ?? 0)} detail={`${compact.format(metrics?.traces ?? 0)} traces`} icon={<Waypoints size={18} />} />
        <MetricCard label="Failed traces" value={compact.format(metrics?.failed_traces ?? 0)} detail={`${metrics?.tool_errors ?? 0} tool · ${metrics?.model_errors ?? 0} model errors`} icon={<AlertTriangle size={18} />} />
        <MetricCard label="P95 latency" value={formatMs(metrics?.p95_latency_ns ?? 0)} detail={`P50 ${formatMs(metrics?.p50_latency_ns ?? 0)} · TTFT ${formatMs(metrics?.p95_ttft_ns ?? 0)}`} icon={<Clock3 size={18} />} />
        <MetricCard label="Tokens" value={compact.format((metrics?.input_tokens ?? 0) + (metrics?.output_tokens ?? 0))} detail={`${compact.format(metrics?.input_tokens ?? 0)} in · ${compact.format(metrics?.output_tokens ?? 0)} out`} icon={<BrainCircuit size={18} />} />
        <MetricCard label="Reported cost" value={money.format(Number(metrics?.cost ?? 0))} detail="Telemetry supplied" icon={<CircleDollarSign size={18} />} />
      </section>
      <section className="trace-list panel">
        <header><div><p className="eyebrow">Live telemetry</p><h2>Recent traces</h2></div><div className="filters"><label><Search size={15} /><input placeholder="Model" value={model} onChange={(e) => { setModel(e.target.value); setOffset(0); }} /></label><input placeholder="Tool" value={tool} onChange={(e) => { setTool(e.target.value); setOffset(0); }} /><select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}><option value="">Any status</option><option value="error">Errors</option><option value="ok">OK</option></select></div></header>
        <div className="table-wrap"><table><thead><tr><th>Trace</th><th>Started</th><th>Spans</th><th>Model / tool</th><th>Tokens</th><th>Latency</th><th>Status</th></tr></thead><tbody>{traces.data?.items.map((trace) => <tr key={trace.trace_id} className={traceId === trace.trace_id ? "selected" : ""} onClick={() => setTraceId(trace.trace_id)}><td><code>{trace.trace_id.slice(0, 16)}</code><small>{trace.session_id.slice(0, 14)}</small></td><td>{new Date(trace.start_time).toLocaleString()}</td><td>{trace.span_count}</td><td>{trace.model ? <span><BrainCircuit size={14} />{trace.model}</span> : trace.tool ? <span><Wrench size={14} />{trace.tool}</span> : "—"}</td><td>{compact.format(trace.input_tokens + trace.output_tokens)}</td><td>{formatMs(trace.duration_ns)}</td><td><span className={`status ${trace.error_count ? "status-error" : "status-ok"}`}>{trace.error_count ? `${trace.error_count} errors` : "healthy"}</span></td></tr>)}</tbody></table>{traces.isLoading ? <p className="empty">Loading traces…</p> : null}{!traces.isLoading && !traces.data?.items.length ? <p className="empty">No telemetry matches these filters. Run <code>make demo</code> to create the first trace.</p> : null}</div>
        {traces.data && traces.data.total > traces.data.limit ? <footer className="pagination"><button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - traces.data.limit))}>Previous</button><span>{offset + 1}–{Math.min(offset + traces.data.items.length, traces.data.total)} of {traces.data.total}</span><button disabled={offset + traces.data.limit >= traces.data.total} onClick={() => setOffset(offset + traces.data.limit)}>Next</button></footer> : null}
      </section>
      {detail.isLoading ? <div className="panel empty">Reconstructing trace…</div> : null}
      {detail.error ? <div className="banner danger"><AlertTriangle size={17} />{detail.error.message}</div> : null}
      {detail.data ? <TraceExplorer detail={detail.data} /> : null}
    </main>
  </div>;
}
