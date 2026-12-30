# Offline interface

Issue #2 owns the CLI, dependency locks, envelope schema and offline CI within issue #1.
Published content stays authoritative in the website repository. The local operator owns
editorial and rights decisions. Keep local data in a permission-restricted root outside Git.
Use only synthetic records in this repository and its tests.

## CLI

| Command | Successful output |
| --- | --- |
| `vjsmag doctor --offline` | Python version, SQLite FTS5 availability and offline runtime capabilities |
| `vjsmag demo` | Synthetic retrieval, citation, revocation and hosted-denial results |
| `vjsmag validate FILE [--data-root DIR]` | JSON object with the number of valid records |

The doctor and demo require no credentials, weights or daemon. The module entry point
`python -m vjsmag` provides the same commands as the installed executable.

Validation reads UTF-8 JSONL one line at a time and stops on the first failure. The byte limit
is 1 MiB per physical line, including its line terminator. CRLF and a final line without a
terminator are accepted. Duplicate keys at any depth, blank lines, a UTF-8 BOM, nonfinite
numbers and malformed input are rejected. An empty file yields a count of zero.
With `--data-root`, give a relative slash-separated path. Traversal, rooted and
drive-qualified paths, and symlinks escaping the root are rejected. Without that option, the
operator selects a file directly. Root confinement applies to files in a trusted local
directory and does not provide filesystem isolation from concurrent changes.

| Exit status | Meaning |
| --- | --- |
| 0 | Success JSON on stdout |
| 1 | Invalid record or JSONL input |
| 2 | Invalid CLI usage. Argparse writes usage to stderr |
| 3 | Unreadable file or path outside the configured data root |
| 4 | SQLite FTS5 unavailable |

Operational failures produce a JSON error on stderr. Record failures include a one-based
`line` and, for field errors, a `field`. An unexpected key is reported at the object root
`$` to avoid echoing untrusted keys. Codes are `invalid_record`, `missing_field`,
`invalid_type`, `invalid_value`, `unsupported_version`, `unexpected_field`,
`record_size`, `invalid_utf8`, `invalid_jsonl`, `outside_root`, `file_error`,
and `fts5_unavailable`.

## Envelope and native boundary

The [v1 envelope](../contracts/envelope.schema.json) uses JSON Schema Draft 2020-12.
`vjsmag.contracts.Envelope` represents it in Python. Use stable opaque identifiers,
explicit source revisions and UTC timestamps ending in `Z` wherever a payload includes
a timestamp. The envelope permits kind-specific JSON payloads. Version 1 requires the
integer token `1` on the JSONL wire. Generic schema validators may also accept `1.0`
as an integer value. Validation checks structure. Authorization and evidence admission
remain the responsibility of policy code and the trusted operator.

Python owns file I/O, JSON parsing, schema validation, policy and orchestration. The
dependency-free Rust crate accepts a caller's byte slice and byte limit and returns
borrowed UTF-8 text or `TooLarge` / `InvalidUtf8`. Size is checked before decoding.
Python maps these outcomes to `record_size` and `invalid_utf8`. Both runtimes test the
same [byte vectors](../native/tests/fixtures/bounded-text.tsv). Python ships as a
pure-Python wheel. The crate is an unpublished experiment. A profile demonstrating a
native bottleneck and a separately reviewed interface would precede any binding.
