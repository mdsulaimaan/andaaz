"""GET /health - a tiny check that the API and Lambda are working."""

import json


def handler(event, context):
    # API Gateway passes the request in `event`; we don't need it here.
    # We return a status code, a header and a JSON body.
    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({"ok": True}),
    }
