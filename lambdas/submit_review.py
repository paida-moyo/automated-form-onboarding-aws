import json
import boto3
from datetime import datetime, timezone

dynamodb = boto3.resource('dynamodb')
tasks_table = dynamodb.Table('PensionReviewTasks')
sfn = boto3.client('stepfunctions', region_name='us-east-1')

CORS_HEADERS = {
    'Content-Type': 'application/json',
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'POST, OPTIONS',
    'Access-Control-Allow-Headers': '*'
}

def lambda_handler(event, context):
    print("Received event:", json.dumps(event))

    # 1. Handle HTTP preflight OPTIONS request
    http_method = event.get('requestContext', {}).get('http', {}).get('method') or event.get('httpMethod')
    if http_method == 'OPTIONS':
        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({'ok': True})
        }

    try:
        raw_body = event.get('body', '{}')
        body = json.loads(raw_body) if isinstance(raw_body, str) else (raw_body or {})

        form_id = body.get('form_id')
        if not form_id:
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Missing form_id in request body'})
            }

        form_id = str(form_id).strip()
        reviewer_id = body.get('reviewer_id', 'DATA_ENTRY_OFFICER_01')
        corrected_fields = body.get('corrected_fields', {})

        # 2. Retrieve task token from DynamoDB
        res = tasks_table.get_item(Key={'form_id': form_id})
        item = res.get('Item')

        if not item or 'task_token' not in item:
            return {
                'statusCode': 404,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': f'Task {form_id} not found or token missing'})
            }

        task_token = item['task_token']
        completed_at = datetime.now(timezone.utc).isoformat()

        # 3. Resume Step Functions execution first
        output_payload = {
            "form_id": form_id,
            "corrected_fields": corrected_fields,
            "reviewer_id": reviewer_id,
            "reviewed_at": completed_at,
            "review_status": "MANUAL_APPROVED"
        }

        sfn.send_task_success(
            taskToken=task_token,
            output=json.dumps(output_payload)
        )

        # 4. Update task state in DynamoDB
        tasks_table.update_item(
            Key={'form_id': form_id},
            UpdateExpression="SET #s = :status, reviewer_id = :r, completed_at = :c",
            ExpressionAttributeNames={'#s': 'status'},
            ExpressionAttributeValues={
                ':status': 'COMPLETED',
                ':r': reviewer_id,
                ':c': completed_at
            }
        )

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({'message': 'Review submitted successfully', 'form_id': form_id})
        }

    except Exception as e:
        print(f"Submission execution error: {str(e)}")
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)})
        }
