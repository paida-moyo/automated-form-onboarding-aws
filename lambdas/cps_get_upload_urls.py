import json
import datetime
import boto3
import os
from botocore.config import Config

s3_client = boto3.client(
    's3',
    region_name='us-east-1',
    config=Config(signature_version='s3v4')
)

dynamodb = boto3.resource('dynamodb', region_name='us-east-1')

BUCKET_NAME = os.environ.get('RAW_FORMS_BUCKET', 'YOUR_FORMS_BUCKET')
TRACKER_TABLE_NAME = os.environ.get('TRACKER_TABLE', 'Contoso-form-tracker')
tracker_table = dynamodb.Table(TRACKER_TABLE_NAME)

def get_next_business_form_id():
    """
    Atomically increments the counter in Contoso-form-tracker
    and formats the identifier: CPS-ONB-YYYY-XXXXXX
    """
    current_year = datetime.datetime.now(datetime.timezone.utc).year
    counter_key = f"CPS_FORM_COUNTER_{current_year}"

    response = tracker_table.update_item(
        Key={'form_id': counter_key},
        UpdateExpression='ADD form_counter :incr',
        ExpressionAttributeValues={':incr': 1},
        ReturnValues='UPDATED_NEW'
    )
    counter_val = int(response['Attributes']['form_counter'])
    return f"CPS-ONB-{current_year}-{counter_val:06d}"

def lambda_handler(event, context):
    body = {}
    if event.get('body'):
        try:
            body = json.loads(event['body'])
        except Exception:
            pass

    # Use client-provided form_id if passed, otherwise generate sequential business ID
    form_id = body.get('form_id')
    if not form_id:
        form_id = get_next_business_form_id()

    now = datetime.datetime.now(datetime.timezone.utc)
    yyyy = now.strftime("%Y")
    mm = now.strftime("%m")
    dd = now.strftime("%d")

    # Ingestion key convention: forms/{yyyy}/{mm}/{dd}/{form_id}/page-1.jpg and page-2.jpg
    base_prefix = f"forms/{yyyy}/{mm}/{dd}/{form_id}"
    key_page1 = f"{base_prefix}/page-1.jpg"
    key_page2 = f"{base_prefix}/page-2.jpg"

    # Presigned PUT URLs valid for 15 minutes (900 seconds)
    url_page1 = s3_client.generate_presigned_url(
        ClientMethod='put_object',
        Params={
            'Bucket': BUCKET_NAME,
            'Key': key_page1,
            'ContentType': 'image/jpeg'
        },
        ExpiresIn=900
    )

    url_page2 = s3_client.generate_presigned_url(
        ClientMethod='put_object',
        Params={
            'Bucket': BUCKET_NAME,
            'Key': key_page2,
            'ContentType': 'image/jpeg'
        },
        ExpiresIn=900
    )

    return {
        "statusCode": 200,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "POST,OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type,Authorization"
        },
        "body": json.dumps({
            "form_id": form_id,
            "prefix": base_prefix,
            "page1": {
                "key": key_page1,
                "upload_url": url_page1
            },
            "page2": {
                "key": key_page2,
                "upload_url": url_page2
            }
        })
    }
