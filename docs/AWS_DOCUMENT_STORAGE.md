# Milestone 6: private document bucket setup

> **Historical milestone record.** The original bucket setup commands, runtime IAM policy example, and verification commands were superseded by the [current AWS setup guide](AWS_SETUP.md). Use that guide to provision and verify SquareOne storage.

## Original storage decision

Milestone 6 introduced a dedicated private bucket (`YOUR_PRIVATE_BUCKET_NAME`) for user documents, separate from the pre-existing static demonstration bucket (`YOUR_EXISTING_DEMO_BUCKET_NAME`). The storage design used S3 Block Public Access, bucket-owner-enforced object ownership, and S3-managed encryption. Django stored document metadata in PostgreSQL and issued short-lived links for authorized access to S3 objects.

The original IAM example scoped object permissions to the `users/*` prefix but also granted the runtime principal `s3:GetBucketLocation` at the bucket level. That example is superseded. The current app uses the configured region directly. See the [current S3 policy and configuration](AWS_SETUP.md#private-s3-document-storage) for the permissions required by the managed upload, download, and deletion paths.

## Historical verification approach

The milestone used mocked S3 operations in automated document tests and treated a real upload, preview or download, and deletion as a separate owner-run integration check. The earlier setup combined bucket administration, local service startup, and verification commands. The [current verification procedures](AWS_SETUP.md#safe-verification) distinguish local tests from operations that contact AWS.

## Consistency strategy

Uploads write the validated object first and then metadata. A metadata-write failure triggers a compensating S3 delete. Library deletion deletes the S3 object first. If S3 reports an error, database metadata and all application associations are retained and the API reports failure. After S3 confirms deletion, Django deletes metadata and cascades to attachments. Detaching or deleting an application only removes association rows and leaves document objects intact.
