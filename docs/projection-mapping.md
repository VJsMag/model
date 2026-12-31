# Projection mapping estimates

The projection mapping module computes geometry and overlap for a surveyed plane or finite circular cylinder. Calculations run locally with synthetic or caller-provided geometry. A result from either the reference or NumPy solver is an estimate. A technician must establish the acceptance tolerance, validate the measurements and record the result for the actual installation.

For illuminance, material response, ambient light and photometric overlap, see the [projector optics and photometry estimates](projector-photometry.md).

## API and coordinate conventions

| API | Inputs and outputs |
| --- | --- |
| `projection_math.Frame2`, `Point2`, `Raster` | Name every 2D coordinate frame and declare metres, raster pixels or normalized units. A raster has an active width, height and exact pixel aspect ratio. |
| `projection_math.fit_reference`, `fit_numpy`, `planar_alignment` | Fit a planar map from point pairs with per-axis uncertainty. Transform in both directions, inspect the Jacobian and score independent points. The reference fits exactly four correspondences with rational arithmetic before converting to floats. The optional NumPy solver accepts 4–256 pairs and uses normalized direct linear transformation with SVD. |
| `projection_math.measured_throw_ratio`, `throw_plan` | Estimate throw ratio from an axial distance and active image width, or predict width, height and average raster density at a stated throw ratio. Each measurement includes a source and standard uncertainty. |
| `projection_scene.Rigid`, `Optics`, `lens_shift`, `optical_alignment` | Transform a survey frame, project a 3D point to a camera or projector raster, cast a ray back into the survey, estimate principal-point shift and compare against held-out optical observations. |
| `projection_scene.Plane`, `Cylinder`, `surface_density` | Sample bounded surfaces, intersect rays and estimate directional raster pixels per physical metre. The plane has constant tangent axes. The cylinder has angular and vertical axes with position-dependent tangents. |
| `projection_scene.Triangle`, `BlendRegion`, `warp`, `coverage` | Estimate projector pixels and visibility for surface coordinates. Model external and self-occlusion, feather weights, linear-light drive and area coverage at two grid resolutions. |
| `projection_scene.SeamCheck`, `seam_alignment` | Compare independently observed pixels for shared overlap marks. Report residuals and uncertainty per projector in its native raster. |

Raster coordinates start at the upper-left **edge**. X increases right and Y increases down. Pixel centres are at `(column + 0.5, row + 0.5)`. Optical coordinates are right-handed with X right, Y down and Z forward. Survey-frame axes must be documented. A rigid transform uses metres and applies `R X + t` with a proper rotation. Compose only transforms whose intermediate frames agree. Surface UV spans `[0, 1] × [0, 1]` including the boundaries. The local cylinder axis is Y and angles in radians run from local +Z toward +X.

Camera and projector calculations require a calibration reference, revision, exact locator, date, method, camera or projector lens state, raster, focal lengths, principal point, skew, pose, reported calibration RMS and independent per-axis pixel and principal-point uncertainties. Use calibration parameters on a rectified raster at the documented zoom, focus and resolution. A source may be a synthetic calibration record for offline use. The API records provenance supplied by the caller and models an ideal pinhole. Validate lens distortion upstream and document residual effects. Changes to zoom, focus, pose, raster or lens setup require a new calibration record.

## Formulas and field validation

| Calculation | Reference formula and assumptions | Independent technician check |
| --- | --- | --- |
| Planar transform and alignment | For `q = H [x, y, 1]ᵀ`, use `(qₓ/q𝑤, qᵧ/q𝑤)`. The inverse uses `H⁻¹`. Fits reject repeated, unstable or rank-deficient controls and a projective horizon through the control region. Evaluate residuals as Euclidean distances and report RMS and maximum. The NumPy condition indicator is the ratio of largest to smallest constrained singular value. | Survey coplanar control marks distributed over the image. Verify frame origin and orientation. Check separate marks at the centre, edges and corners. Repeat picks and compare RMS and maximum against the project tolerance. Inspect the error pattern for residual distortion or non-planarity. |
| Camera and projector | After `(X, Y, Z) = R Xworld + t`, use `u = cx + (fx X + skew Y)/Z` and `v = cy + fy Y/Z`. Invert the intrinsics to cast a ray, then apply the inverse pose. The same geometry describes where a camera sees a surveyed point and which projector pixel addresses it. | Calibrate the camera with a measured target observed at varied positions and orientations. Document rectification, then check separate surveyed 3D marks across the raster and depth range. For a projector, compare displayed calibration correspondences with independent screen or rectified camera observations at the recorded lens settings. |
| Throw, aspect and average density | `T = D/W`, `W = D/T`, `A = raster_width/raster_height × pixel_aspect`, `H = W/A`. Density is `raster_width/W` horizontally and `raster_height/H` vertically. The formula assumes a fronto-parallel active image and a fixed zoom. | Measure axial distance from the lens reference used in the applicable throw specification. Measure active image width and height at that zoom. Compare exact raster and pixel aspect with the actual signal path and verify with a dimensioned grid. |
| Lens shift | `(cx/raster_width − 0.5, cy/raster_height − 0.5)` expresses principal point displacement as fractions of the full active raster, positive right and down. | Locate the optical-axis intersection in the documented calibration setup and compare it to raster centre. Convert the vendor's shift sign and full-frame or half-frame convention before comparing. Record any digital crop, keystone or scaling applied in the signal path. |
| Surface position and local density | The plane maps UV to `((u−0.5)W, (v−0.5)H, 0)`. The cylinder maps UV to `(r sin θ, (v−0.5)H, r cos θ)` with `θ = start + u × sweep`. Both apply a rigid survey transform. Directional density is the norm of the pinhole Jacobian applied to each unit surface tangent, in raster pixels per metre. The sagitta of one of `n` equal arc segments is `r(1−cos(sweep/(2n)))`. | Survey offsets across the plane or sample the curve at several heights and angles to test the circular-cylinder assumption. Compare the projected pixel interval between pairs of closely spaced marks with their surface distance along each tangent. Check junctions between curve sections independently. |
| Warp and geometric occlusion | Map a surface point into each projector. The projector must address a pixel inside its active raster and blend region. A closer surface or triangle hit on the optical ray blocks that projector. A finite cylinder uses its nearest accepted quadratic intersection, including self-occlusion. | Compare the geometric warp with an independent surveyed grid. At each seam, record per-projector residuals for the same independent physical marks. Inspect line of sight from the actual lens position along seam and boundary points, including positions where scenery or other obstructions can move. Resurvey if the scene changes. |
| Overlap, feather and linear-light drive | For each in-bounds axis use `min(1, distance_to_edge/feather_width)` or unity for a zero-width feather. Multiply the factors to obtain raw feather `fᵢ`. For unobstructed pixels, normalize `wᵢ = fᵢ/Σf` and estimate drive `wᵢ/responseᵢ`. A drive above 1 is flagged. Coverage uses cell midpoints at resolutions `n` and `2n`. Each cell has area `WH/n²` for a plane or `r × sweep × H/n²` for a cylinder at resolution `n`. | Compare isolated coverage for each projector, then inspect the combined seam with independent registration marks and stepped-light patches. Measure each projector's response and check residual luminance, colour, ambient light and black levels on the actual surface. Inspect narrow gaps at higher spatial resolution. |

Uncertainties use declared independent standard deviations. Scalar formulas propagate them by first-order derivatives. Planar held-out predictions propagate local point-picking uncertainty through the fitted transform and do not estimate parameter covariance from the fit. Optical residuals include the declared projection, surveyed-point and check-pick uncertainties. Surface density holds pose, intrinsics and tangents fixed while propagating point uncertainty. Model mismatch, correlated survey errors, pose or focal uncertainty, grazing rays and blocker motion need separate analysis. Coverage reports tile area near a mask edge under the declared pixel uncertainty. The change between grids is a sampling sensitivity. Zero change can occur even when both grids miss narrow gaps.

The overlap model assumes additive light and a supplied relative linear response. Its output omits optical scatter, ambient light, black level, gamma adjustment and colour correction. The module emits estimates and synthetic SVGs. APIs do not connect to equipment or assess rigging or laser safety.

## Reproduce the synthetic estimates

Use the repository's [offline development setup](../README.md#offline-development).

```sh
python -m vjsmag.projection_fixtures benchmark
python -m vjsmag.projection_fixtures diagrams docs/figures/projection
python -m pytest -q tests/test_projection_mapping.py
```

With a compatible local NumPy installation, run `OPENBLAS_NUM_THREADS=1 python -m vjsmag.projection_fixtures benchmark --numpy`. NumPy 2.4.2 was used for the sample result below. The reference command, diagrams and default offline checks need no NumPy installation.

| Synthetic case | Result |
| --- | --- |
| Exact 2D fit with four separate check points | RMS below `1e-10 px`, with declared conditional check uncertainty of `0.753 px` RMS. |
| Same checks with a deliberate `(3, 4) px` offset | RMS and maximum residual both `5.00 px`. |
| NumPy fit with eight perturbed controls and four separate checks | `0.171 px` RMS, `0.280 px` maximum and normalized condition `3.53`. |
| Camera onto a synthetic cylindrical arc | Three independent pinhole check points give RMS below `1e-10 px`, with `1.947 px` conditional uncertainty RMS. The maximum independent 3D ray-hit error is below `1e-12 m`. The sagitta for 16 arc segments is `6.42 mm`. |
| Plane and cylinder centre density | `133.33 ± 0.27 px/m` and `160.00 ± 0.38 px/m` respectively, both along the two local axes. |
| Two projectors on a plane | `16.00 m²` overlap matches the analytic result. At the centre, each projector supplies half the modeled light. Three independent seam marks recover a deliberate right-projector error of `5.00 px` RMS. |
| Two projectors and a blocker on the curved scene | `1.31 m²` overlap at 12 × 12 samples and `3.24 m²` at 24 × 24. The grid sensitivity is `1.93 m²`. |
| Fronto-parallel throw at `10 m`, ratio 2 and a 1920 × 1080 square-pixel raster | `5.000 ± 0.027 m` active width, `2.813 ± 0.015 m` height and `384.0 ± 2.1 px/m` average density. |

![A flat survey grid and its projection in a rectified camera raster](figures/projection/planar-homography.svg)

![A top view of two projector rays and an obstruction, with the modeled overlap on a cylinder](figures/projection/curved-overlap.svg)
