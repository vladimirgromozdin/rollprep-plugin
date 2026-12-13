#[derive(Debug, Clone, Copy)]
pub struct NormalizedCrop {
    pub left: f64,
    pub top: f64,
    pub right: f64,
    pub bottom: f64,
    pub angle_degrees: f64,
}

#[derive(Debug, Clone, Copy)]
pub struct Candidate {
    pub left: usize,
    pub top: usize,
    pub right: usize,
    pub bottom: usize,
    pub angle_degrees: f64,
    pub confidence: f64,
    pub edge_score: f64,
    pub aspect_score: f64,
    pub center_score: f64,
    pub area_score: f64,
    pub texture_score: f64,
    pub symmetry_score: f64,
    pub inside_outside_score: f64,
    pub edge_support_score: f64,
    pub edge_continuity_score: f64,
    pub stability_score: f64,
    pub boundary_valid: bool,
}

pub fn clamp(value: f64, low: f64, high: f64) -> f64 {
    value.max(low).min(high)
}

fn aspect_delta(scale: f64) -> f64 {
    // ln(1.25) = -ln(0.8) > 0.22. Beyond that range this ratio can only
    // score zero, so it cannot affect the winner and needs no logarithm.
    if (0.8..=1.25).contains(&scale) {
        scale.ln().abs()
    } else {
        f64::INFINITY
    }
}

pub fn aspect_score_for_ratios(width: usize, height: usize, expected: &[f64]) -> f64 {
    let ratio = width as f64 / height.max(1) as f64;
    let best_delta = expected
        .iter()
        .map(|expected| aspect_delta(ratio / expected))
        .fold(f64::INFINITY, f64::min);

    clamp(1.0 - best_delta / 0.22, 0.0, 1.0)
}

pub fn area_score_for_target(area_ratio: f64, expected_area: f64) -> f64 {
    if !(0.15..=0.995).contains(&area_ratio) {
        return 0.0;
    }
    // Magnification is a capture choice, not a film-format property.
    clamp(area_ratio / expected_area, 0.0, 1.0)
}

pub(crate) fn center_axis_squared(start: usize, end: usize, length: usize) -> f64 {
    let mid = length as f64 / 2.0;
    let offset = ((start + end) as f64 / 2.0 - mid).abs() / mid.max(1.0);
    offset * offset
}

pub(crate) fn center_from_axes(x_squared: f64, y_squared: f64) -> f64 {
    clamp(1.0 - (x_squared + y_squared).sqrt() / 0.85, 0.0, 1.0)
}

pub fn center_score(
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
    width: usize,
    height: usize,
) -> f64 {
    center_from_axes(
        center_axis_squared(left, right, width),
        center_axis_squared(top, bottom, height),
    )
}

pub fn symmetry_score(
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
    width: usize,
    height: usize,
) -> f64 {
    let left_margin = left as f64;
    let right_margin = (width - right) as f64;
    let top_margin = top as f64;
    let bottom_margin = (height - bottom) as f64;
    let dx = (left_margin - right_margin).abs() / (width as f64 * 0.28).max(1.0);
    let dy = (top_margin - bottom_margin).abs() / (height as f64 * 0.28).max(1.0);
    clamp(1.0 - (dx * dx + dy * dy).sqrt(), 0.0, 1.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn skipping_distant_aspects_preserves_the_log_score() {
        assert!(aspect_delta(0.79).is_infinite());
        assert!(aspect_delta(1.26).is_infinite());
        let ratios = [1.5, 2.0 / 3.0, 1.0, 4.0 / 3.0, 0.75];
        for height in [1, 23, 120, 400, 975, 1200] {
            for width in 1..=1200 {
                let ratio = width as f64 / height as f64;
                let delta = ratios.iter()
                    .map(|r| (ratio / r).ln().abs())
                    .fold(f64::INFINITY, f64::min);
                let expected = clamp(1.0 - delta / 0.22, 0.0, 1.0);
                assert_eq!(
                    aspect_score_for_ratios(width, height, &ratios).to_bits(),
                    expected.to_bits(),
                    "{width} x {height}",
                );
            }
        }
    }
}
