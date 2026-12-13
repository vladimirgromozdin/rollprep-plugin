/// Only dimensions matter to the aspect prior. A manifest repeatedly visits
/// the same (width, height) pairs at different positions, turns and photos.
/// Cache scores by format and width, storing only admissible height runs.
/// No pixels or scan identifiers survive a sweep in this table.
struct AspectRun {
    first: usize,
    scores: Vec<f64>,
}

struct AspectIndex {
    ratios: &'static [f64],
    widths: Vec<OnceLock<Vec<AspectRun>>>,
}

impl AspectIndex {
    fn for_preset(preset: FormatPreset) -> Arc<Self> {
        static TABLES: Mutex<Vec<Arc<AspectIndex>>> = Mutex::new(Vec::new());
        let mut tables = TABLES.lock().unwrap();
        if let Some(index) = tables.iter().find(|t| t.ratios == preset.ratios) {
            return Arc::clone(index);
        }
        let index = Arc::new(Self {
            ratios: preset.ratios,
            widths: (0..=MAX_WORKING_DIMENSION)
                .map(|_| OnceLock::new())
                .collect(),
        });
        tables.push(Arc::clone(&index));
        index
    }

    fn runs(&self, width: usize) -> &[AspectRun] {
        self.widths[width].get_or_init(|| {
            // Outside 0.8..=1.25 the existing logarithmic score is zero.
            // Round outward and apply the original test even at the endpoints.
            let mut ranges: Vec<_> = self
                .ratios
                .iter()
                .map(|r| {
                    let lo = (width as f64 * 0.8 / r) as usize;
                    let hi = (width as f64 * 1.25 / r).ceil() as usize;
                    (lo.max(1), hi.min(MAX_WORKING_DIMENSION))
                })
                .collect();
            ranges.sort_unstable();
            let mut runs: Vec<AspectRun> = Vec::new();
            let mut next = 1;
            for (lo, hi) in ranges {
                for h in lo.max(next)..=hi {
                    let score = aspect_score_for_ratios(width, h, self.ratios);
                    if score > 0.05 {
                        if runs.last().is_none_or(|r| r.first + r.scores.len() != h) {
                            runs.push(AspectRun {
                                first: h,
                                scores: Vec::new(),
                            });
                        }
                        runs.last_mut().unwrap().scores.push(score);
                    }
                }
                next = next.max(hi + 1);
            }
            runs
        })
    }
}

// The area test accepts 15% and above for every preset. Both spans are
// already at most 99.5% of their axis, so the upper area bound always holds.
fn minimum_height(image_area: usize, width: usize) -> usize {
    (3 * image_area).div_ceil(20 * width)
}

#[derive(Clone, Copy)]
struct Rank {
    cheap: f64,
    order: usize,
}

impl Rank {
    fn keep_best(ranks: &mut Vec<Rank>, limit: usize) {
        if ranks.len() > limit {
            ranks.select_nth_unstable_by(limit, Self::compare);
            ranks.truncate(limit);
        }
        ranks.sort_unstable_by(Self::compare);
    }

    fn compare(a: &Self, b: &Self) -> std::cmp::Ordering {
        b.cheap.total_cmp(&a.cheap).then(a.order.cmp(&b.order))
    }
}

/// Gather rows of each height contiguously, retaining discovery order for
/// exact tie breaking. One pair of offsets then selects an entire height run.
fn shortlist(
    image: &WorkingImage,
    profile: &AngleProfile,
    preset: FormatPreset,
    penalty: f64,
    limit: usize,
) -> (Vec<Preliminary>, usize) {
    let [result] = rank_columns(image, profile, [preset], penalty, limit);
    result
}

/// All families use the same edge, center and area ratio for a rectangle.
/// Keep one column of those values at a time. Individual presets still
/// select their own height ranges and maintain separate ranking cutoffs.
fn rank_columns<const N: usize>(
    image: &WorkingImage,
    profile: &AngleProfile,
    presets: [FormatPreset; N],
    penalty: f64,
    limit: usize,
) -> [(Vec<Preliminary>, usize); N] {
    let indices = presets.map(AspectIndex::for_preset);
    let mut offsets = vec![0; image.height + 2];
    let vertical = spans(&profile.y_peaks, image.height);
    let horizontal = spans(&profile.x_peaks, image.width);
    for &(t, b) in &vertical {
        offsets[b - t] += 1;
    }
    for i in 1..offsets.len() {
        offsets[i] += offsets[i - 1];
    }
    // Each cumulative end becomes the start of its bucket as we fill it.
    let mut rows = vec![(0, 0, 0.0, 0.0, 0.0); vertical.len()];
    for (order, &(t, b)) in vertical.iter().enumerate().rev() {
        let height = b - t;
        offsets[height] -= 1;
        rows[offsets[height]] = (
            height,
            order,
            profile.row_edges[t],
            profile.row_edges[b],
            center_axis_squared(t, b, image.height),
        );
    }
    let image_area = image.width * image.height;
    let mut shared = vec![(0., 0., 0.); if N > 1 { rows.len() } else { 0 }];
    let mut families = presets.map(|preset| {
        (
            preset.area,
            Vec::with_capacity(limit * 2),
            0,
            f64::NEG_INFINITY,
        )
    });
    for (i, &(left, right)) in horizontal.iter().enumerate() {
        let width = right - left;
        let columns = profile.col_edges[left] + profile.col_edges[right];
        let x_squared = center_axis_squared(left, right, image.width);
        let discovery = i * rows.len();
        let min = minimum_height(image_area, width);
        let runs = indices.each_ref().map(|index| index.runs(width));
        let edge_score = |top: f64, bottom: f64| {
            clamp(
                (columns + top + bottom) / (4.0 * profile.edge_norm),
                0.0,
                1.0,
            )
        };
        let area_ratio = |height| (width * height) as f64 / image_area as f64;
        if N > 1 {
            // Cover the union, clipped by the common area constraint.
            let lo = runs
                .iter()
                .filter_map(|r| r.first())
                .map(|r| r.first)
                .min()
                .unwrap_or(image.height + 1);
            let hi = runs
                .iter()
                .filter_map(|r| r.last())
                .map(|r| r.first + r.scores.len())
                .max()
                .unwrap_or(0);
            let start = offsets[lo.max(min).min(image.height + 1)];
            let end = offsets[hi.min(image.height + 1)];
            if start >= end {
                continue;
            }
            for (dst, &(height, _, top, bottom, y_squared)) in
                shared[start..end].iter_mut().zip(&rows[start..end])
            {
                *dst = (
                    edge_score(top, bottom),
                    center_from_axes(x_squared, y_squared),
                    area_ratio(height),
                );
            }
        }
        for (family_runs, (target, preliminary, count, floor)) in
            runs.into_iter().zip(&mut families)
        {
            for run in family_runs {
                let from = offsets[run.first.max(min).min(image.height + 1)];
                let to = offsets[(run.first + run.scores.len()).min(image.height + 1)];
                if from >= to {
                    continue;
                }
                *count += to - from;
                for k in from..to {
                    let (height, j, top, bottom, y_squared) = rows[k];
                    let aspect = run.scores[height - run.first];
                    let (edge, center, ratio) = if N > 1 {
                        let terms = shared[k];
                        // Use the exact center and the maximum possible area score.
                        if cheap_score(terms.0, aspect, terms.1, 1.0) - penalty < *floor {
                            continue;
                        }
                        terms
                    } else {
                        let edge = edge_score(top, bottom);
                        if cheap_score(edge, aspect, 1.0, 1.0) - penalty < *floor {
                            continue;
                        }
                        (
                            edge,
                            center_from_axes(x_squared, y_squared),
                            area_ratio(height),
                        )
                    };
                    let area = area_score_for_target(ratio, *target);
                    let cheap = cheap_score(edge, aspect, center, area) - penalty;
                    if cheap < *floor || limit == 0 {
                        continue;
                    }
                    preliminary.push(Rank {
                        cheap,
                        order: discovery + j,
                    });
                    if preliminary.len() == 2 * limit {
                        // After partitioning, everything below this score is
                        // guaranteed to lose. Keep ties for the original order.
                        let (_, pivot, _) =
                            preliminary.select_nth_unstable_by(limit - 1, Rank::compare);
                        *floor = pivot.cheap;
                        preliminary.truncate(limit);
                    }
                }
            }
        }
    }
    families.map(|(_, mut preliminary, count, _)| {
        Rank::keep_best(&mut preliminary, limit);
        let winners = preliminary
            .into_iter()
            .map(|Rank { order, .. }| {
                let (left, right) = horizontal[order / vertical.len()];
                let (top, bottom) = vertical[order % vertical.len()];
                Preliminary::new(left, top, right, bottom)
            })
            .collect();
        (winners, count)
    })
}

#[cfg(test)]
mod ranking_tests {
    use super::*;

    #[test]
    fn shared_column_preserves_auto_ties_counts_and_rank() {
        let presets = AUTO_FAMILIES.map(format_preset);
        for (width, height) in [
            (141, 141),
            (372, 213),
            (213, 372),
            (17, 13),
            (3, 5),
            (1200, 873),
        ] {
            let peaks = |n: usize| (1..n).step_by((n / 22).max(1)).collect::<Vec<_>>();
            let image = WorkingImage {
                width,
                height,
                luma: vec![],
            };
            let edge = |i| {
                if width == height {
                    1.0
                } else {
                    (i % 9) as f64 / 8.0
                }
            };
            let profile = AngleProfile {
                row_edges: (0..height).map(edge).collect(),
                col_edges: (0..width).map(edge).collect(),
                x_peaks: peaks(width),
                y_peaks: peaks(height),
                edge_norm: 0.65,
            };
            for (limit, penalty) in [(0, 0.), (5, 0.00375), (1000, 0.)] {
                let grouped = rank_columns(&image, &profile, presets, penalty, limit);
                for (preset, (actual, count)) in presets.into_iter().zip(grouped) {
                    let (expected, total) = shortlist(&image, &profile, preset, penalty, limit);
                    assert_eq!(count, total);
                    assert!(actual == expected, "{width}x{height}, {limit}, {preset:?}");
                }
            }
        }
    }

    #[test]
    fn axis_terms_reproduce_center_scores_at_odd_and_even_sizes() {
        for (width, height) in [(1, 1), (801, 533), (1200, 900), (211, 701)] {
            for i in 0..width {
                let (l, r, t, b) = (i / 2, i, 0, (i * 13) % height);
                let x = center_axis_squared(l, r, width);
                let y = center_axis_squared(t, b, height);
                let dx = ((l + r) as f64 / 2.0 - width as f64 / 2.0).abs()
                    / (width as f64 / 2.0).max(1.0);
                let dy = ((t + b) as f64 / 2.0 - height as f64 / 2.0).abs()
                    / (height as f64 / 2.0).max(1.0);
                let expected = clamp(1.0 - (dx * dx + dy * dy).sqrt() / 0.85, 0.0, 1.0);
                assert_eq!(center_from_axes(x, y).to_bits(), expected.to_bits());
            }
        }
    }

    #[test]
    fn compact_ranks_resolve_discovery_order_before_recovering_bounds() {
        assert_eq!(std::mem::size_of::<Rank>(), 16);
        let mut tied: Vec<_> = (0..100)
            .rev()
            .map(|order| Rank { cheap: 0.75, order })
            .collect();
        tied.sort_unstable_by(Rank::compare);
        assert!(tied.iter().enumerate().all(|(i, r)| r.order == i));
    }

    #[test]
    fn minimum_height_includes_exact_area_threshold() {
        for (w, h) in [(800, 533), (200, 200), (311, 205), (1200, 1200), (3, 5)] {
            for dx in 1..w {
                let min = minimum_height(w * h, dx);
                for dy in [min.saturating_sub(1), min, min + 1] {
                    if dy > h {
                        continue;
                    }
                    let area = (dx * dy) as f64 / (w * h) as f64;
                    assert_eq!(dy >= min, area_score_for_target(area, 0.55) > 0.05);
                }
            }
        }
    }

    #[test]
    fn indexed_ranking_matches_exhaustive_scores_counts_and_discovery_ties() {
        for (width, height) in [(160, 160), (311, 205), (205, 311), (17, 13)] {
            let peaks = |n: usize| (1..n).step_by((n / 24).max(1)).collect::<Vec<_>>();
            let image = WorkingImage {
                width,
                height,
                luma: vec![],
            };
            let edge = |i| {
                if width == height {
                    1.0
                } else {
                    (i % 7) as f64 / 7.0
                }
            };
            let profile = AngleProfile {
                row_edges: (0..height).map(edge).collect(),
                col_edges: (0..width).map(edge).collect(),
                x_peaks: peaks(width),
                y_peaks: peaks(height),
                edge_norm: 0.65,
            };
            for format in ["35mm", "6x6", "6x7", "half_frame", "6x12", "6x17", "auto"] {
                let preset = format_preset(format);
                let mut expected = Vec::new();
                for (left, right) in spans(&profile.x_peaks, width) {
                    for (top, bottom) in spans(&profile.y_peaks, height) {
                        let rect = Preliminary::new(left, top, right, bottom);
                        let c = geometry_candidate(&image, &profile, rect, 0.0, preset);
                        if c.area_score > 0.05 && c.aspect_score > 0.05 {
                            expected.push((c.confidence, (left, right, top, bottom)));
                        }
                    }
                }
                for (limit, penalty) in [(1000, 0.0), (5, 0.00375)] {
                    let mut ordered = expected.clone();
                    ordered.sort_by(|a, b| (b.0 - penalty).total_cmp(&(a.0 - penalty)));
                    let (actual, count) = shortlist(&image, &profile, preset, penalty, limit);
                    assert_eq!(count, ordered.len(), "{format} {width}x{height}");
                    assert_eq!(actual.len(), limit.min(count));
                    for (rect, (score, coords)) in actual.iter().zip(ordered) {
                        let c = geometry_candidate(&image, &profile, *rect, 0.0, preset);
                        assert_eq!(c.confidence.to_bits(), score.to_bits());
                        assert_eq!((c.left, c.right, c.top, c.bottom), coords);
                    }
                }
            }
        }
    }
}
