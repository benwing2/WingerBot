This repository contains scripts used in running WingerBot on Wiktionary.

This file describes installation, common editing workflows, and options for faster live retrieval and editing.

# Installation

This repository uses `uv` as its package manager. `uv` is a fast, modern replacement
for `pip`, written in Rust for speed. To get started:

1. Download and install `uv`. See https://docs.astral.sh/uv/getting-started/installation/
   for instructions. If you're on a Mac, the easiest way is through Homebrew, using
   `brew install uv`.
2. The setup file in `pyproject.toml` specifies that this repository requires version 3.12
   or later of Python. In reality it's likely to run on any version >= 3.7 (when data
   classes were introduced), but it will soon gain 3.12+ type hints. `uv` will automatically
   install the correct version of Python if needed.
3. Run `uv sync` in the top-level directory of the repository to download and install all
   required dependencies (e.g. Pywikibot) in a virtual environment under `.venv`.
4. Set up Pywikibot by creating a file `~/.pywikibot/user-config.py`. See below.

# Running

Use `uv run src/wingerbot/SCRIPT.py [arguments]` from the top level of the repository to run a given
script. Most scripts take arguments, and support a large, standardized collection of arguments to
specify which pages to operate on and whether to save changes (if appropriate). Some of the more
common arguments:

1. `--pages`: Comma-separated list of pages to operate on (with no space after the comma).
2. `--pagefile`: File containing a list of pages to operate on, one page per line.
3. `--cats`: Comma-separated list of categories whose pages should be operated on (with no space
   after the comma).
4. `--category-file`: File containing a list of categories whose pages should be operated on, one
   category per line.
5. `--comment`: Changelog comment to use when saving files. Only required for some scripts; others
   will automatically generate appropriate per-page changelog messages.
6. `--save`: Save changes. Most scripts will not make any changes unless explicitly requested to
   do so.
7. `--diff`: Show a unified diff of the changes that will or would be made to each file.

# Common editing workflows

The two push scripts are useful when changes are prepared offline rather than generated directly
by a bot script. Keep an untouched original file, prepare a separate replacement file, and run
with `--diff` without `--save` first. Both push scripts retrieve live page text before applying
changes; a dump is useful for discovery but is not the authoritative text for saving.

## Replacing templates or other small pieces of text: `push_manual_changes.py`

Use this workflow when only particular template calls or other literal strings need changing,
without replacing an entire language section or page.

### Separate original and replacement files

For example, find occurrences of `{{ux}}` and `{{uxi}}` in a Wiktionary XML dump:

```sh
uv run src/wingerbot/find_template.py --stdin --templates ux,uxi \
    --output-begin-end < enwiktionary-pages-articles.xml > original.txt
cp original.txt replacement.txt
```

For a compressed bzip2 dump, pipe `bzcat enwiktionary-pages-articles.xml.bz2` into the
same command instead of redirecting the uncompressed XML file. Alternatively, use
`--pages`, `--pagefile` or `--refs` instead of `--stdin` to search live pages. Use
`--params` to restrict matches to specified parameters (including `PARAM=VALUE` and
`PARAM!=VALUE`), or `--template-regex` to match template names by regular expression.

The output contains lines of the following form (illustrative):

```text
Page 123 example: Found template: <begin> {{ux|en|An example.}} <end>
```

Edit only the text between `<begin>` and `<end>` in `replacement.txt`, using an editor
or a local transformation script. Preserve page titles, record boundaries, and the number
and relative order of records for each page in both files. The script pairs records by
page title and occurrence order, not by the printed page index. Unchanged records can remain
in both files; pages with no effective changes are filtered out. If removing records, remove
corresponding records from both files, or omit an entire page from the replacement file.
Embedded newlines are normally encoded as literal `\n` in these records.

Preview and then save:

```sh
uv run src/wingerbot/push_manual_changes.py --origfile original.txt \
    --direcfile replacement.txt --comment 'update usage examples' --diff
uv run src/wingerbot/push_manual_changes.py --origfile original.txt \
    --direcfile replacement.txt --comment 'update usage examples' --save
```

The script applies literal replacements to the current page, preserving unrelated changes
elsewhere in it. It warns when the old string cannot be found, when a replacement is already
present, or when the observed length change suggests multiple replacements. These warnings
are not necessarily fatal: a page can be partially changed, and a literal replacement can
replace every occurrence of a string. Inspect warnings and diffs before saving. Use
`--full-lines` to require a match of an entire line, `--include-what-changed` to include
replacement details in edit summaries, and `--no-undo-slash-newline` or
`--undo-slash-newline-in-repl-only` to control decoding of escaped newlines.

### Single directive file

Instead of `--output-begin-end`, use `--output-from-to` with `find_template.py` or
`find_regex.py`. The resulting records contain `<from> OLD <to> OLD <end>`. Change the
second copy to the desired text, leaving the first copy intact. For example:

```text
Page 123 example: Found match: <from> {{ux|en|An example.}} <to> {{ux|en|An improved example.}} <end>
```

Pass this file as `--direcfile` without `--origfile`. An optional `<comment> COMMENT <endcom>`
can supply an embedded edit summary. Prefer the split-file workflow for multiple replacements
on the same page: the current single-file callback has a limitation when changes for one page
are spread across multiple directive records. Group them in one record or use split files.

### Selecting a range of changes

The optional positional arguments `start` and `end` are inclusive page indices. For the
normal directive-derived page list, these refer to the candidate pages after grouping by title
and (in split-file mode) filtering out unchanged or unmatched pages, not to the original dump
indices or physical directive-file lines. For example, append `100 199` to process 100 candidate
pages. Keep the input files and selection options fixed when splitting a run into ranges.

`--start-line N` and `--end-line N` restore directive-file line selection when needed for older
workflows. In split-file mode they restrict the replacement file only; a partial set of records
for a page can therefore fail the occurrence-count check against the original file.

## Replacing full pages or language sections: `push_find_regex_changes.py`

Use this workflow when changes are easier to make in context, or span multiple lines or
sections. Unlike the literal replacement workflow, the push script checks the original text
against the current text of the page or relevant language section before replacing it.

### Whole pages

```sh
uv run src/wingerbot/find_regex.py --pagefile pages.txt --text \
    -e 'old expression' > original-pages.txt
cp original-pages.txt replacement-pages.txt
```

`-e`/`--regex` selects matching pages using Python regular expressions in multiline mode.
Omit the regex with `--text` to retrieve all selected pages. Use `--stdin` with an XML dump
for offline discovery, or `--preload 100` with a live page source for faster retrieval.
`--not` selects nonmatching text; `--only-first-match` limits match reporting.

The output includes blocks like:

```text
Page 123 example: -------- begin text --------
==English==
... original Wikicode ...
-------- end text --------
```

Edit the Wikicode inside the blocks in the replacement file. Preserve the page identifiers
and begin/end marker lines. Keep diagnostic output separate from the Wikicode blocks.
Then preview and save:

```sh
uv run src/wingerbot/push_find_regex_changes.py --origfile original-pages.txt \
    --direcfile replacement-pages.txt --comment 'update entries' --diff
uv run src/wingerbot/push_find_regex_changes.py --origfile original-pages.txt \
    --direcfile replacement-pages.txt --comment 'update entries' --save
```

If the current normalized page text differs from the original, the script skips the page
rather than overwriting intervening changes. If the intended replacement is already present,
it also skips the page. An existing page requires a matching original snapshot, even when
`--allow-page-creation` is specified. A page that was in the original snapshot but is now
missing is not recreated. Keep `--origfile` for edits to existing pages. Do not use
`--allow-page-creation` for ordinary editing; it is intended for deliberate new-page creation.

### One language section

```sh
uv run src/wingerbot/find_regex.py --pagefile pages.txt --lang Spanish --text \
    -e 'old expression' > original-spanish.txt
cp original-spanish.txt replacement-spanish.txt
# Edit replacement-spanish.txt locally.
uv run src/wingerbot/push_find_regex_changes.py --origfile original-spanish.txt \
    --direcfile replacement-spanish.txt --lang-only Spanish \
    --comment 'update Spanish entries' --diff
```

After reviewing, repeat with `--save`. `--lang Spanish` restricts discovery and exported
text to the Spanish section, including its language heading. `--lang-only Spanish` tells
the push script to replace just that section, leaving other languages alone. Do not omit
this option when pushing a single-language export. Both original and replacement must
contain only the requested language heading (unless using headerless text).
Use `--origfile-no-lang-header` only for a specially prepared workflow in which neither
block contains a language heading, not for normal `find_regex.py` output.

For multiple selected languages, `find_regex.py --lang Spanish,Portuguese --text` and
`push_find_regex_changes.py --subset-of-langs` are the corresponding options. The original
and replacement blocks must contain the same languages in the same order, each with
its heading and without leading text outside the language sections. Duplicate or
reordered language headings are rejected. If any changed section no longer matches the
original snapshot, the whole page is skipped. The multi-language replacement path should
still be tested carefully on a small sample before saving.

The push script can also read embedded summaries in `Would save with comment = ...` or
`Skipped, no changes; previous comment = ...` lines preceding the corresponding text block.
`--comment` supplements these summaries; `--comment-only-when-no-existing` uses it only as
a fallback. Supply a summary if none is embedded.

By default, the script iterates replacement-file blocks, using their embedded page indices
for positional range selection (or sequential block numbers if
`--ignore-embedded-page-indices` is specified). This differs from the filtered candidate
numbering of `push_manual_changes.py`. An explicit `--pagefile` or `--pages` selects live
pages instead; only pages with matching replacement records are changed. With the default
replacement-block iterator, exactly unchanged records are skipped before issuing live
requests, but retain their original indices for range selection.

# Faster live retrieval and editing

## Read-only batch preloading

Scripts using the shared live-page iterator (including `find_template.py` and `find_regex.py`)
can use `--preload N`, where N is 1–500, to retrieve revision text in batches instead of
one API request per page. The supported sources are the ordinary live page selections:

- `--pages`, `--pagefile`, `--pages-from-find-regex`, `--pages-from-previous-output`
- `--refs`, `--pages-and-refs`, including template-first ordering
- `--cats`, `--category-file`, including recursive traversal and subcategory selection
- `--prefix-pages` with `--prefix-namespace`, or namespace-only selection with `--namespaces`
- `--specials`, `--contribs`, and script-defined default page, category or reference lists
- Combinations of the above where supported by the shared iterator

```sh
uv run src/wingerbot/find_regex.py --pagefile pages.txt --preload 500 --text > pages-export.txt
uv run src/wingerbot/find_regex.py --refs 'Template:ux,Template:uxa' --preload 500 -e inline --text > inline-pages.txt
uv run src/wingerbot/find_regex.py --cats 'English nouns' --preload 100 -e 'some pattern'
uv run src/wingerbot/find_regex.py --prefix-pages 'pre' --prefix-namespace 0 --preload 100 --text
```

This mode only preloads text and basic revision metadata, not template lists. The existing
selection, page filters, deduplication, original indices, ranges and callback order are
preserved; title-only filters are applied before downloading a batch. Mixed live sources
can share a batch. The source enumeration itself still needs its normal API requests,
and regex matching is local: `-e inline` does not restrict the pages downloaded from a
reference list. The callbacks remain serial. When a callback proposes a change
in a preloaded dry run, the driver displays the proposed change without assigning
it to Pywikibot's Page.text property (which would trigger an unnecessary
bot-exclusion check and template enumeration). Ordinary non-preloaded legacy
calls retain their historical in-memory assignment behavior.

`--preload` prints a sequential elapsed-time and timing summary to stderr, with
batch preload, page read, page processing and HTTP operation statistics. It uses
the existing Pywikibot session and retry behavior without concurrent workers.
Redirecting stdout still captures only the normal script output.

`--preload` cannot be combined with `--save`, `--jobs`, offline text/dump input
(or `find_regex.py --input-from-diff`), or a driver that requests no page text
(e.g. title-only listing). For live concurrent editing use `--edit-preload` instead.
As in the ordinary driver, prefix selection is paired with a namespace
(e.g. `--prefix-namespace 0` for mainspace).

Start with a smaller batch if pages are unusually large. In one 15,202-page retrieval test,
batch size 500 took about 37 seconds; actual performance depends on page size and the server.
Omit `--preload` to use ordinary individual reads.

## Experimental concurrent editing

Both push scripts, `remove_ux_inline.py`, `rewrite_template.py` (reference-only modes),
and the first batch of ordinary transformation scripts support `--jobs N` (1–3). Omitting it retains the legacy execution path;
`--jobs 1` explicitly selects the new sequential path, while 2 or 3 permits simultaneous
page processing and saving. Other scripts do not automatically support concurrent editing
just because they use the common argument parser. Developers can opt in an audited script
that uses the shared `blib.do_pagefile_cats_refs()` live-edit driver by adding
`supports_concurrent_edits=True` to its `blib.create_argparser()` call (do not also call
`concurrent_edit.add_arguments()`). Review its callback and state first: callbacks can run
out of order and simultaneously by default, must be safe on independent pages, and must
return replacement text/summary rather than directly saving pages. A serial transformation
mode is described below. Scripts that call `blib.do_edit()` directly or depend on save
order need a separate integration. Concurrent mode cannot be used for offline input,
`--find-regex-output`, `--no-track-seen`, or `no_fetch_text=True`.
Do not retain or mutate Page objects after a callback returns. In callback code, the
concurrent Pywikibot HTTP wrapper rejects API operations other than query, paraminfo,
parse and expandtemplates. This is a safeguard, not a sandbox: it cannot prevent writes
through another HTTP client or a separately spawned thread. Scripts with direct or
nested saves, moves, deletes, or other mutations must not opt in for modes that
execute those operations. If a script also has pure reference/text transformation
modes, explicitly reject the unsafe options before starting the concurrent driver.

The new path is currently restricted to Pywikibot 11.10.0 and an existing cookie-based
login (not OAuth). Log in normally before using it. It uses separate HTTP sessions for
workers and the producer, a bounded queue (at most twice `--jobs` outstanding page tasks),
and rejects duplicate submitted page titles. Completed page tasks free queue capacity
regardless of submission order. All instrumented HTTP requests, including preloads and
retries, share the same `--jobs` concurrency limit; preloads do not add another HTTP slot.
Common API parameter metadata is warmed up on the producer before page tasks start.
It checks bot-exclusion templates before saving and supplies base revision ID and timestamp, authenticated-user
assertions and page-existence protections to the edit API. Edit conflicts are reported rather
than blindly retried. These safeguards do not make incorrect offline transformations safe.
Dry runs do not save or perform the save-time bot-exclusion check.

```sh
uv run src/wingerbot/push_manual_changes.py --origfile original.txt \
    --direcfile replacement.txt --comment 'update usage examples' --jobs 3 --diff 1 100
```

Use a small dry run and then a small live run before a large job. Only use concurrency within
your bot authorization and Wikimedia API limits. Do not run several concurrent jobs in
parallel to bypass the worker limit.

## Preloading during editing

`--edit-preload N` (1–50) requires explicit `--jobs` and can be used for dry runs or saves.
It already performs the same batched revision-text retrieval as `--preload`; the two
options are alternatives, not additive. With `--save`, it also preloads template
metadata so Pywikibot can perform its normal bot-exclusion checks without a separate
template-enumeration request per page. Dry runs omit that metadata, since they do not
perform the save-time bot-exclusion check. This avoids potentially expensive API
continuation requests on heavily templated pages.
Each batch (including API continuation) is fully retrieved before any of its pages are
handed to workers. The next batch can be fetched while outstanding edits from the
previous batch are still running, subject to the shared HTTP limit. A slow edit no
longer requires the other workers to wait for the entire batch to finish before they
can move on to other batches. At most one new batch is loaded ahead of the bounded
worker queue. The revision used for conflict protection is still the revision
associated with the preloaded text; preloading earlier can increase the time between
read and save, so conflicts remain possible and are not automatically overwritten.

Supported sources now include all live page sources in the shared driver:
`--pages`, `--pagefile`, `--pages-from-find-regex`, `--pages-from-previous-output`,
`--cats`, `--category-file`, `--refs`, `--pages-and-refs`, `--specials`,
`--contribs`, namespace/prefix selection, and default page/category/reference lists.
Both push scripts' normal candidate sources also work (including replacement-file
blocks for `push_find_regex_changes.py`). Filtering, deduplication and source indices
are handled on the producer before assembling batches. Do not combine
`--edit-preload` with `--preload` or offline input.

When editing a live category or backlink list, the saves may change the membership
of the list while it is being enumerated. Neither sequential nor concurrent iteration
is a fixed snapshot. Use a previously collected `--pagefile` if stable membership,
exact ranges or reliable replay matter.

```sh
uv run src/wingerbot/push_manual_changes.py --origfile original.txt \
    --direcfile replacement.txt --comment 'update usage examples' \
    --jobs 3 --edit-preload 10 --diff 1 100

uv run src/wingerbot/push_find_regex_changes.py --origfile original-pages.txt \
    --direcfile replacement-pages.txt --comment 'update entries' \
    --jobs 3 --edit-preload 10 --diff 1 100
```

No separate page list is needed with `push_find_regex_changes.py`; the edited blocks
are preloaded in the same way as manual changes (revision text in dry runs,
revision text plus template metadata for saves).

Batch size 10 is a conservative starting point. In successful 200-edit tests with three
workers, preloading reduced API requests from 600 to 208–220, and internal execution time
from about 71 seconds to 55–59 seconds before overlapped preloading was implemented.
Larger batches did not consistently improve total shell wall time. With overlapping
batches, a small batch can still keep workers busy even when a particular page is very
slow, though larger batches may reduce the number of query requests. Network failures
have occurred during testing; do not treat the feature as fully reliable for unattended
editing yet.

## Concurrent template-reference rewriting

`rewrite_template.py` supports `--jobs` and `--edit-preload` for its ordinary
reference and parameter transformations (including filters, recognized-parameter
checks, renaming, additions, removals and numeric insertions). It reads the options
once, and callbacks do not mutate shared rename state in these modes. A preview
of converting existing invocations of `uxi` to the already existing `ux` template:

```sh
uv run src/wingerbot/rewrite_template.py -t uxi -n ux \
    --jobs 3 --edit-preload 50 --diff 1 100
```

Once reviewed, run the desired selection with `--save`. For a stable input list
and resumable run, use an explicit `--pagefile` plus `--edit-journal` with the
same template and transformation options. Live reference lists can change as
pages are rewritten, so numeric ranges on such lists need not select the same
titles on a later run.

**Renaming references is not moving the template page.** The `-n` option changes
invocations. Do not give `--rename-templates` when the new template already exists.
Physical moves (including documentation and talk-page moves) continue to require
the legacy path without `--jobs`. `--serial-process` is not sufficient to make
these moves safe because saves can still be in flight.

Directive files may be used in concurrent mode if every directive is reference-only.
An explicit third field determines the operation:

| Directive | Reference rewrite | Actual template page move | Concurrent support |
|---|---|---|---|
| `rewrite` (new) | Yes | No | Yes |
| `delete-all` | Yes | No; lists old templates as deletion candidates | Yes |
| `rename` (also the two-field default) | Yes | Yes | No |
| `delete-butfirst` | Yes | Yes, first old template | No |

For example, a reference-only directive file can contain:

```text
uxi ||| ux ||| rewrite
Old alias 1,Old alias 2 ||| Existing template ||| delete-all
```

Verify that the destination templates exist before such rewrites. A malformed or
moving directive, or conflicting mappings for one old name, is rejected before any
concurrent saves. `--output-pages-to-delete` still records the planned deletion
candidates, **not** evidence that all references were successfully updated. Check
the result summary and remaining live references before deleting any template.

For reference sources, the script defaults to template-first traversal. Concurrent
editing now flushes and waits for all pending template-reference edits before
enumerating ordinary backlinks of that source, and waits for that reference source
to finish before proceeding to the next. This barrier applies to concurrent
reference traversal with `templates_first` or `--templates-first`, not arbitrary
explicit page lists. It preserves the phases without serializing every individual
save. A page-local failure still does not stop unrelated edits by default; use
`--stop-on-page-failure` if completing the template-phase edits is a prerequisite
for continuing. If an explicit pagefile has a genuine template-before-entry dependency,
process those selections as separate runs.

## Serial transformations with concurrent saves

Use `--serial-process` with `--jobs` if the page callback updates shared counters,
accumulates results in dictionaries/lists or otherwise needs input-order execution.
The producer reads and transforms pages one at a time, including the bot-exclusion
check, then hands each changed page to a worker for a protected synchronous save.
The bounded queue and shared HTTP limit still apply. Unchanged pages and dry runs
are completed on the producer without submitting saves. A developer can enforce
this mode for an audited script with
`blib.create_argparser(..., supports_concurrent_edits="serial")`; omitting
`--jobs` still selects the legacy path.

The first repository-wide rollout opts 347 common-driver transformation scripts
(including `rewrite.py`, `clean_etym_text.py` and `templatize_place.py`)
into this serial-only mode. For these scripts, `--jobs 3` automatically uses
serial transformations and concurrent saves; passing `--serial-process` is optional.
The two push scripts, `remove_ux_inline.py`, and the reference-only modes of
`rewrite_template.py` retain the choice of processing mode.
Check a script's `--help` for `--jobs` before using concurrent editing.
The other scripts have not automatically been enabled: direct wiki access,
custom drivers and other operation types require separate review.

For example, to preview a search-and-replace operation using concurrent-mode reads
and ordered callbacks:

```sh
uv run src/wingerbot/rewrite.py --pagefile candidates.txt \
    --from 'old regex' --to 'replacement' --comment 'update entries' \
    --jobs 3 --edit-preload 50 --diff 1 100
```

After reviewing the diff, add `--save` for the live run.

For example, the ordinary template-conversion script can now be run directly:

```sh
uv run src/wingerbot/remove_ux_inline.py --pagefile candidates.txt \
    --jobs 3 --edit-preload 10 --diff 1 100
uv run src/wingerbot/remove_ux_inline.py --refs Template:ux,Template:uxi \
    --jobs 3 --edit-preload 10 --diff 1 100
```

Add `--save` after examining the dry-run changes. `remove_ux_inline.py` has
independent transformations, so it does not require `--serial-process`.

Serial processing does not guarantee serial saves or that previous edits have
become visible to subsequent callbacks; it is not suitable for scripts with those
dependencies. Selection, filtering and revision preloads can also run ahead of the
callback when batching is enabled, so they must not depend on callback side effects.
Direct page mutations remain unsupported. A deferred preparation stops the serial
run because a partially executed callback may have changed accumulated state.
`--edit-journal` is supported, but `--resume-edits` is not allowed in serial mode:
skipping confirmed saves would skip callbacks and potentially invalidate state.

## Edit journals and resuming interrupted runs

For large live jobs, use `--edit-journal FILE` with `--jobs` and `--save`. The file must not
already exist for a new run. It is an append-only UTF-8 JSON Lines ledger, flushed and
synchronized to disk after each record. For example:

```sh
uv run src/wingerbot/push_manual_changes.py --origfile original.txt \
    --direcfile replacement.txt --comment 'update usage examples' \
    --jobs 3 --edit-preload 10 --save --edit-journal edits.jsonl 1 100
```

Records contain a page title and status, e.g.:

```json
{"title": "example", "status": "started"}
{"title": "example", "status": "saved"}
```

Other possible statuses include `unchanged-or-skipped`, `skipped`, `bot-excluded`,
`conflict`, `rejected`, `deferred`, `recovered-saved`, `uncertain`, `uncertain-conflict` and
`failed-or-uncertain`. Some failure records include an optional `detail` field with
the reason (and, for abuse filters, the public filter ID when available). Older
journals remain readable. Cancelled or unsubmitted pages may have no record.
The final summary also counts failures, cancellations and previously saved pages.

For non-serial independent transformations, resume by repeating the same command
with `--resume-edits`. Pages whose latest journal status is `saved` or
`recovered-saved` are skipped **before content preloading**, without downloading
their revisions or templates, running their callbacks or saving them again.
The summary counts them as `resumed-saved`. Remaining pages are packed into
preload batches while preserving their original input indices and range selection.
Other selected pages, including previously unchanged/skipped pages, are
revalidated against live text. Live page sources such as categories and backlinks
still need to enumerate their members; an explicit local page list avoids that
enumeration cost. Keep the same wiki, account, original/replacement files,
transformation and selection arguments: the ledger stores titles and statuses,
not fingerprints of inputs or the target wiki.

If a page's last record is `started`, `failed-or-uncertain`, `uncertain` or
`uncertain-conflict`, resumption without manual review is blocked. The error lists
every affected page, its latest journal status, any recorded reason, and instructions
for review. No separate journal-processing command is necessary.

Make sure the previous run and its outstanding requests have finished, then inspect
each listed page's live wikitext and revision history/diffs:

- **The intended edit saved, or its intended result is already present:** Add
  `--confirmed-saved 'PAGE TITLE'` (using the exact journal title). Repeat this
  option for each confirmed page. The resume operation appends a
  `recovered-saved` record with a manual-confirmation detail; these pages are
  skipped without re-running their transformations. A title already recorded
  as saved is accepted as a no-op on subsequent resumes.
- **The edit did not save and is still appropriate:** No individual flag is
  needed; the script retrieves fresh text and re-runs the transformation.
- **The page changed in the meantime, or the outcome remains unknown:** Inspect
  the intervening edits. Do not resume until it is safe to re-run the transformation
  or the intended edit has been resolved manually. If the page must be omitted,
  prepare a new selection and journal rather than falsely marking it saved.

After reviewing **all** listed pages, repeat the original command with
`--resume-edits --reviewed-uncertain`, plus any `--confirmed-saved` options.
Both review flags are manual assertions, not automatic verification of a live
revision. Normal revision checks remain in force for pages being retried.
Do not reuse one journal for unrelated runs or share it between simultaneous processes.

For other journal analysis, the following optional `jq` command lists the latest
recorded non-success status per page:

```sh
jq -s 'group_by(.title) | map(last) | .[] | select(.status != "saved" and .status != "recovered-saved")' edits.jsonl
```

## Backoff, failures and timeouts

Concurrent mode distinguishes definite rejections from ambiguous writes:

- A MediaWiki `abusefilter-warning` receives at most one retry of the identical
  revision-protected edit, with a diagnostic identifying the warning. This restores
  the normal Pywikibot warning acknowledgement behavior with a retry limit. Use
  `--skip-abusefilter-warnings` to skip these pages instead. A repeated warning,
  a hard `abusefilter-disallowed`, page protection, or a recognized blacklist
  rejection marks the page `rejected`; hard refusals are never retried.
- Explicit revision conflicts (including deletion or creation since preload)
  mark the page `conflict` without retrying a stale edit.
- Explicit server rejections with `maxlag`, `ratelimited` or read-only mode
  trigger a shared cooldown. Up to four retries use minimum delays of 5, 10, 20
  and 40 seconds, respecting a longer valid `Retry-After` up to 300 seconds.
  Exhaustion stops the run rather than continuing to burden the server.
- Connection timeouts and read-only transient network or HTTP failures can
  be retried twice, with shared delays of at least 5 and 10 seconds. Four
  transport/transient server failures in a rolling 180-second window open a
  circuit breaker and stop the run. Account blocks, authentication failures,
  CAPTCHAs, unexpected API errors and other fatal conditions also stop the run.

An ambiguous edit response (e.g. read timeout, gateway failure or missing edit
result) triggers a shared cooldown of at least 10 seconds followed by retrieval
of a fresh page object. If its text matches the intended replacement, the page
is marked `recovered-saved` (this confirms the desired state, not authorship). If the
original revision and text remain, the page is marked `uncertain`; if the live revision
or text differs, it is marked `uncertain-conflict`. Neither case automatically replays
the edit: the original request could still complete. A failed reconciliation query
can also leave an uncertain result. Exhausted safe retries on a worker produce
`deferred`; exhausted preload retries or serial callback read failures stop the run.

By default, isolated rejected, conflicting, deferred and uncertain pages are
reported and the remaining independent pages continue. The final
`PAGES NEEDING ATTENTION` section lists these and other non-successful outcomes
(e.g. cancelled tasks and bot-excluded pages); unsubmitted pages are not listed.
A normally completed run can have these page failures and still exit successfully,
so check the summary and journal, not just the exit status. Use
`--stop-on-page-failure` for workflows where subsequent edits should not be
attempted after a page has failed. This is not transactional: edits already in
flight may finish, and ordered processing alone does not guarantee that one
page's save completes before the next transformation.

A circuit breaker or other fatal error can leave in-flight edits uncertain.
Inspect the journal and live history before resuming. Cancellation during an
active page is conservatively recorded as `failed-or-uncertain` because an earlier
write might have been sent. Neither new command-line option changes the legacy
path without `--jobs`.

For slow pages, consider setting the following in `~/.pywikibot/user-config.py`:

```python
socket_timeout = (15, 120)  # connection timeout, read timeout (seconds)
```

This allows longer for slow responses but also delays detection of stalled requests.
It does not change server-side timeouts. Retain appropriate throttling (e.g.
`minthrottle = 0.1`, `maxthrottle = 1`, `put_throttle = 0` where permitted), and use a
positive `maxlag` (e.g. 5) if you want MediaWiki to reject requests during replication lag.
The legacy configuration example below uses `maxlag = 0`; do not interpret that as a
requirement for concurrent editing.

## Timing and diagnostics

Concurrent runs print result counts and elapsed time, followed by timing summaries with
sample count (`n`), cumulative duration (`total`), minimum (`min`), arithmetic mean (`avg`),
median, 95th percentile (`p95`, nearest rank), and maximum (`max`).

| Timing | Meaning |
| --- | --- |
| `HTTP request` | All instrumented HTTP attempts, including failed attempts |
| `HTTP API action=...` | Same attempts grouped by API operation and selected property names |
| `HTTP slot wait` | Time waiting to acquire the shared HTTP semaphore (excludes cooldown waits) |
| `Pywikibot read throttle` / `Pywikibot write throttle` | Time inside the shared site's Pywikibot throttle, including lock acquisition and any sleep, before entering the HTTP wrapper |
| `paraminfo warmup` | Time to warm the common Pywikibot API parameter metadata |
| `preload batch` | Time to retrieve and validate each editing batch, including HTTP slot waits and continuation |
| `page queue` | Time from submission until a worker starts the task (started tasks only) |
| `page worker` | Time a worker spends in the task, including journal, read, process, save and any reconciliation (only save-stage work in serial mode) |
| `producer prepare` | Serial-mode time to read, transform and prepare each page, including completed no-ops |
| `read` | Retrieval of page text (usually cached when preloading) |
| `process` | Local callback and processing of its result |
| `prepare-save` | Bot-exclusion check and assignment of replacement text |
| `save` | Synchronous save call, including its overhead |
| `reconcile` | Fresh live-state check following an ambiguous edit |
| `backoff requested` | Requested cooldown durations, not actual worker wait time |

HTTP operation labels omit titles, page text, credentials and tokens. The aggregate HTTP
line overlaps the operation-specific lines; do not add them together. Worker timings overlap
one another, so cumulative durations can exceed elapsed wall time. Initialization and cleanup
can add time outside the reported concurrent interval. Worker utilization is cumulative
page-worker time divided by elapsed time times the number of workers. HTTP request
utilization uses cumulative HTTP attempt time and the same denominator (including producer
requests); it measures time spent in requests, not time spent holding slots during
cooldowns or waiting for Pywikibot's throttle. A long tail at the end of a run can lower
both measures. The final worker-throttle percentage counts only throttling inside
worker tasks, not producer-side preloading or serial preparation. The startup
message reports the effective read/write throttle, including any pending server
delay and Pywikibot's process-multiplicity factor.

Concurrent runs also report progress to stderr every 60 seconds. Use
`--stats-interval SECONDS` to change the interval, or `--stats-interval 0`
to disable intermediate reports. Each line shows cumulative collected page
outcomes, interval and overall save rates (excluding journal-confirmed skips),
interval result and HTTP request rates, worker and HTTP utilization, average
edit latency, mean read/write throttle waits, and new retries/backoffs. Interval
utilization is estimated from completed tasks and request durations, so work spanning a reporting
boundary can skew that estimate. Reports continue during producer preloads;
page outcomes may lag slightly until the producer collects completed futures.

`--client-throttle SECONDS` optionally overrides the shared Site's nominal
Pywikibot read and write delays for the concurrent run. For example,
`--client-throttle 0` removes the configured minimum delay **only**, not
server-directed `Retry-After` delays, `maxlag`, shared cooldowns, the HTTP
concurrency limit, retry policy, or edit safeguards. Omit the option to keep
the user's existing configuration. The override is restored after the workers
finish; the user-config.py file is not changed. Use short benchmarks at a rate
and concurrency authorized by the wiki; Wikimedia recommends no more than three
concurrent requests in its [API rate-limit guidance](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits).
Use a private/test wiki for tests intended to measure unrestricted saturation.

Concurrent page output is buffered per task and emitted as completed tasks are collected,
not necessarily in input order. Multiple completed tasks may be collected together, and
producer-side progress messages and Pywikibot's own messages can appear separately.
Page numbers still refer to the original selection; use them rather than output position
when reviewing logs. On the legacy and read-only `--preload` paths, callbacks remain serial in
source order (source enumeration/progress messages may appear before a batch of callbacks).

Concurrent runs also include a retry summary, including successful retries that do not
belong in `PAGES NEEDING ATTENTION`. For example:

```text
Retry summary (actual additional HTTP attempts):
  action=edit, abusefilter-warning: attempts=1, requests recovered=1
  Wiktionary:Grease pit/2014/June — abusefilter-warning (filter 47), saved after retry
  ...
Backoff summary (cooldown requests, may overlap):
  maxlag: 1
```

`attempts` counts additional HTTP calls actually attempted (not retries cancelled before
transmission). `requests recovered` counts HTTP operations that subsequently returned an
accepted response, once per distinct reason; multiple reasons can apply to the same request.
The separate warning-page lines reflect the final page outcomes, not merely successful HTTP
responses. Backoff counts include cooldowns for ambiguous edits that are not retried and are
not counts of additional HTTP requests. The summary describes the concurrent HTTP wrapper,
not retries in the legacy Pywikibot path. No retry or reconciliation policy is changed.

Add `--trace-concurrent` to an explicit `--jobs` run to emit immediate, timestamped
stderr events for parameter metadata warmup, preload batches, page starts/completions and
HTTP attempts. It helps distinguish actual stalls from delayed reporting and does
not change queue scheduling. Trace timestamps begin after authentication warmup.

Run the offline concurrent-edit tests with:

```sh
uv run python -m unittest discover -s src/wingerbot -p test_concurrent_edit.py -v
uv run python -m unittest discover -s src/wingerbot -p test_push_find_regex_changes.py -v
```

The latter exercises the actual shared-driver and find-regex callbacks with in-memory wiki
pages, including unchanged blocks, range selection, single/multiple language sections,
explicit page lists, new-page protection and an edit conflict after preloading.
The tests also check mixed explicit/default category and reference sources, filtering
before preloading, ordered serial callbacks with overlapping saves, and the callback
API safeguard.

# Setting up Pywikibot

## For basic bot use

A sample `~/.pywikibot/user-config.py` file is

```
# -*- coding: utf-8  -*-
family = 'wiktionary'
mylang = 'en'
usernames['wiktionary']['en'] = 'MY_BOT_NAME'

put_throttle = 0
maxlag = 0
maxthrottle = 1

user_agent_description = 'MY_BOT_NAME/1.0 (https://MY_DOMAIN.com; MY_EMAIL)'
```

where `MY_BOT_NAME` is the name of your bot (e.g. `WingerBot`), `MY_DOMAIN.com` is the domain
where information on your bot is found (it may be sufficient to point it to the appropriate
page on en.wiktionary.org), and `MY_EMAIL` is an email address at which you can be contacted
concerning bot changes.

The first time you attempt to use your bot to make changes to Wiktionary, you will be prompted
for your password; or alternatively, for more security, use OAuth, or alternatively (and less
securely), create a file `~/.pywikibot/user-password.py` containing an auto-generated bot
password created through the procedure described in
https://www.mediawiki.org/wiki/Manual:Pywikibot/BotPasswords.

## For admin-account use

Note that if you have an admin account, you need to use that account (rather than your bot
account) to do admin-only operations through your bot like deleting files. This requires you to
use OAuth or a Bot password file rather than manually typing in your password. The easiest way
to use WingerBot in this capacity is by creating a separate directory containing your
admin-account settings, e.g. `~/.pywikibot-admin`. Then, invoke WingerBot using the
`PYWIKIBOT_DIR` environment variable, like this (to delete files):

`PYWIKIBOT_DIR=~/.pywikibot-admin uv run python3 delete.py [arguments]`

## For use accessing a local installation of Wiktionary

If you have a local installation of Wiktionary set up (e.g. in a Docker container, using user
Jberkel's Digero repository, found at https://gitlab.com/jberkel/digero/-/tree/main/mediawiki),
you can use WingerBot to access and make changes to the local installation by creating another
directory to hold the local-installation settings and setting `PYWIKIBOT_DIR` similarly to above
for admin-account use. For example, if you copy your `~/.pywikibot` directory to
`~/.pywikibot-local`, you will need to do the following:

1. Register a MediaWiki "family" for your local installation using a command like this in the top
   level of the Pywikibot repository (you may need to clone a local copy of Pywikibot):

   `PYWIKIBOT_DIR=~/.pywikibot-local python3 pwb.py generate_family_file.py http://localhost:8080/Main_Page localenwikt`

   assuming you are able to access your local Wiktionary installation at http://localhost:8080/.
2. Edit `~/.pywikibot-local/user-config.py`, and set the family to `localenwikt` and your user name
   to `Admin`. (Note if you try to save a file, you will be prompted to enter the Admin password.
   The default password of `admin` won't work because the local installation will try to force you
   to change the password, which won't interact well with Pywikibot. So make sure to change your
   Admin password before doing this.)
3. Run a script using `PYWIKIBOT_DIR=~/.pywikibot-local uv run src/wingerbot/SCRIPT.py [arguments]`
   as usual.
