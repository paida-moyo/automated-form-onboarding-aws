# Automated Pension Onboarding on AWS

A pipeline that reads scanned two-page pension onboarding forms, fills in the applicant's details, and sends anything it is unsure about to a human reviewer before the record is saved.

![Architecture overview](assets/workflow-overview.jpg)

## What we built

We built this as a group, working from a written problem statement for Contoso Pension Services. Their onboarding team retypes more than 1,000 handwritten paper forms a day into the core onboarding application, and the problem statement puts the resulting wait at about 24 hours per customer. Retyping also invites mistakes, especially in long digit fields such as the TNT number.

Our pipeline starts when a data entry officer uploads the two scanned pages of a form. Amazon Textract reads the pages, Claude on Amazon Bedrock turns the raw text into clean fields and re-reads the date of birth and TNT number from cropped images, and every field gets a confidence score. Forms that score 0.85 or higher are filed automatically. Anything lower pauses and waits for a reviewer to check it next to the original scan. Both paths end in the same place, a record in DynamoDB with an audit entry behind it.

The design goal is that no extracted field is silently wrong. Each field is either filled with enough confidence, flagged for a person to check, or left blank because the paper form was blank.

The form it reads is the two-page Contoso Pension Services enrollment form in [sample-data](sample-data/contoso-pension-onboarding-form-blank.pdf). It collects personal details (name, occupation, date of birth, gender, TNT number), an account type, contact details, and a signed declaration, plus a "For Official Use Only" block that the pipeline ignores. Page 1 also carries a passport photo, which is cropped and stored with the signature.

## How it works

1. An officer signs in to the upload portal (Streamlit, MFA through Amazon Cognito) and enters the form ID printed on the paper form, or lets the system issue one.
2. `CPS_GetUploadUrls` returns two presigned S3 upload links, valid for 15 minutes, and the browser uploads `page-1.jpg` and `page-2.jpg` straight to S3.
3. An EventBridge rule sends each Object Created event under `forms/` to `FormUploadAggregator`. It starts the workflow only when both pages exist, and the execution name `Execution-{form_id}` stops a second trigger from starting a duplicate run.
4. `ExtractText` runs Textract AnalyzeDocument (forms and signatures) on both pages, then crops the date of birth box, the TNT number box, the passport photo and the signature into S3.
5. `NormalizeFormFields` sends the key-value pairs and the two verification crops to Claude through the Bedrock Converse API with a forced tool call, so the answer comes back as schema-valid JSON. Each field keeps the lower of the Textract and Bedrock confidence scores.
6. A Choice state compares the overall score with 0.85. A high score goes to the automatic path. A low score goes to `CreateReviewTask`, which saves a task and the Step Functions task token in DynamoDB and pauses the execution.
7. In the reviewer portal (HTML and JavaScript), `GetReviewTask` serves the scan with fresh presigned image links. The reviewer corrects fields and approves, and `SubmitReview` resumes the paused execution with `send_task_success`.
8. `WriteAuditRecord` and `PushToOnboardingApp` run at the end of both paths. `PushToOnboardingApp` merges the extracted fields with any corrections (corrections win) and writes the final record to `PensionApplications`.

```mermaid
flowchart TD
    A[Officer portal] -->|POST /upload, Cognito authorizer| B[CPS_GetUploadUrls]
    B -->|presigned PUT URLs| C[(S3 forms/)]
    C -->|Object Created| D[EventBridge rule]
    D --> E[FormUploadAggregator]
    E -->|both pages present| F[Step Functions: PensionOnboardingWorkflow]
    F --> G[ValidateUpload]
    G --> H[ExtractText - Textract and crops]
    H --> I[NormalizeFormFields - Bedrock Claude]
    I --> J{overall confidence >= 0.85?}
    J -->|yes| K[AutoFillWrite]
    J -->|no| L[CreateReviewTask - waitForTaskToken]
    L --> M[Reviewer portal]
    M -->|GetReviewTask / SubmitReview| N[ApplyReviewerCorrections]
    K --> O[WriteAuditRecord]
    N --> O
    O --> P[PushToOnboardingApp]
    P --> Q[(PensionApplications)]
    O --> R[(PensionOnboardingAuditTrail)]
```

The build went through phases, from the security foundations (Phase 0) to operations and rollout (Phase 7). The blueprint below shows what each phase added, and [docs/architecture.md](docs/architecture.md) has a longer node-by-node walkthrough.

![Phase blueprint](assets/phase-blueprint.jpg)

## Key benefits

* Less retyping: officers check extracted fields against the scan instead of keying every field.
* Fewer silent errors: the TNT number is read character by character, and an unclear digit makes the field come back empty so a person reads it.
* One path for every form: automatic and reviewed forms are written by the same last steps, so the stored record has the same shape either way.
* Safe retries: the execution name is built from the form ID, so a duplicate upload event cannot start a second run for the same form.
* Protected data: scans, tables and Lambda logs are encrypted with a customer managed KMS key, and the functions run in private subnets with VPC endpoints for S3, DynamoDB, Textract and Step Functions.
* Reusable: another pension form needs a new Bedrock tool schema and a different target table, not a new pipeline.

We have not measured accuracy, processing time or time saved, so we make no claims about them here. The 0.85 threshold, the 15 second straight-through time and the 2 minute review time are design targets, not results.

## Repository contents

| Path | What is in it |
| --- | --- |
| `lambdas/` | Python source for the eight working Lambda functions |
| `lambdas/stubs/` | The five early stub functions, kept for reference |
| `docs/beginner-walkthrough.md` | A step-by-step guide to the first, light build, from an empty AWS account to the automatic trigger |
| `docs/architecture.md` | Node-by-node walkthrough of the final pipeline, tables and monitoring |
| `docs/setup.md` | Build order, test plan and troubleshooting for the final pipeline |
| `docs/credentials.md` | IAM, Cognito, KMS and Bedrock access, and the values to replace |
| `docs/known-gaps.md` | Where the design and the code differ, and what to fix |
| `sample-data/` | A blank copy of the enrollment form and made-up example inputs and outputs |
| `assets/` | Architecture diagram and phase infographics |

## Tech stack

| Area | What we used |
| --- | --- |
| Orchestration | AWS Step Functions (Standard workflow, `waitForTaskToken`), Amazon EventBridge |
| Compute | AWS Lambda (Python) |
| Document reading | Amazon Textract (forms and signatures), Pillow for the crops |
| AI | Amazon Bedrock, Claude Sonnet 4.6 (`us.anthropic.claude-sonnet-4-6`), Converse API with a forced tool call |
| Storage | Amazon S3 (versioning, SSE-KMS), Amazon DynamoDB (four tables) |
| Security | Amazon Cognito with MFA, AWS KMS customer managed key, IAM, VPC endpoints |
| Messaging and monitoring | Amazon SQS, Amazon SNS, Amazon CloudWatch |
| Front ends | Streamlit officer portal, HTML and JavaScript reviewer portal |
| Region | us-east-1 |

## Setup

If you are new to AWS, start with [docs/beginner-walkthrough.md](docs/beginner-walkthrough.md). It builds the first version up to the automatic trigger, one click at a time, and explains the AWS terms as it goes. The final pipeline adds the security foundations, the real extraction and the review step.

The infrastructure was built in the AWS Console, so this repository has no CloudFormation, Terraform or SAM template. The short version for the final pipeline:

1. Create a dedicated AWS account, work in `us-east-1`, and create the KMS key, VPC endpoints, S3 bucket and four DynamoDB tables.
2. Create the Cognito user pool with MFA, then an app client and the officer and reviewer users.
3. Deploy each file in `lambdas/` as its own Lambda function and set the environment variables listed in [.env.example](.env.example). `extract_text.py` needs Pillow in a layer.
4. Create the Step Functions state machine and point each task state at its Lambda function.
5. Create the EventBridge rule and the API Gateway routes.
6. Upload a two-page test form and confirm the execution reaches Succeeded.

The full order of steps is in [docs/setup.md](docs/setup.md), and the permissions each function needs are in [docs/credentials.md](docs/credentials.md).

## Example

An upload of the second page of a form produces this EventBridge event for `FormUploadAggregator`:

```json
{
  "detail": {
    "bucket": { "name": "YOUR_FORMS_BUCKET" },
    "object": { "key": "forms/2026/10/24/CPS-ONB-2026-000001/page-2.jpg" }
  }
}
```

A form that scores above the threshold ends as a `PensionApplications` item with `status` set to `ONBOARDED` and `onboarded_by` set to `SYSTEM_AUTO`. A reviewed form has the reviewer's ID in `onboarded_by` instead. Both examples are in [sample-data/](sample-data/), and the data in them is made up. To try the pipeline yourself, print the blank form, fill it in with made-up details, and scan or photograph both pages as JPEG files.

## Customizing it

* Fields to extract: edit `ONBOARDING_TOOL_SPEC` in `lambdas/normalize_form_fields.py`. The same file holds the system prompt and the `EXCLUDED_OFFICIAL_KEYWORDS` list that keeps "For Official Use Only" sections out.
* Confidence threshold: set in the Choice state of the state machine (0.85).
* Which fields do not count against the form score: the `optional_fields` set in `normalize_form_fields.py`.
* Crop positions: `lambdas/extract_text.py` looks for the labels "Birth" and "TNT" and falls back to fixed coordinates. A different form needs its own crop rules.
* Link lifetimes: 900 seconds for uploads in `cps_get_upload_urls.py`, 3,600 seconds in `get_review_task.py` and 86,400 seconds in `create_review_task.py`.
* Other document types: swap the Bedrock tool schema and point `push_to_onboarding_app.py` at a different table.

## Limitations

This is a working build that was tested end to end on sample forms. It is not production ready, and we want to be clear about why.

* The Step Functions definition, `app.py` (officer portal) and `index.html` (reviewer portal) are not in this repository. Both portals ran locally.
* A form is routed on its average score only. An empty TNT number with a low score could still sit inside an average of 0.85 or more, so per-field minimums for the TNT number, date of birth and declaration are still to be added.
* `WriteAuditRecord` and `AutoFillWrite` are stubs in the code we have, and `PushToOnboardingApp` writes a flat item without per-field source or confidence. The infographics in `assets/` mention field-level provenance, but this code does not write it yet.
* `PushToOnboardingApp` stores an idempotency key but uses a plain `put_item`, so a repeat delivery overwrites the earlier item.
* `SubmitReview` reads the reviewer ID from the request body, and only `POST /upload` is recorded with a Cognito authorizer. The review routes need an authorizer and the reviewer ID needs to come from the verified token before real use.
* The full list, with a suggested fix for each item, is in [docs/known-gaps.md](docs/known-gaps.md).

## Conclusion

The project shows that handwritten form entry can be split into a part a machine handles and a part a person checks, with the pipeline deciding which is which field by field. The next work we would do is close the gaps above, starting with per-field minimums for the critical fields and the audit write, and then host both portals behind authentication.

## Authors

Built by a team as a group project.

* Paidamoyo Mandizvidza - [LinkedIn] https://www.linkedin.com/in/paidamoyo-mandizvidza
* Gideon Obeng - [LinkedIn] https://www.linkedin.com/in/gideon-obeng-7381aa1b3/
* Mayowa Erinfolami - [LinkedIn] https://www.linkedin.com/in/mayowaerinfolami13b/
* Tosin - 
