// Nearly level 3:2 scans leave a band of clear film on all four sides. Fit
// the signed steps directly in that band. If any edge is missing or
// inconsistent, use the normal format/angle sweep.
const GATE_RAYS: usize = 72;

// A close scan may have only a few perforation tips at a single edge.
// Five evenly spaced tips can disprove a full gate, but never supply a
// missing boundary. Use the center of each run as the tips taper off.
fn tip_pitches(image: &WorkingImage, bottom: bool, h: usize) -> Vec<f64> {
    let mut pitches = Vec::new();
    let lit: Vec<bool> = (0..image.width)
        .map(|x| {
            (0..image.height / 16)
                .any(|d| image.px(x, if bottom { image.height - 1 - d } else { d }) >= 0.85)
        })
        .collect();
    let runs: Vec<_> = bright_runs(&lit)
        .into_iter()
        .filter(|&(_, len)| len >= h / 40)
        .collect();
    for tips in runs.windows(5) {
        let center = |i: usize| tips[i].0 as f64 + tips[i].1 as f64 / 2.;
        let pitch = (center(4) - center(0)) / 4.;
        if !(4.65..=5.50).contains(&(h as f64 / pitch))
            || tips
                .iter()
                .any(|&(_, len)| !(0.16..=0.56).contains(&(len as f64 / pitch)))
            || (1..5).any(|i| ((center(i) - center(i - 1)) / pitch - 1.).abs() > 0.05)
        {
            continue;
        }
        pitches.push(pitch);
    }
    pitches
}

fn tip_spacing_mismatch(image: &WorkingImage, w: usize, h: usize) -> bool {
    if h * 5 < image.height * 4 || w * 3 < image.width * 2 || w * 10 < h * 11 {
        return false;
    }
    [false, true].into_iter().any(|bottom| {
        tip_pitches(image, bottom, h).iter().any(|&pitch| {
            !(34.5..=37.8).contains(&(4.75 * w as f64 / pitch))
                || (w as f64 / h as f64 / 1.5 - 1.).abs() > 0.035
        })
    })
}

// A deep holder can hide almost all of the sprockets. Look for their
// tips along the *sloping* inside of the mask. Require a 24 mm frame
// height in units of measured pitch, allowing gaps from obscured holes.
// In particular, a real square shot on perforated film has a much
// finer pitch relative to its height.
fn masked_pitch(image: &WorkingImage, height: usize) -> Option<f64> {
    let h = height as f64;
    if !(0.62..=0.86).contains(&(h / image.height as f64)) {
        return None;
    }
    for bottom in [false, true] {
        let mut best = None;
        let at = |x, d| image.px(x, if bottom { image.height - 1 - d } else { d });
        if (0..32)
            .filter(|i| at((i * 2 + 1) * image.width / 64, 2) < 0.20)
            .count()
            < 26
        {
            continue;
        }
        let tips: Vec<_> = (0..image.width)
            .map(|x| {
                let Some(d) = (0..image.height / 4).find(|&d| at(x, d) > 0.23) else {
                    return 0.;
                };
                if d == 0 {
                    return 0.;
                }
                (d..d + 6.max(height / 70))
                    .map(|d| at(x, d))
                    .fold(0., f64::max)
            })
            .collect();
        for threshold in [0.97, 0.99, 0.93] {
            let lit: Vec<_> = tips.iter().map(|&v| v >= threshold).collect();
            let centers: Vec<_> = bright_runs(&lit)
                .into_iter()
                .filter(|&(_, len)| (0.026..=0.113).contains(&(len as f64 / h)))
                .map(|(x, len)| x as f64 + len as f64 / 2.)
                .collect();
            if !(5..=24).contains(&centers.len()) {
                continue;
            }
            for (i, &x) in centers.iter().enumerate() {
                for j in i + 4..centers.len() {
                    let span = centers[j] - x;
                    let intervals = (span / (0.195 * h)).round_ties_even();
                    if intervals < 4. {
                        continue;
                    }
                    let pitch = span / intervals;
                    if !(4.65..=5.50).contains(&(h / pitch)) {
                        continue;
                    }
                    let hits = centers[i..=j]
                        .iter()
                        .filter(|&&c| {
                            let u = (c - x) / pitch;
                            (u - u.round()).abs() < 0.095
                        })
                        .count();
                    if hits >= 5 && hits + 1 >= intervals as usize {
                        let evidence = (hits, pitch);
                        if best.is_none_or(|v| evidence > v) {
                            best = Some(evidence);
                        }
                    }
                }
            }
        }
        if let Some((_, pitch)) = best {
            return Some(pitch);
        }
    }
    None
}

// When the picture fills the scan, a clipped side can look like a fifth
// edge just inside it. If three margins clearly show film, require some
// of that light strip on a side only a few pixels from the sensor edge.
fn missing_margin(image: &WorkingImage, c: Candidate) -> bool {
    let (w, h) = (image.width, image.height);
    if (c.right - c.left) * 100 < w * 95 || (c.bottom - c.top) * 100 < h * 95 {
        return false;
    }
    let depth = [c.left, c.top, w - c.right, h - c.bottom];
    let limit = (h / 80).max(3);
    if depth.iter().all(|&d| d > limit) {
        return false;
    }
    let counts = [0, 1, 2, 3].map(|j| {
        let span = if j % 2 == 0 { h } else { w };
        (0..64)
            .filter(|i| {
                let q = (i + 8) * span / 80;
                (0..depth[j].clamp(1, limit)).any(|p| {
                    let value = match j {
                        0 => image.px(p, q),
                        1 => image.px(q, p),
                        2 => image.px(w - 1 - p, q),
                        _ => image.px(q, h - 1 - p),
                    };
                    value >= 0.40
                })
            })
            .count()
    });
    counts.iter().filter(|&&n| n >= 40).count() == 3
        && (0..4).any(|j| depth[j] <= limit && counts[j] < 16)
}

// A very thin negative can run into clear film almost invisibly. A
// stronger edge on the far side of the gap belongs to the next picture.
// The signed change there runs in the wrong direction. Only move inward
// if the other three sides are supported and the near side of the gap
// has a localized step of its own. Never infer an edge from 3:2 alone.
fn check_strip_sides(image: &WorkingImage, result: &mut DetectionEvaluation) {
    let c = result.best;
    let (w, h) = (c.right - c.left, c.bottom - c.top);
    if !c.boundary_valid || h < 280 || c.angle_degrees.abs() > 2.5 {
        return;
    }
    if missing_margin(image, c) || tip_spacing_mismatch(image, w, h) {
        result.best.boundary_valid = false;
        return;
    }
    let ratio = w as f64 / h as f64;
    let wrong_width = !(1.44..=1.56).contains(&ratio);
    if wrong_width && (0.86..=1.80).contains(&ratio) && masked_pitch(image, h).is_some() {
        // A verified near-side step below may still repair a wide fit.
        result.best.boundary_valid = false;
    }
    if !(1.40..=1.70).contains(&ratio) {
        return;
    }
    let sample = rotated_sampler(image, c.angle_degrees);
    let at = |edge: usize, q: usize, d: isize| match edge {
        0 => sample(c.left.saturating_add_signed(d), q),
        1 => sample(q, c.top.saturating_add_signed(d)),
        2 => sample((c.right - 1).saturating_add_signed(-d), q),
        _ => sample(q, (c.bottom - 1).saturating_add_signed(-d)),
    };
    let span = |edge: usize| {
        if edge % 2 == 0 {
            c.top + 4..c.bottom - 4
        } else {
            c.left + 4..c.right - 4
        }
    };
    let average = |edge, q, d| (at(edge, q, d) + at(edge, q, d + 1) + at(edge, q, d + 2)) / 3.;
    let signed = |v| clamp(v * 150., -1., 1.);
    let step = |edge| {
        span(edge)
            .map(|q| signed(average(edge, q, -3) - average(edge, q, 0)))
            .sum::<f64>()
            / span(edge).len() as f64
    };
    let sides = [step(0), step(2)];
    let side = usize::from(sides[1] < sides[0]);
    if sides[side] > -0.50 {
        return;
    }
    if !wrong_width && sides[side] < -0.60 && masked_pitch(image, h).is_some() {
        result.best.boundary_valid = false;
        return;
    }
    let gap = |edge| {
        let values = span(edge).map(|q| average(edge, q, 7)).collect::<Vec<_>>();
        let value = crate::median(values.clone());
        let variation = crate::median(values.iter().map(|x| (x - value).abs()).collect());
        let outside = crate::median(span(edge).map(|q| at(edge, q, -3)).collect());
        (value, variation, outside)
    };
    if sides[1 - side] < -0.25 {
        // Dark holder rails can also rise on every side. A recognizable
        // neighbouring exposure outside a broad, bright strip is different.
        if [0, 2].into_iter().any(|j| {
            let (base, variation, outer) = gap(j);
            // Orange film can register well below white in luminance.
            base >= 0.40 && variation < 0.015 && outer > 0.2 && outer < base - 0.07
        }) {
            result.best.boundary_valid = false;
        }
        return;
    }
    let edge = side * 2;
    let excess = w as isize - (h as f64 * 1.5).round() as isize;
    if excess < (h as isize / 32).max(10) {
        return;
    }
    let (base, variation, _) = gap(edge);
    if base < 0.40 || variation > 0.012 {
        return;
    }
    let candidate = &mut result.best;
    candidate.boundary_valid = false;
    if sides[1 - side] < 0.25 || step(1) < 0.18 || step(3) < 0.18 {
        return;
    }

    let radius = (h as isize / 50).max(5);
    let mut peaks = Vec::new();
    for d in (excess - radius).max(7)..=excess + radius {
        let mut quarters = [0.; 4];
        let mut local = 0.;
        let mut drift = 0.;
        let n = span(edge).len();
        for (i, q) in span(edge).enumerate() {
            let outside = average(edge, q, d - 3);
            let delta = outside - average(edge, q, d);
            let broad = average(edge, q, d - 6) - average(edge, q, d + 3);
            quarters[4 * i / n] += signed(delta);
            local += signed(1.5 * delta - 0.5 * broad);
            drift += (outside - base).abs();
        }
        let signal = quarters.iter().sum::<f64>() / n as f64;
        let detail = local / n as f64;
        if drift / n as f64 <= 0.012
            && signal >= 0.13
            && detail >= 0.10
            && quarters.iter().filter(|&&s| s > 0.01 * n as f64).count() >= 3
            && quarters.iter().all(|&s| s >= -0.02 * n as f64)
        {
            peaks.push((signal + detail, d));
        }
    }
    let Some(&(best, position)) = peaks.iter().max_by(|a, b| a.0.total_cmp(&b.0)) else {
        return;
    };
    if peaks
        .iter()
        .any(|&(s, d)| d.abs_diff(position) > 3 && s > best * 0.75)
    {
        return;
    }
    // Allow one working pixel for residual slope at the two corners.
    let trim = position as usize + 1;
    if side == 0 {
        candidate.left += trim;
    } else {
        candidate.right -= trim;
    }
    candidate.boundary_valid = true;
    if let Some(first) = result.top_candidates.first_mut() {
        *first = *candidate;
    }
}

struct GateStrip {
    size: usize,
    start: usize,
    end: usize,
    along: [f64; GATE_RAYS],
    // Each ray runs from the outer edge of the scan towards the picture.
    rays: Vec<Vec<f64>>,
}

impl GateStrip {
    fn new(image: &WorkingImage, edge: usize, wide: bool) -> Self {
        Self::sample(image, edge, wide, 0)
    }

    fn sample(image: &WorkingImage, edge: usize, wide: bool, radius: usize) -> Self {
        let (w, h) = (image.width, image.height);
        let (size, span) = if edge % 2 == 0 { (w, h) } else { (h, w) };
        let start = if wide { size / 10 } else { 4 };
        let end = (size as f64 * if wide { 0.245 } else { 0.115 }).round() as usize;
        // With two rows of perforations the exposure covers less of the
        // scan. Avoid sampling the holes on the two adjacent edges.
        let positions: [usize; GATE_RAYS] = std::array::from_fn(|i| {
            if wide {
                span * (i + 36) / 144
            } else {
                span * (i + 9) / 90
            }
        });
        Self::at_positions(image, edge, start, end, positions, radius)
    }

    fn at_positions(
        image: &WorkingImage,
        edge: usize,
        start: usize,
        end: usize,
        positions: [usize; GATE_RAYS],
        radius: usize,
    ) -> Self {
        let (w, h) = (image.width, image.height);
        let (size, span) = if edge % 2 == 0 { (w, h) } else { (h, w) };
        let along = positions.map(|q| q as f64 - (span - 1) as f64 / 2.);
        let at = |q, d| match edge {
            0 => image.px(d, q),
            1 => image.px(q, d),
            2 => image.px(w - 1 - d, q),
            _ => image.px(q, h - 1 - d),
        };
        let rays = positions
            .iter()
            .map(|&q| {
                (0..end + 20)
                    .map(|d| {
                        if radius == 0 {
                            return at(q, d);
                        }
                        (q - radius..=q + radius).map(|p| at(p, d)).sum::<f64>()
                            / (2 * radius + 1) as f64
                    })
                    .collect()
            })
            .collect();
        Self {
            size,
            start,
            end,
            along,
            rays,
        }
    }

    fn histogram(&self) -> [f64; 101] {
        let (start, end) = if self.start > 4 {
            (self.start, self.end)
        } else {
            (0, self.size / 9)
        };
        let n = end - start;
        let mut hist = [0.; 101];
        for ray in &self.rays {
            for y in &ray[start..end] {
                hist[(y * 100.).round_ties_even() as usize] += 1.;
            }
        }
        let mut smoothed = [0.; 101];
        for i in 40..=97 {
            smoothed[i] =
                (hist[i - 2] + 2. * hist[i - 1] + 3. * hist[i] + 2. * hist[i + 1] + hist[i + 2])
                    / n as f64;
        }
        smoothed
    }

    fn fit(&self, base: f64, sign: f64, end: usize) -> Option<GateLine> {
        self.fit_edge(Some(base), sign, end)
    }

    // At a masked strip end the illumination outside an exposure can
    // vary widely. A measured pitch provides scale in place of a single
    // film density. Keep the same line search and robust refit.
    fn fit_edge(&self, base: Option<f64>, sign: f64, end: usize) -> Option<GateLine> {
        let start = self.start;
        let masked = |ray: &[f64], p: usize| {
            0.62 * clamp((ray[p - 1] - ray[p]) / 0.035, -1., 1.)
                + 0.38 * clamp((ray[p - 2] - ray[p + 1]) / 0.07, -1., 1.)
        };
        let mut scores = vec![vec![0.; end]; 7];
        let mut response = vec![0.; self.rays[0].len()];
        for (ray, &x) in self.rays.iter().zip(&self.along) {
            for p in 2..ray.len() - 2 {
                let Some(base) = base else {
                    response[p] = masked(ray, p);
                    continue;
                };
                let outer = (ray[p - 2] + ray[p - 1]) / 2.;
                let inner = (ray[p + 1] + ray[p + 2]) / 2.;
                let drift = (ray[p - 2] - base).abs();
                let step = if outer >= 0.405 && (outer < 0.965 || base > 0.96) {
                    0.62 * clamp((outer - inner) / 0.045, -1., 1.)
                        + 0.38 * clamp((ray[p - 1] - ray[p]) / 0.036, -1., 1.)
                } else {
                    0.
                };
                response[p] = step * clamp((0.065 - drift) / 0.05, 0., 1.)
                    - 1.35 * clamp((drift - 0.035) / 0.06, 0., 1.);
            }
            // Accumulate in ray order so a strong corner cannot overwhelm
            // a faint frame boundary extending across the scan.
            for (i, s) in scores.iter_mut().enumerate() {
                let offset = (x * (i as f64 - 3.) * 0.008).round_ties_even() as isize;
                for (p, value) in s.iter_mut().enumerate().skip(start) {
                    *value +=
                        response[(p as isize + offset).clamp(2, ray.len() as isize - 3) as usize];
                }
            }
        }
        let (mut strength, mut angle, mut pos) = (0., 0., 0.);
        for (i, s) in scores.iter().enumerate() {
            for (p, &value) in s.iter().enumerate().skip(start) {
                if value > strength {
                    strength = value;
                    angle = (i as f64 - 3.) * 0.008;
                    pos = p as f64;
                }
            }
        }
        strength /= GATE_RAYS as f64;
        if strength < 0.15 {
            return None;
        }

        // Refine to the first dark pixel of each actual transition.
        let mut points = Vec::new();
        let mut soft_points = Vec::new();
        let mut quarters = [0; 4];
        for (i, (ray, &x)) in self.rays.iter().zip(&self.along).enumerate() {
            let predicted = pos as i32 + (x * angle).round_ties_even() as i32;
            let mut best = f64::NEG_INFINITY;
            let mut peak = 2;
            // An outer-edge retry must not snap back onto the scene line.
            let radius = if end < self.end || base.is_none() {
                2
            } else {
                4
            };
            for k in predicted - radius..=predicted + radius {
                let p = k.clamp(2, ray.len() as i32 - 3) as usize;
                let distance = (p as i32 - predicted).abs() as f64;
                let quality = if let Some(base) = base {
                    let drift = (ray[p - 2] - base).abs();
                    clamp(ray[p - 1] - ray[p], 0., 0.08) * clamp((0.15 - drift) / 0.085, 0., 1.)
                        - distance * 0.012
                } else {
                    masked(ray, p) - distance * 0.045
                };
                if quality > best {
                    best = quality;
                    peak = p;
                }
            }
            let supported = if base.is_none() {
                masked(ray, peak) > 0.17
            } else {
                ray[peak - 1] - ray[peak] > 0.011 && ray[peak - 2] - ray[peak + 1] > 0.014
            };
            if supported {
                points.push((x, peak as f64));
            }
            // Only on a retry outside a suspected wall. JPEG smoothing
            // can spread the sky edge over several pixels. Include these
            // weaker points only if the step spans every quarter.
            if end < self.end && base.is_some_and(|b| faint_response(ray, peak, b) >= 0.60) {
                quarters[i * 4 / GATE_RAYS] += 1;
                if !supported {
                    soft_points.push((x, peak as f64));
                }
            }
        }
        if (10..GATE_RAYS / 2).contains(&points.len())
            && quarters.into_iter().all(|n| n >= GATE_RAYS / 6)
        {
            points.extend(soft_points);
        }

        let mut weight = 0.;
        for _ in 0..2 {
            if points.len() < 10 {
                return None;
            }
            let n = points.len() as f64;
            let x0 = points.iter().map(|p| p.0).sum::<f64>() / n;
            let y0 = points.iter().map(|p| p.1).sum::<f64>() / n;
            weight = points.iter().map(|p| (p.0 - x0).powi(2)).sum::<f64>();
            angle = points.iter().map(|p| (p.0 - x0) * (p.1 - y0)).sum::<f64>() / weight;
            pos = y0 - angle * x0;
            points.retain(|(x, y)| (y - (x * angle + pos)).abs() <= 2.4);
        }
        if points.len() < 10 {
            return None;
        }
        let outside: Vec<_> = self
            .rays
            .iter()
            .zip(&self.along)
            .map(|(ray, x)| {
                let p = (x * angle + pos).round_ties_even() as isize - 2;
                ray[p.clamp(0, ray.len() as isize - 1) as usize]
            })
            .collect();
        let uniform = base.is_some();
        let base = crate::median(outside.clone());
        let variation = outside
            .iter()
            .map(|y| (y - base).abs().min(0.16))
            .sum::<f64>()
            / GATE_RAYS as f64;
        if uniform && variation > 0.038 {
            return None;
        }
        Some(GateLine {
            base,
            strength,
            points,
            weight,
            slope: angle * sign,
        })
    }

    // A soft shadow can hide the inner part of a bowed edge from the
    // straight-line fit. Follow only the first strong step from the clear
    // film, and require several rays to agree at the same depth.
    fn inner_envelope(&self, depth: usize, slope: f64, base: f64) -> usize {
        let limit = self.size / 135;
        let mut peaks = Vec::with_capacity(GATE_RAYS);
        for (ray, &x) in self.rays.iter().zip(&self.along) {
            let p = depth.saturating_add_signed((x * slope).round_ties_even() as isize);
            if p < 4 || p + limit + 2 >= ray.len() {
                continue;
            }
            for d in p - 1..=p + limit {
                if (ray[d - 1] - base).abs() > 0.09 || (ray[d - 2] - base).abs() > 0.08 {
                    break;
                }
                if ray[d - 1] - ray[d] > 0.035 && ray[d - 2] - ray[d + 1].max(ray[d + 2]) > 0.055 {
                    peaks.push(d as isize - p as isize);
                    break;
                }
            }
        }
        for offset in (1..limit as isize).rev() {
            if peaks.iter().filter(|&&v| v.abs_diff(offset) <= 1).count() >= 16
                && peaks.iter().filter(|&&v| v >= offset).count() >= 12
            {
                return depth + offset as usize;
            }
        }
        depth
    }

    fn has_detail(&self, depth: usize, slope: f64) -> bool {
        let values: Vec<_> = self
            .rays
            .iter()
            .zip(&self.along)
            .map(|(ray, x)| {
                let p = depth.saturating_add_signed((slope * x).round_ties_even() as isize);
                ray[p.min(ray.len() - 1)]
            })
            .collect();
        percentile(&values, 0.90) - percentile(&values, 0.10) > 0.06
    }

    // At a fogged strip end the border can be much darker than the
    // rest of the film. Two clear, perpendicular sides establish the
    // tilt only. Locate this edge independently, with support at both
    // ends. Never infer a missing boundary from the aspect ratio.
    fn trace(&self, tilt: f64, sign: f64) -> Option<GateLine> {
        let offsets = self
            .along
            .map(|x| (x * tilt * sign).round_ties_even() as isize);
        let mut scores = vec![0.; self.end];
        for (ray, off) in self.rays.iter().zip(offsets) {
            for (p, score) in scores.iter_mut().enumerate().skip(self.start) {
                let i = p.saturating_add_signed(off).clamp(4, ray.len() - 4);
                *score += 0.65 * clamp((ray[i - 1] - ray[i]) / 0.03, -1., 1.)
                    + 0.35 * clamp((ray[i - 2] - ray[i + 1]) / 0.06, -1., 1.);
            }
        }
        let (p, &score) = scores
            .iter()
            .enumerate()
            .max_by(|a, b| a.1.total_cmp(b.1))?;
        let strength = score / GATE_RAYS as f64;
        if strength < 0.33 {
            return None;
        }
        let mut points = Vec::new();
        let mut levels = Vec::new();
        let mut ends = [0; 2];
        for (i, (ray, off)) in self.rays.iter().zip(offsets).enumerate() {
            let q = p.saturating_add_signed(off);
            if q < 4 || q + 3 >= ray.len() {
                return None;
            }
            let value = |x: usize| (ray[x - 1] - ray[x]).min(0.08) - 0.008 * x.abs_diff(q) as f64;
            let x = (q - 2..=q + 2).max_by(|&a, &b| value(a).total_cmp(&value(b)))?;
            levels.push(ray[x - 2]);
            if ray[x - 1] - ray[x] > 0.021 && ray[x - 2] - ray[x + 1] > 0.025 {
                points.push((self.along[i], x as f64));
                ends[0] += usize::from(i < GATE_RAYS / 4);
                ends[1] += usize::from(i >= 3 * GATE_RAYS / 4);
            }
        }
        if points.len() < 20 || ends.into_iter().any(|n| n < 4) {
            return None;
        }
        Some(GateLine {
            base: crate::median(levels),
            strength,
            points,
            weight: 0.,
            slope: tilt,
        })
    }
}

struct GateLine {
    base: f64,
    strength: f64,
    slope: f64,
    weight: f64,
    points: Vec<(f64, f64)>,
}

impl GateLine {
    fn depth(&self, slope: f64) -> usize {
        let projected: Vec<_> = self.points.iter().map(|(x, y)| y - slope * x).collect();
        percentile(&projected, 0.92).ceil() as usize
    }

    // Rays cover the central 80% of a side. On very narrow margins the
    // last 10% at either end matters. Project that extra distance at the
    // measured slope difference, capped at one extra working pixel.
    fn corner_depth(&self, tilt: f64, sign: f64, span: usize) -> usize {
        let projected: Vec<_> = self
            .points
            .iter()
            .map(|(x, y)| y - sign * tilt * x)
            .collect();
        let extra = (self.slope - tilt).abs() * 0.10 * span as f64;
        let limit = percentile(&projected, 0.92).ceil() + 1.;
        (percentile(&projected, 0.98) + extra).ceil().min(limit) as usize
    }
}

// On thin negatives the sky and shadows may be just one or two JPEG
// levels darker than the clear film. Sum their signed steps along a line
// instead of requiring a sharp edge on each individual ray.
const TILTS: usize = 17;

fn faint_tilt(i: usize) -> f64 {
    (i as f64 - 8.) * 0.003
}

fn faint_response(ray: &[f64], p: usize, base: f64) -> f64 {
    if p < 3 || p + 2 >= ray.len() {
        return 0.;
    }
    let drift = (ray[p - 2] - base).abs();
    let step = 0.78 * clamp((ray[p - 2] - ray[p + 2]) / 0.019, -1., 1.)
        + 0.22 * clamp((ray[p - 1] - ray[p]) / 0.015, -1., 1.);
    step * clamp((0.056 - drift) / 0.037, 0., 1.) - 0.18 * clamp((drift - 0.024) / 0.044, 0., 1.)
}

fn faint_scores(strip: &GateStrip, base: f64, sign: f64) -> Vec<Vec<f64>> {
    let mut scores = vec![vec![0.; (strip.size as f64 * 0.08).round() as usize]; TILTS];
    for (ray, &x) in strip.rays.iter().zip(&strip.along) {
        let response: Vec<_> = (0..ray.len())
            .map(|p| faint_response(ray, p, base))
            .collect();
        for (i, row) in scores.iter_mut().enumerate() {
            let off = (faint_tilt(i) * sign * x).round_ties_even() as isize;
            for (p, value) in row.iter_mut().enumerate().skip(4) {
                *value += response
                    .get(p.saturating_add_signed(off))
                    .copied()
                    .unwrap_or(0.)
                    / GATE_RAYS as f64;
            }
        }
    }
    scores
}

// The backlight can be visible beyond a strip end. Verify the base
// immediately outside both measured edges, away from that light and any
// neighboring picture. A broken or textured margin is insufficient.
fn end_margins(strips: &[GateStrip; 4], base: f64, c: Candidate) -> bool {
    let tilt = c.angle_degrees.to_radians().tan();
    [(0, c.left, tilt), (2, strips[2].size - c.right, -tilt)]
        .into_iter()
        .all(|(j, depth, slope)| {
            let strip = &strips[j];
            strip
                .rays
                .iter()
                .zip(&strip.along)
                .filter(|(ray, x)| {
                    let p = depth.saturating_add_signed((slope * **x).round_ties_even() as isize);
                    if p < 10 || p > ray.len() {
                        return false;
                    }
                    let band = &ray[p - 10..=p - 4];
                    let min = band.iter().copied().fold(f64::INFINITY, f64::min);
                    let max = band.iter().copied().fold(f64::NEG_INFINITY, f64::max);
                    min > base - 0.035 && max < base + 0.035 && max - min < 0.025
                })
                .count()
                >= 60
        })
}

fn faint_gate(
    image: &WorkingImage,
    strips: &[GateStrip; 4],
    base: f64,
    limit: f64,
    partial: bool,
) -> Option<DetectionEvaluation> {
    // Restrict the search to a close scan with a black holder along the
    // long edges and a visible band of clear film on both short edges.
    let mut end = false;
    for (j, strip) in strips.iter().enumerate() {
        let support = strip
            .rays
            .iter()
            .filter(|ray| {
                let outside = (ray[0] + ray[1] + ray[2]) / 3.;
                if j % 2 == 0 {
                    (outside - base).abs() < 0.05
                } else {
                    outside < base - 0.14
                        && ray[4..32]
                            .iter()
                            .filter(|&&v| (v - base).abs() < 0.035)
                            .count()
                            >= 4
                }
            })
            .count();
        // A visible row of perforations interrupts the black rail.
        // This only permits looking for the exposure. All four edges
        // still need independent density steps in fit_faint_gate.
        if support < 40 && j % 2 == 0 {
            end = true;
        } else if support < 40
            && (support < 24 || tip_pitches(image, j == 3, image.height * 94 / 100).is_empty())
        {
            return None;
        }
    }
    if end {
        if !partial {
            return None;
        }
        let lit = [0, 2].into_iter().any(|j| {
            strips[j]
                .rays
                .iter()
                .filter(|ray| mean(&ray[..3]) >= 0.94_f64.max(base + 0.06))
                .count()
                >= 48
        });
        if !lit {
            return None;
        }
        let hit = fit_faint_gate(image, strips, base, limit)?;
        return end_margins(strips, base, hit.best).then_some(hit);
    }
    if let Some(hit) = fit_faint_gate(image, strips, base, limit) {
        return Some(hit);
    }
    // Narrow grain or a repeating pattern can fall on the same sparse
    // rays. Average along the edge only, preserving its depth. Require
    // agreement at two scales and retain the more conservative confidence.
    let retry = |radius| {
        let sampled = [0, 1, 2, 3].map(|j| GateStrip::sample(image, j, false, radius));
        fit_faint_gate(image, &sampled, base, limit)
    };
    let fine = retry(1)?;
    let broad = retry(3)?;
    let (a, b) = (fine.best, broad.best);
    if (a.angle_degrees - b.angle_degrees).abs() > 0.35
        || [
            a.left.abs_diff(b.left),
            a.top.abs_diff(b.top),
            a.right.abs_diff(b.right),
            a.bottom.abs_diff(b.bottom),
        ]
        .into_iter()
        .max()?
            > image.height / 100
    {
        return None;
    }
    Some(if a.confidence <= b.confidence {
        fine
    } else {
        broad
    })
}

// Is the film on the outside of an earlier step clear, with picture
// detail between that step and a stronger inner line?
fn clearer_outside(strip: &GateStrip, near: usize, far: usize, tilt: f64, base: f64) -> bool {
    let samples = |p: usize| {
        let (mut sum, mut energy) = (0., 0.);
        for (ray, &x) in strip.rays.iter().zip(&strip.along) {
            let q = p.saturating_add_signed((x * tilt).round_ties_even() as isize);
            for d in 2..=6 {
                let v = ray[q.saturating_sub(d)];
                sum += v;
                energy += v * v;
            }
        }
        let n = (5 * GATE_RAYS) as f64;
        let mean = sum / n;
        (mean, energy / n - mean * mean)
    };
    let (outer, variance) = samples(near);
    let (inner, detail) = samples(far);
    (outer - base).abs() <= 0.025
        && variance <= 0.013 * 0.013
        && outer > inner + 0.002
        && detail >= (0.008_f64 * 0.008).max(2. * variance)
}

fn fit_faint_gate(
    image: &WorkingImage,
    strips: &[GateStrip; 4],
    base: f64,
    limit: f64,
) -> Option<DetectionEvaluation> {
    let (w, h) = (image.width, image.height);
    let signs = [1., -1., -1., 1.];
    let scores = [0, 1, 2, 3].map(|j| faint_scores(&strips[j], base, signs[j]));
    let joint = |i: usize| {
        scores
            .iter()
            .map(|s| s[i].iter().copied().fold(0., f64::max).min(0.55))
            .sum::<f64>()
    };
    let theta = faint_tilt((0..TILTS).max_by(|&a, &b| joint(a).total_cmp(&joint(b)))?);
    let angle = (theta.atan().to_degrees() * 100.).round() / 100.;
    if theta.abs() > 0.022 || angle.abs() > limit.abs() {
        return None;
    }
    let best = |j: usize, expected: Option<f64>, end: usize| {
        let mut winner = (0usize, 0., -1.);
        let mut maximum = -1.;
        let (weight, freedom) = if expected.is_some() {
            (5., 0.006)
        } else {
            (7., 0.004)
        };
        for (i, row) in scores[j].iter().enumerate() {
            let tilt = faint_tilt(i);
            let penalty = weight * ((tilt - theta).abs() - freedom).max(0.);
            for (p, &value) in row.iter().enumerate().take(end).skip(4) {
                if expected.is_some_and(|e| (p as f64 - e).abs() > h as f64 * 0.010) {
                    continue;
                }
                if value - penalty > maximum {
                    maximum = value - penalty;
                    winner = (p, tilt, value);
                }
            }
        }
        winner
    };
    let mut edges = [0, 1, 2, 3].map(|j| best(j, None, w));
    // Two mistaken sides can still form a plausible 3:2 rectangle.
    // Check the illumination outside the vertical edges first.
    for j in [0, 2] {
        let p = edges[j].0;
        let earlier = best(j, None, p.saturating_sub(w / 100));
        if earlier.2 >= 0.16 && clearer_outside(&strips[j], earlier.0, p, signs[j] * theta, base) {
            edges[j] = earlier;
        }
    }
    // A dark vertical element inside a thin negative can be stronger
    // than the frame itself. In a narrow fit, look for a separate outer
    // step consistent with the independently measured height.
    let apparent_width = w - edges[0].0 - edges[2].0;
    let apparent_height = h - edges[1].0 - edges[3].0;
    if (apparent_width as f64) < 1.48 * apparent_height as f64 {
        let mut alternative = None;
        for j in [0, 2] {
            let earlier = best(
                j,
                Some((w - edges[2 - j].0) as f64 - 1.5 * apparent_height as f64),
                w,
            );
            if earlier.0 + w / 100 < edges[j].0 && earlier.2 >= 0.20 {
                if alternative.is_some() {
                    return None;
                }
                alternative = Some((j, earlier));
            }
        }
        if let Some((j, earlier)) = alternative {
            edges[j] = earlier;
        }
    }
    // The other three sides may constrain the search for the weakest
    // edge. Never manufacture a fourth side from the aspect ratio.
    let weak = (0..4).min_by(|&a, &b| edges[a].2.total_cmp(&edges[b].2))?;
    let fw = w - edges[0].0 - edges[2].0;
    let fh = h - edges[1].0 - edges[3].0;
    if (fw as f64 / fh as f64 - 1.5).abs() > 0.02 || edges[weak].2 < 0.25 {
        let expected = if weak % 2 == 0 {
            (w - edges[2 - weak].0) as f64 - fh as f64 * 1.5
        } else {
            (h - edges[4 - weak].0) as f64 - fw as f64 / 1.5
        };
        edges[weak] = best(weak, Some(expected), w);
    }
    let mut strengths = edges.map(|e| e.2);
    strengths.sort_unstable_by(f64::total_cmp);
    if strengths[0] < 0.085 || strengths[1] < 0.12 || strengths[2] < 0.20 || strengths[3] < 0.29 {
        return None;
    }
    // Test the physical gate before spending any of its height on corner
    // clearance. A bowed or tilted edge often needs a larger vertical inset.
    let measured_w = w - edges[0].0 - edges[2].0;
    let measured_h = h - edges[1].0 - edges[3].0;
    if (measured_w as f64 / measured_h as f64 / 1.5 - 1.).abs() > 0.016 {
        return None;
    }
    let mut depth = [0; 4];
    let mut total = 0;
    let mut clearance = [0; 4];
    for (j, &(p, tilt, strength)) in edges.iter().enumerate() {
        let strip = &strips[j];
        let diff = (tilt - theta).abs();
        if diff > 0.013 {
            return None;
        }
        let mut count = 0;
        let mut intercepts = Vec::new();
        for (ray, &x) in strip.rays.iter().zip(&strip.along) {
            let q = p.saturating_add_signed((tilt * signs[j] * x).round_ties_even() as isize);
            count += usize::from(faint_response(ray, q, base) > 0.20);
            // Film can bow away from a straight line near the corners.
            // Refit local steps, then project them onto the common tilt.
            let quality = |d: usize| {
                0.6 * clamp((ray[d - 1] - ray[d]) / 0.01, -1., 1.)
                    + 0.4 * faint_response(ray, d, base)
                    - 0.04 * d.abs_diff(q) as f64
            };
            if let Some(d) = (q.saturating_sub(4).max(3)..=(q + 4).min(ray.len() - 3))
                .max_by(|&a, &b| quality(a).total_cmp(&quality(b)))
            {
                if quality(d) > 0.14 && faint_response(ray, d, base) > 0.10 {
                    intercepts.push(d as f64 - theta * signs[j] * x);
                }
            }
        }
        if count < 14 {
            return None;
        }
        total += count;
        let span = if j % 2 == 0 { h } else { w };
        depth[j] = p + (0.35 + 0.5 * span as f64 * diff.min(0.006)).ceil() as usize;
        // The middle 80% of a long edge can fit well while the corner
        // still falls on clear film. Allow for one sample of uncertainty
        // there, or two when very little of the step can be measured.
        if j % 2 == 1 && diff > 0.0045 {
            clearance[j] = depth[j] + 1 + usize::from(strength < 0.12);
        }
        if intercepts.len() >= 14 {
            // A bend persists across nearby rays. Suppress isolated
            // peaks due to grain before taking the inside envelope.
            let smooth: Vec<_> = (0..intercepts.len())
                .map(|i| {
                    let mut local: [f64; 5] = std::array::from_fn(|k| {
                        intercepts[(i + k).saturating_sub(2).min(intercepts.len() - 1)]
                    });
                    local.sort_unstable_by(f64::total_cmp);
                    local[2]
                })
                .collect();
            depth[j] = depth[j].max((percentile(&smooth, 0.92) + 0.75).ceil() as usize);
        }
    }
    let fw = w - depth[0] - depth[2];
    let fh = h - depth[1] - depth[3];
    if !(0.86..=0.965).contains(&(fw as f64 / w as f64))
        || !(0.86..=0.965).contains(&(fh as f64 / h as f64))
        || (fw as f64 / fh as f64 / 1.5 - 1.).abs() > 0.024
    {
        return None;
    }
    for j in [1, 3] {
        depth[j] = depth[j].max(clearance[j]);
    }
    gate_evaluation(
        image,
        depth,
        angle,
        strengths.iter().sum::<f64>() / 4.,
        total as f64 / (4 * GATE_RAYS) as f64,
        strengths[0],
    )
}

// A set of ropes or railings across a close landscape 35mm frame can
// form one or more nearby periodic bands. The pitch must be
// implausibly small for a 35mm gate, and the light match clear film.
fn close_gate_scene_lines(
    image: &WorkingImage,
    frame: Candidate,
    bands: &[PerforationBand],
) -> bool {
    let height = frame.bottom - frame.top;
    let width = frame.right - frame.left;
    // A masked strip has a known pitch in the horizontal direction.
    // A few window reflections perpendicular to it can also look regular
    // when pooled with the bright margins. Require a conflicting scale,
    // a darker peak and a half without a full bright run.
    if let [band] = bands {
        if band.vertical
            && band.pitch * 6. < height as f64
            && (band.thickness() as f64) < band.pitch * 0.25
            && masked_pitch(image, height).is_some_and(|p| {
                band.pitch < 0.75 * p && (34.0..=38.0).contains(&(width as f64 * 4.75 / p))
            })
        {
            let peaks: Vec<_> = (frame.top..frame.bottom)
                .map(|y| {
                    (band.start..=band.end)
                        .map(|x| image.px(x, y))
                        .fold(0., f64::max)
                })
                .collect();
            let no_hole = |side: &[f64]| {
                (side.iter().filter(|&&v| v >= 0.90).count() as f64) < 0.25 * band.pitch
            };
            return percentile(&peaks, 0.97) < 0.97
                && (no_hole(&peaks[..height / 2]) || no_hole(&peaks[height / 2..]));
        }
    }
    if width * 100 < image.width * 86
        || height * 100 < image.height * 86
        || bands.is_empty()
        || bands.iter().any(|b| {
            b.vertical != bands[0].vertical
                || b.pitch * 12. >= height as f64
                || (b.center() - bands[0].center()).abs()
                    > (if b.vertical { width } else { height }) as f64 / 4.
        })
    {
        return false;
    }
    let [left, right] = [frame.left / 2, (frame.right + image.width) / 2].map(|x| {
        crate::median(
            (4..36)
                .map(|i| image.px(x, frame.top + i * height / 40))
                .collect(),
        )
    });
    if (left - right).abs() > 0.05 || left.min(right) < 0.40 {
        return false;
    }
    let clear = left.max(right);
    bands.iter().all(|band| {
        let span = if band.vertical {
            frame.top..frame.bottom
        } else {
            frame.left..frame.right
        };
        let mut peaks = Vec::with_capacity(span.len());
        let mut means = Vec::with_capacity(span.len());
        for q in span {
            let values = (band.start..=band.end).map(|p| {
                if band.vertical {
                    image.px(p, q)
                } else {
                    image.px(q, p)
                }
            });
            peaks.push(values.clone().fold(0., f64::max));
            means.push(values.sum::<f64>() / band.thickness() as f64);
        }
        percentile(&peaks, 0.97) < (clear + 0.035).min(0.94)
            && percentile(&means, 0.97) < clear + 0.018
    })
}

// A single row of partly hidden holes gives the scale but not the frame
// position. Fit four actual edges within the two rails. This is especially
// useful when a double exposure introduces strong lines inside the frame.
fn masked_negative(image: &WorkingImage, limit: f64) -> Option<DetectionEvaluation> {
    let (w, h) = (image.width, image.height);
    let rail = |bottom: bool| {
        let at = |x, d| image.px(x, if bottom { h - 1 - d } else { d });
        let cols: [usize; 64] = std::array::from_fn(|i| w * (i + 8) / 80);
        if cols.iter().filter(|&&x| at(x, 2) < 0.20).count() < 48 {
            return None;
        }
        let mut steps = cols.map(|x| (0..h / 4).find(|&d| at(x, d) > 0.23).unwrap_or(0));
        steps.sort_unstable();
        Some((steps[31] + steps[32]) / 2)
    };
    let (top, bottom) = (rail(false)?, rail(true)?);
    let clear = h - top - bottom;
    if !(0.67..=0.89).contains(&(clear as f64 / h as f64)) {
        return None;
    }
    let pitch = masked_pitch(image, clear * 935 / 1000)?;
    let expected = pitch * 24. / 4.75;
    if !(0.83..=1.03).contains(&(expected / clear as f64)) {
        return None;
    }
    let signs = [1., -1., -1., 1.];
    let fit = |j: usize, low, high, start, end| {
        if end < 10 || start >= end || high <= low {
            return None;
        }
        let pos = std::array::from_fn(|i| low + i * (high - low) / (GATE_RAYS - 1));
        let strip = GateStrip::at_positions(image, j, start, end, pos, 0);
        let line = strip.fit_edge(None, signs[j], end)?;
        (line.strength >= 0.30 && line.points.len() >= 43).then_some(line)
    };
    let span = (w as f64 * 0.37).min(w as f64 - 0.91 * expected * 1.5) as usize;
    let pad = clear * 15 / 100;
    let side = |j| fit(j, top + pad, h - bottom - pad, 3, span);
    let (mut a, mut c) = (side(0)?, side(2)?);
    let midpoint = |line: &GateLine| {
        crate::median(line.points.iter().map(|p| p.1).collect()).round_ties_even() as usize
    };
    // A very strong line in the picture may beat a frame edge. Search
    // from either anchor and only allow a unique, independently fitted
    // second edge. Never manufacture a side from the hole spacing.
    let measured = (w - midpoint(&a) - midpoint(&c)) as f64;
    if !(34.3..=37.7).contains(&(measured * 4.75 / pitch)) {
        let retry = |j, line: &GateLine| {
            let gap = (w - midpoint(line)) as f64;
            let start = ((gap - 37.7 * pitch / 4.75) as usize).max(3);
            let end = ((gap - 34.3 * pitch / 4.75) as usize + 1).min(span);
            fit(j, top + pad, h - bottom - pad, start, end)
        };
        match (retry(0, &c), retry(2, &a)) {
            (Some(line), None) => a = line,
            (None, Some(line)) => c = line,
            _ => return None,
        }
    }
    let (l, r) = (midpoint(&a), w - midpoint(&c));
    if r <= l {
        return None;
    }
    let pad = (r - l) * 8 / 100;
    let long = |j, d: usize| {
        fit(
            j,
            l + pad,
            r - pad,
            d.saturating_sub(2).max(3),
            d + h * 8 / 100,
        )
    };
    let lines = [a, long(1, top)?, c, long(3, bottom)?];
    let tilt = lines.iter().map(|e| e.weight * e.slope).sum::<f64>()
        / lines.iter().map(|e| e.weight).sum::<f64>();
    let angle = (tilt.atan().to_degrees() * 100.).round() / 100.;
    let strength = lines.iter().map(|e| e.strength).sum::<f64>() / 4.;
    if strength < 0.58
        || angle.abs() > limit.abs()
        || lines.iter().any(|e| (e.slope - tilt).abs() > 0.011)
    {
        return None;
    }
    let [l, t, r, b] = [0, 1, 2, 3].map(|j| {
        crate::median(
            lines[j]
                .points
                .iter()
                .map(|(x, y)| y - x * tilt * signs[j])
                .collect(),
        )
    });
    let (fw, fh) = (w as f64 - l - r, h as f64 - t - b);
    if !(34.3..=37.7).contains(&(fw * 4.75 / pitch)) || (fw / fh / 1.5 - 1.).abs() > 0.012 {
        return None;
    }
    // A soft edge needs broad support on each of the four sides and
    // both measured lengths within 1% of the size implied by the holes.
    if strength < 0.65
        && ((fw / (1.5 * expected) - 1.).abs() > 0.01
            || (fh / expected - 1.).abs() > 0.01
            || lines
                .iter()
                .any(|e| e.strength < 0.36 || e.points.len() * 3 < GATE_RAYS * 2))
    {
        return None;
    }
    let depth = [0, 1, 2, 3].map(|j| {
        lines[j].corner_depth(
            tilt,
            signs[j],
            if j % 2 == 0 { fh as usize } else { fw as usize },
        )
    });
    let support =
        lines.iter().map(|e| e.points.len()).sum::<usize>() as f64 / (4 * GATE_RAYS) as f64;
    let continuity = lines.iter().map(|e| e.strength).fold(1., f64::min);
    gate_evaluation(image, depth, angle, strength, support, continuity)
}

fn close_negative(
    image: &WorkingImage,
    limit: f64,
    prior: Option<FramePrior>,
) -> Option<DetectionEvaluation> {
    let (w, h) = (image.width, image.height);
    if w < 600 || h < 350 || !(1.35..=1.7).contains(&(w as f64 / h as f64)) {
        return None;
    }
    let rows =
        prior.filter(|p| !p.vertical && (0.53..=0.76).contains(&((p.high - p.low) / h as f64)));
    if rows.is_none() {
        if let Some(hit) = masked_negative(image, limit) {
            return Some(hit);
        }
    }
    let strips = [0, 1, 2, 3].map(|j| GateStrip::new(image, j, rows.is_some()));
    // On bright scans the clear film can be clipped to white. Only test
    // that hypothesis when the brightness is shared by three sides.
    // Otherwise a bare light box can masquerade as an exposure boundary.
    if rows.is_none() {
        let mut margins = strips.each_ref().map(|strip| {
            crate::median(
                strip
                    .rays
                    .iter()
                    .map(|r| (r[0] + r[1] + r[2]) / 3.)
                    .collect(),
            )
        });
        margins.sort_unstable_by(f64::total_cmp);
        if margins[1] > 0.96 {
            let base = (margins[1] + margins[2]) / 2.;
            if let Some(hit) = fit_close_gate(image, limit, &strips, None, [base; 4], true) {
                return Some(hit);
            }
        }
    }
    // Brightest substantial luma peak shared by at least three sides.
    // Backlight leaking past one end of the strip is usually much brighter.
    let hist = strips.each_ref().map(GateStrip::histogram);
    let base = if let Some(prior) = rows {
        prior.base_luma.filter(|v| (0.40..=0.965).contains(v))?
    } else {
        let mut peaks = [0.; 101];
        for i in 40..=97 {
            let mut levels = hist.each_ref().map(|h| h[i]);
            levels.sort_unstable_by(f64::total_cmp);
            peaks[i] = levels[1];
        }
        let min_peak = 0.20 * peaks[41..=96].iter().copied().fold(0., f64::max);
        (41..=96).rev().find(|&i| {
            peaks[i] >= min_peak && peaks[i] >= peaks[i - 1] && peaks[i] >= peaks[i + 1]
        })? as f64
            / 100.
    };
    // Lighting along the strip can differ from the clear film between
    // the holes. Use a local peak only when consistent with that base.
    let reference = |j: usize| {
        if rows.is_none() {
            return base;
        }
        (40..=97)
            .rev()
            .filter(|&i| (i as f64 / 100. - base).abs() <= 0.09)
            .max_by(|&a, &b| hist[j][a].total_cmp(&hist[j][b]))
            .map_or(base, |i| i as f64 / 100.)
    };
    fit_close_gate(
        image,
        limit,
        &strips,
        rows,
        [reference(0), base, reference(2), base],
        false,
    )
}

// A pale sky can pull the shared histogram peak below the clear film.
// Retry a weak long edge at the level measured immediately outside the
// other three edges. Require a stronger step at the same physical edge.
fn remeasure_sky(strips: &[GateStrip; 4], fits: &mut [Option<GateLine>; 4], base: f64) -> bool {
    let Some((j, previous)) = [1, 3]
        .into_iter()
        .filter_map(|j| fits[j].as_ref().map(|line| (j, line)))
        .find(|(_, line)| line.strength < 0.25)
    else {
        return false;
    };
    let mut levels = Vec::with_capacity(3);
    let mut low = f64::INFINITY;
    let mut high = f64::NEG_INFINITY;
    for (i, line) in fits.iter().enumerate() {
        if i == j {
            continue;
        }
        let Some(line) = line else { return false };
        if line.strength < 0.45 || line.points.len() < 60 {
            return false;
        }
        levels.push(line.base);
        low = low.min(line.slope);
        high = high.max(line.slope);
    }
    let level = crate::median(levels);
    if !(0.01..=0.05).contains(&(level - base)) || high - low > 0.005 {
        return false;
    }
    let sign = if j == 1 { -1. } else { 1. };
    let Some(line) = strips[j].fit(level, sign, strips[j].end) else {
        return false;
    };
    let slope = sign * (low + high) / 2.;
    if line.strength < 0.45
        || line.points.len() < 60
        || high.max(line.slope) - low.min(line.slope) > 0.005
        || line.depth(slope).abs_diff(previous.depth(slope)) > strips[j].size / 100
    {
        return false;
    }
    fits[j] = Some(line);
    true
}

fn fit_close_gate(
    image: &WorkingImage,
    limit: f64,
    strips: &[GateStrip; 4],
    rows: Option<FramePrior>,
    bases: [f64; 4],
    bright: bool,
) -> Option<DetectionEvaluation> {
    let (w, h) = (image.width, image.height);
    let base = bases[1];
    let signs = [1., -1., -1., 1.];
    let mut fits = [0, 1, 2, 3].map(|j| strips[j].fit(bases[j], signs[j], strips[j].end));
    let partial = fits.iter().any(Option::is_none);
    if bright
        && (partial
            || fits
                .iter()
                .flatten()
                .any(|e| e.base < 0.94 || e.strength < 0.48 || e.points.len() < 44))
    {
        return None;
    }
    // A pale sky can weaken one edge while almost every ray still
    // measures it. Keep the four line fits if their slopes agree. A
    // coarser faint-edge search can otherwise introduce extra tilt.
    let consistent = || {
        let mut slopes = (f64::INFINITY, f64::NEG_INFINITY);
        let mut strong = 0;
        for line in fits.iter().flatten() {
            if line.points.len() < 60 || line.strength < 0.18 {
                return false;
            }
            slopes.0 = slopes.0.min(line.slope);
            slopes.1 = slopes.1.max(line.slope);
            strong += usize::from(line.strength >= 0.45);
        }
        strong >= 3 && slopes.1 - slopes.0 <= 0.005
    };
    let weak = || fits.iter().flatten().any(|e| e.strength < 0.25) && !consistent();
    if rows.is_none() && (partial || (weak() && !remeasure_sky(strips, &mut fits, base))) {
        if let Some(hit) = faint_gate(image, strips, base, limit, partial) {
            return Some(hit);
        }
    }
    if partial {
        if rows.is_some() || (0..2).any(|j| fits[j].is_none() && fits[j + 2].is_none()) {
            return None;
        }
        let clear = fits.iter().flatten();
        let tilt = clear.clone().map(|e| e.weight * e.slope).sum::<f64>()
            / clear.clone().map(|e| e.weight).sum::<f64>();
        if tilt.abs() > 0.022
            || clear
                .clone()
                .any(|e| e.points.len() < 40 || e.strength < 0.25 || (e.slope - tilt).abs() > 0.005)
        {
            return None;
        }
        for j in 0..4 {
            if fits[j].is_none() {
                fits[j] = strips[j].trace(tilt, signs[j]);
            }
        }
    }
    let [a, b, c, d] = fits;
    let mut lines = [a?, b?, c?, d?];
    let geometry = |lines: &[GateLine; 4]| {
        let tilt = lines.iter().map(|e| e.weight * e.slope).sum::<f64>()
            / lines.iter().map(|e| e.weight).sum::<f64>();
        let depth: [usize; 4] = std::array::from_fn(|j| lines[j].depth(signs[j] * tilt));
        (tilt, depth)
    };
    // A wall parallel to the film edge may be stronger than a pale sky.
    // Reconsider a short frame only if an earlier step matches the clear
    // film on the other sides, with picture detail between the two steps.
    if !partial && !bright && rows.is_none() && [0, 2].iter().any(|&j| lines[j].base < base - 0.014)
    {
        let (tilt, d) = geometry(&lines);
        let [l, t, r, b] = d;
        if tilt.abs() > 0.022 || l + r >= w || t + b >= h {
            return None;
        }
        let missing = (h - t - b) as f64 * 1.5 - (w - l - r) as f64;
        if (6.0..=w as f64 * 0.02).contains(&missing) {
            for j in [0, 2] {
                if lines[j].base >= base - 0.014 || d[j] < 12 {
                    continue;
                }
                let end = (d[j] - 5).min(strips[j].end);
                let Some(outer) = strips[j].fit(base, signs[j], end) else {
                    continue;
                };
                let depth = outer.depth(tilt * signs[j]);
                if (outer.base - base).abs() < 0.012
                    && outer.base > lines[j].base + 0.012
                    && outer.strength >= 0.30
                    && outer.points.len() >= GATE_RAYS / 2
                    && (outer.slope - tilt).abs() <= 0.006
                    && depth + 6 <= d[j]
                    && ((d[j] - depth) as f64 - missing).abs() <= 3.
                    && strips[j].has_detail(depth + 4, tilt * signs[j])
                {
                    lines[j] = outer;
                    break;
                }
            }
        }
    }
    let mut bases = lines.each_ref().map(|e| e.base);
    bases.sort_unstable_by(f64::total_cmp);
    let tolerance = if rows.is_some() { 0.09 } else { 0.052 };
    if bases[3] - bases[usize::from(partial)] > tolerance
        || (partial && (bases[0] >= base - 0.1 || (bases[2] - base).abs() > tolerance))
        || lines.iter().filter(|e| e.points.len() >= 20).count() < 3
    {
        return None;
    }
    // A long run of well separated samples gives a more precise estimate
    // of tilt than a handful of points at one end of the negative.
    let (tilt, depth) = geometry(&lines);
    let angle = (tilt.atan().to_degrees() * 100.).round() / 100.;
    if tilt.abs() > 0.022
        || angle.abs() > limit.abs()
        || lines.iter().any(|e| (e.slope - tilt).abs() > 0.015)
    {
        return None;
    }
    let [left, top, r, b] = depth;
    let (right, bottom) = (w - r, h - b);
    let (fw, fh) = (right - left, bottom - top);
    let fraction = |d: usize, total: usize| (0.78..=0.965).contains(&(d as f64 / total as f64));
    let aspect_error = (fw as f64 / fh as f64 / 1.5 - 1.).abs();
    let size_matches = if let Some(prior) = rows {
        (35.0..=37.5).contains(&(fw as f64 / prior.scale))
            && (top as f64 - prior.low).abs() <= prior.tolerance
            && (bottom as f64 - prior.high).abs() <= prior.tolerance
    } else if bright {
        // Look just inside the transition. A second uniform strip all
        // around the frame is film, not image. Require a very close 3:2
        // fit and real scene variation along at least two sides.
        let textured = (0..4)
            .filter(|&j| strips[j].has_detail(depth[j] + 3, signs[j] * tilt))
            .count();
        textured >= 2
            && aspect_error < 0.01
            && (0.94..=0.98).contains(&(fw as f64 / w as f64))
            && (0.94..=0.98).contains(&(fh as f64 / h as f64))
            && lines.iter().all(|e| (e.slope - tilt).abs() <= 0.007)
    } else if fraction(fw, w) && fraction(fh, h) {
        true
    } else {
        // A very narrow rim leaves too little room to infer a missing
        // side. Accept it only with four coherent measured transitions.
        // Keep the entire density tolerance below clipping. Very pale
        // film goes through the bright-film check or the full search.
        !partial
            && base + 0.065 < 1.
            && (0.95..=0.99).contains(&(fw as f64 / w as f64))
            && (0.95..=0.99).contains(&(fh as f64 / h as f64))
            && aspect_error < 0.012
            && lines
                .iter()
                .all(|e| e.points.len() >= 32 && (e.slope - tilt).abs() <= 0.008)
            && lines.iter().filter(|e| e.strength >= 0.40).count() >= 3
            && (0..4)
                .filter(|&j| strips[j].has_detail(depth[j] + 3, signs[j] * tilt))
                .count()
                >= 2
    };
    if !size_matches || aspect_error >= (if partial { 0.008 } else { 0.018 }) {
        return None;
    }
    if lines.iter().any(|e| e.points.len() < 14)
        && (aspect_error > 0.008 || lines.iter().any(|e| (e.slope - tilt).abs() > 0.006))
    {
        return None;
    }
    let strength = lines.iter().map(|e| e.strength).sum::<f64>() / 4.;
    let support =
        lines.iter().map(|e| e.points.len()).sum::<usize>() as f64 / (4 * GATE_RAYS) as f64;
    let continuity = lines.iter().map(|e| e.strength).fold(1., f64::min);
    let mut depth = depth;
    if rows.is_none() && !bright && !(fraction(fw, w) && fraction(fh, h)) {
        for j in 0..4 {
            depth[j] = lines[j].corner_depth(tilt, signs[j], if j % 2 == 0 { h } else { w });
        }
    }
    for j in [1, 3] {
        depth[j] = strips[j].inner_envelope(depth[j], signs[j] * tilt, lines[j].base);
    }
    gate_evaluation(image, depth, angle, strength, support, continuity)
}

fn gate_evaluation(
    image: &WorkingImage,
    depth: [usize; 4],
    angle: f64,
    strength: f64,
    support: f64,
    continuity: f64,
) -> Option<DetectionEvaluation> {
    let (w, h) = (image.width, image.height);
    let [left, top, r, b] = depth;
    let (right, bottom) = (w - r, h - b);
    let (fw, fh) = (right - left, bottom - top);
    let texture = texture_score(
        image,
        left,
        top,
        right,
        bottom,
        &mut [0.; MAX_TEXTURE_SAMPLES],
    );
    if texture < 0.05 {
        return None;
    }
    let preset = format_preset("35mm");
    let aspect = aspect_score_for_ratios(fw, fh, preset.ratios);
    let center = center_score(left, top, right, bottom, w, h);
    let best = Candidate {
        left,
        top,
        right,
        bottom,
        angle_degrees: angle,
        confidence: 0.35 * aspect
            + 0.20 * center
            + 0.20 * strength
            + 0.15 * support
            + 0.10 * continuity,
        edge_score: strength,
        aspect_score: aspect,
        center_score: center,
        area_score: area_score_for_target((fw * fh) as f64 / (w * h) as f64, preset.area),
        texture_score: texture,
        symmetry_score: symmetry_score(left, top, right, bottom, w, h),
        inside_outside_score: inside_outside_score(image, left, top, right, bottom),
        edge_support_score: support,
        edge_continuity_score: continuity,
        stability_score: 0.,
        boundary_valid: true,
    };
    Some(DetectionEvaluation {
        best,
        candidate_count: 1,
        top_candidates: vec![best],
        evaluated_angle_count: 1,
    })
}
