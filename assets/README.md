# Assets

| File | What it shows | Where it is used |
| --- | --- | --- |
| `workflow-overview.jpg` | AWS architecture diagram: S3, EventBridge, Lambda, Step Functions, Textract, Bedrock, DynamoDB, API Gateway, KMS and Cognito | Top of the main README |
| `phase-blueprint.jpg` | The phases from the security landing zone (Phase 0) to operations and rollout (Phase 7) | Main README and `docs/architecture.md` |
| `end-to-end-journey.jpg` | An illustrated version of the same journey, from the portal to audit and delivery | `docs/architecture.md` |

The two infographics were generated with a notebook tool and show the design intent. Two statements in them go further than the code in this repository: field-level provenance and complete lineage tracking are not written by the current code (see `docs/known-gaps.md`), and "NMS" in the first image should read "KMS".

Screenshots of the running portals are still worth adding. Use these names, and check each image for real applicant details, passport photos, signatures, account IDs and ARNs before you commit.

| Filename | What to capture |
| --- | --- |
| `officer-portal.png` | The upload portal with both pages selected, before submitting |
| `reviewer-portal.png` | The reviewer portal with a flagged form, scan on the left and fields on the right |
| `dynamodb-record.png` | The final item in the `PensionApplications` table |
