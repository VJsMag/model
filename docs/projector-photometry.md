# Projector optics and photometry estimates

Use these offline Python calculations to compare proposed projection layouts at one declared viewing position at a time. The geometry API handles rectified throw, raster aspect and visibility. The photometry API adds incident light, screen response, ambient light, projector black leakage and sampled brightness uniformity. Results are planning estimates tied to caller-supplied inputs. [Projection geometry and alignment](projection-mapping.md)

## Describe the system and its evidence

| Contract | Record |
| --- | --- |
| `ProjectorMode` | Exact projector and lens revisions, operating mode, imaging technology and illumination type. The current vocabulary covers three-panel LCD, single- and three-chip DLP, LCOS, lamp, LED, laser phosphor and RGB laser. Technology labels carry no default flux or contrast values. |
| `LensSpecification` | Versioned lens and compatible projector revisions, distance reference, throw and focus ranges, lens shift convention and explicit limitations. Store signed shift as a fraction of full active width or height and record the original convention. The fit check compares uncoupled throw and focus ranges. Combined shift, zoom and focus envelopes need an applicable lens table. Folded and manufacturer-specific geometries require their own layout method. |
| `ContrastObservation` | Exact operating mode and lens, white and black luminance, method, ambient separation, fixed-light status, and conditions. Preserve static sequential full-on/full-off, simultaneous checkerboard and dynamic full-on/full-off as distinct methods. Record pattern, meter position and aperture, output settings, warm-up, and black measurement floor when known. |
| `Material` and `AngularResponse` | Screen material revision, diffuse front reflectance and reciprocal diffuse transmission where applicable. Use a geometry-matched luminance coefficient for a directional screen. It is defined in cd/m² per lx for the stated incident side, angle setup and viewer position. Use a separate record for a changed coating, substrate, orientation or screen revision. |
| `OpticalEvidence` | Exact reference, source revision, locator, date, method and origin label. Documented and caller-reported measurement data also require the SHA-256 of their source snapshot. Keep the actual manuals, measurements and local asset identifiers in the approved evidence workflow. A record here preserves provenance supplied by the caller. Independent review determines authority. |

Use `Bounds(low, nominal, high)` in the units encoded by each API parameter. Declare what the endpoints mean in the evidence record, such as a tolerance or a deliberately conservative range. Calculations propagate interval endpoints through monotone arithmetic. An interval is conditional on the supplied model and carries no probability. Dependencies among inputs can make an envelope conservative. Use separate scenarios for coupled settings or systematic effects outside the envelope. Patch areas and visibility remain fixed for one estimate. The geometry module propagates its own pixel uncertainty and can flag near-mask samples.

## Calculation conventions

| Quantity | Formula and interpretation |
| --- | --- |
| Throw and active dimensions | On a rectified, fronto-parallel plane, throw ratio is `T = D/W`, distance is `D = W × T`, width is `W = D/T`, and height is `H = W/A`, where `A` is active raster width divided by height, multiplied by pixel aspect. Active image area is `W²/A`. Distance starts at the stated lens reference. Keep digital crop, letterboxing and keystone separate from lens geometry. |
| Average illuminance | `E = Φ × η / area` in lux, using incremental luminous flux `Φ` in lumens and an optional optical throughput fraction `η` for losses absent from that source flux. Divide by the illuminated active area. With the same delivered flux, changing the area already changes average lux. |
| Local illuminance | `E = I(θ) × cos(α) / d²` using incremental luminous intensity in candela **in the ray direction**, ray distance in metres, and incidence angle `α` at the surface normal. This is a point-source model. Use a different distribution or local readings for nonuniform fields and near-field optics. |
| Estimated luminance | For a diffuse front surface, `L = ρ × E / π` in cd/m². For a diffuse rear screen, use transmission `τ` on the rear incident field. The Lambertian factor follows from integrating constant luminance times projected solid angle over a hemisphere, which yields π. For a directional screen use `L = q × E` with its exact angular luminance coefficient. Its coefficient already describes the optical response. |
| Ambient contribution | Use `(ρ × Efront + τ × Erear)/π` in the diffuse model, or a separately supplied ambient-only luminance at the viewer. Directional screens with ambient light require the viewer luminance because room lux alone gives no outgoing angular distribution. Ambient is added once per patch, outside the per-projector sum. |
| Black leakage and apparent contrast | Give each beam the incremental full-white field above black. Convert a total full-white value with `incremental_from_full_white` when you have compatible static dark data. A compatible observation supplies `r = Lblack/(Lwhite − Lblack)`. Use the same spatial response for net light and leakage in this model. Apparent black is ambient plus the sum of each projector's unattenuated leakage. Apparent white adds the driven increments. Apparent contrast is `1 + increment/apparent_black`. An unknown leakage leaves black-inclusive estimates unset. A floor that may be zero leaves the upper contrast limit open. |
| Overlap and uniformity | Sum each beam's filtered, driven increment in linear units. Digital attenuation reduces the increment and leaves black leakage. Count nominal footprints with at least two beams for overlap area. Normalize the area-weighted means over all declared patches, including uncovered areas. Report sampled minimum and maximum for both incremental signal and apparent white when available. The minimum-to-maximum uniformity ratio requires at least two samples and is conditional on a nonzero maximum. |

Use `projection_photometry.patch_from_warp` to join the existing geometry model's visibility with individual incident-field inputs. The adapter carries source locators, omits rays blocked by modeled obstacles and retains leakage within the projector footprint when a digital mask zeros the increment. Supply a linear-light drive fraction for each visible beam. The adapter takes that fraction from the photometric input and uses geometry for visibility and edge flags. Reported overlap and uncovered areas are nominal spatial estimates. Narrow seams, scattered light, screen colour, interreflection, changing sightlines and per-channel response require additional measurements or models.

## Compare four synthetic setups

Run the fixture report and its numerical checks from the locked Python 3.12 environment.

```sh
uv run --offline --locked --no-sync python -m vjsmag.photometry_fixtures
uv run --offline --locked --no-sync python -m pytest -q tests/test_projection_photometry.py
```

| Setup | Independent result | What to check on site |
| --- | --- | --- |
| Front projection | 3,000 incremental lm over 10 m² gives 300 lx. Reflectance 0.8 gives 76.39 cd/m² of projected increment. With 50 lx audience-side ambient and the fixture leakage, apparent white is 89.20 cd/m² and contrast 6.96:1. | Confirm active area, output at the exact lens setting, front-surface reflectance and local ambient. |
| Rear projection | With the same incident projection, 0.30 transmission gives 28.65 cd/m² of increment. Front and rear ambient terms give 4.77 cd/m² combined. Apparent white is 33.45 cd/m². | Check both sides of the screen and the audience viewing cone. Repeat under the intended room lighting. |
| Architectural mapping | 12,000 cd in the ray direction at 10 m with incidence cosine 0.5 gives 60 lx. Reflectance from 0.32 to 0.48 gives 6.11–9.17 cd/m² of increment. Apparent contrast is unavailable without a black input. | Sample façade materials and orientations independently. Confirm spill, shadows, surface conditions and ambient changes. |
| Immersive overlap | Two projectors at half drive match a neighboring patch at 31.83 cd/m² of increment, over 1 m² of nominal overlap. The overlap reduces modeled contrast from 13.35:1 to 13.20:1 because both black floors contribute. The three-patch signal uniformity is 0.80. | Measure each projector in isolation, then measure combined bright and dark patches from several viewer positions and inspect seams at a finer spatial pitch. |

For a 16:9 square-pixel raster with axial distance 9.8–10.2 m and throw ratio 1.9–2.1, the independent width range is 4.67–5.37 m and the area range is 12.25–16.21 m². A requested 5 m width at the same ratio range requires 9.5–10.5 m of axial distance. These results use the endpoint quotients and products directly. [Synthetic report generator](../src/vjsmag/photometry_fixtures.py) · [Test cases](../tests/test_projection_photometry.py)

## Technical references and field scope

- The BIPM *SI Brochure*, ninth edition, gives the SI unit relationships for candela, lumen and lux. The calculations use metre and square metre for the geometry and candela per square metre for estimated luminance. [BIPM SI Brochure](https://www.bipm.org/en/publications/si-brochure)
- CIE S 017/E:2020, *International Lighting Vocabulary*, provides terminology for luminous flux, illuminance, luminance, luminance coefficient and diffuse reflection. The formulas above state the specific optical assumptions used by this code. [CIE International Lighting Vocabulary](https://cie.co.at/e-ilv)
- ISO/IEC 21118:2020 covers information to be included in data projector specification sheets. Record the exact test method and mode before comparing manufacturer ratings. The fixture calculations use the formulas above and independently chosen synthetic inputs. [ISO catalogue search for 21118](https://www.iso.org/search.html?q=ISO%2FIEC%2021118)

The public standards links provide background. Published conformance test procedures, live projector measurements and field calibration were outside this evaluation. Laser safety and physical installation decisions require the applicable site assessment and qualified personnel. [Issue #41](https://github.com/VJsMag/model/issues/41)
