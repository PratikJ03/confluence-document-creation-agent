"""Durable approval records; no agent objects or OAuth tokens are stored here."""

import json
import time
from botocore.exceptions import ClientError


class SQLiteApprovalStore:
    def __init__(self, state):
        self.state = state

    def create(self, record):
        self.state.put("approval", record["id"], record, 7 * 86400)

    def get(self, identifier, owner):
        record = self.state.get("approval", identifier)
        return record if record and record["owner"] == owner else None

    def transition(
        self, identifier, owner, expected, target, *, changes=None, live=True
    ):
        def update(record):
            if record["owner"] != owner or record["status"] != expected:
                return False
            if live and record["expires_at"] <= int(time.time()):
                return False
            record.update(changes or {})
            record["status"] = target
            return True

        return self.state.mutate("approval", identifier, update)


class DynamoApprovalStore:
    def __init__(self, table):
        self.table = table

    def create(self, record):
        self.table.put_item(
            Item=self._item(record), ConditionExpression="attribute_not_exists(id)"
        )

    @staticmethod
    def _item(record):
        return {
            "id": record["id"],
            "owner": record["owner"],
            "status": record["status"],
            "expires_at": record["expires_at"],
            "purge_at": record["expires_at"] + 7 * 86400,
            "payload": json.dumps(record),
        }

    def get(self, identifier, owner):
        item = self.table.get_item(Key={"id": identifier}, ConsistentRead=True).get(
            "Item"
        )
        return json.loads(item["payload"]) if item and item["owner"] == owner else None

    def transition(
        self, identifier, owner, expected, target, *, changes=None, live=True
    ):
        record = self.get(identifier, owner)
        if not record or record["status"] != expected:
            return None
        record.update(changes or {})
        record["status"] = target
        names = {"#status": "status", "#owner": "owner"}
        values = {":expected": expected, ":owner": owner}
        condition = "#status = :expected AND #owner = :owner"
        if live:
            condition += " AND expires_at > :now"
            values[":now"] = int(time.time())
        try:
            self.table.put_item(
                Item=self._item(record),
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise
        return record
