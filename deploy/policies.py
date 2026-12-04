"""IAM policy documents, one per tier. Each statement names the code that needs it.

No wildcard actions. Resources are exact ARNs, except SES identities: recipients are not
known in advance, so those actions are scoped to identities in this account and region.
"""
from __future__ import annotations

from .config import Project


def trust_policy() -> dict:
    return {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]}


def _arns(project: Project, account: str) -> dict:
    region = project.region
    return {
        "facts_table": f"arn:aws:dynamodb:{region}:{account}:table/{project.table('data')}",
        "advisor_table": f"arn:aws:dynamodb:{region}:{account}:table/{project.table('advisor')}",
        "gemini_param": f"arn:aws:ssm:{region}:{account}:parameter{project.gemini_param}",
        "bucket": f"arn:aws:s3:::{project.bucket(account)}",
        "ses_identities": f"arn:aws:ses:{region}:{account}:identity/*",
        "chaos_param": f"arn:aws:ssm:{region}:{account}:parameter{project.chaos_param}",
    }


def data_policy(project: Project, account: str) -> dict:
    a = _arns(project, account)
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "FactsCache",  # wx/store.py DynamoStore.get / put, used by wx/facts_service.py
         "Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem"],
         "Resource": a["facts_table"]},
        {"Sid": "OwnCode",     # boot script downloads data/app-<hash>.zip
         "Effect": "Allow", "Action": ["s3:GetObject"], "Resource": f"{a['bucket']}/data/*"},
        {"Sid": "ChaosSwitch",  # tiers/data_app.py chaos_reader: lets a chaos test switch a source off
         "Effect": "Allow", "Action": ["ssm:GetParameter"], "Resource": a["chaos_param"]},
    ]}


def advisor_policy(project: Project, account: str) -> dict:
    a = _arns(project, account)
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "ReportsCapsAndLimits",  # wx/store.py get / put / increment
         "Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"],
         "Resource": a["advisor_table"]},
        {"Sid": "GeminiKey",             # wx/gemini.py make_key_provider
         "Effect": "Allow", "Action": ["ssm:GetParameter"], "Resource": a["gemini_param"]},
        {"Sid": "OwnCode",               # boot script downloads advisor/app-<hash>.zip
         "Effect": "Allow", "Action": ["s3:GetObject"], "Resource": f"{a['bucket']}/advisor/*"},
        {"Sid": "EmailWithConsent",      # wx/mailer.py status, start_verification, forget, send
         "Effect": "Allow",
         "Action": ["ses:GetEmailIdentity", "ses:CreateEmailIdentity",
                    "ses:DeleteEmailIdentity", "ses:SendEmail"],
         "Resource": a["ses_identities"]},
    ]}


def policy_for(tier: str, project: Project, account: str) -> dict:
    return data_policy(project, account) if tier == "data" else advisor_policy(project, account)
