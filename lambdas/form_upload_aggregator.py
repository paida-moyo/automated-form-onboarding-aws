import json
import os
import boto3
from botocore.exceptions import ClientError

s3_client = boto3.client('s3')
sfn_client = boto3.client('stepfunctions')

# STATE_MACHINE_ARN read from Environment Variables
STATE_MACHINE_ARN = os.environ.get('STATE_MACHINE_ARN')

def lambda_handler(event, context):
    detail = event.get('detail', {})
    bucket_name = detail.get('bucket', {}).get('name')
    object_key = detail.get('object', {}).get('key')

    if not bucket_name or not object_key:
        return {"statusCode": 400, "body": "Invalid event structure."}

    # Expected key structure: forms/{yyyy}/{mm}/{dd}/{form_id}/page-X.jpg
    parts = object_key.split('/')
    if len(parts) < 5:
        return {"statusCode": 200, "body": "Path does not match prefix requirement."}

    form_prefix = "/".join(parts[:-1]) + "/"  # e.g., forms/2026/10/18/CPS-ONB-2026-000147/
    form_id = parts[4]

    # Check S3 to see which pages exist under this form_id prefix
    response = s3_client.list_objects_v2(Bucket=bucket_name, Prefix=form_prefix)
    existing_keys = [obj['Key'] for obj in response.get('Contents', [])]

    page1_key = f"{form_prefix}page-1.jpg"
    page2_key = f"{form_prefix}page-2.jpg"

    # Only attempt to start Step Functions when BOTH page-1.jpg and page-2.jpg exist
    if page1_key in existing_keys and page2_key in existing_keys:
        print(f"Both pages present for form_id: {form_id}. Triggering state machine...")

        payload = {
            "form_id": form_id,
            "bucket": bucket_name,
            "page1_key": page1_key,
            "page2_key": page2_key
        }

        # Deterministic execution name guarantees Step Functions starts only once per form_id
        deterministic_execution_name = f"Execution-{form_id}"

        try:
            sfn_response = sfn_client.start_execution(
                stateMachineArn=STATE_MACHINE_ARN,
                name=deterministic_execution_name,
                input=json.dumps(payload)
            )
            print(f"Triggered execution: {sfn_response['executionArn']}")
            return {"statusCode": 200, "body": f"Triggered execution: {sfn_response['executionArn']}"}

        except ClientError as e:
            if e.response['Error']['Code'] == 'ExecutionAlreadyExists':
                print(f"Execution {deterministic_execution_name} already started by the concurrent page trigger. Skipping duplicate.")
                return {"statusCode": 200, "body": "Execution already running."}
            else:
                raise e
    else:
        print(f"Waiting for both pages for form_id: {form_id}. Existing files: {existing_keys}")
        return {"statusCode": 200, "body": "Waiting for remaining page(s)."}
