# Setting up paperless-ngx

PaperlessSplit talks to Paperless through its REST API with the token of an ordinary user. Give that user only
what it needs.

## 1. A user for PaperlessSplit

In Paperless under "Users & Groups", create a user, for example `paperless-split`. It needs no login in the
interface and must not be a superuser. Grant these permissions:

| Permission | Why |
|---|---|
| Documents: add, view, change | upload, read the result, attach the note |
| Notes: add, view | the note "Source: <batch name>" |
| Tags: view | resolve the tags from `TAG_MANUAL` and `TAG_AUTO` |
| Tasks (PaperlessTask): view | follow the processing of an upload |

## 2. The token

Either log in as that user and create the token under "My Profile", or on the command line of the Paperless
container:

```bash
docker compose exec webserver python3 manage.py drf_create_token paperless-split
```

Put it into `.env` as `PAPERLESS_API_TOKEN`.

## 3. Tags (optional)

If a classifier such as paperless-gpt picks up documents by tag, set `TAG_MANUAL` and/or `TAG_AUTO` to those tag
names. The tags must exist and be visible to the user from step 1. A tag owned by somebody else needs the object
permission "view" for that user, otherwise the import fails with "The tag … does not exist in Paperless or is not
visible to the user".

## 4. Ownership of the imported documents

A document uploaded through the API belongs to the uploading user. If you want the documents to belong to your own
account, add a Paperless workflow with the trigger "Document added" that sets the owner and grants view and change
permission to the PaperlessSplit user as well. Without the change permission the note cannot be attached; the
document is then reported as "Imported, but the source note is missing".

The uploaded files are named `PaperlessSplit - <batch name> - <number>.pdf`. A workflow can recognise them by
the filter `PaperlessSplit - *`.

## What arrives in Paperless

- one document per group of pages you confirmed, with the provisional title from the review or, if empty,
  "<batch name> – Document n"
- the tag chosen at import, if tags are configured
- the note "Source: <batch name>", unless `NOTE_ENABLED=false`

Text recognition, the archive PDF and everything else happen in Paperless as with any other upload. Duplicates
that Paperless rejects are shown with a link to the existing document.

Titles, the note label and the document word follow `DEFAULT_LANGUAGE`.
