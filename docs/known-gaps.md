# Known gaps

These are places where the written design and the code in this repository do not match, or where something needed for handover is missing. They are listed with the most serious first. Check each one against your own deployment.

| Priority | Area | What the code shows | Suggested fix |
| --- | --- | --- | --- |
| High | Critical field gating | `normalize_form_fields.py` only averages field scores, and a field with no Textract match gets a 0.90 default. An empty TNT number with confidence 0.60 could still sit inside an average of 0.85 or more. The code never sets `needs_human_review` | Add per-field minimums for `tnt_number`, `date_of_birth` and `declaration_signed`, and force review whenever `tnt_number` is empty or not 10 digits. Confirm how the Choice state reads its input |
| High | Audit and provenance | `WriteAuditRecord` and `AutoFillWrite` are stubs. `push_to_onboarding_app.py` writes a flat item with no per-field source, Textract score, Bedrock score or model ID | Write the per-field provenance and the audit events before relying on the audit trail |
| High | Idempotent delivery | `push_to_onboarding_app.py` stores `idempotency_key` but uses a plain `put_item` that overwrites an existing item. It writes only to `PensionApplications`, not to an external core system | Add a conditional write or a read-before-write |
| High | Reviewer identity and access | `submit_review.py` takes `reviewer_id` from the request body and defaults to `DATA_ENTRY_OFFICER_01`. A Cognito authorizer is recorded only on `POST /upload`, and the review functions return CORS origin `*` | Take the reviewer ID from the verified Cognito token, put an authorizer on every review route, and restrict CORS to the portal origin |
| High | Bucket policy and local portals | The bucket denies requests outside the S3 gateway endpoint, yet both portals ran on localhost and sent browser requests straight to S3 | Decide where the portals are hosted and confirm how uploads and image views pass the policy |
| Medium | Production hosting | The officer portal (port 8501) and reviewer portal (port 8080) ran locally | Host both behind authentication before high volume |
| Medium | Network reach from the VPC | Only S3, DynamoDB, Textract and Step Functions endpoints are recorded, but the functions also call Bedrock, SQS, KMS and CloudWatch Logs | Confirm each is reachable through an endpoint or a NAT route |
| Medium | Review images for page 2 | `create_review_task.py` stores only a page 1 URL, and `get_review_task.py` falls back to `forms/{form_id}/page-N.jpg`, which is not the dated upload path | Store both page keys on the task and sign from those |
| Medium | Review queue | `PensionOnboardingReviewQueue` drives the backlog alarm, but no code here sends messages to it | Confirm what writes to and clears the queue, or base the alarm on `PENDING_REVIEW` items |
| Medium | Upload encryption parameters | The design says presigned uploads set `ServerSideEncryption` to `aws:kms` and name the key. `cps_get_upload_urls.py` does not, and relies on bucket default encryption | Confirm the deployed version, and that clients send matching headers if these are signed |
| Low | Signature detection flag | `signature_detected` is computed after the fallback box is assigned, so it is always true | Record whether the fallback was used. `signature_confidence` of 0.5 already marks it |
| Low | Model name | The code calls Claude Sonnet 4.6. Some older notes say Claude 3.5 Sonnet | Store the model ID used in each record |
| Low | Walkthrough versus final build | The beginner walkthrough uses a shared role, a 0.9 threshold on a stub field, and a `contoso-*` policy pattern. The final build uses per-function roles and 0.85, and its table names do not match that pattern | The comparison table at the top of the walkthrough lists each difference |
| Low | Textract features | Some notes say FORMS and TABLES. The code uses FORMS and SIGNATURES | The documentation here follows the code |
| Low | Names | Duplicate names exist: ExtractText and ExtractText2, FormUploadAggregator and AICFormAggregator, CreateHumanLoop and CreateReviewTask, MapAndScoreFields and NormalizeFormFields | Settle on one name for each and retire the unused stubs |
| Low | Missing from this repository | The state machine definition, API Gateway route paths, the `ApplyReviewerCorrections` code, source for `app.py` and `index.html`, dashboard and alarm names, and the Glacier retention period | Export or write these down before handover |

## Extending to other pension workflows

The modular steps (ValidateUpload, ExtractText, NormalizeFormFields, the confidence check, the human review step, WriteAuditRecord, PushToOnboardingApp) can be reused for another document type such as a pension claim, a beneficiary update or a KYC refresh. Two changes are needed: replace the Bedrock tool schema in `normalize_form_fields.py` with one for the new form, and point the delivery step at a new table. Three more pieces are specific to this form: the crop rules in `extract_text.py`, the TNT number and date of birth checks in the prompt, and the aggregator's check that exactly two pages exist.
