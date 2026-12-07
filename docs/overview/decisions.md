# OAF proposed values

The numbers the specifications left open, each with the task that fixes it. The architecture
documents cite this page as *decisions.md part (c)*; the decision register it used to sit
beside is not published.

## (c) Proposed values (numbers the specs left open), with the task that fixes them

Each value appears once; later phases use it as is.

| Value | Proposed | Fixed by |
|---|---|---|
| Sweeper intervals: grace-end purge / key worker / master-rotation check / rate-limit sweep | 15 min / 60 s / 24 h / 10 min | P1-39 |
| Kernel contract nightly run | 02:30 UTC | P1-35, P1-36 |
| Platform release numbers | `YYYY.M.N` | P1-45 |
| UI budgets: initial JavaScript, first load on the CI browser | ≤ 300 KB gzip; ≤ 2.5 s | P1-40 (rules.md), A4 |
| API read p95 on the reference host | ≤ 200 ms | P1-40 (rules.md) |
| Run lease / renewal | 30 s / 10 s | P2-3 |
| Lost-box `max_attempts` | 3 | P2-3 |
| Per-tenant run cap default / range | 10 / 1–1,000 | P2-3 |
| Per-trigger `max_running` default / range | 10 / 1–1,000 | P2-6 |
| Per-trigger `max_starts_per_minute` default / range | 60 / 1–6,000 | P2-6 |
| Webhook body; with-result timeout default / max | 1 MiB; 30 s / 120 s | P2-6 |
| Unauthenticated limit on `/v1/hooks/*` | 1,200/min per client address | P2-0h, P2-6 |
| Event payload | ≤ 64 KiB | P2-3 |
| Watcher interval; `failing` / `stopped` thresholds | ≥ 60 s; 3 / 10 failed polls | P2-7 |
| Box defaults CPU / memory / disk / run time | 1 / 1,024 MB / 2,048 MB / 3,600 s | P2-2, P2-3 |
| Installation maximums CPU / memory / disk / run time | 4 / 8,192 MB / 20,480 MB / 7 days | P2-2, P2-3 |
| Box sweeper period | 10 s | P2-2 |
| Box subnet pool | `172.30.0.0/16` in `/28`s | P2-2 |
| Retention default / range | 30 days / 1–365 | P2-3 |
| M18 segment size / key cache / grace | 64 KiB / 60 s / 24 h | P2-1 |
| Alert de-duplication window | 24 h | P2-10b |
| Canvas budget (run mode) | 500 nodes render < 1 s, scroll ≥ 30 fps | P2-8 |
| Edit-lock lease / renewal | 120 s / 30 s | P3-0a |
| Knowledge `top_k` / `token_budget` | 8 / 4,000 tokens | P3-4 |
| Agent `max_steps` / run time one-shot / long-lived / `max_spend` / idle pause | 50 / 15 min / 24 h / none / 10 min (per agent, under the installation maximum of P2) | P3-3, P3-5c |
| Assistant steps per input | 200 | P3-8 |
| Expression bounds: length / depth / cost / wall clock / string / list | 4,096 / 32 / 100,000 / 100 ms / 1 MiB / 10,000 | P4-2 |
| Expression preview limits; result size | 60/min per user, 600/min per tenant; 64 KiB | P4-1c |
| By-reference threshold default / maximum | 10 MB / 100 MB | P4-4 |
| Code node timeout default / max; `RLIMIT_AS`; PIDs; `RLIMIT_FSIZE`; UIDs | 30 s / 300 s; 512 MiB; 128; 100 MiB; 10001 / 10002 | P4-4c |
| Retry default count / max / delay / cap | 0 / 10 / 5 s / 3,600 s | P4-4 |
| Approval-link lifetime default | 24 h | P4-5c |
| Inbound email local part; message cap | 20 base32 characters; 25 MiB | P4-5g |
| Outbound webhook attempts and schedule; timeout; signature tolerance; rotation overlap | 9 at 0, 30 s, 2 min, 10 min, 30 min, 1 h, 3 h, 6 h, 12 h; 10 s; 300 s; 24 h | P5-1b |
| Per-key rate limit range | 1–1,200 per minute | P5-4 |
| MCP OAuth code lifetime | 60 s, single use | P5-2c |
| Runner certificate validity; renew at | 7 days; half its life | P6-1m, P6-1n |
| Runner offline sweep period | 5 s | P6-1j |
| Remote job pull token | ≤ 1 h, packages read only | P6-1j |

---
