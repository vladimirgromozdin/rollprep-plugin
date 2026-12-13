#[derive(Debug, Clone, Copy)]
struct PixelBounds {
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
}


fn crop_inset_pixels(candidate: Candidate, settings: &DetectSettings) -> (f64, f64) {
    if settings.target == "inside_image" && settings.inset_mode.as_deref() == Some("auto") {
        return (2.0, 2.0);
    }
    if settings.target == "inside_image" && settings.inset_mode.as_deref() == Some("pixels") {
        let inset = settings.inset_pixels.unwrap_or(30.0).max(0.0);
        return (inset, inset);
    }
    let inset_percent = target_inset_percent(settings);
    (
        (candidate.right - candidate.left) as f64 * inset_percent / 100.0,
        (candidate.bottom - candidate.top) as f64 * inset_percent / 100.0,
    )
}

fn mask_preset(mask_safety: &str) -> (f64, f64, f64) {
    match mask_safety {
        "nlp_safe" => (8.0, 2.5, 1.25),
        "aggressive" => (12.0, 3.0, 1.5),
        _ => (0.0, 2.5, 1.25),
    }
}

fn mask_cleanup_diagnostics(
    mask_safety: &str,
    image: &WorkingImage,
    max_x: usize,
    max_y: usize,
    extra: EdgePixels,
) -> MaskCleanup {
    let mut edges = Vec::new();
    if extra.left > 0 {
        edges.push("left".to_string());
    }
    if extra.top > 0 {
        edges.push("top".to_string());
    }
    if extra.right > 0 {
        edges.push("right".to_string());
    }
    if extra.bottom > 0 {
        edges.push("bottom".to_string());
    }

    MaskCleanup {
        mask_safety: mask_safety.to_string(),
        edges,
        extra_pixels: extra,
        extra_normalized: EdgeNormalized {
            left: round6_local(extra.left as f64 / image.width.max(1) as f64),
            top: round6_local(extra.top as f64 / image.height.max(1) as f64),
            right: round6_local(extra.right as f64 / image.width.max(1) as f64),
            bottom: round6_local(extra.bottom as f64 / image.height.max(1) as f64),
        },
        max_extra_pixels: MaxExtraPixels { x: max_x, y: max_y },
    }
}

fn round6_local(value: f64) -> f64 {
    (value * 1_000_000.0).round() / 1_000_000.0
}

fn mean(values: &[f64]) -> f64 {
    if values.is_empty() {
        0.0
    } else {
        values.iter().sum::<f64>() / values.len() as f64
    }
}

fn value_spread(values: &[f64]) -> f64 {
    if values.is_empty() {
        0.0
    } else {
        percentile(values, 0.90) - percentile(values, 0.10)
    }
}

fn vertical_strip_values(
    image: &WorkingImage,
    left: isize,
    right: isize,
    top: isize,
    bottom: isize,
    step: usize,
) -> Vec<f64> {
    let height = (bottom - top).max(1);
    let trim = ((height as f64 * 0.08).round() as isize).max(0);
    band_values(image, left, top + trim, right, bottom - trim, step)
}

fn horizontal_strip_values(
    image: &WorkingImage,
    left: isize,
    right: isize,
    top: isize,
    bottom: isize,
    step: usize,
) -> Vec<f64> {
    let width = (right - left).max(1);
    let trim = ((width as f64 * 0.08).round() as isize).max(0);
    band_values(image, left + trim, top, right - trim, bottom, step)
}

fn edge_band_values(
    image: &WorkingImage,
    edge: &str,
    candidate: Candidate,
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
    band: usize,
    deep_offset: usize,
) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let step = ((right - left).max(1).min((bottom - top).max(1)) / 90).max(1);
    let left_i = left as isize;
    let top_i = top as isize;
    let right_i = right as isize;
    let bottom_i = bottom as isize;
    let band_i = band as isize;
    let deep_i = deep_offset as isize;
    let center_x = left.saturating_add(right).saturating_sub(band) / 2;
    let center_x = center_x.max(left).min(right.saturating_sub(band)) as isize;
    let center_y = top.saturating_add(bottom).saturating_sub(band) / 2;
    let center_y = center_y.max(top).min(bottom.saturating_sub(band)) as isize;

    match edge {
        "left" => {
            let mut content = vertical_strip_values(
                image,
                left_i + deep_i,
                left_i + deep_i + band_i,
                top_i,
                bottom_i,
                step,
            );
            content.extend(vertical_strip_values(
                image,
                center_x,
                center_x + band_i,
                top_i,
                bottom_i,
                step,
            ));
            (
                vertical_strip_values(image, left_i, left_i + band_i, top_i, bottom_i, step),
                vertical_strip_values(
                    image,
                    candidate.left as isize,
                    left_i,
                    top_i,
                    bottom_i,
                    step,
                ),
                content,
            )
        }
        "right" => {
            let content_right = right_i - deep_i;
            let mut content = vertical_strip_values(
                image,
                content_right - band_i,
                content_right,
                top_i,
                bottom_i,
                step,
            );
            content.extend(vertical_strip_values(
                image,
                center_x,
                center_x + band_i,
                top_i,
                bottom_i,
                step,
            ));
            (
                vertical_strip_values(image, right_i - band_i, right_i, top_i, bottom_i, step),
                vertical_strip_values(
                    image,
                    right_i,
                    candidate.right as isize,
                    top_i,
                    bottom_i,
                    step,
                ),
                content,
            )
        }
        "top" => {
            let mut content = horizontal_strip_values(
                image,
                left_i,
                right_i,
                top_i + deep_i,
                top_i + deep_i + band_i,
                step,
            );
            content.extend(horizontal_strip_values(
                image,
                left_i,
                right_i,
                center_y,
                center_y + band_i,
                step,
            ));
            (
                horizontal_strip_values(image, left_i, right_i, top_i, top_i + band_i, step),
                horizontal_strip_values(
                    image,
                    left_i,
                    right_i,
                    candidate.top as isize,
                    top_i,
                    step,
                ),
                content,
            )
        }
        _ => {
            let content_bottom = bottom_i - deep_i;
            let mut content = horizontal_strip_values(
                image,
                left_i,
                right_i,
                content_bottom - band_i,
                content_bottom,
                step,
            );
            content.extend(horizontal_strip_values(
                image,
                left_i,
                right_i,
                center_y,
                center_y + band_i,
                step,
            ));
            (
                horizontal_strip_values(image, left_i, right_i, bottom_i - band_i, bottom_i, step),
                horizontal_strip_values(
                    image,
                    left_i,
                    right_i,
                    bottom_i,
                    candidate.bottom as isize,
                    step,
                ),
                content,
            )
        }
    }
}

fn edge_looks_mask_like(edge: &[f64], mask: &[f64], content: &[f64]) -> bool {
    if edge.is_empty() || mask.is_empty() || content.is_empty() {
        return false;
    }
    let mask_content_delta = (mean(mask) - mean(content)).abs();
    let edge_mask_delta = (mean(edge) - mean(mask)).abs();
    let edge_content_delta = (mean(edge) - mean(content)).abs();
    if mask_content_delta >= 0.10
        && edge_mask_delta <= 0.06_f64.max(mask_content_delta * 0.60)
        && edge_content_delta >= 0.06_f64.max(mask_content_delta * 0.30)
    {
        return true;
    }

    let edge_spread = value_spread(edge);
    let mask_spread = value_spread(mask);
    let content_spread = value_spread(content);
    edge_spread <= 0.07_f64.max(content_spread * 0.35)
        && mask_spread >= 0.18_f64.max(content_spread * 1.25)
        && content_spread >= 0.12
        && edge_content_delta >= 0.05
}

fn crop_pixel_bounds(crop: NormalizedCrop, image: &WorkingImage) -> PixelBounds {
    PixelBounds {
        left: (crop.left * image.width as f64).round() as usize,
        top: (crop.top * image.height as f64).round() as usize,
        right: (crop.right * image.width as f64).round() as usize,
        bottom: (crop.bottom * image.height as f64).round() as usize,
    }
}

fn normalized_crop_from_pixels(
    bounds: PixelBounds,
    image: &WorkingImage,
    angle_degrees: f64,
) -> NormalizedCrop {
    NormalizedCrop {
        left: clamp(bounds.left as f64 / image.width as f64, 0.0, 1.0),
        top: clamp(bounds.top as f64 / image.height as f64, 0.0, 1.0),
        right: clamp(bounds.right as f64 / image.width as f64, 0.0, 1.0),
        bottom: clamp(bounds.bottom as f64 / image.height as f64, 0.0, 1.0),
        angle_degrees,
    }
}

fn bounds_ratio(bounds: PixelBounds) -> f64 {
    (bounds.right - bounds.left).max(1) as f64 / (bounds.bottom - bounds.top).max(1) as f64
}

fn aspect_ratio_error(ratio: f64, expected: f64) -> f64 {
    if ratio <= 0.0 || expected <= 0.0 {
        0.0
    } else {
        (ratio / expected).ln().abs()
    }
}

fn expected_aspect_ratio(candidate: Candidate, settings: &DetectSettings) -> Option<f64> {
    match settings.format.as_str() {
        "auto" => {
            let ratio = (candidate.right - candidate.left) as f64
                / (candidate.bottom - candidate.top).max(1) as f64;
            ((ratio - 1.0).abs() <= 0.04).then_some(1.0)
        }
        "35mm" | "half_frame" | "6x4.5" | "6x6" | "6x7" | "6x8" | "6x9" => {
            let preset = format_preset(&settings.format);
            let candidate_ratio = (candidate.right - candidate.left).max(1) as f64
                / (candidate.bottom - candidate.top).max(1) as f64;
            preset.ratios.iter().copied().min_by(|a, b| {
                let a_delta = (candidate_ratio / *a).ln().abs();
                let b_delta = (candidate_ratio / *b).ln().abs();
                a_delta
                    .partial_cmp(&b_delta)
                    .unwrap_or(std::cmp::Ordering::Equal)
            })
        }
        _ => None,
    }
}

fn aspect_repair_diagnostics(
    enabled: bool,
    settings: &DetectSettings,
    expected_ratio: Option<f64>,
    before_ratio: f64,
    after_ratio: f64,
    repaired_edges: Vec<String>,
    strategy: &str,
    reason: &str,
) -> AspectRepair {
    AspectRepair {
        enabled,
        format: settings.format.clone(),
        expected_ratio: expected_ratio.map(round6_local),
        before_ratio: round6_local(before_ratio),
        after_ratio: round6_local(after_ratio),
        repaired_edges,
        strategy: strategy.to_string(),
        reason: reason.to_string(),
    }
}

fn restored_edge_is_safe(
    edge: &str,
    candidate: Candidate,
    image: &WorkingImage,
    proposed: PixelBounds,
) -> bool {
    let candidate_width = (candidate.right - candidate.left).max(1);
    let candidate_height = (candidate.bottom - candidate.top).max(1);
    let basis = if edge == "left" || edge == "right" {
        candidate_width
    } else {
        candidate_height
    };
    let band = ((basis as f64 * 0.025).round() as usize).max(2);
    let step = ((basis as f64 * 0.0125).round() as usize).max(1);
    let deep = (band * 3).max(step * 6);
    let values = edge_band_values(
        image,
        edge,
        candidate,
        proposed.left,
        proposed.top,
        proposed.right,
        proposed.bottom,
        band,
        deep,
    );
    if !values.0.is_empty() && !values.1.is_empty() && !values.2.is_empty() {
        let edge_mean = mean(&values.0);
        let mask_mean = mean(&values.1);
        let content_mean = mean(&values.2);
        let edge_mask_delta = (edge_mean - mask_mean).abs();
        let edge_content_delta = (edge_mean - content_mean).abs();
        let mask_content_delta = (mask_mean - content_mean).abs();
        if mask_content_delta >= 0.08 && edge_content_delta + 0.025 < edge_mask_delta {
            return true;
        }
    }
    !edge_looks_mask_like(&values.0, &values.1, &values.2)
}

fn apply_aspect_restore(
    edge: &str,
    amount: usize,
    current: PixelBounds,
    base: PixelBounds,
) -> Option<PixelBounds> {
    let mut proposed = current;
    match edge {
        "top" => proposed.top = current.top.saturating_sub(amount).max(base.top),
        "bottom" => proposed.bottom = (current.bottom + amount).min(base.bottom),
        "left" => proposed.left = current.left.saturating_sub(amount).max(base.left),
        "right" => proposed.right = (current.right + amount).min(base.right),
        _ => return None,
    }
    if proposed.right <= proposed.left || proposed.bottom <= proposed.top {
        None
    } else {
        Some(proposed)
    }
}

fn shrink_edge_for_aspect(
    current: PixelBounds,
    expected_ratio: f64,
    too_wide: bool,
    mask_extra: EdgePixels,
    cap: usize,
) -> (Option<PixelBounds>, Vec<String>) {
    let mut proposed = current;
    let width = current.right - current.left;
    let height = current.bottom - current.top;
    let edge;
    let amount;
    if too_wide {
        let desired_width = (height as f64 * expected_ratio).round() as usize;
        amount = width.saturating_sub(desired_width);
        if amount == 0 || amount > cap {
            return (None, Vec::new());
        }
        edge = if mask_extra.right <= mask_extra.left {
            "right"
        } else {
            "left"
        };
        if edge == "right" {
            proposed.right = proposed.right.saturating_sub(amount);
        } else {
            proposed.left += amount;
        }
    } else {
        let desired_height = (width as f64 / expected_ratio).round() as usize;
        amount = height.saturating_sub(desired_height);
        if amount == 0 || amount > cap {
            return (None, Vec::new());
        }
        edge = if mask_extra.bottom <= mask_extra.top {
            "bottom"
        } else {
            "top"
        };
        if edge == "bottom" {
            proposed.bottom = proposed.bottom.saturating_sub(amount);
        } else {
            proposed.top += amount;
        }
    }
    if proposed.right <= proposed.left || proposed.bottom <= proposed.top {
        (None, Vec::new())
    } else {
        (Some(proposed), vec![edge.to_string()])
    }
}

// If the holder obscures part of a square, enforcing 1:1 costs a little
// width. Keep the crop centred unless just one margin contains fine detail.
// The shift is at most 1% and both edges stay inside the verified bounds.
fn square_left_trim(bounds: PixelBounds, image: &WorkingImage, angle: f64, trim: usize) -> usize {
    let mid = trim / 2;
    let span = bounds.bottom - bounds.top;
    if trim < 2 || span < 160 {
        return mid;
    }
    let sample = rotated_sampler(image, angle);
    let detail = |x: usize| {
        let mut sum = 0.0;
        for i in 1..=128 {
            let y = bounds.top + span * i / 130;
            sum += (sample(x, y) - sample(x, y + 1)).abs();
        }
        sum
    };
    let left = detail(bounds.left)
        .max(detail(bounds.left + 2))
        .max(detail(bounds.left + 4));
    let right = detail(bounds.right - 1)
        .max(detail(bounds.right - 3))
        .max(detail(bounds.right - 5));
    let limit = span / 100;
    // On larger adjustments leave room for subpixel curvature at either
    // end, even on the more detailed side.
    let reserve = trim / 8;
    if left > 2.0 && left > 3.0 * right {
        mid.saturating_sub(limit).max(reserve)
    } else if right > 2.0 && right > 3.0 * left {
        (mid + limit).min(trim - reserve)
    } else {
        mid
    }
}

fn repair_crop_aspect(
    candidate: Candidate,
    image: &WorkingImage,
    crop: NormalizedCrop,
    base: PixelBounds,
    mask_cleanup: MaskCleanup,
    settings: &DetectSettings,
    protected_gap: Option<DetailGap>,
) -> (NormalizedCrop, AspectRepair) {
    let current = crop_pixel_bounds(crop, image);
    let before_ratio = bounds_ratio(current);
    if settings.target != "inside_image" {
        return (
            crop,
            aspect_repair_diagnostics(
                false,
                settings,
                None,
                before_ratio,
                before_ratio,
                Vec::new(),
                "none",
                "target_not_inside_image",
            ),
        );
    }
    let expected_ratio = expected_aspect_ratio(candidate, settings);
    if !settings.aspect_lock {
        return (
            crop,
            aspect_repair_diagnostics(
                false,
                settings,
                expected_ratio,
                before_ratio,
                before_ratio,
                Vec::new(),
                "none",
                "aspect_lock_disabled",
            ),
        );
    }
    let Some(expected_ratio_value) = expected_ratio else {
        return (
            crop,
            aspect_repair_diagnostics(
                false,
                settings,
                None,
                before_ratio,
                before_ratio,
                Vec::new(),
                "none",
                "unknown_format",
            ),
        );
    };
    // Fit a locked square entirely inside the safe crop. Restoring even
    // a small strip of clear film can affect negative conversion.
    let inscribe = (before_ratio - 1.0).abs() <= 0.06
        || (before_ratio <= 1.13
            && before_ratio > 1.0
            && square_perforations(image, candidate)
                .iter()
                .all(Option::is_some));
    if expected_ratio_value == 1.0 && before_ratio != 1.0 && inscribe {
        let mut square = current;
        let w = current.right - current.left;
        let h = current.bottom - current.top;
        let trim = w.abs_diff(h);
        let edges = if w > h {
            let left_trim = if let Some(gap) = protected_gap.filter(|_| trim <= h / 40) {
                if gap.right {
                    trim
                } else {
                    0
                }
            } else if settings.inset_mode.as_deref() == Some("auto") {
                square_left_trim(current, image, crop.angle_degrees, trim)
            } else {
                trim / 2
            };
            square.left += left_trim;
            square.right -= trim - left_trim;
            let mut edges = Vec::new();
            if left_trim > 0 {
                edges.push("left".to_string());
            }
            if left_trim < trim {
                edges.push("right".to_string());
            }
            edges
        } else {
            square.top += trim / 2;
            square.bottom -= trim.div_ceil(2);
            if trim == 1 {
                vec!["bottom".to_string()]
            } else {
                vec!["top".to_string(), "bottom".to_string()]
            }
        };
        return (
            normalized_crop_from_pixels(square, image, crop.angle_degrees),
            aspect_repair_diagnostics(
                true,
                settings,
                expected_ratio,
                before_ratio,
                1.0,
                edges,
                "inscribed_square",
                "square_format",
            ),
        );
    }
    if aspect_ratio_error(before_ratio, expected_ratio_value) <= ASPECT_REPAIR_TOLERANCE {
        return (
            crop,
            aspect_repair_diagnostics(
                true,
                settings,
                expected_ratio,
                before_ratio,
                before_ratio,
                Vec::new(),
                "none",
                "ratio_within_tolerance",
            ),
        );
    }

    let candidate_width = (candidate.right - candidate.left).max(1);
    let candidate_height = (candidate.bottom - candidate.top).max(1);
    let max_percent = aspect_repair_max_percent(settings);
    let cap_x = ((candidate_width as f64 * max_percent / 100.0).round() as usize).max(1);
    let cap_y = ((candidate_height as f64 * max_percent / 100.0).round() as usize).max(1);
    let width = current.right - current.left;
    let height = current.bottom - current.top;
    let too_wide = before_ratio > expected_ratio_value;
    let restore_needed = if too_wide {
        ((width as f64 / expected_ratio_value) - height as f64)
            .round()
            .max(0.0) as usize
    } else {
        ((height as f64 * expected_ratio_value) - width as f64)
            .round()
            .max(0.0) as usize
    };
    let cap = if too_wide { cap_y } else { cap_x };
    let mut restore_edges = if too_wide {
        vec![
            ("top", mask_cleanup.extra_pixels.top),
            ("bottom", mask_cleanup.extra_pixels.bottom),
        ]
    } else {
        vec![
            ("left", mask_cleanup.extra_pixels.left),
            ("right", mask_cleanup.extra_pixels.right),
        ]
    };
    restore_edges.sort_by(|a, b| b.1.cmp(&a.1));

    for (edge, extra) in restore_edges {
        if extra == 0 {
            continue;
        }
        let available = match edge {
            "top" => current.top.saturating_sub(base.top),
            "bottom" => base.bottom.saturating_sub(current.bottom),
            "left" => current.left.saturating_sub(base.left),
            "right" => base.right.saturating_sub(current.right),
            _ => 0,
        };
        let amount = restore_needed.min(available).min(cap);
        if amount == 0 {
            continue;
        }
        let Some(proposed) = apply_aspect_restore(edge, amount, current, base) else {
            continue;
        };
        if !restored_edge_is_safe(edge, candidate, image, proposed) {
            continue;
        }
        let after_ratio = bounds_ratio(proposed);
        if aspect_ratio_error(after_ratio, expected_ratio_value) <= ASPECT_REPAIR_TOLERANCE {
            return (
                normalized_crop_from_pixels(proposed, image, crop.angle_degrees),
                aspect_repair_diagnostics(
                    true,
                    settings,
                    expected_ratio,
                    before_ratio,
                    after_ratio,
                    vec![edge.to_string()],
                    "restore_cleaned_edge",
                    "restored_cleaned_edge",
                ),
            );
        }
    }

    let shrink_cap = if too_wide { cap_x } else { cap_y };
    let (proposed, repaired_edges) = shrink_edge_for_aspect(
        current,
        expected_ratio_value,
        too_wide,
        mask_cleanup.extra_pixels,
        shrink_cap,
    );
    let Some(proposed) = proposed else {
        return (
            crop,
            aspect_repair_diagnostics(
                true,
                settings,
                expected_ratio,
                before_ratio,
                before_ratio,
                Vec::new(),
                "none",
                "repair_exceeds_cap",
            ),
        );
    };
    let after_ratio = bounds_ratio(proposed);
    (
        normalized_crop_from_pixels(proposed, image, crop.angle_degrees),
        aspect_repair_diagnostics(
            true,
            settings,
            expected_ratio,
            before_ratio,
            after_ratio,
            repaired_edges,
            "shrink_opposite_edge",
            "restored_edge_unsafe",
        ),
    )
}

// A row of partially hidden sprockets can create an early drop on some
// rays. A tall gate under a deep mask can also put the real exposure
// beyond the normal trim limit. Use the frame width to narrow the search,
// then require a signed step across the picture before trimming further.
fn deep_holder_step(
    c: Candidate,
    image: &WorkingImage,
    bottom: bool,
    sample: &impl Fn(usize, usize) -> f64,
) -> usize {
    let (w, h) = (c.right - c.left, c.bottom - c.top);
    let excess = h.saturating_sub(w * 2 / 3);
    if !(0.62..=0.86).contains(&(h as f64 / image.height as f64))
        || w * 100 < h * 143
        || excess < h / 100
    {
        return 0;
    }
    let radius = 3.max(h / 80);
    let step = 1.max((h + 240) / 480);
    let y = |d: usize| if bottom { c.bottom - 1 - d } else { c.top + d };
    let (mut strongest, mut inset) = (0.10 * 64., 0);
    for d in excess.saturating_sub(radius).max(step)..=excess + radius {
        let score = (0..64)
            .map(|i| {
                let x = c.left + w * (i + 2) / 67;
                clamp(
                    (sample(x, y(d - step)) - sample(x, y(d + step))) / 0.026,
                    -1.,
                    1.,
                )
            })
            .sum::<f64>();
        if score > strongest {
            strongest = score;
            inset = d + h.div_ceil(110);
        }
    }
    inset
}

// Scale the two-pixel Library margin up to three working pixels. Larger
// insets require evidence of a holder, clear film, or a curved corner.
fn clean_edge_reserve(short: usize) -> usize {
    short.div_ceil(270).clamp(2, 3)
}

// Without a square lock the crop reaches both film gaps. A bowed or
// slightly skewed edge can run past the centre estimate at one end.
// Measure only the next few pixels, in the straightened coordinates.
fn unlocked_gap_insets(candidate: Candidate, image: &WorkingImage) -> [usize; 2] {
    let sample = rotated_sampler(image, candidate.angle_degrees);
    let h = candidate.bottom - candidate.top;
    let reserve = clean_edge_reserve(h.min(candidate.right - candidate.left));
    [false, true].map(|right| {
        let mut votes = [0; 3];
        for i in 1..=64 {
            let y = candidate.top + h * i / 65;
            let lane: [f64; 8] = std::array::from_fn(|k| {
                let offset = k as isize - 3;
                let x = if right {
                    (candidate.right - 1).saturating_add_signed(-offset)
                } else {
                    candidate.left.saturating_add_signed(offset)
                };
                sample(x, y)
            });
            let peak = lane[..5].iter().copied().fold(0., f64::max);
            if peak < 0.45 {
                continue;
            }
            // Require a sustained drop from clear film. Saturate strong
            // steps so a darker line inside the scene cannot win a tie.
            let (mut best, mut depth) = (0.025, 0);
            for (k, s) in lane.windows(3).enumerate() {
                if s[0] < peak - 0.05 {
                    continue;
                }
                let change = (s[0] - s[2]).min(1.6 * (s[0] - s[1])).min(0.12);
                if change > best {
                    best = change;
                    depth = k.saturating_sub(2);
                }
            }
            for vote in &mut votes[..depth] {
                *vote += 1;
            }
        }
        // Isolated dust and scratches do not establish a later boundary.
        votes
            .iter()
            .rposition(|&n| n >= 6)
            .map_or(0, |i| reserve + i + 1)
    })
}

// A close scan can show three successive regions: black holder, a sliver
// of transparent film, then the image. The strongest step is often the
// wrong one. Look for repeated bright-to-dark steps *inside* that edge.
fn tight_insets(candidate: Candidate, image: &WorkingImage) -> [usize; 4] {
    let (left, top, right, bottom) = rounded_corner_inset(candidate, image);
    let mut insets = [left, top, right, bottom].map(|d| d as usize);
    let sample = rotated_sampler(image, candidate.angle_degrees);
    let (l, t, r, b) = (
        candidate.left,
        candidate.top,
        candidate.right,
        candidate.bottom,
    );
    let short = r.saturating_sub(l).min(b.saturating_sub(t));
    if short < 160 {
        return insets;
    }
    let limit = short * 3 / 100;
    let reserve = clean_edge_reserve(short);
    let square = (r - l).abs_diff(b - t) * 100 <= short * 6;
    for (edge, (pos, sign, start, end)) in [
        (l, 1, t, b),
        (t, 1, l, r),
        (r - 1, -1, t, b),
        (b - 1, -1, l, r),
    ]
    .into_iter()
    .enumerate()
    {
        let mut drops = [0; 64];
        let mut count = 0;
        let mut sharp = 0;
        let mut dark = 0;
        let mut peaks = [0.; 64];
        let mut bright = 0;
        let mut white = 0;
        let mut rises = [0; 64];
        let mut ramp_support = [0; 7];
        let mut crossed = [0; 4];
        let thin_rail = square
            && ((edge == 1 && t <= image.height / 80)
                || (edge == 3 && image.height.saturating_sub(b) <= image.height / 80));
        let mut rim = [0; 4];
        let mut rising = 0;
        let (mut clear, mut before, mut on_edge) = (0, 0., 0.);
        for i in 0..64 {
            let q = start + (end - start) * (i + 2) / 67;
            let at = |d: i32| {
                let p = (pos as i32 + sign * d).max(0) as usize;
                if edge % 2 == 0 {
                    sample(p, q)
                } else {
                    sample(q, p)
                }
            };
            let outside = at(-((limit / 2) as i32));
            // A narrow holder can disappear at one end after straightening.
            // Check whether clear film runs from outside the fitted edge
            // all the way to the first retained row in that part of the scan.
            if thin_rail {
                let d = reserve as i32;
                let base = at(d - 1);
                if base >= 0.55
                    && base - at(d + 1).max(at(d + 2)) >= 0.075
                    && (-1..d - 1).all(|p| (at(p) - base).abs() <= 0.05)
                {
                    rim[i / 16] += 1;
                }
            }
            if !square && edge % 2 == 1 && outside < 0.36 {
                let base = at(-3).max(at(-2));
                if base >= 0.60 && base - at(0).max(at(1)) > 0.025 {
                    crossed[i / 16] += 1;
                }
            }
            if square && edge % 2 == 0 && outside >= 0.42 && (outside - at(-3)).abs() < 0.03 {
                clear += 1;
                before += clamp((at(-2) - at(-1)) / 0.06, -1., 1.);
                on_edge += clamp((at(-1) - at(0)) / 0.06, -1., 1.);
            }
            if outside >= 0.36 {
                continue;
            }
            dark += 1;
            let mut peak = at(0);
            let mut peak_at = 0;
            for d in 1..=(limit / 2).min(6) {
                let value = at(d as i32);
                if value > peak {
                    peak = value;
                    peak_at = d;
                }
            }
            // A diffuse shadow can extend several pixels beyond the
            // strongest step, including on an otherwise dark exposure.
            if peak - outside >= (if square { 0.08 } else { 0.16 }) && outside < 0.20 {
                if square {
                    for (d, votes) in ramp_support
                        .iter_mut()
                        .enumerate()
                        .take(peak_at + 1)
                        .skip(1)
                    {
                        *votes += usize::from(at(d as i32) - at(d as i32 - 1) > 0.06 * peak);
                    }
                }
                let fraction = if square { 0.91 } else { 0.80 };
                rises[rising] = (0..=peak_at)
                    .find(|&d| at(d as i32) >= outside + fraction * (peak - outside))
                    .unwrap_or(peak_at);
                rising += 1;
            }
            peaks[dark - 1] = peak;
            if peak < 0.56 {
                continue;
            }
            bright += 1;
            white += usize::from(peak >= 0.91);
            for d in (peak_at + 1).max(2)..=limit {
                if at(d as i32) < peak - 0.045 && at(d as i32 + 1) < peak - 0.045 {
                    drops[count] = d;
                    count += 1;
                    if square {
                        let [a, b, c, e] = [-2, -1, 0, 1].map(|i| at(d as i32 + i));
                        sharp +=
                            usize::from(a - e >= 0.08 || (a - b).max(b - c).max(c - e) >= 0.04);
                    }
                    break;
                }
            }
        }
        if rising >= 32 {
            rises[..rising].sort_unstable();
            let index = if square {
                9 * rising / 10
            } else {
                3 * rising / 4
            };
            let mut margin = rises[index] + 2;
            // Sparse highlights in a dark picture can peak well after
            // the holder ends. A shadow continues across many rays.
            if square && dark >= 48 && bright < 48 {
                let last = ramp_support.iter().rposition(|&n| n >= 16).unwrap_or(0);
                margin = margin.min(last + 3);
            }
            insets[edge] = insets[edge].max(margin);
        }
        if square {
            if rim.iter().any(|&n| n >= 5) {
                insets[edge] = insets[edge].max(reserve + 2);
            }
            // After straightening, a clear-film step may already lie a
            // full pixel outside the fitted crop. Preserve fine detail
            // there, without overriding evidence of a rounded corner.
            if clear >= 56 && before >= 28. && before > on_edge + 4. && insets[edge] == 2 {
                // A diffuse step can overlap the edge even when its
                // strongest part is outside. Leave one pixel in that case.
                insets[edge] = usize::from(on_edge >= 0.25 * clear as f64);
            }
            // A bright scene can touch the rail. Require a second transition
            // at a consistent depth before trimming a band of clear film.
            if dark >= 32 && count >= 12 {
                let hits = &mut drops[..count];
                hits.sort_unstable();
                // A short strip of clear film may only be exposed at
                // one end. Keep a buffer past a repeated near-edge step.
                if bright < 48 && hits[11] == 2 {
                    insets[edge] = insets[edge].max(5);
                }
                let spread = 2.max(short / 160);
                let depth = hits[count / 2];
                // Clear film has a similar density across the gate. A
                // distant horizontal line behind a textured region is
                // usually part of the picture, even when perfectly level.
                // Adjacent peaks distinguish fine, bright detail (e.g.
                // foliage) from a gradual lighting falloff on clear film.
                let textured = peaks[..dark]
                    .windows(2)
                    .filter(|pair| (pair[0] - pair[1]).abs() > 0.05)
                    .count()
                    >= 16;
                peaks[..dark].sort_unstable_by(f64::total_cmp);
                let variation = peaks[9 * dark / 10] - peaks[dark / 10];
                if depth > spread + 2 && (textured || (bright < 48 && variation > 0.14)) {
                    continue;
                }
                let aligned = hits
                    .iter()
                    .filter(|&&d| d.abs_diff(depth) <= spread)
                    .count();
                let range = hits[3 * count / 4] - hits[count / 4];
                // A gentle gradient across a small part of a bright
                // scene can cross the drop threshold at similar depths.
                // Require a step there, or a continuous film boundary.
                if bright >= 48
                    && white < 48
                    && depth > 3
                    && range > 0
                    && count < 32
                    && 3 * sharp < count
                {
                    continue;
                }
                let curved = count >= 48 && aligned * 5 >= count * 3 && range <= spread + 1;
                if (aligned >= 18 && range <= spread) || curved || (aligned == count && range == 0)
                {
                    let inner = hits[count * 7 / 8].min(depth + spread);
                    let margin = if count >= 32 { 3 } else { 2 };
                    insets[edge] = insets[edge].max((inner + margin).min(limit + 1));
                } else if depth <= spread + 2
                    && bright >= 48
                    && (aligned >= 32 || (aligned >= 28 && bright >= 56 && variation < 0.09))
                {
                    // Part of the scene blends into the base and produces
                    // a later step. Keep the majority transition near the
                    // holder without following that second scene line.
                    insets[edge] = insets[edge].max((depth + 3).min(limit + 1));
                } else if white >= 48 && count >= 12 {
                    // Nearly clipped highlights can obscure part of the step.
                    insets[edge] = insets[edge].max(hits[count * 3 / 4] + 2);
                }
            }
            continue;
        }
        if dark >= 36 && (count >= 12 || bright >= 48) {
            // A narrow strip of clear film can sit entirely between the
            // dark holder and the crop. Don't chase a second scene line
            // if the exposure already starts outside all four quarters.
            if count < 32 && crossed.iter().all(|&n| n >= 10) && crossed.iter().sum::<usize>() >= 52
            {
                insets[edge] = insets[edge].max(3);
                continue;
            }
            drops[..count].sort_unstable();
            // Favor the inner edge of a curved strip but don't chase an
            // isolated scene feature. A near-35mm gate that is too tall
            // and has a washed-out long edge can include a row of holes.
            let span = end - start;
            let measured = if count >= 12 { drops[count * 3 / 4] } else { 0 };
            let mut depth = measured.max(short / 160);
            if bright >= 48
                && count * 2 < bright
                && span * 100 >= short * 144
                && span * 100 < short * 149
            {
                depth = depth.max(short - span * 2 / 3);
            } else if count < 32 {
                depth = depth.min(short / 75);
            }
            insets[edge] = insets[edge].max((depth + 2).min(limit + 1));
            if edge % 2 == 1 {
                insets[edge] =
                    insets[edge].max(deep_holder_step(candidate, image, edge == 3, &sample));
            }
        }
    }
    // Do not add a second margin to a measured holder or curved corner.
    insets.map(|n| if n <= 2 { n + reserve - 2 } else { n })
}

fn crop_from_candidate_with_diagnostics(
    candidate: Candidate,
    image: &WorkingImage,
    settings: &DetectSettings,
) -> (NormalizedCrop, MaskCleanup, AspectRepair) {
    let (inset_x, inset_y) = crop_inset_pixels(candidate, settings);
    let mut protected_gap = None;
    let (left_inset, top_inset, right_inset, bottom_inset) =
        if settings.target == "inside_image" && settings.inset_mode.as_deref() == Some("auto") {
            let [mut left, top, mut right, bottom] = tight_insets(candidate, image);
            let w = candidate.right - candidate.left;
            let h = candidate.bottom - candidate.top;
            if !settings.aspect_lock
                && matches!(settings.format.as_str(), "auto" | "6x6")
                && w.min(h) >= 160
                && w.abs_diff(h) * 25 <= h
            {
                let [a, b] = unlocked_gap_insets(candidate, image);
                left = left.max(a);
                right = right.max(b);
            }
            // Only replace the default reserve on a measured, aligned
            // film step. Never override a curved corner or holder margin.
            if w.abs_diff(h) * 25 <= h && candidate.top > 2 && candidate.bottom + 2 < image.height {
                let reserve = clean_edge_reserve(w.min(h));
                let slope = candidate.angle_degrees.to_radians().tan();
                if let Some(gap) = square_detail(image, candidate.left, candidate.right)
                    .filter(|gap| (gap.slope - slope).abs() <= 0.0001)
                {
                    let inset = if gap.right { &mut right } else { &mut left };
                    if *inset <= reserve {
                        *inset = gap.inset;
                        protected_gap = Some(gap);
                    }
                }
            }
            (left as f64, top as f64, right as f64, bottom as f64)
        } else { (inset_x, inset_y, inset_x, inset_y) };
    let mut left = ((candidate.left as f64 + left_inset).round() as usize).min(image.width);
    let mut top = ((candidate.top as f64 + top_inset).round() as usize).min(image.height);
    let mut right = ((candidate.right as f64 - right_inset).round() as usize).min(image.width);
    let mut bottom = ((candidate.bottom as f64 - bottom_inset).round() as usize).min(image.height);
    if settings.target == "inside_image" {
        if let [Some(a), Some(b)] = square_perforations(image, candidate) {
            top = top.max(a);
            bottom = bottom.min(image.height - b);
        }
    }
    let base = PixelBounds {
        left,
        top,
        right,
        bottom,
    };
    let (max_extra_percent, band_percent, step_percent) = mask_preset(&settings.mask_safety);
    let candidate_width = (candidate.right - candidate.left).max(1);
    let candidate_height = (candidate.bottom - candidate.top).max(1);
    let max_x = (candidate_width as f64 * max_extra_percent / 100.0).round() as usize;
    let max_y = (candidate_height as f64 * max_extra_percent / 100.0).round() as usize;
    let mut extra = EdgePixels {
        left: 0,
        top: 0,
        right: 0,
        bottom: 0,
    };

    let cleans_mask =
        settings.target == "inside_image" && settings.inset_mode.as_deref() != Some("auto") && max_x > 0 && max_y > 0;
    // The candidate's edges are measured on the image turned level. The mask
    // cleanup and the aspect repair read pixels along those edges, so they
    // need the turned image too. Reading the unturned one runs across a
    // tilted edge into the border and over-crops the frame.
    let turned;
    let image = if cleans_mask && candidate.angle_degrees != 0.0 {
        turned = rotate_working_image(image, candidate.angle_degrees, border_luma_median(image));
        &turned
    } else {
        image
    };

    if cleans_mask {
        let band_x = ((candidate_width as f64 * band_percent / 100.0).round() as usize).max(2);
        let band_y = ((candidate_height as f64 * band_percent / 100.0).round() as usize).max(2);
        let step_x = ((candidate_width as f64 * step_percent / 100.0).round() as usize).max(1);
        let step_y = ((candidate_height as f64 * step_percent / 100.0).round() as usize).max(1);
        let deep_x = (band_x * 3).max(step_x * 6);
        let deep_y = (band_y * 3).max(step_y * 6);

        while extra.left < max_x && left + band_x + deep_x < right {
            let values = edge_band_values(
                image, "left", candidate, left, top, right, bottom, band_x, deep_x,
            );
            if !edge_looks_mask_like(&values.0, &values.1, &values.2) {
                break;
            }
            let delta = step_x.min(max_x - extra.left);
            left += delta;
            extra.left += delta;
        }
        while extra.right < max_x && left + band_x + deep_x < right {
            let values = edge_band_values(
                image, "right", candidate, left, top, right, bottom, band_x, deep_x,
            );
            if !edge_looks_mask_like(&values.0, &values.1, &values.2) {
                break;
            }
            let delta = step_x.min(max_x - extra.right);
            right = right.saturating_sub(delta);
            extra.right += delta;
        }
        while extra.top < max_y && top + band_y + deep_y < bottom {
            let values = edge_band_values(
                image, "top", candidate, left, top, right, bottom, band_y, deep_y,
            );
            if !edge_looks_mask_like(&values.0, &values.1, &values.2) {
                break;
            }
            let delta = step_y.min(max_y - extra.top);
            top += delta;
            extra.top += delta;
        }
        while extra.bottom < max_y && top + band_y + deep_y < bottom {
            let values = edge_band_values(
                image, "bottom", candidate, left, top, right, bottom, band_y, deep_y,
            );
            if !edge_looks_mask_like(&values.0, &values.1, &values.2) {
                break;
            }
            let delta = step_y.min(max_y - extra.bottom);
            bottom = bottom.saturating_sub(delta);
            extra.bottom += delta;
        }
    }

    let crop = NormalizedCrop {
        left: clamp(left as f64 / image.width as f64, 0.0, 1.0),
        top: clamp(top as f64 / image.height as f64, 0.0, 1.0),
        right: clamp(right as f64 / image.width as f64, 0.0, 1.0),
        bottom: clamp(bottom as f64 / image.height as f64, 0.0, 1.0),
        angle_degrees: candidate.angle_degrees,
    };
    let mask_cleanup = mask_cleanup_diagnostics(&settings.mask_safety, image, max_x, max_y, extra);
    let (crop, aspect_repair) = repair_crop_aspect(
        candidate,
        image,
        crop,
        base,
        mask_cleanup.clone(),
        settings,
        protected_gap,
    );
    (crop, mask_cleanup, aspect_repair)
}

#[cfg(test)]
mod tilted_mask_cleanup_tests {
    use super::*;

    const WIDTH: usize = 640;
    const HEIGHT: usize = 440;
    /// Left, top, right, bottom of the level frame.
    const FRAME: (usize, usize, usize, usize) = (80, 60, 560, 380);
    /// Pixels of holder shadow inside the left edge.
    const SHADOW: f64 = 14.0;

    fn scene(x: f64, y: f64) -> f64 {
        let (left, top, right, bottom) = (FRAME.0 as f64, FRAME.1 as f64, FRAME.2 as f64, FRAME.3 as f64);
        if !(left <= x && x < right && top <= y && y < bottom) {
            return 0.90;
        }
        if x < left + SHADOW {
            return 0.75;
        }
        0.35 + 0.10 * (x * 0.21).sin() * (y * 0.17).cos()
    }

    /// The scene with the frame tilted so that turning the image by
    /// `angle_degrees`, in the engine's convention, makes the frame level.
    fn tilted_image(angle_degrees: f64) -> WorkingImage {
        let (centre_x, centre_y) = ((WIDTH - 1) as f64 / 2.0, (HEIGHT - 1) as f64 / 2.0);
        let (sin_a, cos_a) = angle_degrees.to_radians().sin_cos();
        let mut luma = Vec::with_capacity(WIDTH * HEIGHT);
        for y in 0..HEIGHT {
            for x in 0..WIDTH {
                let (dx, dy) = (x as f64 - centre_x, y as f64 - centre_y);
                luma.push(scene(centre_x + cos_a * dx - sin_a * dy, centre_y + sin_a * dx + cos_a * dy));
            }
        }
        WorkingImage { width: WIDTH, height: HEIGHT, luma }
    }

    fn example(angle_degrees: f64) -> (Candidate, DetectSettings) {
        let candidate = Candidate {
            left: FRAME.0,
            top: FRAME.1,
            right: FRAME.2,
            bottom: FRAME.3,
            angle_degrees,
            confidence: 0.9,
            edge_score: 0.9,
            aspect_score: 0.9,
            center_score: 0.9,
            area_score: 0.9,
            texture_score: 0.9,
            symmetry_score: 0.9,
            inside_outside_score: 0.9,
            edge_support_score: 0.9,
            edge_continuity_score: 0.9,
            stability_score: 0.9,
            boundary_valid: true,
        };
        let settings = DetectSettings {
            format: "35mm".to_string(),
            target: "inside_image".to_string(),
            inset_percent: Some(1.0),
            inset_mode: Some("percent".to_string()),
            inset_pixels: None,
            mask_safety: "nlp_safe".to_string(),
            aspect_lock: false,
            min_confidence: 0.65,
            max_rotation_degrees: 10.0,
            debug_path: None,
            save_candidates: false,
            stabilize_roll: false,
            progress_path: None,
            parallel_within_photo: false,
        };
        (candidate, settings)
    }

    fn cleanup(angle_degrees: f64) -> (NormalizedCrop, EdgePixels) {
        let (candidate, settings) = example(angle_degrees);
        let (crop, mask_cleanup, _) =
            crop_from_candidate_with_diagnostics(candidate, &tilted_image(angle_degrees), &settings);
        (crop, mask_cleanup.extra_pixels)
    }

    #[test]
    fn a_clear_step_before_the_crop_is_not_a_second_holder() {
        let (mut c, _) = example(0.);
        let (width, height) = (756, 504);
        c.left = 28;
        c.right = 742;
        c.top = 10;
        c.bottom = 487;
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.73; width * height],
        };
        for y in c.top..c.bottom {
            for x in c.left..c.right {
                im.luma[y * width + x] = if x < 220 && y < c.bottom - 8 {
                    0.41
                } else {
                    0.60
                };
            }
        }
        im.luma[(c.bottom + 5) * width..].fill(0.13);
        assert!(tight_insets(c, &im)[3] <= 3);
        // Moving the clear region inside the proposed crop must still trim it.
        im.luma[(c.bottom - 5) * width..c.bottom * width].fill(0.73);
        assert!(tight_insets(c, &im)[3] >= 6);
    }

    #[test]
    fn tight_crop_keeps_the_same_physical_clearance_on_large_previews() {
        let (mut c, _) = example(0.);
        let (width, height) = (1200, 800);
        c.left = 240;
        c.right = 960;
        c.top = 40;
        c.bottom = 760;
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.72; width * height],
        };
        for y in 40..760 {
            im.luma[y * width + 239..y * width + 960].fill(0.35);
        }
        // The left side is already one pixel inside the gap.
        let insets = tight_insets(c, &im);
        assert!((1..=2).contains(&insets[0]));
        assert_eq!(insets[1..], [3, 3, 3]);
        for y in (40..64).chain(736..760) {
            for x in 240..960 {
                if x % 60 < 22 {
                    im.luma[y * width + x] = 1.;
                }
            }
        }
        assert_eq!(square_perforations(&im, c), [Some(69), Some(69)]);
    }

    #[test]
    fn clean_square_keeps_a_three_pixel_limit_on_ordinary_insets() {
        let (mut c, _) = example(0.);
        let size = 1012;
        c.left = 6;
        c.top = 6;
        c.right = size - 6;
        c.bottom = size - 6;
        let mut im = WorkingImage {
            width: size,
            height: size,
            luma: vec![0.88; size * size],
        };
        for row in im.luma.chunks_exact_mut(size).take(c.bottom).skip(c.top) {
            row[c.left..c.right].fill(0.35);
        }
        assert_eq!(tight_insets(c, &im), [3; 4]);
    }

    #[test]
    fn tight_crop_excludes_bright_film_between_holder_and_scene() {
        let (mut candidate, mut settings) = example(0.0);
        settings.inset_mode = Some("auto".into());
        candidate.top = 10;
        candidate.bottom = 430;
        for band in [0, 5, 10] {
            let mut image = WorkingImage {
                width: WIDTH,
                height: HEIGHT,
                luma: vec![0.31; WIDTH * HEIGHT],
            };
            image.luma[..10 * WIDTH].fill(0.02);
            image.luma[10 * WIDTH..(10 + band) * WIDTH].fill(0.78);
            let (crop, _, _) = crop_from_candidate_with_diagnostics(candidate, &image, &settings);
            let top = (crop.top * HEIGHT as f64).round() as usize;
            assert!(
                (11 + band..=14 + band).contains(&top),
                "band {band} top {top}"
            );
            assert_eq!((crop.bottom * HEIGHT as f64).round() as usize, 428);
        }
    }

    #[test]
    fn uniform_sky_at_holder_does_not_consume_the_square() {
        let (mut candidate, mut settings) = example(0.);
        settings.format = "auto".into();
        settings.inset_mode = Some("auto".into());
        settings.aspect_lock = true;
        candidate.left = 110;
        candidate.right = 530;
        candidate.top = 10;
        candidate.bottom = 430;
        for band in [0, 3, 7] {
            let mut image = WorkingImage {
                width: WIDTH,
                height: HEIGHT,
                luma: vec![0.66; WIDTH * HEIGHT],
            };
            image.luma[..10 * WIDTH].fill(0.01);
            image.luma[430 * WIDTH..].fill(0.01);
            image.luma[10 * WIDTH..(10 + band) * WIDTH].fill(0.95);
            let (crop, _, _) = crop_from_candidate_with_diagnostics(candidate, &image, &settings);
            let top = (crop.top * HEIGHT as f64).round() as usize;
            let bottom = (crop.bottom * HEIGHT as f64).round() as usize;
            assert!(
                (11 + band..=13 + band).contains(&top),
                "band {band} top {top}"
            );
            assert!((427..=429).contains(&bottom), "bottom {bottom}");
        }
    }

    #[test]
    fn square_lock_keeps_detail_next_to_a_verified_edge() {
        let (mut candidate, mut settings) = example(0.);
        settings.format = "6x6".into();
        settings.inset_mode = Some("auto".into());
        settings.aspect_lock = true;
        candidate.left = 105;
        candidate.right = 535;
        candidate.top = 10;
        candidate.bottom = 430;
        let mut image = WorkingImage {
            width: WIDTH,
            height: HEIGHT,
            luma: vec![0.66; WIDTH * HEIGHT],
        };
        // Fine edge detail on the left, clear sky on the right, and
        // scattered texture touching the top: no continuous band.
        for y in 0..HEIGHT {
            for x in 0..WIDTH {
                if !(10..430).contains(&y) {
                    image.luma[y * WIDTH + x] = 0.02;
                } else if (110..115).contains(&x) && y % 4 < 2
                    || y == 12 + x % 10
                    || y == 13 + x % 10
                {
                    image.luma[y * WIDTH + x] = 0.22;
                }
            }
        }
        let (crop, _, _) = crop_from_candidate_with_diagnostics(candidate, &image, &settings);
        let pixels = crop_pixel_bounds(crop, &image);
        assert!(pixels.top <= 13, "lost top detail at {}", pixels.top);
        assert!(
            (107..=109).contains(&pixels.left),
            "lost left detail at {}",
            pixels.left
        );
        assert_eq!(pixels.right - pixels.left, pixels.bottom - pixels.top);
        // A wide trim must leave some buffer on the detailed side as well.
        // The narrow case still needs to preserve closely set lettering.
        let b = PixelBounds {
            left: 110,
            top: 10,
            right: 539,
            bottom: 430,
        };
        assert!(square_left_trim(b, &image, 0., 9) >= 1);
        assert_eq!(square_left_trim(b, &image, 0., 5), 0);
    }

    #[test]
    fn tight_square_uses_the_deskewed_step_and_clears_a_curved_band() {
        let (mut candidate, mut settings) = example(0.);
        settings.format = "auto".into();
        settings.inset_mode = Some("auto".into());
        candidate.left = 111; // gap was located one pixel inside before deskew
        candidate.right = 530;
        candidate.top = 10;
        candidate.bottom = 430;
        let mut image = WorkingImage {
            width: WIDTH,
            height: HEIGHT,
            luma: vec![0.78; WIDTH * HEIGHT],
        };
        for y in 0..HEIGHT {
            for x in 110..530 {
                let band = if x < 245 {
                    2
                } else if x < 400 {
                    3
                } else {
                    5
                };
                image.luma[y * WIDTH + x] = if y >= 430 {
                    0.02
                } else if y >= 430 - band {
                    0.78
                } else {
                    0.48
                };
            }
        }
        let (crop, _, _) = crop_from_candidate_with_diagnostics(candidate, &image, &settings);
        let pixels = crop_pixel_bounds(crop, &image);
        assert!(
            (421..=424).contains(&pixels.bottom),
            "film shows at {}",
            pixels.bottom
        );
        assert_eq!(pixels.left, 111);
        assert!(pixels.right < 530);

        // A broad step can still carry clear film into the first pixel.
        // Keep one pixel of reserve if the drop continues on the edge.
        for y in 10..428 {
            image.luma[y * WIDTH + 110] = 0.51;
        }
        assert_eq!(tight_insets(candidate, &image)[0], 1);
    }

    #[test]
    fn tight_square_ignores_isolated_rises_but_clears_a_continuous_shadow() {
        let (mut candidate, _) = example(0.);
        candidate.left = 110;
        candidate.right = 530;
        candidate.top = 10;
        candidate.bottom = 430;
        let mut image = WorkingImage {
            width: WIDTH,
            height: HEIGHT,
            luma: vec![0.2; WIDTH * HEIGHT],
        };
        image.luma[..10 * WIDTH].fill(0.01);
        for x in 110..530 {
            if x % 20 < 4 {
                image.luma[16 * WIDTH + x] = 0.53;
            }
        }
        assert!(tight_insets(candidate, &image)[1] <= 3);
        for y in 10..16 {
            image.luma[y * WIDTH..(y + 1) * WIDTH].fill(0.035 * (y - 9) as f64);
        }
        assert!((6..=8).contains(&tight_insets(candidate, &image)[1]));
        // A two-pixel strip of clear film over a quarter of the edge,
        // with unrelated bright patches farther into the photograph.
        image.luma[10 * WIDTH..24 * WIDTH].fill(0.2);
        for y in 10..22 {
            if y < 12 {
                image.luma[y * WIDTH + 110..y * WIDTH + 220].fill(0.81);
            }
            if y < 21 {
                image.luma[y * WIDTH + 220..y * WIDTH + 330].fill(0.68);
            }
        }
        assert!((5..=6).contains(&tight_insets(candidate, &image)[1]));
    }

    #[test]
    fn tight_square_distinguishes_scene_texture_from_clear_film() {
        let (mut candidate, _) = example(0.);
        candidate.left = 110;
        candidate.right = 530;
        candidate.top = 10;
        candidate.bottom = 430;
        let mut image = WorkingImage {
            width: WIDTH,
            height: HEIGHT,
            luma: vec![0.31; WIDTH * HEIGHT],
        };
        // A facade is parallel to the holder and has a long, straight
        // edge. The picture starts immediately after the holder.
        for y in 0..19 {
            for x in 0..WIDTH {
                image.luma[y * WIDTH + x] = if y < 10 {
                    0.02
                } else if x < 370 {
                    0.73
                } else {
                    0.51
                };
            }
        }
        assert!(tight_insets(candidate, &image)[1] <= 3);
        // Bright irregular texture starts at the holder. A smooth
        // backlight gradient of the same range is still clear film.
        for texture in [true, false] {
            for y in 10..19 {
                for x in 0..WIDTH {
                    image.luma[y * WIDTH + x] = if texture {
                        0.86 + 0.11 * (0.35 * x as f64).sin()
                    } else {
                        0.72 + 0.25 * x as f64 / WIDTH as f64
                    };
                }
            }
            let top = tight_insets(candidate, &image)[1];
            assert!(
                if texture { top <= 3 } else { top >= 11 },
                "texture {texture}, inset {top}"
            );
        }
        // A uniform film band is visible across the entire gate. The
        // picture fades into it on one side and has another line farther in.
        for y in 10..24 {
            for x in 0..WIDTH {
                image.luma[y * WIDTH + x] = if y < 12 {
                    0.74
                } else if x < 304 {
                    0.48
                } else if x < 405 && y >= 19 {
                    0.34
                } else {
                    0.73
                };
            }
        }
        assert!((4..=6).contains(&tight_insets(candidate, &image)[1]));
    }

    #[test]
    fn a_partial_gradient_does_not_define_a_second_film_edge() {
        let (mut c, _) = example(0.);
        (c.left, c.top, c.right, c.bottom) = (110, 10, 530, 430);
        for sharp in [false, true] {
            let mut im = WorkingImage {
                width: WIDTH,
                height: HEIGHT,
                luma: vec![0.69; WIDTH * HEIGHT],
            };
            im.luma[..10 * WIDTH].fill(0.01);
            for y in 10usize..25 {
                for x in 180..310 {
                    let step = 15 + x % 2;
                    let drop = if sharp {
                        if y >= step {
                            0.06
                        } else {
                            0.
                        }
                    } else {
                        (y + 3).saturating_sub(step) as f64 * 0.016
                    };
                    im.luma[y * WIDTH + x] -= drop;
                }
            }
            let cut = tight_insets(c, &im)[1];
            assert!(
                if sharp { cut >= 7 } else { cut <= 3 },
                "sharp={sharp}, cut={cut}"
            );
        }
    }

    #[test]
    fn tight_square_recognizes_a_faint_band_in_front_of_a_scene_edge() {
        let (mut candidate, mut settings) = example(0.);
        settings.format = "auto".into();
        settings.inset_mode = Some("auto".into());
        candidate.left = 110;
        candidate.right = 530;
        candidate.top = 10;
        candidate.bottom = 430;
        let mut image = WorkingImage {
            width: WIDTH,
            height: HEIGHT,
            luma: vec![0.50; WIDTH * HEIGHT],
        };
        for y in 0..20 {
            for x in 0..WIDTH {
                image.luma[y * WIDTH + x] = if y < 10 {
                    0.02
                } else if y < 13 {
                    0.76
                } else if x < 360 {
                    0.50
                } else {
                    0.73
                };
            }
        }
        let (crop, _, _) = crop_from_candidate_with_diagnostics(candidate, &image, &settings);
        let pixels = crop_pixel_bounds(crop, &image);
        assert!(
            (14..=16).contains(&pixels.top),
            "film shows or scene lost at {}",
            pixels.top
        );
    }

    #[test]
    fn deep_holder_needs_room_beyond_a_late_clear_film_step() {
        let (width, height) = (800, 534);
        for bottom in [false, true] {
            for gap in [10, 14] {
                let (mut c, _) = example(0.);
                c.left = 105;
                c.right = 690;
                c.top = if bottom { 64 - gap } else { 80 };
                c.bottom = c.top + 390 + gap;
                let mut im = WorkingImage {
                    width,
                    height,
                    luma: vec![0.04; width * height],
                };
                for d in 80..height {
                    let y = if bottom { height - 1 - d } else { d };
                    for x in 0..width {
                        im.luma[y * width + x] = if d < 83 && x % 78 < 27 {
                            1.
                        } else if d < 80 + gap {
                            0.83
                        } else {
                            0.73 + 0.02 * (x as f64 / 19.).sin()
                        };
                    }
                }
                let trim = tight_insets(c, &im)[if bottom { 3 } else { 1 }];
                assert!((gap + 2..=gap + 5).contains(&trim), "{gap} {bottom} {trim}");
            }
        }
    }

    #[test]
    fn soft_holder_shadow_is_outside_even_when_scene_is_dark() {
        let (mut candidate, mut settings) = example(0.0);
        settings.inset_mode = Some("auto".into());
        candidate.top = 10;
        candidate.bottom = 430;
        let mut image = WorkingImage {
            width: WIDTH,
            height: HEIGHT,
            luma: vec![0.35; WIDTH * HEIGHT],
        };
        for y in 0..15 {
            let v = 0.02 + 0.33 * (y as f64 - 9.).max(0.) / 6.;
            image.luma[y * WIDTH..(y + 1) * WIDTH].fill(v);
        }
        let (crop, _, _) = crop_from_candidate_with_diagnostics(candidate, &image, &settings);
        let y = (crop.top * HEIGHT as f64).round() as usize;
        assert!((15..=18).contains(&y), "shadow at {y}");
    }

    /// The manual inside-crop modes look for holder shadow along the frame's
    /// edges. Those edges are measured on the image turned level, so a tilted
    /// frame must get the same cleanup as the same frame photographed level.
    #[test]
    fn tilted_frame_gets_the_same_mask_cleanup_as_a_level_one() {
        let (level_crop, level_extra) = cleanup(0.0);
        assert!(level_extra.left > 0, "the shadow on the left edge should be found: {level_extra:?}");
        assert_eq!((level_extra.top, level_extra.right, level_extra.bottom), (0, 0, 0), "{level_extra:?}");
        for angle in [4.0, -4.0, 1.5] {
            let (crop, extra) = cleanup(angle);
            assert_eq!(
                (extra.left, extra.top, extra.right, extra.bottom),
                (level_extra.left, level_extra.top, level_extra.right, level_extra.bottom),
                "angle {angle}"
            );
            assert_eq!(crop.angle_degrees, angle);
            assert_eq!(
                (crop.left, crop.top, crop.right, crop.bottom),
                (level_crop.left, level_crop.top, level_crop.right, level_crop.bottom),
                "angle {angle}"
            );
        }
    }
}
