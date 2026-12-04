#!/usr/bin/env python3
"""Cost report: the hours the stack really ran (sessions.log) times an itemized hourly cost.

Prices are public list prices for us-east-2, entered by hand. They are estimates: check them
against the AWS pricing pages, and check Billing and Cost Management for the real charges.
"""
import argparse
import datetime as dt
from pathlib import Path

from deploy.config import Project
from deploy.ops import sessions

ROOT = Path(__file__).resolve().parent
BUDGET_USD = 2.00

PRICES = {                                   # USD per hour, us-east-2, list prices (verify)
    "alb": 0.0225,                           # Application Load Balancer, per hour (plus small LCU use)
    "t3.micro": 0.0104,                      # per instance
    "public_ipv4": 0.005,                    # per public IPv4 address
    "ebs_gb_month": 0.08,                    # gp3, per GB-month (8 GB root volume per instance)
}
FREE = ["DynamoDB on-demand (a few thousand requests)", "SSM standard parameters",
        "S3 (two small files)", "SES sandbox email (a few messages)", "NWS, Open-Meteo, Zippopotam",
        "Gemini free tier"]


def hourly_cost(instances_per_tier: int, instance_type: str = "t3.micro") -> dict:
    instances = 2 * instances_per_tier
    items = {
        "load balancer": PRICES["alb"],
        f"{instances} x {instance_type}": instances * PRICES.get(instance_type, PRICES["t3.micro"]),
        f"{instances + 2} public IPv4 (instances + ALB in 2 AZs)": (instances + 2) * PRICES["public_ipv4"],
        f"{instances} x 8 GB EBS": instances * 8 * PRICES["ebs_gb_month"] / 730,
    }
    items["total"] = sum(items.values())
    return items


def gemini_calls(project: Project):
    """Gemini calls counted today and yesterday, if the advisor table still exists."""
    try:
        import boto3
        db = boto3.client("dynamodb", region_name=project.region)
        today = dt.datetime.now(dt.timezone.utc).date()
        counts = {}
        for day in (today - dt.timedelta(days=1), today):
            for kind in ("cap#gemini", "count#gemini_fail"):
                item = db.get_item(TableName=project.table("advisor"),
                                   Key={"pk": {"S": f"{kind}#{day.isoformat()}"}}).get("Item")
                counts[f"{kind.split('#')[0]} {day}"] = int(item["n"]["N"]) if item else 0
        return counts
    except Exception:  # noqa: BLE001 - the table is gone after delete_stack.py
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--default-instances", type=int, default=1,
                        help="instances per tier for sessions logged before the count was recorded")
    args = parser.parse_args()
    project = Project.from_file(ROOT / ".env")

    print("Hourly cost estimate (list prices, us-east-2):")
    for n in (1, 2):
        print(f"  {n} instance(s) per tier:")
        for name, value in hourly_cost(n, project["INSTANCE_TYPE"]).items():
            print(f"    {name:44} ${value:.4f}/h")

    print("\nSessions from sessions.log:")
    total_hours = total_cost = 0.0
    for s in sessions(ROOT / "sessions.log"):
        n = s["instances_per_tier"] or args.default_instances
        cost = s["hours"] * hourly_cost(n, project["INSTANCE_TYPE"])["total"]
        total_hours += s["hours"]
        total_cost += cost
        end = s["end"].strftime("%Y-%m-%d %H:%M") if s["end"] else "still running"
        print(f"  {s['start']:%Y-%m-%d %H:%M} -> {end:16} UTC  {s['hours']:5.2f} h  "
              f"{n}/tier  ${cost:.3f}")
    print(f"\nTotal: {total_hours:.2f} hours, about ${total_cost:.2f} of the ${BUDGET_USD:.2f} budget "
          f"({100 * total_cost / BUDGET_USD:.0f}%).")

    calls = gemini_calls(project)
    if calls:
        print("\nGemini calls (free tier, $0):", ", ".join(f"{k}: {v}" for k, v in calls.items()))
    else:
        print("\nGemini calls: the advisor table is deleted, so live counts are not available. Cost $0 (free tier).")
    print("Effectively free at this scale: " + "; ".join(FREE) + ".")
    print("These are estimates. Check Billing and Cost Management for the real charges.")


if __name__ == "__main__":
    main()
