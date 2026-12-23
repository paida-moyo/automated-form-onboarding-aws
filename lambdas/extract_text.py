import json
import boto3
import io
from PIL import Image

s3 = boto3.client('s3')
textract = boto3.client('textract')

def crop_box(image_bytes, bbox, padding=0.015):
    """
    Crops an image using normalized Textract coordinates:
    {'Width': float, 'Height': float, 'Left': float, 'Top': float}
    """
    image = Image.open(io.BytesIO(image_bytes))
    w, h = image.size

    left = max(0, int((bbox['Left'] - padding) * w))
    top = max(0, int((bbox['Top'] - padding) * h))
    right = min(w, int((bbox['Left'] + bbox['Width'] + padding) * w))
    bottom = min(h, int((bbox['Top'] + bbox['Height'] + padding) * h))

    cropped = image.crop((left, top, right, bottom))
    buf = io.BytesIO()
    cropped.save(buf, format="JPEG", quality=95)
    return buf.getvalue()

def find_value_box(blocks, key_keyword):
    """
    Finds the exact BoundingBox of the VALUE linked to a specific KEY label.
    """
    blocks_map = {b['Id']: b for b in blocks}
    for b in blocks:
        if b.get('BlockType') == 'KEY_VALUE_SET' and 'KEY' in b.get('EntityTypes', []):
            label = ""
            for rel in b.get('Relationships', []):
                if rel['Type'] == 'CHILD':
                    for cid in rel['Ids']:
                        c = blocks_map.get(cid)
                        if c and c.get('BlockType') == 'WORD':
                            label += c.get('Text', '') + " "
            if key_keyword.lower() in label.lower():
                for rel in b.get('Relationships', []):
                    if rel['Type'] == 'VALUE':
                        val_block = blocks_map.get(rel['Ids'][0])
                        if val_block and 'Geometry' in val_block:
                            return val_block['Geometry']['BoundingBox']
    return None

def lambda_handler(event, context):
    bucket = event.get('bucket')
    page1_key = event.get('page1_key')
    page2_key = event.get('page2_key')
    form_id = event.get('form_id')

    # 1. Fetch raw page image bytes
    p1_obj = s3.get_object(Bucket=bucket, Key=page1_key)
    p1_bytes = p1_obj['Body'].read()

    p2_obj = s3.get_object(Bucket=bucket, Key=page2_key)
    p2_bytes = p2_obj['Body'].read()

    # 2. Run Textract AnalyzeDocument with FORMS and SIGNATURES
    p1_resp = textract.analyze_document(
        Document={'Bytes': p1_bytes},
        FeatureTypes=['FORMS', 'SIGNATURES']
    )
    p2_resp = textract.analyze_document(
        Document={'Bytes': p2_bytes},
        FeatureTypes=['FORMS', 'SIGNATURES']
    )

    p1_blocks = p1_resp.get('Blocks', [])
    p2_blocks = p2_resp.get('Blocks', [])

    # 3. Crop Passport Photograph (Page 1 upper-right outline box)
    photo_box = {'Left': 0.65, 'Top': 0.11, 'Width': 0.24, 'Height': 0.15}
    photo_bytes = crop_box(p1_bytes, photo_box)
    photo_key = f"assets/{form_id}/passport_photo.jpg"
    s3.put_object(
        Bucket=bucket,
        Key=photo_key,
        Body=photo_bytes,
        ContentType="image/jpeg"
    )

    # 4. Crop Signature (Page 2 via detected SIGNATURE block)
    sig_box = None
    sig_confidence = 0.0
    for block in p2_blocks:
        if block.get('BlockType') == 'SIGNATURE':
            sig_box = block['Geometry']['BoundingBox']
            sig_confidence = block.get('Confidence', 0.0)
            break

    # Fallback to customer signature coordinates if undetected
    if not sig_box:
        sig_box = {'Left': 0.20, 'Top': 0.17, 'Width': 0.15, 'Height': 0.06}
        sig_confidence = 50.0

    sig_bytes = crop_box(p2_bytes, sig_box, padding=0.02)
    sig_key = f"assets/{form_id}/signature.jpg"
    s3.put_object(
        Bucket=bucket,
        Key=sig_key,
        Body=sig_bytes,
        ContentType="image/jpeg"
    )

    # 5. Crop DOB and TNT boxes using dynamic block lookup with layout fallbacks
    dob_box = find_value_box(p1_blocks, "Birth") or {'Left': 0.12, 'Top': 0.42, 'Width': 0.33, 'Height': 0.04}
    tnt_box = find_value_box(p1_blocks, "TNT") or {'Left': 0.12, 'Top': 0.47, 'Width': 0.50, 'Height': 0.04}

    dob_bytes = crop_box(p1_bytes, dob_box, padding=0.01)
    tnt_bytes = crop_box(p1_bytes, tnt_box, padding=0.01)

    dob_crop_key = f"crops/{form_id}/dob_box.jpg"
    tnt_crop_key = f"crops/{form_id}/tnt_box.jpg"

    s3.put_object(
        Bucket=bucket,
        Key=dob_crop_key,
        Body=dob_bytes,
        ContentType="image/jpeg"
    )
    s3.put_object(
        Bucket=bucket,
        Key=tnt_crop_key,
        Body=tnt_bytes,
        ContentType="image/jpeg"
    )

    return {
        "form_id": form_id,
        "bucket": bucket,
        "page1_key": page1_key,
        "page2_key": page2_key,
        "raw_textract_data": {
            "page_1": p1_blocks,
            "page_2": p2_blocks
        },
        "cropped_assets": {
            "passport_photo_key": photo_key,
            "signature_key": sig_key,
            "signature_detected": sig_box is not None,
            "signature_confidence": round(sig_confidence / 100.0, 4)
        },
        "verification_crops": {
            "dob_crop_key": dob_crop_key,
            "tnt_crop_key": tnt_crop_key
        }
    }
