"""Version-bound Atlassian credentials in Secrets Manager for remote writes."""

import hashlib
import json
import time
from botocore.exceptions import ClientError


def auth_fingerprint(auth):
    return hashlib.sha256(auth.get_auth_header()["Authorization"].encode()).hexdigest()


class CredentialVault:
    def __init__(self, client, prefix):
        self.client = client
        self.prefix = prefix.rstrip("/")

    def publish(self, owner, auth):
        name = self.prefix + "/" + owner
        auth.get_auth_header()
        value = {
            "access_token": auth.session.access_token,
            "expires_at": auth.session.expires_at,
            "fingerprint": auth_fingerprint(auth),
        }
        try:
            current = self.client.get_secret_value(
                SecretId=name, VersionStage="AWSCURRENT"
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            result = self.client.create_secret(
                Name=name, SecretString=json.dumps(value)
            )
        else:
            if json.loads(current["SecretString"]) == value:
                result = current
            else:
                result = self.client.put_secret_value(
                    SecretId=name, SecretString=json.dumps(value)
                )
        return {"secret_id": result["ARN"], "secret_version": result["VersionId"]}

    def invalidate(self, owner):
        try:
            self.client.put_secret_value(
                SecretId=self.prefix + "/" + owner, SecretString='{"revoked":true}'
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ResourceNotFoundException":
                raise


class VersionedSecretAuth:
    def __init__(self, client, record):
        self.client = client
        self.record = record

    def get_auth_header(self):
        if time.time() >= self.record["expires_at"]:
            raise RuntimeError("Approval expired.")
        current = self.client.get_secret_value(
            SecretId=self.record["secret_id"], VersionStage="AWSCURRENT"
        )
        data = json.loads(current["SecretString"])
        if current["VersionId"] != self.record["secret_version"] or data.get("revoked"):
            raise RuntimeError(
                "Atlassian authentication changed. Prepare a new action."
            )
        if data["expires_at"] and time.time() + 60 >= data["expires_at"]:
            raise RuntimeError("Atlassian authentication expired.")
        header = "Bearer " + data["access_token"]
        if (
            hashlib.sha256(header.encode()).hexdigest()
            != self.record["auth_fingerprint"]
        ):
            raise RuntimeError(
                "Atlassian authentication does not match the approved action."
            )
        return {"Authorization": header}
