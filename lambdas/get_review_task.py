import json
import boto3
from botocore.config import Config

dynamodb = boto3.resource('dynamodb')
tasks_table = dynamodb.Table('PensionReviewTasks')

s3 = boto3.client('s3', region_name='us-east-1', config=Config(signature_version='s3v4'))
BUCKET_NAME = 'YOUR_FORMS_BUCKET'

CORS_HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers": "*"
}

def extract_s3_key(val, default_key):
    """
    Strips raw s3:// or https:// prefixes to guarantee a clean relative S3 key.
    """
    if not val:
        return default_key
    val = str(val).strip()
    if val.startswith("s3://"):
        parts = val.replace("s3://", "").split("/", 1)
        return parts[1] if len(parts) > 1 else default_key
    if "amazonaws.com/" in val:
        clean = val.split("amazonaws.com/", 1)[1].split("?")[0]
        return clean.lstrip("/")
    return val

def generate_presigned_view_url(key):
    """
    Dynamically generates an authenticated presigned GET URL with explicit MIME type.
    """
    if not key:
        return None
    try:
        url = s3.generate_presigned_url(
            'get_object',
            Params={
                'Bucket': BUCKET_NAME,
                'Key': key,
                'ResponseContentType': 'image/jpeg'
            },
            ExpiresIn=3600  # Valid for 1 hour from fetch time
        )
        return url
    except Exception as err:
        print(f"Error generating presigned URL for key '{key}': {err}")
        return None

def lambda_handler(event, context):
    print("Received event:", json.dumps(event))

    path_params = event.get('pathParameters') or {}
    query_params = event.get('queryStringParameters') or {}

    form_id = path_params.get('form_id') or query_params.get('form_id')

    if not form_id:
        return {
            "statusCode": 400,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": "Missing form_id parameter in path or query"})
        }

    form_id = str(form_id).strip()

    try:
        res = tasks_table.get_item(Key={'form_id': form_id})
        item = res.get('Item')

        if not item:
            return {
                "statusCode": 404,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": f"Task not found for form_id: {form_id}"})
            }

        # ------------------------------------------------------------------
        # 1. Full Scan Form Pages (for the "Full Scan" viewer)
        # ------------------------------------------------------------------
        raw_p1 = (
            item.get('page1_key')
            or item.get('page1_s3_key')
            or item.get('page1_url')
            or f"forms/{form_id}/page-1.jpg"
        )
        raw_p2 = (
            item.get('page2_key')
            or item.get('page2_s3_key')
            or item.get('page2_url')
            or f"forms/{form_id}/page-2.jpg"
        )

        clean_page1_key = extract_s3_key(raw_p1, f"forms/{form_id}/page-1.jpg")
        clean_page2_key = extract_s3_key(raw_p2, f"forms/{form_id}/page-2.jpg")

        page1_fresh_url = generate_presigned_view_url(clean_page1_key)
        page2_fresh_url = generate_presigned_view_url(clean_page2_key)

        # Assign full scan aliases
        item['full_scan_url'] = page1_fresh_url
        item['page1_url'] = page1_fresh_url
        item['page1_view_url'] = page1_fresh_url
        item['page_1_url'] = page1_fresh_url
        item['page2_url'] = page2_fresh_url
        item['page2_view_url'] = page2_fresh_url
        item['page_2_url'] = page2_fresh_url

        if 'full_scan' not in item or not isinstance(item['full_scan'], dict):
            item['full_scan'] = {}
        item['full_scan']['page_1'] = page1_fresh_url
        item['full_scan']['page_2'] = page2_fresh_url

        # ------------------------------------------------------------------
        # 2. Verification Crops (DOB, TNT box crops)
        # ------------------------------------------------------------------
        verification_crops = item.get('verification_crops') or {}
        raw_dob = verification_crops.get('dob_box_key') or item.get('dob_key') or f"crops/{form_id}/dob_box.jpg"
        raw_tnt = verification_crops.get('tnt_box_key') or item.get('tnt_key') or f"crops/{form_id}/tnt_box.jpg"

        clean_dob_key = extract_s3_key(raw_dob, f"crops/{form_id}/dob_box.jpg")
        clean_tnt_key = extract_s3_key(raw_tnt, f"crops/{form_id}/tnt_box.jpg")

        dob_fresh_url = generate_presigned_view_url(clean_dob_key)
        tnt_fresh_url = generate_presigned_view_url(clean_tnt_key)

        # ------------------------------------------------------------------
        # 3. Cropped Assets (Passport & Signature)
        # ------------------------------------------------------------------
        cropped_assets = item.get('cropped_assets') or {}
        raw_passport = (
            cropped_assets.get('passport_photo_key')
            or cropped_assets.get('passport_key')
            or cropped_assets.get('passport_photo_url')
            or item.get('passport_photo_key')
            or item.get('passport_key')
            or item.get('passport_photo_url')
            or f"assets/{form_id}/passport_photo.jpg"
        )
        raw_signature = (
            cropped_assets.get('signature_key')
            or cropped_assets.get('signature_url')
            or item.get('signature_key')
            or item.get('signature_url')
            or f"assets/{form_id}/signature.jpg"
        )

        clean_passport_key = extract_s3_key(raw_passport, f"assets/{form_id}/passport_photo.jpg")
        clean_signature_key = extract_s3_key(raw_signature, f"assets/{form_id}/signature.jpg")

        print(f"Signing Page 1 Key: {clean_page1_key}")
        print(f"Signing Passport Key: {clean_passport_key}")
        print(f"Signing Signature Key: {clean_signature_key}")

        passport_fresh_url = generate_presigned_view_url(clean_passport_key)
        signature_fresh_url = generate_presigned_view_url(clean_signature_key)

        # ------------------------------------------------------------------
        # 4. Populate 'verification_crops' (Used by the "Flagged Crops" tab)
        # ------------------------------------------------------------------
        if 'verification_crops' not in item or not isinstance(item['verification_crops'], dict):
            item['verification_crops'] = {}

        item['verification_crops']['dob_crop_url'] = dob_fresh_url
        item['verification_crops']['tnt_crop_url'] = tnt_fresh_url
        item['verification_crops']['dob_box_url'] = dob_fresh_url
        item['verification_crops']['tnt_box_url'] = tnt_fresh_url

        item['verification_crops']['passport_photo_url'] = passport_fresh_url
        item['verification_crops']['passport_crop_url'] = passport_fresh_url
        item['verification_crops']['passport_url'] = passport_fresh_url
        item['verification_crops']['passport_box_url'] = passport_fresh_url

        item['verification_crops']['signature_url'] = signature_fresh_url
        item['verification_crops']['signature_crop_url'] = signature_fresh_url
        item['verification_crops']['signature_box_url'] = signature_fresh_url

        # Root-level fallbacks
        item['dob_crop_url'] = dob_fresh_url
        item['tnt_crop_url'] = tnt_fresh_url
        item['passport_photo_url'] = passport_fresh_url
        item['passport_url'] = passport_fresh_url
        item['passport_crop_url'] = passport_fresh_url
        item['signature_url'] = signature_fresh_url
        item['signature_crop_url'] = signature_fresh_url

        # ------------------------------------------------------------------
        # 5. Populate 'cropped_assets' (Used by the "Assets" tab)
        # ------------------------------------------------------------------
        if 'cropped_assets' not in item or not isinstance(item['cropped_assets'], dict):
            item['cropped_assets'] = {}

        item['cropped_assets']['passport_photo_url'] = passport_fresh_url
        item['cropped_assets']['passport_url'] = passport_fresh_url
        item['cropped_assets']['signature_url'] = signature_fresh_url
        item['cropped_assets']['signature_crop_url'] = signature_fresh_url

        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps(item, default=str)
        }

    except Exception as e:
        print(f"Error fetching task: {str(e)}")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }
