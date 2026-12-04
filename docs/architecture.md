# Weather Advisor: Architecture

Deliverable 1: Architecture Document - The decision table is in decisions.md and the threat table in threats.md.

## Overview

A two-tier web application on AWS. A visitor enters a date (today plus up to 6 days), a US ZIP code, a clothing choice and an email address. The app shows a report with ten items for Morning and Night, built from the National Weather Service and Open-Meteo, with advice from Google Gemini, and can email the report with the recipient's consent.

```
Browser
   |  http :80                                    http :8080
   v                                                  v
+---------------------------- ALB (2 AZs) -------------------------------+
     |                                                   |
     v                                                   v
+---------------------------+   HTTP via ALB  +-----------------------------+
| ADVISOR tier (ASG, 2 EC2) | --------------> | WEATHER DATA tier (ASG, 2)  |
| form, validation, report  |                 | ZIP -> lat/lon, NWS,        |
| Gemini advice + checks    |                 | Open-Meteo, Morning/Night,  |
| email with consent (SES)  |                 | aggregation, categories     |
+---------------------------+                 +-----------------------------+
   |        |         |    |                       |            |
   v        v         v    v                       v            v
 Gemini   SSM key   SES  DynamoDB (advisor)   DynamoDB (facts)  NWS, Open-Meteo,
 (Google)                reports, caps, limits  cache           Zippopotam
```

Both tiers run my own Python code (Flask, served by Waitress) on Amazon Linux 2023. The code is zipped per tier, named by its SHA-256 hash and stored in a private S3 bucket. Each instance's Python boot script downloads its tier's bundle with the instance role.

## Components

| Component | Responsibility | Must not do |
|---|---|---|
| ALB | Public entry point: port 80 for the advisor, 8080 for the data tier. Health checks on `/health` every 10 s | Expose the instances: port 3000 accepts traffic only from the ALB's security group |
| Advisor tier | Form, validation, saved reports, Gemini call with cap and checks, fallback advice, report page, email | Call the weather APIs, or read the weather tier's table |
| Weather data tier | ZIP and date to normalized facts for Morning and Night, with caching and a stale copy when sources are down | Call Gemini, send email, or see the email address or gender |
| DynamoDB (facts) | Cache of facts by ZIP and date | Keep data longer than 6 hours (TTL) |
| DynamoDB (advisor) | Saved reports, the daily Gemini counter, rate-limit counters | Store an email address (only a hash in one rate-limit key) or gender with an email |
| SSM Parameter Store | The Gemini key, encrypted (SecureString) | Be readable by anything except the advisor role |
| SES | Sends the report to one confirmed address per message | Deliver to an address that did not confirm |
| S3 | Private store for the two code bundles | Allow public access, or let a tier read the other tier's code |
| Python deployment code | Creates and deletes everything, idempotently | Contain a shell command or a hand-run step |

## Request flow: building a report

| Step | What happens | Where |
|---|---|---|
| 1 | The visitor submits date, ZIP, clothing choice and email (POST, so the email never appears in a URL) | Browser to advisor |
| 2 | Every field is validated on the server. A non-US code is refused here, before any outside call | Advisor |
| 3 | A saved report for the same ZIP, date and clothing category is shown at once if still fresh | Advisor, DynamoDB |
| 4 | Otherwise the per-visitor limit is checked and the advisor asks the data tier for facts | Advisor to data tier (through the ALB) |
| 5 | The data tier finds the location, gets NWS and Open-Meteo in parallel, picks the Morning and Night hours in the location's time zone, computes the facts and categories, and caches them | Data tier, outside APIs, DynamoDB |
| 6 | The advisor checks the daily Gemini cap and sends Gemini only the facts and a clothing category | Advisor to Gemini |
| 7 | The answer is checked (shape, length, no digits, markup or links). If anything fails, rule-based advice is used and labeled | Advisor |
| 8 | The report is saved and shown, each fact labeled with its source | Advisor |

## Request flow: emailing a report

| Step | What happens |
|---|---|
| 1 | The visitor presses "Send report to ..." on the report page |
| 2 | The address and the visitor's email limit are checked |
| 3 | If the address is not confirmed, SES sends it a confirmation link from Amazon Web Services, at most once per address per hour, and a separate page says what to do, with a "Back to your report" button |
| 4 | After confirming, the visitor goes back to the report and presses the button again. The report is sent to that one address |
| 5 | A "Report sent" page appears only after SES accepted the message. Failures are shown honestly |

## Data classification

| Kind | Examples | Source | Why |
|---|---|---|---|
| Measured or forecast values | Temperature, wind, visibility, UV, humidity, rain and snow amounts | NWS and Open-Meteo only | A model can invent a plausible number; a report must not |
| Derived categories | Rain and Snow: Heavy, Mild, No | My code, with documented thresholds | Same result every time for the same data, and testable |
| Advice | Road conditions, dressing, accessories | Gemini, given the facts; my own rules as a fallback | Turning numbers into practical suggestions is where a model adds value |
| Personal data | Email address, clothing choice | The visitor | Used for one request, never logged, never sent to Gemini |

Gemini receives the facts and may not supply numbers: any digit in its answer rejects it. The page always shows the facts from the data tier.

## Measured results

| Measure | Target | Result |
|---|---|---|
| New report (nothing cached) | Under 20 s | 1.53 s on AWS (3.35 s locally) |
| Report from cache | Under 3 s | 0.070 s on AWS; saved report p95 35 to 40 ms |
| Latency SLO for cached paths | p95 at or under 120 ms | All four cached paths between 32 and 49 ms p95, in two runs |
| Instance failure | No lost requests, recovery | 100 % of requests succeeded with one data instance terminated; replacement healthy within 90 s (two runs) |
| Stack creation | Within the 15 minute window | About 4.5 minutes to healthy (276 + 31 s, and 190 + 76 s) |
| Stack deletion | | About 100 s, every resource type verified gone |