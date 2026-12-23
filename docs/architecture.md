# Architecture

This page walks through the pipeline node by node. Names match the Lambda files in `lambdas/` and the states of the `PensionOnboardingWorkflow` state machine.

![Architecture overview](../assets/workflow-overview.jpg)

Everything hangs off one business key, the form ID, in the format `CPS-ONB-YYYY-XXXXXX`. The same ID names the S3 folder, the Step Functions execution (`Execution-{form_id}`) and the DynamoDB items.

```mermaid
flowchart TD
    A[Officer portal] -->|POST /upload, Cognito authorizer| B[CPS_GetUploadUrls]
    B -->|presigned PUT URLs| C[(S3 forms/)]
    C -->|Object Created| D[EventBridge rule CPS_S3_FormUpload_Rule]
    D --> E[FormUploadAggregator]
    E -->|both pages present| F[PensionOnboardingWorkflow]
    F --> G[ValidateUpload]
    G --> H[ExtractText]
    H --> I[NormalizeFormFields]
    I --> J{overall confidence >= 0.85?}
    J -->|yes| K[AutoFillWrite]
    J -->|no| L[CreateReviewTask / CreateHumanLoop state]
    L -->|task token saved, execution paused| M[Reviewer portal]
    M --> N[GetReviewTask]
    M --> O[SubmitReview]
    O -->|send_task_success| P[ApplyReviewerCorrections]
    K --> Q[WriteAuditRecord]
    P --> Q
    Q --> R[PushToOnboardingApp]
    R --> S[(PensionApplications)]
    Q --> T[(PensionOnboardingAuditTrail)]
```

The phases below are the order in which the final pipeline was built. Each one had an exit test before the next began. The infographics show the design intent. Two statements in them, field-level provenance and complete lineage tracking, are not written by the current code (see [known-gaps.md](known-gaps.md)).

![Phase blueprint](../assets/phase-blueprint.jpg)

![End-to-end journey](../assets/end-to-end-journey.jpg)

The first, light version of the build is covered step by step in [beginner-walkthrough.md](beginner-walkthrough.md).

## Ingestion

**`cps_get_upload_urls.py` (CPS_GetUploadUrls).** Called by API Gateway on `POST /upload`. It takes an optional `form_id` from the request body. If none is given it issues the next ID from an atomic counter (`ADD form_counter :incr` on the key `CPS_FORM_COUNTER_YYYY` in `Contoso-form-tracker`). It returns the form ID, the S3 prefix and a presigned PUT URL for `page-1.jpg` and `page-2.jpg`, valid for 15 minutes. Browsers upload straight to S3, which avoids API Gateway payload limits.

**`form_upload_aggregator.py` (FormUploadAggregator).** Triggered by the EventBridge rule for every object created under `forms/`. It reads the form ID from the fifth segment of the key, lists the form's prefix, and starts the workflow only when both pages exist. If only one page is there it logs that it is waiting and exits. The execution name `Execution-{form_id}` makes a simultaneous second trigger fail with `ExecutionAlreadyExists`, which the code treats as a harmless duplicate.

The S3 key convention matters because the aggregator depends on it:

| Key | Content |
| --- | --- |
| `forms/{yyyy}/{mm}/{dd}/{form_id}/page-1.jpg` | raw scan, page 1 |
| `forms/{yyyy}/{mm}/{dd}/{form_id}/page-2.jpg` | raw scan, page 2 |
| `assets/{form_id}/passport_photo.jpg` | cropped passport photo |
| `assets/{form_id}/signature.jpg` | cropped signature |
| `crops/{form_id}/dob_box.jpg` | date of birth verification crop |
| `crops/{form_id}/tnt_box.jpg` | TNT number verification crop |

## Extraction

**`extract_text.py` (ExtractText).** Reads both scans and runs Textract AnalyzeDocument with FORMS and SIGNATURES. It then crops the passport photo, signature, date of birth box and TNT box with Pillow and saves them to S3. It uses the detected SIGNATURE block when there is one and fixed fallback coordinates when there is not, and the same applies to the date of birth and TNT boxes (it looks for labels containing "Birth" and "TNT"). It returns the raw Textract blocks, `cropped_assets` and `verification_crops`.

**`normalize_form_fields.py` (NormalizeFormFields).** Turns Textract key-value pairs into clean fields. It skips keys that look like official-use sections, then calls Bedrock Converse (`us.anthropic.claude-sonnet-4-6`, temperature 0, 2,048 max tokens) with the key-value pairs and the date of birth and TNT crops. A forced tool call named `extract_onboarding_fields` makes the model return JSON that matches the schema. The prompt tells the model to read the 10-digit TNT number character by character and to return an empty string with a confidence of 0.60 or lower if any digit is unclear.

## Confidence and routing

Each field takes the lower of its Textract score and its Bedrock score:

```
c_field = min(c_textract, c_bedrock)
```

The form score is the mean of `c_field` over all scored fields. `middle_name` and `address_line_2` are left out of the mean when they are legitimately empty. If no Textract key matches a field name, the code falls back to a Textract score of 0.90. A Choice state in the state machine sends forms below 0.85 to human review.

## Human review

**`create_review_task.py` (CreateReviewTask, used by the CreateHumanLoop state).** Invoked with `.waitForTaskToken`. It receives `TaskToken` and `Input`, converts floats to `Decimal`, creates 24-hour presigned URLs for the crops and page 1, and writes a `PENDING_REVIEW` item to `PensionReviewTasks`. The execution stays paused.

**`get_review_task.py` (GetReviewTask).** Called from the reviewer portal. It reads the task by `form_id` and returns it with fresh 1-hour presigned GET URLs for both pages, the crops, the passport photo and the signature. It returns 400 without a `form_id` and 404 if the task is missing.

**`submit_review.py` (SubmitReview).** Called on `POST /review/submit`. It looks up the task token, calls `send_task_success` with the corrected fields, the reviewer ID, the review time and the status `MANUAL_APPROVED`, then marks the task `COMPLETED`. It also answers the CORS preflight request.

We chose this serverless review step instead of Amazon A2I because A2I depends on a SageMaker Ground Truth workforce.

## Delivery and audit

**`push_to_onboarding_app.py` (PushToOnboardingApp).** The last state on both paths. It merges `extracted_fields` with `corrected_fields` (corrections win), adds `status` ONBOARDED, the reviewer ID (`SYSTEM_AUTO` when no human was involved), a timestamp, `idempotency_key` `ONBOARD_{form_id}` and the S3 keys, then writes one item to `PensionApplications`.

**`WriteAuditRecord`.** Designed to write the final provenance and append events to `PensionOnboardingAuditTrail`. Only a stub is in this repository, in `lambdas/stubs/`.

## DynamoDB tables

| Table | Key | Holds |
| --- | --- | --- |
| `Contoso-form-tracker` | `form_id` | yearly counter items used to issue form IDs |
| `PensionReviewTasks` | `form_id` | review status, task token, scores, extracted fields, presigned image URLs, reviewer ID and completion time |
| `PensionApplications` | `form_id` | the final onboarded record |
| `PensionOnboardingAuditTrail` | `form_id` + `timestamp` | one item per lifecycle event: UPLOADED, EXTRACTION_STARTED, HUMAN_REVIEW_REQUIRED, HUMAN_REVIEW_COMPLETED, DELIVERED_TO_CORE_APP |

## Monitoring

A CloudWatch dashboard tracks forms per hour, auto-fill rate against review rate, time to decision, review queue depth and workflow failures. Two alarms send SNS notifications: one for a review queue backlog and one for any Step Functions execution that fails within a 5-minute window.

## Stubs

`ValidateUpload`, `MapAndScoreFields`, `CreateHumanLoop`, `AutoFillWrite` and `WriteAuditRecord` were first built as stubs so the full path could be proven before the real logic was written. `MapAndScoreFields` was later replaced by `NormalizeFormFields`, and `CreateHumanLoop` by `CreateReviewTask`. The stubs are kept in `lambdas/stubs/` for reference.
