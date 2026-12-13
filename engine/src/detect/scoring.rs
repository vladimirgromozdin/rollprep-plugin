fn border_luma_median(image: &WorkingImage) -> f64 {
    let step = (image.width.min(image.height) / 160).max(1);
    let mut values = Vec::new();

    let mut x = 0;
    while x < image.width {
        values.push(image.px(x, 0));
        values.push(image.px(x, image.height - 1));
        x += step;
    }

    let mut y = 0;
    while y < image.height {
        values.push(image.px(0, y));
        values.push(image.px(image.width - 1, y));
        y += step;
    }

    percentile(&values, 0.5)
}

/// Along each output row, both source coordinates are monotone. Their
/// intersection with the bilinear sampling domain is one contiguous span.
/// Search with the same floating-point expressions used for sampling so
/// pixels right on a boundary never depend on inverse rounding.
fn rotation_span(
    columns: &[(f64, f64)],
    (rx, ry): (f64, f64),
    (cx, cy): (f64, f64),
) -> std::ops::Range<usize> {
    let last = columns.len() - 1;
    let leftward = columns[0].0 > columns[last].0;
    let upward = columns[0].1 > columns[last].1;
    let before = |&(x, y): &(f64, f64)| {
        let sx = x + rx + cx;
        let sy = y + ry + cy;
        (if leftward { sx >= 2.0 * cx } else { sx < 0.0 })
            || (if upward { sy >= 2.0 * cy } else { sy < 0.0 })
    };
    let after = |&(x, y): &(f64, f64)| {
        let sx = x + rx + cx;
        let sy = y + ry + cy;
        (if leftward { sx < 0.0 } else { sx >= 2.0 * cx })
            || (if upward { sy < 0.0 } else { sy >= 2.0 * cy })
    };
    let start = if before(&columns[0]) {
        columns.partition_point(before)
    } else {
        0
    };
    let end = if after(&columns[last]) {
        columns.partition_point(|c| !after(c))
    } else {
        columns.len()
    };
    start..end.max(start)
}

fn rotate_working_image(image: &WorkingImage, angle_degrees: f64, fill_luma: f64) -> WorkingImage {
    if angle_degrees.abs() < 1e-9 {
        return image.clone();
    }
    let width = image.width;
    let height = image.height;
    if width < 2 || height < 2 || !angle_degrees.is_finite() {
        return WorkingImage {
            width,
            height,
            luma: vec![fill_luma; width * height],
        };
    }
    let cx = (width - 1) as f64 / 2.0;
    let cy = (height - 1) as f64 / 2.0;
    let radians = angle_degrees.to_radians();
    let co = radians.cos();
    let si = radians.sin();
    let columns: Vec<_> = (0..width)
        .map(|x| {
            let dx = x as f64 - cx;
            (co * dx, -si * dx)
        })
        .collect();
    let runs = RotationRuns::new(co, si, width, height);
    let mut luma = Vec::with_capacity(width * height);
    for y in 0..height {
        let dy = y as f64 - cy;
        let (rx, ry) = (si * dy, co * dy);
        let span = rotation_span(&columns, (rx, ry), (cx, cy));
        luma.resize(y * width + span.start, fill_luma);
        if let Some(runs) = &runs {
            runs.sample(
                &image.luma,
                width,
                &columns[span],
                (rx, ry),
                (cx, cy),
                &mut luma,
            );
        } else {
            let (groups, tail) = columns[span].as_chunks::<2>();
            luma.extend(
                groups
                    .iter()
                    .flat_map(|group| rotation_pair(image, group, (rx, ry), (cx, cy))),
            );
            for &point in tail {
                luma.extend(rotation_samples(image, &[point], (rx, ry), (cx, cy)));
            }
        }
        luma.resize((y + 1) * width, fill_luma);
    }
    WorkingImage {
        width,
        height,
        luma,
    }
}

/// Within a run, successive output pixels advance one source column
/// and stay on the same pair of source rows. Interpolate directly from
/// these two slices without gathering and converting two indices per pixel.
struct RotationRuns {
    x_period: f64,
    y_period: f64,
    upward: bool,
}

impl RotationRuns {
    fn new(co: f64, si: f64, width: usize, height: usize) -> Option<Self> {
        // A row boundary every eight samples or less leaves little SIMD work.
        // Also exclude near-level turns where rounding could make an x step
        // exceed one. The column product and two additions have magnitudes
        // below 2M, M=max(width,height). Allow 32M eps for both endpoints.
        let margin = 32.0 * f64::EPSILON * width.max(height) as f64;
        if co <= 0.0 || co >= 1.0 - margin || si.abs() > 0.125 {
            return None;
        }
        Some(Self {
            x_period: 1.0 / (1.0 - co),
            y_period: 1.0 / si.abs(),
            upward: si > 0.0,
        })
    }

    #[inline]
    fn next(
        &self,
        columns: &[(f64, f64)],
        (rx, ry): (f64, f64),
        (cx, cy): (f64, f64),
    ) -> (f64, f64, usize) {
        let (sx, sy) = (columns[0].0 + rx + cx, columns[0].1 + ry + cy);
        let (x0, y0) = (sx.floor(), sy.floor());
        let dx = (sx - x0) * self.x_period;
        let distance = if self.upward { sy - y0 } else { y0 + 1.0 - sy };
        let dy = distance * self.y_period;
        // The inverse slopes only predict a length. Check the last point
        // with the exact forward arithmetic. Since floor(sx) increases by
        // at most one and sy is monotone, this proves every interior cell.
        let mut last = (dx.min(dy) as usize).min(columns.len() - 1);
        while last > 0 {
            let (xx, xy) = columns[last];
            if xx + rx + cx >= x0 + last as f64 && (xy + ry + cy).floor() == y0 {
                break;
            }
            last -= 1;
        }
        (x0, y0, last + 1)
    }

    // Keep source and destination independent for the vectorized inner loop.
    #[inline(never)]
    fn sample(
        &self,
        luma: &[f64],
        width: usize,
        mut columns: &[(f64, f64)],
        (rx, ry): (f64, f64),
        (cx, cy): (f64, f64),
        out: &mut Vec<f64>,
    ) {
        while !columns.is_empty() {
            let (x0, y0, n) = self.next(columns, (rx, ry), (cx, cy));
            let (group, rest) = columns.split_at(n);
            let i = (y0 as u32 as usize) * width + x0 as u32 as usize;
            let strip = &luma[i..i + width + n + 1];
            let cells = strip.windows(2).zip(strip[width..].windows(2));
            out.extend(group.iter().zip(cells).map(|(&(xx, xy), (top, bottom))| {
                let sx = xx + rx + cx;
                let fx = sx - sx.floor();
                let fy = xy + ry + cy - y0;
                ((1.0 - fx) * top[0] + fx * top[1]) * (1.0 - fy)
                    + ((1.0 - fx) * bottom[0] + fx * bottom[1]) * fy
            }));
            columns = rest;
        }
    }
}

/// Keep paired source offsets in registers until both are ready. Each
/// coordinate is bounded by the working image, so each product and sum
/// fits in u32. Use the same interpolation as the portable path.
#[inline]
fn rotation_pair(
    image: &WorkingImage,
    columns: &[(f64, f64); 2],
    (rx, ry): (f64, f64),
    (cx, cy): (f64, f64),
) -> [f64; 2] {
    #[cfg(not(all(
        target_arch = "aarch64",
        target_feature = "neon",
        target_endian = "little"
    )))]
    return rotation_samples(image, columns, (rx, ry), (cx, cy));

    #[cfg(all(
        target_arch = "aarch64",
        target_feature = "neon",
        target_endian = "little"
    ))]
    {
        const { assert!(MAX_WORKING_DIMENSION <= u16::MAX as usize) }
        let width = image.width as u32 as usize;
        let coords = columns.map(|(xx, xy)| (xx + rx + cx, xy + ry + cy));
        // SAFETY: NEON is enabled at compile time. Only register operations
        // are used here. Both source slices remain bounds checked below.
        let indices = unsafe {
            use std::arch::aarch64::*;
            // Low words of the two u64 lanes occupy words 0 and 2.
            let pair = |a, b| {
                let v = vsetq_lane_f64::<1>(b, vdupq_n_f64(a));
                vreinterpretq_u32_u64(vcvtq_u64_f64(v))
            };
            let x = pair(coords[0].0, coords[1].0);
            let y = pair(coords[0].1, coords[1].1);
            let offsets = vmlaq_n_u32(x, y, width as u32);
            [vgetq_lane_u32::<0>(offsets), vgetq_lane_u32::<2>(offsets)]
        };
        let samples = indices.map(|i| {
            let i = i as usize;
            &image.luma[i..i + width + 2]
        });
        mix_samples(width, coords, samples)
    }
}

#[inline]
fn rotation_samples<const N: usize>(
    image: &WorkingImage,
    columns: &[(f64, f64); N],
    (rx, ry): (f64, f64),
    (cx, cy): (f64, f64),
) -> [f64; N] {
    let width = image.width;
    let coords = columns.map(|(xx, xy)| (xx + rx + cx, xy + ry + cy));
    let samples = coords.map(|(sx, sy)| {
        // Source dimensions are u32, and working images are smaller still.
        // Narrow conversions avoid software u64 saturation on Intel.
        let i = (sy as u32 as usize) * width + sx as u32 as usize;
        &image.luma[i..i + width + 2]
    });
    mix_samples(width, coords, samples)
}

/// The clipped coordinates are nonnegative, so floor gives the original
/// integer pixel exactly without an integer-to-double round trip.
#[inline]
fn mix_samples<const N: usize>(
    width: usize,
    coords: [(f64, f64); N],
    samples: [&[f64]; N],
) -> [f64; N] {
    std::array::from_fn(|j| {
        let (sx, sy) = coords[j];
        let fx = sx - sx.floor();
        let fy = sy - sy.floor();
        let p = samples[j];
        ((1.0 - fx) * p[0] + fx * p[1]) * (1.0 - fy)
            + ((1.0 - fx) * p[width] + fx * p[width + 1]) * fy
    })
}

#[cfg(test)]
mod rotation_tests {
    use super::*;

    #[test]
    fn rotation_pairs_match_the_scalar_sampler_across_the_angle_sweep() {
        for width in (2..=17).chain([63, 64, 65, 1199, 1200]) {
            let height = 19 + width % 2;
            let image = WorkingImage {
                width,
                height,
                luma: (0..width * height)
                    .map(|i| ((i * 5743) % 65521) as f64 / 65521.0)
                    .collect(),
            };
            let cx = (width - 1) as f64 / 2.0;
            let cy = (height - 1) as f64 / 2.0;
            for angle in (-48..=48)
                .map(|k| k as f64 * 0.25)
                .chain([1e-9, -1e-9, -0.371, 11.99, -90.0, 179.0])
            {
                let co = angle.to_radians().cos();
                let si = angle.to_radians().sin();
                let columns: Vec<_> = (0..width)
                    .map(|x| (co * (x as f64 - cx), -si * (x as f64 - cx)))
                    .collect();
                let expected = bilinear_sampler(&image, angle, -1.0);
                for y in 0..height {
                    let dy = y as f64 - cy;
                    let row = (si * dy, co * dy);
                    let span = rotation_span(&columns, row, (cx, cy));
                    for (i, pair) in columns[span.clone()].as_chunks::<2>().0.iter().enumerate() {
                        let x = span.start + i * 2;
                        let actual = rotation_pair(&image, pair, row, (cx, cy));
                        assert_eq!(
                            actual.map(f64::to_bits),
                            [expected(x, y), expected(x + 1, y)].map(f64::to_bits),
                            "{width}×{height} {angle}° at {x},{y}"
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn contiguous_rotation_runs_match_every_source_cell_and_weight() {
        let fill = -1.0;
        for width in (2..=17).chain([63, 64, 65, 1199, 1200]) {
            let height = 31 + width % 2;
            let image = WorkingImage {
                width,
                height,
                luma: (0..width * height)
                    .map(|i| ((i * 5743) % 65521) as f64 / 65521.0)
                    .collect(),
            };
            let cx = (width - 1) as f64 / 2.0;
            let cy = (height - 1) as f64 / 2.0;
            for angle in (-48..=48)
                .map(|k| k as f64 * 0.25)
                .chain([1e-9, -1e-9, 0.0003, -0.371, 11.99, -90.0, 179.0])
            {
                let co = angle.to_radians().cos();
                let si = angle.to_radians().sin();
                let columns: Vec<_> = (0..width)
                    .map(|x| (co * (x as f64 - cx), -si * (x as f64 - cx)))
                    .collect();
                let expected = bilinear_sampler(&image, angle, fill);
                let turned = rotate_working_image(&image, angle, fill);
                let runs = RotationRuns::new(co, si, width, height);
                if angle.abs() == 1.0 {
                    assert!(runs.is_some());
                }
                if angle.abs() == 1e-9 || angle.abs() == 12.0 {
                    assert!(runs.is_none());
                }
                for y in 0..height {
                    let dy = y as f64 - cy;
                    let row = (si * dy, co * dy);
                    for x in 0..width {
                        assert_eq!(
                            turned.px(x, y).to_bits(),
                            expected(x, y).to_bits(),
                            "{width}×{height} {angle}° at {x},{y}"
                        );
                    }
                    let Some(runs) = &runs else { continue };
                    let span = rotation_span(&columns, row, (cx, cy));
                    let mut rest = &columns[span];
                    while !rest.is_empty() {
                        let (x0, y0, n) = runs.next(rest, row, (cx, cy));
                        assert!(n > 0 && n <= rest.len());
                        for (i, &(xx, xy)) in rest[..n].iter().enumerate() {
                            assert_eq!((xx + row.0 + cx).floor(), x0 + i as f64);
                            assert_eq!((xy + row.1 + cy).floor(), y0);
                        }
                        rest = &rest[n..];
                    }
                }
            }
        }
    }

    #[test]
    fn clipped_rows_match_the_reference_at_every_pixel() {
        let fill = -0.75;
        for (width, height) in [
            (1, 1),
            (1, 9),
            (12, 1),
            (2, 2),
            (7, 5),
            (72, 131),
            (321, 99),
            (800, 533),
        ] {
            let image = WorkingImage {
                width,
                height,
                luma: (0..width * height)
                    .map(|i| (i * 43 % 251) as f64 / 251.0)
                    .collect(),
            };
            let cx = (width - 1) as f64 / 2.0;
            let cy = (height - 1) as f64 / 2.0;
            for angle in [
                0.0_f64, 1e-10, 1e-9, -0.125, 0.25, -2.37, 7.0, -12.0, 90.0, 175.0, 270.0,
            ] {
                let expected = bilinear_sampler(&image, angle, fill);
                let turned = rotate_working_image(&image, angle, fill);
                let co = angle.to_radians().cos();
                let si = angle.to_radians().sin();
                let cols: Vec<_> = (0..width)
                    .map(|x| {
                        let dx = x as f64 - cx;
                        (co * dx, -si * dx)
                    })
                    .collect();
                for y in 0..height {
                    let dy = y as f64 - cy;
                    let span = rotation_span(&cols, (si * dy, co * dy), (cx, cy));
                    for x in 0..width {
                        let sample = expected(x, y);
                        if angle.abs() >= 1e-9 {
                            assert_eq!(
                                span.contains(&x),
                                sample != fill,
                                "{width}×{height} {angle}° at {x},{y}"
                            );
                        }
                        assert_eq!(
                            turned.px(x, y).to_bits(),
                            sample.to_bits(),
                            "{width}×{height} {angle}° at {x},{y}"
                        );
                    }
                }
            }
        }
    }
}

fn edge_profiles(image: &WorkingImage) -> (Vec<f64>, Vec<f64>) {
    let width = image.width;
    let height = image.height;
    let (mut row_edges, mut col_edges) = accumulate_edge_differences(image);
    for total in row_edges.iter_mut().skip(1) {
        *total = total.abs() / width as f64;
    }
    for total in col_edges.iter_mut().skip(1) {
        *total = total.abs() / height as f64;
    }

    let radius = (width.min(height) / 250).max(2);
    (
        moving_average(&row_edges, radius),
        moving_average(&col_edges, radius),
    )
}

/// Four independent row sums can advance together. Each row still adds
/// left to right and each column top to bottom, including the tail rows.
fn accumulate_edge_differences(image: &WorkingImage) -> (Vec<f64>, Vec<f64>) {
    const ROWS: usize = 4;
    let mut row_edges = vec![0.0; image.height];
    let mut col_edges = vec![0.0; image.width];
    let (blocks, tail) = row_edges.as_chunks_mut::<ROWS>();
    for (i, dst) in blocks.iter_mut().enumerate() {
        *dst = sum_edge_rows(image, i * ROWS, &mut col_edges);
    }
    for (i, dst) in tail.iter_mut().enumerate() {
        *dst = sum_edge_rows::<1>(image, blocks.len() * ROWS + i, &mut col_edges)[0];
    }
    (row_edges, col_edges)
}

#[inline]
fn sum_edge_rows<const N: usize>(image: &WorkingImage, first: usize, cols: &mut [f64]) -> [f64; N] {
    let width = image.width;
    let line = |y: usize| &image.luma[y * width..(y + 1) * width];
    // Row zero compares to itself. It contributes only horizontal edges.
    let prev = line(first.saturating_sub(1));
    let rows: [_; N] = std::array::from_fn(|i| line(first + i));
    let mut totals = [0.0; N];
    for x in 0..width {
        let mut above = prev[x];
        for i in 0..N {
            let value = rows[i][x];
            totals[i] += value - above;
            if x > 0 {
                cols[x] += value - rows[i][x - 1];
            }
            above = value;
        }
    }
    totals
}

#[cfg(test)]
mod profile_tests {
    use super::*;

    #[test]
    fn edge_sums_preserve_every_addition_in_order() {
        for (width, height) in [
            (1, 1),
            (12, 1),
            (1, 13),
            (2, 2),
            (5, 4),
            (7, 5),
            (9, 6),
            (64, 17),
            (800, 533),
            (1200, 799),
        ] {
            let image = WorkingImage {
                width,
                height,
                luma: (0..width * height)
                    .map(|i| (i * 43 % 251) as f64 / 251.0)
                    .collect(),
            };
            let (rows, cols) = accumulate_edge_differences(&image);
            assert_eq!(rows[0], 0.0);
            assert_eq!(cols[0], 0.0);
            for (y, &total) in rows.iter().enumerate().skip(1) {
                let mut expected = 0.0_f64;
                for x in 0..width {
                    expected += image.px(x, y) - image.px(x, y - 1);
                }
                assert_eq!(
                    total.to_bits(),
                    expected.to_bits(),
                    "row {y} of {width}x{height}"
                );
            }
            for (x, &total) in cols.iter().enumerate().skip(1) {
                let mut expected = 0.0_f64;
                for y in 0..height {
                    expected += image.px(x, y) - image.px(x - 1, y);
                }
                assert_eq!(
                    total.to_bits(),
                    expected.to_bits(),
                    "column {x} of {width}x{height}"
                );
            }
        }
    }
}

fn moving_average(values: &[f64], radius: usize) -> Vec<f64> {
    if radius == 0 || values.len() <= 2 {
        return values.to_vec();
    }

    let mut output = vec![0.0; values.len()];
    for index in 0..values.len() {
        let start = index.saturating_sub(radius);
        let end = (index + radius + 1).min(values.len());
        output[index] = values[start..end].iter().sum::<f64>() / (end - start) as f64;
    }
    output
}

fn percentile(values: &[f64], pct: f64) -> f64 {
    if values.is_empty() {
        return 0.0;
    }
    // Selecting the one value needed gives the same result as sorting the
    // whole list and indexing it, in linear time.
    let index = (((values.len() - 1) as f64 * pct).round() as usize).min(values.len() - 1);
    let mut scratch = values.to_vec();
    let (_, value, _) = scratch.select_nth_unstable_by(index, |a, b| a.total_cmp(b));
    *value
}

fn peak_positions(profile: &[f64], limit: usize) -> Vec<usize> {
    if profile.len() < 8 {
        return Vec::new();
    }

    let margin = 2;
    let threshold = (percentile(profile, 0.50) * 0.5).max(0.0005);
    let mut peaks = Vec::<(f64, usize)>::new();

    for index in margin..profile.len().saturating_sub(margin) {
        let value = profile[index];
        if value >= threshold && value >= profile[index - 1] && value >= profile[index + 1] {
            peaks.push((value, index));
        }
    }

    peaks.sort_by(|a, b| b.0.total_cmp(&a.0));
    let min_distance = ((profile.len() as f64 * 0.008) as usize).max(3);
    let mut selected = Vec::new();

    // Preserve weak frame edges beside strong scene detail elsewhere in the scan.
    let sections = (limit / 2).max(1);
    for section in 0..sections {
        let mut count = 0;
        for (_, index) in &peaks {
            if index * sections / profile.len() != section {
                continue;
            }
            if selected
                .iter()
                .all(|existing: &usize| existing.abs_diff(*index) >= min_distance)
            {
                selected.push(*index);
                count += 1;
            }
            if count == 2 || selected.len() == limit {
                break;
            }
        }
        if selected.len() == limit {
            break;
        }
    }

    for (_, index) in peaks {
        if selected.len() >= limit {
            break;
        }
        if selected
            .iter()
            .all(|existing: &usize| existing.abs_diff(index) >= min_distance)
        {
            selected.push(index);
        }
        if selected.len() >= limit {
            break;
        }
    }

    // A very narrow border can put a strong peak just beyond the
    // searchable range after smoothing. Add the nearest safe position
    // only if no regular peak can already fit it. Preserve all originals.
    let radius = ((profile.len() as f64 * 0.015) as usize).max(5);
    for (pos, inward, outward) in [
        (margin, margin + 1, margin - 1),
        (profile.len() - 3, profile.len() - 4, profile.len() - 2),
    ] {
        if profile[pos] >= threshold.max(0.025)
            && profile[pos] >= profile[inward]
            && profile[pos] < profile[outward]
            && selected.iter().all(|other| other.abs_diff(pos) > radius)
        {
            selected.push(pos);
        }
    }

    selected.sort_unstable();
    selected
}

/// `values` is scratch space shared by every rectangle for this format.
/// A span of 71 gives the largest sample count. At 72 the stride becomes
/// two, and each subsequent stride increase keeps the count below 71.
const MAX_TEXTURE_SAMPLES: usize = 71 * 71;

fn texture_score(
    image: &WorkingImage,
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
    values: &mut [f64],
) -> f64 {
    let width = (right - left).max(1);
    let height = (bottom - top).max(1);
    let inset_x = ((width as f64 * 0.08).round() as usize).max(1);
    let inset_y = ((height as f64 * 0.08).round() as usize).max(1);
    let sample_left = (left + inset_x).min(right - 1);
    let sample_right = (right - inset_x).max(sample_left + 1);
    let sample_top = (top + inset_y).min(bottom - 1);
    let sample_bottom = (bottom - inset_y).max(sample_top + 1);
    let step_x = ((sample_right - sample_left) / 36).max(1);
    let step_y = ((sample_bottom - sample_top) / 36).max(1);

    let cols = (sample_right - sample_left).div_ceil(step_x);
    let rows = (sample_bottom - sample_top).div_ceil(step_y);
    let values = &mut values[..cols * rows];
    let mut sum = -0.0;
    for (y, out) in (sample_top..sample_bottom)
        .step_by(step_y)
        .zip(values.chunks_exact_mut(cols))
    {
        let mut x = y * image.width + sample_left;
        for value in out {
            let pixel = image.luma[x];
            sum += pixel;
            *value = pixel;
            x += step_x;
        }
    }

    if values.len() < 2 {
        return 0.0;
    }

    let mean = sum / values.len() as f64;
    let variance = values
        .iter()
        .map(|value| {
            let delta = value - mean;
            delta * delta
        })
        .sum::<f64>()
        / values.len() as f64;

    clamp(variance.sqrt() / 0.18, 0.0, 1.0)
}

fn band_values(
    image: &WorkingImage,
    left: isize,
    top: isize,
    right: isize,
    bottom: isize,
    step: usize,
) -> Vec<f64> {
    if left >= right || top >= bottom {
        return Vec::new();
    }

    let start_y = top.max(0) as usize;
    let end_y = bottom.min(image.height as isize).max(0) as usize;
    let start_x = left.max(0) as usize;
    let end_x = right.min(image.width as isize).max(0) as usize;
    let step = step.max(1);
    let mut values = Vec::new();

    let mut y = start_y;
    while y < end_y {
        let mut x = start_x;
        while x < end_x {
            values.push(image.px(x, y));
            x += step;
        }
        y += step;
    }

    values
}

/// The mean of the pixels `band_values` returns, added up in the same order,
/// without building the list. `None` when the band holds no pixel.
fn band_mean(
    image: &WorkingImage,
    left: isize,
    top: isize,
    right: isize,
    bottom: isize,
    step: usize,
) -> Option<f64> {
    if left >= right || top >= bottom {
        return None;
    }

    let start_y = top.max(0) as usize;
    let end_y = bottom.min(image.height as isize).max(0) as usize;
    let start_x = left.max(0) as usize;
    let end_x = right.min(image.width as isize).max(0) as usize;
    let step = step.max(1);
    // Same starting value as the standard library's float sum.
    let mut total = -0.0_f64;
    let mut count = 0_usize;

    let mut y = start_y;
    while y < end_y {
        let row = &image.luma[y * image.width..(y + 1) * image.width];
        let mut x = start_x;
        while x < end_x {
            total += row[x];
            count += 1;
            x += step;
        }
        y += step;
    }

    if count == 0 {
        None
    } else {
        Some(total / count as f64)
    }
}

fn mean_abs_delta(a: Option<f64>, b: Option<f64>) -> f64 {
    match (a, b) {
        (Some(mean_a), Some(mean_b)) => (mean_a - mean_b).abs(),
        _ => 0.0,
    }
}

/// Interleave the four independent sums, keeping the pixels within each
/// band in row-major order. Used only when all four bands are in bounds.
fn band_means(
    image: &WorkingImage,
    starts: [usize; 4],
    width: usize,
    height: usize,
    step: usize,
) -> [f64; 4] {
    let mut totals = [-0.0; 4];
    for y in (0..height).step_by(step) {
        let row = y * image.width;
        for x in (0..width).step_by(step) {
            for i in 0..4 {
                totals[i] += image.luma[starts[i] + row + x];
            }
        }
    }
    let n = (height.div_ceil(step) * width.div_ceil(step)) as f64;
    totals.map(|v| v / n)
}

fn inside_outside_score(
    image: &WorkingImage,
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
) -> f64 {
    let width = (right - left).max(1);
    let height = (bottom - top).max(1);
    let band = ((width.min(height) as f64 * 0.035) as isize).max(3);
    let step = (width.min(height) / 80).max(1);
    let left = left as isize;
    let top = top as isize;
    let right = right as isize;
    let bottom = bottom as isize;

    let contrasts = |starts: [(isize, isize); 4], w: isize, h: isize| {
        if starts.iter().all(|&(x, y)| {
            x >= 0 && y >= 0 && x + w <= image.width as isize && y + h <= image.height as isize
        }) {
            let positions = starts.map(|(x, y)| y as usize * image.width + x as usize);
            let [a, b, c, d] = band_means(image, positions, w as usize, h as usize, step);
            [(a - b).abs(), (c - d).abs()]
        } else {
            // Clipping at the canvas changes the sample count for each band.
            let [a, b, c, d] = starts.map(|(x, y)| band_mean(image, x, y, x + w, y + h, step));
            [mean_abs_delta(a, b), mean_abs_delta(c, d)]
        }
    };
    let vertical = [left, left - band, right - band, right].map(|x| (x, top));
    let horizontal = [top, top - band, bottom - band, bottom].map(|y| (left, y));
    let total = contrasts(vertical, band, bottom - top)
        .into_iter()
        .chain(contrasts(horizontal, right - left, band))
        .map(|delta| clamp(delta / 0.18, 0.0, 1.0))
        .sum::<f64>();
    clamp(total / 4.0, 0.0, 1.0)
}

fn profile_support(profile: &[f64], index: usize, start: usize, end: usize, norm: f64) -> f64 {
    if index >= profile.len() || end <= start {
        return 0.0;
    }
    clamp(profile[index] / norm.max(1e-6), 0.0, 1.0)
}

fn edge_support_score(
    row_edges: &[f64],
    col_edges: &[f64],
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
    edge_norm: f64,
) -> f64 {
    let scores = [
        profile_support(col_edges, left, top, bottom, edge_norm),
        profile_support(col_edges, right, top, bottom, edge_norm),
        profile_support(row_edges, top, left, right, edge_norm),
        profile_support(row_edges, bottom, left, right, edge_norm),
    ];
    scores.iter().sum::<f64>() / scores.len() as f64
}

fn profile_continuity(profile: &[f64], index: usize, norm: f64) -> f64 {
    if index >= profile.len() {
        return 0.0;
    }
    let radius = (profile.len() / 300).max(2);
    let start = index.saturating_sub(radius);
    let end = (index + radius + 1).min(profile.len());
    let values = &profile[start..end];
    if values.is_empty() {
        return 0.0;
    }
    let threshold = (norm * 0.45).max(0.015);
    let supported = values.iter().filter(|value| **value >= threshold).count();
    supported as f64 / values.len() as f64
}

fn edge_continuity_score(
    row_edges: &[f64],
    col_edges: &[f64],
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
    edge_norm: f64,
) -> f64 {
    let scores = [
        profile_continuity(col_edges, left, edge_norm),
        profile_continuity(col_edges, right, edge_norm),
        profile_continuity(row_edges, top, edge_norm),
        profile_continuity(row_edges, bottom, edge_norm),
    ];
    clamp(scores.iter().sum::<f64>() / scores.len() as f64, 0.0, 1.0)
}

fn cheap_score(edge: f64, aspect: f64, center: f64, area: f64) -> f64 {
    0.30 * edge + 0.50 * aspect + 0.10 * center + 0.10 * area
}

fn cheap_variant_candidates(
    image: &WorkingImage,
    profile: &AngleProfile,
    angle_degrees: f64,
    preset: FormatPreset,
) -> Vec<Candidate> {
    let (kept, _) = shortlist(
        image,
        profile,
        preset,
        angle_penalty(angle_degrees),
        MAX_DIAGNOSTIC_CANDIDATES,
    );
    kept.into_iter()
        .map(|rect| geometry_candidate(image, profile, rect, angle_degrees, preset))
        .collect()
}

fn with_prior_positions(
    mut peaks: Vec<usize>,
    prior: Option<FramePrior>,
    vertical: bool,
    limit: usize,
) -> Vec<usize> {
    if let Some(prior) = prior.filter(|p| p.vertical == vertical) {
        for value in [prior.low, prior.high] {
            let index = value.round();
            if index >= 2.0 && index < (limit as f64) - 2.0 {
                let index = index as usize;
                if !peaks.iter().any(|p| p.abs_diff(index) <= 2) {
                    peaks.push(index);
                }
            }
        }
        peaks.sort_unstable();
    }
    peaks
}

/// Edge profile along the axis the perforation prior does not fix, measured
/// only between the predicted frame edges: the hole rows and the rebate
/// beside them would otherwise swamp the faint edges of a pale frame.
fn prior_band_profile(image: &WorkingImage, prior: FramePrior) -> Vec<f64> {
    let span = prior.high - prior.low;
    let start = (prior.low + span * 0.08).round().max(1.0) as usize;
    let end = (prior.high - span * 0.08).round() as usize;
    let (lines, length) = if prior.vertical {
        (image.width, image.height)
    } else {
        (image.height, image.width)
    };
    let mut profile = vec![0.0_f64; length];
    if end <= start + 4 || end > lines {
        return profile;
    }
    for line in start..end {
        for along in 1..length {
            let (a, b) = if prior.vertical {
                (image.px(line, along), image.px(line, along - 1))
            } else {
                (image.px(along, line), image.px(along - 1, line))
            };
            profile[along] += a - b;
        }
    }
    for value in profile.iter_mut() {
        *value = value.abs() / (end - start) as f64;
    }
    moving_average(&profile, (image.width.min(image.height) / 250).max(2))
}

fn with_band_peaks(
    mut peaks: Vec<usize>,
    image: &WorkingImage,
    prior: Option<FramePrior>,
    vertical: bool,
) -> Vec<usize> {
    if let Some(prior) = prior.filter(|p| p.vertical != vertical) {
        for index in peak_positions(&prior_band_profile(image, prior), 8) {
            if !peaks.iter().any(|p| p.abs_diff(index) <= 2) {
                peaks.push(index);
            }
        }
        peaks.sort_unstable();
    }
    peaks
}

/// A rectangle in working coordinates. Each retained geometry uses eight
/// bytes, including when a second pass needs the remaining shortlist.
#[derive(Clone, Copy, PartialEq, Eq)]
struct Preliminary([u16; 4]);

// These are internal pixel coordinates. Mix one bounded 64-bit key
// per lookup. HashMap still compares all four coordinates on collisions.
#[derive(Default)]
struct RectHasher(u64);

impl std::hash::Hasher for RectHasher {
    fn finish(&self) -> u64 {
        self.0
    }

    fn write(&mut self, bytes: &[u8]) {
        for &byte in bytes {
            self.0 = self.0.rotate_left(5) ^ u64::from(byte);
        }
    }

    fn write_u64(&mut self, key: u64) {
        self.0 = key.wrapping_mul(0x9E37_79B9_7F4A_7C15).rotate_right(39);
    }
}

impl std::hash::Hash for Preliminary {
    fn hash<H: std::hash::Hasher>(&self, state: &mut H) {
        state.write_u64(self.packed());
    }
}

impl Preliminary {
    fn packed(self) -> u64 {
        let [l, t, r, b] = self.0.map(u64::from);
        l | (t << 16) | (r << 32) | (b << 48)
    }

    fn new(left: usize, top: usize, right: usize, bottom: usize) -> Self {
        const { assert!(MAX_WORKING_DIMENSION <= u16::MAX as usize) }
        Self([left, top, right, bottom].map(|v| v as u16))
    }

    fn bounds(self) -> (usize, usize, usize, usize) {
        let [l, t, r, b] = self.0.map(usize::from);
        (l, t, r, b)
    }
}

/// What one turned image offers every film format: its edge profiles and the
/// edge positions that rectangles are built from.
struct AngleProfile {
    row_edges: Vec<f64>,
    col_edges: Vec<f64>,
    x_peaks: Vec<usize>,
    y_peaks: Vec<usize>,
    edge_norm: f64,
}

fn angle_profile(image: &WorkingImage, prior: Option<FramePrior>) -> AngleProfile {
    let (row_edges, col_edges) = edge_profiles(image);
    let x_peaks = with_prior_positions(peak_positions(&col_edges, 32), prior, true, image.width);
    let x_peaks = with_band_peaks(x_peaks, image, prior, true);
    let y_peaks = with_prior_positions(peak_positions(&row_edges, 32), prior, false, image.height);
    let y_peaks = with_band_peaks(y_peaks, image, prior, false);
    let edge_norm = percentile(&row_edges, 0.95)
        .max(percentile(&col_edges, 0.95))
        .max(1e-6);
    AngleProfile {
        row_edges,
        col_edges,
        x_peaks,
        y_peaks,
        edge_norm,
    }
}

/// The parts of a rectangle's score that depend only on the turned image, not
/// on the film format.
#[derive(Default)]
struct RectMetrics {
    // Most candidates fail the initial screen. Record just the key for
    // those, storing the full scores only when ranking actually needs them.
    index: HashMap<Preliminary, Option<u32>, std::hash::BuildHasherDefault<RectHasher>>,
    measured: Vec<RectDetails>,
}

#[derive(Clone, Copy)]
struct RectDetails {
    boundary: [f64; 4],
    band_score: Option<f64>,
    texture: Option<f64>,
    support: f64,
    continuity: f64,
    /// Measured only for rectangles that score well enough to need it.
    mask_ring: Option<bool>,
}

/// Everything already worked out for one turn angle of a photo. Film formats
/// shortlist many of the same rectangles, and the wider second pass repeats
/// the first, so measurements are kept and looked up instead of redone.
struct AngleMemo {
    profile: AngleProfile,
    metrics: RectMetrics,
    // Both passes rank identical proposals. Only a truncated first pass
    // needs its list again, and the same angle owns it until that retry.
    interrupted: Vec<(FormatPreset, Vec<Preliminary>, usize)>,
}

/// Pair each edge with possible opposite edges once per axis. The pairs stay
/// in discovery order so tied scores rank exactly as in the nested search.
fn spans(peaks: &[usize], length: usize) -> Vec<(usize, usize)> {
    let mut pairs = Vec::new();
    for (i, &start) in peaks.iter().enumerate() {
        for &end in &peaks[i + 1..] {
            let span = end - start;
            if span >= length / 4 && span as f64 <= length as f64 * 0.995 {
                pairs.push((start, end));
            }
        }
    }
    pairs
}

fn geometry_candidate(
    image: &WorkingImage,
    profile: &AngleProfile,
    rect: Preliminary,
    angle_degrees: f64,
    preset: FormatPreset,
) -> Candidate {
    let (left, top, right, bottom) = rect.bounds();
    let width = right - left;
    let height = bottom - top;
    let aspect = aspect_score_for_ratios(width, height, preset.ratios);
    let area_ratio = (width * height) as f64 / (image.width * image.height) as f64;
    let area = area_score_for_target(area_ratio, preset.area);
    let edge = clamp(
        (profile.col_edges[left]
            + profile.col_edges[right]
            + profile.row_edges[top]
            + profile.row_edges[bottom])
            / (4.0 * profile.edge_norm),
        0.0,
        1.0,
    );
    let center = center_score(left, top, right, bottom, image.width, image.height);
    Candidate {
        left,
        top,
        right,
        bottom,
        angle_degrees,
        confidence: cheap_score(edge, aspect, center, area),
        edge_score: edge,
        aspect_score: aspect,
        center_score: center,
        area_score: area,
        texture_score: 0.0,
        symmetry_score: symmetry_score(left, top, right, bottom, image.width, image.height),
        inside_outside_score: 0.0,
        edge_support_score: 0.0,
        edge_continuity_score: 0.0,
        stability_score: 0.0,
        boundary_valid: true,
    }
}

const WEAK_EDGE_CAP: f64 = 0.45;
const MIN_EDGE_SUPPORT: f64 = 0.15;

fn evaluated_candidates(
    image: &WorkingImage,
    memo: &mut AngleMemo,
    angle_degrees: f64,
    preset: FormatPreset,
    expanded: bool,
    lines: &mut BoundaryLines,
) -> CandidateSet {
    let AngleMemo {
        profile,
        metrics,
        interrupted,
    } = memo;
    let row_edges = profile.row_edges.as_slice();
    let col_edges = profile.col_edges.as_slice();
    let edge_norm = profile.edge_norm;
    let mut texture_values = [0.0; MAX_TEXTURE_SAMPLES];
    let (preliminary, count) =
        if let Some(i) = interrupted.iter().position(|(p, _, _)| *p == preset) {
            let (_, rectangles, count) = interrupted.swap_remove(i);
            (rectangles, count)
        } else {
            shortlist(image, profile, preset, 0.0, EXPENSIVE_CANDIDATE_LIMIT * 10)
        };
    // The full sweep tries many rectangles on the same few edge lines.
    // A small shortlist doesn't amortize the cost of sampling whole lines.
    if lines.is_empty() && preliminary.len() > EXPENSIVE_CANDIDATE_LIMIT {
        lines.resize_with(image.width + image.height, || None);
    }
    let mut score = |rect: Preliminary, phase: SamplePhase| {
        let defer_weak = phase == SamplePhase::Screen;
        let (left, top, right, bottom) = rect.bounds();
        // The image is already turned. All four bands are in bounds.
        let mut support = |minimum| {
            screen_boundary(image, left, top, right, bottom, minimum, lines, |x, y| {
                image.px(x, y)
            })
        };
        use std::collections::hash_map::Entry;
        let slot = match metrics.index.entry(rect) {
            Entry::Occupied(e) if defer_weak && e.get().is_none() => return None,
            entry => entry.or_insert(None),
        };
        let id = if let Some(id) = *slot {
            id as usize
        } else {
            let boundary = support(if defer_weak { MIN_EDGE_SUPPORT } else { 0.0 })?;
            let id = metrics.measured.len();
            metrics.measured.push(RectDetails {
                boundary,
                band_score: None,
                texture: None,
                support: edge_support_score(
                    row_edges, col_edges, left, top, right, bottom, edge_norm,
                ),
                continuity: edge_continuity_score(
                    row_edges, col_edges, left, top, right, bottom, edge_norm,
                ),
                mask_ring: None,
            });
            *slot = Some(id as u32);
            id
        };
        let base = geometry_candidate(image, profile, rect, angle_degrees, preset);
        let details = &mut metrics.measured[id];
        let boundary = &details.boundary;
        // A first visit from the queue measures just the bands. They
        // carry more weight than texture and give a tighter ceiling.
        if !defer_weak && details.texture.is_none() {
            let need_texture = phase == SamplePhase::Full || details.band_score.is_some();
            details
                .band_score
                .get_or_insert_with(|| inside_outside_score(image, left, top, right, bottom));
            if need_texture {
                details.texture = Some(texture_score(
                    image,
                    left,
                    top,
                    right,
                    bottom,
                    &mut texture_values,
                ));
            }
        }
        let exact = details.texture.is_some();
        let texture = details.texture.unwrap_or(1.);
        let inside_outside = details.band_score.unwrap_or(1.);
        let confidence = 0.18 * base.edge_score
            + 0.18 * base.aspect_score
            + 0.10 * base.center_score
            + 0.08 * base.area_score
            + 0.06 * texture
            + 0.08 * base.symmetry_score
            + 0.16 * inside_outside
            + 0.10 * details.support
            + 0.06 * details.continuity;
        let mut confidence = confidence * 0.65 + boundary.iter().sum::<f64>() / 4.0 * 0.35;
        // A mask penalty could only reduce 0.60 or more to at least 0.48,
        // which still exceeds the cap on a rectangle with a weak edge.
        if boundary.iter().any(|&v| v < MIN_EDGE_SUPPORT) {
            confidence = confidence.min(WEAK_EDGE_CAP);
        } else if exact
            && confidence >= 0.60
            && *details.mask_ring.get_or_insert_with(|| {
                has_uniform_mask_ring(image, left, top, right, bottom, 0.0, None)
            })
        {
            confidence -= 0.12;
        }
        Some((
            Candidate {
                confidence,
                texture_score: texture,
                inside_outside_score: inside_outside,
                edge_support_score: details.support,
                edge_continuity_score: details.continuity,
                ..base
            },
            exact,
        ))
    };
    let (best, top, complete) = resolve_candidates(
        preliminary.len(),
        angle_degrees,
        expanded,
        |i| preliminary[i].bounds(),
        |i, defer| score(preliminary[i], defer),
    );
    if !complete {
        interrupted.push((preset, preliminary, count));
    }
    CandidateSet {
        best,
        top,
        count,
        complete,
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum SamplePhase {
    Screen,
    Advance,
    Full,
}

// A screen returns either an exact candidate, a candidate with an upper
// bound, or None for a rectangle capped by weak boundary support.
fn resolve_candidates(
    count: usize,
    angle: f64,
    expanded: bool,
    bounds: impl Fn(usize) -> (usize, usize, usize, usize),
    mut score: impl FnMut(usize, SamplePhase) -> Option<(Candidate, bool)>,
) -> (Option<Candidate>, Vec<Candidate>, bool) {
    let mut candidates = SparseCandidates::new(count);
    let mut credible = false;
    for i in 0..count {
        if i == EXPENSIVE_CANDIDATE_LIMIT && !expanded && credible {
            candidates.slots.truncate(i);
            break;
        }
        let Some((mut c, mut exact)) = score(i, SamplePhase::Screen) else {
            continue;
        };
        if !expanded && i < EXPENSIVE_CANDIDATE_LIMIT && !credible && !exact && c.confidence >= 0.65
        {
            (c, exact) = score(i, SamplePhase::Full).unwrap();
        }
        if exact {
            credible |= c.confidence >= 0.65;
            candidates.record(i, c);
        } else if c.confidence > WEAK_EDGE_CAP {
            candidates.pending.push(ScoreBound {
                score: candidate_selection_score(c),
                index: i,
            });
        }
    }
    let top = ranked_candidates(&mut candidates, angle, bounds, |i, phase| {
        score(i, phase).unwrap()
    });
    (candidates.best(), top, candidates.slots.len() == count)
}

struct ScoreBound {
    score: f64,
    index: usize,
}
impl Ord for ScoreBound {
    fn cmp(&self, b: &Self) -> std::cmp::Ordering {
        self.score
            .total_cmp(&b.score)
            .then(b.index.cmp(&self.index))
    }
}
impl PartialOrd for ScoreBound {
    fn partial_cmp(&self, b: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(b))
    }
}
impl PartialEq for ScoreBound {
    fn eq(&self, b: &Self) -> bool {
        self.cmp(b).is_eq()
    }
}
impl Eq for ScoreBound {}

/// A weak rectangle only needs a position in the discovery order until
/// its score could affect the winners. Keep full records densely packed.
struct SparseCandidates {
    pending: Vec<ScoreBound>,
    slots: Vec<usize>,
    measured: Vec<Candidate>,
}

impl SparseCandidates {
    fn new(count: usize) -> Self {
        Self {
            pending: Vec::new(),
            slots: vec![usize::MAX; count],
            measured: Vec::new(),
        }
    }

    fn record(&mut self, i: usize, candidate: Candidate) {
        self.slots[i] = self.measured.len();
        self.measured.push(candidate);
    }

    fn get(&self, i: usize) -> Option<&Candidate> {
        self.measured.get(self.slots[i])
    }

    fn best(&self) -> Option<Candidate> {
        // The highest raw confidence wins, with ties in discovery order.
        self.slots
            .iter()
            .rev()
            .filter_map(|&slot| self.measured.get(slot))
            .max_by(|a, b| a.confidence.total_cmp(&b.confidence))
            .copied()
    }
}

/// A weak edge caps confidence. Rank the rectangles above that cap first,
/// then resolve ties at the cap in discovery order. If fewer than twelve
/// distinct winners emerge, rank the remaining distinct rectangles below it.
fn ranked_candidates(
    candidates: &mut SparseCandidates,
    angle_degrees: f64,
    bounds: impl Fn(usize) -> (usize, usize, usize, usize),
    mut measure: impl FnMut(usize, SamplePhase) -> (Candidate, bool),
) -> Vec<Candidate> {
    let ceiling = WEAK_EDGE_CAP - angle_penalty(angle_degrees);
    let mut positions = std::mem::take(&mut candidates.pending);
    for (i, &slot) in candidates.slots.iter().enumerate() {
        if let Some(c) = candidates.measured.get(slot) {
            let score = candidate_selection_score(*c);
            if score > ceiling {
                positions.push(ScoreBound { index: i, score });
            }
        }
    }
    let mut queue = std::collections::BinaryHeap::from(positions);
    let mut top: Vec<Candidate> = Vec::new();
    // Only take a winner when every remaining bound sorts behind it.
    // Reinsert exact scores, preserving discovery order even for ties.
    while let Some(ScoreBound { index: i, score }) = queue.pop() {
        // A later raw score can round to the same selection score as
        // the first winner. Resolve those ties even if the list is full.
        if top.len() == 12 && score < candidate_selection_score(top[0]) {
            return top;
        }
        if let Some(c) = candidates.get(i) {
            if top.len() < 12 && !top.iter().any(|other| candidate_iou(*c, *other) > 0.97) {
                top.push(*c);
            }
        } else {
            // A suppressed duplicate also cannot be the raw winner if
            // the first exact score strictly outranks its bound.
            if top
                .first()
                .is_some_and(|c| candidate_selection_score(*c) > score)
                && top.iter().any(|other| rect_iou(bounds(i), *other) > 0.97)
            {
                continue;
            }
            let (c, exact) = measure(i, SamplePhase::Advance);
            if exact {
                candidates.record(i, c);
            }
            let score = candidate_selection_score(c);
            if score > ceiling || (!exact && c.confidence > WEAK_EDGE_CAP) {
                queue.push(ScoreBound { index: i, score });
            }
        }
    }
    if top.len() == 12 {
        return top;
    }
    let mut lower = Vec::new();
    for i in 0..candidates.slots.len() {
        if let Some(c) = candidates.get(i) {
            let score = candidate_selection_score(*c);
            if score > ceiling {
                continue;
            }
            if score < ceiling {
                lower.push(ScoreBound { index: i, score });
                continue;
            }
        }
        // A deferred rectangle cannot outrank any accepted rectangle so far.
        // A duplicate also cannot be the raw winner once the cap is met:
        // ties keep the earlier rectangle, even after angle subtraction.
        if candidates.get(i).is_none() && top.first().is_some_and(|c| c.confidence >= WEAK_EDGE_CAP)
        {
            let rect = bounds(i);
            if top.iter().any(|other| rect_iou(rect, *other) > 0.97) {
                continue;
            }
        }
        if candidates.get(i).is_none() {
            // The four bands give a first bound below the cap too.
            // Resolve every possible tie at the cap in discovery order.
            let (c, exact) = measure(i, SamplePhase::Advance);
            let score = candidate_selection_score(c);
            if !exact && score < ceiling {
                lower.push(ScoreBound { index: i, score });
                continue;
            }
            candidates.record(
                i,
                if exact {
                    c
                } else {
                    measure(i, SamplePhase::Full).0
                },
            );
        }
        let candidate = *candidates.get(i).unwrap();
        let score = candidate_selection_score(candidate);
        if score < ceiling {
            lower.push(ScoreBound { index: i, score });
            continue;
        }
        if top.len() < 12
            && !top
                .iter()
                .any(|other| candidate_iou(candidate, *other) > 0.97)
        {
            top.push(candidate);
        }
        // The angle subtraction can round a score just below the cap into
        // a tie. The raw winner must also be safe before we stop measuring.
        if top.len() == 12 && top[0].confidence >= WEAK_EDGE_CAP {
            return top;
        }
    }

    let mut lower = std::collections::BinaryHeap::from(lower);
    while let Some(ScoreBound { index: i, score }) = lower.pop() {
        if top.len() == 12 && score < candidate_selection_score(top[0]) {
            break;
        }
        if let Some(&c) = candidates.get(i) {
            if top.len() < 12 && !top.iter().any(|other| candidate_iou(c, *other) > 0.97) {
                top.push(c);
            }
        } else {
            let c = measure(i, SamplePhase::Full).0;
            candidates.record(i, c);
            lower.push(ScoreBound {
                index: i,
                score: candidate_selection_score(c),
            });
        }
    }
    top
}

fn angle_penalty(angle_degrees: f64) -> f64 {
    angle_degrees.abs() * 0.0015
}

fn candidate_selection_score(candidate: Candidate) -> f64 {
    candidate.confidence - angle_penalty(candidate.angle_degrees)
}

fn candidate_iou(a: Candidate, b: Candidate) -> f64 {
    rect_iou((a.left, a.top, a.right, a.bottom), b)
}

fn rect_iou((l, t, r, d): (usize, usize, usize, usize), b: Candidate) -> f64 {
    let left = l.max(b.left);
    let top = t.max(b.top);
    let right = r.min(b.right);
    let bottom = d.min(b.bottom);
    let intersection = right.saturating_sub(left) * bottom.saturating_sub(top);
    let area_a = r.saturating_sub(l) * d.saturating_sub(t);
    let area_b = b.right.saturating_sub(b.left) * b.bottom.saturating_sub(b.top);
    let union = area_a + area_b - intersection;
    if union == 0 {
        0.0
    } else {
        intersection as f64 / union as f64
    }
}

fn frame_boundary_support(
    image: &WorkingImage,
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
    angle: f64,
) -> [f64; 4] {
    screen_boundary(
        image,
        left,
        top,
        right,
        bottom,
        0.0,
        &mut [],
        rotated_sampler(image, angle),
    )
    .expect("boundary support is nonnegative")
}

/// Only peak lines get storage. A rectangle with a different opposite edge
/// often asks for exactly the same span of an already sampled line.
type BoundaryLines = Vec<Option<Box<BoundaryLine>>>;

struct BoundaryLine {
    values: Vec<f64>,
    sums: [(u32, u32, f64); 128],
}

fn boundary_range(start: usize, end: usize) -> impl ExactSizeIterator<Item = usize> {
    let trim = (((end - start) as f64 * 0.06) as usize).max(2);
    (start + trim..end - trim).step_by(((end - start) / 64).max(1))
}

#[inline]
fn boundary_contrast(a: f64, b: f64, c: f64, d: f64) -> f64 {
    let outside = (a + b) / 2.0;
    let inside = (c + d) / 2.0;
    clamp((outside - inside) / 0.04, -1.0, 1.0)
}

impl BoundaryLine {
    fn new(values: Vec<f64>) -> Self {
        Self {
            values,
            sums: [(0, 0, 0.0); 128],
        }
    }

    // Cached lines are always in the already turned image. Walk rows
    // directly, keeping the four fixed source offsets outside the loop.
    fn aligned(image: &WorkingImage, vertical: bool, p: usize, band: usize) -> Self {
        let [a, b, c, d] = [p - band, p - band + 1, p + band - 1, p + band];
        let values = if vertical {
            image
                .luma
                .chunks_exact(image.width)
                .map(|row| boundary_contrast(row[a], row[b], row[c], row[d]))
                .collect()
        } else {
            let row = |y: usize| &image.luma[y * image.width..(y + 1) * image.width];
            let [a, b, c, d] = [a, b, c, d].map(row);
            (0..image.width)
                .map(|x| boundary_contrast(a[x], b[x], c[x], d[x]))
                .collect()
        };
        Self::new(values)
    }

    fn measure(&mut self, start: usize, end: usize) -> (f64, usize) {
        // The high seven bits of a multiplicative hash pick a slot. Check
        // the full, nonzero key on every hit so collisions only cost time.
        const { assert!(MAX_WORKING_DIMENSION <= u16::MAX as usize) }
        let key = ((start as u32) << 16) | end as u32;
        let index = key.wrapping_mul(0x9E37_79B1) >> 25;
        let slot = &mut self.sums[index as usize];
        if slot.0 != key {
            let qs = boundary_range(start, end);
            *slot = (key, qs.len() as u32, qs.map(|q| self.values[q]).sum());
        }
        (slot.2, slot.1 as usize)
    }
}

fn screen_boundary(
    image: &WorkingImage,
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
    minimum: f64,
    lines: &mut [Option<Box<BoundaryLine>>],
    mut uncached_sample: impl FnMut(usize, usize) -> f64,
) -> Option<[f64; 4]> {
    let mut scores = [0.0; 4];
    for (i, (vertical, p, start, end, direction)) in [
        (true, left, top, bottom, 1_isize),
        (true, right, top, bottom, -1),
        (false, top, left, right, 1),
        (false, bottom, left, right, -1),
    ]
    .into_iter()
    .enumerate()
    {
        let limit = if vertical { image.width } else { image.height };
        let band = 4_usize.min(p).min(limit.saturating_sub(p + 1));
        if band < 2 {
            if minimum > 0.0 {
                return None;
            }
            continue;
        }
        let contrast = |q| {
            let mut px = |offset: isize| {
                let v = (p as isize + direction * offset) as usize;
                if vertical {
                    uncached_sample(v, q)
                } else {
                    uncached_sample(q, v)
                }
            };
            let b = band as isize;
            boundary_contrast(px(-b), px(-b + 1), px(b - 1), px(b))
        };
        let key = if vertical { p } else { image.width + p };
        let (total, count) = if let Some(line) = lines.get_mut(key) {
            // Swapping sides negates the signed contrast. Cache one
            // polarity, then sum each rectangle's own samples in order.
            let line = line
                .get_or_insert_with(|| Box::new(BoundaryLine::aligned(image, vertical, p, band)));
            let (total, count) = line.measure(start, end);
            (direction as f64 * total, count)
        } else {
            let qs = boundary_range(start, end);
            let count = qs.len();
            (qs.map(contrast).sum::<f64>(), count)
        };
        // Bright-to-dense transitions are more specific to exposed film than
        // dark holder edges, while either polarity remains eligible.
        scores[i] = total.abs() * if total >= 0.0 { 1.0 } else { 0.75 } / count.max(1) as f64;
        if scores[i] < minimum {
            return None;
        }
    }
    Some(scores)
}

fn has_uniform_mask_ring(
    image: &WorkingImage,
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
    angle: f64,
    base_luma: Option<f64>,
) -> bool {
    // A holder may hide rebate on some sides. One flat bright strip is enough
    // to show that this candidate still contains film base, unless the
    // perforations have shown the base to be brighter than that strip.
    let sample = rotated_sampler(image, angle);
    for (vertical, p, start, end, direction, depth) in [
        (true, left, top, bottom, 1, right - left),
        (true, right, top, bottom, -1, right - left),
        (false, top, left, right, 1, bottom - top),
        (false, bottom, left, right, -1, bottom - top),
    ] {
        let trim = ((end - start) / 8).max(2);
        let positions = (start + trim..end - trim).step_by(((end - start) / 40).max(1));
        let offsets = [3, (depth / 10).max(5), (depth / 5).max(5)]
            .map(|distance| (p as isize + direction * distance as isize) as usize);
        if uniform_mask_side(positions, base_luma, |lane, q| {
            let v = offsets[lane];
            if vertical {
                sample(v, q)
            } else {
                sample(q, v)
            }
        }) {
            return true;
        }
    }
    false
}

fn uniform_mask_side(
    positions: impl ExactSizeIterator<Item = usize> + Clone,
    base_luma: Option<f64>,
    mut sample: impl FnMut(usize, usize) -> f64,
) -> bool {
    // At stride one the full side is shorter than 80 pixels. Every
    // larger stride samples fewer positions, even before trimming.
    let mut near = [0.0; 80];
    let near = &mut near[..positions.len()];
    for (v, q) in near.iter_mut().zip(positions.clone()) {
        *v = sample(0, q);
    }
    let count = near.len().max(1) as f64;
    let mean = near.iter().sum::<f64>() / count;
    let variance = near.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / count;
    if variance > 0.015_f64.powi(2) {
        return false;
    }
    let mut delta = |lane| mean - positions.clone().map(|q| sample(lane, q)).sum::<f64>() / count;
    (base_luma.is_none_or(|b| mean >= b - 0.06) && delta(1) >= 0.03)
        || (mean < 0.08 && delta(2) <= -0.08)
}

fn rotated_sampler(image: &WorkingImage, angle: f64) -> impl Fn(usize, usize) -> f64 + '_ {
    let co = angle.to_radians().cos();
    let si = angle.to_radians().sin();
    let cx = (image.width - 1) as f64 / 2.0;
    let cy = (image.height - 1) as f64 / 2.0;
    // With no turn the arithmetic below returns the pixel itself, clamped to
    // the image, so it is read directly.
    let level = angle == 0.0;
    let sample = move |x: usize, y: usize| {
        if level {
            return image.px(x.min(image.width - 1), y.min(image.height - 1));
        }
        let dx = x as f64 - cx;
        let dy = y as f64 - cy;
        let sx = clamp(
            (co * dx + si * dy + cx).round(),
            0.0,
            (image.width - 1) as f64,
        ) as usize;
        let sy = clamp(
            (-si * dx + co * dy + cy).round(),
            0.0,
            (image.height - 1) as f64,
        ) as usize;
        image.px(sx, sy)
    };
    sample
}

fn refined_confidence(
    candidate: Candidate,
    mut boundary: [f64; 4],
    prior: Option<FramePrior>,
) -> f64 {
    if let Some(prior) = prior {
        // A faint edge sitting exactly where the perforation geometry puts
        // the frame is corroborated by the holes themselves.
        for (edge, supported) in prior.supports(candidate).into_iter().enumerate() {
            if supported {
                boundary[edge] = boundary[edge].max(0.5);
            }
        }
    }
    let base = 0.18 * candidate.edge_score
        + 0.18 * candidate.aspect_score
        + 0.10 * candidate.center_score
        + 0.08 * candidate.area_score
        + 0.06 * candidate.texture_score
        + 0.08 * candidate.symmetry_score
        + 0.16 * candidate.inside_outside_score
        + 0.10 * candidate.edge_support_score
        + 0.06 * candidate.edge_continuity_score;
    let confidence = 0.65 * base + 0.35 * boundary.iter().sum::<f64>() / 4.0;
    if boundary.iter().any(|v| *v < 0.15) {
        confidence.min(0.45)
    } else {
        confidence
    }
}

/// The shortcuts below must give exactly what the plain computation gives.
#[cfg(test)]
mod exact_shortcut_tests {
    use super::*;

    #[test]
    fn below_ceiling_only_sample_texture_for_candidates_that_can_win() {
        let image = noise_image(160, 160);
        let profile = angle_profile(&image, None);
        let base = geometry_candidate(
            &image,
            &profile,
            Preliminary::new(1, 1, 41, 41),
            1.25,
            format_preset("6x6"),
        );
        for strong in [0, 4, 11] {
            let mut visits = [false; 160];
            let mut exact = 0;
            let (best, top, complete) = resolve_candidates(
                160,
                1.25,
                true,
                |i| (i * 3, 1, i * 3 + 40, 41),
                |i, phase| {
                    let score = if i < strong {
                        0.45
                    } else if i > 147 {
                        0.40
                    } else {
                        0.23
                    };
                    if phase == SamplePhase::Screen {
                        return None;
                    }
                    let done = phase == SamplePhase::Full || visits[i];
                    visits[i] = true;
                    if done {
                        exact += 1;
                    }
                    Some((
                        Candidate {
                            left: i * 3,
                            right: i * 3 + 40,
                            confidence: if done {
                                score
                            } else {
                                (score + 0.03_f64).min(0.45)
                            },
                            ..base
                        },
                        done,
                    ))
                },
            );
            assert_eq!(top.len(), 12);
            assert!(complete);
            assert_eq!(best.unwrap().left, if strong > 0 { 0 } else { 3 * 148 });
            let expected: Vec<usize> = (0..strong)
                .chain(148..160)
                .take(12)
                .map(|i| 3 * i)
                .collect();
            assert_eq!(top.iter().map(|c| c.left).collect::<Vec<_>>(), expected);
            assert_eq!(exact, strong + 12);
        }
    }

    #[test]
    fn intermediate_bound_only_eliminates_proven_losers() {
        let image = noise_image(160, 160);
        let profile = angle_profile(&image, None);
        let base = geometry_candidate(
            &image,
            &profile,
            Preliminary::new(1, 1, 41, 41),
            1.25,
            format_preset("6x6"),
        );
        for expanded in [false, true] {
            let mut visits = [0; 160];
            let mut exact = 0;
            let (best, top, complete) = resolve_candidates(
                160,
                1.25,
                expanded,
                |i| (i * 3, 1, i * 3 + 40, 41),
                |i, phase| {
                    let bound = if i < 12 {
                        0.72
                    } else if i == 125 {
                        0.84
                    } else {
                        0.56
                    };
                    let value = if phase == SamplePhase::Screen {
                        0.87
                    } else if phase == SamplePhase::Advance && visits[i] == 0 {
                        bound
                    } else {
                        bound - 0.01
                    };
                    let done = phase == SamplePhase::Full || visits[i] > 0;
                    if phase != SamplePhase::Screen {
                        visits[i] += 1;
                    }
                    if done {
                        exact += 1;
                    }
                    Some((
                        Candidate {
                            left: i * 3,
                            right: i * 3 + 40,
                            confidence: value,
                            ..base
                        },
                        done,
                    ))
                },
            );
            assert_eq!(top.len(), 12);
            assert_eq!(complete, expanded);
            assert_eq!(best.unwrap().left, if expanded { 375 } else { 0 });
            assert_eq!(exact, 12 + usize::from(expanded));
        }
    }

    #[test]
    fn inexact_upper_bound_can_round_to_the_weak_ceiling() {
        let image = noise_image(160, 160);
        let profile = angle_profile(&image, None);
        let angle = 5.3671875;
        let base = geometry_candidate(
            &image,
            &profile,
            Preliminary::new(1, 1, 41, 41),
            angle,
            format_preset("6x6"),
        );
        let higher = f64::from_bits(WEAK_EDGE_CAP.to_bits() + 1);
        assert_eq!(
            higher - angle_penalty(angle),
            WEAK_EDGE_CAP - angle_penalty(angle)
        );
        let mut advanced = false;
        let (best, top, _) = resolve_candidates(
            13,
            angle,
            true,
            |i| (i * 3, 1, i * 3 + 40, 41),
            |i, phase| {
                let (confidence, exact) = if i < 12 {
                    (WEAK_EDGE_CAP, true)
                } else if phase == SamplePhase::Screen {
                    (0.8, false)
                } else if phase == SamplePhase::Advance && !advanced {
                    advanced = true;
                    (higher, false)
                } else {
                    (higher, true)
                };
                Some((
                    Candidate {
                        left: i * 3,
                        right: i * 3 + 40,
                        confidence,
                        ..base
                    },
                    exact,
                ))
            },
        );
        assert_eq!(top.len(), 12);
        assert!(top.iter().all(|c| c.confidence == WEAK_EDGE_CAP));
        assert_eq!(best.unwrap().confidence, higher);
    }

    #[test]
    fn bounded_scores_keep_raw_winner_after_twelve_rounded_selection_ties() {
        let image = noise_image(160, 160);
        let profile = angle_profile(&image, None);
        let angle = 1.323;
        let c = geometry_candidate(
            &image,
            &profile,
            Preliminary::new(1, 1, 41, 41),
            angle,
            format_preset("6x6"),
        );
        let lower = 0.67_f64;
        let higher = f64::from_bits(lower.to_bits() + 1);
        assert_eq!(lower - angle_penalty(angle), higher - angle_penalty(angle));
        let (best, top, _) = resolve_candidates(
            13,
            angle,
            true,
            |i| (i * 3, 1, i * 3 + 40, 41),
            |i, defer| {
                Some((
                    Candidate {
                        left: i * 3,
                        right: i * 3 + 40,
                        confidence: if i < 12 { lower } else { higher },
                        ..c
                    },
                    defer != SamplePhase::Screen,
                ))
            },
        );
        assert_eq!(top.len(), 12);
        assert!(top.iter().all(|v| v.confidence == lower));
        assert_eq!(best.unwrap().confidence, higher);
    }

    #[test]
    fn bounded_scores_match_eager_winners_cutoff_ties_and_discovery_order() {
        let image = noise_image(160, 160);
        let profile = angle_profile(&image, None);
        let base = geometry_candidate(
            &image,
            &profile,
            Preliminary::new(1, 1, 41, 41),
            0.,
            format_preset("6x6"),
        );
        for angle in [0., 0.125, -2.25, 12.] {
            for high in [0, 5, 16, 80] {
                for credible in [0, 99, 100, 140] {
                    let all: Vec<_> = (0..140)
                        .map(|i| Candidate {
                            left: 3 * (i / 2),
                            right: 3 * (i / 2) + 40,
                            angle_degrees: angle,
                            texture_score: i as f64,
                            confidence: if i == credible {
                                0.65
                            } else if i < high * 2 {
                                0.57 + 0.01 * ((i * 19) % 7) as f64
                            } else if i % 7 == 0 {
                                0.43
                            } else if i % 3 == 0 {
                                f64::from_bits(0.45_f64.to_bits() - 1)
                            } else {
                                0.45
                            },
                            ..base
                        })
                        .collect();
                    for expanded in [false, true] {
                        let n = if expanded || credible >= 100 {
                            all.len()
                        } else {
                            100
                        };
                        let mut ordered = all[..n].to_vec();
                        let expected_best = ordered
                            .iter()
                            .rev()
                            .copied()
                            .max_by(|a, b| a.confidence.total_cmp(&b.confidence));
                        ordered.sort_by(|a, b| {
                            candidate_selection_score(*b).total_cmp(&candidate_selection_score(*a))
                        });
                        let mut expected = Vec::new();
                        for c in ordered {
                            if !expected.iter().any(|other| candidate_iou(*other, c) > 0.97) {
                                expected.push(c);
                                if expected.len() == 12 {
                                    break;
                                }
                            }
                        }
                        let mut calls = 0;
                        let (best, top, complete) = resolve_candidates(
                            all.len(),
                            angle,
                            expanded,
                            |i| (all[i].left, all[i].top, all[i].right, all[i].bottom),
                            |i, defer| {
                                let mut c = all[i];
                                if defer != SamplePhase::Screen {
                                    calls += 1;
                                    return Some((c, true));
                                }
                                if i % 11 == 0 {
                                    return Some((c, true));
                                }
                                if c.confidence <= WEAK_EDGE_CAP && i % 4 == 0 {
                                    return None;
                                }
                                if i % 3 != 0 {
                                    c.confidence += (0.02 * (i % 4) as f64).min(0.14);
                                }
                                Some((c, false))
                            },
                        );
                        assert_eq!(format!("{best:?}"), format!("{expected_best:?}"));
                        assert_eq!(format!("{top:?}"), format!("{expected:?}"));
                        assert_eq!(complete, n == all.len());
                        if high == 80 && expanded {
                            assert!(calls < n * 3 / 4, "measured {calls}");
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn mask_sides_skip_deep_samples_only_when_the_result_is_settled() {
        for len in 5..=1200 {
            let trim = (len / 8).max(2);
            let positions = (trim..len - trim).step_by((len / 40).max(1));
            let n = positions.len();
            for pattern in 0..6 {
                let mut counts = [0; 3];
                let sample = |lane: usize, q: usize| {
                    [0.0, 0.079, 0.08, 0.75, 0.95, 1.0][pattern]
                        + match lane {
                            0 if pattern == 5 => (q % 4) as f64 * 0.095,
                            1 if pattern != 0 => -0.035,
                            2 => 0.081,
                            _ => 0.0,
                        }
                };
                for base in [None, Some(0.9)] {
                    let mean_at = |lane| {
                        positions.clone().map(|q| sample(lane, q)).sum::<f64>() / n.max(1) as f64
                    };
                    let mean = mean_at(0);
                    let variance = positions
                        .clone()
                        .map(|q| (sample(0, q) - mean).powi(2))
                        .sum::<f64>()
                        / n.max(1) as f64;
                    let dark = mean < 0.08 && mean - mean_at(2) <= -0.08;
                    let expected = variance <= 0.015_f64.powi(2)
                        && (mean - mean_at(1) >= 0.03 || dark)
                        && (dark || base.map(|b| mean >= b - 0.06).unwrap_or(true));
                    assert_eq!(
                        uniform_mask_side(positions.clone(), base, |lane, q| {
                            counts[lane] += 1;
                            sample(lane, q)
                        }),
                        expected
                    );
                    if variance > 0.015_f64.powi(2) {
                        assert_eq!(&counts[1..], &[0, 0]);
                    }
                    if mean >= 0.08 {
                        assert_eq!(counts[2], 0);
                    }
                }
            }
        }
    }

    #[test]
    fn rectangle_index_checks_each_coordinate_even_with_clustered_edges() {
        let mut metrics = RectMetrics::default();
        for n in 0..=1200 {
            let rect = Preliminary::new(n % 17, n % 43, 1200 - n / 7, n);
            let mut state = RectHasher::default();
            std::hash::Hash::hash(&rect, &mut state);
            assert_eq!(
                std::hash::Hasher::finish(&state),
                rect.packed()
                    .wrapping_mul(0x9E37_79B9_7F4A_7C15)
                    .rotate_right(39)
            );
            assert_eq!(metrics.index.insert(rect, Some(n as u32)), None);
        }
        for n in (0..=1200).rev() {
            let rect = Preliminary::new(n % 17, n % 43, 1200 - n / 7, n);
            assert_eq!(metrics.index[&rect], Some(n as u32));
        }
    }

    #[test]
    fn weak_rectangles_do_not_allocate_details_or_resample_between_formats() {
        let image = noise_image(317, 261);
        let mut memo = AngleMemo {
            profile: angle_profile(&image, None),
            metrics: Default::default(),
            interrupted: Vec::new(),
        };
        let mut lines = Vec::new();
        let measure = |memo: &mut AngleMemo, lines: &mut BoundaryLines| {
            evaluated_candidates(&image, memo, 0.0, format_preset("35mm"), true, lines)
        };
        let first = measure(&mut memo, &mut lines);
        let n = memo.metrics.measured.len();
        assert!(n > 0 && n < memo.metrics.index.len());
        assert!(lines.iter().any(Option::is_some));
        let again = measure(&mut memo, &mut lines);
        assert_eq!(format!("{first:?}"), format!("{again:?}"));
        assert_eq!(memo.metrics.measured.len(), n);
    }

    /// Repeatable values in 0..1 that often repeat.
    fn noise(count: usize, seed: u64) -> Vec<f64> {
        let mut state = seed;
        (0..count)
            .map(|_| {
                state = state
                    .wrapping_mul(6364136223846793005)
                    .wrapping_add(1442695040888963407);
                ((state >> 33) % 1000) as f64 / 999.0
            })
            .collect()
    }

    fn noise_image(width: usize, height: usize) -> WorkingImage {
        WorkingImage {
            width,
            height,
            luma: noise(width * height, 7),
        }
    }

    #[test]
    fn texture_sampling_matches_the_row_major_sum_with_reused_storage() {
        let mut image = noise_image(800, 534);
        for value in &mut image.luma {
            *value *= 0.4;
        }
        let mut scratch = vec![f64::NAN; MAX_TEXTURE_SAMPLES];
        for (x, y, w, h) in [
            (0, 0, 800, 533),
            (40, 77, 84, 85),
            (0, 0, 85, 85),
            (20, 7, 199, 300),
            (4, 3, 5, 6),
            (0, 0, 1, 1),
        ] {
            let mut reference = Vec::new();
            let span = |start: usize, size: usize| {
                let inset = ((size as f64 * 0.08).round() as usize).max(1);
                let lo = (start + inset).min(start + size - 1);
                let hi = (start + size - inset).max(lo + 1);
                (lo..hi).step_by(((hi - lo) / 36).max(1))
            };
            for row in span(y, h) {
                for col in span(x, w) {
                    reference.push(image.px(col, row));
                }
            }
            let n = reference.len() as f64;
            let mean = reference.iter().sum::<f64>() / n;
            let var = reference.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / n;
            let expected = clamp(var.sqrt() / 0.18, 0.0, 1.0);
            let actual = texture_score(&image, x, y, x + w, y + h, &mut scratch);
            assert_eq!(actual.to_bits(), expected.to_bits());
            assert_eq!(&scratch[..reference.len()], reference.as_slice());
        }
    }

    #[test]
    fn cached_lines_read_aligned_rows_without_a_fallback_sample() {
        for (width, height) in [(7, 11), (56, 32), (129, 263), (1200, 799)] {
            let mut image = noise_image(width, height);
            for value in &mut image.luma {
                *value *= 0.1;
            }
            let mut lines = BoundaryLines::new();
            lines.resize_with(width + height, || None);
            for inset in 2..=(width.min(height) / 3).min(7) {
                let right = width - inset - 1;
                let bottom = height - inset - 1;
                let expected = frame_boundary_support(&image, inset, inset, right, bottom, 0.0);
                let mut reads = 0;
                let measured = screen_boundary(
                    &image,
                    inset,
                    inset,
                    right,
                    bottom,
                    0.0,
                    &mut lines,
                    |x, y| {
                        reads += 1;
                        image.px(x, y)
                    },
                )
                .unwrap();
                assert_eq!(measured.map(f64::to_bits), expected.map(f64::to_bits));
                assert_eq!(reads, 0);
            }
        }
    }

    #[test]
    fn shared_boundary_lines_match_each_screened_side() {
        let mut image = noise_image(317, 261);
        for value in &mut image.luma {
            *value *= 0.122;
        }
        let mut cache = BoundaryLines::new();
        cache.resize_with(image.width + image.height, || None);
        for (left, top, right, bottom) in [
            (2, 3, 315, 259),
            (3, 4, 314, 257),
            (11, 12, 144, 130),
            (144, 130, 302, 232),
            (11, 12, 302, 232),
            (1, 2, 316, 258),
        ] {
            let original = frame_boundary_support(&image, left, top, right, bottom, 0.0);
            for minimum in [0.0, 0.15, 0.45] {
                let expected = original.iter().all(|&v| v >= minimum).then_some(original);
                let got = screen_boundary(
                    &image,
                    left,
                    top,
                    right,
                    bottom,
                    minimum,
                    &mut cache,
                    |x, y| image.px(x, y),
                );
                assert_eq!(
                    got.map(|a| a.map(f64::to_bits)),
                    expected.map(|a| a.map(f64::to_bits))
                );
            }
        }
        assert_eq!(cache[144].as_ref().unwrap().values.len(), image.height);
        assert_eq!(
            cache[image.width + 130].as_ref().unwrap().values.len(),
            image.width
        );
    }

    #[test]
    fn line_sums_never_alias_colliding_span_keys() {
        let values = noise(450, 93);
        let mut line = BoundaryLine::new(values.clone());
        // More distinct spans than slots, then revisit the first entries.
        for start in (0..250).chain(0..100) {
            for end in [258, 329, 449] {
                let trim = (((end - start) as f64 * 0.06) as usize).max(2);
                let qs = (start + trim..end - trim).step_by(((end - start) / 64).max(1));
                let expected = (qs.clone().map(|q| values[q]).sum::<f64>(), qs.len());
                assert_eq!(line.measure(start, end), expected);
                assert_eq!(line.measure(start, end), expected);
            }
        }
    }

    #[test]
    fn boundary_screen_stops_at_the_first_weak_side() {
        let mut image = WorkingImage {
            width: 120,
            height: 100,
            luma: vec![0.9; 120 * 100],
        };
        let mut reads = 0;
        let weak = screen_boundary(&image, 10, 10, 110, 90, 0.15, &mut [], |x, y| {
            reads += 1;
            image.px(x, y)
        });
        assert!(weak.is_none());
        assert_eq!(reads, 4 * (80 - 2 * 4));
        for y in 10..90 {
            image.luma[y * 120 + 10..y * 120 + 110].fill(0.1);
        }
        // A corrected edge at the canvas limit has no exterior pixels.
        assert_eq!(frame_boundary_support(&image, 10, 10, 120, 90, 0.0)[1], 0.0);
        for x in [1, 10, 30] {
            let full = frame_boundary_support(&image, x, 10, 110, 90, 0.0);
            let screened =
                screen_boundary(&image, x, 10, 110, 90, 0.15, &mut [], |x, y| image.px(x, y));
            assert_eq!(screened, full.iter().all(|&v| v >= 0.15).then_some(full));
        }
    }

    #[test]
    fn deferred_measurements_match_eager_ranking_and_stop_at_twelve_distinct_winners() {
        let image = noise_image(160, 160);
        let profile = angle_profile(&image, None);
        let preset = format_preset("6x6");
        let rect = Preliminary::new(10, 10, 50, 50);
        let angle = -2.25;
        let base = geometry_candidate(&image, &profile, rect, angle, preset);
        for high in [0, 5, 15] {
            for weak in [0.45, 0.44, f64::from_bits(0.45_f64.to_bits() - 1)] {
                let all: Vec<_> = (0..80)
                    .map(|i| Candidate {
                        // Pairs of identical rectangles test overlap suppression.
                        left: 2 * (i / 2),
                        right: 2 * (i / 2) + 40,
                        confidence: if i < 2 * high {
                            0.75
                        } else if i % 7 == 0 {
                            0.42
                        } else {
                            weak
                        },
                        texture_score: i as f64 / 80.0,
                        ..base
                    })
                    .collect();
                let mut ordered = all.clone();
                ordered.sort_by(|a, b| {
                    candidate_selection_score(*b).total_cmp(&candidate_selection_score(*a))
                });
                let mut expected = Vec::new();
                for candidate in ordered {
                    if !expected
                        .iter()
                        .any(|other| candidate_iou(*other, candidate) > 0.97)
                    {
                        expected.push(candidate);
                    }
                    if expected.len() == 12 {
                        break;
                    }
                }
                let mut slots = SparseCandidates::new(all.len());
                for (i, c) in all.iter().enumerate() {
                    if i < 2 * high || i % 5 == 0 {
                        slots.record(i, *c);
                    }
                }
                let mut calls = 0;
                let actual = ranked_candidates(
                    &mut slots,
                    angle,
                    |i| (all[i].left, all[i].top, all[i].right, all[i].bottom),
                    |i, _| {
                        calls += 1;
                        (all[i], true)
                    },
                );
                assert_eq!(format!("{actual:?}"), format!("{expected:?}"));
                let best = all
                    .iter()
                    .rev()
                    .max_by(|a, b| a.confidence.total_cmp(&b.confidence));
                assert_eq!(format!("{:?}", slots.best()), format!("{best:?}"));
                if high == 15 {
                    assert!(slots.measured.len() < all.len());
                }
                if high >= 12 {
                    assert_eq!(calls, 0);
                } else if weak == 0.45 {
                    assert!(calls < 17, "measured {calls} weak rectangles");
                }
            }
        }
    }

    #[test]
    fn variant_shortlist_matches_a_stable_sort_including_ties() {
        let image = noise_image(160, 160);
        let preset = format_preset("6x6");
        let peaks: Vec<_> = (10..160).step_by(10).collect();
        let profile = AngleProfile {
            row_edges: vec![1.0; 160],
            col_edges: vec![1.0; 160],
            x_peaks: peaks.clone(),
            y_peaks: peaks.clone(),
            edge_norm: 1.0,
        };
        let mut all = Vec::new();
        for &left in &peaks {
            for &right in peaks.iter().filter(|&&x| x >= left + 40) {
                for &top in &peaks {
                    for &bottom in peaks.iter().filter(|&&y| y >= top + 40) {
                        let aspect =
                            aspect_score_for_ratios(right - left, bottom - top, preset.ratios);
                        let area = area_score_for_target(
                            ((right - left) * (bottom - top)) as f64 / (160.0 * 160.0),
                            preset.area,
                        );
                        if aspect > 0.05 && area > 0.05 {
                            let center = center_score(left, top, right, bottom, 160, 160);
                            let score = cheap_score(1.0, aspect, center, area);
                            all.push((score, (left, top, right, bottom)));
                        }
                    }
                }
            }
        }
        for angle in [0.0_f64, -2.25] {
            let penalty = angle.abs() * 0.0015;
            all.sort_by(|a, b| (b.0 - penalty).total_cmp(&(a.0 - penalty)));
            let (kept, count) =
                shortlist(&image, &profile, preset, penalty, MAX_DIAGNOSTIC_CANDIDATES);
            assert_eq!(count, all.len());
            assert_eq!(
                kept.iter().map(|p| p.bounds()).collect::<Vec<_>>(),
                all.iter()
                    .take(MAX_DIAGNOSTIC_CANDIDATES)
                    .map(|p| p.1)
                    .collect::<Vec<_>>(),
            );
        }
    }

    #[test]
    fn narrow_border_peak_can_rise_past_last_searchable_pixel() {
        let mut profile = vec![0.0; 100];
        profile[96..].copy_from_slice(&[0.01, 0.04, 0.05, 0.06]);
        assert_eq!(peak_positions(&profile, 32), vec![97]);
        let mut competing = profile.clone();
        competing[18] = 0.02;
        competing[70] = 0.015;
        // A border proposal must never displace a real local maximum.
        assert_eq!(peak_positions(&competing, 2), vec![18, 70, 97]);
        profile.reverse();
        assert_eq!(peak_positions(&profile, 32), vec![2]);
        for v in &mut profile {
            *v *= 0.1;
        }
        assert!(peak_positions(&profile, 32).is_empty());
    }

    #[test]
    fn percentile_matches_sorting_everything() {
        for count in [1, 2, 3, 10, 257] {
            let mut values = noise(count, count as u64);
            values.push(-0.0);
            values.push(0.0);
            let mut sorted = values.clone();
            sorted.sort_by(|a, b| a.total_cmp(b));
            for pct in [0.0, 0.05, 0.1, 0.5, 0.9, 0.95, 1.0] {
                let index = ((sorted.len() - 1) as f64 * pct).round() as usize;
                let expected = sorted[index.min(sorted.len() - 1)];
                assert_eq!(
                    percentile(&values, pct).to_bits(),
                    expected.to_bits(),
                    "{count} values, {pct}"
                );
            }
        }
        assert_eq!(percentile(&[], 0.5), 0.0);
    }

    #[test]
    fn paired_bands_match_independent_means_at_each_stride() {
        let image = noise_image(317, 261);
        for (x, y, w, h) in [(31, 24, 11, 176), (51, 61, 190, 8), (9, 3, 5, 6)] {
            for step in [1, 2, 3, 9] {
                let offsets = [(x, y), (x + 20, y), (x, y + 50), (x + 20, y + 50)];
                let expected = offsets.map(|(a, b)| {
                    band_mean(&image, a, b, a + w, b + h, step)
                        .unwrap()
                        .to_bits()
                });
                let positions = offsets.map(|(a, b)| b as usize * image.width + a as usize);
                let got = band_means(&image, positions, w as usize, h as usize, step);
                assert_eq!(got.map(f64::to_bits), expected);
            }
        }
    }

    #[test]
    fn band_mean_matches_the_listed_values() {
        let image = noise_image(97, 61);
        for (left, top, right, bottom, step) in [
            (0, 0, 97, 61, 1),
            (-5, -3, 20, 9, 2),
            (90, 55, 120, 80, 3),
            (10, 10, 10, 30, 1),
            (40, 70, 60, 90, 2),
            (5, 5, 6, 6, 7),
        ] {
            let values = band_values(&image, left, top, right, bottom, step);
            let expected = if values.is_empty() {
                None
            } else {
                Some(values.iter().sum::<f64>() / values.len() as f64)
            };
            assert_eq!(
                band_mean(&image, left, top, right, bottom, step).map(f64::to_bits),
                expected.map(f64::to_bits),
                "band {left},{top},{right},{bottom} step {step}"
            );
        }
    }

    #[test]
    fn keep_best_matches_a_stable_sort() {
        // Few distinct scores, so equal scores are common.
        let all: Vec<Rank> = noise(5000, 3)
            .into_iter()
            .enumerate()
            .map(|(order, value)| Rank {
                cheap: (value * 20.0).floor() / 20.0,
                order,
            })
            .collect();
        for limit in [0, 1, 10, 1000, 5000, 9000] {
            let mut expected = all.clone();
            expected.sort_by(|a, b| b.cheap.total_cmp(&a.cheap));
            expected.truncate(limit);
            let mut kept = all.clone();
            Rank::keep_best(&mut kept, limit);
            assert_eq!(
                kept.iter().map(|p| p.order).collect::<Vec<_>>(),
                expected.iter().map(|p| p.order).collect::<Vec<_>>(),
                "limit {limit}"
            );
        }
    }

    #[test]
    fn level_sampler_matches_the_turn_arithmetic() {
        let image = noise_image(31, 23);
        let sample = rotated_sampler(&image, 0.0);
        let (cx, cy) = (
            (image.width - 1) as f64 / 2.0,
            (image.height - 1) as f64 / 2.0,
        );
        for x in [0_usize, 1, 15, 30, 31, 200, usize::MAX - 2] {
            for y in [0_usize, 1, 11, 22, 23, 99, usize::MAX] {
                // The general formula with cos 1 and sin 0.
                let (dx, dy) = (x as f64 - cx, y as f64 - cy);
                let sx = clamp(
                    (1.0 * dx + 0.0 * dy + cx).round(),
                    0.0,
                    (image.width - 1) as f64,
                ) as usize;
                let sy = clamp(
                    (-0.0 * dx + 1.0 * dy + cy).round(),
                    0.0,
                    (image.height - 1) as f64,
                ) as usize;
                assert_eq!(
                    sample(x, y).to_bits(),
                    image.px(sx, sy).to_bits(),
                    "{x},{y}"
                );
            }
        }
    }
}
