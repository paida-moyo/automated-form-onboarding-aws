import json
from decimal import Decimal
import boto3

s3 = boto3.client('s3')
dynamodb = boto3.resource('dynamodb')
tasks_table = dynamodb.Table('PensionReviewTasks')

def get_presigned_url(bucket, key, expires_in=86400):
    if not bucket or not key:
        return ""
    return s3.generate_presigned_url(
        'get_object',
        Params={'Bucket': bucket, 'Key': key},
        ExpiresIn=expires_in
    )

def lambda_handler(event, context):
    task_token = event['TaskToken']
    # Convert all nested float values to Decimal to satisfy boto3 DynamoDB type requirements
    input_data = json.loads(json.dumps(event['Input']), parse_float=Decimal)

    bucket = input_data.get('bucket')
    form_id = input_data.get('form_id')
    extracted = input_data.get('extracted_fields', {})
    v_crops = input_data.get('verification_crops', {})
    c_assets = input_data.get('cropped_assets', {})

    # Generate presigned URLs for reviewer UI
    dob_url = get_presigned_url(bucket, v_crops.get('dob_crop_key'))
    tnt_url = get_presigned_url(bucket, v_crops.get('tnt_crop_key'))
    page1_url = get_presigned_url(bucket, input_data.get('page1_key'))

    tasks_table.put_item(
        Item={
            'form_id': form_id,
            'task_token': task_token,
            'status': 'PENDING_REVIEW',
            'overall_confidence': input_data.get('overall_confidence', Decimal('0')),
            'extracted_fields': extracted,
            'field_evaluations': input_data.get('field_evaluations', {}),
            'dob_crop_url': dob_url,
            'tnt_crop_url': tnt_url,
            'page1_url': page1_url,
            'passport_photo_key': c_assets.get('passport_photo_key', ''),
            'signature_key': c_assets.get('signature_key', '')
        }
    )

    return {"status": "TASK_QUEUED", "form_id": form_id}
