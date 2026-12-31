# Audiovisual signal engineering

The signal graph describes a rig as directed hops between exact logical
ports. The Python entry points are `vjsmag.signal_types.Port` and
`vjsmag.signals.SignalGraph`. The legacy `domain.signal_status` field
comparison remains available to existing callers.

An external link runs from an output to an input through a specified medium.
An internal transfer runs from ingress to egress on the same device.
An HDMI-to-SDI example therefore has three hops. The middle hop needs its
own converter capability evidence. A caller supplies an explicit connected
path. The graph rejects disconnected and cyclic paths.

For cabinet geometry, processor capacity and redundant LED signal paths,
see [LED display signal planning](led-display-planning.md).

## Specify the rig

- Record model, equipment class, firmware, manufacturer reference,
  availability and end-of-life date where known. An unknown EOL date
  remains unknown.
- Record intended signal essence, connector, transport, protocol revision
  and profile on each logical port. An interface carrying both video and
  audio needs two logical signals. List their wire rates once at each
  shared network bottleneck and direction.
- For video, specify codec and any container separately. Record raster,
  progressive or interlaced scan, exact rational frame rate, transmitted
  refresh when applicable, chroma sampling, depth, range, primaries,
  matrix and transfer function. Use `Fraction(60000, 1001)` for the
  NTSC-derived rate and `Fraction(60)` for integer 60.
- For audio, specify sample rate in Hz, channels, bit depth, codec and any
  container. For control and ancillary data, record the exact message or
  data layout. For timecode, specify the label convention and exact rate.
- Specify the clock method, reference domain and profile where applicable,
  with the exact reference rate for genlock. Timecode labels and clock
  synchronization use separate edges. Walk a PTP or genlock path separately
  from the audio or video path it supports. Spec checks do not measure
  phase, actual lock or drift.
- Review each endpoint mode, cable or logical path, and internal
  transfer against an exact source revision and locator. The trusted
  host supplies those statements through `ReviewedSpecifications`.
  Attestation bindings include endpoint model, firmware, profile and mode.
  Positive and negative specifications can be recorded. Expired, withdrawn,
  reported and measured references cannot establish specification support.
  Supply the current review snapshot on each assessment.

The graph accepts HDMI, SDI, DisplayPort, NDI, SMPTE ST 2110, AES67, Dante,
MIDI, OSC, LTC, MTC, PTP, Art-Net, sACN, DMX512 and genlock. A protocol name
only selects the modeled essence and transport families. Exact profiles,
versions and reviewed mode tables determine the scope of each answer.
For example, the ST 2110 video, PCM audio and ancillary profiles are
checked separately. Dante and AES67 are separate selections, and a
Dante endpoint needs a specifically documented AES67 mode to model an
AES67 path. MTC carried on MIDI remains timecode. Art-Net, sACN and DMX
remain control, even on paths with matching physical connectors.
Unmodeled connector/transport combinations stay unknown. The modeled
families cover the fixture scope and are extensible to reviewed variants.

## Interpret the decision

| Verdict | Meaning for the declared rig |
| --- | --- |
| Supported by cited specifications | The endpoint and link or transfer specifications cover the exact declared mode. The report lists each source revision and locator. |
| Incompatible | The declared direction, essence or clock constraints conflict, the load exceeds the cited wire rating, or a reviewed specification excludes this mode. |
| Requires converter | The exact modes differ. A compatible common mode or a separately documented adapter, scaler, decoder or bridge can resolve the mismatch. |
| Unknown | Required technical details or current review evidence are missing, interoperability is unconfirmed, or the available specifications conflict. |
| Requires measurement | The specified IP modes have a budget or venue-performance question that requires observations under representative load. The report records a hypothesis. |

Each hop lists the inputs used, a digest of its technical declaration,
available reviewed citations, a reason and a reversible check. Where no
reference is available, the input paths point to the missing or conflicting
declarations. The path result lists every hop even when an early decision
prevents an end-to-end conclusion. A change to a reviewed port or link
requires a new matching evidence binding.

The review channel is local and separate from the rig declarations. It
expects the host to authenticate reviewers and apply the source access and
rights policy before sharing a report. A locator copied into an unreviewed
plan does not establish authority. Keep private equipment inventories,
network details and measurements outside Git.

For transfer functions, image sampling and display evidence, see [color science and image quality](color-science.md).

## Calculators

All calculations use exact rational numbers. The JSON reports represent
them as rational strings.

- `video_payload` reports active-picture bit/s from raster, frame rate,
  depth and average components per pixel. It excludes blanking, link
  encoding, audio and packet overhead.
- `pcm_payload` reports packed sample bit/s.
- `packetized` applies explicitly supplied payload and overhead bytes to
  equally filled packets. `bandwidth_budget` uses wire bit/s and one
  directional bottleneck. Add each simultaneous flow and any documented
  background load. A missing background rate gives an incomplete
  projection. A target overrun suggests checking retained utilization,
  egress drops, queue depth and receiver loss. It does not establish a
  cause or license changing live equipment.
- `frame_delay` and `serialization` return seconds. `latency_budget`
  and `SignalGraph.path_latency` report milliseconds, rated, estimated
  and measured subtotals, and margin if every stage is known. Missing
  stages leave the total and margin unavailable. A subtotal of
  stage measurements is distinct from an observed end-to-end delay.

For offline DSP, tempo and normalized visual controls, see [sound-reactive audiovisual planning](sound-reactive.md).

## Synthetic decision reports

Run these commands from a checkout. They read no live equipment or
network services.

```sh
export PYTHONPATH=src
python3.12 -m vjsmag.signal_fixtures rigs
python3.12 -m vjsmag.signal_fixtures faults
python3.12 -m vjsmag.signal_fixtures calculations
python3.12 -m pytest -q tests/test_signals.py
```

| Synthetic report | Result |
| --- | --- |
| Server → specified HDMI/SDI bridge → capture | All three hops supported by the synthetic specifications. Removing the bridge evidence makes the route unknown. |
| NDI sender → receiver | Requires measurement. The illustrative steady-state load is 160 Mbit/s against a 1 Gbit/s link with an 80% target. An alternative fixture projects 970 Mbit/s and yields a congestion hypothesis. |
| MIDI DIN controller → receiver | Supported for the exact documented fixture control mapping. |
| Genlock reference → receiver | The matching synthetic reference is supported. A different domain, profile or rational reference rate is incompatible on that path. |
| 60000/1001 fps source → integer 60 fps sink | Requires converter for the declared modes. |
| Rated converter plus missing downstream delay | The calculator preserves the 2 ms fixture rating. End-to-end latency and margin remain unavailable. |

The fixture runner reports 30 faults, including output-to-output links,
missing firmware and protocol revisions, codec/container differences,
unverified conversion and network congestion hypotheses. Every public
specification and equipment model in the generated reports is synthetic.
The [TouchDesigner NDI In TOP source](https://docs.derivative.ca/NDI_In_TOP)
returned HTTP 403 from the workspace. Its exact build and receiver
compatibility were not verified. Live equipment, vendor latency and venue
performance remain unmeasured.

For capture-to-delivery planning and media playback estimates, see [filmmaking and audiovisual post-production](filmmaking-post.md).
