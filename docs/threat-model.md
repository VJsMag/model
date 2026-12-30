# Editorial threat model

This is a synthetic prototype. The host authenticates the local operator and principals
before constructing an `Authority` or issuing a `Context`. The operator supplies active
source revisions, classifications, exact evidence IDs and grants through that trusted
control channel. Keep the control channel, any future authority store, access tokens and
private source files in permission-restricted storage outside Git. Imported research,
captions, queries and model output are untrusted data.

## Data flow

```text
operator -> principal, source, grant and review state
                                   |
candidate bytes -> bounded intake -> admitted evidence + human review
                                   -> ephemeral FTS5 -> authorized search hits
                                   -> local extracts, quotes and reviewed graph edges
                                   -> cleared public prompt -> loopback ID selection -> recheck -> candidate
                                   -> explicit public export grant -> cited excerpt for human review
```

| Boundary | Decision and data handling |
| --- | --- |
| Intake | Verify the principal, role, purpose, source, active revision, consent, expiry and local destination before decoding. Accept a single bounded UTF-8 JSON attachment with locator, passage and version. Reject extra keys, duplicate keys, malformed data and content outside the operator's evidence pins. Drive and other imports remain candidate inputs. |
| Review | An editor with a source-specific review grant can record a decision through the local control channel. Bind it to the full claim digest, evidence ID and evidence revision. A rewritten claim requires fresh review. Conflicting reviews or unusable supporting evidence block the claim. Rights consent comes from separately provisioned grants. |
| Index and retrieval | Require both index and retrieve grants before writing reviewed evidence passages to ephemeral FTS5. Only passages participate in ranking. Close the index after each search. Recheck all consulted candidates after ranking, including those outside the returned limit. A concurrent state change or expiry discards the result. Search issues identity-bound hit objects for the principal, role and purpose. |
| Local output | Recheck issued hits against the current claim, reviews, evidence and grants before releasing excerpts or quote checks. Reviewed graph edges also require an operator-bound edge approval. A batch or claim combining different access tiers fails closed. |
| Specialist | The operator chooses a literal IPv4 loopback endpoint and clears the exact query, specialist and task for a principal, purpose and time window. Require explicit public-only generation grants. Send the actual query and allowlisted task in bounded JSON, with source strings as data. The provider can return an ordered list of known evidence IDs. It has no tools or ability to write approvals. Build the final candidate and citations from trusted source excerpts. |
| Handoff | Recheck the whole prompt set even if the provider selected fewer sources. A change to authority state, lost permission or expiry during the call discards both provider output and fallback. A provider failure can return a fresh local extract while permissions are current. |
| Export | Rebuild a fresh public excerpt from issued hits and require a separate public-export grant and current local access. The result remains a candidate for human review. Hosted inference and publishing are denied. |
| Logs and caches | Error and decision codes omit attachment contents, queries, prompts, reviewer records and provider text. The prototype uses an in-memory authority and no persistent retrieval index, vector store, answer cache or output log. Revalidate at every handoff. |

The policy recognizes public, internal, embargoed and restricted tiers. A grant names the
principal, role, purpose, exact source revision, action and destination and requires current
consent. A matching expired, revoked or non-consenting grant vetoes an allow. Editors may
review and prepare public exports. Engineers can perform scoped intake, retrieval and
generation. Rights reviewers have scoped inspection. Policy decisions carry a revision and
a reason. Revocation removes admitted evidence, invalidates existing hits and blocks its
re-intake for the life of the authority. The time check prevents a backward clock adjustment
from reopening an expired grant.

## Deployment and verification

Treat the loopback process as a separate trust boundary. The adapter fixes the endpoint path,
rejects redirects and compressed bodies, and caps prompt bytes, response bytes, returned
IDs, generation tokens and wall time. Configure and verify the identity of the worker
before use. Keep the worker in an OS-enforced, no-egress sandbox with CPU, memory, disk,
payload, decompression and wall-time limits. Keep intake on a read-only root and keep
credentials in a separate secret store. The optional strictly scoped, read-only Drive
metadata path is a separate operation. Resolve storage retention, deletion propagation
and rollback before adding durable stores, logs, indexes or caches.

A byte sequence already dispatched to an isolated worker cannot be recalled by this model.
The handoff gate discards its result after revocation. The host is responsible for process
isolation, identity, durable revocation and cleanup on restart. The Python authority is an
in-process control boundary for cooperating code. Real data and a live worker require
independent deployment verification.

Reproduce the synthetic checks from the checkout root.

```sh
PYTHONPATH=src python3.12 -m vjsmag doctor --offline
PYTHONPATH=src python3.12 -m vjsmag demo
PYTHONPATH=src python3.12 -m unittest discover -s tests -v
cargo test --offline --locked --manifest-path native/Cargo.toml
```

Runtime regressions use mocked transports, including a provider blocked while a separate
thread revokes the source. They exercise malicious captions, forged decisions and
citations, stale claims, expiry, oversized input and unsafe endpoint settings. No live
model, Drive data or destination is needed for these checks.
