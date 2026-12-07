"""Daily, independently restorable SQLite snapshots in private object storage."""

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from .accounts import Accounts
from .recovery import backup_workspace, copy_accounts, restore_workspace
from .store import Store


def snapshot_to_bucket(store: Store) -> None:
    upload_verified(
        f"tracegraph/{store.workspace}/",
        lambda snapshot: backup_workspace(store, snapshot),
        lambda downloaded, root: restore_workspace(Store(root / "restore", store.workspace), downloaded),
    )


def snapshot_accounts_to_bucket(accounts: Accounts):
    def restore(downloaded, root):
        recovered = Accounts(root / "restore")
        copy_accounts(downloaded, recovered.path)
        return {key: Store(accounts.root, key, personal=True) for key in recovered.stores()}

    return upload_verified(
        "tracegraph/_accounts/",
        lambda snapshot: copy_accounts(accounts.path, snapshot),
        restore,
    )


def upload_verified(prefix, snapshot_to, restore_from):
    import boto3
    from botocore.config import Config

    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ["TRACEGRAPH_BUCKET_ENDPOINT"],
        region_name=os.environ["TRACEGRAPH_BUCKET_REGION"],
        aws_access_key_id=os.environ["TRACEGRAPH_BUCKET_ACCESS_KEY"],
        aws_secret_access_key=os.environ["TRACEGRAPH_BUCKET_SECRET_KEY"],
        config=Config(
            s3={"addressing_style": "virtual"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            connect_timeout=5,
            read_timeout=30,
            retries={"total_max_attempts": 3},
        ),
    )
    bucket = os.environ["TRACEGRAPH_BUCKET_NAME"]
    stamp = datetime.now(timezone.utc).date().isoformat()
    key = f"{prefix}{stamp}.backup"

    with TemporaryDirectory(prefix="tracegraph-bucket-") as temp:
        root = Path(temp)
        snapshot = root / "snapshot.backup"
        downloaded = root / "downloaded.backup"
        snapshot_to(snapshot)
        s3.upload_file(str(snapshot), bucket, key)
        s3.download_file(bucket, key, str(downloaded))
        result = restore_from(downloaded, root)

    pattern = re.compile(re.escape(prefix) + r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.backup")
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    snapshots = sorted(
        (item["Key"] for page in pages for item in page.get("Contents", []) if pattern.fullmatch(item["Key"])),
        reverse=True,
    )
    for expired in snapshots[7:]:
        s3.delete_object(Bucket=bucket, Key=expired)
    return result
