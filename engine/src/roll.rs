const ROLL_TOLERANCE: f64 = 0.08;
const SETUP_CONFIDENCE: f64 = 0.85;
const SETUP_TOLERANCE: f64 = 0.02;
const SETUP_SUPPORT: usize = 3;

// A roll can contain two distinct scanning setups. Split on the edge with
// the widest repeated separation, ignoring isolated extremes and pairs.
// Verify the split on all four edges before trusting either group.
fn repeated_setups(results: &[PhotoResult]) -> Option<(CropResult, CropResult)> {
    let strong: Vec<_> = results
        .iter()
        .filter(|r| r.status == "ok" && r.confidence.unwrap_or_default() >= SETUP_CONFIDENCE)
        .filter_map(|r| r.crop)
        .collect();
    if strong.len() < 2 * SETUP_SUPPORT {
        return None;
    }

    let edges: [fn(&CropResult) -> f64; 4] = [|c| c.left, |c| c.top, |c| c.right, |c| c.bottom];
    let mut split = None;
    let mut widest = ROLL_TOLERANCE;
    for edge in edges {
        let mut values: Vec<_> = strong.iter().map(edge).collect();
        values.sort_unstable_by(f64::total_cmp);
        let low = values[SETUP_SUPPORT - 1];
        let high = values[values.len() - SETUP_SUPPORT];
        if high - low > widest {
            widest = high - low;
            split = Some((edge, (low + high) / 2.0));
        }
    }
    let (edge, pivot) = split?;
    let mut ids = std::collections::HashSet::new();
    if results
        .iter()
        .any(|r| r.status == "ok" && !ids.insert(&r.id))
    {
        return None;
    }
    let (low, high): (Vec<_>, Vec<_>) = strong.into_iter().partition(|c| edge(c) <= pivot);
    let supported_median = |group: &[CropResult]| {
        let center = median_crop(group);
        let count = group
            .iter()
            .filter(|&&c| crop_distance(c, center) <= SETUP_TOLERANCE)
            .count();
        // A few coincident frames in a scattered roll are not a setup.
        (count >= SETUP_SUPPORT && count * 2 > group.len()).then_some(center)
    };
    let a = supported_median(&low)?;
    let b = supported_median(&high)?;
    (crop_distance(a, b) > ROLL_TOLERANCE).then_some((a, b))
}

// A 35 mm strip can advance between shots while both rails stay put.
// Compare the dimensions separately so a wider crop cannot pass as a shift.
fn same_gate(c: CropResult, center: CropResult) -> bool {
    let w = center.right - center.left;
    let h = center.bottom - center.top;
    (0.62..=0.86).contains(&h)
        && (w - h).abs() <= 0.012
        && (c.right - c.left - w).abs() <= 0.007
        && (c.bottom - c.top - h).abs() <= 0.007
        && (c.top - center.top).abs() <= 0.012
        && (c.bottom - center.bottom).abs() <= 0.012
        && crop_distance(c, center) <= w * 0.15
}

// For mixed magnifications the normal two-position test can miss a sliding
// strip. Require a clear majority at the main scale and independent support
// at the other scale. The median is only a check, never a replacement crop.
fn second_strip(results: &[PhotoResult], height: f64) -> Option<CropResult> {
    let mut ids = std::collections::HashSet::new();
    let mut primary = 0;
    let mut other = Vec::new();
    for r in results.iter().filter(|r| r.status == "ok") {
        if !ids.insert(&r.id) {
            return None;
        }
        if r.confidence.unwrap_or_default() < SETUP_CONFIDENCE {
            continue;
        }
        let c = r.crop?;
        let h = c.bottom - c.top;
        if (h - height).abs() <= SETUP_TOLERANCE {
            primary += 1;
        } else if (h - height).abs() > ROLL_TOLERANCE {
            other.push(c);
        }
    }
    if primary * 2 <= ids.len() || other.len() < SETUP_SUPPORT {
        return None;
    }
    // The median left and right can come from different frames.
    let mut center = median_crop(&other);
    center.right = center.left + median(other.iter().map(|c| c.right - c.left).collect());
    center.bottom = center.top + median(other.iter().map(|c| c.bottom - c.top).collect());
    let count = other.iter().filter(|&&c| same_gate(c, center)).count();
    (count >= SETUP_SUPPORT && count * 2 > other.len()).then_some(center)
}

fn stabilize_roll(results: &mut [PhotoResult]) {
    let ok_crops = results
        .iter()
        .filter_map(|result| {
            if result.status == "ok" {
                result.crop
            } else {
                None
            }
        })
        .collect::<Vec<_>>();

    if ok_crops.len() < 5 {
        return;
    }

    // Both sides may land on the holder instead of the film without
    // either edge exceeding the position tolerance. Check size separately
    // only when a clear majority agree, irrespective of lateral shifts.
    let widths = |c: &CropResult| c.right - c.left;
    let heights = |c: &CropResult| c.bottom - c.top;
    let width = median(ok_crops.iter().map(widths).collect());
    let height = median(ok_crops.iter().map(heights).collect());
    let size_error = |c: &CropResult| (widths(c) - width).abs().max((heights(c) - height).abs());
    let stable_size = ok_crops.len() >= 8
        && ok_crops.iter().filter(|c| size_error(c) <= 0.012).count() * 4 >= ok_crops.len() * 3;
    let median_crop = median_crop(&ok_crops);
    let setups = repeated_setups(results);
    let second = if setups.is_none() && ok_crops.len() > 2 * SETUP_SUPPORT {
        second_strip(results, height)
    } else {
        None
    };
    // A square can slide horizontally within the wider scan. Multiple
    // clusters of x positions alone do not prove a change of setup.
    let same_strip = |c: &CropResult| {
        stable_size
            && height >= 0.80
            && width < height * 0.8
            && size_error(c) <= 0.012
            && (c.top - median_crop.top).abs() <= 0.012
            && (c.bottom - median_crop.bottom).abs() <= 0.012
    };
    for result in results {
        if result.status != "ok" {
            continue;
        }
        let Some(crop) = result.crop else {
            continue;
        };
        let distance = crop_distance(crop, median_crop);
        // Roll diagnostics are attached only when diagnostics were requested
        // (saveCandidates); the Python engine follows the same contract.
        if let Some(diagnostics) = result.diagnostics.as_mut() {
            diagnostics.roll = Some(RollDiagnostics {
                distance_from_median: round6(distance),
            });
        }
        // Never synthesize a crop. An exception for lateral travel needs
        // the same measured size and rails and a strong individual result.
        let outlier = match setups {
            Some((a, b)) => {
                let nearest = crop_distance(crop, a).min(crop_distance(crop, b));
                let translated = nearest <= width / 4.
                    && same_strip(&a)
                    && same_strip(&b)
                    && same_strip(&crop)
                    && result.confidence.unwrap_or_default() >= SETUP_CONFIDENCE;
                (nearest > SETUP_TOLERANCE && !translated)
                    || (distance > ROLL_TOLERANCE
                        && result.confidence.unwrap_or_default() < SETUP_CONFIDENCE)
            }
            None => {
                let square_shift = same_strip(&crop)
                    && distance <= width / 4.
                    && result.confidence.unwrap_or_default() >= 0.75;
                // A strongly measured 3:2 frame can travel down the strip
                // too. Keep the two rails and the dimensions fixed.
                let full_shift = stable_size
                    && (0.62..=0.86).contains(&height)
                    && (width - height).abs() <= 0.012
                    && size_error(&crop) <= 0.007
                    && (crop.top - median_crop.top).abs() <= 0.012
                    && (crop.bottom - median_crop.bottom).abs() <= 0.012
                    && distance <= width * 0.15
                    && result.confidence.unwrap_or_default() >= SETUP_CONFIDENCE;
                (distance > ROLL_TOLERANCE && !square_shift && !full_shift)
                    || (stable_size && size_error(&crop) > 0.035)
            }
        };
        if outlier
            && !(result.confidence.unwrap_or_default() >= SETUP_CONFIDENCE
                && second.is_some_and(|center| same_gate(crop, center)))
        {
            let confidence = result.confidence.unwrap_or(0.0).min(0.84);
            result.confidence = Some(round4(confidence));
            result.status = "skipped".to_string();
            let reason = if setups.is_some() {
                "Roll outlier: crop could not be verified against either setup"
            } else {
                "Roll outlier: crop differs from median setup"
            };
            result.reason = Some(reason.to_string());
            result.reason_code = Some("roll_outlier".to_string());
            result.crop = None;
        }
    }
}

fn median_crop(crops: &[CropResult]) -> CropResult {
    CropResult {
        left: median(crops.iter().map(|crop| crop.left).collect::<Vec<_>>()),
        top: median(crops.iter().map(|crop| crop.top).collect::<Vec<_>>()),
        right: median(crops.iter().map(|crop| crop.right).collect::<Vec<_>>()),
        bottom: median(crops.iter().map(|crop| crop.bottom).collect::<Vec<_>>()),
        angle_degrees: median(
            crops
                .iter()
                .map(|crop| crop.angle_degrees)
                .collect::<Vec<_>>(),
        ),
    }
}

fn median(mut values: Vec<f64>) -> f64 {
    if values.is_empty() {
        return 0.0;
    }
    values.sort_by(|a, b| a.total_cmp(b));
    let middle = values.len() / 2;
    if values.len() % 2 == 1 {
        values[middle]
    } else {
        (values[middle - 1] + values[middle]) / 2.0
    }
}

fn crop_distance(a: CropResult, b: CropResult) -> f64 {
    (a.left - b.left)
        .abs()
        .max((a.top - b.top).abs())
        .max((a.right - b.right).abs())
        .max((a.bottom - b.bottom).abs())
}

#[cfg(test)]
mod roll_tests {
    use super::*;

    fn roll(insets: &[f64]) -> Vec<PhotoResult> {
        insets
            .iter()
            .enumerate()
            .map(|(i, &x)| PhotoResult {
                id: i.to_string(),
                status: "ok".to_string(),
                confidence: Some(0.92),
                crop: Some(CropResult {
                    left: x,
                    top: x,
                    right: 1.0 - x,
                    bottom: 1.0 - x,
                    angle_degrees: i as f64,
                }),
                reason: None,
                reason_code: None,
                diagnostics: None,
                candidates: None,
            })
            .collect()
    }

    #[test]
    fn reject_an_isolated_wrong_size_even_if_both_edges_moved_less_than_eight_percent() {
        let mut results = roll(&[0.05; 12]);
        let extra = results[0].crop.as_mut().unwrap();
        extra.left = 0.01;
        extra.right = 0.99;
        let shifted = results[1].crop.as_mut().unwrap();
        shifted.left += 0.035;
        shifted.right += 0.035;
        stabilize_roll(&mut results);
        assert_eq!(results[0].reason_code.as_deref(), Some("roll_outlier"));
        assert!(results[1..].iter().all(|r| r.status == "ok"));
    }

    #[test]
    fn a_second_strip_can_move_sideways_only_with_three_matching_gates() {
        let make_batch = || {
            let mut batch = roll(&[0.035; 14]);
            for (i, x) in [0.09, 0.12, 0.15, 0.13, 0.115, 0.17].iter().enumerate() {
                let c = batch[i].crop.as_mut().unwrap();
                c.left = *x;
                c.right = x + 0.75;
                c.top = 0.125;
                c.bottom = 0.875;
            }
            batch[3].confidence = Some(0.82);
            batch[4].crop.as_mut().unwrap().right += 0.025;
            batch[5].crop.as_mut().unwrap().top -= 0.04;
            batch[5].crop.as_mut().unwrap().bottom -= 0.04;
            batch
        };
        let mut batch = make_batch();
        let expected = serde_json::to_value(&batch[..3]).unwrap();
        let mut valid = make_batch();
        valid.reverse();
        stabilize_roll(&mut valid);
        valid.reverse();
        assert_eq!(serde_json::to_value(&valid[..3]).unwrap(), expected);
        assert!(valid[3..6].iter().all(|r| r.status == "skipped"));
        assert!(valid[6..].iter().all(|r| r.status == "ok"));
        let mut copies = make_batch();
        copies[2].id = copies[1].id.clone();
        stabilize_roll(&mut copies);
        assert!(copies[..6].iter().all(|r| r.status == "skipped"));
        batch[1].confidence = Some(0.7);
        stabilize_roll(&mut batch);
        assert!(batch[..6].iter().all(|r| r.status == "skipped"));
    }

    #[test]
    fn lateral_travel_of_a_strong_full_gate_requires_unchanged_rails_and_size() {
        let mut results = roll(&[0.14; 16]);
        for (i, r) in results.iter_mut().take(4).enumerate() {
            let c = r.crop.as_mut().unwrap();
            c.left += 0.09;
            c.right += 0.09;
            match i {
                1 => r.confidence = Some(0.82),
                2 => {
                    c.top += 0.02;
                    c.bottom += 0.02;
                }
                3 => c.left -= 0.02,
                _ => {}
            }
        }
        stabilize_roll(&mut results);
        assert_eq!(results[0].status, "ok");
        assert!(results[1..4].iter().all(|v| v.status == "skipped"));
    }

    #[test]
    fn sliding_a_strip_preserves_a_measured_frame_but_not_a_wrong_width() {
        let mut results = roll(&[0.04; 12]);
        for (i, result) in results.iter_mut().enumerate() {
            let c = result.crop.as_mut().unwrap();
            c.left = if i < 3 {
                0.31
            } else {
                0.15 + (i % 3) as f64 * 0.02
            };
            c.right = c.left + 0.61;
        }
        results[1].crop.as_mut().unwrap().right -= 0.06;
        results[2].confidence = Some(0.66);
        stabilize_roll(&mut results);
        assert_eq!(results[0].status, "ok");
        assert_eq!(results[0].crop.unwrap().left, 0.31);
        assert_eq!(results[1].status, "skipped");
        assert_eq!(results[2].status, "skipped");
    }

    #[test]
    fn two_positions_of_the_same_square_strip_still_allow_horizontal_travel() {
        let mut results = roll(&[0.06; 12]);
        let shifts = [
            0.14, 0.22, 0.225, 0.235, 0.26, 0.315, 0.35, 0.32, 0.325, 0.29, 0.32, 0.31,
        ];
        for (r, x) in results.iter_mut().zip(shifts) {
            let c = r.crop.as_mut().unwrap();
            c.left = x;
            c.right = x + 0.585;
        }
        results[11].crop.as_mut().unwrap().right = 0.96;
        assert!(repeated_setups(&results).is_some());
        let mut moved = roll(&[0.06; 12]);
        for (r, base) in moved.iter_mut().zip(&results) {
            r.crop = base.crop;
        }
        moved[4].crop.as_mut().unwrap().top += 0.03;
        moved[9].confidence = Some(0.69);
        stabilize_roll(&mut moved);
        assert!(moved[4].crop.is_none() && moved[9].crop.is_none());
        stabilize_roll(&mut results);
        assert!(results[11].crop.is_none());
        for (r, x) in results[..11].iter().zip(shifts) {
            assert_eq!(r.crop.map(|c| c.left), Some(x));
        }
    }

    #[test]
    fn mixed_setups_preserve_individual_crops_and_reject_false_midpoint() {
        let mut results = roll(&[0.10, 0.30, 0.095, 0.305, 0.105, 0.295, 0.20]);
        let original = serde_json::to_value(&results[..6]).unwrap();
        results.reverse();
        stabilize_roll(&mut results);
        results.reverse();
        assert_eq!(serde_json::to_value(&results[..6]).unwrap(), original);
        assert_eq!(results[6].reason_code.as_deref(), Some("roll_outlier"));
        assert_eq!(
            results[6].reason.as_deref(),
            Some("Roll outlier: crop could not be verified against either setup")
        );
        assert!(results[6].crop.is_none());
    }

    #[test]
    fn duplicate_ids_and_diffuse_groups_are_not_evidence_for_two_setups() {
        let mut copies = roll(&[0.10, 0.10, 0.10, 0.10, 0.10, 0.30, 0.305, 0.295]);
        copies[7].id = copies[6].id.clone();
        stabilize_roll(&mut copies);
        assert!(copies[5..].iter().all(|r| r.status == "skipped"));

        let mut scattered = roll(&[
            0.04, 0.07, 0.10, 0.10, 0.10, 0.13, 0.16, 0.24, 0.27, 0.30, 0.30, 0.30, 0.33, 0.36,
        ]);
        stabilize_roll(&mut scattered);
        assert_eq!(scattered[2].status, "skipped");
        assert_eq!(scattered[6].status, "ok");
    }

    #[test]
    fn minority_needs_three_strong_verified_matches_on_all_edges() {
        let mut results = roll(&[0.10, 0.10, 0.10, 0.10, 0.10, 0.30, 0.305, 0.295]);
        results.push(failed_result("x".into(), "failed".into(), "engine_error"));
        results[7].confidence = Some(0.72);
        stabilize_roll(&mut results);
        assert!(results[5..8].iter().all(|r| r.status == "skipped"));
        assert_eq!(results[8].status, "failed");

        let mut results = roll(&[0.10, 0.10, 0.10, 0.10, 0.10, 0.30, 0.305, 0.295]);
        results[7].crop.as_mut().unwrap().bottom = 0.8;
        stabilize_roll(&mut results);
        assert!(results[5..].iter().all(|r| r.status == "skipped"));

        let mut results = roll(&[0.10, 0.10, 0.10, 0.10, 0.10, 0.30, 0.305, 0.295]);
        stabilize_roll(&mut results);
        assert!(results
            .iter()
            .all(|r| r.status == "ok" && r.confidence == Some(0.92)));
    }
}
