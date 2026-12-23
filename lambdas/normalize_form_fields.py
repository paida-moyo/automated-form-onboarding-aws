import json
import boto3

s3 = boto3.client('s3')
bedrock_runtime = boto3.client('bedrock-runtime', region_name='us-east-1')

# 1. Define the extract_onboarding_fields tool schema
ONBOARDING_TOOL_SPEC = {
    "toolSpec": {
        "name": "extract_onboarding_fields",
        "description": (
            "Extracts, standardizes, and evaluates confidence for customer-authored pension onboarding fields. "
            "Excludes any internal administrative or 'For Official Use Only' data."
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "first_name": {"type": "string"},
                    "middle_name": {"type": "string", "description": "Applicant middle name or empty string if absent."},
                    "surname": {"type": "string"},
                    "occupation": {"type": "string"},
                    "date_of_birth": {
                        "type": "string",
                        "description": "Normalized YYYY-MM-DD date verified strictly against the cropped box image."
                    },
                    "gender": {
                        "type": "string",
                        "enum": ["Male", "Female", "Other"]
                    },
                    "tnt_number": {
                        "type": "string",
                        "pattern": "^[0-9]{10}$",
                        "description": "Exact 10-digit TNT number verified against the cropped box image. If any digit is illegible or occluded, return an empty string."
                    },
                    "account_type": {
                        "type": "string",
                        "enum": ["Classic", "Regular", "Premium", "Retirement Savings"]
                    },
                    "preferred_means_of_contact": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["SMS", "Email", "WhatsApp", "Post", "Phone"]
                        },
                        "description": "Array of all selected contact methods."
                    },
                    "mobile_number": {"type": "string"},
                    "email_address": {"type": "string"},
                    "address_line_1": {"type": "string"},
                    "address_line_2": {"type": "string"},
                    "declaration_signed": {
                        "type": "boolean",
                        "description": "True if customer declaration box is marked or contains a signature, otherwise False."
                    },
                    "date_signed": {"type": "string", "description": "DD/MM/YYYY or YYYY-MM-DD"},
                    "field_confidences": {
                        "type": "object",
                        "description": "Self-reported confidence score between 0.00 and 1.00 for each field. Assign < 0.70 if any character was ambiguous or guessed.",
                        "properties": {
                            "first_name": {"type": "number"},
                            "middle_name": {"type": "number"},
                            "surname": {"type": "number"},
                            "occupation": {"type": "number"},
                            "date_of_birth": {"type": "number"},
                            "gender": {"type": "number"},
                            "tnt_number": {"type": "number"},
                            "account_type": {"type": "number"},
                            "preferred_means_of_contact": {"type": "number"},
                            "mobile_number": {"type": "number"},
                            "email_address": {"type": "number"},
                            "address_line_1": {"type": "number"},
                            "address_line_2": {"type": "number"},
                            "declaration_signed": {"type": "number"},
                            "date_signed": {"type": "number"}
                        },
                        "required": ["date_of_birth", "tnt_number", "first_name", "surname", "declaration_signed"]
                    }
                },
                "required": [
                    "first_name",
                    "surname",
                    "date_of_birth",
                    "gender",
                    "tnt_number",
                    "account_type",
                    "preferred_means_of_contact",
                    "mobile_number",
                    "email_address",
                    "address_line_1",
                    "declaration_signed",
                    "field_confidences"
                ]
            }
        }
    }
}

# Banned keywords for administrative / official sections
EXCLUDED_OFFICIAL_KEYWORDS = [
    "official use",
    "office use",
    "internal use",
    "verified by",
    "approver signature",
    "branch code",
    "processing officer"
]

def is_official_block(text):
    text_lower = text.lower()
    return any(keyword in text_lower for keyword in EXCLUDED_OFFICIAL_KEYWORDS)

def extract_kv_pairs(blocks):
    blocks_map = {b['Id']: b for b in blocks}
    key_map = {}
    value_map = {}

    for b in blocks:
        if b.get('BlockType') == 'KEY_VALUE_SET':
            if 'KEY' in b.get('EntityTypes', []):
                key_map[b['Id']] = b
            elif 'VALUE' in b.get('EntityTypes', []):
                value_map[b['Id']] = b

    def get_child_value(result):
        text_parts = []
        selection_parts = []
        if 'Relationships' in result:
            for relationship in result['Relationships']:
                if relationship['Type'] == 'CHILD':
                    for child_id in relationship['Ids']:
                        child = blocks_map.get(child_id)
                        if not child:
                            continue
                        block_type = child.get('BlockType')
                        if block_type == 'WORD':
                            text_parts.append(child.get('Text', ''))
                        elif block_type == 'SELECTION_ELEMENT':
                            selection_parts.append(child.get('SelectionStatus', ''))
        if text_parts:
            return " ".join(text_parts).strip()
        elif selection_parts:
            return ", ".join(selection_parts).strip()
        return ""

    extracted = {}
    for key_id, key_block in key_map.items():
        k_text = get_child_value(key_block)

        # Explicit exclusion: Skip any "For Official Use Only" section
        if not k_text or is_official_block(k_text):
            continue

        v_text = ""
        conf = key_block.get('Confidence', 100.0)

        if 'Relationships' in key_block:
            for rel in key_block['Relationships']:
                if rel['Type'] == 'VALUE':
                    for val_id in rel['Ids']:
                        val_block = value_map.get(val_id)
                        if val_block:
                            v_text = get_child_value(val_block)
                            conf = (conf + val_block.get('Confidence', 100.0)) / 2

        extracted[k_text] = {
            "value": v_text,
            "confidence": round(conf / 100.0, 4)
        }
    return extracted

def match_textract_confidence(field_name, raw_kvs):
    field_lower = field_name.replace("_", " ").lower()
    for raw_k, raw_v in raw_kvs.items():
        if field_lower in raw_k.lower():
            return raw_v['confidence']
    return 0.90

def lambda_handler(event, context):
    form_id = event.get('form_id')
    bucket = event.get('bucket')
    raw_data = event.get('raw_textract_data', {})
    cropped_assets = event.get('cropped_assets', {})
    verification_crops = event.get('verification_crops', {})

    # 1. Parse raw Textract Key-Value blocks (filtering official sections)
    p1_kvs = extract_kv_pairs(raw_data.get('page_1', []))
    p2_kvs = extract_kv_pairs(raw_data.get('page_2', []))
    combined_raw_kvs = {**p1_kvs, **p2_kvs}

    # 2. Fetch the DOB and TNT cropped image bytes from S3
    dob_crop_bytes = b""
    tnt_crop_bytes = b""
    if bucket and verification_crops.get('dob_crop_key'):
        dob_crop_bytes = s3.get_object(Bucket=bucket, Key=verification_crops['dob_crop_key'])['Body'].read()
    if bucket and verification_crops.get('tnt_crop_key'):
        tnt_crop_bytes = s3.get_object(Bucket=bucket, Key=verification_crops['tnt_crop_key'])['Body'].read()

    # 3. Construct Bedrock Converse multimodal prompt with anti-hallucination constraints
    system_prompts = [{
        "text": (
            "You are a strict pension compliance data extraction engine. "
            "Your objective is zero silent errors.\n"
            "- Cross-check the segmented image crop for TNT Number digit-by-digit. It must be exactly 10 digits. "
            "If any digit is blurry, occluded, ambiguous, or cut off, output an empty string and set tnt_number confidence <= 0.60. NEVER hallucinate digits.\n"
            "- Cross-check Date of Birth with the visual crop and output strictly in YYYY-MM-DD format.\n"
            "- Checkboxes: only include contact methods that have a positive selection check/mark.\n"
            "- Do not process or output data from 'For Official Use Only' sections.\n"
            "- You must return self-reported confidence scores (0.00 to 1.00) for every field in 'field_confidences'."
        )
    }]

    prompt_text = (
        f"Extract and standardize the customer-authored onboarding fields using the tool extract_onboarding_fields.\n\n"
        f"Raw Textract OCR Key-Values:\n{json.dumps(combined_raw_kvs, indent=2)}\n\n"
        f"Signature Detected by OCR: {cropped_assets.get('signature_detected', False)}\n"
        f"Signature Confidence: {cropped_assets.get('signature_confidence', 0.0)}"
    )

    message_content = [{"text": prompt_text}]

    if dob_crop_bytes:
        message_content.extend([
            {"text": "Date of Birth Cropped Box Image:"},
            {
                "image": {
                    "format": "jpeg",
                    "source": {"bytes": dob_crop_bytes}
                }
            }
        ])
    if tnt_crop_bytes:
        message_content.extend([
            {"text": "TNT Number 10-Digit Segmented Box Crop Image:"},
            {
                "image": {
                    "format": "jpeg",
                    "source": {"bytes": tnt_crop_bytes}
                }
            }
        ])

    # 4. Invoke Bedrock Converse API with forced tool use
    model_id = "us.anthropic.claude-sonnet-4-6"

    converse_params = {
        "modelId": model_id,
        "system": system_prompts,
        "messages": [{"role": "user", "content": message_content}],
        "toolConfig": {
            "tools": [ONBOARDING_TOOL_SPEC],
            "toolChoice": {
                "tool": {
                    "name": "extract_onboarding_fields"
                }
            }
        },
        "inferenceConfig": {"temperature": 0.0, "maxTokens": 2048}
    }

    response = bedrock_runtime.converse(**converse_params)

    # 5. Extract parsed arguments from the forced tool call
    stop_reason = response.get('stopReason')
    tool_use_block = None
    for content_block in response['output']['message']['content']:
        if 'toolUse' in content_block:
            tool_use_block = content_block['toolUse']
            break

    if not tool_use_block:
        raise ValueError(f"Bedrock did not trigger tool. Stop reason: {stop_reason}")

    extracted_fields = tool_use_block['input']
    bedrock_confidences = extracted_fields.pop('field_confidences', {})

    # 6. Apply Two-Tier Confidence Logic: min(Textract, Bedrock)
    two_tier_confidences = {}
    total_min_conf = 0.0
    scored_field_count = 0

    # Fields that should not drag down document confidence if legitimately unpopulated
    optional_fields = {"middle_name", "address_line_2"}

    for field_name, field_val in extracted_fields.items():
        bedrock_c = bedrock_confidences.get(field_name, 0.95)
        textract_c = match_textract_confidence(field_name, combined_raw_kvs)
        min_c = round(min(textract_c, bedrock_c), 4)

        two_tier_confidences[field_name] = {
            "value": field_val,
            "confidence": min_c,
            "tier_breakdown": {
                "textract_confidence": textract_c,
                "bedrock_confidence": bedrock_c
            }
        }

        # Exclude empty optional fields from penalizing the form score
        if field_name in optional_fields and (field_val == "" or field_val is None):
            continue

        total_min_conf += min_c
        scored_field_count += 1

    overall_confidence = round(total_min_conf / scored_field_count, 4) if scored_field_count > 0 else 0.0

    return {
        "form_id": form_id,
        "bucket": bucket,
        "extracted_fields": extracted_fields,
        "field_evaluations": two_tier_confidences,
        "overall_confidence": overall_confidence,
        "cropped_assets": cropped_assets,
        "verification_crops": verification_crops
    }
