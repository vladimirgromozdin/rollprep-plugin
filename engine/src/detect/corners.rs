fn rounded_corner_inset(candidate: Candidate, image: &WorkingImage) -> (f64, f64, f64, f64) {
    let sample = rotated_sampler(image, candidate.angle_degrees);
    let limit = (((candidate.right - candidate.left).min(candidate.bottom - candidate.top) as f64
        * 0.03) as i32)
        .max(4);
    let mut insets = [2; 4];
    let mut supported = 0;
    for (corner, (x, y, dx, dy)) in [
        (candidate.left, candidate.top, 1, 1),
        (candidate.right, candidate.top, -1, 1),
        (candidate.right, candidate.bottom, -1, -1),
        (candidate.left, candidate.bottom, 1, -1),
    ]
    .into_iter()
    .enumerate()
    {
        let value = |d: i32| {
            (-1..=1)
                .map(|k| {
                    sample(
                        (x as i32 + dx * (d + k)).max(0) as usize,
                        (y as i32 + dy * (d - k)).max(0) as usize,
                    )
                })
                .sum::<f64>()
                / 3.0
        };
        let outside = (value(-4) + value(-3)) / 2.0;
        if ((value(0) + value(1)) / 2.0 - outside).abs() >= 0.03 {
            continue;
        }
        let trace: Vec<f64> = (-1..limit + 2).map(value).collect();
        let (strength, depth) = strongest_corner_step(&trace, limit);
        let spread = trace.iter().copied().fold(f64::NEG_INFINITY, f64::max)
            - trace.iter().copied().fold(f64::INFINITY, f64::min);
        if depth >= 3 && strength >= 0.05 && strength >= 0.5 * spread {
            insets[corner] = depth + 1;
            supported += 1;
        }
    }
    // Require repeated sharp corners, rather than scene detail or vignetting.
    if supported < 3 {
        return (2.0, 2.0, 2.0, 2.0);
    }
    let [tl, tr, br, bl] = insets;
    (
        tl.max(bl) as f64,
        tl.max(tr) as f64,
        tr.max(br) as f64,
        br.max(bl) as f64,
    )
}

/// Largest two-pixel luminance step along a corner trace, as (strength, depth).
/// NaN steps are ignored (never treated as support); ties keep the deeper step.
fn strongest_corner_step(trace: &[f64], limit: i32) -> (f64, i32) {
    (2..limit)
        .map(|d| ((trace[d as usize] - trace[d as usize + 2]).abs(), d))
        .filter(|(strength, _)| !strength.is_nan())
        .max_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)))
        .unwrap_or((0.0, 2))
}

#[cfg(test)]
mod corners_tests {
    use super::*;

    #[test]
    fn strongest_corner_step_picks_largest_step() {
        // trace index d compares trace[d] with trace[d + 2].
        let trace = [0.5, 0.5, 0.5, 0.5, 0.5, 0.3, 0.1, 0.1];
        let (strength, depth) = strongest_corner_step(&trace, 6);
        assert_eq!(depth, 4);
        assert!((strength - 0.4).abs() < 1e-12, "strength {strength}");
    }

    #[test]
    fn strongest_corner_step_ignores_nan_samples() {
        let trace = [0.5, 0.5, f64::NAN, 0.5, 0.5, 0.3, 0.1, 0.1];
        let (strength, depth) = strongest_corner_step(&trace, 6);
        assert_eq!(depth, 4);
        assert!((strength - 0.4).abs() < 1e-12, "strength {strength}");
    }

    #[test]
    fn strongest_corner_step_all_nan_reports_no_support() {
        let trace = [f64::NAN; 8];
        let (strength, _depth) = strongest_corner_step(&trace, 6);
        assert_eq!(strength, 0.0);
    }
}
