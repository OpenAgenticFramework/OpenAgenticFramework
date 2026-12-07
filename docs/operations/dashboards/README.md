# Example operator dashboards

Three example Grafana dashboards for the run engine. They are a starting point: copy them, change
them, and set your own alert levels once you know what normal looks like on your install.

| File | Shows |
|---|---|
| [`runs.json`](runs.json) | Queue depth, the oldest queued run's wait, claim time, runs started and ended by state, outcome-unknown steps, open pending actions, run event latency and SSE subscribers. |
| [`runner-boxes.json`](runner-boxes.json) | Boxes running, box start time and result, lost and swept boxes, credential broker latency and refusals, proxied fetches. |
| [`platform-health.json`](platform-health.json) | HTTP time and 5xx share per service, internal calls, failed audit writes, dropped telemetry attributes, triggers, webhooks, watcher polls, file transfers, alerts and emails. |

Every query uses only the metric names in contract M13, section *Metric names*
([`M13-observability.md`](../../architecture/contracts/M13-observability.md)). CI checks this with
`python3 -I scripts/check_dashboards.py`.

## What they expect

The services export OpenTelemetry metrics. The dashboards read them from **Prometheus**, fed by an
**OpenTelemetry collector**. A minimal collector setup:

```yaml
receivers:
  otlp:
    protocols:
      grpc:
      http:
exporters:
  prometheus:
    endpoint: 0.0.0.0:8889
service:
  pipelines:
    metrics:
      receivers: [otlp]
      exporters: [prometheus]
```

Point Prometheus at the collector's port `8889`, and add that Prometheus to Grafana as a data
source.

The dashboards assume the collector's **default name translation**. If you change it, the queries
will find nothing. The default turns an M13 name into a Prometheus name like this:

| M13 name and kind | Prometheus name |
|---|---|
| `oaf.runs.queue_depth`, gauge | `oaf_runs_queue_depth` |
| `oaf.runs.queue_oldest_wait`, gauge in s | `oaf_runs_queue_oldest_wait_seconds` |
| `oaf.runs.ended`, counter | `oaf_runs_ended_total` |
| `oaf.boxes.start.duration`, histogram in ms | `oaf_boxes_start_duration_milliseconds_bucket`, `_sum`, `_count` |

Attributes become labels the same way: `oaf.status` is `oaf_status`, `oaf.module` is `oaf_module`.

## Import

1. In Grafana, open **Dashboards**, then **New**, then **Import**.
2. Upload one of the JSON files, or paste its text.
3. When asked for **Prometheus**, pick the data source from the step above.
4. Repeat for the other two files.

## Suggested alert levels

Starting points only. Watch your install for a week, then tune them.

| What | Query | Suggested alert |
|---|---|---|
| Runs waiting too long | `max(oaf_runs_queue_oldest_wait_seconds)` | above 300 for 10 minutes |
| Queue keeps growing | `max(oaf_runs_queue_depth)` | above 50 for 15 minutes |
| Live run events are slow | p95 of `oaf_run_events_latency_milliseconds` | above 1000 for 10 minutes (the design budget is 1 s) |
| Broker is slow | p95 of `oaf_broker_added_latency_milliseconds` | above 10 on `hit` or 40 on `miss`, for 10 minutes (the design budgets) |
| Boxes are lost | `sum(increase(oaf_boxes_lost_total[15m]))` | above 0 |
| Box starts failing | non-ok share of `oaf_boxes_start_duration_milliseconds_count` | above 10% for 10 minutes |
| Audit writes fail | `sum(increase(oaf_audit_write_failed_total[15m]))` | above 0 |
| Services answer with errors | 5xx share of `oaf_http_server_duration_milliseconds_count` | above 5% for 5 minutes |
| Steps with unknown outcome | `sum(increase(oaf_ledger_outcome_unknown_total[1h]))` | above 0 |

## What these dashboards cannot show yet

M13 has no metric for these, so they are left out rather than guessed. Platform health in the web
app shows them as warnings.

- **Runner capacity** (how many boxes a runner may run). Only boxes running is a metric.
- **Failing boxes** as a count of boxes in a failed state. The dashboards show lost boxes and failed
  box starts instead.
- **Tenant purge stalled** (`health.tenant_purge_stalled`).
- **The installation-wide egress note** (`health.egress_installation_wide`).
