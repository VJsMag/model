# Pinned test inventory

The Linux CPU audit ran the Python suite independently on the reviewed main commit and all 21 open PR heads. Each run used a detached scratch checkout and cached Python 3.12 development tools. These counts verify the exact code snapshots and are separate from CI status, code review and independent acceptance.

| Snapshot | Commit | Python suite |
| --- | --- | --- |
| main | `5ef4c8febed4716501114fd59bde7791462506d9` | 89 passed, 159 subtests passed |
| [#58](https://github.com/VJsMag/model/pull/58) | `f0302a91e1d83c1d7b1160518010ac213feebaa1` | 67 passed, 1 skipped, 120 subtests passed |
| [#65](https://github.com/VJsMag/model/pull/65) | `5fe6be93fdc24474b4fe06f1c87abe2057fb2bd3` | 99 passed, 159 subtests passed |
| [#66](https://github.com/VJsMag/model/pull/66) | `98eac768fcd9ece5a83e2ca46d3d18681195d329` | 99 passed, 165 subtests passed |
| [#67](https://github.com/VJsMag/model/pull/67) | `ca690ea40199e407942fd4c9b78eb786fa330190` | 103 passed, 162 subtests passed |
| [#68](https://github.com/VJsMag/model/pull/68) | `9b0288eefefd56a1b491458ad95b9a5801d96d20` | 99 passed, 197 subtests passed |
| [#69](https://github.com/VJsMag/model/pull/69) | `0bc0f8a019d469f7f4f57438aec359fc92c6d011` | 102 passed, 1 skipped, 166 subtests passed |
| [#70](https://github.com/VJsMag/model/pull/70) | `daeddf9b9c30a346984cabc99c5c435b999d4956` | 98 passed, 173 subtests passed |
| [#71](https://github.com/VJsMag/model/pull/71) | `946777e64bffbcab10dd81658d93cb9edc35e89e` | 103 passed, 162 subtests passed |
| [#72](https://github.com/VJsMag/model/pull/72) | `ee903691cc9088b78d8ade25fe1eb3c1e3e11bb8` | 100 passed, 2 skipped, 168 subtests passed |
| [#73](https://github.com/VJsMag/model/pull/73) | `32352ba6ff7e2db9804cd10a57cc533ffc670bc0` | 100 passed, 188 subtests passed |
| [#74](https://github.com/VJsMag/model/pull/74) | `ce29eb8a89b6db75751775f77c83b9c53610b373` | 100 passed, 161 subtests passed |
| [#75](https://github.com/VJsMag/model/pull/75) | `3e488476af0d0492cf85c55fe1fe48bf3bcda75d` | 102 passed, 163 subtests passed |
| [#76](https://github.com/VJsMag/model/pull/76) | `fad6590c99a1e54c53b81c9c2ee8174b4a26c6d7` | 108 passed, 159 subtests passed |
| [#77](https://github.com/VJsMag/model/pull/77) | `daf6c40676d7b511de520a923cd98f4d09f8a5e4` | 136 passed, 159 subtests passed |
| [#78](https://github.com/VJsMag/model/pull/78) | `b03715c08c373ce10183ed9d84449b8abf2bd532` | 129 passed, 159 subtests passed |
| [#79](https://github.com/VJsMag/model/pull/79) | `81ccf2039447ab61ef24fd999ab85e1e690e6a95` | 189 passed, 159 subtests passed |
| [#80](https://github.com/VJsMag/model/pull/80) | `4c8614e23523d8dfca7a5ba39319074c76029c99` | 214 passed, 159 subtests passed |
| [#81](https://github.com/VJsMag/model/pull/81) | `5fcc17762317002cff3ac404087bbf2d9a97fc36` | 104 passed, 159 subtests passed |
| [#82](https://github.com/VJsMag/model/pull/82) | `72a3935dcbf10d2667ffb47423c5ee347e045799` | 114 passed, 159 subtests passed |
| [#83](https://github.com/VJsMag/model/pull/83) | `dc7146c54a0c9a7e1951b2677f9abd031d1befb3` | 76 passed, 1 skipped, 120 subtests passed |
| [#84](https://github.com/VJsMag/model/pull/84) | `f7aaf99af19a0dc9e2576f2236aeaa0673f5484f` | 101 passed, 159 subtests passed |

The plain runs skipped the separate journal bridge on #58/#83, the optional NumPy backend on #69, and provisioned shader compilers on #72. The scratch gateway probe subsequently ran the journal bridge. With locally provisioned NumPy 2.4.2, #69's targeted projection run passed 14 tests and 7 subtests. With the pinned glslang and Naga WASI files and the existing Wasmtime installation, #72's targeted shader run passed 13 tests and 12 subtests. Those runs used synthetic inputs and performed no downloads.

To repeat a snapshot, use a detached worktree at the commit above, select the locked Python 3.12 test environment and run `PYTHONPATH=src python -m pytest -q -rs` from that checkout. Optional tool pins are documented in the relevant PRs. The head table records the state before this integration PR was opened.

The clean integration checkout at `04f81292670d2118015daf0ad548043a46762b92` passed 92 Python tests, 159 subtests and both Rust tests. The locked dependency check, repository guard, Ruff and mypy passed. Its installed wheel produced byte-identical synthetic demo JSON to the source checkout. Both scratch probes completed from the same clean checkout.
