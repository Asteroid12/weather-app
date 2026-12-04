# Reflection

Dliverable 8: Reflection

## At ten times the traffic

The first thing to break would be Gemini, not AWS. The free tier has per-minute and daily limits, and my daily cap is 150 calls. At ten times the traffic I would cache advice by forecast instead of by visitor, so every visitor with the same ZIP, date and clothing category shares one Gemini answer (they already share saved reports for 30 minutes), and I would move to a paid tier with a real budget alarm. I would also cache facts by NWS grid point instead of ZIP code, since many nearby ZIP codes share one forecast.

The servers would need a scaling policy. Today each tier is fixed at one or two instances. I would add target tracking on requests per target, raise the maximum, and keep two Availability Zones. DynamoDB on-demand and the load balancer already scale without changes.

The data tier is reached through the public load balancer on port 8080. At larger scale I would make it internal (an internal load balancer or service discovery), so only the advisor can call it, and give each tier a smaller code bundle so a change to one tier does not restart the other.

## Before real use

- HTTPS. The site is plain HTTP. I would add a domain, a certificate from AWS Certificate Manager and a port 443 listener that redirects HTTP.
- Email from a real domain. SES production access, my own domain as the sender, and SPF, DKIM and DMARC, so reports stop landing in spam and my personal address is not shown.
- Licenses. Open-Meteo's free API is for non-commercial use. A real product would need their commercial plan or another source.
- Monitoring and alerts. CloudWatch alarms on the fallback rate, 5xx errors, the latency SLO and the Gemini failure counter, so a broken key is noticed in minutes instead of by a log line nobody reads. A broken key is exactly what happened to me once during testing.
- AWS WAF in front of the load balancer with rate-based rules, instead of relying only on my own per-IP limits.
- A deployment pipeline that runs the unit tests and moto tests on every change, and the integration tests against a staging copy (a second NAME_PREFIX).
- A short privacy notice, and a decision on how long anything personal is kept, which today is never beyond the request except in SES itself.

## After the presentation: DynamoDB and caching

During the presentation I was asked how DynamoDB and caching work in the project. All caching is in DynamoDB, not on the instances, so a replaced instance loses nothing (the chaos test showed this). There are two tables, one per tier, each on demand with a partition key `pk` and a TTL attribute `expiresAt`, and no backups.

| Table | Holds | Key | Kept for |
|---|---|---|---|
| `itmo-544-final-facts` (data tier) | Normalized weather facts for one ZIP and date | `facts#<ZIP>#<date>` | Fresh 1 hour (10 minutes if a source was missing); kept 6 hours as a labeled stale copy |
| `itmo-544-final-advisor` (advisor tier) | Full reports (facts and advice) | `report#<ZIP>#<date>#<clothing category>` | 30 minutes, or 2 minutes for a fallback report |
| | A copy of each report for emailing | `keep#report#...` | 1 hour |
| | Daily Gemini counter and per-visitor limits | `cap#gemini#<day>`, `rate#...` | Their time window |

Where it is in the code:
- `wx/store.py`: `DynamoStore` with `get`, `put` and `increment`. Every item gets an `expiresAt`, and reads also check it, because DynamoDB's TTL deletion can lag. `increment` is a single conditional update, so two racing requests can never both pass the daily cap. `MemoryStore` is the same interface for local runs and tests.
- `wx/facts_service.py`: `FactsService.get` reads the facts cache before any outside call, writes new facts, and falls back to the stale copy when both weather sources fail. A DynamoDB error never blocks a forecast.
- `wx/advisor_service.py`: `AdvisorService.report` serves a saved report first, writes new reports with the shorter lifetime for fallbacks, keeps the emailing copy, and uses `increment` for the daily cap and rate limits.
- `wx/email_service.py`: reads the emailing copy, and stores only a hash of the email address in its limit key.
- `deploy/resources.py`: `ensure_table` creates both tables (on demand, TTL on `expiresAt`) and `delete_table` removes them. `deploy/policies.py` gives each tier's role access to only its own table.
- Two small in-memory caches sit on each instance: the Gemini key from SSM for 60 seconds (`wx/gemini.py`, `make_key_provider`) and the chaos switch for 30 seconds (`tiers/data_app.py`, `chaos_reader`).

The effect: a repeat ZIP and date makes no weather API calls, and a repeat report makes no Gemini call and comes back in about 0.07 seconds (p95 about 40 ms in the SLI test). In hindsight I would explain this with a small diagram in the architecture document, since it was the part people asked about most.