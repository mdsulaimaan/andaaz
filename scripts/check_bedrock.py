"""Check whether Bedrock (Amazon Nova Lite) works in Sydney for this account.

Sends "Say OK" to amazon.nova-lite-v1:0 in ap-southeast-2, called in-region
(no cross-Region inference profile), and prints the reply or the exact error.

Run it with your normal `aws login` session:
    .venv/bin/python scripts/check_bedrock.py
"""

import sys

import boto3

MODEL_ID = "amazon.nova-lite-v1:0"
REGION = "ap-southeast-2"


def main():
    session = boto3.Session(region_name=REGION)
    who = session.client("sts").get_caller_identity()["Arn"]
    print(f"Calling {MODEL_ID} in {REGION} as {who}")

    client = session.client("bedrock-runtime")
    try:
        reply = client.converse(
            modelId=MODEL_ID,
            messages=[{"role": "user", "content": [{"text": "Say OK"}]}],
            inferenceConfig={"maxTokens": 10},
        )
    except Exception as error:  # print exactly what AWS said
        print(f"ERROR: {type(error).__name__}: {error}")
        return 1

    text = reply["output"]["message"]["content"][0]["text"]
    print(f"Reply: {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
