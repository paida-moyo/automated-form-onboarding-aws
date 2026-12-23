# Credentials and permissions

This project has no API keys in its code. Access is controlled by IAM roles, a Cognito user pool and a KMS key. Nothing here contains a secret, and none should be added.

The beginner walkthrough uses a single shared role, `contoso-lambda-role`, with one inline policy. That is fine for learning. The final pipeline uses one role per function, as described below.

## Amazon Cognito

| Item | Detail |
| --- | --- |
| What it is | A user pool for data entry officers and reviewers, with an app client |
| MFA | TOTP or SMS |
| Where to create it | Cognito console, User pools, Create user pool |
| Accounts | One account per person, so every action is attributable. The project used four accounts, named `DATA_ENTRY_OFFICER_01` to `DATA_ENTRY_OFFICER_04` |
| Used by | The officer portal gets a token at login and sends it as `Authorization: Bearer <token>` to `POST /upload`. The token is not stored |

## AWS KMS

Create one customer managed key (the project used the alias `alias/cps-pension-data-key`). It protects the S3 bucket (SSE-KMS default encryption), all four DynamoDB tables and the `/aws/lambda/*` log groups. Do not use the AWS-managed keys `aws/s3` or `aws/dynamodb`.

The upload role needs `kms:GenerateDataKey` and `kms:Encrypt` on this key. Every role that reads or writes encrypted S3 objects or tables also needs access to the key.

## IAM roles

Create one role per Lambda function and keep each limited to what that function does. All functions that run in the VPC also get the AWS-managed policy `AWSLambdaVPCAccessExecutionRole`.

| Function | Permissions it needs |
| --- | --- |
| `CPS_GetUploadUrls` | S3 `PutObject` for presigned URLs on the forms bucket, DynamoDB `UpdateItem` on `Contoso-form-tracker`, KMS `GenerateDataKey` and `Encrypt` |
| `FormUploadAggregator` | S3 `ListBucket` on the forms prefix, `states:StartExecution` on the state machine |
| `ExtractText` | S3 read and write (including `crops/` and `assets/`), `textract:AnalyzeDocument`, KMS |
| `NormalizeFormFields` | S3 read, `bedrock:InvokeModel` on the inference profile, KMS |
| `CreateReviewTask` | S3 `GetObject` for signing, DynamoDB write on `PensionReviewTasks`, KMS |
| `GetReviewTask` | DynamoDB read on `PensionReviewTasks`, S3 `GetObject` for signing, KMS |
| `SubmitReview` | DynamoDB read and update on `PensionReviewTasks`, `states:SendTaskSuccess` |
| `PushToOnboardingApp` | DynamoDB write on `PensionApplications` |
| `WriteAuditRecord` (when implemented) | DynamoDB write on `PensionApplications` and `PensionOnboardingAuditTrail` |

The permission lists above come from reading the Lambda code, not from recorded policies, so check them against your own logs.

## Amazon Bedrock model access

In the Bedrock console for `us-east-1`, request access to the Claude Sonnet model. The code calls the inference profile `us.anthropic.claude-sonnet-4-6`.

## S3 bucket policy

The bucket policy denies requests whose `aws:sourceVpce` does not match the S3 gateway endpoint. Check how your upload and image viewing traffic reaches the bucket before turning this on, because browser uploads from outside the VPC will be refused.

## Values you replace

| Placeholder | Where to find the real value |
| --- | --- |
| `YOUR_FORMS_BUCKET` | The name of the S3 bucket you create. Bucket names are global |
| `YOUR_ACCOUNT_ID` | Your 12-digit AWS account ID, shown in the console account menu |
| `STATE_MACHINE_ARN` | The state machine detail page in the Step Functions console |
| `COGNITO_USER_POOL_ID`, `COGNITO_APP_CLIENT_ID` | Cognito console, your user pool, App integration |
| `API_BASE_URL` | API Gateway, your stage, Invoke URL |
