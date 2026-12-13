use super::*;

#[test]
fn tight_square_keeps_strokes_behind_a_soft_gap() {
    let settings: DetectSettings = serde_json::from_value(serde_json::json!({
        "format": "auto", "target": "inside_image", "insetMode": "auto",
        "maxRotationDegrees": 10.0, "minConfidence": 0.65, "aspectLock": true
    }))
    .unwrap();
    for (w, h) in [(756, 504), (1200, 800)] {
        let start = (w / 4) as f64 + 0.35;
        let span = h - 2 * (h / 32);
        let mut image = WorkingImage {
            width: w,
            height: h,
            luma: vec![0.01; w * h],
        };
        for y in h / 32..h - h / 32 {
            let dy = y as f64 + 0.5 - h as f64 / 2.;
            for x in 12..w {
                let d = x as f64 - start - 0.0075 * dy;
                image.luma[y * w + x] = if d < -28. || d > span as f64 + 28. {
                    0.39
                } else if d < 0. || d >= span as f64 {
                    0.7
                } else if d > 0.006 * h as f64
                    && d < 0.03 * h as f64
                    && dy.abs() < 0.21 * h as f64
                    && y % 24 < 11
                {
                    0.1
                } else if d < 0.1 * h as f64 {
                    if dy.abs() < 0.27 * h as f64 {
                        0.64
                    } else {
                        0.69
                    }
                } else if d > 0.85 * h as f64 {
                    0.68
                } else {
                    0.49 + 0.09 * (d / 20.).sin()
                };
            }
        }
        for mirror in [false, true] {
            if mirror {
                for row in image.luma.chunks_mut(w) {
                    row.reverse();
                }
            }
            let c = strip_square(&image, 10.).expect("visible gap pair").best;
            let (crop, _, _) = crop_from_candidate_with_diagnostics(c, &image, &settings);
            let b = crop_pixel_bounds(crop, &image);
            let cut = if mirror { w - b.right } else { b.left };
            assert!(
                c.boundary_valid && (1..=2).contains(&(cut - w / 4)),
                "lost strokes at {cut} of {w}"
            );
            assert!((crop.angle_degrees.abs() - 0.43).abs() < 0.07, "{crop:?}");
            assert_eq!(b.right - b.left, b.bottom - b.top);
        }
    }
}

#[test]
fn a_shaded_gap_needs_the_same_step_through_both_ends() {
    let mut im = open_strip(false);
    for y in 12..492 {
        let row = &mut im.luma[y * 756..(y + 1) * 756];
        row[..12].fill(0.01);
        row[70..110].fill(if y < 170 { 0.80 } else { 0.94 });
        row[590..630].fill(0.94);
    }
    let c = strip_square(&im, 10.)
        .expect("strong edge on uneven film")
        .best;
    assert!(c.boundary_valid && c.left.abs_diff(110) <= 1 && c.right.abs_diff(590) <= 1);
    // The same lines confined to the middle of the scene do not
    // identify either film gap.
    for y in (12..125).chain(379..492) {
        im.luma[y * 756 + 70..y * 756 + 630].fill(0.44);
    }
    assert!(strip_square(&im, 10.).is_none());
}

#[test]
fn soft_rail_beats_a_reflection_near_the_outside_of_the_holder() {
    let (width, height) = (1200, 800);
    let mut im = WorkingImage {
        width,
        height,
        luma: vec![0.01; width * height],
    };
    for y in 67..736 {
        for x in 42..width {
            im.luma[y * width + x] = if (339..1008).contains(&x) {
                0.60 + 0.12 * (x as f64 / 19.).sin()
            } else if (302..1072).contains(&x) {
                0.91
            } else {
                0.53
            };
        }
    }
    // A thin glint is followed by black material, then the smooth
    // transition from the holder to the illuminated strip.
    for (start, levels) in [
        (23, &[0.05, 0.19, 0.17, 0.05][..]),
        (60, &[0.04, 0.09, 0.19, 0.36, 0.39, 0.66, 0.88][..]),
    ] {
        for (i, &v) in levels.iter().enumerate() {
            let y = height - 1 - start - i;
            im.luma[y * width..(y + 1) * width].fill(v);
        }
    }
    let c = strip_square(&im, 10.)
        .expect("square between the clear gaps")
        .best;
    assert!(c.boundary_valid && c.left.abs_diff(339) <= 1 && c.right.abs_diff(1008) <= 1);
    assert!(c.bottom.abs_diff(736) <= 3);
}

#[test]
fn shaded_corners_require_a_local_step_on_the_faint_side() {
    let (width, height) = (756, 504);
    for mirror in [false, true] {
        for kind in ["step", "flat", "gradient"] {
            let mut im = WorkingImage {
                width,
                height,
                luma: vec![0.01; width * height],
            };
            for y in 12..492 {
                for x in 20..width {
                    let col = if mirror { width - 1 - x } else { x };
                    let drop = match kind {
                        "step" => f64::from(x >= 165) * 0.45,
                        "gradient" => ((x as f64 - 150.) / 30.).clamp(0., 1.),
                        _ => 0.,
                    };
                    im.luma[y * width + col] = if !(120..384).contains(&y) {
                        0.67
                    } else if (260..645).contains(&x) {
                        0.59 + 0.12 * (x as f64 / 19.).sin()
                    } else if x < 260 {
                        (237. - drop) / 255.
                    } else {
                        0.92
                    };
                }
            }
            let found = strip_square(&im, 10.);
            if kind == "step" {
                let c = found.expect("shaded negative").best;
                let (l, r) = if mirror {
                    (width - c.right, width - c.left)
                } else {
                    (c.left, c.right)
                };
                assert!(c.boundary_valid && c.confidence >= 0.65);
                assert!((165..=171).contains(&l) && r.abs_diff(645) <= 1);
            } else {
                assert!(found.is_none(), "missing step: {kind}");
            }
        }
    }
}

#[test]
fn both_faded_edges_must_have_a_measurable_step() {
    let mut im = open_strip(false);
    for y in 12..492 {
        for x in 0..756 {
            // Both exposure boundaries average less than one JPEG level.
            // A dark foreground object alone gives no indication of width.
            let base = 178.0 + ((y * 17 + x * 7) % 3) as f64;
            let drop = if (180..660).contains(&x) && y % 5 < 2 {
                1.
            } else {
                0.
            };
            im.luma[y * 756 + x] = if x < 20 {
                0.01
            } else if (310..470).contains(&x) && (165..360).contains(&y) {
                0.22
            } else {
                (base - drop) / 255.
            };
        }
    }
    let c = strip_square(&im, 10.).expect("both faint boundaries").best;
    assert!(c.left.abs_diff(180) <= 1 && c.right.abs_diff(660) <= 1);
    assert!(c.boundary_valid && c.confidence >= 0.65);
    for y in 12..492 {
        for x in 660..756 {
            im.luma[y * 756 + x] -= if y % 5 < 2 { 1. / 255. } else { 0. };
        }
    }
    assert!(strip_square(&im, 10.).is_none(), "missing right edge");
    for y in 12..492 {
        for x in 660..756 {
            im.luma[y * 756 + x] += ((x - 660) as f64 / 12.).min(1.) / 255.;
        }
    }
    assert!(strip_square(&im, 10.).is_none(), "vignetting is not a step");
}

#[test]
fn faint_continuous_step_is_distinct_from_flat_film() {
    let mut im = open_strip(false);
    for y in 12..492 {
        im.luma[y * 756..y * 756 + 12].fill(0.01);
        im.luma[y * 756 + 110..y * 756 + 170].fill(0.8476);
    }
    let c = strip_square(&im, 10.).expect("faint edge").best;
    assert!(c.left.abs_diff(110) <= 1);
    for y in 12..492 {
        im.luma[y * 756 + 110..y * 756 + 170].fill(0.85);
    }
    assert!(strip_square(&im, 10.).is_none());
}

#[test]
fn defocused_rail_is_a_single_ramp() {
    let mut im = open_strip(false);
    for y in 12..492 {
        im.luma[y * 756..y * 756 + 12].fill(0.01);
    }
    for (i, v) in [0.07, 0.26, 0.4, 0.73, 0.92].into_iter().enumerate() {
        im.luma[(10 + i) * 756 + 12..(11 + i) * 756].fill(v);
    }
    let a = strip_rail(&im, false, false).expect("gradual rail");
    assert!((12.0..=14.0).contains(&a.depth));
}

#[test]
fn dark_dust_on_a_narrow_gap_does_not_shift_the_film_base() {
    let mut im = open_strip(false);
    for y in 12..492 {
        im.luma[y * 756..y * 756 + 12].fill(0.01);
        im.luma[y * 756 + 70..y * 756 + 107].fill(0.38);
        if y % 4 == 0 {
            im.luma[y * 756 + 107..y * 756 + 110].fill(0.51);
        }
    }
    let r = GapEdge {
        x: 590,
        base: 0.85,
        score: 0.8,
    };
    let l = narrow_gap(&im, r, 480., 0., 1).expect("dusty gap");
    assert!(l.x.abs_diff(110) <= 1 && (l.base - 0.85).abs() < 0.02);
}

#[test]
fn two_rows_of_holes_can_define_the_square_without_black_rails() {
    let mut im = open_strip(true);
    for y in 0..504 {
        for x in 0..756 {
            im.luma[y * 756 + x] = if !(20..484).contains(&y) && x % 42 < 16 {
                1.
            } else if (110..610).contains(&x) {
                0.35 + 0.10 * (x as f64 / 8.).sin()
            } else if (70..660).contains(&x) {
                if x >= 610 && y < 270 {
                    0.72
                } else {
                    0.85
                }
            } else {
                0.43
            };
        }
    }
    let frame = strip_square(&im, 10.).expect("perforated square").best;
    assert!(frame.left.abs_diff(110) <= 1 && frame.right.abs_diff(610) <= 1);
    assert_eq!(square_perforations(&im, frame), [Some(23), Some(23)]);
    let mut shifted = im.clone();
    for row in shifted.luma.chunks_exact_mut(756) {
        row.rotate_left(76);
    }
    let c = strip_square(&shifted, 10.)
        .expect("shifted perforated square")
        .best;
    assert!(c.left.abs_diff(34) <= 1 && c.right.abs_diff(534) <= 1);
    for y in 0..20 {
        im.luma.copy_within(20 * 756..21 * 756, y * 756);
    }
    assert!(strip_square(&im, 10.).is_none());
    // The scan stops at the very ends of the top holes. A single
    // row of tips must be in phase with the complete opposite row.
    for offset in [21, 0] {
        im.luma.copy_within(20 * 756..21 * 756, 0);
        for x in 110..510 {
            if (x + offset) % 42 < 13 {
                im.luma[x] = 1.;
            }
        }
        let hit = strip_square(&im, 10.);
        if offset > 0 {
            assert!(hit.is_none());
        } else {
            let c = hit.expect("eight corroborated tips").best;
            let [Some(a), Some(b)] = square_perforations(&im, c) else {
                panic!("missing tips")
            };
            assert!((4..=8).contains(&a) && b == 23);
        }
    }
}

#[test]
fn a_shadow_against_black_film_holder_has_a_weak_but_continuous_step() {
    let mut im = open_strip(false);
    for y in 12..492 {
        im.luma[y * 756..y * 756 + 12].fill(0.01);
    }
    for y in 12..38 {
        for x in 110..590 {
            let t = (y as f64 - 24.).max(0.) / 14.;
            im.luma[y * 756 + x] = (1. - t) * 0.105 + t * im.luma[38 * 756 + x];
        }
    }
    let c = strip_square(&im, 10.).expect("weak rail").best;
    assert!(c.boundary_valid && (12..=15).contains(&c.top), "{c:?}");
    for y in 0..12 {
        im.luma[y * 756 + 110..y * 756 + 590].fill(0.105);
    }
    let hit = strip_square(&im, 10.);
    assert!(hit.is_none_or(|e| !e.best.boundary_valid));
}

#[test]
fn one_rail_needs_a_visible_film_step_on_the_other_side() {
    let mut im = open_strip(false);
    for y in 12..504 {
        im.luma[y * 756..y * 756 + 12].fill(0.01);
        for x in 110..602 {
            im.luma[y * 756 + x] = if y < 498 {
                0.35 + 0.1 * (x as f64 / 8.).sin()
            } else {
                0.85
            };
        }
        im.luma[y * 756 + 602..y * 756 + 630].fill(0.85);
    }
    let c = strip_square(&im, 10.).expect("bright lower border").best;
    assert!(c.boundary_valid && c.left.abs_diff(110) <= 1 && c.right.abs_diff(602) <= 1);
    assert!(c.bottom.abs_diff(498) <= 1);
    for y in 498..504 {
        im.luma[y * 756 + 110..y * 756 + 220].fill(0.39);
    }
    let partial = strip_square(&im, 10.);
    assert!(
        partial.is_none_or(|e| !e.best.boundary_valid),
        "bottom corner cut off"
    );
    for y in 498..504 {
        im.luma.copy_within(497 * 756..498 * 756, y * 756);
    }
    let r = detect_auto_evaluation(&im, 10.);
    assert!(
        r.is_none_or(|e| !e.best.boundary_valid),
        "bottom is cut off"
    );
}

#[test]
fn a_diagonal_scene_line_at_one_end_cannot_define_the_film_tilt() {
    let mut image = open_strip(false);
    for y in 12..492 {
        let x = 590 - ((y as usize).saturating_sub(180) / 10).min(14);
        for u in x..590 {
            image.luma[y * 756 + u] = 0.85;
        }
    }
    // The entire lower half blends into the clear base. At the top
    // the scene turns away from the straight edge of the negative.
    assert!(gap_slope(&image, 590, -1.).is_none());
}

#[test]
fn a_full_clean_edge_outweighs_a_conflicting_textured_one() {
    let mut image = open_strip(false);
    for y in 12..492 {
        let left = if y > 320 { 115 } else { 110 };
        let right = (590. - 0.007 * (y as f64 - 252.)).round() as usize;
        for x in 96..610 {
            image.luma[y * 756 + x] = if (left..right).contains(&x) {
                0.4 + 0.09 * (x as f64 / 8.).sin()
            } else {
                0.85
            };
        }
    }
    let frame = strip_square(&image, 10.).expect("strong pair of gaps").best;
    assert!((frame.angle_degrees + 0.4).abs() <= 0.1, "{frame:?}");
}

#[test]
fn closed_holder_cannot_rely_on_a_secondary_rail_step() {
    let mut image = open_strip(false);
    for y in 12..492 {
        image.luma[y * 756..y * 756 + 12].fill(0.01);
    }
    for y in 12..24 {
        image.luma[y * 756 + 12..(y + 1) * 756].fill(if y < 20 { 0.35 } else { 0.93 });
    }
    assert!(strip_square(&image, 10.).is_none());
}

#[test]
fn a_single_repeating_scene_pattern_is_darker_than_open_holes() {
    for value in [0.83, 0.995] {
        let mut image = open_strip(false);
        for y in 12..492 {
            if y % 32 < 13 {
                image.luma[y * 756 + 160..y * 756 + 168].fill(value);
            }
        }
        let photo = PhotoContext::new(&image, false);
        assert_eq!(photo.bands.len(), 1, "{:?}", photo.bands);
        let result = detect_auto_in(&photo, 10.).expect("strong square boundaries");
        assert_eq!(
            result.best.boundary_valid,
            value < 0.85,
            "{:?}",
            result.best
        );
    }
}

#[test]
fn a_single_visible_row_of_holes_requires_review_on_a_square() {
    let mut image = open_strip(true);
    for y in 470..492 {
        image.luma.copy_within(469 * 756..470 * 756, y * 756);
    }
    let evaluation = detect_auto_evaluation(&image, 10.);
    assert!(
        evaluation.is_none_or(|e| !e.best.boundary_valid),
        "partial row"
    );
}

fn open_strip(holes: bool) -> WorkingImage {
    let (width, height) = (756, 504);
    let mut luma = vec![0.03; width * height];
    for y in 12..492 {
        for x in 0..width {
            luma[y * width + x] = if holes && !(34..470).contains(&y) && x % 40 < 16 {
                1.
            } else if (110..590).contains(&x) {
                0.35 + 0.1 * (x as f64 / 8.).sin()
            } else if (70..630).contains(&x) {
                0.85
            } else {
                0.43
            };
        }
    }
    WorkingImage {
        width,
        height,
        luma,
    }
}

#[test]
fn off_center_square_needs_two_strong_edges_even_near_the_scan_limit() {
    let (width, height) = (800, 534);
    let mut image = WorkingImage {
        width,
        height,
        luma: vec![0.02; width * height],
    };
    for y in 21..495 {
        for x in 60..width {
            image.luma[y * width + x] = if (296..770).contains(&x) {
                0.62 + 0.18 * (x as f64 / 31.).cos()
            } else if x >= 246 {
                0.97
            } else {
                0.54
            };
        }
    }
    let frame = strip_square(&image, 10.)
        .expect("full displaced square")
        .best;
    assert!(
        frame.boundary_valid && frame.left.abs_diff(296) <= 1 && frame.right.abs_diff(770) <= 1
    );
    for row in image.luma.chunks_exact_mut(width).take(495).skip(21) {
        row[770..].fill(0.52);
    }
    assert!(strip_square(&image, 10.).is_none());
}

#[test]
fn clear_film_around_a_full_frame_overrides_two_vertical_scene_lines() {
    let (width, height) = (800, 534);
    let mut image = WorkingImage {
        width,
        height,
        luma: vec![0.01; width * height],
    };
    for y in 17..517 {
        for x in 0..width {
            image.luma[y * width + x] = if !(27..507).contains(&y) || !(40..760).contains(&x) {
                0.74
            } else if (132..150).contains(&x) || (650..669).contains(&x) {
                0.65
            } else {
                0.35 + 0.12 * ((x + 2 * y) as f64 / 26.).sin()
            };
        }
    }
    let full = detect_auto_evaluation(&image, 10.)
        .expect("verified outer gate")
        .best;
    assert!(
        full.boundary_valid && full.left.abs_diff(40) <= 1 && full.right.abs_diff(760) <= 1,
        "{full:?}"
    );
}

#[test]
fn strip_with_adjacent_exposures_on_both_ends_has_no_dark_end() {
    let image = open_strip(false);
    let c = strip_square(&image, 10.).expect("strong pair of gaps").best;
    assert!(c.left.abs_diff(110) <= 1 && c.right.abs_diff(590) <= 1);
    let mut partial = image;
    for y in 0..12 {
        partial.luma.copy_within(12 * 756..13 * 756, y * 756);
    }
    assert!(strip_square(&partial, 10.).is_none());
}

#[test]
fn narrow_sprocket_tips_are_distinct_from_isolated_highlights() {
    let mut image = open_strip(true);
    let c = strip_square(&image, 10.).unwrap().best;
    // A torn sprocket protrudes by one row over only three pixels.
    image.luma[34 * 756 + 165..34 * 756 + 168].fill(0.99);
    // An equally bright mark in the picture is unrelated to the holes.
    image.luma[44 * 756 + 165..44 * 756 + 178].fill(0.99);
    assert_eq!(square_perforations(&image, c), [Some(38), Some(37)]);
}

#[test]
fn narrow_sprocket_clearance_excludes_a_soft_halo_but_preserves_scene_detail() {
    let mut image = open_strip(true);
    let c = strip_square(&image, 10.).unwrap().best;
    for (profile, edge) in [
        ([0.65, 0.64, 0.64, 0.62, 0.56, 0.50, 0.49, 0.49], 41),
        ([0.80, 0.78, 0.72, 0.44, 0.24, 0.22, 0.21, 0.21], 37),
    ] {
        for (i, v) in profile.into_iter().enumerate() {
            image.luma[(34 + i) * 756 + 154..(34 + i) * 756 + 182].fill(v);
        }
        assert_eq!(square_perforations(&image, c), [Some(edge), Some(37)]);
    }
}

#[test]
fn tight_square_clears_a_thin_horizontal_gap_at_either_end() {
    let mut c = strip_square(&open_strip(false), 10.).unwrap().best;
    for (width, height, reserve) in [(756, 504, 2), (1200, 800, 3)] {
        let l = width / 5;
        let r = l + height - 10;
        (c.left, c.top, c.right, c.bottom, c.angle_degrees) = (l, 5, r, height - 5, 0.);
        for bottom in [false, true] {
            let mut image = WorkingImage {
                width,
                height,
                luma: vec![0.4; width * height],
            };
            let edge = if bottom { 3 } else { 1 };
            let row = |d| if bottom { height - 1 - d } else { d };
            let range = if bottom {
                l..l + height / 6
            } else {
                r - height / 6..r
            };
            // A bright feature inside the exposure ends at the first
            // retained pixel. It does not continue outside the frame.
            for d in 5..5 + reserve {
                for x in range.clone() {
                    image.luma[row(d) * width + x] = 0.8;
                }
            }
            assert_eq!(tight_insets(c, &image)[edge], reserve);
            for d in 2..5 {
                for x in range.clone().take(height / 36) {
                    image.luma[row(d) * width + x] = 0.8;
                }
            }
            assert_eq!(tight_insets(c, &image)[edge], reserve);
            for d in 2..5 {
                for x in range.clone() {
                    image.luma[row(d) * width + x] = 0.8;
                }
            }
            assert_eq!(tight_insets(c, &image)[edge], reserve + 2);
        }
    }
}

#[test]
fn unlocked_square_clears_a_gap_that_widens_at_one_end() {
    let mut image = open_strip(false);
    let mut c = strip_square(&image, 10.).unwrap().best;
    (c.left, c.top, c.right, c.bottom, c.angle_degrees) = (110, 12, 590, 492, 0.);
    let mut settings: DetectSettings = serde_json::from_value(serde_json::json!({
        "format": "auto", "target": "inside_image", "insetMode": "auto",
        "maxRotationDegrees": 10.0, "minConfidence": 0.65, "aspectLock": false
    }))
    .unwrap();
    let bounds = |im: &WorkingImage, settings: &DetectSettings| {
        let (crop, _, _) = crop_from_candidate_with_diagnostics(c, im, settings);
        crop_pixel_bounds(crop, im)
    };
    // An isolated defect and a strong line inside the scene must not
    // move the clean sides.
    for y in 12..492 {
        let row = &mut image.luma[y * 756..(y + 1) * 756];
        row[110..113].fill(if y < 28 { 0.85 } else { 0.55 });
        row[113] = 0.1;
    }
    let clean = bounds(&image, &settings);
    assert_eq!((clean.left, clean.right), (112, 588));
    for y in 12..492 {
        let row = &mut image.luma[y * 756..(y + 1) * 756];
        if y >= 388 {
            row[110..113].fill(0.85);
        }
        if y < 96 {
            row[588..590].fill(0.85);
        }
    }
    for format in ["auto", "6x6"] {
        settings.format = format.to_string();
        let guarded = bounds(&image, &settings);
        assert_eq!((guarded.left, guarded.right), (115, 586));
        assert_eq!((guarded.top, guarded.bottom), (clean.top, clean.bottom));
    }
}

#[test]
fn perforated_square_keeps_no_holes_and_respects_the_lock() {
    let image = open_strip(true);
    let evaluation = detect_auto_evaluation(&image, 10.).expect("perforated square");
    let c = evaluation.best;
    assert!(
        c.boundary_valid && c.left.abs_diff(110) <= 2 && c.right.abs_diff(590) <= 2,
        "{c:?}"
    );
    for locked in [true, false] {
        let settings: DetectSettings = serde_json::from_value(serde_json::json!({
            "format": "auto", "target": "inside_image", "insetMode": "auto",
            "maxRotationDegrees": 10.0, "minConfidence": 0.65, "aspectLock": locked
        }))
        .unwrap();
        let (crop, _, _) = crop_from_candidate_with_diagnostics(c, &image, &settings);
        let b = crop_pixel_bounds(crop, &image);
        assert!(
            (35..=39).contains(&b.top) && (465..=469).contains(&b.bottom),
            "{b:?}"
        );
        if locked {
            assert_eq!(b.right - b.left, b.bottom - b.top);
        } else {
            assert!((111..=114).contains(&b.left) && (586..=589).contains(&b.right));
        }
    }
}

fn scan(torn: bool) -> WorkingImage {
    let (width, height) = (600, 400);
    let mut luma = vec![0.015; width * height];
    for y in 13..387 {
        let left = (119.0 - (y as f64 - 200.0) * 0.012).round() as usize;
        for x in 20..width {
            luma[y * width + x] = if (left..left + 374).contains(&x) {
                0.38 + 0.07 * (x as f64 / 8.0).sin()
            } else if x < left && torn {
                if x < 175 - y / 4 {
                    0.92
                } else {
                    0.02
                }
            } else if (left - 27..left + 401).contains(&x) {
                0.75
            } else {
                0.24
            };
        }
    }
    WorkingImage {
        width,
        height,
        luma,
    }
}

#[test]
fn sloping_rails_do_not_split_a_single_interframe_gap() {
    let (width, height) = (756, 504);
    let mut image = WorkingImage {
        width,
        height,
        luma: vec![0.015; width * height],
    };
    for y in 0..height {
        for x in 0..width {
            let u = x as isize + (0.029 * (y as f64 - 252.)).round() as isize;
            let v = y as isize - (0.029 * (x as f64 - 378.)).round() as isize;
            if (20..464).contains(&v) {
                image.luma[y * width + x] = if (162..605).contains(&u) {
                    if (213..555).contains(&u) {
                        0.32 + 0.1 * (x as f64 / 12.).sin()
                    } else {
                        0.70
                    }
                } else if (121..665).contains(&u) {
                    0.78
                } else {
                    0.40
                };
            }
        }
    }
    let frame = strip_square(&image, 10.)
        .expect("one continuous gap per side")
        .best;
    assert!(
        frame.left.abs_diff(162) <= 1 && frame.right.abs_diff(605) <= 1,
        "{frame:?}"
    );
    assert!((frame.angle_degrees + 1.66).abs() < 0.12);
}

#[test]
fn exposed_square_can_tilt_relative_to_the_rails() {
    let frame = strip_square(&scan(false), 10.).unwrap().best;
    assert!((frame.angle_degrees + 0.69).abs() <= 0.14, "{frame:?}");
    assert!(frame.top >= 15 && frame.bottom <= 385);
}

#[test]
fn a_thin_rail_and_an_adjacent_frame_can_still_bound_a_square() {
    let (width, height) = (600, 400);
    for gap in [3, 32] {
        let mut image = WorkingImage {
            width,
            height,
            luma: vec![0.02; width * height],
        };
        for y in 0..377 {
            for x in 0..580 {
                image.luma[y * width + x] = if y == 0 {
                    0.39
                } else if (94..470).contains(&x) {
                    0.44 + 0.10 * (x as f64 / 12.).cos()
                } else if (94 - gap..500).contains(&x) {
                    0.8
                } else {
                    0.48
                };
            }
        }
        let c = strip_square(&image, 10.).expect("thin upper rail").best;
        assert!(
            c.left.abs_diff(94) <= 1 && c.right.abs_diff(470) <= 1,
            "{c:?}"
        );
        // If the top row already shows image detail, a square aspect
        // prior must not be used to invent a missing horizontal edge.
        image.luma.copy_within(width..2 * width, 0);
        assert!(
            !strip_square(&image, 10.)
                .expect("identified but clipped")
                .best
                .boundary_valid
        );
        assert!(
            !detect_auto_evaluation(&image, 10.)
                .unwrap()
                .best
                .boundary_valid
        );
    }
}

#[test]
fn damaged_end_cannot_identify_a_complete_square() {
    let image = scan(true);
    let frame = detect_auto_evaluation(&image, 2.0);
    assert!(
        frame.is_none_or(|f| !f.best.boundary_valid),
        "expected review"
    );
}
