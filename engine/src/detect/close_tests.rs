use super::*;

#[test]
fn uneven_clear_film_preserves_the_measured_sky_edge() {
    // The histogram peak is darker than the clear strip immediately
    // before the exposure. Do not spend a second margin on all four sides.
    let (width, height) = (756, 504);
    for flipped in [false, true] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.75; width * height],
        };
        for y in 0..height {
            let d = if flipped { height - 1 - y } else { y };
            for x in 0..width {
                im.luma[y * width + x] = if !(4..497).contains(&d) {
                    0.06
                } else if d >= 484 {
                    if d < 491 {
                        0.795
                    } else {
                        0.75
                    }
                } else if !(31..735).contains(&x) || d < 13 {
                    if (27..739).contains(&x) && d >= 9 {
                        0.766
                    } else {
                        0.75
                    }
                } else if d >= 416 {
                    0.735
                        + 0.012 * (1.59 * d as f64 + 0.05 * x as f64).sin()
                        + 0.016 * (0.043 * x as f64).sin()
                } else {
                    0.48 + 0.08 * (0.06 * d as f64 + 0.04 * x as f64).sin()
                };
            }
        }
        let c = close_negative(&im, 10., None).unwrap().best;
        assert_eq!((c.left, c.right), (31, 735));
        let vertical = if flipped { (20, 491) } else { (13, 484) };
        assert_eq!((c.top, c.bottom), vertical);
    }
}

#[test]
fn signed_gate_prefers_four_consistent_fits_on_a_pale_sky() {
    let (width, height) = (756, 504);
    let mut im = WorkingImage {
        width,
        height,
        luma: vec![0.78; width * height],
    };
    for y in 0..height {
        for x in 0..width {
            let u = x as i32 - (0.004 * (y as f64 - 252.)).round_ties_even() as i32;
            let v = y as i32 + (0.004 * (x as f64 - 378.)).round_ties_even() as i32;
            im.luma[y * width + x] = if !(4..492).contains(&y) {
                0.02
            } else if !(32..735).contains(&u) || !(15..483).contains(&v) {
                0.78
            } else if v >= 407 {
                0.78 - 0.014
            } else {
                0.49 + 0.051 * ((2 * x + y) as f64 / 30.).sin()
            };
        }
    }
    let c = close_negative(&im, 10., None).unwrap().best;
    assert!((c.angle_degrees - 0.23).abs() <= 0.04, "{c:?}");
    assert!((15..=16).contains(&c.top) && (482..=483).contains(&c.bottom));
}

#[test]
fn signed_gate_covers_a_diverging_corner_on_narrow_film() {
    let line = GateLine {
        base: 0.72,
        strength: 0.90,
        slope: 0.002,
        weight: 1.,
        points: (0..72)
            .map(|i| (8. * (i as f64 - 35.5), if i < 68 { 6. } else { 7. }))
            .collect(),
    };
    assert_eq!(line.depth(0.), 6);
    assert_eq!(line.corner_depth(0., 1., 720), 7);
    assert_eq!(line.corner_depth(0., -1., 720), 7);
}

#[test]
fn signed_gate_near_sensor_edges_needs_four_visible_sides() {
    let (width, height) = (808, 538);
    for bottom in [false, true] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.69; width * height],
        };
        for d in 5..532 {
            let y = if bottom { height - 1 - d } else { d };
            for x in 10..799 {
                im.luma[y * width + x] = if (57..61).contains(&d) {
                    0.10
                } else {
                    0.41 + 0.12 * ((2 * d + x) as f64 / 31.).cos()
                };
            }
        }
        let c = close_negative(&im, 10., None)
            .expect("narrow orange base")
            .best;
        assert_eq!((c.left, c.right), (10, 799));
        assert_eq!((c.top, c.bottom), if bottom { (6, 533) } else { (5, 532) });
        let mut pale = im.clone();
        for v in &mut pale.luma {
            if *v == 0.69 {
                *v = 0.95;
            }
        }
        assert!(
            close_negative(&pale, 10., None).is_none(),
            "near-white film needs the wide search"
        );
        for d in 0..5 {
            let y = if bottom { height - 1 - d } else { d };
            for x in 10..799 {
                im.luma[y * width + x] = 0.32;
            }
        }
        assert!(close_negative(&im, 10., None).is_none());
        let mut guess =
            gate_evaluation(&im, [10, c.top, 9, height - c.bottom], 0., 0.9, 0.9, 0.9).unwrap();
        check_strip_sides(&im, &mut guess);
        assert!(!guess.best.boundary_valid);
    }
}

#[test]
fn signed_gate_follows_a_bowed_edge_under_a_partial_shadow() {
    let (width, height) = (1200, 800);
    for bottom in [false, true] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.72; width * height],
        };
        for d in 0..height {
            let y = if bottom { height - 1 - d } else { d };
            for x in 0..width {
                let bend = 6. * ((x as f64 - 170.) / 420.).clamp(0., 1.);
                let shade = ((x as f64 - 540.) / 160.).clamp(0., 1.);
                im.luma[y * width + x] = if !(12..788).contains(&d) {
                    0.02
                } else if !(46..1171).contains(&x) || !(20..775).contains(&d) {
                    0.72
                } else if d < 20 + bend.round() as usize {
                    0.72 - 0.08 * shade * ((d - 13) as f64 / 12.).min(1.)
                } else {
                    0.40 + 0.10 * (x as f64 / 18.).sin()
                };
            }
        }
        let c = close_negative(&im, 10., None)
            .expect("edge under a shadow")
            .best;
        let depth = if bottom { height - c.bottom } else { c.top };
        assert!((25..=28).contains(&depth), "{c:?}");
    }
}

#[test]
fn signed_gate_keeps_faint_subject_detail_before_nearby_lettering() {
    let (width, height) = (800, 534);
    for mirror in [false, true] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.72; width * height],
        };
        for y in 0..height {
            for x in 0..width {
                let col = if mirror { width - 1 - x } else { x };
                im.luma[y * width + col] = if !(5..529).contains(&y) {
                    0.02
                } else if !(18..518).contains(&y) || !(24..774).contains(&x) {
                    0.72
                } else if x >= 34 && (100..440).contains(&y) {
                    0.36 + 0.07 * (x as f64 / 12.).sin()
                } else if x >= 27 && (100..430).contains(&y) && y % 14 < 3 {
                    0.681
                } else {
                    0.714
                };
            }
        }
        let c = close_negative(&im, 10., None).expect("faint exposure").best;
        let edge = if mirror { width - c.right } else { c.left };
        assert!(edge.abs_diff(24) <= 3 && c.top.abs_diff(18) <= 3, "{c:?}");
    }
}

#[test]
fn signed_gate_accepts_four_soft_steps_only_at_the_measured_film_scale() {
    let (width, height) = (800, 534);
    for pitch in [78, 81] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.03; width * height],
        };
        for y in 55..475 {
            for x in 0..width {
                im.luma[y * width + x] = if y < 60 && x % pitch < 27 {
                    0.98
                } else if (68..464).contains(&y) && (145..739).contains(&x) {
                    let d = (x - 145).min(738 - x).min(y - 68).min(463 - y).min(48);
                    0.695 - (d as f64 / 48.) * (0.24 + 0.07 * (x as f64 / 19.).sin())
                } else {
                    0.72
                };
            }
        }
        let hit = masked_negative(&im, 10.);
        assert_eq!(hit.is_some(), pitch == 78, "pitch {pitch}");
        if let Some(hit) = hit {
            let c = hit.best;
            assert_eq!((c.left, c.top, c.right, c.bottom), (145, 68, 739, 464));
        }
    }
}

#[test]
fn signed_gate_checks_scale_and_extent_of_a_crosswise_scene_pattern() {
    let (width, height) = (800, 534);
    for (tips, pitch, count, peak, scene) in [
        (true, 45, 4, 0.93, true),
        (false, 45, 4, 0.93, false),
        (true, 78, 4, 0.93, false),
        (true, 45, 4, 0.99, false),
        (true, 45, 8, 0.93, false),
    ] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.03; width * height],
        };
        for y in 55..475 {
            for x in 0..width {
                im.luma[y * width + x] = if tips && y < 60 && x % 78 < 27 {
                    0.99
                } else if !(68..464).contains(&y) || !(145..739).contains(&x) {
                    0.72
                } else if (590..598).contains(&x)
                    && 464 - y <= count * pitch
                    && (464 - y) % pitch < 16
                {
                    peak
                } else {
                    0.38 + 0.07 * (x as f64 / 19.).sin()
                };
            }
        }
        let frame = gate_evaluation(&im, [145, 68, 61, 70], 0., 0.9, 0.9, 0.9)
            .unwrap()
            .best;
        let band = PerforationBand {
            vertical: true,
            start: 590,
            end: 597,
            pitch: pitch as f64,
        };
        assert!(candidate_contains_perforations(frame, &[band]));
        assert_eq!(
            close_gate_scene_lines(&im, frame, &[band]),
            scene,
            "{tips} {pitch} {count} {peak}"
        );
        assert!(!close_gate_scene_lines(&im, frame, &[band, band]));
        // Part of a reflection crosses the midpoint. It cannot
        // account for another complete hole on the other half.
        for y in 259..275 {
            im.luma[y * width + 590..y * width + 598].fill(peak);
        }
        assert_eq!(
            close_gate_scene_lines(&im, frame, &[band]),
            scene,
            "{tips} {pitch} {count} {peak}"
        );
    }
}

#[test]
fn signed_gate_keeps_the_rounded_corner_of_a_masked_frame_outside() {
    let (width, height) = (800, 534);
    let mut im = WorkingImage {
        width,
        height,
        luma: vec![0.03; width * height],
    };
    for y in 55..475 {
        for x in 0..width {
            let end = if x < 219 { 462 } else { 464 };
            im.luma[y * width + x] = if y < 60 && x % 78 < 27 {
                0.98
            } else if (68..end).contains(&y) && (145..739).contains(&x) {
                0.38 + 0.07 * (x as f64 / 19.).sin()
            } else {
                0.72
            };
        }
    }
    let c = masked_negative(&im, 10.).unwrap().best;
    assert!(c.bottom <= 462 && c.bottom >= 461, "{c:?}");
}

#[test]
fn signed_gate_finds_off_center_exposure_under_one_row_of_tips() {
    let (width, height) = (800, 534);
    for bottom in [false, true] {
        for missing in [false, true] {
            let mut im = WorkingImage {
                width,
                height,
                luma: vec![0.03; width * height],
            };
            for d in 55..475 {
                let y = if bottom { height - 1 - d } else { d };
                for x in 0..width {
                    let u = x as isize - (0.008 * (y as f64 - 267.)).round() as isize;
                    let v = y as isize + (0.008 * (x as f64 - 400.)).round() as isize;
                    im.luma[y * width + x] = if d < 60 && x % 78 < 27 {
                        0.98
                    } else if (68..464).contains(&v)
                        && (u < 119 || u >= 145 && (missing || u < 739))
                    {
                        0.39 + 0.07 * (x as f64 / 19.).sin() + if u > 541 { 0.15 } else { 0. }
                    } else {
                        0.71 + 0.07 * (y as f64 / 37.).cos()
                    };
                }
            }
            let hit = close_negative(&im, 10., None);
            assert_eq!(hit.is_none(), missing);
            if let Some(hit) = hit {
                let c = hit.best;
                assert!(
                    c.left.abs_diff(145) <= 2 && c.right.abs_diff(739) <= 2,
                    "{c:?}"
                );
                assert!(
                    c.top.abs_diff(68) <= 2 && c.bottom.abs_diff(464) <= 2,
                    "{c:?}"
                );
                assert!(
                    (c.angle_degrees - 0.46).abs() < 0.12 && c.confidence > 0.85,
                    "{c:?}"
                );
                assert!(close_negative(&im, 0., None).is_none());
            }
        }
    }
}

#[test]
fn masked_strip_uses_partial_holes_to_veto_a_false_square_or_wrong_side() {
    let (width, height) = (800, 534);
    for bottom in [false, true] {
        for holes in [4, 5, 8] {
            let mut im = WorkingImage {
                width,
                height,
                luma: vec![0.05; width * height],
            };
            for d in 60..460 {
                let y = if bottom { height - 1 - d } else { d };
                for x in 0..width {
                    im.luma[y * width + x] = if !(125..725).contains(&x) {
                        0.72
                    } else if x >= 705 {
                        0.22
                    } else {
                        0.42 + 0.07 * (x as f64 / 19.).sin()
                    };
                }
                if d < 65 {
                    for i in 0..holes {
                        let start = y * width + 46 + (i + usize::from(i >= 3)) * 79;
                        im.luma[start..start + 28].fill(0.98);
                    }
                }
            }
            let (top, bot) = if bottom { (74, 60) } else { (60, 74) };
            for (left, right, valid) in [
                (125, 725, true),
                (125, 525, false),
                (125, 675, false),
                (125, 705, false),
            ] {
                let mut hit =
                    gate_evaluation(&im, [left, top, width - right, bot], 0., 0.9, 0.9, 0.9)
                        .unwrap();
                check_strip_sides(&im, &mut hit);
                assert_eq!(
                    hit.best.boundary_valid,
                    valid || holes < 5,
                    "{holes} {bottom} {right}"
                );
            }
        }
    }
}

#[test]
fn a_partial_row_of_holes_can_disprove_an_oversized_or_truncated_gate() {
    let (width, height) = (800, 534);
    for bottom in [false, true] {
        for holes in [4, 5, 8] {
            let mut im = WorkingImage {
                width,
                height,
                luma: vec![0.72; width * height],
            };
            for y in 27..507 {
                for x in 40..760 {
                    im.luma[y * width + x] = 0.42 + 0.12 * (x as f64 / 19.).sin();
                }
            }
            for d in 7..11 {
                let y = if bottom { height - 1 - d } else { d };
                for i in 0..holes {
                    let start = y * width + 46 + i * 95;
                    im.luma[start..start + 32].fill(0.94);
                }
            }
            for (bounds, valid) in [
                ([40, 27, 40, 27], true),
                ([74, 27, 58, 27], false),
                ([15, 17, 14, 17], false),
                ([105, 15, 105, 15], false),
            ] {
                let mut hit = gate_evaluation(&im, bounds, 0., 0.9, 0.9, 0.9).unwrap();
                check_strip_sides(&im, &mut hit);
                assert_eq!(
                    hit.best.boundary_valid,
                    valid || holes < 5,
                    "{holes} {bounds:?}"
                );
            }
        }
    }
}

#[test]
fn signed_gate_separates_a_pale_sky_from_a_parallel_wall() {
    let (width, height) = (800, 534);
    for mirror in [false, true] {
        for detail in [true, false] {
            let mut im = WorkingImage {
                width,
                height,
                luma: vec![0.70; width * height],
            };
            for y in 27..507 {
                for x in 50..770 {
                    let col = if mirror { width - 1 - x } else { x };
                    im.luma[y * width + col] = if x >= 59 || (detail && x >= 54 && y < 130) {
                        0.45 + 0.07 * (x as f64 / 19.).sin()
                    } else {
                        0.68
                    };
                }
            }
            let c = close_negative(&im, 10., None).unwrap().best;
            let edge = if mirror { width - c.right } else { c.left };
            let expected = if detail { 50 } else { 59 };
            assert!(
                edge.abs_diff(expected) <= 1,
                "edge {edge}, expected {expected}"
            );
        }
    }
}

#[test]
fn soft_sky_edge_before_a_wall_must_continue_across_the_frame() {
    let (width, height) = (800, 534);
    for mirror in [false, true] {
        for broken in [true, false] {
            let mut im = WorkingImage {
                width,
                height,
                luma: vec![0.70; width * height],
            };
            for y in 27..507 {
                for x in 50..770 {
                    let col = if mirror { width - 1 - x } else { x };
                    // The preview smears the sky edge over three columns
                    // except at the top. A break in the middle is ambiguous.
                    im.luma[y * width + col] = if x >= 59 || (x >= 54 && y < 130) {
                        0.45 + 0.07 * (x as f64 / 19.).sin()
                    } else if broken && (205..328).contains(&y) {
                        0.70
                    } else if y < 118 || x >= 52 {
                        0.676
                    } else {
                        0.70 - 0.008 * (x - 49) as f64
                    };
                }
            }
            let c = close_negative(&im, 10., None).unwrap().best;
            let edge = if mirror { width - c.right } else { c.left };
            let expected = if broken { 59 } else { 50 };
            assert!(edge.abs_diff(expected) <= 1, "{edge}, expected {expected}");
        }
    }
}

#[test]
fn negative_gap_must_end_at_a_real_density_step_on_either_side() {
    let (width, height) = (800, 534);
    for mirror in [false, true] {
        for exposed in [true, false] {
            let mut im = WorkingImage {
                width,
                height,
                luma: vec![0.64; width * height],
            };
            im.luma[..41 * width].fill(0.01);
            for y in 41..46 {
                for i in 0..8 {
                    let start = y * width + 46 + i * 79;
                    im.luma[start..start + 28].fill(0.98);
                }
            }
            for y in 56..456 {
                for x in 86..width {
                    let col = if mirror { width - 1 - x } else { x };
                    im.luma[y * width + col] = if x < 640 || x >= 716 {
                        0.41 + 0.12 * (x as f64 / 19.).sin()
                    } else if exposed && x < 686 {
                        0.638
                    } else {
                        0.64
                    };
                }
            }
            let bounds = if mirror {
                [84, 56, 86, 78]
            } else {
                [86, 56, 84, 78]
            };
            let mut hit = gate_evaluation(&im, bounds, 0., 0.9, 0.9, 0.9).unwrap();
            check_strip_sides(&im, &mut hit);
            assert_eq!(hit.best.boundary_valid, exposed);
            if exposed {
                let kept = if mirror {
                    width - hit.best.left
                } else {
                    hit.best.right
                };
                assert!((684..=686).contains(&kept), "{kept}");
            }
        }
    }
}

#[test]
fn negative_gap_in_a_wide_holder_must_not_include_an_adjacent_exposure() {
    let (width, height) = (800, 534);
    for (neighbor, base) in [(true, 0.93), (false, 0.93), (true, 0.68), (false, 0.68)] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.02; width * height],
        };
        for y in 28..508 {
            for x in 40..width {
                im.luma[y * width + x] = if x >= 760 {
                    if neighbor {
                        0.5
                    } else {
                        0.02
                    }
                } else if (135..615).contains(&x) && (58..478).contains(&y) {
                    0.46 + 0.1 * (x as f64 / 14.).sin()
                } else {
                    base
                };
            }
        }
        let mut hit = gate_evaluation(&im, [40, 28, 40, 26], 0., 0.9, 0.9, 0.9).unwrap();
        check_strip_sides(&im, &mut hit);
        assert_ne!(hit.best.boundary_valid, neighbor);
    }
}

#[test]
fn signed_gate_checks_all_four_sides_of_a_bright_negative() {
    let (width, height) = (808, 538);
    for base in [0.967, 1.0] {
        let mut image = WorkingImage {
            width,
            height,
            luma: vec![base; width * height],
        };
        for y in 7..529 {
            for x in 10..794 {
                // Nearly uniform sky on the left. Texture begins
                // immediately at the other three edges.
                image.luma[y * width + x] = if x < 124 {
                    0.81
                } else {
                    0.54 + 0.18 * ((x + 2 * y) as f64 / 26.).sin()
                };
            }
        }
        let c = close_negative(&image, 10., None)
            .expect("four bright margins")
            .best;
        assert!(c.boundary_valid && c.confidence > 0.65);
        assert_eq!((c.left, c.top, c.right, c.bottom), (10, 7, 794, 529));
        let mut clipped = image.clone();
        for row in clipped.luma.chunks_exact_mut(width).take(529).skip(7) {
            let last = row[793];
            row[794..].fill(last);
        }
        assert!(close_negative(&clipped, 10., None).is_none());
        // A bare white light source surrounds a second band of flat
        // clear film. The outer rectangle is not the picture.
        for y in 7..529 {
            for x in 10..794 {
                if !(20..516).contains(&y) || !(30..774).contains(&x) {
                    image.luma[y * width + x] = 0.72;
                }
            }
        }
        if let Some(result) = close_negative(&image, 10., None) {
            let c = result.best;
            assert!(
                c.left >= 30 && c.top >= 20 && c.right <= 774 && c.bottom <= 516,
                "{c:?}"
            );
        }
    }
}

#[test]
fn signed_gate_only_ignores_fine_horizontal_detail_darker_than_clear_film() {
    let (width, height) = (800, 534);
    for (pitch, peak, scene) in [(34, 0.78, true), (34, 0.97, false), (98, 0.78, false)] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.80; width * height],
        };
        for y in 18..518 {
            for x in 24..774 {
                im.luma[y * width + x] = if (501..509).contains(&y) && x % pitch < pitch / 3 {
                    peak
                } else {
                    0.39 + 0.07 * (x as f64 / 17.).sin()
                };
            }
        }
        let c = close_negative(&im, 10., None).unwrap().best;
        let line = PerforationBand {
            vertical: false,
            start: 501,
            end: 508,
            pitch: pitch as f64,
        };
        assert!(candidate_contains_perforations(c, &[line]));
        assert_eq!(close_gate_scene_lines(&im, c, &[line]), scene);
        assert!(!close_gate_scene_lines(
            &im,
            c,
            &[
                line,
                PerforationBand {
                    vertical: true,
                    ..line
                }
            ]
        ));
        assert!(!close_gate_scene_lines(
            &im,
            c,
            &[
                line,
                PerforationBand {
                    start: 22,
                    end: 29,
                    ..line
                }
            ]
        ));
    }
}

#[test]
fn signed_gate_distinguishes_scene_lines_from_vertical_perforations() {
    let (width, height) = (800, 534);
    for (pitch, peak, scene) in [
        (18, 0.72, true),
        (18, 1., false),
        (37, 0.73, true),
        (37, 0.78, false),
        (66, 0.72, false),
    ] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.72; width * height],
        };
        for y in 0..height {
            if !(5..529).contains(&y) {
                im.luma[y * width..(y + 1) * width].fill(0.02);
            }
            if (18..518).contains(&y) {
                for x in 24..774 {
                    im.luma[y * width + x] = 0.43 + 0.07 * (x as f64 / 12.).sin();
                }
                if (y + 1) % pitch < pitch * 2 / 5 {
                    im.luma[y * width + 160..y * width + 162 + pitch / 3].fill(peak);
                }
            }
        }
        let photo = PhotoContext::new(&im, false);
        assert_eq!(
            photo.bands.len(),
            1,
            "pitch {pitch} brightness {peak} {:?}",
            photo.bands
        );
        let gate = close_negative(&im, 10., None).unwrap().best;
        assert!(candidate_contains_perforations(gate, &photo.bands));
        let first = photo.bands[0];
        let second = PerforationBand {
            start: 245,
            end: 249,
            ..first
        };
        assert_eq!(close_gate_scene_lines(&im, gate, &[first, second]), scene);
        let far = PerforationBand {
            start: 620,
            end: 624,
            ..first
        };
        assert!(!close_gate_scene_lines(&im, gate, &[first, far]));
        let result = detect_auto_in(&photo, 10.);
        assert_eq!(
            result.is_some_and(|r| r.best.boundary_valid
                && r.best.left.abs_diff(24) <= 3
                && r.best.right.abs_diff(774) <= 3),
            scene,
            "pitch {pitch} brightness {peak}"
        );
    }
}

#[test]
fn signed_gate_skips_a_holder_sized_vertical_span() {
    let (width, height) = (800, 534);
    let mut im = WorkingImage {
        width,
        height,
        luma: vec![0.72; width * height],
    };
    for y in 0..height {
        if !(5..529).contains(&y) {
            im.luma[y * width..(y + 1) * width].fill(0.02);
        }
        if (18..518).contains(&y) {
            for x in 24..774 {
                im.luma[y * width + x] = 0.48 + 0.07 * (x as f64 / 12.).sin();
            }
        }
    }
    let mut c = close_negative(&im, 10., None).unwrap().best;
    assert!(!holder_mismatch(&im, c));
    c.top = 5;
    c.bottom = 529;
    assert!(holder_mismatch(&im, c));
    // A scene line can also make the same false crop look like 6x4.5.
    c.left = 76;
    assert!(holder_mismatch(&im, c));
    im.luma[5 * width..529 * width].fill(0.39);
    for y in 5..529 {
        im.luma[y * width + 1] = 0.72;
        im.luma[y * width + width - 2] = 0.72;
    }
    assert!(
        !holder_mismatch(&im, c),
        "the image actually reaches the rail"
    );
    im.luma.fill(0.72);
    assert!(!holder_mismatch(&im, c));
}

#[test]
fn signed_gate_prefers_supported_outer_edge_to_a_dark_scene_line() {
    let (width, height) = (800, 534);
    let mut im = WorkingImage {
        width,
        height,
        luma: vec![0.72; width * height],
    };
    for y in 0..height {
        for x in 0..width {
            if !(5..529).contains(&y) {
                im.luma[y * width + x] = 0.02;
            } else if (24..774).contains(&x) && (18..518).contains(&y) {
                im.luma[y * width + x] = if x >= 42 && (100..440).contains(&y) {
                    0.36 + 0.07 * (x as f64 / 12.).sin()
                } else {
                    0.714
                };
            }
        }
    }
    let c = close_negative(&im, 10., None).expect("faint exposure").best;
    assert!(
        c.left.abs_diff(24) <= 3 && c.right.abs_diff(774) <= 3,
        "{c:?}"
    );
    for y in 5..529 {
        im.luma[y * width + 24..y * width + 774].fill(0.72);
        if (100..440).contains(&y) {
            im.luma[y * width + 24..y * width + 774].fill(0.36);
        }
    }
    let hit = detect_auto_evaluation(&im, 10.);
    assert!(
        hit.is_none_or(|e| !e.best.boundary_valid || (e.best.top >= 90 && e.best.bottom <= 450)),
        "the holder is not an exposure edge"
    );
}

#[test]
fn signed_gate_keeps_bowed_film_out_of_the_corners() {
    let (width, height) = (800, 534);
    let mut im = WorkingImage {
        width,
        height,
        luma: vec![0.72; width * height],
    };
    for y in 0..height {
        for x in 0..width {
            let u = x as f64 - 0.009 * (y as f64 - 267.);
            let v = y as f64 + 0.009 * (x as f64 - 400.);
            let top = 18. + 6. * ((x as f64 - 400.) / 375.).powi(2);
            im.luma[y * width + x] = if !(5..529).contains(&y) {
                0.02
            } else if (24.0..774.).contains(&u) && (top..518.).contains(&v) {
                if (120.0..410.).contains(&v) {
                    0.44 + 0.07 * (x as f64 / 12.).sin()
                } else {
                    0.714
                }
            } else {
                0.72
            };
        }
    }
    let c = close_negative(&im, 10., None).expect("bowed film").best;
    // A tight crop adds two further pixels to the measured bound.
    assert!((23..=26).contains(&c.top), "{c:?}");
    // A straight edge with isolated dark texture just inside it.
    for y in 5..42 {
        for x in 0..width {
            let u = x as f64 - 0.009 * (y as f64 - 267.);
            let v = y as f64 + 0.009 * (x as f64 - 400.);
            let row = (18. - (0.009 * (x as f64 - 400.)).round()) as usize;
            im.luma[y * width + x] = if x % 10 < 2 && (row + 3..row + 6).contains(&y) {
                0.687
            } else if (24.0..774.).contains(&u) && v >= 18. {
                0.714
            } else {
                0.72
            };
        }
    }
    let c = close_negative(&im, 10., None).unwrap().best;
    assert!(c.top <= 21, "{c:?}");
}

#[test]
fn signed_gate_resamples_when_sparse_rays_miss_a_faint_boundary() {
    let (width, height) = (810, 540);
    for missing in [false, true] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.72; width * height],
        };
        for y in 0..height {
            for x in 0..width {
                let u = x as i32 - (0.009 * (y as f64 - 270.)).round_ties_even() as i32;
                let v = y as i32 + (0.009 * (x as f64 - 405.)).round_ties_even() as i32;
                im.luma[y * width + x] = if !(5..535).contains(&y) {
                    0.02
                } else if !(24..780).contains(&u)
                    || !(18..522).contains(&v)
                    || y >= 416 && (missing || x % 9 == 0)
                {
                    0.72
                } else if (121..410).contains(&v) {
                    0.44 + 0.07 * (x as f64 / 12.).sin()
                } else {
                    0.714
                };
            }
        }
        let result = close_negative(&im, 10., None);
        if missing {
            assert!(result.is_none(), "a blank side cannot be recovered");
        } else {
            let c = result.expect("exposure visible between sampling rays").best;
            assert!((518..=521).contains(&c.bottom) && c.boundary_valid);
        }
    }
}

#[test]
fn signed_gate_checks_measured_aspect_before_corner_reserve() {
    let (width, height) = (800, 534);
    for top in [22, 32] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.72; width * height],
        };
        for y in 0..height {
            for x in 0..width {
                let u = x as i32 - (0.009 * (y as f64 - 267.)).round() as i32;
                let v = y as i32 + (0.009 * (x as f64 - 400.)).round() as i32;
                let bottom = 516 - (0.003 * (x as f64 - 400.)).round() as i32;
                im.luma[y * width + x] = if !(5..529).contains(&y) {
                    0.02
                } else if !(24..774).contains(&u) || v < top || y as i32 >= bottom {
                    0.72
                } else if (121..410).contains(&v) {
                    0.44 + 0.07 * (x as f64 / 12.).sin()
                } else {
                    0.714
                };
            }
        }
        let hit = close_negative(&im, 10., None);
        if top == 22 {
            let c = hit.expect("measured 750 by 494 gate").best;
            assert!(c.top >= 23 && c.bottom <= 513 && c.bottom >= 510);
        } else {
            assert!(hit.is_none(), "unusually short gate");
        }
    }
}

#[test]
fn signed_gate_reserves_for_diverging_edges_on_thin_negatives() {
    let (width, height) = (800, 534);
    for (missing, expected) in [(0, 514), (6, 513)] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.72; width * height],
        };
        for y in 0..height {
            for x in 0..width {
                let u = x as i32 - (0.009 * (y as f64 - 267.)).round() as i32;
                let v = y as i32 + (0.009 * (x as f64 - 400.)).round() as i32;
                let bottom = 518 - (0.003 * (x as f64 - 400.)).round() as i32;
                im.luma[y * width + x] = if !(5..529).contains(&y) {
                    0.02
                } else if !(24..774).contains(&u)
                    || v < 18
                    || y as i32 >= bottom
                    || (y > 410 && x % 10 < missing)
                {
                    0.72
                } else if (120..410).contains(&v) {
                    0.44 + 0.07 * (x as f64 / 12.).sin()
                } else {
                    0.714
                };
            }
        }
        let c = close_negative(&im, 10., None).unwrap().best;
        assert_eq!(c.bottom, expected, "{c:?}");
    }
}

#[test]
fn faint_first_frame_needs_unbroken_film_on_both_short_sides() {
    let (width, height) = (800, 534);
    for mirrored in [false, true] {
        for case in ["complete", "narrow", "missing", "pattern", "dark"] {
            let mut im = WorkingImage {
                width,
                height,
                luma: vec![0.72; width * height],
            };
            for y in 0..height {
                for x in 0..width {
                    let u = if mirrored { width - 1 - x } else { x };
                    im.luma[y * width + x] = if !(8..526).contains(&y) {
                        0.03
                    } else if case == "narrow" && (2..8).contains(&u) {
                        if u == 2 {
                            0.91
                        } else {
                            0.72
                        }
                    } else if u < 8 {
                        if case == "dark" {
                            0.4
                        } else {
                            0.99
                        }
                    } else if u >= 785 {
                        0.38
                    } else if case == "pattern" && u >= 766 && (40..490).contains(&y) {
                        if u % 2 == 0 {
                            0.689
                        } else {
                            0.751
                        }
                    } else if !(34..766).contains(&u)
                        || !(22..510).contains(&y)
                        || (case == "missing" && y < 88)
                    {
                        0.72
                    } else if (95..412).contains(&y) {
                        0.38 + 0.07 * (u as f64 / 11.).sin()
                    } else {
                        0.711
                    };
                }
            }
            let hit = close_negative(&im, 10., None);
            if matches!(case, "complete" | "narrow") {
                let c = hit.expect("visible film beyond the first frame").best;
                assert!(c.left >= 34 && c.right <= 766 && c.top >= 22 && c.bottom <= 510);
                assert!(c.right - c.left >= 724 && c.bottom - c.top >= 480);
            } else {
                assert!(hit.is_none(), "accepted {case}");
            }
        }
    }
}

#[test]
fn signed_gate_finds_faint_exposure_inside_black_rails() {
    let (width, height) = (800, 534);
    for missing in [false, true] {
        let mut im = WorkingImage {
            width,
            height,
            luma: vec![0.72; width * height],
        };
        for y in 0..height {
            for x in 0..width {
                let u = x as i32 - (0.009 * (y as f64 - 267.)).round() as i32;
                let v = y as i32 + (0.009 * (x as f64 - 400.)).round() as i32;
                let value = if !(5..529).contains(&y) {
                    0.02
                } else if (24..774).contains(&u) && (18..518).contains(&v) {
                    if (120..410).contains(&v) {
                        0.44 + 0.07 * (x as f64 / 12.).sin()
                    } else if missing && v >= 410 {
                        0.72
                    } else {
                        0.714
                    }
                } else {
                    0.72
                };
                im.luma[y * width + x] = value;
            }
        }
        let hit = close_negative(&im, 10., None);
        if missing {
            assert!(hit.is_none(), "cannot guess the bottom edge");
        } else {
            let c = hit.expect("continuous faint step").best;
            assert!(c.confidence >= 0.65 && c.boundary_valid, "{c:?}");
            assert!((c.angle_degrees - 0.52).abs() <= 0.18, "{c:?}");
            assert!(
                c.left.abs_diff(24) <= 3 && c.right.abs_diff(774) <= 3,
                "{c:?}"
            );
            assert!(
                c.top.abs_diff(18) <= 3 && c.bottom.abs_diff(518) <= 3,
                "{c:?}"
            );
            let auto = detect_auto_evaluation(&im, 10.).unwrap().best;
            assert_eq!((auto.top, auto.bottom), (c.top, c.bottom));
        }
        // A partial row of holes can interrupt one dark holder rail.
        for y in 529..height {
            for x in 0..width {
                im.luma[y * width + x] = if x % 99 < 35 {
                    0.98
                } else if x % 99 < 56 {
                    0.72
                } else {
                    0.20
                };
            }
        }
        let perforated = close_negative(&im, 10., None);
        assert_eq!(perforated.is_none(), missing);
        if let Some(hit) = perforated {
            assert!(hit.best.bottom.abs_diff(518) <= 3 && hit.best.top.abs_diff(18) <= 3);
        }
    }
}

#[test]
fn signed_gate_follows_both_ends_of_a_partly_fogged_negative() {
    let (width, height) = (756, 504);
    let mut im = WorkingImage {
        width,
        height,
        luma: vec![0.8; width * height],
    };
    for cutoff in [false, true] {
        for y in 0..height {
            for x in 0..width {
                let u = x as i32 - (0.006 * (y as f64 - 252.)).round() as i32;
                let v = y as i32 + (0.006 * (x as f64 - 378.)).round() as i32;
                let inside = (15..489).contains(&v);
                let fogged = u < 116 && v < 472;
                let step = (u >= 22 && (v < 150 || (!cutoff && v > 338))) && inside;
                im.luma[y * width + x] = if fogged {
                    0.32 - 0.001 * u as f64 - if step { 0.09 } else { 0. }
                } else if inside && (22..733).contains(&u) {
                    0.41 + 0.1 * (x as f64 / 19.).sin()
                } else {
                    0.80
                };
            }
        }
        let hit = close_negative(&im, 10., None);
        if cutoff {
            assert!(hit.is_none(), "evidence only at one end");
        } else {
            let c = hit.expect("two distant visible segments").best;
            assert!(c.left.abs_diff(22) <= 2 && c.top.abs_diff(15) <= 2, "{c:?}");
            assert!(c.right.abs_diff(733) <= 2 && c.bottom.abs_diff(489) <= 2);
            assert!((c.angle_degrees - 0.34).abs() <= 0.1);
        }
    }
}

#[test]
fn signed_gate_can_reach_a_short_clear_edge_and_ignore_a_scene_line() {
    let (width, height) = (808, 538);
    let mut image = WorkingImage {
        width,
        height,
        luma: vec![0.81; width * height],
    };
    for y in 27..532 {
        for x in 41..800 {
            image.luma[y * width + x] = if x < 57 {
                0.41
            } else {
                0.21 + 0.09 * (x as f64 / 35.).sin()
            };
        }
    }
    let result = detect_auto_evaluation(&image, 10.).unwrap();
    let c = result.best;
    assert_eq!(result.evaluated_angle_count, 1, "{c:?}");
    assert!(
        c.left.abs_diff(41) <= 1 && c.right.abs_diff(800) <= 1,
        "{c:?}"
    );
    // A missing film edge cannot be recovered just by extending the crop.
    for row in image.luma.chunks_exact_mut(width).take(532).skip(27) {
        let last = row[799];
        row[800..].fill(last);
    }
    assert!(close_negative(&image, 10., None).is_none());
}

#[test]
fn signed_gate_finds_a_faint_perforated_frame_with_a_soft_scene_edge() {
    let (width, height) = (808, 538);
    let mut image = WorkingImage {
        width,
        height,
        luma: vec![0.72; width * height],
    };
    for y in 0..height {
        for x in 0..width {
            image.luma[y * width + x] = if !(20..518).contains(&y) {
                0.02
            } else if ((39..79).contains(&y) || (459..499).contains(&y)) && x % 69 < 29 {
                0.99
            } else if (124..661).contains(&x) && (90..448).contains(&y) {
                if x >= 644 {
                    if (250..380).contains(&y) {
                        0.714
                    } else {
                        0.665
                    }
                } else {
                    0.42 + 0.08 * (y as f64 / 13.).sin()
                }
            } else if (90..448).contains(&y) && !(96..695).contains(&x) {
                0.36
            } else {
                0.72
            };
        }
    }
    let result = detect_auto_evaluation(&image, 10.).unwrap();
    let c = result.best;
    assert_eq!(result.evaluated_angle_count, 1, "{c:?}");
    for (edge, expected) in [(c.left, 124), (c.top, 90), (c.right, 661), (c.bottom, 448)] {
        assert!(edge.abs_diff(expected) <= 1, "{c:?}");
    }
    assert!(c.boundary_valid && c.confidence >= 0.65);
}

#[test]
fn close_negative_uses_the_inner_step_on_every_side() {
    // Clear film separates a bare light box from the exposure. The
    // upper edge is very faint except for the first third of the scan.
    let (width, height) = (756, 504);
    let mut image = WorkingImage {
        width,
        height,
        luma: vec![0.72; width * height],
    };
    for y in 0..height {
        for x in 0..width {
            let u = (x as f64 + 0.008 * (y as f64 - 252.)).round() as i32;
            let v = (y as f64 - 0.008 * (x as f64 - 378.)).round() as i32;
            image.luma[y * width + x] = if !(10..494).contains(&y) {
                0.03
            } else if x < 23 || (!(16..488).contains(&y) && x % 120 < 26) {
                0.99
            } else if (33..723).contains(&u) && (22..482).contains(&v) {
                if v < 50 && u > 260 {
                    0.716
                } else {
                    0.36 + 0.08 * (x as f64 / 15.).cos()
                }
            } else {
                0.72
            };
        }
    }
    let evaluation = detect_auto_evaluation(&image, 10.).expect("exposed frame");
    let frame = evaluation.best;
    assert_eq!(evaluation.evaluated_angle_count, 1, "{frame:?}");
    assert!(frame.boundary_valid && frame.confidence >= 0.65);
    assert!((frame.angle_degrees + 0.46).abs() < 0.09, "{frame:?}");
    for (edge, expected) in [
        (frame.left, 33),
        (frame.top, 22),
        (frame.right, 723),
        (frame.bottom, 482),
    ] {
        assert!(edge.abs_diff(expected) <= 2, "{frame:?}");
    }
    // Erase all evidence for the right edge. No shortcut may infer
    // that edge from the other three sides and a 3:2 prior.
    for row in image.luma.chunks_exact_mut(width) {
        let last = row[638];
        row[639..].fill(last);
    }
    let missing = detect_auto_evaluation(&image, 10.);
    assert!(missing.is_none_or(|f| f.evaluated_angle_count > 1 || !f.best.boundary_valid));
}
