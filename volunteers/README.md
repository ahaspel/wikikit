# Volunteer proofreading

[Choose a book](https://referenceroom.org/volunteer.html) or
[preview a Century page](https://referenceroom.org/volunteer/century/desk.html?preview).
The preview needs no account. Volunteers authorize their GitHub identity
in the browser. Only the publisher installs the GitHub App.

## How review works

A volunteer can have one active draft per book and multiple submissions
under review. Each submission has its own pull request. Volunteers can
start a fresh batch from the desk immediately after submitting.
The queue uses the numeric GitHub
account ID. A conditional write to DynamoDB prevents two claims on the same
pages. An idle assignment expires after seven days. Saves renew the batch.
After saving all assigned pages, volunteers can add one more page at a
time from the desk, up to five per batch. They can return an unused extra
page before saving it or reopen saved pages to revise them.
Draft bodies are private and expire from storage after fourteen days
(subject to DynamoDB TTL cleanup). Session tokens expire after twelve hours.

Submit sends all saved pages together, marking them checked. Unsaved
pages stay assigned on the desk. The app reads the current source from the
configured base branch, checks its digest against the bundled source and
creates a new branch named `contrib/<login>-<batch UUID>`. It proposes
only the assigned supplied-page files in a pull request. The application
never writes to the book's default branch, trusted inbox or send trigger.
A retry looks up the original branch and pull request.

Compare the diff with the linked scans before merging. Check the running
head, markup, figure references and text against the original. These are
volunteer edits to the supplied page, not an automatic run of the book's
Python text rules. Review those conventions too. Close an unsuitable PR
without merging. Review status is refreshed when the contributor returns
to the picker. A merge retires the assignment and a closed PR releases it.
If a source changes during review, reconcile it manually. A stalled
submission stays reserved to avoid issuing the same page twice.

Promotion to the trusted desk remains a separate editorial decision.
Use the book's usual collaborator invitation, branch, desk/people.json
and assignment process. Keep volunteers out of that workflow until then.

## Operate the pilot

Use adjacent checkouts of wikikit, reference-room and the edition repos.
Run the following from wikikit in Git Bash with Node 22+, uv and AWS
credentials. Only run registration once. It serves a loopback form for
one hour and writes the GitHub App credentials to a new SSM SecureString
in us-east-1. Never copy credentials to a repository.

```sh
uv run --no-project --with boto3 volunteers/register.py
```

Open http://127.0.0.1:8766/ as the owner. After registration, install the
app only on participating repositories. GitHub Contents and Pull requests
write access are needed to create review branches and propose changes.
The code narrows installation tokens to the configured repository.
The site checks installation access before enabling claims.

To add a book, supply a DeskBook in its tools/desk.py and a
[desk/volunteers.json](https://github.com/ahaspel/century-edition/blob/master/desk/volunteers.json)
like this one. The page numbers are scan leaves.

```json
{
  "id": "century",
  "profile": "CENTURY_DESK",
  "base": "master",
  "title": "The Century Dictionary and Cyclopedia",
  "description": "Check pronunciation marks, italics and divisions between senses.",
  "open": true,
  "from": "ahaspel",
  "pages": ["1:897-906"],
  "batch": 1
}
```

Use a stable ID and only explicitly reserved, previously unchecked pages.
Check the reservation into the edition and bring it into the relevant
trusted desk branches before their next rebuild. Keep existing assignments
in the manifest until reviewed. Do not regenerate merged pages as new work.
For a pause, set open to false and keep the existing desk in the release.

Build each participating book into the same fresh staging directory.
The manifest files in that directory determine which books the API serves.
Run the book build from its clean, up-to-date default branch.

```sh
stage=$(mktemp -d)
(cd ../century-edition && uv run --no-sync python ../wikikit/volunteers/build.py "$stage")
node --test volunteers/service.test.cjs volunteers/receipt.test.cjs
uv run --no-project --with boto3 volunteers/deploy.py "$stage" --apply
uv run --no-project --with boto3 volunteers/publish.py "$stage" --apply
```

Omit --apply for a dry run. Deployment uses CloudFormation stack
reference-room-volunteers in us-east-1. The shared library bucket serves
only the generated public desk files, endpoint address and volunteer UI.
The normal library uploader leaves these files alone. Publish the library
homepage separately after verifying the volunteer flow.

Before announcing, use a real non-collaborator account to sign in, claim,
save, reload, submit and inspect a real PR. Verify the review result
and the contributor's next assignment. Keep the initial pool small.
This pilot keeps each book's current queue in one DynamoDB item and its
manifest with the Lambda code. Partition both before enrolling a large corpus.
