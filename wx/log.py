"""One JSON object per log line. Never pass an email address, gender, or a secret."""
import datetime as dt
import json
import sys


def log(event: str, **fields) -> None:
    record = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(), "event": event, **fields}
    print(json.dumps(record, default=str), file=sys.stdout, flush=True)
