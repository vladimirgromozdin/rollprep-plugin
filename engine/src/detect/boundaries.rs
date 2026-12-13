// Robust fits to the exposed frame edges, independent of scene geometry.
struct RebateStrip {
    samples: Vec<f64>,
    means: Vec<f64>,
    length: usize,
}

impl RebateStrip {
    fn values(&self, offset: usize) -> &[f64] {
        &self.samples[offset * self.length..(offset + 1) * self.length]
    }
}

/// Nearby probes use the same line as the inside, outside and plateau.
/// Sample and average it once, in the original order along the edge.
fn rebate_strip(
    depth: usize,
    qs: impl ExactSizeIterator<Item = usize> + Clone,
    mut sample: impl FnMut(usize, usize) -> f64,
) -> RebateStrip {
    let length = qs.len();
    let mut samples = Vec::with_capacity(length * depth);
    let mut means = Vec::with_capacity(depth);
    for offset in 0..depth {
        let mut sum = -0.0;
        for q in qs.clone() {
            let value = sample(offset, q);
            samples.push(value);
            sum += value;
        }
        means.push(sum / length.max(1) as f64);
    }
    RebateStrip {
        samples,
        means,
        length,
    }
}

fn inner_rebate_edges(
    mut candidate: Candidate,
    image: &WorkingImage,
    relaxed: [bool; 4],
    base_luma: Option<f64>,
) -> (Candidate, [i8; 4]) {
    let original = candidate;
    let mut polarities = [0; 4];
    let mut rim_support = [false; 4];
    let sample = rotated_sampler(image, candidate.angle_degrees);
    let trace_all = trace_enabled() && std::env::var_os("ROLLPREP_TRACE_ALL").is_some();
    for (edge, (vertical, old, start, end, direction, depth)) in [
        (
            true,
            candidate.left,
            candidate.top,
            candidate.bottom,
            1_isize,
            candidate.right - candidate.left,
        ),
        (
            true,
            candidate.right,
            candidate.top,
            candidate.bottom,
            -1,
            candidate.right - candidate.left,
        ),
        (
            false,
            candidate.top,
            candidate.left,
            candidate.right,
            1,
            candidate.bottom - candidate.top,
        ),
        (
            false,
            candidate.bottom,
            candidate.left,
            candidate.right,
            -1,
            candidate.bottom - candidate.top,
        ),
    ]
    .into_iter()
    .enumerate()
    {
        let qs = (start + (end - start) / 10..end - (end - start) / 10)
            .step_by(((end - start) / 80).max(1));
        if qs.len() == 0 {
            continue;
        }
        let limit = ((depth as f64 * 0.08) as usize).max(5);
        let strip = rebate_strip(limit + 3, qs.clone(), |offset, q| {
            let p = (old as isize + direction * offset as isize) as usize;
            if vertical {
                sample(p, q)
            } else {
                sample(q, p)
            }
        });
        let mut best: Option<(f64, usize, i8)> = None;
        let outside_rim = qs
            .clone()
            .map(|q| {
                let p = (old as isize - direction * 3).max(0) as usize;
                if vertical {
                    sample(p, q)
                } else {
                    sample(q, p)
                }
            })
            .collect::<Vec<_>>();
        let inside_rim = strip.values(3);
        let n = qs.len() as f64;
        if outside_rim.iter().sum::<f64>() / n < 0.45
            && outside_rim
                .iter()
                .zip(inside_rim)
                .map(|(a, b)| b - a)
                .sum::<f64>()
                / n
                > 0.08
        {
            rim_support[edge] = true;
        }
        let mid = (n - 1.0) / 2.0;
        let denom = (0..qs.len()).map(|i| (i as f64 - mid).powi(2)).sum::<f64>();
        for offset in 4..limit {
            let outside = strip.values(offset - 3);
            let inside = strip.values(offset + 3);
            let om = strip.means[offset - 3];
            let im = strip.means[offset + 3];
            let base_plateau = (om - strip.means[offset.saturating_sub(5)]).abs() < 0.04;
            if !trace_all && !base_plateau {
                continue;
            }
            let polarity = if offset as f64 <= 6.0_f64.max(depth as f64 * 0.02)
                && base_plateau
                && om < 0.45
                && im - om > 0.08
            {
                -1_i8
            } else {
                1
            };
            let delta = outside
                .iter()
                .zip(inside)
                .map(|(a, b)| clamp(polarity as f64 * (a - b), -0.04, 0.04))
                .sum::<f64>()
                / n;
            let fraction = outside
                .iter()
                .zip(inside)
                .filter(|(a, b)| polarity as f64 * (**a - **b) > 0.005)
                .count() as f64
                / n;
            if !trace_all && (delta <= 0.012 || fraction <= 0.45) {
                continue;
            }
            // A smooth brightness ramp from the backlight is not scene texture.
            let slope = outside
                .iter()
                .enumerate()
                .map(|(i, v)| (i as f64 - mid) * (v - om))
                .sum::<f64>()
                / denom.max(1.0);
            let os = (outside
                .iter()
                .enumerate()
                .map(|(i, v)| (v - om - slope * (i as f64 - mid)).powi(2))
                .sum::<f64>()
                / n)
                .sqrt();
            let ins = (inside.iter().map(|v| (v - im).powi(2)).sum::<f64>() / n).sqrt();
            // A strip known to hold rebate (the frame is too long for its
            // gate) may be uneven, as on pale or vignetted film; a step that
            // every sample agrees on is enough there.
            // A dark mount or holder rim is uniformly darker than the picture
            // even when reflections and a slight tilt make it uneven.
            // A clear strip lit unevenly through a holder slot is still
            // rebate when every sample agrees on a strong step.
            let flat = os < 0.025_f64.max(ins * 0.50)
                || (relaxed[edge] && fraction >= 0.95 && delta >= 0.03)
                || (polarity < 0 && om < 0.25 && fraction >= 0.90 && delta >= 0.03)
                || (os < 0.06 && fraction >= 0.98 && delta >= 0.035);
            // Clear rebate is film base: where the perforations have shown
            // how bright the base is, a darker flat strip is pale picture.
            let base_bright = polarity < 0 || base_luma.map(|b| om >= b - 0.06).unwrap_or(true);
            let accepted = delta > 0.012
                && base_plateau
                && (fraction > 0.65 || (polarity > 0 && os < 0.012 && fraction > 0.45))
                && flat
                && base_bright;
            if accepted || trace_all {
                trace!(
                    "rebate ({},{})-({},{}) edge {edge} offset {offset}: om={om:.3} im={im:.3} os={os:.4} ins={ins:.4} delta={delta:.4} fraction={fraction:.2} pol={polarity} plateau={base_plateau} flat={flat} base_bright={base_bright} accepted={accepted}",
                    original.left, original.top, original.right, original.bottom
                );
            }
            if accepted && best.map(|b| (polarity, delta) > (b.2, b.0)).unwrap_or(true) {
                best = Some((delta, offset, polarity));
            }
        }
        if let Some((_, offset, polarity)) = best {
            let value = (old as isize + direction * offset as isize) as usize;
            match edge {
                0 => candidate.left = value,
                1 => candidate.right = value,
                2 => candidate.top = value,
                _ => candidate.bottom = value,
            }
            polarities[edge] = polarity;
        }
    }
    if polarities.iter().filter(|p| **p < 0).count() < 2
        && polarities
            .iter()
            .zip(rim_support)
            // A holder outside bright rebate cannot corroborate an inner dark rim.
            .filter(|(p, rim)| **p < 0 || (*rim && **p == 0))
            .count()
            < 4
    {
        for (edge, p) in polarities.iter_mut().enumerate() {
            if *p < 0 {
                match edge {
                    0 => candidate.left = original.left,
                    1 => candidate.right = original.right,
                    2 => candidate.top = original.top,
                    _ => candidate.bottom = original.bottom,
                }
                *p = 0;
            }
        }
    }
    trace!(
        "rebate result ({},{})-({},{}) -> ({},{})-({},{}) polarities={polarities:?} rim={rim_support:?}",
        original.left, original.top, original.right, original.bottom,
        candidate.left, candidate.top, candidate.right, candidate.bottom
    );
    (candidate, polarities)
}

/// Edge fits visit thin strips at a time, including at the newly corrected
/// angle. Match rotate_working_image exactly, including its out-of-bounds fill.
/// The nearest-pixel sampler used to score support has different semantics.
fn bilinear_sampler(
    image: &WorkingImage,
    angle: f64,
    fill: f64,
) -> impl Fn(usize, usize) -> f64 + '_ {
    let cx = (image.width - 1) as f64 / 2.0;
    let cy = (image.height - 1) as f64 / 2.0;
    let co = angle.to_radians().cos();
    let si = angle.to_radians().sin();
    let level = angle.abs() < 1e-9;
    move |x, y| {
        if level {
            return image.px(x, y);
        }
        let dx = x as f64 - cx;
        let dy = y as f64 - cy;
        let sx = co * dx + si * dy + cx;
        let sy = -si * dx + co * dy + cy;
        if sx < 0.0 || sx >= (image.width - 1) as f64 || sy < 0.0 || sy >= (image.height - 1) as f64
        {
            return fill;
        }
        let x0 = sx as usize;
        let y0 = sy as usize;
        let fx = sx - x0 as f64;
        let fy = sy - y0 as f64;
        ((1.0 - fx) * image.px(x0, y0) + fx * image.px(x0 + 1, y0)) * (1.0 - fy)
            + ((1.0 - fx) * image.px(x0, y0 + 1) + fx * image.px(x0 + 1, y0 + 1)) * fy
    }
}

type EdgePoint = (f64, f64);
type EdgeLine = (f64, EdgePoint);

/// Rank by support and then by slope, keeping the last exact tie. Materialize
/// only the winner's inliers. Most proposed lines are immediately discarded.
fn best_line(points: &[EdgePoint], lines: &[EdgeLine]) -> Option<(EdgeLine, Vec<EdgePoint>)> {
    let fits =
        |(slope, (q0, p0)): EdgeLine, (q, p): EdgePoint| (p - p0 - slope * (q - q0)).abs() <= 1.5;
    let (line, _) = lines
        .iter()
        .copied()
        .map(|line| {
            (
                line,
                points.iter().filter(|&&point| fits(line, point)).count(),
            )
        })
        .max_by(|((a, _), na), ((b, _), nb)| {
            na.cmp(nb).then_with(|| b.abs().total_cmp(&a.abs()))
        })?;
    Some((
        line,
        points
            .iter()
            .copied()
            .filter(|&point| fits(line, point))
            .collect(),
    ))
}

/// Only a positive edge with 25–50% support needs the flat rebate test.
fn sufficient_inliers(
    good: &[EdgePoint],
    sample_count: usize,
    span: usize,
    polarity: f64,
    outside_value: impl FnMut(&EdgePoint) -> f64,
) -> bool {
    if good.len() < 12
        || (good.len() as f64) < sample_count as f64 * 0.25
        || good.last().unwrap().0 - good[0].0 < span as f64 * 0.75
    {
        return false;
    }
    if good.len() as f64 >= sample_count as f64 * 0.50 {
        return true;
    }
    if polarity <= 0.0 {
        return false;
    }
    let outside = good.iter().map(outside_value).collect::<Vec<_>>();
    let n = outside.len() as f64;
    let mean = outside.iter().sum::<f64>() / n;
    outside.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / n < 0.02_f64.powi(2)
}

fn fit_edges(
    candidate: Candidate,
    image: &WorkingImage,
    rebate_edges: [i8; 4],
    fill: f64,
) -> [Option<(f64, [(f64, f64); 2])>; 4] {
    let sample = bilinear_sampler(image, candidate.angle_degrees, fill);
    let mut fits = [None; 4];
    for (edge, (vertical, old, start, end, direction)) in [
        (true, candidate.left, candidate.top, candidate.bottom, 1.0),
        (true, candidate.right, candidate.top, candidate.bottom, -1.0),
        (false, candidate.top, candidate.left, candidate.right, 1.0),
        (
            false,
            candidate.bottom,
            candidate.left,
            candidate.right,
            -1.0,
        ),
    ]
    .into_iter()
    .enumerate()
    {
        let limit = if vertical { image.width } else { image.height };
        let radius = if rebate_edges[edge] != 0 {
            5
        } else {
            ((limit as f64 * 0.015) as usize).max(5)
        };
        let trim = (((end - start) as f64 * 0.04) as usize).max(2);
        // An edge may sit on (or past) the last pixel; never probe outside the
        // image. For in-bounds edges this is identical to `min(4, old, limit-1-old)`.
        let band = 4_usize.min(old).min(limit.saturating_sub(old + 1)) as f64;
        let probe = old.min(limit - 1) as f64;
        let qs = (start + trim..end - trim).step_by(((end - start) / 80).max(1));
        let contrast = || {
            qs.clone()
                .map(|q| {
                    let a = (probe - direction * band) as usize;
                    let b = (probe + direction * band) as usize;
                    if vertical {
                        sample(a, q) - sample(b, q)
                    } else {
                        sample(q, a) - sample(q, b)
                    }
                })
                .sum::<f64>()
        };
        let polarity = if rebate_edges[edge] != 0 {
            rebate_edges[edge] as f64
        } else if contrast() >= 0.0 {
            1.0
        } else {
            -1.0
        };
        let sample_count = qs.len();
        let mut points = Vec::with_capacity(sample_count);
        for q in qs.clone() {
            // Adjacent gradients share a pixel. Read each sample just once.
            let value = |p| if vertical { sample(p, q) } else { sample(q, p) };
            let lo = old.saturating_sub(radius).max(2);
            let hi = (old + radius).min(limit - 3);
            if lo > hi {
                continue;
            }
            let mut last = value(lo - 1);
            let strongest = (lo..=hi)
                .map(|p| {
                    let current = value(p);
                    let strength = polarity * direction * (last - current);
                    last = current;
                    (p, strength)
                })
                .max_by(|(a, sa), (b, sb)| {
                    sa.total_cmp(sb)
                        .then_with(|| b.abs_diff(old).cmp(&a.abs_diff(old)))
                });
            if let Some((p, strength)) = strongest {
                if strength >= 0.003 {
                    points.push((q as f64, p as f64));
                }
            }
        }
        if points.len() < 12 {
            continue;
        }
        let anchors = points
            .iter()
            .copied()
            .step_by((points.len() / 12).max(1))
            .collect::<Vec<_>>();
        let mut lines = Vec::new();
        for (i, a) in anchors.iter().enumerate() {
            for b in &anchors[i + 1..] {
                if b.0 - a.0 > (end - start) as f64 * 0.35 {
                    lines.push(((b.1 - a.1) / (b.0 - a.0), *a));
                }
            }
        }
        let Some((line, mut good)) = best_line(&points, &lines) else {
            continue;
        };
        // Accept film curl only when measured edge pixels continuously support
        // a bounded quadratic better than the straight fit.
        let mut curve = None;
        let curve_value = |q: f64, (a, b, slope, bend): ((f64, f64), (f64, f64), f64, f64)| {
            a.1 + (q - a.0) * (slope + (q - b.0) * bend)
        };
        if (good.len() as f64) < sample_count as f64 * 0.85
            && points.len() as f64 >= sample_count as f64 * 0.75
            && points.len() > good.len() + 6
        {
            for (i, a) in anchors.iter().enumerate() {
                for (j, b) in anchors.iter().enumerate().skip(i + 1) {
                    for c in &anchors[j + 1..] {
                        if (b.0 - a.0).min(c.0 - b.0) < (end - start) as f64 * 0.2 {
                            continue;
                        }
                        let slope = (b.1 - a.1) / (b.0 - a.0);
                        let bend = ((c.1 - b.1) / (c.0 - b.0) - slope) / (c.0 - a.0);
                        if bend.abs() * ((end - start) as f64).powi(2) / 4.0 > limit as f64 * 0.025
                        {
                            continue;
                        }
                        let model = (*a, *b, slope, bend);
                        let inliers = || {
                            points
                                .iter()
                                .copied()
                                .filter(|(q, p)| (p - curve_value(*q, model)).abs() <= 1.5)
                        };
                        let count = inliers().count();
                        if count as f64 >= sample_count as f64 * 0.75 && count > good.len() + 6 {
                            curve = Some(model);
                            good.clear();
                            good.extend(inliers());
                        }
                    }
                }
            }
        }
        if !sufficient_inliers(&good, sample_count, end - start, polarity, |(q, p)| {
            let z = clamp(p.round() - direction * 4.0, 0.0, (limit - 1) as f64) as usize;
            if vertical {
                sample(z, *q as usize)
            } else {
                sample(*q as usize, z)
            }
        }) {
            continue;
        }
        let fitted_position = |q: f64| {
            curve
                .map(|c| curve_value(q, c))
                .unwrap_or(line.1 .1 + line.0 * (q - line.1 .0))
        };
        let supported = qs
            .filter(|q| {
                let p = fitted_position(*q as f64).round() as usize;
                (p.saturating_sub(1).max(1)..=(p + 1).min(limit - 1)).any(|z| {
                    polarity
                        * direction
                        * if vertical {
                            sample(z - 1, *q) - sample(z, *q)
                        } else {
                            sample(*q, z - 1) - sample(*q, z)
                        }
                        >= 0.003
                })
            })
            .count();
        if (supported as f64) < sample_count as f64 * 0.65 {
            continue;
        }
        let mq = good.iter().map(|p| p.0).sum::<f64>() / good.len() as f64;
        let mp = good.iter().map(|p| p.1).sum::<f64>() / good.len() as f64;
        let mut slope = good.iter().map(|(q, p)| (q - mq) * (p - mp)).sum::<f64>()
            / good
                .iter()
                .map(|(q, _)| (q - mq).powi(2))
                .sum::<f64>()
                .max(1e-9);
        let intercept = mp - slope * mq;
        let mut ends = (
            intercept + slope * start as f64,
            intercept + slope * end as f64,
        );
        if let Some(curve) = curve {
            ends = (fitted_position(start as f64), fitted_position(end as f64));
            slope = (ends.1 - ends.0) / (end - start) as f64;
            // Move the chord inside the entire arc, including its middle.
            let inset =
                direction * (-direction * curve.3 * ((end - start) as f64).powi(2) / 4.0).max(0.0);
            ends = (ends.0 + inset, ends.1 + inset);
        }
        let points = if vertical {
            [(ends.0, start as f64), (ends.1, end as f64)]
        } else {
            [(start as f64, ends.0), (end as f64, ends.1)]
        };
        fits[edge] = Some((
            slope.atan().to_degrees() * if vertical { 1.0 } else { -1.0 },
            points,
        ));
    }
    fits
}

/// A bright light table can have a straight edge of its own outside a
/// mounted slide. Look for an uninterrupted black rim *inside* the crop.
/// A pale sky alone, or a single dark horizon, is insufficient evidence.
fn contains_backlit_mount(c: Candidate, image: &WorkingImage) -> bool {
    let sample = rotated_sampler(image, c.angle_degrees);
    let w = c.right - c.left;
    let h = c.bottom - c.top;
    for (vertical, edge, sign, start, span, depth) in [
        (true, c.left, 1, c.top, h, w),
        (true, c.right, -1, c.top, h, w),
        (false, c.top, 1, c.left, w, h),
        (false, c.bottom, -1, c.left, w, h),
    ] {
        let across = (start + span / 10..start + span - span / 10).step_by((span / 40).max(1));
        let pixel = |d: usize, q| {
            let p = (edge as isize + sign * d as isize) as usize;
            if vertical {
                sample(p, q)
            } else {
                sample(q, p)
            }
        };
        let count = across.len();
        if depth < 40
            || count < 12
            || across
                .clone()
                .filter(|&q| pixel(depth / 25, q) > 0.75)
                .count()
                * 10
                < count * 9
        {
            continue;
        }
        let gap = (depth / 50).max(2);
        for d in depth / 20..depth / 7 {
            let mut rim = 0;
            let mut recovery = 0;
            for q in across.clone() {
                let v = pixel(d, q);
                if v < 0.13 && pixel(d - gap, q) > 0.75 {
                    rim += 1;
                    if pixel(d + gap, q) > v + 0.07 {
                        recovery += 1;
                    }
                }
            }
            if rim * 10 >= count * 9 && recovery * 2 >= count {
                return true;
            }
        }
    }
    false
}

/// Edge fitting depends on the seed geometry, never its film-format
/// scores. Save the measured support, then rescore each format separately.
struct FrameFit {
    bounds: PixelBounds,
    angle: f64,
    valid: bool,
    support: Option<[f64; 4]>,
}

impl FrameFit {
    fn apply(&self, seed: Candidate, prior: Option<FramePrior>) -> Candidate {
        let mut c = Candidate {
            left: self.bounds.left,
            top: self.bounds.top,
            right: self.bounds.right,
            bottom: self.bounds.bottom,
            angle_degrees: self.angle,
            boundary_valid: self.valid,
            ..seed
        };
        if let Some(support) = self.support {
            c.confidence = refined_confidence(c, support, prior);
        }
        if !self.valid {
            c.confidence = c.confidence.min(0.59);
        }
        c
    }
}

fn refine_frame_edges(
    mut candidate: Candidate,
    image: &WorkingImage,
    max_rotation: f64,
    search_rebate: bool,
    rebate_edges: [i8; 4],
    prior: Option<FramePrior>,
    fill: f64,
) -> FrameFit {
    let vouched = prior.map(|p| p.supports(candidate)).unwrap_or([false; 4]);
    let seed_support = frame_boundary_support(
        image,
        candidate.left,
        candidate.top,
        candidate.right,
        candidate.bottom,
        candidate.angle_degrees,
    );
    let fits = fit_edges(candidate, image, rebate_edges, fill);
    trace!(
        "fits ({},{})-({},{}) a={:.2} rebate={rebate_edges:?} vouched={vouched:?} seed={:?}: {:?}",
        candidate.left,
        candidate.top,
        candidate.right,
        candidate.bottom,
        candidate.angle_degrees,
        seed_support.map(|s| (s * 100.0).round() / 100.0),
        fits.map(|f| f.map(|(a, p)| (
            (a * 100.0).round() / 100.0,
            p.map(|(x, y)| (x.round(), y.round()))
        )))
    );
    let angles = fits.iter().flatten().map(|f| f.0).collect::<Vec<_>>();
    let mut correction = 0.0;
    if angles.len() >= 2 && max_rotation >= 0.125 {
        correction = (angles.iter().copied().fold(f64::INFINITY, f64::min)
            + angles.iter().copied().fold(f64::NEG_INFINITY, f64::max))
            / 2.0;
        let angle = (clamp(
            candidate.angle_degrees + correction,
            -max_rotation.abs(),
            max_rotation.abs(),
        ) * 100.0)
            .round()
            / 100.0;
        correction = angle - candidate.angle_degrees;
        candidate.angle_degrees = angle;
    }
    let co = correction.to_radians().cos();
    let si = correction.to_radians().sin();
    let cx = (image.width - 1) as f64 / 2.0;
    let cy = (image.height - 1) as f64 / 2.0;
    let previous = candidate;
    for (edge, fit) in fits.iter().enumerate() {
        if fit.is_none() && vouched[edge] {
            // No measurable edge, but the perforation geometry says where
            // the frame ends: use that position.
            let value = prior
                .map(|p| p.position(edge).round().max(0.0) as usize)
                .unwrap_or(0);
            match edge {
                0 => candidate.left = value,
                1 => candidate.right = value,
                2 => candidate.top = value,
                _ => candidate.bottom = value,
            }
            continue;
        }
        if let Some((_, points)) = fit {
            let coordinates = points.map(|(x, y)| {
                if edge < 2 {
                    co * (x - cx) - si * (y - cy) + cx
                } else {
                    si * (x - cx) + co * (y - cy) + cy
                }
            });
            let mut value = if edge == 0 || edge == 2 {
                coordinates[0].max(coordinates[1]).ceil()
            } else {
                coordinates[0].min(coordinates[1]).floor()
            };
            if !search_rebate {
                let l = previous.left as f64;
                let r = previous.right as f64;
                let t = previous.top as f64;
                let b = previous.bottom as f64;
                let old = match edge {
                    0 => [(l, t), (l, b)],
                    1 => [(r, t), (r, b)],
                    2 => [(l, t), (r, t)],
                    _ => [(l, b), (r, b)],
                };
                let limits = old.map(|(x, y)| {
                    if edge < 2 {
                        co * (x - cx) - si * (y - cy) + cx
                    } else {
                        si * (x - cx) + co * (y - cy) + cy
                    }
                });
                // The rebate pass keeps its inward moves, but a measured
                // edge may sit a few pixels outside a seed that the first
                // rotation estimate pulled too far in.
                value = if edge == 0 || edge == 2 {
                    value.max(limits[0].max(limits[1]).ceil() - 4.0)
                } else {
                    value.min(limits[0].min(limits[1]).floor() + 4.0)
                };
            }
            match edge {
                0 => candidate.left = value.max(0.0) as usize,
                1 => candidate.right = value.max(0.0) as usize,
                2 => candidate.top = value.max(0.0) as usize,
                _ => candidate.bottom = value.max(0.0) as usize,
            }
        }
    }
    let angle = candidate.angle_degrees.to_radians();
    let mut corners_inside = true;
    for x in [candidate.left, candidate.right] {
        for y in [candidate.top, candidate.bottom] {
            let dx = x as f64 - (image.width - 1) as f64 / 2.0;
            let dy = y as f64 - (image.height - 1) as f64 / 2.0;
            let sx = angle.cos() * dx + angle.sin() * dy + (image.width - 1) as f64 / 2.0;
            let sy = -angle.sin() * dx + angle.cos() * dy + (image.height - 1) as f64 / 2.0;
            corners_inside &=
                sx >= 0.0 && sx < image.width as f64 && sy >= 0.0 && sy < image.height as f64;
        }
    }
    candidate.boundary_valid = corners_inside
        && candidate.left + 4 < candidate.right
        && candidate.top + 4 < candidate.bottom
        && fits.iter().zip(vouched).all(|(f, vouched)| {
            f.map(|f| (f.0 - correction).abs() <= 1.0)
                .unwrap_or(vouched)
        });
    if corners_inside
        && candidate.left + 4 < candidate.right
        && candidate.top + 4 < candidate.bottom
    {
        if search_rebate && (candidate.boundary_valid || seed_support.iter().all(|s| *s >= 0.5)) {
            let relaxed = prior
                .map(|p| p.overlong_edges(candidate))
                .unwrap_or([false; 4]);
            let (inner, edges) =
                inner_rebate_edges(candidate, image, relaxed, prior.and_then(|p| p.base_luma));
            if (inner.left, inner.top, inner.right, inner.bottom)
                != (
                    candidate.left,
                    candidate.top,
                    candidate.right,
                    candidate.bottom,
                )
            {
                return refine_frame_edges(inner, image, max_rotation, false, edges, prior, fill);
            }
        }
    }
    let support = candidate.boundary_valid.then(|| {
        frame_boundary_support(
            image,
            candidate.left,
            candidate.top,
            candidate.right,
            candidate.bottom,
            candidate.angle_degrees,
        )
    });
    if candidate.boundary_valid
        && has_uniform_mask_ring(
            image,
            candidate.left,
            candidate.top,
            candidate.right,
            candidate.bottom,
            candidate.angle_degrees,
            prior.and_then(|p| p.base_luma),
        )
    {
        trace!(
            "mask ring ({},{})-({},{}) -> invalid",
            candidate.left,
            candidate.top,
            candidate.right,
            candidate.bottom
        );
        candidate.boundary_valid = false;
    }
    if candidate.boundary_valid && contains_backlit_mount(candidate, image) {
        candidate.boundary_valid = false;
    }
    if let Some(support) = support.filter(|_| candidate.boundary_valid) {
        let mut missing = 0;
        for (edge, fit) in fit_edges(candidate, image, rebate_edges, fill)
            .iter()
            .enumerate()
        {
            let Some((angle, points)) = fit else {
                if vouched[edge] {
                    continue;
                }
                missing += 1;
                if missing > 1 || support[edge] < 0.5 {
                    candidate.boundary_valid = false;
                    break;
                }
                continue;
            };
            let p = points.map(|p| if edge < 2 { p.0 } else { p.1 });
            let fitted = if edge == 0 || edge == 2 {
                p[0].max(p[1])
            } else {
                p[0].min(p[1])
            };
            let old = match edge {
                0 => candidate.left,
                1 => candidate.right,
                2 => candidate.top,
                _ => candidate.bottom,
            };
            if angle.abs() > 1.0 || (fitted - old as f64).abs() > 4.0 {
                trace!("recheck ({},{})-({},{}) edge {edge}: fitted {fitted:.1} vs {old} angle {angle:.2} -> invalid", candidate.left, candidate.top, candidate.right, candidate.bottom);
                candidate.boundary_valid = false;
                break;
            }
        }
    }
    let Candidate {
        left,
        top,
        right,
        bottom,
        ..
    } = candidate;
    FrameFit {
        bounds: PixelBounds {
            left,
            top,
            right,
            bottom,
        },
        angle: candidate.angle_degrees,
        valid: candidate.boundary_valid,
        support,
    }
}

#[cfg(test)]
mod boundaries_tests {
    use super::*;

    fn flat_image(width: usize, height: usize) -> WorkingImage {
        let mut luma = vec![0.8; width * height];
        // Dark frame interior so edges have some contrast.
        for y in 10..height - 10 {
            for x in 10..width - 10 {
                luma[y * width + x] = 0.2;
            }
        }
        WorkingImage {
            width,
            height,
            luma,
        }
    }

    fn candidate(left: usize, top: usize, right: usize, bottom: usize) -> Candidate {
        Candidate {
            left,
            top,
            right,
            bottom,
            angle_degrees: 0.0,
            confidence: 0.5,
            edge_score: 0.5,
            aspect_score: 0.5,
            center_score: 0.5,
            area_score: 0.5,
            texture_score: 0.5,
            symmetry_score: 0.5,
            inside_outside_score: 0.5,
            edge_support_score: 0.5,
            edge_continuity_score: 0.5,
            stability_score: 0.5,
            boundary_valid: true,
        }
    }

    #[test]
    fn rebate_strips_share_overlapping_probes_without_reordering_the_samples() {
        let qs = (7..178).step_by(3);
        let mut reads = 0;
        let strip = rebate_strip(23, qs.clone(), |offset, q| {
            reads += 1;
            (q + offset * 3) as f64 / 700.0
        });
        for offset in 4_usize..20 {
            for d in [offset - 3, offset + 3, offset.saturating_sub(5)] {
                let expected: Vec<_> = qs.clone().map(|q| (q + d * 3) as f64 / 700.0).collect();
                assert_eq!(strip.values(d), expected);
                assert_eq!(
                    strip.means[d],
                    expected.iter().sum::<f64>() / expected.len() as f64
                );
            }
        }
        assert_eq!(reads, qs.len() * 23);
    }

    #[test]
    fn only_observed_positive_scores_raise_the_floor() {
        let floor = FitFloor::default();
        for v in [-0.05, 0., f64::NEG_INFINITY, f64::INFINITY, f64::NAN] {
            floor.observe(v);
            assert!(floor.current().is_none());
        }
        let score = 0.51_f64;
        for v in [score, score.next_down(), -0.1, score, f64::NAN] {
            floor.observe(v);
            assert_eq!(floor.current(), Some(score));
        }
        floor.observe(score.next_up());
        assert_eq!(floor.current(), Some(score.next_up()));
    }

    #[test]
    fn staged_refinement_bound_keeps_invalid_and_rescuable_seeds() {
        let seed = candidate(10, 10, 160, 110);
        let ceiling = refined_confidence(seed, [1.; 4], None);
        assert!(can_win_refinement(seed, ceiling));
        assert!(!can_win_refinement(seed, ceiling.next_up()));
        assert!(can_win_refinement(seed, f64::NAN));
        for angle in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
            let malformed = Candidate {
                angle_degrees: angle,
                ..seed
            };
            assert!(can_win_refinement(malformed, ceiling.next_up()));
        }
        assert!(can_win_refinement(
            Candidate {
                edge_score: f64::NAN,
                ..seed
            },
            1.
        ));
        let weak = Candidate {
            confidence: 0.9,
            edge_score: 0.,
            aspect_score: 0.,
            center_score: 0.,
            ..seed
        };
        assert!(refined_confidence(weak, [1.; 4], None) < 0.59);
        assert!(can_win_refinement(weak, 0.59));
        assert!(!can_win_refinement(weak, 0.59_f64.next_up()));
    }

    #[test]
    fn staged_refinement_matches_exhaustive_with_shared_seeds_and_late_ties() {
        let image = flat_image(170, 120);
        let photo = PhotoContext::new(&image, true);
        let first = candidate(10, 10, 160, 110);
        let late = Candidate {
            left: 11,
            stability_score: 0.123,
            ..first
        };
        let weaker = Candidate {
            left: 12,
            edge_score: 0.,
            ..first
        };
        let loser = Candidate {
            left: 13,
            aspect_score: 0.,
            ..weaker
        };
        let weak_leader = Candidate {
            edge_score: 0.,
            ..first
        };
        let lists = [
            vec![first, weaker, loser, late],
            vec![weak_leader, loser, weaker],
        ];
        let run = |staged| {
            let mut lists = lists.clone();
            let mut fits = HashMap::new();
            refine_shortlists(&photo, &mut lists, 3., &mut fits, staged);
            let winners = lists.map(|family| {
                family
                    .into_iter()
                    .map(|s| fits[&fit_key(s)].apply(s, photo.prior))
                    .max_by(|a, b| {
                        candidate_selection_score(*a).total_cmp(&candidate_selection_score(*b))
                    })
                    .unwrap()
            });
            (winners, fits.len())
        };
        let (expected, all) = run(false);
        let (actual, measured) = run(true);
        assert_eq!(format!("{actual:?}"), format!("{expected:?}"));
        assert_eq!(actual[0].stability_score, late.stability_score);
        assert_eq!(all, 4);
        assert!((3..=4).contains(&measured));
        let serial = PhotoContext::new(&image, false);
        let mut serial_lists = lists.clone();
        let mut serial_fits = HashMap::new();
        refine_shortlists(&serial, &mut serial_lists, 3., &mut serial_fits, true);
        assert_eq!(serial_fits.len(), 3);
    }

    #[test]
    fn staged_refinement_checks_perforations_before_pruning_a_rebate_rescue() {
        let (w, h) = (240, 190);
        let mut image = flat_image(w, h);
        for y in 0..h {
            for x in 0..w {
                let d = x.min(w - 1 - x).min(y).min(h - 1 - y);
                if d < 20 {
                    image.luma[y * w + x] = if d < 10 { 0.08 } else { 0.85 };
                }
            }
        }
        let mut photo = PhotoContext::new(&image, false);
        photo.bands = vec![PerforationBand {
            vertical: true,
            start: 14,
            end: 16,
            pitch: 25.,
        }];
        let rescue = Candidate {
            boundary_valid: false,
            ..candidate(10, 10, w - 10, h - 10)
        };
        let first = Candidate {
            edge_score: 1.,
            left: 9,
            ..rescue
        };
        let mut fits = HashMap::from([(
            fit_key(first),
            FrameFit {
                bounds: PixelBounds {
                    left: 10,
                    top: 10,
                    right: w - 10,
                    bottom: h - 10,
                },
                angle: 0.,
                valid: true,
                support: Some([1.; 4]),
            },
        )]);
        let mut lists = [vec![first, rescue]];
        refine_shortlists(&photo, &mut lists, 0., &mut fits, true);
        let winner = fits[&fit_key(rescue)].apply(rescue, None);
        assert_eq!(winner.left, 20);
        assert!(winner.boundary_valid && winner.confidence > 0.59);
        assert!(!candidate_contains_perforations(winner, &photo.bands));
    }

    #[test]
    fn shared_fits_keep_each_formats_confidence_and_angle() {
        let image = flat_image(170, 120);
        let photo = PhotoContext::new(&image, true);
        let a = candidate(10, 10, 160, 110);
        let mut b = a;
        b.aspect_score = 1.0;
        b.area_score = 1.0;
        let mut tilted = b;
        tilted.angle_degrees = 0.25;
        let mut fits = HashMap::new();
        let mut shortlists = vec![vec![a, tilted], vec![b]];
        refine_shortlists(&photo, &mut shortlists, 3.0, &mut fits, true);
        assert_eq!(fits.len(), 2);
        let score = |seed| fits[&fit_key(seed)].apply(seed, photo.prior);
        let first = score(a);
        let second = score(b);
        assert!(first.boundary_valid && second.boundary_valid);
        assert!(second.confidence > first.confidence);
        assert_eq!(second.aspect_score, b.aspect_score);
        assert_eq!(first.aspect_score, a.aspect_score);
        assert!(same_candidate(first, second));
        refine_shortlists(&photo, &mut shortlists, 3.0, &mut fits, true);
        assert_eq!(fits.len(), 2);
    }

    #[test]
    fn backlight_and_mount_inside_a_candidate_are_not_picture() {
        let c = candidate(10, 10, 410, 310);
        for vertical in [true, false] {
            for reverse in [true, false] {
                let mut image = flat_image(420, 320);
                for y in 10..310 {
                    for x in 10..410 {
                        let d = match (vertical, reverse) {
                            (true, false) => x - 10,
                            (true, true) => 410 - x,
                            (false, false) => y - 10,
                            (false, true) => 310 - y,
                        };
                        if d < 32 {
                            image.luma[y * 420 + x] = 0.80 + 0.002 * d as f64;
                        }
                    }
                }
                // A pale region such as a sky is not a mounting rim.
                assert!(!contains_backlit_mount(c, &image));
                for y in 10..310 {
                    for x in 10..410 {
                        let d = match (vertical, reverse) {
                            (true, false) => x - 10,
                            (true, true) => 410 - x,
                            (false, false) => y - 10,
                            (false, true) => 310 - y,
                        };
                        if (32..37).contains(&d) {
                            image.luma[y * 420 + x] = 0.04;
                        }
                    }
                }
                assert!(contains_backlit_mount(c, &image));
            }
        }
    }

    #[test]
    fn outside_pixels_only_decide_marginal_positive_fits() {
        for (inliers, polarity, flat, expected, reads) in [
            (24, 1.0, true, false, 0),
            (25, 1.0, true, true, 25),
            (49, 1.0, false, false, 49),
            (49, -1.0, true, false, 0),
            (50, -1.0, false, true, 0),
            (70, 1.0, false, true, 0),
        ] {
            let points: Vec<_> = (0..inliers)
                .map(|i| (100.0 * i as f64 / (inliers - 1) as f64, 10.0))
                .collect();
            let mut observed = 0;
            let ok = sufficient_inliers(&points, 100, 100, polarity, |&(q, _)| {
                observed += 1;
                if flat {
                    0.5
                } else {
                    q / 100.0
                }
            });
            assert_eq!(ok, expected);
            assert_eq!(observed, reads);
        }
    }

    #[test]
    fn best_line_counts_inliers_once_and_preserves_ties() {
        let points = [(0.0, 3.0), (1.0, 4.0), (2.0, 4.0), (3.0, 4.0)];
        let lines = [
            (1.0, points[0]),
            (0.0, points[1]),
            (0.0, points[2]),
            (0.0, (0.0, 1.0)),
        ];
        let (winner, inliers) = best_line(&points, &lines).unwrap();
        assert_eq!(winner, lines[2]);
        assert_eq!(inliers, points);
        assert!(best_line(&points, &[]).is_none());
    }

    #[test]
    fn sparse_edge_samples_match_whole_image_turns() {
        for (width, height) in [(96, 71), (65, 92)] {
            let mut image = flat_image(width, height);
            for (i, value) in image.luma.iter_mut().enumerate() {
                *value += ((i * 17) % 101) as f64 / 600.0;
            }
            let fill = border_luma_median(&image);
            for angle in [0.0, -0.01, 0.25, -2.37, 10.0] {
                let turned = rotate_working_image(&image, angle, fill);
                let sample = bilinear_sampler(&image, angle, fill);
                for y in 0..height {
                    for x in 0..width {
                        assert_eq!(sample(x, y).to_bits(), turned.px(x, y).to_bits());
                    }
                }
            }
        }
    }

    #[test]
    fn fit_edges_tolerates_edges_on_the_image_border() {
        let image = flat_image(120, 90);
        // right == width and bottom == height used to underflow `limit - 1 - old`.
        let _ = fit_edges(candidate(10, 10, 120, 90), &image, [0; 4], 0.8);
        let _ = fit_edges(candidate(0, 0, 119, 89), &image, [0; 4], 0.8);
    }
}
