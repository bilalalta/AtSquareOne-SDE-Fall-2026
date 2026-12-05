# AWS setup

SquareOne uses Amazon S3 for private documents and Amazon SES API v2 for external email. Configure one integration or both according to what you need to demonstrate. The [local quick start](../README.md#quick-start) supports browsing, application tracking, and in-app reminders with neither integration.

## Contents

- [Account and credentials](#account-and-credentials)
- [Private S3 document storage](#private-s3-document-storage)
- [SES identity and application configuration](#ses-identity-and-application-configuration)
- [Restricted SES IAM policy](#restricted-ses-iam-policy)
- [SES backend behavior](#ses-backend-behavior)
- [Safe verification](#safe-verification)
- [Troubleshooting](#troubleshooting)
- [Production transition](#production-transition)

## Account and credentials

Use an AWS account you administer or one where your organization has delegated S3, SES, and IAM setup. The internship demonstration used `us-east-2`. Choose the S3 bucket region and the SES identity region independently. SES sandbox status, identities, and sending limits are regional. [SES production access and sandbox rules](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html).

Create dedicated runtime principals with permissions limited to the required bucket prefix or SES identity and recipients. Provision resources using an administrator or deployment identity. S3 uses Boto3's credential provider chain, so role credentials or short-lived local credentials work when available inside the backend container. The current SES backend accepts an explicit access key and secret and has no SES session token setting or role-provider fallback. Deploying SES with automatic workload credentials requires a backend change or a deployment-specific credential strategy.

Keep credentials in the untracked private `.env` for local Compose, with restrictive file permissions. Use deployment secret storage for a shared environment. Keep S3 and SES credentials separate, and keep both out of frontend builds, example files, shell transcripts, and expanded Compose output. During rotation, update the pair together, recreate the affected containers, and revoke the old pair after verifying the replacement. Previously issued presigned URLs may stop working when their signing credentials expire or are revoked.

## Private S3 document storage

1. In the Amazon S3 console, create a **general purpose** bucket with a globally unique name such as a customized `YOUR_PRIVATE_BUCKET_NAME`. Choose its intended region. Use a DNS-compatible name without dots for compatibility with the virtual-hosted HTTPS endpoint.
2. Keep all Block Public Access options enabled and use **Bucket owner enforced** Object Ownership to disable ACLs. Keep the bucket private. The application authenticates users in Django and signs object requests with the S3 principal. It does not need a public bucket policy. [S3 Block Public Access](https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html).
3. Use S3-managed encryption keys (SSE-S3) for the current app. Uploads explicitly request `AES256`. Review the application's encryption setting and IAM grants before adopting a configuration that requires SSE-KMS. [S3 default encryption](https://docs.aws.amazon.com/AmazonS3/latest/userguide/default-bucket-encryption.html).
4. Create a dedicated IAM policy for the runtime S3 credential or role. For a same-account private bucket, substitute only your bucket name in the object ARN.

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Sid": "SquareOneDocumentObjects",
         "Effect": "Allow",
         "Action": [
           "s3:PutObject",
           "s3:GetObject",
           "s3:DeleteObject",
           "s3:AbortMultipartUpload"
         ],
         "Resource": "arn:aws:s3:::YOUR_PRIVATE_BUCKET_NAME/users/*"
       }
     ]
   }
   ```

   These are object-level permissions. `PutObject` covers uploads through Boto3's managed transfer, `GetObject` authorizes the signed downloads, and `DeleteObject` covers library deletion and compensating cleanup. `AbortMultipartUpload` permits the SDK to clean up failed multipart transfers. The application constructs the regional endpoint directly and uses PostgreSQL for metadata and listing. Its runtime principal needs no bucket-level list or location calls. Inspect bucket properties through the separate setup identity. [Boto3 managed transfers](https://docs.aws.amazon.com/boto3/latest/guide/s3.html), [multipart abort behavior](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/abort_multipart_upload.html).

5. Configure the API service. Edit the private `.env`, substituting your own values. `AWS_SESSION_TOKEN` is needed for temporary credentials when supplying the standard AWS credential trio. Leave the three S3 credential variables empty if a workload role or another suitable Boto3 provider is available inside the container.

   ```dotenv
   AWS_REGION=YOUR_AWS_REGION
   AWS_DOCUMENT_BUCKET=YOUR_PRIVATE_BUCKET_NAME
   AWS_ACCESS_KEY_ID=YOUR_ACCESS_KEY_ID
   AWS_SECRET_ACCESS_KEY=YOUR_SECRET_ACCESS_KEY
   AWS_SESSION_TOKEN=
   ```

6. Apply the changed environment in the intended development or isolated AWS integration environment. Container recreation briefly interrupts the API service.

   ```bash
   docker compose config --quiet
   docker compose up -d --no-deps --force-recreate backend
   ```

The API stores the object key, name, category, and content information in PostgreSQL. The browser obtains a signed URL for each authorized preview or download. The URL expires after five minutes or sooner if the signing credentials expire. Configure object access and deletion before relying on the library. For a versioned bucket, successful deletion of the current object can leave previous versions. Handle version retention as a separate bucket policy decision. [Presigned object access](https://docs.aws.amazon.com/AmazonS3/latest/userguide/ShareObjectPreSignedURL.html).

## SES identity and application configuration

1. Open Amazon SES in the chosen SES region. Create an **Email address** identity that you control, complete the verification message, and confirm the identity shows as verified in that region.
2. Check the SES Account dashboard for sandbox status and quotas. In the sandbox, ordinary recipients must be verified in the same region. SES also provides a mailbox simulator, but the demonstration recipient guard and IAM policy still apply. The simplest demonstration uses one verified mailbox as both sender and recipient. Enter that address consistently in lowercase so account-email normalization matches the application's exact guard. [SES sandbox rules](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html).
3. Attach the [restricted SES IAM policy](#restricted-ses-iam-policy) to a dedicated runtime IAM identity. For this local integration, generate an AWS API access key and secret for that identity. Boto3 calls SES v2 directly. SMTP credentials are unsuitable for this backend.
4. Set the following in the private `.env`. The intended sender must match the verified email and the policy. In demo mode there is no separate allowed-recipient setting. The application uses the sender address itself. `FRONTEND_BASE_URL` determines where email actions lead. Use a loopback URL for private debug testing on the same machine or an HTTPS frontend origin for a deployed environment.

   ```dotenv
   EMAIL_BACKEND=api.email_backends.SESV2EmailBackend
   EMAIL_FROM_ADDRESS=YOUR_VERIFIED_EMAIL
   EMAIL_FROM_NAME=SquareOne
   AWS_SES_REGION=YOUR_AWS_REGION
   AWS_SES_ACCESS_KEY_ID=YOUR_SES_ACCESS_KEY_ID
   AWS_SES_SECRET_ACCESS_KEY=YOUR_SES_SECRET_ACCESS_KEY
   AWS_SES_DEMO_RECIPIENT_ONLY=true
   FRONTEND_BASE_URL=http://localhost:5173
   REMINDER_WORKER_ENABLED=false
   ```

5. Run the local configuration check in [Safe verification](#safe-verification). For request-triggered work, use the same backend recreation command as in the S3 procedure after reviewing the configuration. Configuring SES in the API can enable real verification, recovery, and resume messages immediately when their workflows are invoked. Leave the worker stopped until there is a deliberate reminder delivery decision.

## Restricted SES IAM policy

During Milestone 9A, an IAM policy granting only `ses:SendEmail` produced an authorization rejection for this Raw MIME integration. Adding restricted `ses:SendRawEmail` resolved it in that configuration. Keep both grants scoped to the approved identity and recipient. This records the integration result. SES support and restrictions for sending actions are documented by AWS. [SES IAM access controls](https://docs.aws.amazon.com/ses/latest/dg/control-user-access.html).

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "SquareOneRestrictedSESSending",
      "Effect": "Allow",
      "Action": [
        "ses:SendEmail",
        "ses:SendRawEmail"
      ],
      "Resource": "arn:aws:ses:YOUR_AWS_REGION:YOUR_AWS_ACCOUNT_ID:identity/YOUR_VERIFIED_EMAIL",
      "Condition": {
        "StringEquals": {
          "ses:FromAddress": "YOUR_VERIFIED_EMAIL"
        },
        "ForAllValues:StringEquals": {
          "ses:Recipients": [
            "YOUR_AUTHORIZED_RECIPIENT_EMAIL"
          ]
        }
      }
    }
  ]
}
```

Use the SES region, your AWS account ID, and the verified sender identity's email in the ARN. The first condition restricts the From address. The second limits all recipient values to the mailbox in the list. In the demonstrated setup, substitute the same mailbox for both email placeholders. The exact application recipient check, identity-scoped IAM policy, and SES sandbox are independent restrictions. Lifting one leaves the others in effect.

## SES backend behavior

The backend validates local configuration and builds the message before lazily creating a Boto3 `sesv2` client using explicit SES credentials. Its connection timeout is 5 seconds and read timeout is 15 seconds. SDK standard retry mode is capped at one total attempt, including the original request. The transport ignores configured endpoint overrides. It serializes Django's MIME message with CRLF line endings, base64-encodes MIME parts using 8-bit transfer encoding, and supplies the SES v2 `SendEmail` operation with an explicit sender, destination, and `Content.Raw.Data`. [SES v2 SendEmail](https://docs.aws.amazon.com/ses/latest/APIReference-V2/API_SendEmail.html).

A nonempty message requires exactly one ASCII `To` address, no Cc or Bcc, and a sender matching the configured sender. Overrides of sender, routing, or recipient headers, including `X-SES-*` and `Resent-*`, are rejected. Messages with no recipients are skipped. With `AWS_SES_DEMO_RECIPIENT_ONLY=true`, the recipient must exactly match `EMAIL_FROM_ADDRESS`. Use lowercase `true` or `false` for this setting.

| Classification | Examples |
| --- | --- |
| Accepted | SES returned a usable `MessageId`. The app logs acceptance without logging the identifier. Inbox receipt must be checked separately. |
| Confirmed temporary | Connection establishment failure or recognized 4xx rate throttling. Only eligible reminder work has automatic application-level retries. |
| Confirmed permanent | Invalid configuration or message, known 4xx signature or authorization errors, message rejection, or daily quota exhaustion. |
| Uncertain | Read timeout, unexpected provider failure such as an unclassified server error, or missing/invalid acceptance identifier. Preserve security-link validity and allow an inbox check before considering a new request. |

## Safe verification

### Local checks without contacting AWS

- Use default console email in debug to verify templates and links locally. Console logs include complete message bodies and security credentials. Keep logs private. Automated Django tests use in-memory mail and mock storage in document tests. For development with external delivery suppressed, select `api.email_service.DisabledEmailBackend`.
- Validate SES settings in a one-off backend container. This checks local configuration only, creates no AWS client, reads no application rows, and sends no email.

  ```bash
  docker compose run --rm --no-deps -T backend python manage.py shell -c \
    'from api.email_backends import validate_ses_configuration; validate_ses_configuration(); print("SES configuration format is valid.")'
  ```

- Use [worker readiness](OPERATIONS.md#reminder-worker-operations) for database and activation checks. Simulation is available only inside explicitly configured Django tests.

### Isolated S3 verification

**These steps perform real S3 operations and change isolated test data.** Use a dedicated test bucket or environment, an isolated PostgreSQL database, and a synthetic account and file. On a shared machine use a separate host or override container names and published ports as well as using an isolated Compose project and volume. This repository hardcodes names and ports for ordinary services.

1. Review bucket region, public access, ownership, and encryption in the AWS console as setup administrator.
2. Set the isolated application's S3 configuration and disable email. Upload a small synthetic PDF through the Document Library.
3. Verify its category and metadata in the library, open it using preview, and check download. The object itself should remain private. Handle the returned presigned URL as a credential.
4. Delete the document through the library, then confirm the test object is gone using the storage administrator. Check retained versions separately if using versioning. Do this before deleting the isolated user.

### Controlled SES smoke test

**The following command sends one actual email.** Run it only after authorizing the send to your verified demo mailbox. Set the explicit SES configuration above, retain the sender-only guard, and use an isolated project. The container runs a plain Django shell command and does not start database or worker dependencies. It exercises the configured SES backend with a harmless message and no security link.

```bash
docker compose run --rm --no-deps -T backend python manage.py shell -c '
from django.conf import settings
from django.core.mail import send_mail
from api.email_backends import validate_ses_configuration

if settings.EMAIL_BACKEND != "api.email_backends.SESV2EmailBackend":
    raise SystemExit("Select the SES v2 backend before this smoke test.")
if settings.AWS_SES_DEMO_RECIPIENT_ONLY != "true":
    raise SystemExit("Keep the sender-only recipient restriction enabled.")
validate_ses_configuration()
sender = settings.EMAIL_FROM_ADDRESS
accepted = send_mail("SquareOne SES smoke test", "Controlled transport check.", sender, [sender])
print(f"Accepted messages: {accepted}")
'
```

Expect one acceptance and check receipt independently in the inbox or spam folder. Verification, recovery, and resume confirmation can then be tested through an isolated application's UI using the same authorized recipient. For a real scheduled email test, follow [worker operations](OPERATIONS.md#reminder-worker-operations) against a separate database with its own activation record. Keep ordinary worker services stopped and ordinary reminder data outside the integration project.

## Troubleshooting

| Symptom | Likely cause and safe diagnostic |
| --- | --- |
| `InvalidSignatureException`, `SignatureDoesNotMatch`, or invalid security token | Confirm you paired the intended key ID with its corresponding secret without whitespace. Check IAM key state and system clock. For S3 temporary credentials, verify the session token belongs to the same pair. Check which service receives the setting, without printing the values. |
| `AccessDeniedException` from SES | Verify that the dedicated IAM identity has the actions, identity ARN, and sender/recipient conditions shown above. Check for explicit denies in boundaries or organization policies. Compare the error's action to the restricted grant. |
| Identity unverified or `MessageRejected` | Inspect the identity status, region, exact sender, and recipient verification. With custom MAIL FROM, inspect DNS and SES status. |
| Sending blocked despite verification | Check SES sandbox status in the selected region, the demonstration guard, the IAM recipient restriction, and account sending status. Changing the app guard alone leaves provider restrictions in place. |
| `TooManyRequestsException` or daily quota exceeded | Check SES Account dashboard limits. Short rate throttling can be temporary. The app treats daily exhaustion as permanent for that delivery attempt. |
| Unknown acceptance, timeout, or server error | Look for the sanitized backend outcome and check the authorized mailbox or configured SES delivery telemetry. Avoid repeated submissions. A new security request invalidates the preceding link. |
| S3 403 or region redirect | Compare the exact bucket region and `users/*` object policy, and check credential expiry, bucket policy denies, and required encryption settings. Signing may succeed even if a later request is denied. A bucket-level probe may be denied for a correctly scoped runtime principal. |
| S3 endpoint returns 503 | Check bucket configuration, credentials, region, API logs, and operation-specific permissions. When upload validation fails before storage, inspect the API's `file`, `category`, or `display_name` error. |
| Compose still uses prior environment values | Confirm the intended Compose directory, service, and interpolation sources. Shell variables can override `.env`. Recreate only the affected service. A plain restart preserves its old environment. Use `docker compose config --quiet` and targeted local validators. |

The internship integration first encountered a signature rejection traced to the SES secret. Correcting the pair exposed an authorization rejection. Adding the restricted Raw MIME permission resolved it, and a controlled smoke request returned HTTP 200. Inbox receipt was separately confirmed for the smoke message and all four workflows. IAM Policy Simulator was unavailable under the account's plan. Troubleshooting succeeded using the restricted policy without an account upgrade.

## Production transition

Future production deployment should use organization-controlled AWS resources and an official SquareOne sending domain. Verify the domain in the target SES region, configure DKIM, plan SPF for the envelope domain including custom MAIL FROM where appropriate, and publish a DMARC policy aligned to the sending domain. Obtain production access where required and monitor acceptance, deliveries, bounces, complaints, quotas, and reputation. Add operational handling of suppression and failures. Review app and IAM recipient restrictions together before enabling delivery to a wider audience. [AWS production sending setup](https://docs.aws.amazon.com/ses/latest/dg/getting-started-sending.html).

Use workload roles or equivalent centrally managed credentials and plan the SES transport changes needed for role-based credentials. Define S3 encryption, retention, version cleanup, backups, and auditing, with documented treatment of deleted user data and orphan objects. The application's development services and demonstration identity are intended for controlled operation. See [production deployment](OPERATIONS.md#production-deployment) for the application-side requirements.
