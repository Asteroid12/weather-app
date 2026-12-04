"""A tiny key-value store with expiry. MemoryStore for local runs and tests, DynamoStore on AWS.

DynamoDB layout (one table per tier): partition key "pk" (string), the value as a JSON string in
"data", and "expiresAt" (epoch seconds) used as the table's TTL attribute. TTL deletion can lag,
so reads also check expiresAt themselves.
"""
from __future__ import annotations

import json
import threading
import time


class MemoryStore:
    def __init__(self, clock=time.time):
        self._items: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.clock = clock

    def get(self, key: str):
        with self._lock:
            item = self._items.get(key)
            if item and item["expires_at"] > self.clock():
                return item["value"]
            return None

    def put(self, key: str, value, ttl_seconds: int) -> None:
        with self._lock:
            self._items[key] = {"value": value, "expires_at": self.clock() + ttl_seconds}

    def increment(self, key: str, limit: int, ttl_seconds: int) -> bool:
        """Add one to a counter unless it has reached `limit`. True if the increment happened."""
        with self._lock:
            item = self._items.get(key)
            if not item or item["expires_at"] <= self.clock():
                item = {"value": 0, "expires_at": self.clock() + ttl_seconds}
            if item["value"] >= limit:
                return False
            item["value"] += 1
            self._items[key] = item
            return True


class DynamoStore:
    def __init__(self, table: str, region: str, clock=time.time, client=None):
        import boto3
        self.table = table
        self.clock = clock
        self.client = client or boto3.client("dynamodb", region_name=region)

    def get(self, key: str):
        item = self.client.get_item(TableName=self.table, Key={"pk": {"S": key}}).get("Item")
        if not item or "data" not in item or int(item["expiresAt"]["N"]) <= self.clock():
            return None
        return json.loads(item["data"]["S"])

    def put(self, key: str, value, ttl_seconds: int) -> None:
        self.client.put_item(TableName=self.table, Item={
            "pk": {"S": key},
            "data": {"S": json.dumps(value)},
            "expiresAt": {"N": str(int(self.clock() + ttl_seconds))},
        })

    def increment(self, key: str, limit: int, ttl_seconds: int) -> bool:
        """Atomic: the condition and the add happen in one DynamoDB request, so two racing
        requests can never both pass the limit. Each counter key includes its time window."""
        from botocore.exceptions import ClientError
        try:
            self.client.update_item(
                TableName=self.table,
                Key={"pk": {"S": key}},
                UpdateExpression="ADD n :one SET expiresAt = if_not_exists(expiresAt, :exp)",
                ConditionExpression="attribute_not_exists(n) OR n < :limit",
                ExpressionAttributeValues={
                    ":one": {"N": "1"},
                    ":limit": {"N": str(limit)},
                    ":exp": {"N": str(int(self.clock() + ttl_seconds))},
                },
            )
            return True
        except ClientError as err:
            if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
