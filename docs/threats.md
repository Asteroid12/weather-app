# Threat Table

Deliverable 1 - The decision table is in decisions.md and the diagrams, components etc in architecture.md

| Threat | Impact | Control | Evidence |
|---|---|---|---|
| Visitors use up the Gemini free tier | Advice stops for everyone | Saved reports, per-IP limit on new reports, atomic daily cap of 150, labeled fallback | Chaos test: cap reached gives labeled fallback advice |
| The page is used to email strangers | Spam from my sender address | SES sandbox: mail only to confirmed addresses; one confirmation email per address per hour; per-IP email limit | Unit tests of the consent state machine and limits |
| Prompt injection | Model says something harmful or wrong | Only fixed values reach the model: numbers from my code, category labels, a clothing category. No user text, no ZIP, no city name | Unit test: the prompt contains no email, ZIP, city or gender |
| Hostile text in a model answer or API response (XSS) | Script runs in a visitor's browser | Every value is HTML-escaped; answers with markup, links or digits are rejected | Unit tests with script tags in advice and city names |
| A model invents a number | Wrong weather shown as fact | Facts come only from the data tier; any digit in an answer rejects it | Unit tests of the answer checker |
| The Gemini key leaks | Someone uses my quota | Key only in SSM as a SecureString, typed at a hidden prompt, tested with Google before storing, never in code, .env, user-data, logs or screenshots | Unit test: no secret in the boot script. Integration: only the advisor role can read it |
| One tier is compromised | Access to the other tier's data | Per-tier roles on exact resources; the data role cannot read the key, send mail, or read the advisor table | 12 allow and deny cases with the IAM policy simulator |
| Instances reached directly | Bypass of limits and health checks | App port open only to the ALB security group; IMDSv2 required | Integration: direct connection to port 3000 fails; IMDSv2 checked |
| Forged X-Forwarded-For to dodge limits | Limits bypassed | Only the last entry, added by the ALB, is trusted | Unit test with a forged first entry |
| Public data tier on 8080 | Load on the weather APIs | Input validated, results cached per ZIP and date, request size limited | Integration tests of bad input |
| Personal data in logs or storage | Privacy breach | Email and gender never logged; email never stored (only a hash in a limit key); items expire; SES recipients deleted with the stack | Unit tests on captured logs; checked on the live instance; verify_deleted.py |
| Sender address visible to recipients | Phishing target | Personal Gmail with MFA on root and IAM; production would use a domain sender | Decision 10 |
| Chaos switch misused | A weather source turned off | Only an AWS user can write the parameter; the data role can only read that one parameter | Integration: role permissions |
| Code bundle tampered with | Malicious code on instances | Private bucket, public access blocked, each tier reads only its own prefix, file name is the content hash | Integration: bucket is private; role checks on code prefixes |
| Weather source down | Missing or wrong data | Timeouts and one retry, other source as backup, stale copy labeled with its age, "not available" with a reason, never zero | Chaos test: Open-Meteo switched off gives a degraded but correct report |
| Instance failure | Downtime | Two instances per tier in two AZs, ELB health checks, ASG replacement | Chaos test: 100 % of requests succeeded |
| Runaway cost | Over budget | ASG maximum of 2 per tier, delete after every session, budget.py from real hours | budget.py: about $0.13 so far |