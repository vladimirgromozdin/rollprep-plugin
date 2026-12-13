// On a long strip, the dark holder can lie a whole inter-frame gap and
// part of another exposure beyond the intended left or right edge. Use
// the holder to measure the strip height, not the exposure's width.
#[derive(Clone, Copy)]
struct Rail {
    depth: f64,
    slope: f64,
    support: f64,
}

fn strip_rail(image: &WorkingImage, bottom: bool, open: bool) -> Option<Rail> {
    fit_rail(image, bottom, open, false).or_else(|| {
        if open {
            None
        } else {
            fit_rail(image, bottom, open, true)
        }
    })
}

fn fit_rail(image: &WorkingImage, bottom: bool, open: bool, shadow: bool) -> Option<Rail> {
    let (w, h) = (image.width, image.height);
    let mut halves = [Vec::new(), Vec::new()];
    let mut rim = 0;
    for i in 0..48 {
        let x = w * (49 + i * 2) / 192;
        let pixel = |d: usize| image.px(x, if bottom { h - 1 - d } else { d });
        if shadow {
            // A dense negative can meet a black rail in a gradual ramp.
            // Require a black starting band and a coherent first rise,
            // rather than using a stronger scene edge farther inside.
            if pixel(0).max(pixel(1)) < 0.05 {
                if let Some(d) = (2..h / 14).find(|&d| pixel(d).min(pixel(d + 1)) > 0.08) {
                    if pixel(d) < 0.30 {
                        halves[usize::from(x >= w / 2)].push((x as f64, d as f64 + 1.5));
                    }
                }
            }
            continue;
        }
        rim += usize::from(pixel(1).max(pixel(2)) - pixel(0) > 0.07);
        if pixel(0) >= 0.30 {
            continue;
        }
        // A soft rail may rise in steps. Only a strip with both clear
        // gaps independently confirmed can use a secondary step.
        // Measure the rise over the same fraction of the preview at
        // higher resolutions. A one-pixel difference on a soft ramp
        // can otherwise be weaker than a reflection on the black rail.
        let d = h.div_ceil(600);
        let Some((strength, edge)) = (d..h / 9)
            .filter(|&y| !open || pixel(y - d) < 0.33)
            .map(|y| (pixel(y + d) - pixel(y - d), y))
            .max_by(|a, b| a.0.total_cmp(&b.0))
        else {
            continue;
        };
        // A defocused transition may be several pixels wide. A second,
        // brighter step after a flat shoulder is not part of the holder.
        let ramp = edge >= 3 * d
            && pixel(edge - 3 * d) < 0.12
            && pixel(edge - d) < 0.5
            && pixel(edge - 2 * d) > pixel(edge - 3 * d)
            && pixel(edge - d) > pixel(edge - 2 * d);
        if strength > 0.10 && (pixel(edge - d) < 0.33 || ramp) {
            halves[usize::from(x >= w / 2)].push((x as f64, edge as f64 + 0.5));
        }
    }
    // A very narrow holder can be only one antialiased pixel wide.
    // Never assume a rail where the scan starts inside the exposure.
    if rim >= 20 {
        return Some(Rail {
            depth: 2.,
            slope: 0.,
            support: rim as f64 / 48.,
        });
    }
    if halves.iter().any(|side| side.len() < 10) {
        return None;
    }
    // Median points on either side keep a few dust spots out of the fit.
    let delta = |axis: fn(&(f64, f64)) -> f64| {
        crate::median(halves[1].iter().map(axis).collect())
            - crate::median(halves[0].iter().map(axis).collect())
    };
    let slope = delta(|p| p.1) / delta(|p| p.0);
    if slope.abs() > 0.045 {
        return None;
    }
    let offsets: Vec<_> = halves
        .iter()
        .flatten()
        .map(|(x, y)| y - slope * (x - w as f64 / 2.0))
        .collect();
    let depth = crate::median(offsets.clone());
    let inliers = offsets
        .iter()
        .filter(|&&d| (d - depth).abs() <= 2.0_f64.max(h as f64 * 0.008))
        .count();
    (inliers >= if shadow { 36 } else { 30 }).then_some(Rail {
        depth,
        slope,
        support: inliers as f64 / 48.0,
    })
}

#[derive(Clone, Copy)]
struct GapEdge {
    x: usize,
    base: f64,
    score: f64,
}

#[derive(Clone, Copy, PartialEq)]
enum GapRegion {
    Full,
    Uneven,
    Middle,
}

// Look for flat clear film outside, then a drop into the exposure. Clipping
// each response lets a faint continuous line beat isolated scene detail.
fn strip_gaps(image: &WorkingImage, right: bool, rail: f64, region: GapRegion) -> Vec<GapEdge> {
    let (w, h) = (image.width, image.height);
    let d = 3.max((h as f64 * 0.006).round_ties_even() as usize);
    let middle = region == GapRegion::Middle;
    let margin = if middle { h / 4 } else { h / 11 };
    let ys = (margin..h - margin).step_by((h / 96).max(1));
    let n = ys.len() as f64;
    // When the gap drifts by more than two sampling radii, scoring
    // vertical columns can split a single sloped edge into two peaks.
    let turns = rail.abs() * h as f64 > (2 * d) as f64;
    let at = |x: usize, y: usize| {
        let x = if right { w - 1 - x } else { x };
        let shift = if turns {
            (rail * (y as f64 - h as f64 / 2.)).round_ties_even() as isize
        } else {
            0
        };
        image.px(x.saturating_add_signed(shift).min(w - 1), y)
    };
    let mut peaks = Vec::new();
    // At the end of a roll the far gap can be close to the scan edge.
    // Keep at least three sample radii of visible film on either side.
    for p in (3 * d + 1).max(w / 40)..w * 41 / 100 {
        let base = ys.clone().map(|y| at(p - 2 * d, y)).sum::<f64>() / n;
        if base < 0.42 {
            continue;
        }
        let (mut spread, mut drift) = (0.0, 0.0);
        for y in ys.clone() {
            let outer = at(p - 2 * d, y);
            spread += (outer - base).abs();
            drift += (at(p - 3 * d, y) - outer).abs();
        }
        let shaded = spread > 0.022 * n || drift > 0.021 * n;
        if shaded && (region != GapRegion::Uneven || spread > 0.075 * n || drift > 0.023 * n) {
            continue;
        }
        let (mut wide, mut fine, mut support) = (0.0, 0.0, 0);
        for y in ys.clone() {
            let step = at(p - d - 1, y) + at(p - d, y) - at(p + d - 1, y) - at(p + d, y);
            wide += clamp(step / 0.05, -1.0, 1.0);
            support += usize::from(step > 0.003);
            fine += clamp((at(p - 1, y) - at(p, y)) / 0.018, -1.0, 1.0);
        }
        let score = (0.78 * wide + 0.22 * fine) / n;
        // Nearly transparent picture detail can differ from clear film
        // by just one JPEG level. Require a flat base and a long step.
        let faint =
            score > 0.09 && spread < 0.005 * n && drift < 0.003 * n && support as f64 >= 0.6 * n;
        // A perforated or vignetted strip can have uneven illumination.
        // Its bright part must still agree with the opposite gap.
        if shaded && (score < 0.68 || (support as f64) < 0.85 * n) {
            continue;
        }
        if score > 0.115 || faint || (middle && score > 0.035) {
            let base = if shaded {
                percentile(
                    &ys.clone().map(|y| at(p - 2 * d, y)).collect::<Vec<_>>(),
                    0.8,
                )
            } else {
                base
            };
            peaks.push(GapEdge {
                x: if right { w - p } else { p },
                base,
                score,
            });
        }
    }
    peaks.sort_by(|a, b| b.score.total_cmp(&a.score).then(b.x.cmp(&a.x)));
    let mut chosen: Vec<GapEdge> = Vec::new();
    for peak in peaks {
        if chosen.iter().all(|other| peak.x.abs_diff(other.x) >= 2 * d) {
            chosen.push(peak);
        }
    }
    chosen
}

// Light leaks and vignetting can obscure both ends of a gap. For a fit
// using only its middle half, distinguish a localized density step from
// a smooth gradient in at least three quarters of that half.
fn middle_step(image: &WorkingImage, edge: GapEdge, right: bool) -> bool {
    let h = image.height;
    let d = (h as f64 / 136.).round() as usize;
    let rows = h / 4..h - h / 4;
    let n = rows.len();
    let mut support = [0.; 4];
    for (i, y) in rows.enumerate() {
        let avg = |x: usize| (x..x + d).map(|p| image.px(p, y)).sum::<f64>() * 255. / d as f64;
        let x = edge.x;
        let near = avg(x - d) - avg(x);
        let wide = avg(x - 2 * d) - avg(x + d);
        let sign = if right { -1. } else { 1. };
        support[4 * i / n] += clamp(sign * (1.5 * near - 0.5 * wide), -2., 2.) * 4. / n as f64;
    }
    support.iter().sum::<f64>() >= 1.0
        && support.iter().filter(|&&s| s > 0.1).count() >= 3
        && support.iter().all(|&s| s >= -0.18)
}

fn shaded_pair(
    image: &WorkingImage,
    rail: f64,
    height: f64,
    region: GapRegion,
) -> Option<(f64, GapEdge, GapEdge)> {
    let mut pair = None;
    let rights = strip_gaps(image, true, rail, region);
    for l in strip_gaps(image, false, rail, region) {
        for &r in &rights {
            let (mut left, mut right) = (l, r);
            let error = ((right.x - left.x) as f64 / height - 1.).abs();
            // Varying clear film requires two strong steps over the full
            // height. The middle-only fit is for a single faint side.
            let weak = left.score.min(right.score);
            let supported = if region == GapRegion::Uneven {
                weak >= 0.85
            } else {
                left.score.max(right.score) >= 0.60 && weak <= 0.40
            };
            if error > 0.012
                || left.base.min(right.base) < 0.85
                || (left.base - right.base).abs() > 0.03
                || !supported
                || !middle_step(image, left, false)
                || !middle_step(image, right, true)
            {
                continue;
            }
            if pair.is_some() {
                return None;
            }
            // The weak side can lean relative to the holder. Reserve
            // enough room at its two ends which were obscured by glare.
            let reserve = if region == GapRegion::Middle {
                image.height / 125
            } else {
                0
            };
            if left.score < right.score {
                left.x += reserve;
            } else {
                right.x -= reserve;
            }
            pair = Some(((left.score + right.score) / 2. - 5. * error, left, right));
        }
    }
    pair
}

// A near-transparent negative may have a step of less than one gray level.
// Integrate along the tilt of the holder, then compare adjacent and wider
// windows. A linear illumination gradient cancels in the second comparison.
fn faded_gaps(image: &WorkingImage, right: bool, rail: f64) -> Vec<GapEdge> {
    let (w, h) = (image.width, image.height);
    let d = (h as f64 / 136.).round() as usize;
    let rows = h / 10..h - h / 10;
    let n = rows.len() as f64;
    let limit = w * 36 / 100;
    let offsets: Vec<_> = rows
        .map(|y| {
            let shift = (rail * (y as f64 - h as f64 / 2.)).round_ties_even() as isize;
            (y * w + if right { w - 1 } else { 0 }).saturating_add_signed(shift)
        })
        .collect();
    let pixel =
        |offset: usize, x: usize| image.luma[if right { offset - x } else { offset + x }] * 255.;
    // Preselect possible steps cheaply before computing the noise per row.
    let mut profile = vec![0.; limit + 2 * d];
    for &offset in &offsets {
        for (x, sum) in profile.iter_mut().enumerate().skip(w / 20 - 2 * d) {
            *sum += pixel(offset, x) / n;
        }
    }
    let mean = |p: usize| profile[p..p + d].iter().sum::<f64>() / d as f64;
    let mut hits = Vec::new();
    for p in w / 20..limit {
        if !(0.14..1.8).contains(&(mean(p - d) - mean(p))) || mean(p - 2 * d) < 120. {
            continue;
        }
        let mut quarters = [0.; 4];
        let (mut sum, mut energy, mut local, mut wide, mut base, mut base_sq) =
            (0., 0., 0., 0., 0., 0.);
        for (i, &offset) in offsets.iter().enumerate() {
            let avg =
                |start: usize| (start..start + d).map(|x| pixel(offset, x)).sum::<f64>() / d as f64;
            let outside = avg(p - 2 * d);
            let a = avg(p - d) - avg(p);
            let b = outside - avg(p + d);
            let step = clamp(a, -3., 3.);
            sum += step;
            energy += step * step;
            quarters[4 * i / offsets.len()] += step * 4. / n;
            local += clamp(1.5 * a - 0.5 * b, -2., 2.);
            wide += clamp(b, -3., 3.);
            base += outside;
            base_sq += outside * outside;
        }
        base /= n;
        let mu = sum / n;
        let noise = (energy / n - mu * mu).max(0.65 * 0.65).sqrt();
        let score = mu * n.sqrt() / noise;
        if mu >= 0.145
            && local >= 0.14 * n
            && wide >= -0.10 * n
            && score >= 3.65
            && base_sq / n - base * base <= 2.2 * 2.2
            && quarters.iter().all(|&q| q >= -0.04)
            && quarters.iter().filter(|&&q| q > 0.06).count() >= 3
        {
            hits.push(GapEdge {
                x: if right { w - p } else { p },
                base: base / 255.,
                score,
            });
        }
    }
    hits.sort_by(|a, b| b.score.total_cmp(&a.score));
    let mut peaks: Vec<GapEdge> = Vec::new();
    for hit in hits {
        if peaks.iter().all(|e| e.x.abs_diff(hit.x) > 2 * d) {
            peaks.push(hit);
        }
    }
    peaks
}

fn faded_pair(image: &WorkingImage, rail: f64, height: f64) -> Option<(f64, GapEdge, GapEdge)> {
    let mut pair = None;
    let right = faded_gaps(image, true, rail);
    for left in faded_gaps(image, false, rail) {
        for &r in &right {
            let error = ((r.x - left.x) as f64 / height - 1.).abs();
            if left.score.max(r.score) < 6.
                || (left.base - r.base).abs() > 2.2 / 255.
                || error > 0.012
            {
                continue;
            }
            if pair.is_some() {
                return None;
            }
            let limit = |e: GapEdge| GapEdge {
                score: (e.score / 12.).min(0.75),
                ..e
            };
            let (l, r) = (limit(left), limit(r));
            pair = Some(((l.score + r.score) / 2. - 5. * error, l, r));
        }
    }
    pair
}

struct GapFit {
    slope: f64,
    clean: bool,
}

// Match the actual film tilt even when the rails themselves are level.
fn gap_slope(image: &WorkingImage, x: usize, direction: f64) -> Option<GapFit> {
    let h = image.height;
    let radius = 4.max(h / 80);
    let points: Vec<_> = (h / 10..h - h / 10)
        .step_by((h / 80).max(1))
        .filter_map(|y| {
            let (strength, p) = (x - radius..=x + radius)
                .map(|i| ((image.px(i - 1, y) - image.px(i, y)) * direction, i))
                .max_by(|a, b| a.0.total_cmp(&b.0))?;
            (strength > 0.016).then_some((y as f64, p as f64))
        })
        .collect();
    if points.len() < 28 {
        return None;
    }
    let n = points.len() as f64;
    let cy = points.iter().map(|p| p.0).sum::<f64>() / n;
    // A diagonal scene edge meeting a nearly blank gate can give a
    // persuasive fit confined to one end. Do not extrapolate it.
    if (cy / h as f64 - 0.5).abs() > 0.18 {
        return None;
    }
    let cx = points.iter().map(|p| p.1).sum::<f64>() / n;
    let slope = points.iter().map(|(y, x)| (y - cy) * (x - cx)).sum::<f64>()
        / points.iter().map(|(y, _)| (y - cy).powi(2)).sum::<f64>();
    let residuals = points
        .iter()
        .map(|(y, x)| (x - cx - slope * (y - cy)).abs());
    let inliers = residuals.clone().filter(|&r| r <= 2.).count();
    let clean = inliers >= 56 && residuals.sum::<f64>() / n < 0.5;
    (4 * inliers >= 3 * points.len()).then_some(GapFit { slope, clean })
}

// A strong detail immediately inside a faint exposure can displace both
// the tilt fit and the later square trim. Use the first sustained density
// change from clear film, and only protect it if detail grows behind it.
struct DetailGap {
    right: bool,
    slope: f64,
    inset: usize,
}

fn detail_gap(image: &WorkingImage, left: usize, right: usize, flip: bool) -> Option<DetailGap> {
    let (w, h) = (image.width, image.height);
    let radius = h / 80;
    if h < 400 || left < 3 * radius || w - right < 3 * radius || right - left < h / 2 {
        return None;
    }
    let edge = if flip { w - right } else { left };
    let other = if flip { w - left } else { right };
    let sample = |x: usize, y: usize| {
        let x = if flip { w - 1 - x } else { x };
        (y - 2..=y + 2).map(|p| image.px(x, p)).sum::<f64>() / 5.
    };
    let rows = (12..112).map(|i| h * i / 124);
    let dy = |y: usize| y as f64 + 0.5 - h as f64 / 2.;
    let mut points = Vec::with_capacity(100);
    let mut bases = [0.; 100];
    for (i, y) in rows.clone().enumerate() {
        let clear = std::array::from_fn::<_, 5, _>(|k| sample(edge - radius - 4 + k, y));
        let base = mean(&clear);
        bases[i] = base;
        if base < 0.42
            || clear.iter().map(|v| (v - base).powi(2)).sum::<f64>() > 5. * 0.012_f64.powi(2)
        {
            continue;
        }
        let mut a = clear[4];
        let mut b = sample(edge - radius + 1, y);
        for x in edge - radius + 1..=edge + radius {
            let c = sample(x + 1, y);
            if b < base - 0.028 && c < base - 0.028 {
                // Integrate the partial pixel on either side of the step.
                let offset = (b - c + a - base) / (base - c);
                points.push((dy(y), x as f64 - edge as f64 + offset));
                break;
            }
            (a, b) = (b, c);
        }
    }
    if points.len() < 56 {
        return None;
    }
    let base = mean(&bases);
    if bases.iter().map(|b| (b - base).powi(2)).sum::<f64>() > 100. * 0.012_f64.powi(2) {
        return None;
    }
    let fit = |p: &[(f64, f64)]| {
        let n = p.len() as f64;
        let y = p.iter().map(|p| p.0).sum::<f64>() / n;
        let x = p.iter().map(|p| p.1).sum::<f64>() / n;
        let variance = p.iter().map(|p| (p.0 - y).powi(2)).sum::<f64>() / n;
        let slope = p.iter().map(|p| (p.0 - y) * (p.1 - x)).sum::<f64>() / (n * variance);
        (x - slope * y, slope, y, variance)
    };
    let (center, slope, _, _) = fit(&points);
    points.retain(|&(y, x)| (x - center - slope * y).abs() <= 1.25);
    if points.len() < 56 {
        return None;
    }
    let (center, slope, y, var) = fit(&points);
    if center.abs() > 1.5
        || slope.abs() > 0.02
        || y.abs() > 0.1 * h as f64
        || var.sqrt() < 0.125 * h as f64
        || points
            .iter()
            .filter(|&&(y, x)| (x - center - slope * y).abs() > 0.55)
            .count()
            * 10
            > points.len()
    {
        return None;
    }
    let contrast = |d: usize, opposite: bool| {
        let mut last = None;
        let mut total = 0.;
        for y in rows.clone() {
            let x = if opposite {
                (other - 1 - d) as f64
            } else {
                (edge + d) as f64 + center
            };
            let value = sample((x + dy(y) * slope).round_ties_even() as usize, y);
            if let Some(v) = last {
                total += f64::abs(v - value);
            }
            last = Some(value);
        }
        total
    };
    let peak = |from, to, other| (from..=to).map(|d| contrast(d, other)).fold(0., f64::max);
    let detail = peak(3, h / 100, false);
    if detail < 3.5 || detail < 1.65 * peak(0, 2, false) || detail < 3. * peak(0, h / 100, true) {
        return None;
    }
    Some(DetailGap {
        right: flip,
        slope: if flip { -slope } else { slope },
        inset: (center + 0.25).ceil().max(0.) as usize,
    })
}

fn square_detail(image: &WorkingImage, left: usize, right: usize) -> Option<DetailGap> {
    detail_gap(image, left, right, false).or_else(|| detail_gap(image, left, right, true))
}

// Two exposures can be separated by only a few pixels. With an established
// gap on one side, look for a bright ridge on the other. The projected
// width only limits the search. Both sides of the ridge need pixel support.
fn narrow_gap(
    image: &WorkingImage,
    other: GapEdge,
    height: f64,
    rail: f64,
    dir: i32,
) -> Option<GapEdge> {
    let (w, h) = (image.width, image.height);
    if other.score < 0.45 {
        return None;
    }
    let expected = other.x as i32 - dir * height.round() as i32;
    let radius = (height * 0.022) as i32;
    let slope = (gap_slope(image, other.x, -f64::from(dir)).map_or(rail, |s| s.slope) + rail) / 2.;
    let mut best: Option<GapEdge> = None;
    for x in expected - radius..=expected + radius {
        if x < (w / 20) as i32 || x > (w - w / 20) as i32 {
            continue;
        }
        let (mut rise, mut drop, mut near) = (0, 0, 0);
        let mut sum = 0.;
        let mut matched = 0.;
        let mut step = 0.;
        for i in 0..64 {
            let y = h * (i + 8) / 80;
            let p = x + (slope * (y as f64 - h as f64 / 2.)).round() as i32 - i32::from(dir < 0);
            let at = |d: i32| image.px((p + dir * d).clamp(0, w as i32 - 1) as usize, y);
            let crest = at(-1).max(at(-2));
            sum += crest;
            if (crest - other.base).abs() <= 0.085 {
                matched += crest;
                near += 1;
                rise += usize::from(crest - at(-7) > 0.035);
                drop += usize::from(crest - at(2) > 0.021);
                step += clamp((at(-1) - at(0)) / 0.04, -1., 1.);
            }
        }
        if near < 42 || rise < 16 || drop < 16 {
            continue;
        }
        // Use the entire ridge for the gate above, then estimate film
        // density on the supported samples only. Dust lowers the mean.
        let base = matched / near as f64;
        if (sum / 64. - other.base).abs() > 0.055
            && (near < 48 || (base - other.base).abs() > 0.025)
        {
            continue;
        }
        let score = (0.25 * (rise + drop) as f64 + 0.25 * near as f64 + 0.25 * step) / 64.;
        if best.is_none_or(|b| score > b.score) {
            best = Some(GapEdge {
                x: x as usize,
                base,
                score,
            });
        }
    }
    best
}

// A damaged end of a strip can show both bare backlight and opaque
// material on the same side. Check the measured and projected gap.
fn damaged_end(image: &WorkingImage, frame: Candidate) -> bool {
    let (w, h) = (frame.right - frame.left, frame.bottom - frame.top);
    if w * 10 < 9 * h || w * 10 > 14 * h || h * 100 < image.height * 78 {
        return false;
    }
    [
        frame.left.checked_sub(w / 40),
        Some(frame.right + w / 40),
        frame.right.checked_sub(h + h / 40),
        Some(frame.left + h + h / 40),
    ]
    .into_iter()
    .flatten()
    .filter(|&x| x < image.width)
    .any(|x| {
        let (mut black, mut white) = (0, 0);
        for i in 2..39 {
            let v = image.px(x, frame.top + h * i / 40);
            black += usize::from(v < 0.11);
            white += usize::from(v > 0.8);
        }
        black >= 8 && white >= 6
    })
}

// A scan may stop in clear film before the black holder comes into view.
// The clear base must span the edge. Locate a repeated drop into the
// picture, compensating for the independently measured side slopes.
fn unmasked_edge(
    image: &WorkingImage,
    bottom: bool,
    l: GapEdge,
    r: GapEdge,
    slope: f64,
) -> Option<Rail> {
    let (w, h) = (image.width, image.height);
    let mut steps = Vec::new();
    let mut clear = [0; 4];
    for i in 3..67 {
        let x = l.x + i * (r.x - l.x) / 69;
        let at = |d| image.px(x, if bottom { h - 1 - d } else { d });
        let base = at(0);
        if (base - (l.base + r.base) * 0.5).abs() > 0.034 {
            continue;
        }
        clear[(i - 3) / 16] += 1;
        if let Some(depth) =
            (1..=h / 32).find(|&d| at(d) < base - 0.014 && at(d + 1) < base - 0.014)
        {
            let delta = slope * (x as f64 - w as f64 / 2.);
            steps.push(depth as f64 + if bottom { -delta } else { delta });
        }
    }
    // A diagonal cut can leave three quarters of the strip clear and
    // still start inside the exposure at one corner.
    if clear.iter().any(|&count| count < 12) || steps.len() < 18 {
        return None;
    }
    let depth = crate::median(steps.clone());
    let aligned: Vec<_> = steps
        .into_iter()
        .filter(|d| (d - depth).abs() <= 2.5)
        .collect();
    if aligned.len() < 18 {
        return None;
    }
    Some(Rail {
        depth: percentile(&aligned, 0.9),
        slope: if bottom { slope } else { -slope },
        support: aligned.len() as f64 / 64.,
    })
}

// This cheap screen only selects the search. Accept a perforated square
// only after checking the exact pitch and inner tips on both sides.
fn bright_at_both_ends(image: &WorkingImage) -> bool {
    let (w, h) = (image.width, image.height);
    [false, true].into_iter().all(|bottom| {
        (0..h / 12).step_by(2).any(|d| {
            let y = if bottom { h - 1 - d } else { d };
            (0..64)
                .filter(|i| image.px(w * (i + 4) / 72, y) >= 0.95)
                .count()
                >= 10
        })
    })
}

fn strip_square(image: &WorkingImage, limit: f64) -> Option<DetectionEvaluation> {
    let (w, h) = (image.width, image.height);
    if h < 180 || w * 10 < 12 * h || w * 10 > 19 * h {
        return None;
    }
    let dark_end = |x| (4..=28).filter(|i| image.px(x, h * i / 32) < 0.2).count() >= 20;
    let open = !dark_end(1) && !dark_end(w - 2);
    let top_rail = strip_rail(image, false, open);
    let bottom_rail = strip_rail(image, true, open);
    let blank = Rail {
        depth: 0.,
        slope: 0.,
        support: 0.,
    };
    let mut a = top_rail.unwrap_or(blank);
    let mut b = bottom_rail.unwrap_or(blank);
    let missing = top_rail.is_none() || bottom_rail.is_none();
    let no_holder = a.depth <= 2. && b.depth <= 2.;
    let punched = (missing || no_holder) && bright_at_both_ends(image);
    if !punched && (no_holder || (open && missing)) {
        return None;
    }
    let height = h as f64 - a.depth - b.depth;
    let thin = a.depth <= 2. || b.depth <= 2.;
    if (a.slope + b.slope).abs() > 0.03 {
        return None;
    }

    let mut pairs = Vec::new();
    let rail = (b.slope - a.slope) / 2.0;
    let region = if punched {
        GapRegion::Uneven
    } else {
        GapRegion::Full
    };
    let mut lefts = strip_gaps(image, false, rail, region);
    let mut rights = strip_gaps(image, true, rail, region);
    if let Some(&right) = rights.first() {
        if lefts.first().is_none_or(|l| l.base < right.base - 0.05) {
            lefts.extend(narrow_gap(image, right, height, rail, 1));
        }
    }
    if let Some(&left) = lefts.first() {
        if rights.first().is_none_or(|r| r.base < left.base - 0.05) {
            rights.extend(narrow_gap(image, left, height, rail, -1));
        }
    }
    for &left in &lefts {
        for &right in &rights {
            if right.x <= left.x {
                continue;
            }
            let error = ((right.x - left.x) as f64 / height - 1.0).abs();
            let near_end = [left.x, w - right.x]
                .iter()
                .any(|&p| p < w / 20 || p >= w * 36 / 100);
            if near_end
                && ((missing && !punched) || left.score.min(right.score) < 0.65 || error > 0.022)
            {
                continue;
            }
            // With adjacent exposures at both ends, require strong evidence
            // on both sides. A scene line alone cannot define the gap.
            if open && (left.score.min(right.score) < 0.48 || error > 0.022) {
                continue;
            }
            let strength = (left.score + right.score) / 2.0 - 5.0 * error;
            let tolerance = if thin { 0.022 } else { 0.036 };
            if error < tolerance && (left.base - right.base).abs() < 0.05 && strength > 0.18 {
                pairs.push((strength, left, right));
            }
        }
    }
    // Reserve the low-contrast pass for two reliable rails with a dark end.
    // Both vertical gaps must independently survive the density tests.
    if pairs.is_empty()
        && !open
        && !thin
        && h >= 360
        && a.support.min(b.support) >= 0.85
        && (a.slope + b.slope).abs() < 0.02
    {
        pairs.extend(
            faded_pair(image, rail, height)
                .or_else(|| shaded_pair(image, rail, height, GapRegion::Uneven))
                .or_else(|| shaded_pair(image, rail, height, GapRegion::Middle)),
        );
    }
    pairs.sort_by(|a, b| b.0.total_cmp(&a.0));
    let &(score, l, r) = pairs.first()?;
    if pairs.len() > 1 && score - pairs[1].0 < 0.08 {
        return None;
    }
    let left = l.x;
    let right = r.x;
    let slope = match (gap_slope(image, left, 1.), gap_slope(image, right, -1.)) {
        (Some(l), Some(r)) if (l.slope - r.slope).abs() <= 0.012 => (l.slope + r.slope) / 2.,
        (Some(l), Some(r)) if l.clean != r.clean => {
            if l.clean {
                l.slope
            } else {
                r.slope
            }
        }
        (Some(l), Some(r)) => crate::median(vec![l.slope, r.slope, rail]),
        (Some(s), None) | (None, Some(s)) => (rail + 2. * s.slope) / 3.,
        _ => rail,
    };
    let slope = if !open && !thin {
        square_detail(image, left, right)
            .filter(|gap| (gap.slope - slope).abs() <= 0.01)
            .map_or(slope, |gap| gap.slope)
    } else {
        slope
    };
    let angle = (slope.atan().to_degrees() * 100.0).round() / 100.0;
    if angle.abs() > (limit.abs() + 0.1).min(2.5) {
        return None;
    }
    let angle = clamp(angle, -limit.abs(), limit.abs());
    let slope = angle.to_radians().tan();
    // Two vertical scene lines can mimic a square in a 35mm exposure.
    // If a second pair of brighter gaps brackets the square at full-frame
    // spacing, dispute it. Auto must then verify the four 35mm edges.
    let brighter = (l.base + r.base) / 2. + 0.03;
    let enclosing = lefts.iter().any(|outer_l| {
        outer_l.x + w / 20 < left
            && outer_l.score >= 0.6
            && outer_l.base > brighter
            && rights.iter().any(|outer_r| {
                outer_r.x > right + w / 20
                    && outer_r.score >= 0.6
                    && outer_r.base > brighter
                    && (outer_l.base - outer_r.base).abs() < 0.05
                    && (1.35..=1.55).contains(&((outer_r.x - outer_l.x) as f64 / height))
            })
    });
    let mut boundary_valid = !enclosing;
    if missing && !punched {
        let bottom = bottom_rail.is_none();
        if let Some(edge) = unmasked_edge(image, bottom, l, r, slope) {
            if bottom {
                b = edge;
            } else {
                a = edge;
            }
        } else {
            // Both vertical gaps identify a square. Do not let a later
            // format sweep absorb a neighbour if another side is cut off.
            boundary_valid = false;
        }
    }
    // Both corners must clear the holder after the image is straightened.
    let depth = |edge: Rail, turn: f64| {
        let offset = |x: usize| (edge.slope + turn) * (x as f64 - w as f64 / 2.);
        ((edge.depth + offset(left).max(offset(right))).ceil() as usize).max(1)
    };
    let top = depth(a, slope);
    let bottom = h - depth(b, -slope);
    let texture = texture_score(
        image,
        left,
        top,
        right,
        bottom,
        &mut [0.0; MAX_TEXTURE_SAMPLES],
    );
    if texture < 0.05 {
        return None;
    }
    let preset = format_preset("6x6");
    let aspect = aspect_score_for_ratios(right - left, bottom - top, preset.ratios);
    let area = (right - left) as f64 * (bottom - top) as f64 / (w * h) as f64;
    let center = center_score(left, top, right, bottom, w, h);
    let support = (l.score + r.score + a.support + b.support) / 4.0;
    let best = Candidate {
        left,
        top,
        right,
        bottom,
        angle_degrees: angle,
        confidence: 0.35 * aspect + 0.30 * support + 0.20 * score + 0.15 * center,
        edge_score: (l.score + r.score) / 2.0,
        aspect_score: aspect,
        center_score: center,
        area_score: area_score_for_target(area, preset.area),
        texture_score: texture,
        symmetry_score: symmetry_score(left, top, right, bottom, w, h),
        inside_outside_score: inside_outside_score(image, left, top, right, bottom),
        edge_support_score: support,
        edge_continuity_score: l.score.min(r.score),
        stability_score: 0.0,
        boundary_valid,
    };
    let holes = square_perforations(image, best);
    if punched && holes.iter().any(Option::is_none) {
        return None;
    }
    if holes[0].is_some() != holes[1].is_some() {
        return None;
    }
    Some(DetectionEvaluation {
        best,
        candidate_count: pairs.len(),
        top_candidates: vec![best],
        evaluated_angle_count: 1,
    })
}
// A perforated square has about twelve holes across the exposure, rather
// than the seven or eight typical of a 35mm frame. Measure the innermost
// tips after straightening, allowing for partial holes at the corners.
fn square_perforations(image: &WorkingImage, frame: Candidate) -> [Option<usize>; 2] {
    let width = frame.right - frame.left;
    let height = frame.bottom - frame.top;
    if width < 180 || width.abs_diff(height) * 100 > height * 4 {
        return [None, None];
    }
    // A small tear can remain bright beyond the measured tip. Keep
    // approximately 0.75% of the exposure width in larger previews.
    let reserve = width.div_ceil(135).max(4);
    let sample = rotated_sampler(image, frame.angle_degrees);
    let mut bounds = [false, true].map(|bottom| {
        let mut valid = 0;
        let mut last = 0;
        let mut tips: Vec<(usize, usize)> = Vec::new();
        let mut bright = vec![false; width];
        let start = if bottom {
            image.height - frame.bottom
        } else {
            frame.top
        };
        for depth in start.saturating_sub(width / 30)..(start + width / 13).min(image.height) {
            let y = if bottom {
                image.height - 1 - depth
            } else {
                depth
            };
            for (x, pixel) in bright.iter_mut().enumerate() {
                *pixel = sample(frame.left + x, y) >= 0.95;
            }
            let runs = bright_runs(&bright);
            let pitch = width as f64 / 12.;
            let spaced = runs
                .windows(2)
                .filter(|pair| {
                    let gap = (pair[1].0 - pair[0].0) as f64;
                    let size = pair[0].1 as f64;
                    (gap / pitch - 1.).abs() < 0.13 && (0.20..0.70).contains(&(size / pitch))
                })
                .count();
            if spaced >= 8 {
                valid += 1;
                tips = runs;
            } else if !tips.is_empty() {
                // Follow even a narrow tear into the image, but only
                // while it stays connected to a verified hole.
                tips = runs
                    .into_iter()
                    .filter(|&(x, n)| {
                        n >= (width / 160).max(2)
                            && n <= width / 16
                            && tips.iter().any(|&(p, m)| x < p + m && p < x + n)
                    })
                    .collect();
            }
            if !tips.is_empty() {
                last = depth;
            }
        }
        if valid < 3 || last + 8 >= image.height {
            return None;
        }
        // A perforation can scatter light into a soft halo past the white
        // tip. Require a gentle falloff that levels out across the width of
        // a real hole. A bright point or a sharp scene edge is insufficient.
        let at = |x: usize, d: usize| {
            sample(
                frame.left + x,
                if bottom { image.height - 1 - d } else { d },
            )
        };
        for (x, pixel) in bright.iter_mut().enumerate() {
            *pixel = at(x, last.saturating_sub(2)) >= 0.95;
        }
        let radius = width / 40;
        let halo = bright_runs(&bright).into_iter().any(|(x, n)| {
            let p = x + n / 2;
            if n < width / 80 || n > width / 16 || p < radius || p + radius >= width {
                return false;
            }
            let support = (p - radius..=p + radius)
                .filter(|&x| {
                    let a = at(x, last + 2);
                    let b = at(x, last + 7);
                    a > 0.50 && a - b > 0.085 && a - b < 0.27 && (at(x, last + 8) - b).abs() < 0.045
                })
                .count();
            4 * support >= 3 * (2 * radius + 1)
        });
        Some(last + reserve + if halo { 4 } else { 0 })
    });
    // At the scan limit a row can be trimmed to the very tips of the
    // holes. Accept those only when the complete opposite row confirms
    // the pitch AND the position of at least eight individual holes.
    if let [Some(_), None] | [None, Some(_)] = bounds {
        let bottom = bounds[1].is_none();
        let start = if bottom {
            image.height - frame.bottom
        } else {
            frame.top
        };
        let other = bounds[usize::from(!bottom)].unwrap();
        if start <= width / 40 && other >= width / 30 {
            let runs = |lower: bool, d: usize| {
                let y = if lower { image.height - 1 - d } else { d };
                bright_runs(
                    &(frame.left..frame.right)
                        .map(|x| sample(x, y) >= 0.95)
                        .collect::<Vec<_>>(),
                )
            };
            let pitch = width as f64 / 12.;
            let opposite = runs(!bottom, other.saturating_sub(reserve + width / 48))
                .into_iter()
                .filter(|&(_, n)| (0.20..0.70).contains(&(n as f64 / pitch)))
                .map(|(x, n)| x + n / 2)
                .collect::<Vec<_>>();
            let matches = |x: usize, p: usize| (x.abs_diff(p) as f64) < 0.13 * pitch;
            let tips = runs(bottom, 0)
                .into_iter()
                .filter(|&(_, n)| (0.12..0.65).contains(&(n as f64 / pitch)))
                .map(|(x, n)| x + n / 2)
                .collect::<Vec<_>>();
            let confirmed = opposite
                .iter()
                .filter(|&&p| tips.iter().any(|&x| matches(x, p)))
                .count();
            if confirmed >= 8 {
                let mut last = 0;
                for d in 1..=width / 36 {
                    if runs(bottom, d)
                        .iter()
                        .any(|&(x, n)| n >= 2 && opposite.iter().any(|&p| matches(x + n / 2, p)))
                    {
                        last = d;
                    }
                }
                if last < width / 36 {
                    bounds[usize::from(bottom)] = Some(last.max(start) + reserve + 2);
                }
            }
        }
    }
    bounds
}

// A row of windows can trigger the general periodic-pattern test. For a
// single, thin band on an independently verified square, check whether
// the supposed holes actually transmit more light than the clear gaps.
fn repeating_scene_detail(
    image: &WorkingImage,
    frame: Candidate,
    bands: &[PerforationBand],
) -> bool {
    let [band] = bands else {
        return false;
    };
    let width = frame.right - frame.left;
    if band.thickness() as f64 >= 0.35 * band.pitch
        || (!band.vertical && (12. * band.pitch / width as f64 - 1.).abs() < 0.13)
    {
        return false;
    }
    let sample = rotated_sampler(image, frame.angle_degrees);
    let offset = (width / 70).max(3);
    let clear = |x| {
        crate::median(
            (1..32)
                .map(|i| sample(x, frame.top + i * (frame.bottom - frame.top) / 32))
                .collect(),
        )
    };
    let base = clear(frame.left.saturating_sub(offset)).min(clear(frame.right + offset));
    if base < 0.42 {
        return false;
    }
    let (a, b) = if band.vertical {
        (frame.top, frame.bottom)
    } else {
        (frame.left, frame.right)
    };
    let light = (a..b)
        .map(|p| {
            (band.start..=band.end)
                .map(|q| {
                    if band.vertical {
                        image.px(q, p)
                    } else {
                        image.px(p, q)
                    }
                })
                .fold(0., f64::max)
        })
        .collect::<Vec<_>>();
    percentile(&light, 0.90) < (base + 0.02).min(0.94)
}

fn checked_square(photo: &PhotoContext, limit: f64) -> Option<DetectionEvaluation> {
    if photo.prior.is_some() {
        return None;
    }
    let mut result = strip_square(photo.image, limit)?;
    let mut safe = result.best;
    if candidate_contains_perforations(safe, &photo.bands)
        && !repeating_scene_detail(photo.image, safe, &photo.bands)
    {
        if let [Some(top), Some(bottom)] = square_perforations(photo.image, safe) {
            safe.top = top;
            safe.bottom = photo.image.height - bottom;
        }
        // The two gaps identify a square. An unresolved row within it
        // must not send Auto looking for a narrower frame in the scene.
        if candidate_contains_perforations(safe, &photo.bands) {
            result.best.boundary_valid = false;
            result.top_candidates[0] = result.best;
        }
    }
    Some(result)
}
