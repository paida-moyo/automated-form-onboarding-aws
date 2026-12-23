# Setup

The system was built in the AWS Console. There are no CloudFormation, Terraform or SAM files, so these steps follow the order in which resources depend on each other. Anything marked "from the code" is a requirement read from the Lambda source, not from a recorded setting.

## Before you start

* New to AWS? [beginner-walkthrough.md](beginner-walkthrough.md) builds the first version of the pipeline click by click, with the AWS terms explained, and includes a CloudShell command reference. This page covers the final pipeline.
* The Step Functions state machine definition is not in this repository. If you have access to the original account, copy it from the Definition tab of `PensionOnboardingWorkflow`. Otherwise you will need to rebuild it from the state list in [architecture.md](architecture.md).
* `app.py` (officer portal) and `index.html` (reviewer portal) are not included either.
* Placeholders you must replace are listed in [credentials.md](credentials.md).

## Steps

1. Choose or create a dedicated AWS account and work in `us-east-1`. In Billing, turn on user-defined cost allocation tags, and tag every resource with `data-classification: pii-financial` and `workload: cps-pension-onboarding`.
2. Create the customer managed KMS key with the alias `alias/cps-pension-data-key`.
3. Create private subnets for the Lambda functions, then the endpoints: S3 gateway, DynamoDB gateway, Textract interface (`com.amazonaws.us-east-1.textract`) and Step Functions interface (`com.amazonaws.us-east-1.states`). Add an endpoint for any other service the VPC-attached functions call (Bedrock runtime, SQS, KMS, CloudWatch Logs), or a NAT route.
4. Create the S3 bucket with your own name. Turn on versioning, set default encryption to SSE-KMS with the key from step 2, add a Glacier lifecycle rule on `forms/` with your retention period, add the bucket policy that denies requests outside the S3 gateway endpoint, and turn on EventBridge notifications for the bucket.
5. Create the four DynamoDB tables with KMS encryption: `Contoso-form-tracker`, `PensionApplications` and `PensionReviewTasks` keyed on `form_id`, and `PensionOnboardingAuditTrail` keyed on `form_id` plus `timestamp`.
6. Create the Cognito user pool with MFA, an app client, and the officer and reviewer users.
7. Create one IAM role per Lambda function (see [credentials.md](credentials.md)).
8. Enable access to the Claude Sonnet model in Bedrock for `us-east-1`.
9. Create the SQS queue `PensionOnboardingReviewQueue`.
10. Deploy each file in `lambdas/` as a Python Lambda function and set its environment variables from [.env.example](../.env.example). `get_review_task.py` has the bucket name written into the code as `YOUR_FORMS_BUCKET`, so edit that line. `extract_text.py` needs the Pillow library as a layer or in its package.
11. Create the Step Functions state machine `PensionOnboardingWorkflow`, a Standard workflow. Point each task state at its Lambda function, use `.waitForTaskToken` on the review step, pass `TaskToken` and `Input` to `CreateReviewTask`, and set the Choice state threshold to 0.85. Use Textract retries with exponential backoff.
12. Create the EventBridge rule `CPS_S3_FormUpload_Rule` for Object Created events on your bucket with prefix `forms/`, targeting `FormUploadAggregator`.
13. Create the API Gateway REST API with `POST /upload` (Cognito authorizer, targeting `CPS_GetUploadUrls`) and routes for `GetReviewTask` and `SubmitReview`. Add a Cognito authorizer to the review routes as well. Deploy to a stage named `prod`.
14. Create the SNS topic, subscribe your on-call contacts, then build the CloudWatch dashboard and the two alarms (review queue backlog, and `ExecutionsFailed` greater than 0 in 5 minutes).
15. Start the two portals with your Cognito pool ID, app client ID and API URL.
16. Run the test below.

## Test the pipeline

1. Sign in to the officer portal with your Cognito username, password and MFA code.
2. Enter a form ID such as `CPS-ONB-2026-000001`, or leave it empty to use the counter.
3. Upload page 1 and page 2 as JPEG files. The upload links expire after 15 minutes.
4. In S3, confirm both files sit in the same folder: `forms/{yyyy}/{mm}/{dd}/{form_id}/`.
5. In Step Functions, confirm one execution named `Execution-{form_id}` starts.

What to expect:

| Scenario | Result |
| --- | --- |
| Both pages uploaded, score 0.85 or higher | The execution runs straight through. `PensionApplications` shows `ONBOARDED` with `onboarded_by` set to `SYSTEM_AUTO`, and no item appears in `PensionReviewTasks` |
| Both pages uploaded, score below 0.85 | The execution pauses. `PensionReviewTasks` shows `PENDING_REVIEW`. After approval it shows `COMPLETED` and `PensionApplications` shows the reviewer ID |
| Only one page uploaded | The aggregator logs that it is waiting. No execution starts |
| Both uploads arrive together | Only one execution starts. The other logs that it already exists |
| TNT number blurry or cut off | `tnt_number` comes back empty with a confidence of 0.60 or lower, and the form is flagged |

## Troubleshooting

Start with the Step Functions execution graph to see which state failed, then open that function's log group at `/aws/lambda/<function name>`.

| Symptom | Likely cause | What to check |
| --- | --- | --- |
| Both pages uploaded but no execution starts | EventBridge notifications are off, the rule prefix is wrong, or a page is missing | The aggregator log. A line saying it is waiting means one file is missing |
| A failed form is uploaded again and nothing happens | The execution name already exists | Redrive the failed execution, or start a new one by hand with a different name and the same input. Standard workflows reject reused names for 90 days |
| Upload returns 403 or `SignatureDoesNotMatch` | The link expired, the `Content-Type` is not `image/jpeg`, or encryption headers do not match | Request a fresh URL and send the PUT with `Content-Type: image/jpeg` |
| Upload returns `AccessDenied` | The bucket policy denies callers outside the S3 gateway endpoint | The `aws:sourceVpce` condition and where the portal runs from |
| Reviewer portal shows broken images | Expired link or wrong object key | `GetReviewTask` log lines show the keys it signed. It falls back to `forms/{form_id}/page-1.jpg`, which does not match the dated upload path |
| Execution stays Running | It is waiting on a human review | `PENDING_REVIEW` items in `PensionReviewTasks` |
| `SubmitReview` returns 404 | Wrong `form_id`, or the task has no `task_token` | The item in `PensionReviewTasks` |
| `SubmitReview` returns 500 | The task token expired or was already used | The Step Functions execution state before retrying. The function calls `send_task_success` before updating DynamoDB, so the task can stay `PENDING_REVIEW` after a failure |
| `CreateReviewTask` fails with a float type error | A float reached DynamoDB | Every value must pass through the `Decimal` conversion |
| `NormalizeFormFields` raises "Bedrock did not trigger tool" | Model access is missing, the profile ID is wrong, or the call was refused | The error includes the stop reason. Confirm access to the inference profile in `us-east-1` |
| A Lambda in the VPC times out calling an AWS service | No VPC endpoint or NAT route for that service | Add the matching endpoint (Bedrock runtime, SQS, CloudWatch Logs) |
| The signature crop looks wrong | No SIGNATURE block was found, so fixed coordinates were used | `cropped_assets.signature_confidence` of 0.5 marks the fallback |
| Textract throttling at higher volume | Too many concurrent analyze calls | Watch `ExecutionThrottled` and `ExecutionsFailed`, and request quota increases |

## Shutting it down

Confirm the retention rules for pension records and the audit trail before deleting any data. Then disable the EventBridge rule and the upload route, let running executions finish, delete API Gateway, the rule, the state machine, the Lambda functions, the queue, the topic, alarms and dashboard, delete the Cognito user pool and the VPC interface endpoints (they charge by the hour), export what you must keep and delete the tables, empty the bucket including all versions and delete it, and schedule the KMS key for deletion last.
