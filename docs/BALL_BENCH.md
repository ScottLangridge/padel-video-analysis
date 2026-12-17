# Ball overlay benchmark

Run from the repository root. Omit the sidecar to test the committed tracks.

```sh
node scripts/ball-bench.mjs data/court7_2026-12-16
node scripts/ball-bench.mjs data/court7_2026-12-16 work/court7_2026-12-16/ball.json --errors
node scripts/ball-bench.mjs data/court7_2026-12-16 --validation
```

The benchmark calls the viewer's trail layer with a canvas stub and records the
centre of its circular marker at a labelled proxy frame time. Both the solid
marker and the uncertain ring count. Coverage is the fraction with a marker,
and accuracy counts missing markers as failures. The two tolerances are 12 and
24 source pixels (8 and 16 px in the 720p proxy). The stricter tolerance is
close to one marker radius on a 960 px wide display. The benchmark exercises
the rally gate, interpolation and gap handling. It does not test browser clock
drift, the trail shape, 3D coordinates or physical events.

## Labels

Each sample in `data/<match>/labels/ball_*.json` records a rally and time.
The proxy frame number is round(25 t). Coordinates u,v use source pixels
(1.5 times proxy coordinates). Samples without coordinates remain in the
manifest to show the selection rate, and are excluded from all scores.

- **Development** uses 30 equally spaced interval midpoints per rally in the
  ten fused rallies with the same numbers as the verifier holdouts in `pipeline/ball_verify.py`. Reviewed up to four
  proposals per still and checked selections in wider crops. The set includes
  pre-serve bounces and loose balls. Some ambiguous objects were removed
  during development after checking disagreements.
- **Validation** takes the numbers of the verifier validation split from
  the original 185 cached files (seed 0, fraction 0.2) as fused rally numbers. Sample every 13 proxy frames
  from round(25 serve_t) + 6 until round(25 end_t), exclusive. There were
  746 samples in 36 rallies. Reviewed the top proposal per still before
  inspecting overlay results. Another 14 random stills from different
  rallies were reviewed in court context without proposals, from 0.25 s
  after serve_t to 0.25 s before end_t (NumPy default_rng seed 71, rallies
  with more than two seconds of play). Two overlapped the regular grid.
  Only four of these 14 had a clearly attributable ball. They carry
  `random: true` and are also reported separately.
- **Easy** is a predefined visual subset within the labelled samples. The
  ball centre must be at proxy row 190 or lower in the picture, clear of
  most back glass and skyline clutter. The time must be at or after
  the original fused serve_t. This rule can include fast smashes and wall
  rebounds and exclude high lobs and ordinary shots at the far end.

**Training overlap.** Fused IDs change when rallies are removed or merged.
For example, fused R075 is raw r078. The sets were sampled by fused number,
so they only partly coincide with their intended raw verifier splits.
Each label file maps frozen fused IDs to raw IDs by matching the original
start times. The benchmark also reports easy samples from rallies outside
the original verifier training split (including verifier validation).
These are 6 of 10 development rallies and 17 of 36 validation rallies.
The validation label positions were chosen without overlay predictions,
including on rallies previously seen by the verifier.

The proposal generator was independent of the tracker. On proxy frame n,
take the minimum of three green-channel differences from the frames two
steps before and after and a 13×13 local mean. Smooth with a 5×5 Gaussian
(σ = 1), divide by 0.08 plus the local 39×39 fraction changing by more than
9 levels since frame n−2, and rank maxima. Inspect the centre of a crop
at each proposal and keep only visually identifiable ball candidates.
Motion streaks, other courts and spare balls can still cause label errors.

**Interpretation.** This estimates marker accuracy conditional on visible
evidence. Isolated bright motion is overrepresented. Missing labels include
out-of-frame lobs, visually ambiguous frames and missed proposals. Neither
set measures the fraction of entire shots tracked, false markers when the
ball is absent, or accuracy on other matches. The verifier used its
validation split for model selection. Adjacent samples are correlated and
the independent random sample is small. Even a very high score here cannot
establish 99% reliability across play.

## Original baseline

Measured with the overlay, match and tracks at `b4faaf5`.

| Set | Labelled | Marker shown | Within 12 px | Within 24 px |
|---|---:|---:|---:|---:|
| Development | 101 / 300 | 85.1% | 49 | 62 |
| Development easy | 67 | 98.5% | 37 | 47 |
| Validation | 244 / 758 | 98.8% | 127 | 171 |
| Validation easy | 211 | 98.6% | 105 | 145 |
| Validation random stills | 4 / 14 | 100% | 1 | 3 |
| Development easy outside verifier training | 47 | 97.9% | 29 | 35 |
| Validation easy outside verifier training | 87 | 98.9% | 47 | 63 |
