"""AWS sessions for backend adapters; runtime roles use the standard credential chain."""

import boto3
from botocore.config import Config
from backend import config


def aws_session():
    kwargs = {"region_name": config.AWS_REGION}
    if config.AWS_ACCESS_KEY_ID and config.AWS_SECRET_ACCESS_KEY:
        kwargs.update(
            aws_access_key_id=config.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=config.AWS_SECRET_ACCESS_KEY,
        )
        if config.AWS_SESSION_TOKEN:
            kwargs["aws_session_token"] = config.AWS_SESSION_TOKEN
    return boto3.Session(**kwargs)


def aws_client(service, *, read_timeout=30):
    return aws_session().client(
        service,
        config=Config(
            connect_timeout=10,
            read_timeout=read_timeout,
            retries={"total_max_attempts": 1},
        ),
    )
