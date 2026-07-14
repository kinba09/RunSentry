CREATE TABLE IF NOT EXISTS canonical_spans (
  organization_id UUID,
  project_id UUID,
  environment_id UUID,
  release_id Nullable(UUID),
  event_id String,
  trace_id String,
  span_id String,
  parent_span_id String,
  session_id String,
  operation_type LowCardinality(String),
  operation_name String,
  start_time DateTime64(9, 'UTC'),
  end_time DateTime64(9, 'UTC'),
  duration_ns UInt64,
  status LowCardinality(String),
  model_provider LowCardinality(String),
  model_name LowCardinality(String),
  tool_name LowCardinality(String),
  input_tokens UInt64,
  output_tokens UInt64,
  cost_amount Decimal(38, 12),
  cost_currency LowCardinality(FixedString(3)),
  ttft_ns UInt64,
  span_json String CODEC(ZSTD(3)),
  ingest_version UInt64
) ENGINE = ReplacingMergeTree(ingest_version)
PARTITION BY toYYYYMM(start_time)
ORDER BY (organization_id, project_id, environment_id, event_id)
SETTINGS index_granularity = 8192;
-- statement-break
ALTER TABLE canonical_spans ADD INDEX IF NOT EXISTS idx_trace_id trace_id TYPE bloom_filter GRANULARITY 4;
-- statement-break
ALTER TABLE canonical_spans ADD INDEX IF NOT EXISTS idx_session_id session_id TYPE bloom_filter GRANULARITY 4;
-- statement-break
CREATE TABLE IF NOT EXISTS trace_summaries (
  organization_id UUID,
  project_id UUID,
  environment_id UUID,
  trace_id String,
  session_id String,
  start_time DateTime64(9, 'UTC'),
  end_time DateTime64(9, 'UTC'),
  duration_ns UInt64,
  span_count UInt64,
  error_count UInt64,
  input_tokens UInt64,
  output_tokens UInt64,
  version UInt64
) ENGINE = ReplacingMergeTree(version)
PARTITION BY toYYYYMM(start_time)
ORDER BY (organization_id, project_id, environment_id, trace_id);
-- statement-break
CREATE TABLE IF NOT EXISTS session_summaries (
  organization_id UUID,
  project_id UUID,
  environment_id UUID,
  session_id String,
  start_time DateTime64(9, 'UTC'),
  end_time DateTime64(9, 'UTC'),
  trace_count UInt64,
  error_count UInt64,
  version UInt64
) ENGINE = ReplacingMergeTree(version)
PARTITION BY toYYYYMM(start_time)
ORDER BY (organization_id, project_id, environment_id, session_id);
-- statement-break
CREATE TABLE IF NOT EXISTS eval_results (
  organization_id UUID,
  project_id UUID,
  environment_id UUID,
  trace_id String,
  eval_run_id UUID,
  result_id UUID,
  metric_name LowCardinality(String),
  metric_version LowCardinality(String),
  score Nullable(Float64),
  label LowCardinality(String),
  passed Nullable(Bool),
  confidence Nullable(Float64),
  result_json String CODEC(ZSTD(3)),
  created_at DateTime64(6, 'UTC'),
  version UInt64
) ENGINE = ReplacingMergeTree(version)
PARTITION BY toYYYYMM(created_at)
ORDER BY (organization_id, project_id, environment_id, trace_id, result_id);
-- statement-break
CREATE VIEW IF NOT EXISTS project_hourly_metrics AS
SELECT
  organization_id,
  project_id,
  environment_id,
  toStartOfHour(start_time) AS hour,
  uniqExact(session_id) AS sessions,
  uniqExact(trace_id) AS traces,
  countIf(status = 'error') AS errors,
  sum(input_tokens) AS input_tokens,
  sum(output_tokens) AS output_tokens,
  sum(cost_amount) AS cost,
  quantile(0.95)(duration_ns) AS p95_latency_ns
FROM canonical_spans FINAL
GROUP BY organization_id, project_id, environment_id, hour;
