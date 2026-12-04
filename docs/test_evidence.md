# Test Evidence

Deliverable 5

| Layer | Command | Result |
|---|---|---|
| Unit, application logic and deployment (no network, no AWS) | `pytest` | 287 passed |
| Same, with no AWS credentials at all | `AWS_SHARED_CREDENTIALS_FILE=/dev/null AWS_CONFIG_FILE=/dev/null AWS_ACCESS_KEY_ID= AWS_SECRET_ACCESS_KEY= pytest` | 287 passed |
| Integration, deployed stack | `pytest -m integration -v -s` | 23 passed (both runs) |
| SLI, deployed stack | `pytest -m sli -s` | 4 passed (both runs) |
| Chaos, deployed stack | `pytest -m chaos -s` | 3 passed (both runs) |

## Report times on AWS (integration test)

| Measure | Target | Result |
|---|---|---|
| New report (nothing cached, NWS, Open-Meteo and Gemini called) | Under 20 s | 1.53 s |
| Saved report | Under 3 s | 0.070 s |

Locally, a new report took 3.35 s and a saved one 0.001 s.

## SLI: response time of cached paths (n = 50 each, SLO p95 at or under 120 ms)

| Endpoint | Run 1 p95 (Nov 18) | Run 2 p95 (Nov 22) | Run 2 p50 | Run 2 p99 | Run 2 max |
|---|---|---|---|---|---|
| Advisor /health | 49.2 ms | 32.6 ms | 27.9 ms | 52.1 ms | 70.4 ms |
| Data /health | 29.4 ms | 37.5 ms | 27.1 ms | 52.3 ms | 65.9 ms |
| Saved report | 35.3 ms | 40.2 ms | 35.9 ms | 42.3 ms | 44.0 ms |
| Cached facts | 42.2 ms | 37.2 ms | 33.8 ms | 37.5 ms | 37.8 ms |

New reports depend on NWS, Open-Meteo and Gemini, so they are measured against the brief's 20 second target instead (above).

## Chaos

| Experiment | Result |
|---|---|
| Open-Meteo switched off | Report still served; visibility and UV "Not available (Open-Meteo unavailable)"; temperature from NWS |
| Daily Gemini cap reached | Rule-based advice, labeled, Gemini not called |
| One data instance terminated (two per tier) | 84 of 84 requests succeeded in the first 90 s, in both runs; the victim left the target group and a new healthy instance replaced it within 90 s |

## Operations

| Measure | Run 1 | Run 2 |
|---|---|---|
| Create, from nothing | Resources in 276 s, healthy 31 s later | Resources in 190 s, healthy 76 s later |
| Delete | 101 s | 102 s |
| Verify after delete | Every resource type gone | Every resource type gone |
| Cost so far | See docs/cost_report.md (about $0.16 of the $2.00 budget) | |

## What moto could not prove, and what covers it

| moto gap | Covered by |
|---|---|
| Instances booting, the Python boot script, apps answering | Integration: healthy targets, real reports through the ALB |
| IAM enforcement | Integration: 12 cases with the IAM policy simulator |
| Network reachability | Integration: port 3000 refused directly, open through the ALB |
| Instance refresh (not implemented in moto) | Unit test checks the refresh is requested; seen working on AWS after each code change |
| Concurrency of the daily cap | DynamoDB conditional writes are atomic on the server; the in-memory store has a threaded race test |
| Timing and recovery | SLI and chaos tests |
| A different error code for a missing launch template | The code checks existence first instead of relying on either code |

## Gemini in practice

During testing Gemini failed three ways: a temporary 503 from Google, a stored key that was a bad paste (401), and one more temporary failure during a rehearsal. Each time the report still worked with labeled rule-based advice. The bad paste led to a change: the key is now tested with Google before it is stored.