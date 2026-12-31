# LED and large-format display signal planning

The LED module models addressable cabinets, media-server outputs, controller inputs and cabinet runs. It estimates pixel counts, link rates and headroom for a declared topology, and reports which signal paths could remain available under a snapshot. All results are conditional signal estimates. Electrical loads, power distribution, thermal limits, rigging, anchorage and structural capacity require separate engineering. The APIs issue no equipment commands and grant no permission for production changes.

## Contracts and entry points

| API | Use |
| --- | --- |
| `led_types` | Describe cabinet modules and their grid, pitch in millimetres, controller profiles and ports, canvas windows, source output modes, EDID summaries, genlock and primary or backup paths. A processor profile applies to an exact mode, scan and output payload combination. |
| `led_planning.panel_layout` | Round a target raster up to whole identical cabinets and plan spare stock. It assumes an unrotated rectangular array with contiguous nominal pixel pitch. |
| `led_planning.estimate` | Estimate active canvas area, link loads, spare capacity and route dependencies from typed declarations. Findings distinguish violations of supplied limits, unknown quantities and warnings. |
| `led_faults.diagnose` | Evaluate a plan against a snapshot. Results report modeled primary or alternate paths, no path, or insufficient observations. |
| `led_evidence.profile_claim`, `documented_plan` | Bind exact device profiles to private evidence review and recheck source access before returning an evidence-grounded estimate. |

The [plan schema](../contracts/led-plan.schema.json) and [observation schema](../contracts/led-observations.schema.json) describe JSON interchange. Load both into a local schema registry. Schema validation checks record shape. The Python models check cross-record constraints such as unique ports, known endpoints, compatible timing, canvas containment and address allocation. The module provides a typed Python API and synthetic JSON emitters. Receiving and authenticating live observations remains outside this module.

A rational quantity is encoded as an integer `numerator` and positive integer `denominator`. Raster sizes are in pixels, canvas origins use zero-based upper-left pixel coordinates, and run slots in this model are 1-based and consecutive. Cabinet module grids use width for module columns and height for module rows. A null pitch, device firmware, limit, mode list or scan profile is unknown. An empty documented mode or timing list supports no modes in that profile.

### Timing, topology and assumptions

- The media-server mode specifies progressive active raster, exact input refresh, sampling and signal bits per component. Content cadence can differ from output refresh. The fixture uses 60000/1001 Hz. Actual refresh at 60 Hz fails the exact comparison.
- Cabinet timing records optical PWM refresh, a 1-in-N multiplex scan denominator and drive bits. PWM refresh does not enter the input or cabinet-link video bit-rate estimate. Panel links use the explicitly declared transfer mode at the signal refresh. Conversions, proprietary encoding, downsampling or compression require their own documented model.
- Each processor window maps an active raster onto the canvas at 1:1. This model assumes direct feeds, one primary and at most one backup feed per processor, and one primary and at most one backup cabinet run per cabinet. Scaling, fan-out and hidden connections require separate modeling. An EDID summary identifies a capture or override and declares advertised modes. The snapshot can report what arrived at the processor. Actual negotiation and transport verification require independent observations.
- A shared clock declaration names method, domain, profile and rate where applicable. Direct genlock in this model requires the same rational rate as the media feed. Supply a common distribution failure domain if all paths depend on it. Clock matching compares declared references. Phase lock and recovery behavior require separate observations.
- Capacity on each mapped output is reserved independently, including backup runs. The processor total counts pixel copies sent to each port. Spare ports are unassigned endpoints and their additional capacity still depends on controller limits. Declared failure domains govern the modeled redundancy. A shared controller, server output or sync distribution can affect otherwise separate-looking paths.

## Reference formulas and synthetic report

Run the following using the repository's [locked setup](../README.md#offline-development).

```sh
python -m vjsmag.led_fixtures plan
python -m vjsmag.led_fixtures observations
python -m vjsmag.led_fixtures report > /tmp/led-signal-report.json
python -m pytest -q tests/test_led_planning.py
```

| Quantity | Formula or interpretation | Synthetic result |
| --- | --- | --- |
| Cabinet raster | Module width × module columns, and module height × module rows | 64 × 36 px modules in a 3 × 3 grid give 192 × 108 px per cabinet |
| Layout and spare stock | Ceil requested pixel extent divided by cabinet extent on each axis. Multiply installed count by the spare fraction and round up | A 700 × 200 px request uses 4 × 2 cabinets and 1 spare at 10% |
| Canvas and effective pixels | Coverage is the union of cabinet rectangles clipped to the canvas. Gaps are blank. Overlapping allocations are flagged | 768 × 216 raster, 165,888 covered pixels and 0 blank pixels |
| Nominal size | Multiply raster extent by pitch per axis. The result excludes seams, casing, tolerances and support | 1,920 × 540 mm at 2.5 mm pitch |
| Active payload | Mapped pixels × exact frame refresh × bits per component × samples per pixel. RGB and 4:4:4 use 3, 4:2:2 uses 2 and 4:2:0 uses 1.5 | One full RGB 10-bit media feed is approximately 298.30 Mbit/s active |
| Estimated wire rate | Active payload × timing × coding × packet factor + fixed bit/s. Rates use decimal bits/s | The synthetic input uses factors 1.10 × 1.25 × 1 and adds 1 Mbit/s, for approximately 411.16 Mbit/s |
| Per-port limits | Subtract each load from its own rated limit. Compare rates only when the rate basis matches | Four cabinets draw 82,944 mapped pixels per port and approximately 156.61 Mbit/s modeled wire rate. Each port has 1 cabinet, 17,056 pixels and approximately 43.39 Mbit/s of spare rated capacity |
| Controller limits | Compare window width and height independently against the rated canvas, and sum mapped pixels across output ports | Each bank has 14,112 spare mapped pixel copies and 1 unassigned output port |

For actual signal planning, record the exact connector and transport, active mode, blanking and encoding assumptions, device revision, per-port limits and any shared controller capacity. Treat a reserve as headroom to a stated rating under the modeled steady load. Buffers, bursts, contention, switched links and simultaneous server output limits require their own evidence. The supplied synthetic rates illustrate unit arithmetic and do not represent a vendor link.

### Fault cases

| Snapshot change | Modeled result |
| --- | --- |
| Swap two cabinet addresses or drop a processor output | The affected four-cabinet run has an available backup. This model withholds the entire affected run if the observed map is inconsistent. |
| Wrong input raster, lost server output, failed primary feed or 60 Hz instead of 60000/1001 Hz on the primary input | All eight cabinets have a candidate backup route. |
| Primary run's optical PWM refresh differs from its profile | Four cabinets have an available backup. |
| Cabinet physically missing | Its two paths cannot serve it. Other cabinets can remain on the primary paths. |
| Both controllers fail, or the shared sync distribution fails | No modeled route remains. |
| Observations missing | State remains unknown unless other supplied evidence rules out the path. |

A possible backup says that the declared alternate route passes the modeled checks. It does not show that a production switch occurred, that recovery was seamless, or that hardware supports automatic failover. Record feed state, actual processor input mode, clock, output scan profile and actual addressing independently if needed for diagnosis.

## Private evidence review

Keep actual specifications, configuration records, manuals, exact locators and journal data in authorized storage outside Git. Only synthetic profiles and scenarios are included here.

1. For each actual model and hardware/firmware revision, collect the authoritative manual, revision-specific load table, EDID guidance or relevant standard through an approved private source. Record its snapshot digest, exact locator and the applicable tested or rated conditions. For fixed hardware, use a firmware/profile label only when the authoritative record documents it. Leave an unknown revision unset.
2. Build the matching typed profile and generate `profile_claim(profile)`. It binds the entire submitted profile and device revision. Distinct firmware builds can be reviewed independently. Corrected values for the same operating profile require a new claim revision. Admit the claim, source and evidence through the [local decision journal](evidence-rights-journal.md) using the host's authenticated evidence reviewer. Copy the claim's exact `product_version` into the version-scoped source record. A PDF link or imported assertion alone supplies no review.
3. Call `documented_plan(plan, journal, can_view_source=...)` from the trusted local control channel. The authorization callback must enforce the current source revision and actual caller's view permission for the local planning purpose. Imported configuration has no approval or rights field. Assessment requires active, matching claims and at least one official documentation, manufacturer or standards citation per profile. A missing profile, contradiction, withdrawn evidence or missing view permission prevents the evidence-grounded report. The API returns exact citation locators without passages and still labels its math an estimate. Reassess before reusing a result. Public access grants no permission, and this workflow has no publishing or training action.

Private evidence integration, arithmetic and fault outcomes were exercised with synthetic sources and observations. No vendor profile or production installation was assessed.
