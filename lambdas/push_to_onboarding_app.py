import json
import boto3
from datetime import datetime, timezone
from botocore.exceptions import ClientError

dynamodb = boto3.resource('dynamodb')
applications_table = dynamodb.Table('PensionApplications')

def lambda_handler(event, context):
    print("Received onboarding payload:", json.dumps(event))

    form_id = event.get('form_id')
    if not form_id:
        raise ValueError("Missing form_id in payload")

    form_id = str(form_id).strip()

    # 1. Base machine extraction
    extracted_fields = event.get('extracted_fields') or {}

    # 2. Extract human review results
    human_review = event.get('human_review_result') or {}
    corrected_fields = human_review.get('corrected_fields') or event.get('corrected_fields') or {}
    reviewer_id = human_review.get('reviewer_id') or event.get('reviewer_id') or 'SYSTEM_AUTO'

    # 3. Merge field data
    applicant_data = {**extracted_fields, **corrected_fields}

    # 4. Extract asset S3 keys (support both nested cropped_assets and root-level keys)
    cropped_assets = event.get('cropped_assets') or {}
    passport_key = (
        event.get('passport_photo_s3_key')
        or cropped_assets.get('passport_photo_key')
        or f"assets/{form_id}/passport_photo.jpg"
    )
    signature_key = (
        event.get('signature_s3_key')
        or cropped_assets.get('signature_key')
        or f"assets/{form_id}/signature.jpg"
    )
    overall_confidence = event.get('overall_confidence')

    delivery_time = datetime.now(timezone.utc).isoformat()

    # 5. Build full root-level item
    item = {
        'form_id': form_id,
        'status': 'ONBOARDED',
        'onboarded_by': reviewer_id,
        'delivered_at': delivery_time,
        'idempotency_key': f"ONBOARD_{form_id}",
        'passport_photo_s3_key': passport_key,
        'signature_s3_key': signature_key,
        **applicant_data
    }

    if overall_confidence is not None:
        item['overall_confidence'] = str(overall_confidence)

    try:
        response = applications_table.put_item(Item=item)

        return {
            "statusCode": 200,
            "form_id": form_id,
            "delivery_status": "DELIVERED_SUCCESSFULLY",
            "idempotency_key": f"ONBOARD_{form_id}",
            "onboarded_by": reviewer_id,
            "passport_photo_s3_key": passport_key,
            "signature_s3_key": signature_key,
            "timestamp": delivery_time
        }

    except ClientError as e:
        print(f"DynamoDB delivery error: {e.response['Error']['Message']}")
        raise e
