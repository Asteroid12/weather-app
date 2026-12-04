"""The boto3 clients the deployment needs, created once for one region."""
from __future__ import annotations

from dataclasses import dataclass

import boto3


@dataclass
class Clients:
    s3: object
    iam: object
    ec2: object
    elbv2: object
    autoscaling: object
    ssm: object
    sts: object
    dynamodb: object
    sesv2: object

    @classmethod
    def create(cls, region: str) -> "Clients":
        session = boto3.session.Session(region_name=region)
        return cls(**{name: session.client(name) for name in
                      ("s3", "iam", "ec2", "elbv2", "autoscaling", "ssm", "sts", "dynamodb", "sesv2")})
