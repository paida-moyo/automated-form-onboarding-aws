# Sample data

The JSON files in this folder are made up. The applicant, the form ID, the contact details and the scores do not belong to a real person.

* `contoso-pension-onboarding-form-blank.pdf` is a blank copy of the two-page enrollment form the pipeline reads. Print it, fill it in with made-up details, and scan or photograph both pages as JPEG files to test the pipeline. The form has five parts: personal details, account type, contact details, a declaration and signature, and a "For Official Use Only" block (Received By, Branch, Enrollment ID) that the pipeline leaves out.
* `input-example.json` is the EventBridge event that `FormUploadAggregator` receives when the second page of a form lands in S3.
* `output-example.json` is the item that `PushToOnboardingApp` writes to `PensionApplications` for a form that scored above the threshold and needed no review. Field names come from the `extract_onboarding_fields` tool schema and from the item built in `push_to_onboarding_app.py`.
* `review-submit-example.json` is the request body the reviewer portal sends to `POST /review/submit` when a reviewer corrects one field.
