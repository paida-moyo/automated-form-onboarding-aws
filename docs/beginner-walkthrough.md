# Building a Pension Onboarding AI Agent on AWS

*A beginner's walkthrough - from an empty account to an automatic pipeline*

*Contoso / AIC Pension Services • Companion build guide • Covers Phase 0 → the DynamoDB auto-trigger • Every step we actually clicked, plus the concepts that confused us, explained plainly.*

This guide documents a real build: turning a scanned two-page pension enrollment form into extracted, validated data automatically - cutting onboarding from ~24 hours to under 2. We already built this once with open-source tools (Python + Gemini). Here we rebuild the same idea on AWS using managed services. It is written so a student can follow every click, and so anyone can understand WHY each piece exists.

> **The one big idea**
>
> A pipeline has the same seven stages whether you build it open-source or on AWS: capture → store → extract → map & score → decide (auto-fill or human review) → audit → deliver. AWS just swaps each stage for a managed service. Learn the stages once, and the cloud version stops being scary.

> **About this guide**
>
> This guide documents the first, light version of the build. It starts from an empty AWS account and runs up to the automatic trigger, using stub Lambda functions so the whole flow is proven before the AI steps exist. The final pipeline in this repository goes further. The 24 hours to under 2 hours figure above is the target from the problem statement, not a measured result, and the cost figures below are the authors' own estimates from when the guide was written, so check current AWS pricing.
>
> | Topic | This guide | Final pipeline in this repository |
> | --- | --- | --- |
> | Foundations | No VPC endpoints, no customer managed KMS key, no Cognito | Customer managed KMS key, VPC endpoints, Cognito with MFA |
> | IAM | One shared role, `contoso-lambda-role` | One role per function (see [credentials.md](credentials.md)) |
> | State machine | `AICOnboarding` | `PensionOnboardingWorkflow` |
> | Counting the pages | `FormAggregator` adds 1 to a `pages` counter in `contoso-form-tracker` | `FormUploadAggregator` lists the form's S3 folder, and the tracker table holds the form ID counter |
> | Execution name | `{form_id}-{request id}` | `Execution-{form_id}`, so a duplicate trigger is rejected |
> | Confidence gate | Stub field `minConfidence`, threshold 0.9 | Overall score from `NormalizeFormFields`, threshold 0.85 |
> | Lambda functions | Seven stubs | Real `ExtractText`, `NormalizeFormFields`, `CreateReviewTask`, `GetReviewTask`, `SubmitReview` and `PushToOnboardingApp`. Three stubs remain (see [known-gaps.md](known-gaps.md)) |
> | Table names | The policy covers `table/contoso-*` | `PensionApplications`, `PensionReviewTasks` and `PensionOnboardingAuditTrail` do not match that pattern, and DynamoDB names are case sensitive, so widen the policy resource |

## Part 1 - The AWS words, explained simply

Before the steps, here are the terms that tripped us up. Read these once and the rest makes sense.

### Region & Account

A REGION is a physical location (we use us-east-1 = N. Virginia). Every resource lives in one region and can only easily see other resources in the SAME region - mixing regions is the #1 beginner bug. An ACCOUNT is your isolated AWS space, identified by a 12-digit Account ID (yours will be different). The Account ID is the same for every user in the account - it names the account, not you.

### IAM - Roles vs Policies vs Permissions

IAM is the security system. A ROLE is an identity a service can 'wear' (our Lambdas wear contoso-lambda-role). A POLICY is a document listing what that role is ALLOWED to do (e.g. 'may call Textract, read this S3 bucket, write these DynamoDB tables'). You attach policies to roles.

> **The confusion we hit: permission to call a service ≠ the service being switched on**
>
> Giving a role 'bedrock:InvokeModel' permission only says it is ALLOWED to call Bedrock. Bedrock itself still has to be separately switched on in its console (model access to Claude). Two different things. That is why dropping Bedrock from the policy for now was fine - we simply add both back before we use it.

### Lambda

A Lambda is a small function that runs your code on demand - no server to manage. You paste code, click Deploy, and it runs when called. We use one Lambda per pipeline stage. It is billed per request, with a large always-free tier, so our test invocations cost effectively nothing.

### Step Functions & the State Machine (ASL)

Step Functions is the orchestrator - it runs your Lambdas in order and makes decisions between them. The recipe it follows is a STATE MACHINE, written in JSON called ASL (Amazon States Language). Each step is a 'state'. A Task state runs a Lambda; a Choice state branches. You paste the whole recipe once as JSON instead of wiring boxes by hand.

### Retry, Catch and Choice - and why you never did them as separate steps

These three live INSIDE the ASL JSON, not as separate console clicks:

* **Retry** re-runs a step automatically if it fails temporarily (with exponential backoff: wait 2s, then 4s, then 8s).
* **Catch** if a step keeps failing, jump somewhere safe instead of crashing - we route to human review.
* **Choice** a fork in the road; we branch on the confidence score (high → auto-fill, low → human review).

> **Why this confused us**
>
> The phase guide LISTED 'configure Retry' and 'configure Catch' as bullets, so it felt like missing steps. But they were already written into the big ASL block we pasted - one paste installed them all. AWS adds NO retry/catch by default; if they are there, it is because our JSON put them there.

### S3, EventBridge, DynamoDB, KMS

* **S3** object storage - where the scanned form pages are uploaded. Cheap; a few files cost ~$0.
* **EventBridge** the 'nervous system' - it reacts to events (like 'a file was uploaded to S3') and triggers something.
* **DynamoDB** a fast key-value database - we use it to track how many pages arrived, and later for the audit trail.
* **KMS** encryption key service. Customer-managed keys (CMKs) cost ~$1/month each and are OPTIONAL for a POC - S3 and DynamoDB already encrypt data by default. We skipped CMKs to avoid cost.

## Part 2 - The build, step by step

Each phase has an EXIT CRITERION - don't move on until it's true. Everything is in region us-east-1.

### Phase 0: Foundations (the light version)

For a learning build we deliberately keep foundations minimal - the heavy enterprise setup (dedicated VPC with private endpoints, customer-managed KMS keys) is skipped to avoid cost and complexity, and added later only when going to production.

1. Sign in, and set the region (top-right) to N. Virginia (us-east-1). Keep it there for everything.
2. Note your Account ID (top-right menu). Yours will be different.
3. (Optional, production only) Cognito user pool with MFA for staff login; KMS customer-managed keys. Skipped here.

*Exit criterion: you are logged in, in us-east-1, and know your Account ID.*

### IAM: Create the execution role + permissions

The Lambdas need an identity with permission to touch other services.

1. IAM → Roles → Create role → trusted entity = Lambda. AWS auto-attaches a basic execution policy - named AWSLambdaBasicExecutionRole or, on newer consoles, AWSLambdaBasicDurableExecutionRolePolicy. Either is fine: both just grant CloudWatch Logs access. Name the role contoso-lambda-role.
2. Open the role → Add permissions → Create inline policy → JSON → paste the permissions below → name contoso-lambda-inline.

The inline policy we used (Bedrock intentionally left out until Phase 3):

1. **IAM console** → **Roles** → click **contoso-lambda-role**.
2. **Permissions** tab → **Add permissions** → **Create inline policy**.
3. Switch to the **JSON** editor and paste this (it's scoped to what the pipeline actually calls):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "Textract", "Effect": "Allow",
      "Action": ["textract:AnalyzeDocument","textract:StartDocumentAnalysis","textract:GetDocumentAnalysis"],
      "Resource": "*" },
    { "Sid": "Bedrock", "Effect": "Allow",
      "Action": ["bedrock:InvokeModel","bedrock:Converse"],
      "Resource": "*" },
    { "Sid": "DynamoDB", "Effect": "Allow",
      "Action": ["dynamodb:PutItem","dynamodb:UpdateItem","dynamodb:GetItem","dynamodb:Query"],
      "Resource": "arn:aws:dynamodb:us-east-1:YOUR_ACCOUNT_ID:table/contoso-*" },
    { "Sid": "S3", "Effect": "Allow",
      "Action": ["s3:GetObject","s3:PutObject"],
      "Resource": "arn:aws:s3:::YOUR_FORMS_BUCKET/*" },
    { "Sid": "KMS", "Effect": "Allow",
      "Action": ["kms:Decrypt","kms:GenerateDataKey"],
      "Resource": ["arn:aws:kms:us-east-1:YOUR_ACCOUNT_ID:key/S3_KEY_ID",
                   "arn:aws:kms:us-east-1:YOUR_ACCOUNT_ID:key/DDB_KEY_ID"] }
  ]
}
```

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid":"Textract","Effect":"Allow",
      "Action":["textract:AnalyzeDocument","textract:StartDocumentAnalysis",
                "textract:GetDocumentAnalysis"], "Resource":"*" },
    { "Sid":"DynamoDB","Effect":"Allow",
      "Action":["dynamodb:PutItem","dynamodb:UpdateItem","dynamodb:GetItem",
                "dynamodb:Query"],
      "Resource":"arn:aws:dynamodb:us-east-1:YOUR_ACCOUNT_ID:table/contoso-*" },
    { "Sid":"S3","Effect":"Allow",
      "Action":["s3:GetObject","s3:PutObject"],
      "Resource":"arn:aws:s3:::YOUR_FORMS_BUCKET/*" }
  ]
}
```

*Exit criterion: contoso-lambda-role exists and lists the inline policy with S3, DynamoDB and Textract.*

### Phase 1: Ingestion - the S3 bucket

Scanned forms land in S3. We reused an existing bucket, YOUR_FORMS_BUCKET, in us-east-1.

1. S3 → confirm the bucket exists (default encryption is on automatically).
2. Agree a key naming convention so both pages of one form group together:

```
forms/{yyyy}/{mm}/{dd}/{form_id}/page-1.jpg
forms/{yyyy}/{mm}/{dd}/{form_id}/page-2.jpg
```

*Exit criterion: you can upload both pages of a form under the same form_id path.*

### Phase 2a: Seven stub Lambdas

Key technique: build the pipeline's PLUMBING before its INTELLIGENCE. Each pipeline stage is a Lambda that, for now, just returns fake ('stub') data. This lets us prove the whole flow runs end-to-end before adding real Textract/Bedrock (Phase 3).

Create each one: Lambda → Create function → Python 3.12 → Additional settings → Custom execution role → Use an existing role → contoso-lambda-role → Create → paste code in the Code tab → Deploy.

The seven stubs (each just passes data through and adds a field):

```python
# ValidateUpload
def lambda_handler(event, context):
    return {**event, "form_id": event.get("form_id","TEST-001"), "valid": True}

# ExtractText  (later: real Textract)
def lambda_handler(event, context):
    return {**event, "rawText": "canned textract text"}

# MapAndScoreFields  (later: real Bedrock/Claude)
def lambda_handler(event, context):
    return {**event, "fields": {"tntNumber":"1234567890"},
            "minConfidence": event.get("minConfidence", 0.95)}

# AutoFillWrite / CreateHumanLoop / WriteAuditRecord / PushToOnboardingApp
def lambda_handler(event, context):
    return {**event, "done": True}
```

### How to test a Lambda (do this once, on ValidateUpload):

1. On the function page, click the Test tab → Create new event → Event name: t1 → keep Synchronous + Private.
2. Scroll to the JSON box, delete the sample, and paste this input:

```json
{ "form_id": "TEST-001", "minConfidence": 0.95 }
```

1. Click Save, then Invoke (or the Test button). You should see 'succeeded' and this output:

```json
{
  "form_id": "TEST-001",
  "minConfidence": 0.95,
  "valid": true
}
```

That confirms the stub works. You do NOT need to test the other six - they follow the same pattern and get exercised together when the state machine runs.

*Exit criterion: all 7 functions show 'Deployed', and ValidateUpload returns valid:true on the test event.*

### Phase 2b: The state machine (Step Functions)

Now we wire the seven Lambdas into one orchestrated flow, with the confidence branch and error handling built in.

1. Step Functions → Create state machine → Standard → Code view → paste the ASL → Permissions: Create new role → Create. We named it AICOnboarding.

The heart of the ASL - note the Retry, Catch, and the Choice branch:

```
"ExtractText": {
  "Type":"Task", "Resource":"...:function:ExtractText",
  "Retry":[{ "ErrorEquals":["ThrottlingException"],
             "IntervalSeconds":2,"BackoffRate":2.0,"MaxAttempts":3 }],
  "Next":"MapAndScoreFields" },
"MapAndScoreFields": {
  "Type":"Task", "Resource":"...:function:MapAndScoreFields",
  "Retry":[{ "ErrorEquals":["States.ALL"],"MaxAttempts":3,
             "IntervalSeconds":2,"BackoffRate":2.0 }],
  "Catch":[{ "ErrorEquals":["States.ALL"],"Next":"CreateHumanLoop" }],
  "Next":"EvaluateConfidence" },
"EvaluateConfidence": {
  "Type":"Choice",
  "Choices":[{ "Variable":"$.minConfidence",
               "NumericGreaterThanEquals":0.9,"Next":"AutoFillWrite" }],
  "Default":"CreateHumanLoop" },
```

Test it twice with Start execution:

* Input {"minConfidence": 0.95} → flows to AutoFillWrite → Succeeded.
* Input {"minConfidence": 0.5} → branches to CreateHumanLoop → Succeeded.

*Exit criterion: a full execution traverses every state to Succeeded, and the low-confidence run correctly goes to human review. (This proves the confidence gate - the core of the whole pipeline.)*

### Phase 2c: Auto-trigger with EventBridge + DynamoDB

So far we start the pipeline by hand. Now an upload should fire it automatically. Because pages arrive as two separate events, we count them in a small DynamoDB table and only start the pipeline when both have arrived.

1. DynamoDB → Create table → name contoso-form-tracker → partition key form_id (String) → default (On-demand) → Create.
2. IAM → contoso-lambda-role → add inline policy contoso-start-sfn allowing states:StartExecution on the AICOnboarding ARN.
3. Create a FormAggregator Lambda (same role) with the code below.

```python
import boto3, urllib.parse
ddb = boto3.resource("dynamodb"); sfn = boto3.client("stepfunctions")
TABLE="contoso-form-tracker"
ARN="arn:aws:states:us-east-1:YOUR_ACCOUNT_ID:stateMachine:AICOnboarding"
def lambda_handler(event, context):
    d=event.get("detail",{})
    bucket=d.get("bucket",{}).get("name")
    key=urllib.parse.unquote_plus(d.get("object",{}).get("key",""))
    parts=key.split("/")
    if len(parts)<6: return
    form_id=parts[4]
    r=ddb.Table(TABLE).update_item(Key={"form_id":form_id},
        UpdateExpression="ADD pages :one",
        ExpressionAttributeValues={":one":1}, ReturnValues="UPDATED_NEW")
    if int(r["Attributes"]["pages"])==2:
        sfn.start_execution(stateMachineArn=ARN,
            name=f"{form_id}-{context.aws_request_id[:8]}",
            input=f'{{"form_id":"{form_id}","minConfidence":0.95}}')
```

1. S3 → YOUR_FORMS_BUCKET → Properties → Amazon EventBridge → On.
2. EventBridge → Rules → Create rule → pattern below → target = FormAggregator.

```json
{ "source":["aws.s3"],
  "detail-type":["Object Created"],
  "detail":{ "bucket":{ "name":["YOUR_FORMS_BUCKET"] } } }
```

1. Test in CloudShell: upload page-1 then page-2 under one form_id path; a new AICOnboarding execution should start on the second upload.

*Exit criterion: uploading both pages auto-starts the pipeline - no manual Start execution.*

### Deep dive - how S3 actually triggers the pipeline (A vs B)

A common point of confusion: do you add an S3 'trigger' to every Lambda? No. Only ONE thing reacts to an upload (the FormAggregator). The seven pipeline Lambdas are invoked by Step Functions, never by S3. And there are two ways to make an upload reach FormAggregator.

> **Key idea**
>
> The 7 pipeline Lambdas (ValidateUpload, ExtractText…) have NO S3 trigger - the state machine calls them. Only FormAggregator is connected to S3. A vs B is just HOW the upload reaches FormAggregator.

### Option A - Direct S3 trigger

S3 calls the Lambda itself. When you add an S3 trigger, S3 stores a notification on the bucket: 'on object created, invoke this Lambda.' One hop: upload → S3 → Lambda.

Steps (all from the Lambda side):

1. Open FormAggregator → Function overview → + Add trigger.
2. Source: S3 → Bucket: YOUR_FORMS_BUCKET → Event types: All object create events.
3. (Optional) Prefix: forms/ and Suffix: .jpg so only form uploads fire it.
4. Acknowledge the recursion warning → Add. AWS writes the notification AND the invoke permission for you.

Event shape (note: uses Records):

```python
def lambda_handler(event, context):
    rec = event["Records"][0]["s3"]            # S3 DIRECT format
    bucket = rec["bucket"]["name"]
    key = urllib.parse.unquote_plus(rec["object"]["key"])
    # ...rest (split key, count pages, start state machine) is identical
```

### Option B - S3 → EventBridge → Lambda (what we used)

S3 only ANNOUNCES the upload to EventBridge; an EventBridge rule matches it and invokes the Lambda. Two hops, but decoupled and flexible.

Steps: (1) S3 → bucket → Properties → Amazon EventBridge → On (the only S3-side action). (2) EventBridge → Rules → Create rule with the pattern below → Target = FormAggregator.

```json
{ "source":["aws.s3"],
  "detail-type":["Object Created"],
  "detail":{ "bucket":{ "name":["YOUR_FORMS_BUCKET"] } } }
```

Event shape (note: uses detail, not Records):

```python
def lambda_handler(event, context):
    d = event["detail"]                        # EVENTBRIDGE format
    bucket = d["bucket"]["name"]
    key = urllib.parse.unquote_plus(d["object"]["key"])
```

### A vs B - how to choose

|  | A - Direct S3 trigger | B - EventBridge |
| --- | --- | --- |
| Setup | Simplest (one click) | A toggle + a rule |
| Fan-out to many targets | No | Yes |
| Filtering | Prefix/suffix only | Rich pattern matching |
| Best for | Quick demos | Systems you'll extend (Contoso roadmap) |

Both options still need FormAggregator - the two-page 'wait for both, then go' gatekeeper. A vs B only changes how the upload reaches it. We chose B because Contoso will add more form types (claims, KYC) and EventBridge extends cleanly.

## Part 3 - Things that confused us, cleared up

### “Did we configure Retry/Catch, or was it default?”

We configured it - it was inside the ASL we pasted. AWS adds no retry/catch by default. It only felt like a missing step because the guide listed it separately; the paste already contained it.

### “Is a KMS customer-managed key compulsory?”

No - not for a POC. S3 and DynamoDB encrypt data automatically. A CMK ($1/month each) gives you your own key and an audit trail of every decrypt - a production/compliance nicety, not a functional requirement. We skipped it.

### “Will DynamoDB cost me money?”

Effectively no. On-demand mode is $0 when idle and about $1.25 per MILLION writes. A whole month of testing is pennies. It sits well within the free tier at this scale.

### “My free credits dropped a lot - what happened?”

Lambda, Step Functions, DynamoDB and S3 at test scale cost almost nothing. A large drop means something billed by the hour, 24/7 - usually a NAT Gateway (~$32/mo), VPC Interface Endpoints (~$7/mo each), or leftover EC2/RDS from another project in the same account. Find it in Billing → Cost Explorer → Group by Service, delete what you don't need, and set a small Budget alert.

> **Cost golden rule**
>
> SERVERLESS things (Lambda, Step Functions, S3, DynamoDB on-demand, EventBridge, IAM) are ~free at learning scale - you pay per use, nothing when idle. The things that quietly cost money run 24/7: NAT Gateways, VPC Interface Endpoints, EC2/RDS, and KMS CMKs. Watch those.

## Part 4 - How this maps to the open-source version

### So did the open-source version have a trigger?

Yes - but it didn't look like an AWS trigger. In the open-source app, the 'trigger' was simply the web upload request, and Python then called each function directly, in order, in one process:

```
User drags a form into the web page
        v
Browser sends an HTTP POST to serve.py
        v
serve.py's handler runs and calls, one after another:
   extract()  ->  validate_score()  ->  review screen  ->  finalize()
```

No events, no queue, no EventBridge - just direct function calls, synchronously, top to bottom. That is the fundamental difference between the two builds:

|  | Open-source POC | AWS |
| --- | --- | --- |
| What starts it | An HTTP request to serve.py | An S3 upload event |
| How steps connect | Python calls the next function | Step Functions invokes the next Lambda |
| Style | Synchronous (one process, top to bottom) | Event-driven (decoupled pieces reacting) |
| The 'trigger' | The web handler (do_POST) | EventBridge rule / S3 notification |

> **The chef analogy**
>
> Open-source = one chef cooking the whole meal solo, step by step. AWS = a kitchen where an order ticket (event) triggers each station in turn. Breaking the one program into event-connected pieces is exactly what buys you the retries, the wait-for-a-human, and the automatic scaling you'd otherwise hand-build.

Service-by-service, the same stages map like this:

| Open-source POC (Python + Gemini) | AWS managed service |
| --- | --- |
| Upload web app (serve.py) | S3 + EventBridge (+ Amplify UI later) |
| extract_test.py (Gemini) | Textract + Bedrock (Claude) |
| validate_score.py + GREEN/AMBER/RED gate | Choice state on confidence → human review |
| SQLite + audit trail | DynamoDB |
| MinIO/S3 stand-in (storage.py) | S3 |
| core_app.py pull | API Gateway / Lambda push |

### What's next - Phase 3 (the AI moment)

Replace the two stub Lambdas with real intelligence: ExtractText calls Amazon Textract to read the scan, and MapAndScoreFields calls Amazon Bedrock (Claude) with forced tool-use to turn that text into clean, scored JSON fields. Before that: switch Claude on in the Bedrock console AND add the Bedrock permission back to the role. Then the retry/catch we already wired will finally have something real to protect.

### Appendix - CloudShell / CLI command reference

CloudShell is the black terminal you open from the top bar (the >_ icon). It is already logged in as you, so no setup. These are every command we used, with what each one is for. Great for students to see how the same things you click can be checked or done from the command line.

### Find your identity and resources

Get your 12-digit Account ID:

```bash
aws sts get-caller-identity --query Account --output text
```

List all S3 buckets in the account:

```bash
aws s3 ls
```

Confirm which region a bucket lives in (null = us-east-1):

```bash
aws s3api get-bucket-location --bucket YOUR_FORMS_BUCKET
```

### Check what could be costing money

List your KMS keys by alias (empty = no customer-managed keys = no $1/mo charges):

```bash
aws kms list-aliases \
  --query "Aliases[?starts_with(AliasName,'alias/contoso')].[AliasName,TargetKeyId]" \
  --output table
```

List NAT gateways (each ~$32/mo - delete if unused):

```bash
aws ec2 describe-nat-gateways \
  --query "NatGateways[].[NatGatewayId,State]" --output table
```

List VPC interface endpoints (each ~$7/mo):

```bash
aws ec2 describe-vpc-endpoints \
  --query "VpcEndpoints[].[VpcEndpointId,ServiceName,VpcEndpointType]" --output table
```

### Inspect what we built

List the pipeline Lambda functions and their ARNs:

```bash
aws lambda list-functions \
  --query "Functions[].[FunctionName,FunctionArn]" --output table
```

List Step Functions state machines:

```bash
aws stepfunctions list-state-machines \
  --query "stateMachines[].[name,stateMachineArn]" --output table
```

Peek at a row in the page-tracker table:

```bash
aws dynamodb get-item --table-name contoso-form-tracker \
  --key '{"form_id":{"S":"FORM123"}}'
```

### Get the ARN of every resource we created

An ARN (Amazon Resource Name) is the unique ID of a resource, e.g. arn:aws:lambda:us-east-1:YOUR_ACCOUNT_ID:function:ValidateUpload. Here is one command per resource type:

```bash
# IAM role
aws iam get-role --role-name contoso-lambda-role \
  --query Role.Arn --output text

# All 8 Lambda functions
aws lambda list-functions \
  --query "Functions[].[FunctionName,FunctionArn]" --output table

# Step Functions state machine
aws stepfunctions list-state-machines \
  --query "stateMachines[].[name,stateMachineArn]" --output table

# DynamoDB table
aws dynamodb describe-table --table-name contoso-form-tracker \
  --query Table.TableArn --output text

# EventBridge rule
aws events list-rules \
  --query "Rules[?starts_with(Name,'contoso')].[Name,Arn]" --output table

# S3 bucket ARN is always arn:aws:s3:::<bucket-name>
echo arn:aws:s3:::YOUR_FORMS_BUCKET
```

One-shot: list the ARNs of EVERYTHING tagged in the account (uses the Resource Groups Tagging API):

```bash
aws resourcegroupstaggingapi get-resources \
  --query "ResourceTagMappingList[].ResourceARN" --output table
```

### Trigger the pipeline (the two-page upload test)

Make a dummy file and upload both pages under one form_id path:

```bash
echo test > sample.jpg
aws s3 cp sample.jpg \
  s3://YOUR_FORMS_BUCKET/forms/2026/09/04/FORM123/page-1.jpg
aws s3 cp sample.jpg \
  s3://YOUR_FORMS_BUCKET/forms/2026/09/04/FORM123/page-2.jpg
```

Then check that a new execution started:

```bash
aws stepfunctions list-executions \
  --state-machine-arn \
  arn:aws:states:us-east-1:YOUR_ACCOUNT_ID:stateMachine:AICOnboarding \
  --max-results 5 --query "executions[].[name,status]" --output table
```

> **How to read these commands**
>
> Every AWS CLI call is: aws <service> <action> [--options]. The --query part filters the JSON output (JMESPath) so you only see the columns you want; --output table just prints it prettily. The backslash (\\) at line ends just continues one command across lines - you can also type it all on one line.

**You have now built a real, event-driven, serverless AI pipeline skeleton on AWS - and, more importantly, you understand why each piece is there. That understanding is what turns a form-filler into a cloud engineer.**

## Additional Information

### The difference (one line)

1. **Lambda = a worker - runs one piece of code, does a job, stops.**
2. **Step Functions = the manager - decides which workers run, in what order, handles retries/branching/waiting.**

**Lambda *does* the work; Step Functions *coordinates* the work.**

### Which comes first - depends on what you mean

**At RUN time → Step Functions comes first. When a form arrives, Step Functions starts, then it *calls* each Lambda in turn:**

### Step Functions (manager starts)

### → calls ValidateUpload (Lambda)

### → calls ExtractText (Lambda)

   **→ calls MapAndScoreFields (Lambda) ...**

**The manager runs first and hands out the jobs.**

**At BUILD time → Lambda comes first. You must create the Lambdas before the state machine, because the state machine's JSON *points to* their ARNs. You can't reference a worker that doesn't exist yet. That's exactly the order we followed: 7 Lambdas → then the AICOnboarding state machine.**

### Quick analogy

**A restaurant order ticket system (Step Functions) directs the cooks (Lambdas). At dinner service, the ticket system runs the show (first at run time). But you had to hire the cooks before you could write tickets telling them what to do (first at build time).**

**So: build the Lambdas first; at run time Step Functions leads and calls them. Want this added to the doc too?**

## Where to go next

The full pipeline, with real extraction, the human review step and the final write, is described in [architecture.md](architecture.md) and set up in [setup.md](setup.md). The Lambda source is in [../lambdas](../lambdas).
