"""RDS PostgreSQL: a private, encrypted, single-zone database with backups turned off."""
from __future__ import annotations

import logging
import secrets
import time
from pathlib import Path

from botocore.exceptions import ClientError

from . import network
from .clients import AwsClients
from .dbconfig import DbSettings
from .util import error_code, ignore_errors, retry_on

log = logging.getLogger("stack")


# ---- security group -------------------------------------------------------------------
def ensure_db_security_group(aws: AwsClients, settings: DbSettings, vpc_id: str) -> str:
    """Port 5432, open to the app security group only (never to a CIDR range)."""
    group_id = network.find_security_group(aws, settings.sg_name, vpc_id)
    if group_id is None:
        group_id = aws.ec2.create_security_group(
            GroupName=settings.sg_name,
            Description="PostgreSQL access from the lab app instances only",
            VpcId=vpc_id,
        )["GroupId"]
        log.info("Created database security group %s", group_id)
    with ignore_errors("InvalidPermission.Duplicate"):
        aws.ec2.authorize_security_group_ingress(
            GroupId=group_id,
            IpPermissions=[{
                "IpProtocol": "tcp", "FromPort": settings.port, "ToPort": settings.port,
                "UserIdGroupPairs": [{"GroupId": settings.app_sg_id}],
            }],
        )
    return group_id


# ---- subnet group ---------------------------------------------------------------------
def ensure_subnet_group(aws: AwsClients, settings: DbSettings, subnets: list[str]) -> None:
    try:
        aws.rds.create_db_subnet_group(
            DBSubnetGroupName=settings.subnet_group_name,
            DBSubnetGroupDescription="Lab subnets for the weather database",
            SubnetIds=subnets,
        )
        log.info("Created DB subnet group %s", settings.subnet_group_name)
    except ClientError as err:
        if error_code(err) not in ("DBSubnetGroupAlreadyExists", "DBSubnetGroupAlreadyExistsFault"):
            raise
        log.info("DB subnet group already exists, skipping.")


# ---- password (random, kept only in SSM) ----------------------------------------------
def ensure_password(aws: AwsClients, settings: DbSettings) -> str:
    """Create the random password parameter if missing. Returns the value, never log it."""
    try:
        aws.ssm.get_parameter(Name=settings.password_param)
        log.info("Password parameter already exists, keeping it.")
    except ClientError as err:
        if error_code(err) != "ParameterNotFound":
            raise
        aws.ssm.put_parameter(
            Name=settings.password_param, Type="SecureString", Value=secrets.token_hex(16))
        log.info("Created password parameter %s", settings.password_param)
    return aws.ssm.get_parameter(
        Name=settings.password_param, WithDecryption=True)["Parameter"]["Value"]


# ---- the instance ---------------------------------------------------------------------
def find_db_instance(aws: AwsClients, instance_id: str) -> dict | None:
    try:
        return aws.rds.describe_db_instances(DBInstanceIdentifier=instance_id)["DBInstances"][0]
    except ClientError as err:
        if error_code(err) not in ("DBInstanceNotFound", "DBInstanceNotFoundFault"):
            raise
        return None


def ensure_db_instance(aws: AwsClients, settings: DbSettings, sg_id: str, password: str) -> None:
    if find_db_instance(aws, settings.instance_id):
        log.info("Database %s already exists, skipping.", settings.instance_id)
        return
    aws.rds.create_db_instance(
        DBInstanceIdentifier=settings.instance_id,
        DBInstanceClass=settings.instance_class,
        Engine="postgres",
        AllocatedStorage=settings.storage_gb,
        StorageType="gp2",
        MasterUsername=settings.user,
        MasterUserPassword=password,
        DBName=settings.name,
        DBSubnetGroupName=settings.subnet_group_name,
        VpcSecurityGroupIds=[sg_id],
        AvailabilityZone=settings.az_a,
        BackupRetentionPeriod=0,
        MultiAZ=False,
        PubliclyAccessible=False,
        AutoMinorVersionUpgrade=False,
        DeletionProtection=False,
        StorageEncrypted=True,
    )
    log.info("Creating database %s", settings.instance_id)


def write_outputs(db_host: str, sg_id: str, directory: str | Path = ".") -> None:
    (Path(directory) / "db_outputs.env").write_text(
        f"DB_HOST={db_host}\nDB_SECURITY_GROUP_ID={sg_id}\n")


def create_database(settings: DbSettings, aws: AwsClients, directory: str | Path = ".") -> str:
    """Build everything the database needs. Safe to run twice. Returns the endpoint address."""
    log.info("== 1. Default VPC and subnets in both AZs ==")
    vpc_id = network.default_vpc_id(aws)
    subnets = [network.subnet_in_az(aws, vpc_id, az) for az in (settings.az_a, settings.az_b)]

    log.info("== 2. Database security group (port 5432, from the app security group only) ==")
    sg_id = ensure_db_security_group(aws, settings, vpc_id)

    log.info("== 3. DB subnet group ==")
    ensure_subnet_group(aws, settings, subnets)

    log.info("== 4. Database password (random, stored as a SecureString, never printed) ==")
    password = ensure_password(aws, settings)

    log.info("== 5. The PostgreSQL instance (free tier size, no backups) ==")
    ensure_db_instance(aws, settings, sg_id, password)
    del password

    log.info("Waiting for the database to become available (usually 5 to 10 minutes)...")
    aws.rds.get_waiter("db_instance_available").wait(DBInstanceIdentifier=settings.instance_id)

    host = find_db_instance(aws, settings.instance_id)["Endpoint"]["Address"]
    write_outputs(host, sg_id, directory)
    return host


# ---- delete ---------------------------------------------------------------------------
def delete_db_instance(aws: AwsClients, settings: DbSettings) -> None:
    """Delete with no final snapshot and no kept backups, then wait until it is gone."""
    if not find_db_instance(aws, settings.instance_id):
        log.info("Database %s not found, nothing to delete.", settings.instance_id)
        return
    with ignore_errors("DBInstanceNotFound", "DBInstanceNotFoundFault"):
        aws.rds.delete_db_instance(
            DBInstanceIdentifier=settings.instance_id,
            SkipFinalSnapshot=True,
            DeleteAutomatedBackups=True,
        )
    log.info("Waiting for the database to be deleted (a few minutes)...")
    aws.rds.get_waiter("db_instance_deleted").wait(DBInstanceIdentifier=settings.instance_id)


def delete_database(settings: DbSettings, aws: AwsClients, directory: str | Path = ".",
                    sleep=time.sleep) -> None:
    """Remove everything create_database made. Tolerates things that are already gone."""
    log.info("== Deleting the database (no final snapshot, no kept backups) ==")
    delete_db_instance(aws, settings)

    log.info("== Deleting the DB subnet group ==")
    with ignore_errors("DBSubnetGroupNotFoundFault", "DBSubnetGroupNotFound"):
        retry_on({"InvalidDBSubnetGroupStateFault"},
                 lambda: aws.rds.delete_db_subnet_group(
                     DBSubnetGroupName=settings.subnet_group_name),
                 attempts=10, delay=15, sleep=sleep)

    log.info("== Deleting the database security group ==")
    vpc_id = network.default_vpc_id(aws)
    sg_id = network.find_security_group(aws, settings.sg_name, vpc_id)
    if sg_id:
        with ignore_errors("InvalidGroup.NotFound"):
            retry_on({"DependencyViolation"},
                     lambda: aws.ec2.delete_security_group(GroupId=sg_id),
                     attempts=10, delay=15, sleep=sleep)

    log.info("== Deleting the database password parameter ==")
    with ignore_errors("ParameterNotFound"):
        aws.ssm.delete_parameter(Name=settings.password_param)

    (Path(directory) / "db_outputs.env").unlink(missing_ok=True)
    log.info("Database removed.")
