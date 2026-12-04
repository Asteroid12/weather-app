# Weather Advisor (ITMO 544 Final Project)

A two-tier weather report app on AWS: NWS and Open-Meteo facts, Google Gemini advice, SES email with consent, DynamoDB, an ALB and two Auto Scaling Groups. All deployment code is Python.

## Deliverables

| # | Deliverable | Where |
|---|---|---|
| 1 | Architecture document | docs/architecture.md, with the decision table in docs/decisions.md and the threat table in docs/threats.md |
| 2 | Source map and API report | docs/source_map.md, with the real recorded responses in fixtures/ |
| 3 | Report definition | docs/report_definition.md |
| 4 | Code | wx/ (application logic), tiers/ (the two apps), deploy/ (Python stack and boot script), create_stack.py, delete_stack.py, verify_deleted.py, store_gemini_key.py, tests/ |
| 5 | Test evidence | docs/test_evidence.md |
| 6 | Cost report | docs/cost_report.md (output of budget.py) |
| 7 | Live demonstration | In class |
| 8 | Reflection | docs/reflection.md |
| 9 | SLAs of the APIs and AWS services | docs/sla.md |