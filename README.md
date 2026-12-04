# Weather Advisor

A two-tier web app on AWS that turns a US ZIP code and date into a Morning and Night weather report with AI clothing advice. Built as my ITMO 544 (Cloud Computing, Illinois Tech) final project.

**Stack:** Python, Flask, AWS (EC2, ALB, Auto Scaling, DynamoDB, S3, SES, SSM, IAM), boto3, pytest, moto, Google Gemini API

**Results:** about 300 automated tests; p95 latency 30 to 50 ms against a 120 ms SLO; 100% of requests served with an instance terminated; full teardown in about 100 seconds; under $0.20 total AWS cost.
