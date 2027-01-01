# Contributing scores

**Start with metadata only.** Before pushing to any branch or fork, attaching
anything to an issue or PR, or running Actions, propose the source, intended
checks and uses with the [review checklist](#review-checklist). Keep the score,
screenshots, transcriptions, outputs and permission correspondence out of the
proposal. Even a deleted upload can persist in clones and caches.

These are conservative project rules for the benchmark pilot, not legal advice.
Work offline by default. Keep private material outside Git and Actions. Do not
send scores, PDFs, derived prompts or logs to a service (including AI repair)
without separate approval. Exclude lyrics and recordings from the pilot.

## Review checklist

Copy these fields into a metadata-only review. Use public evidence links or
non-sensitive references to private records. A maintainer checks the evidence
and records the decision **before upload**.

1. **Identify the exact source.** Record work, authors and roles, relevant
   dates, editor, publisher, first publication and later editions, country
   of origin, edition ID, stable source URL or original-work declaration,
   retrieval date, revision, excerpt boundaries, transformations and local
   SHA-256 for each proposed file. Check host download and reuse terms.
1. **Document each layer separately.** For every row below give the creator,
   holder, basis, evidence of authority, terms and version, or explain why
   absent. Check embedded assets, metadata and files inside archives.
1. **Check territories.** Record evidence and conclusions for Canada, the US
   and the country of origin. Consider worldwide distribution, moral rights,
   credit and integrity of the work. An old composition, short excerpt,
   purchase, free download, educational purpose or uploader claim alone
   cannot clear a file.
1. **Decide each use per file.** Mark each of the following allowed, denied
   or pending with evidence and conditions. Only explicit approvals count.
    - Repository redistribution including forks, archives and Docker copies
    - Adaptation including trimming, transcription and simplification
    - Public CI including logs, previews and downloadable artifacts
    - Distribution of derivatives including rendered PDFs and releases
    - External processing by named service, purpose and retention terms
1. **Plan credits.** Draft the [notice](#notice-template), identify where it
   travels and check that all layers permit the proposed combination.
1. **Record the decision.** Log reviewer, date, file digest, evidence IDs,
   allowed uses, limits and expiry. Link the decision from the PR and verify
   the bytes and notices before merging. Reopen review before changing
   source, edition, bytes, credits, terms, evidence, use, destination or
   provider, or when permission expires or is challenged.

| Layer | Check independently |
| --- | --- |
| Composition | Composer and underlying work |
| Arrangement | Arranger and authority to adapt |
| Edition and editorial additions | Editor, fingerings, dynamics and corrections |
| Engraving | Typesetter and layout |
| Scan or PDF | Digitizer, provider terms and included images or fonts |
| MusicXML | Transcriber, conversion source and subsequent edits |
| Annotations | Authors of labels, analysis and comments |
| Reference arrangement | Independent arranger and source permissions for the comparison target |

Prefer originals with explicit grants covering the intended uses, verified
public-domain sources or verified CC0 dedications. Check the dedicator's
authority. Accept CC BY 4.0 only after verifying authority and a workable
attribution plan. Defer NC, ND, share-alike, custom, mixed or unclear terms.
A qualified rights reviewer must resolve doubts and document compatibility
before a maintainer can approve an exception. Record both decisions. If a
needed use remains uncertain, stop and create an independent synthetic case.

## Notice template

Keep a separate notice beside each approved source and bundle it with copies
and derivatives, including CI archives and releases. Keep credits intact when
converting formats. The [MIT license](../LICENSE) covers project software.
It supplies no clearance for third-party scores.

```text
Title, excerpt, edition, version and file ID:
Creators, roles, requested attribution and copyright notices:
Original source and stable URL, retrieval date:
Applicable license or rights basis per layer and full terms URL:
Supplied license notices, warranty disclaimers and other required text:
Prior changes and our changes, by whom and when:
Derivative filename, source ID and applicable terms:
Public review record and use restrictions:
```

For CC BY, include the [CC BY 4.0 terms](https://creativecommons.org/licenses/by/4.0/legalcode.en),
preserve supplied attribution and prior change indications, identify edits
and avoid implying endorsement. Check every distribution format, including
standalone downloads. Withhold any output that cannot carry its notice.

## Three metadata-only decisions

These examples are hypothetical. None approves a repository file.

- **Original exercise A, v1.** The sole author documents original composition,
  engraving and transcription, no other layers, and an explicit worldwide
  grant for redistribution, adaptation, public CI and publishing derivatives.
  The maintainer checks the grant, records the digest and credits, and approves
  those four uses. External processing stays off.
- **Licensed edition B, rev. 2.** The review records public-domain evidence
  for the composition in all relevant territories. The publisher's edition
  page and contributor records confirm authority over the editing, engraving
  and XML under CC BY 4.0. No scan or other assets are included. The notice
  names the creators, links the edition and terms, retains disclaimers and
  records the trim. With that notice bundled, the reviewer approves repository
  copies, adaptation, CI and derivative publication. No service upload.
- **Old work C, recent edition.** The composer's dates are documented, but
  the editor's fingerings and the scan lack terms. Block all uploads, even
  a few bars in a bug report. Describe the failure and build a new synthetic
  example from scratch.

## Existing files

Inventory at `0d6aeb4`. The four files in `tests/data/` introduced by
[PR #112](https://github.com/robert-7/piano-sheet-music-simplifier/pull/112)
describe trimmed Audiveris output with scrambled pitches and retained rhythm,
voices and bar lengths. These headers establish transformations only.

| File | Git blob prefix | Recorded purpose |
| --- | --- | --- |
| `omr_bar_overshoot.musicxml` | `3ee05c7a` | Spill across a barline |
| `omr_overfull_bar.musicxml` | `ac8602cb` | Overfull measure |
| `omr_overshooting_last_bar.musicxml` | `6d584bf1` | Extra final measure |
| `omr_voice_overshoot.musicxml` | `95656698` | Missing voice ID |
| `pdf_smoke.ly` | `c3fe4929` | Original synthetic exercise per header, [PR #124](https://github.com/robert-7/piano-sheet-music-simplifier/pull/124) |

The exercise is also represented in `scripts/smoke_pdf.py` and
`tests/test_smoke_pdf.py`. [Issue #165](https://github.com/robert-7/piano-sheet-music-simplifier/issues/165)
tracks missing upstream evidence for the four OMR files and confirmation of
the exercise grant and outputs. Existing tests and Docker copies are in scope
for review. No new distribution, benchmark reuse or service upload is approved
by this inventory. [Issue #156](https://github.com/robert-7/piano-sheet-music-simplifier/issues/156)
tracks automated checks.

## Report a concern privately

Send the maintainer a [private LinkedIn message](https://www.linkedin.com/in/robertlech/)
using the account linked from the [owner's profile](https://github.com/robert-7).
Give only the path or URL, revision, concern and a private reply route.
Do not post evidence publicly or attach a score. If messaging is unavailable,
request a private contact channel in an issue without identifying the material.

1. The maintainer acknowledges privately, suspends use and publication,
   pauses affected jobs and removes access to suspect artifacts while reviewing.
1. Trace copies through branches, tags, history, Docker images, releases,
   CI logs, artifacts, caches, attachments and derivatives. Remove or replace
   affected files and outputs. Coordinate history cleanup with maintainers,
   GitHub Support, fork owners and downstream users as needed. Deleting from
   the current tree cannot recall existing downloads.
1. Record actions, outstanding copies and the decision without personal data.
   Notify the reporter privately. Restore only after a fresh documented review.

## Review resources

- [CIPO copyright basics](https://ised-isde.canada.ca/site/canadian-intellectual-property-office/en/copyright-learn-basics/copyright-learn-basics-protect-your-original-works-learn-why-copyright-matters)
- US Copyright Office on [investigating status](https://www.copyright.gov/circs/circ22.pdf)
  and [derivative works](https://www.copyright.gov/circs/circ14.pdf)
- Creative Commons [public domain tools](https://creativecommons.org/public-domain/)
  and [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/legalcode.en)
