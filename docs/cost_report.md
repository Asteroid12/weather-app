# Cost Report

Deliverable 6: Cost Report

```
Hourly cost estimate (list prices, us-east-2):
  1 instance(s) per tier:
    load balancer                                $0.0225/h
    2 x t3.micro                                 $0.0208/h
    4 public IPv4 (instances + ALB in 2 AZs)     $0.0200/h
    2 x 8 GB EBS                                 $0.0018/h
    total                                        $0.0651/h
  2 instance(s) per tier:
    load balancer                                $0.0225/h
    4 x t3.micro                                 $0.0416/h
    6 public IPv4 (instances + ALB in 2 AZs)     $0.0300/h
    4 x 8 GB EBS                                 $0.0035/h
    total                                        $0.0976/h

Sessions from sessions.log:
  2026-11-18 03:09 -> 2026-11-18 04:43 UTC   1.57 h  1/tier  $0.102
  2026-11-18 07:55 -> 2026-11-18 08:24 UTC   0.48 h  2/tier  $0.046
  2026-11-23 04:45 -> 2026-11-23 04:59 UTC   0.23 h  2/tier  $0.022
  2026-11-23 05:03 -> 2026-11-23 05:18 UTC   0.25 h  2/tier  $0.024

Total: 2.52 hours, about $0.19 of the $2.00 budget (10%).

Gemini calls: the advisor table is deleted, so live counts are not available. Cost $0 (free tier).
Effectively free at this scale: DynamoDB on-demand (a few thousand requests); SSM standard parameters; S3 (two small files); SES sandbox email (a few messages); NWS, Open-Meteo, Zippopotam; Gemini free tier.
These are estimates. Check Billing and Cost Management for the real charges.
```
