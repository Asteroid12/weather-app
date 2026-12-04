# Service Level Agreements (SLAs) of the Services I Depend On

Note: Added after the presentations.

An SLA is a provider's promise to customers, usually with a consequence (a service credit) when it is missed. My project has no SLA of its own (no customers or contracts); it has SLOs (docs/test_evidence.md). This table lists what each dependency promises.

## External APIs

| Service | Used for | SLA | Notes |
|---|---|---|---|
| National Weather Service (api.weather.gov) | Temperature, feels-like, wind, gusts, humidity, chance of precipitation, time zone | None | Free public government service, best effort |
| Open-Meteo (free API) | Visibility, UV, rain and snow amounts; backup for the rest | None | Free plan is for non-commercial use, best effort; paid commercial plans exist |
| Zippopotam.us | ZIP code to latitude and longitude | None | Free, best effort |
| Google Gemini API (free tier) | Road, dressing and accessory advice | None | Free tier has rate limits (429 RESOURCE_EXHAUSTED when exceeded) and no uptime commitment; failed with 503 during my testing |

## AWS services (us-east-2)

| Service | Used for | SLA (monthly uptime) | How my setup relates |
|---|---|---|---|
| Elastic Load Balancing (ALB) | Public entry point, health checks | 99.99% for a load balancer in two or more AZs (99.9% for a single AZ) | My ALB spans us-east-2a and us-east-2b, so the 99.99% commitment applies |
| Amazon EC2 | The two tiers' instances | 99.99% region-level when instances run in two or more AZs; 99.5% for a single instance | Two instances per tier in two AZs, so the region-level commitment applies |
| Amazon DynamoDB | Facts cache, saved reports, counters | 99.99% (Standard SLA) | Standard tables, no global tables |
| Amazon S3 (Standard) | Private code bundles | 99.9% (verify on the S3 SLA page) | Only read at instance boot |
| Amazon SES | Emailing reports | 99.9% (AWS User Engagement SLA) | Sandbox mode |
| AWS Systems Manager (Parameter Store) | Gemini key, chaos switch | 99.9% | Read with a 60 s (key) or 30 s (switch) in-memory cache |
| AWS IAM | Roles | Not listed with an uptime SLA | Only used at boot and when credentials refresh |

AWS SLAs are service credits against the bill, not a guarantee that my app stays up, and they apply to paid usage.

## What this means for my design

My app cannot promise more than its weakest dependency, and four of them promise nothing. So I designed for failure:
- Timeouts (4 s) and one retry on every weather call; NWS and Open-Meteo called in parallel.
- Two weather sources that back each other up; missing values shown as "Not available" with the reason, never zero.
- A DynamoDB cache, plus a 6 hour labeled stale copy when both weather sources are down.
- Labeled rule-based advice when Gemini fails or the daily cap is reached; one quick retry on a fast 500 or 503.
- Two instances per tier in two Availability Zones, which also qualifies for the stronger multi-AZ EC2 and ELB commitments. Measured: one instance terminated, 100% of requests still succeeded.

Sources: https://aws.amazon.com/elasticloadbalancing/sla , https://aws.amazon.com/ec2-sla/ , https://aws.amazon.com/dynamodb/sla , https://aws.amazon.com/s3/sla/ , https://aws.amazon.com/pinpoint/sla (covers SES) , https://aws.amazon.com/systems-manager/sla , https://ai.google.dev/gemini-api/docs/rate-limits