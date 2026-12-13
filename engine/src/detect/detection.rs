#[derive(Debug, Clone)]
struct CandidateSet {
    best: Option<Candidate>,
    top: Vec<Candidate>,
    count: usize,
    // A confident rectangle can also appear after the first 100.
    // Only the actual stopping point tells us if a retry has work left.
    complete: bool,
}

struct AngleSweep {
    memo: Option<AngleMemo>,
    completed: Vec<(FormatPreset, CandidateSet)>,
    // A wide Auto search can revisit the same turn after both passes
    // of the near-level probe. Interrupted and expanded results differ.
    replay: Vec<(FormatPreset, bool, CandidateSet)>,
}

#[derive(Debug)]
struct DetectionEvaluation {
    best: Candidate,
    candidate_count: usize,
    top_candidates: Vec<Candidate>,
    evaluated_angle_count: usize,
}

pub fn detect_crop(path: &Path, photo_id: &str, settings: &DetectSettings) -> Result<DetectedCrop> {
    let image = load_working_image(path)?;
    let preset = format_preset(&settings.format);
    let photo = PhotoContext::new(&image, settings.parallel_within_photo);
    let evaluation = if settings.format == "auto" {
        detect_auto_in(&photo, settings.max_rotation_degrees)
    } else if settings.format == "35mm" {
        verified_close_negative(&photo, settings.max_rotation_degrees).or_else(|| {
            let mut evaluation = detect_formats(&photo, settings.max_rotation_degrees, &[preset])
                .pop()
                .flatten()?;
            if holder_mismatch(&image, evaluation.best) {
                evaluation.best.boundary_valid = false;
            }
            check_strip_sides(&image, &mut evaluation);
            Some(evaluation)
        })
    } else if settings.format == "6x6" {
        checked_square(&photo, settings.max_rotation_degrees).or_else(|| {
            let mut evaluation = detect_formats(&photo, settings.max_rotation_degrees, &[preset])
                .pop()
                .flatten()?;
            if damaged_end(&image, evaluation.best) {
                evaluation.best.boundary_valid = false;
            }
            Some(evaluation)
        })
    } else {
        detect_formats(&photo, settings.max_rotation_degrees, &[preset])
            .pop()
            .flatten()
    };
    let Some(evaluation) = evaluation else {
        let reason = "No plausible film frame boundary found".to_string();
        if let Some(debug_path) = &settings.debug_path {
            let _ = write_debug_overlay(
                debug_path,
                photo_id,
                path,
                image.width,
                image.height,
                None,
                None,
                &reason,
                &[],
            );
        }
        return Ok(DetectedCrop {
            confidence: 0.0,
            crop: NormalizedCrop {
                left: 0.0,
                top: 0.0,
                right: 1.0,
                bottom: 1.0,
                angle_degrees: 0.0,
            },
            reason,
            reason_code: "no_boundary".to_string(),
            candidate: None,
            candidates: Vec::new(),
            candidate_count: 0,
            evaluated_angle_count: 0,
            image_width: image.width,
            image_height: image.height,
            mask_cleanup: None,
            aspect_repair: None,
        });
    };

    let candidate = evaluation.best;
    let (crop, mask_cleanup, aspect_repair) =
        crop_from_candidate_with_diagnostics(candidate, &image, settings);
    let reason = format!(
        "confidence {:.2} angle {:.2} edge {:.2} aspect {:.2} center {:.2} area {:.2} texture {:.2} symmetry {:.2} inside/outside {:.2} support {:.2} continuity {:.2}",
        candidate.confidence,
        candidate.angle_degrees,
        candidate.edge_score,
        candidate.aspect_score,
        candidate.center_score,
        candidate.area_score,
        candidate.texture_score,
        candidate.symmetry_score,
        candidate.inside_outside_score,
        candidate.edge_support_score,
        candidate.edge_continuity_score
    );

    if let Some(debug_path) = &settings.debug_path {
        let _ = write_debug_overlay(
            debug_path,
            photo_id,
            path,
            image.width,
            image.height,
            Some(candidate),
            Some(crop),
            &reason,
            &evaluation.top_candidates,
        );
    }

    Ok(DetectedCrop {
        confidence: candidate.confidence,
        crop,
        reason: if !candidate.boundary_valid {
            format!("Unverified or incomplete frame boundary: {reason}")
        } else if candidate.confidence < settings.min_confidence {
            format!("Low confidence: {reason}")
        } else {
            reason
        },
        reason_code: if !candidate.boundary_valid {
            "boundary_unverified".to_string()
        } else if candidate.confidence < settings.min_confidence {
            "low_confidence".to_string()
        } else {
            String::new()
        },
        candidate: Some(candidate),
        candidates: evaluation.top_candidates,
        candidate_count: evaluation.candidate_count,
        evaluated_angle_count: evaluation.evaluated_angle_count,
        image_width: image.width,
        image_height: image.height,
        mask_cleanup: Some(mask_cleanup),
        aspect_repair: Some(aspect_repair),
    })
}

// Use the same rounded order statistics as percentile(). Once the binary
// threshold partitions the scratch plane, each end needs only its own side.
fn stability_thresholds(samples: &mut [f64]) -> [f64; 3] {
    if samples.is_empty() {
        return [0.; 3];
    }
    let end = (samples.len() - 1) as f64;
    let [low, mid, high] = [0.05, 0.55, 0.95].map(|p| (end * p).round() as usize);
    let (left, threshold, right) = samples.select_nth_unstable_by(mid, f64::total_cmp);
    let low = if low < mid {
        *left.select_nth_unstable_by(low, f64::total_cmp).1
    } else {
        *threshold
    };
    let high = if high > mid {
        *right
            .select_nth_unstable_by(high - mid - 1, f64::total_cmp)
            .1
    } else {
        *threshold
    };
    [low, *threshold, high]
}

fn stability_key(angle: f64) -> u64 {
    if angle.abs() < 0.125 {
        0
    } else {
        angle.to_bits()
    }
}

fn preprocessing_stability_score(
    best: Candidate,
    photo: &PhotoContext,
    preset: FormatPreset,
) -> f64 {
    let mut support = 0.0;
    let mut total = 0_usize;
    let profiles = photo.stability_profiles(best.angle_degrees);
    for profile in profiles.iter() {
        let candidates = cheap_variant_candidates(photo.image, profile, best.angle_degrees, preset);
        if candidates.is_empty() {
            continue;
        }
        total += 1;
        let matching_confidence = candidates
            .iter()
            .filter(|candidate| candidate_iou(best, **candidate) >= 0.86)
            .map(|candidate| candidate.confidence)
            .fold(0.0_f64, f64::max);
        if matching_confidence > 0.0 {
            support += clamp(matching_confidence / 0.65, 0.0, 1.0);
        }
    }
    if total == 0 {
        0.0
    } else {
        clamp(support / total as f64, 0.0, 1.0)
    }
}

/// A strong row of holes can dominate the whole-image profiles in every
/// preprocessing view. Two rows independently establish the scale and the
/// cross-film edges. Also require a full or half gate and a consistent
/// transition from clear base into picture on *all four* measured sides.
fn perforations_confirm_gate(frame: Candidate, photo: &PhotoContext, preset: FormatPreset) -> bool {
    let Some(prior) = photo.prior else {
        return false;
    };
    if !frame.boundary_valid {
        return false;
    }
    let sides = prior.supports(frame);
    let length = if prior.vertical {
        if !(sides[0] && sides[1]) {
            return false;
        }
        frame.bottom - frame.top
    } else {
        if !(sides[2] && sides[3]) {
            return false;
        }
        frame.right - frame.left
    };
    let mm = length as f64 / prior.scale;
    let matches_gate = (preset == format_preset("half_frame") && (17.0..=19.0).contains(&mm))
        || (preset == format_preset("35mm") && (35.0..=37.5).contains(&mm));
    matches_gate && all_sides_bright_outside(frame, photo.image)
}

fn all_sides_bright_outside(frame: Candidate, image: &WorkingImage) -> bool {
    frame_boundary_support(
        image,
        frame.left,
        frame.top,
        frame.right,
        frame.bottom,
        frame.angle_degrees,
    )
    .iter()
    .all(|&support| support > 0.75)
}

/// A strong outer border can occupy all five places in every shortlist.
/// Check the fit directly in the original, contrast and gradient profiles.
/// Every side must stand out above the noise in all three views.
fn profiles_confirm_gate(frame: Candidate, photo: &PhotoContext, preset: FormatPreset) -> bool {
    if !frame.boundary_valid {
        return false;
    }
    let ratio = (frame.right - frame.left) as f64 / (frame.bottom - frame.top) as f64;
    if !preset
        .ratios
        .iter()
        .any(|r| (ratio / r - 1.0).abs() <= ASPECT_REPAIR_TOLERANCE)
    {
        return false;
    }
    let profiles = photo.stability_profiles(frame.angle_degrees);
    profiles[..3].iter().all(|profile| {
        let minimum = (2.0 * profile.edge_norm).max(0.015);
        let strong = |edges: &[f64], pos: usize| {
            let start = pos.saturating_sub(3);
            let end = (pos + 4).min(edges.len());
            start < end && edges[start..end].iter().any(|&v| v >= minimum)
        };
        strong(&profile.col_edges, frame.left)
            && strong(&profile.col_edges, frame.right)
            && strong(&profile.row_edges, frame.top)
            && strong(&profile.row_edges, frame.bottom)
    }) && all_sides_bright_outside(frame, photo.image)
}

fn apply_preprocessing_stability_score(
    mut best: Candidate,
    photo: &PhotoContext,
    preset: FormatPreset,
    expanded: bool,
) -> Candidate {
    // Stability can reject a fit but cannot validate a rejected one.
    // detect_formats always replaces this result with a full retry.
    if !expanded && !best.boundary_valid {
        return best;
    }
    best.stability_score = preprocessing_stability_score(best, photo, preset);
    best.confidence = clamp(
        best.confidence * 0.88 + 0.12 * best.stability_score,
        0.0,
        1.0,
    );
    // Keep the full stability penalty even when the physical gate verifies
    // the frame. Never promote a rejected fit or override minConfidence.
    if best.stability_score == 0.0
        && !perforations_confirm_gate(best, photo, preset)
        && !profiles_confirm_gate(best, photo, preset)
    {
        best.boundary_valid = false;
        best.confidence = best.confidence.min(0.59);
    }
    best
}

fn search_angles(max_rotation_degrees: f64) -> Vec<f64> {
    let limit = clamp(max_rotation_degrees.abs(), 0.0, 12.0);
    if limit < 0.125 {
        return vec![0.0];
    }

    let mut angles = vec![0.0];
    let whole_degrees = limit.floor() as i32;
    for degree in 1..=whole_degrees {
        angles.push(-(degree as f64));
        angles.push(degree as f64);
    }
    if limit > whole_degrees as f64 {
        angles.push(-limit);
        angles.push(limit);
    }

    angles
}

type ProfileSlot = Arc<OnceLock<Arc<Vec<AngleProfile>>>>;

/// Work that depends on the photo alone. It is shared by every film format
/// tried for the photo and by both detection passes, so that nothing is
/// measured twice. Reusing a measurement never changes a result: each one is a
/// fixed function of the photo, the turn angle and the rectangle.
struct PhotoContext<'a> {
    image: &'a WorkingImage,
    bands: Vec<PerforationBand>,
    prior: Option<FramePrior>,
    fill_luma: f64,
    /// Spread this photo's work over several threads.
    parallel: bool,
    /// Per turn angle (keyed by the angle's exact bits): the edge profiles
    /// and the rectangle measurements made so far.
    angles: Mutex<HashMap<u64, AngleSweep>>,
    probe_limit: OnceLock<f64>,
    thresholds: OnceLock<[f64; 3]>,
    stability: Mutex<HashMap<u64, ProfileSlot>>,
    #[cfg(test)]
    profile_builds: std::sync::atomic::AtomicUsize,
}

impl<'a> PhotoContext<'a> {
    fn new(image: &'a WorkingImage, parallel: bool) -> Self {
        let bands = detect_perforation_bands(image);
        let prior = perforation_frame_prior(image, &bands);
        PhotoContext {
            image,
            bands,
            prior,
            fill_luma: border_luma_median(image),
            parallel,
            angles: Mutex::new(HashMap::new()),
            probe_limit: OnceLock::new(),
            thresholds: OnceLock::new(),
            stability: Mutex::new(HashMap::new()),
            #[cfg(test)]
            profile_builds: std::sync::atomic::AtomicUsize::new(0),
        }
    }

    /// All requested turns finish with a view before its pixels are reused.
    /// Only the three scalar thresholds and finished profiles survive a pass.
    fn visit_stability_views(&self, mut visit: impl FnMut(&WorkingImage)) {
        let image = self.image;
        visit(image);
        let mut scratch = WorkingImage {
            width: image.width,
            height: image.height,
            luma: Vec::with_capacity(image.luma.len()),
        };
        let &[low, threshold, high] = self.thresholds.get_or_init(|| {
            scratch.luma.extend_from_slice(&image.luma);
            stability_thresholds(&mut scratch.luma)
        });
        let span = (high - low).max(0.001);
        scratch.luma.clear();
        scratch.luma.extend(
            image
                .luma
                .iter()
                .map(|&v| clamp((v - low) / span, 0.0, 1.0)),
        );
        visit(&scratch);

        scratch.luma.clear();
        for y in 0..image.height {
            for x in 0..image.width {
                let current = image.px(x, y);
                let right = image.px((x + 1).min(image.width - 1), y);
                let bottom = image.px(x, (y + 1).min(image.height - 1));
                scratch.luma.push(clamp(
                    ((right - current).abs() + (bottom - current).abs()) / 0.35,
                    0.0,
                    1.0,
                ));
            }
        }
        visit(&scratch);

        for (out, &v) in scratch.luma.iter_mut().zip(&image.luma) {
            *out = if v >= threshold { 1.0 } else { 0.0 };
        }
        visit(&scratch);
    }

    fn fill_stability_profiles(&self, pending: &mut [(u64, Vec<AngleProfile>)], parallel: bool) {
        #[cfg(test)]
        self.profile_builds
            .fetch_add(pending.len(), std::sync::atomic::Ordering::Relaxed);
        let rotated = pending.iter().any(|(key, _)| *key != 0);
        self.visit_stability_views(|view| {
            let fill = if !rotated || std::ptr::eq(view, self.image) {
                self.fill_luma
            } else {
                border_luma_median(view)
            };
            let append = |(key, profiles): &mut (u64, Vec<AngleProfile>)| {
                let profile = if *key == 0 {
                    angle_profile(view, None)
                } else {
                    let turned = rotate_working_image(view, f64::from_bits(*key), fill);
                    angle_profile(&turned, None)
                };
                profiles.push(profile);
            };
            if parallel && pending.len() > 1 {
                pending.par_iter_mut().for_each(append);
            } else {
                pending.iter_mut().for_each(append);
            }
        });
    }

    /// The pass knows all its winners before formats score stability. Run
    /// Rayon here, outside both the cache lock and any profile initializer.
    fn prepare_stability_profiles(&self, angles: &[f64]) {
        let mut pending = Vec::new();
        {
            let cache = self.stability.lock().unwrap();
            for &angle in angles {
                let key = stability_key(angle);
                if !cache.contains_key(&key) && !pending.iter().any(|(k, _)| *k == key) {
                    pending.push((key, Vec::with_capacity(4)));
                }
            }
        }
        if pending.is_empty() {
            return;
        }
        self.fill_stability_profiles(&mut pending, self.parallel);
        let mut cache = self.stability.lock().unwrap();
        for (key, profiles) in pending {
            cache
                .entry(key)
                .or_default()
                .get_or_init(|| Arc::new(profiles));
        }
    }

    fn stability_profiles(&self, angle: f64) -> Arc<Vec<AngleProfile>> {
        let key = stability_key(angle);
        let slot = Arc::clone(self.stability.lock().unwrap().entry(key).or_default());
        Arc::clone(slot.get_or_init(|| {
            // Single-angle requests may arrive concurrently. Never enter
            // Rayon while other workers can be waiting on this initializer.
            let mut item = (key, Vec::with_capacity(4));
            self.fill_stability_profiles(std::slice::from_mut(&mut item), false);
            Arc::new(item.1)
        }))
    }

    /// Turns the photo by `angle_degrees` once and scores rectangles on it
    /// for each of `presets`. Returns one candidate set per preset.
    fn sweep_angle(
        &self,
        angle_degrees: f64,
        presets: &[FormatPreset],
        expanded: bool,
    ) -> Vec<CandidateSet> {
        let angle = if angle_degrees.abs() < 1e-9 {
            0.0
        } else {
            angle_degrees
        };
        let key = angle.to_bits();
        // Keep only small results between passes. If all requested formats
        // were exhausted, the wide pass never needs a turned image here.
        let stored = self.angles.lock().unwrap().remove(&key);
        let revisit = self
            .probe_limit
            .get()
            .is_some_and(|limit| angle.abs() <= *limit);
        let turned = OnceLock::new();
        let image = || {
            if angle == 0.0 {
                self.image
            } else {
                turned.get_or_init(|| rotate_working_image(self.image, angle, self.fill_luma))
            }
        };
        let mut sweep = stored.unwrap_or_else(|| AngleSweep {
            memo: None,
            completed: Vec::new(),
            replay: Vec::new(),
        });
        // A complete Auto sweep can prepare all five lists together. Smaller
        // groups and retries continue to compute only their missing presets.
        if presets.len() == AUTO_FAMILIES.len()
            && sweep.memo.is_none()
            && sweep.completed.is_empty()
            && sweep.replay.is_empty()
        {
            let auto = AUTO_FAMILIES.map(format_preset);
            if presets == auto {
                let profile = angle_profile(image(), self.prior);
                let lists =
                    rank_columns(image(), &profile, auto, 0.0, EXPENSIVE_CANDIDATE_LIMIT * 10);
                sweep.memo = Some(AngleMemo {
                    profile,
                    metrics: RectMetrics::default(),
                    interrupted: auto
                        .into_iter()
                        .zip(lists)
                        .map(|(p, (rects, count))| (p, rects, count))
                        .collect(),
                });
            }
        }
        // All formats in this sweep see the same pixels. Drop the sampled
        // lines with the turned image rather than holding them for a retry.
        let mut lines = Vec::new();
        let sets = presets
            .iter()
            .map(|preset| {
                if let Some((_, set)) = sweep.completed.iter().find(|(format, _)| format == preset)
                {
                    return set.clone();
                }
                if let Some((_, _, set)) = sweep
                    .replay
                    .iter()
                    .find(|(format, wide, _)| format == preset && *wide == expanded)
                {
                    return set.clone();
                }
                let set = evaluated_candidates(
                    image(),
                    sweep.memo.get_or_insert_with(|| AngleMemo {
                        profile: angle_profile(image(), self.prior),
                        metrics: RectMetrics::default(),
                        interrupted: Vec::new(),
                    }),
                    angle,
                    *preset,
                    expanded,
                    &mut lines,
                );
                if !expanded && set.complete {
                    sweep.completed.push((*preset, set.clone()));
                } else if revisit {
                    sweep.replay.push((*preset, expanded, set.clone()));
                }
                set
            })
            .collect();
        if !expanded || revisit {
            // Completed sets are self-contained. A later fine sweep may
            // request an additional preset and can rebuild the scratch then.
            if expanded
                || sweep
                    .memo
                    .as_ref()
                    .is_some_and(|memo| memo.interrupted.is_empty())
            {
                sweep.memo = None;
            }
            self.angles.lock().unwrap().insert(key, sweep);
        }
        sets
    }
}

/// Maps `items` in order, on several threads when `parallel` is set. The
/// result does not depend on which is used.
fn map_ordered<T, R, F>(parallel: bool, items: &[T], map: F) -> Vec<R>
where
    T: Sync,
    R: Send,
    F: Fn(&T) -> R + Sync + Send,
{
    if parallel {
        items.par_iter().map(map).collect()
    } else {
        items.iter().map(map).collect()
    }
}

/// One film format's sweep results, in the order the angles were tried.
#[derive(Default)]
struct FormatSweep {
    evaluated: Vec<(f64, Candidate)>,
    top_by_angle: Vec<(f64, Vec<Candidate>)>,
    candidate_counts: Vec<(f64, usize)>,
}

impl FormatSweep {
    fn key(angle_degrees: f64) -> f64 {
        (angle_degrees * 10_000.0).round() / 10_000.0
    }

    fn has(&self, angle_degrees: f64) -> bool {
        let key = Self::key(angle_degrees);
        self.evaluated
            .iter()
            .any(|(angle, _)| (*angle - key).abs() < 1e-9)
    }

    /// Keeps the first result for an angle; an angle with no candidate leaves
    /// no trace.
    fn record(&mut self, angle_degrees: f64, candidate_set: CandidateSet) {
        if self.has(angle_degrees) {
            return;
        }
        let key = Self::key(angle_degrees);
        if let Some(candidate) = candidate_set.best {
            self.evaluated.push((key, candidate));
            self.top_by_angle.push((key, candidate_set.top));
            self.candidate_counts.push((key, candidate_set.count));
        }
    }
}

fn select_best(evaluated: &[(f64, Candidate)]) -> Option<Candidate> {
    evaluated
        .iter()
        .map(|(_, candidate)| *candidate)
        .max_by(|a, b| candidate_selection_score(*a).total_cmp(&candidate_selection_score(*b)))
}

fn same_candidate(a: Candidate, b: Candidate) -> bool {
    a.left == b.left
        && a.top == b.top
        && a.right == b.right
        && a.bottom == b.bottom
        && (a.angle_degrees - b.angle_degrees).abs() < 0.0001
}

fn top_candidates_with_winner(best: Candidate, candidates: &[Candidate]) -> Vec<Candidate> {
    let mut ordered = vec![best];
    let mut sorted = candidates.to_vec();
    sorted.sort_by(|a, b| candidate_selection_score(*b).total_cmp(&candidate_selection_score(*a)));
    for candidate in sorted {
        if ordered
            .iter()
            .any(|existing| same_candidate(candidate, *existing))
        {
            continue;
        }
        ordered.push(candidate);
        if ordered.len() >= MAX_DIAGNOSTIC_CANDIDATES {
            break;
        }
    }
    ordered
}

/// Film-format families tried by Auto. Each run keeps its own aspect and
/// area prior, so a holder or mount rectangle cannot borrow a looser ratio
/// from an unrelated format; the best verified frame across families wins.
const AUTO_FAMILIES: [&str; 5] = ["35mm", "6x6", "6x4.5", "6x7", "6x8"];
/// Families that can show perforations: full-frame and half-frame 35mm.
const PERFORATED_FAMILIES: [&str; 2] = ["35mm", "half_frame"];

#[cfg(test)]
fn detect_auto_evaluation(
    image: &WorkingImage,
    max_rotation_degrees: f64,
) -> Option<DetectionEvaluation> {
    detect_auto_in(&PhotoContext::new(image, false), max_rotation_degrees)
}

fn verified_close_negative(photo: &PhotoContext, limit: f64) -> Option<DetectionEvaluation> {
    let gate = close_negative(photo.image, limit, photo.prior)?;
    (!candidate_contains_perforations(gate.best, &photo.bands)
        || close_gate_scene_lines(photo.image, gate.best, &photo.bands))
    .then_some(gate)
}

fn detect_auto_in(photo: &PhotoContext, max_rotation_degrees: f64) -> Option<DetectionEvaluation> {
    if let Some(square) = checked_square(photo, max_rotation_degrees) {
        // A periodic object in a 35mm scene can also resemble one of
        // the square's gaps. Require four independent full-frame edges
        // before overriding a disputed square.
        if !square.best.boundary_valid {
            return verified_close_negative(photo, max_rotation_degrees).or(Some(square));
        }
        return Some(square);
    }
    if let Some(gate) = verified_close_negative(photo, max_rotation_degrees) {
        return Some(gate);
    }
    // Absent a verified square, visible perforations favour 35mm.
    let families: &[&str] = if photo.bands.is_empty() {
        &AUTO_FAMILIES
    } else {
        &PERFORATED_FAMILIES
    };
    let presets: Vec<FormatPreset> = families
        .iter()
        .map(|family| format_preset(family))
        .collect();
    let search = |range| select_family(detect_group(photo, range, &presets, true), &presets);
    // Close camera scans are often level. Leave a full degree for the
    // fine sweep on either side of the fitted angle. An ambiguous gate or
    // a tilted frame still gets the entire user-requested search range.
    if max_rotation_degrees.abs() >= 5.0 {
        let limit = *photo.probe_limit.get_or_init(|| 2.0);
        if let Some(mut level) = search(limit) {
            if verified_level_gate(photo.image, level.best)
                && !holder_mismatch(photo.image, level.best)
            {
                check_strip_sides(photo.image, &mut level);
                return Some(level);
            }
        }
    }
    let mut result = search(max_rotation_degrees)?;
    if damaged_end(photo.image, result.best) || holder_mismatch(photo.image, result.best) {
        result.best.boundary_valid = false;
    }
    check_strip_sides(photo.image, &mut result);
    Some(result)
}

// In a close scan a broad search can identify the holder as the gate.
// Compare the inner edge to the clear film at either end of the strip.
fn holder_mismatch(image: &WorkingImage, frame: Candidate) -> bool {
    let (w, h) = (frame.right - frame.left, frame.bottom - frame.top);
    if w * 100 < image.width * 80 || h * 100 < image.height * 84 || h < 40 {
        return false;
    }
    let base = crate::median(
        (4..36)
            .flat_map(|i| {
                let y = image.height * i / 40;
                [image.px(1, y), image.px(image.width - 2, y)]
            })
            .collect(),
    );
    if base < 0.40 {
        return false;
    }
    let sample = rotated_sampler(image, frame.angle_degrees);
    [
        (frame.top + 3, frame.top.saturating_sub(4)),
        (frame.bottom - 4, frame.bottom + 3),
    ]
    .into_iter()
    .any(|(inside, outside)| {
        (4..36)
            .filter(|i| {
                let x = image.width * i / 40;
                (sample(x, inside) - base).abs() < 0.04 && sample(x, outside) < base - 0.09
            })
            .count()
            >= 20
    })
}

fn verified_level_gate(image: &WorkingImage, frame: Candidate) -> bool {
    let w = frame.right - frame.left;
    let h = frame.bottom - frame.top;
    frame.boundary_valid
        && frame.confidence >= 0.85
        && frame.angle_degrees.abs() <= 1.0
        && w * 4 >= image.width * 3
        && h * 4 >= image.height * 3
        && (w as f64 / h as f64 / 1.5 - 1.0).abs() <= 0.025
        && frame_boundary_support(
            image,
            frame.left,
            frame.top,
            frame.right,
            frame.bottom,
            frame.angle_degrees,
        )
        .iter()
        .all(|&support| support >= 0.45)
}

fn adjust_family_aspect(best: &mut Candidate, preset: FormatPreset) {
    let aspect = aspect_score_for_ratios(
        best.right - best.left,
        best.bottom - best.top,
        preset.ratios,
    );
    set_family_aspect(best, aspect);
}

fn set_family_aspect(best: &mut Candidate, aspect: f64) {
    // Confidence is 0.88 * (0.65 * base + ...) + 0.12 * stability
    // and base carries 0.18 * aspect.
    best.confidence = clamp(
        best.confidence + 0.88 * 0.65 * 0.18 * (aspect - best.aspect_score),
        0.0,
        1.0,
    );
    best.aspect_score = aspect;
}

fn auto_selection_score(mut best: Candidate, preset: FormatPreset) -> f64 {
    adjust_family_aspect(&mut best, preset);
    candidate_selection_score(best)
}

// A completed valid family outranks every invalid frame. Stability can
// invalidate a frame but cannot repair one. The final aspect correction
// and angle are already known. Include equal scores so the last tie wins.
fn can_win_auto(mut seed: Candidate, preset: FormatPreset, floor: Option<f64>) -> bool {
    let Some(floor) = floor else { return true };
    if !seed.boundary_valid {
        return false;
    }
    seed.confidence = clamp(seed.confidence * 0.88 + 0.12, 0., 1.);
    !auto_selection_score(seed, preset).total_cmp(&floor).is_lt()
}

fn select_family(
    scores: Vec<Option<DetectionEvaluation>>,
    presets: &[FormatPreset],
) -> Option<DetectionEvaluation> {
    let evaluations: Vec<DetectionEvaluation> = scores
        .into_iter()
        .zip(presets)
        .filter_map(|(evaluation, preset)| {
            let mut evaluation = evaluation?;
            // Each family scored its seed rectangle's aspect; refinement may
            // have moved the edges by several percent. When families compete,
            // judge each by the shape it will actually crop, so a 3:2 frame
            // trimmed to 4:3 by a picture edge no longer outscores the real
            // 3:2 frame.
            let best = &mut evaluation.best;
            if best.boundary_valid {
                adjust_family_aspect(best, *preset);
                let best = *best;
                if let Some(first) = evaluation.top_candidates.first_mut() {
                    if same_candidate(*first, best) {
                        *first = best;
                    }
                }
            }
            Some(evaluation)
        })
        .collect();
    evaluations.into_iter().max_by(|a, b| {
        a.best
            .boundary_valid
            .cmp(&b.best.boundary_valid)
            .then_with(|| {
                candidate_selection_score(a.best).total_cmp(&candidate_selection_score(b.best))
            })
    })
}

type FitKey = (usize, usize, usize, usize, u64);

fn fit_key(c: Candidate) -> FitKey {
    (c.left, c.top, c.right, c.bottom, c.angle_degrees.to_bits())
}

fn prune_auto_retries(
    shortlists: &mut [Vec<Candidate>],
    presets: &[FormatPreset],
    fits: &HashMap<FitKey, FrameFit>,
    prior: Option<FramePrior>,
    verified_auto: Option<f64>,
) {
    let Some(floor) = verified_auto else { return };
    for (seeds, &preset) in shortlists.iter_mut().zip(presets) {
        let possible = seeds.iter().any(|&seed| {
            if let Some(fit) = fits.get(&fit_key(seed)) {
                return can_win_auto(fit.apply(seed, prior), preset, verified_auto);
            }
            // Every valid fit has four supports bounded by one, even after
            // a rebate retry. Allow perfect stability, aspect and zero tilt.
            let mut best = seed;
            best.confidence = clamp(
                refined_confidence(seed, [1.; 4], None) * 0.88 + 0.12,
                0.,
                1.,
            );
            set_family_aspect(&mut best, 1.0);
            !best.confidence.total_cmp(&floor).is_lt()
        });
        // The seeds compete before the stability and aspect corrections.
        // Even a losing seed could displace a potential winner at that stage.
        if !possible {
            seeds.clear();
        }
    }
}

fn checked_refinement(photo: &PhotoContext, seed: Candidate, fit: &FrameFit) -> Candidate {
    let mut refined = fit.apply(seed, photo.prior);
    // An exposed-image crop never contains a row of sprocket holes.
    if refined.boundary_valid && candidate_contains_perforations(refined, &photo.bands) {
        refined.boundary_valid = false;
        refined.confidence = refined.confidence.min(0.59);
    }
    refined
}

fn can_win_refinement(seed: Candidate, floor: f64) -> bool {
    // Even a rebate rescue can have at most four full supports and no
    // angle penalty. An invalid fit without support keeps the capped seed
    // confidence instead. Preserve late ties and any non-finite score.
    let upper = refined_confidence(seed, [1.; 4], None);
    !floor.is_finite()
        || !upper.is_finite()
        || !seed.confidence.is_finite()
        || !seed.angle_degrees.is_finite()
        || !upper.total_cmp(&floor).is_lt()
        || !seed.confidence.min(0.59).total_cmp(&floor).is_lt()
}

// A stale lower bound only requests extra work. No candidate data is
// passed between tasks here. Only finite positive scores can set a bound,
// so their bits have exactly the same order as the floating-point values.
#[derive(Default)]
struct FitFloor(std::sync::atomic::AtomicU64);
impl FitFloor {
    fn observe(&self, v: f64) {
        if v > 0.0 && v.is_finite() {
            self.0
                .fetch_max(v.to_bits(), std::sync::atomic::Ordering::Relaxed);
        }
    }
    fn current(&self) -> Option<f64> {
        let n = self.0.load(std::sync::atomic::Ordering::Relaxed);
        (n != 0).then(|| f64::from_bits(n))
    }
}
fn refine_shortlists(
    photo: &PhotoContext,
    shortlists: &mut [Vec<Candidate>],
    max_rotation: f64,
    fits: &mut HashMap<FitKey, FrameFit>,
    staged: bool,
) {
    let floors: Vec<_> = (0..shortlists.len()).map(|_| FitFloor::default()).collect();
    let observe = |i: usize, c: Candidate, fit: &FrameFit| {
        let exact = checked_refinement(photo, c, fit);
        floors[i].observe(candidate_selection_score(exact));
    };
    let mut pending = HashMap::new();
    let mut tasks: Vec<Vec<(usize, &Candidate)>> = Vec::new();
    for (index, list) in shortlists.iter().enumerate() {
        for seed in list {
            let key = fit_key(*seed);
            if let Some(fit) = fits.get(&key) {
                if staged {
                    observe(index, *seed, fit);
                }
            } else {
                let pos = *pending.entry(key).or_insert_with(|| {
                    tasks.push(Vec::new());
                    tasks.len() - 1
                });
                tasks[pos].push((index, seed));
            }
        }
    }
    let measured = map_ordered(photo.parallel, &tasks, |uses| {
        // A shared fit can only be omitted if every format rules it out.
        if staged
            && uses.iter().all(|&(i, c)| {
                floors[i]
                    .current()
                    .is_some_and(|floor| !can_win_refinement(*c, floor))
            })
        {
            return None;
        }
        let seed = *uses[0].1;
        let fit = refine_frame_edges(
            seed,
            photo.image,
            max_rotation,
            true,
            [0; 4],
            photo.prior,
            photo.fill_luma,
        );
        if staged {
            for &(i, c) in uses {
                observe(i, *c, &fit);
            }
        }
        Some((fit_key(seed), fit))
    });
    fits.extend(measured.into_iter().flatten());
    if staged {
        for seeds in shortlists {
            seeds.retain(|&c| fits.contains_key(&fit_key(c)));
        }
    }
}

/// Detects the frame once per film format in `presets`. A format whose first
/// pass ends without a verified, confident frame gets a second, wider pass.
fn detect_formats(
    photo: &PhotoContext,
    max_rotation_degrees: f64,
    presets: &[FormatPreset],
) -> Vec<Option<DetectionEvaluation>> {
    detect_group(photo, max_rotation_degrees, presets, false)
}

fn detect_group(
    photo: &PhotoContext,
    max_rotation_degrees: f64,
    presets: &[FormatPreset],
    auto: bool,
) -> Vec<Option<DetectionEvaluation>> {
    // A flat field cannot supply any edges. Stop on the first different
    // pixel for ordinary scans, including nearly blank exposures.
    let pixels = &photo.image.luma;
    if pixels.iter().all(|value| *value == pixels[0]) {
        return presets.iter().map(|_| None).collect();
    }
    let mut fits = HashMap::new();
    let mut results = detect_pass(photo, max_rotation_degrees, presets, false, &mut fits, None);
    let retry: Vec<usize> = results
        .iter()
        .enumerate()
        .filter(|(_, result)| {
            result
                .as_ref()
                .map(|evaluation| {
                    !evaluation.best.boundary_valid || evaluation.best.confidence < 0.65
                })
                .unwrap_or(false)
        })
        .map(|(index, _)| index)
        .collect();
    if !retry.is_empty() {
        let retry_presets: Vec<FormatPreset> = retry.iter().map(|index| presets[*index]).collect();
        // The first pass of every retried family is discarded. Only
        // families with a verified result that will stand can set a floor.
        let floor = if auto && !trace_enabled() {
            results
                .iter()
                .zip(presets)
                .filter_map(|(result, preset)| {
                    let frame = result.as_ref()?.best;
                    (frame.boundary_valid && frame.confidence >= 0.65)
                        .then(|| auto_selection_score(frame, *preset))
                })
                .max_by(f64::total_cmp)
        } else {
            None
        };
        let wider = detect_pass(
            photo,
            max_rotation_degrees,
            &retry_presets,
            true,
            &mut fits,
            floor,
        );
        for (index, result) in retry.into_iter().zip(wider) {
            results[index] = result;
        }
    }
    results
}

/// One detection pass for several film formats at once. Each format gets the
/// result it would get alone; turning the photo and measuring rectangles is
/// done once per angle and shared between the formats.
fn detect_pass(
    photo: &PhotoContext,
    max_rotation_degrees: f64,
    presets: &[FormatPreset],
    expanded: bool,
    fits: &mut HashMap<FitKey, FrameFit>,
    verified_auto: Option<f64>,
) -> Vec<Option<DetectionEvaluation>> {
    // Coarse sweep: every angle once, for all formats.
    let coarse = search_angles(max_rotation_degrees);
    let coarse_sets: Vec<Vec<CandidateSet>> = map_ordered(photo.parallel, &coarse, |angle| {
        photo.sweep_angle(*angle, presets, expanded)
    });
    let mut sweeps: Vec<FormatSweep> = presets.iter().map(|_| FormatSweep::default()).collect();
    for (angle, sets) in coarse.iter().zip(coarse_sets) {
        for (sweep, candidate_set) in sweeps.iter_mut().zip(sets) {
            sweep.record(*angle, candidate_set);
        }
    }

    // Fine sweep: quarter-degree steps around each format's best coarse angle.
    let alive: Vec<bool> = sweeps
        .iter()
        .map(|sweep| select_best(&sweep.evaluated).is_some())
        .collect();
    let limit = clamp(max_rotation_degrees.abs(), 0.0, 12.0);
    let mut fine: Vec<Vec<f64>> = vec![Vec::new(); presets.len()];
    if limit >= 0.25 {
        for (index, sweep) in sweeps.iter().enumerate() {
            let Some(best) = select_best(&sweep.evaluated) else {
                continue;
            };
            let refine_start = (-limit).max(best.angle_degrees - 1.0);
            let refine_end = limit.min(best.angle_degrees + 1.0);
            let step_count = ((refine_end - refine_start) / 0.25).round() as usize;
            for step in 0..=step_count {
                fine[index].push(refine_start + step as f64 * 0.25);
            }
        }
    }
    // Each distinct angle, with the formats that still need it.
    let mut wanted: Vec<(f64, Vec<usize>)> = Vec::new();
    for (index, angles) in fine.iter().enumerate() {
        for angle in angles {
            if sweeps[index].has(*angle) {
                continue;
            }
            match wanted
                .iter_mut()
                .find(|(known, _)| known.to_bits() == angle.to_bits())
            {
                Some((_, formats)) => {
                    if !formats.contains(&index) {
                        formats.push(index);
                    }
                }
                None => wanted.push((*angle, vec![index])),
            }
        }
    }
    let mut fine_sets: Vec<Vec<Option<CandidateSet>>> =
        map_ordered(photo.parallel, &wanted, |(angle, formats)| {
            let subset: Vec<FormatPreset> = formats.iter().map(|index| presets[*index]).collect();
            photo
                .sweep_angle(*angle, &subset, expanded)
                .into_iter()
                .map(Some)
                .collect()
        });
    for (index, angles) in fine.iter().enumerate() {
        for angle in angles {
            if sweeps[index].has(*angle) {
                continue;
            }
            let Some(position) = wanted
                .iter()
                .position(|(known, _)| known.to_bits() == angle.to_bits())
            else {
                continue;
            };
            let Some(slot) = wanted[position]
                .1
                .iter()
                .position(|format| *format == index)
            else {
                continue;
            };
            if let Some(candidate_set) = fine_sets[position][slot].take() {
                sweeps[index].record(*angle, candidate_set);
            }
        }
    }

    // Shortlist per format: the best distinct rectangles across all angles.
    let diagnostics: Vec<Vec<Candidate>> = sweeps
        .iter()
        .map(|sweep| {
            sweep
                .top_by_angle
                .iter()
                .flat_map(|(_, candidates)| candidates.iter().copied())
                .collect()
        })
        .collect();
    let mut shortlists: Vec<Vec<Candidate>> = diagnostics
        .iter()
        .zip(&alive)
        .map(|(diagnostic_candidates, alive)| {
            if !*alive {
                return Vec::new();
            }
            let mut ordered = diagnostic_candidates.clone();
            ordered.sort_by(|a, b| {
                candidate_selection_score(*b).total_cmp(&candidate_selection_score(*a))
            });
            let mut distinct: Vec<Candidate> = Vec::new();
            for candidate in ordered {
                if distinct.iter().any(|other| {
                    candidate_iou(candidate, *other) > 0.97
                        && (candidate.angle_degrees - other.angle_degrees).abs() < 0.5
                }) {
                    continue;
                }
                distinct.push(candidate);
                if distinct.len() == if expanded { 64 } else { 24 } {
                    break;
                }
            }
            distinct
        })
        .collect();

    prune_auto_retries(&mut shortlists, presets, fits, photo.prior, verified_auto);
    refine_shortlists(
        photo,
        &mut shortlists,
        max_rotation_degrees,
        fits,
        !trace_enabled(),
    );

    let formats: Vec<usize> = (0..presets.len()).collect();
    let selected = map_ordered(photo.parallel, &formats, |index| {
        let index = *index;
        if !alive[index] {
            return None;
        }
        let preset = presets[index];
        let best = shortlists[index]
                .iter()
                .map(|&c| {
                    let refined = checked_refinement(photo,c,&fits[&fit_key(c)]);
                    trace!(
                        "refine {:?}: ({},{})-({},{}) a={:.2} conf={:.3} -> ({},{})-({},{}) a={:.2} conf={:.3} valid={} sel={:.3}",
                        preset.ratios, c.left, c.top, c.right, c.bottom, c.angle_degrees, c.confidence,
                        refined.left, refined.top, refined.right, refined.bottom, refined.angle_degrees, refined.confidence,
                        refined.boundary_valid, candidate_selection_score(refined)
                    );
                    refined
                })
                .max_by(|a, b| candidate_selection_score(*a).total_cmp(&candidate_selection_score(*b)))?;
        can_win_auto(best, preset, verified_auto).then_some(best)
    });

    if selected.len() > 1 {
        let angles: Vec<_> = selected
            .iter()
            .flatten()
            .filter(|best| expanded || best.boundary_valid)
            .map(|best| best.angle_degrees)
            .collect();
        if angles.len() > 1 {
            photo.prepare_stability_profiles(&angles);
        }
    }
    map_ordered(photo.parallel, &formats, |&index| {
        let sweep = &sweeps[index];
        let best =
            apply_preprocessing_stability_score(selected[index]?, photo, presets[index], expanded);
        Some(DetectionEvaluation {
            best,
            candidate_count: sweep.candidate_counts.iter().map(|(_, count)| *count).sum(),
            top_candidates: top_candidates_with_winner(best, &diagnostics[index]),
            evaluated_angle_count: sweep.evaluated.len(),
        })
    })
}

#[cfg(test)]
mod auto_family_tests {
    use super::*;

    #[test]
    fn square_between_neighboring_frames_ignores_the_dark_holder() {
        let (width, height) = (450, 300);
        for (left, base, inside) in [(115, 0.68, 0.665), (73, 0.71, 0.28)] {
            let right = left + 276;
            let mut image = WorkingImage {
                width,
                height,
                luma: vec![0.02; width * height],
            };
            for y in 12..288 {
                for x in 15..width {
                    image.luma[y * width + x] = if (left..right).contains(&x) {
                        if x > left + 36 && x < right - 29 && y > 56 && y < 223 {
                            0.30 + 0.16 * (x as f64 * 0.2).sin() * (y as f64 * 0.08).cos()
                        } else {
                            inside
                        }
                    } else if (left - 22..right + 26).contains(&x) {
                        base
                    } else {
                        0.22
                    };
                }
            }
            let frame = detect_auto_evaluation(&image, 0.).expect("square").best;
            assert!(
                frame.boundary_valid && frame.confidence >= 0.65,
                "{frame:?}"
            );
            for (p, target) in [
                (frame.left, left),
                (frame.top, 12),
                (frame.right, right),
                (frame.bottom, 288),
            ] {
                assert!(p.abs_diff(target) <= 3, "not the central square: {frame:?}");
            }
            let settings: DetectSettings = serde_json::from_value(serde_json::json!({
                "format": "auto", "target": "inside_image", "insetMode": "auto",
                "maxRotationDegrees": 0.0, "minConfidence": 0.65, "aspectLock": true
            }))
            .unwrap();
            let (crop, _, _) = crop_from_candidate_with_diagnostics(frame, &image, &settings);
            let output = crop_pixel_bounds(crop, &image);
            assert_eq!(output.right - output.left, output.bottom - output.top);
        }
    }

    #[test]
    fn auto_shortens_only_the_search_for_a_verified_level_frame() {
        let (width, height) = (336, 240);
        let mut image = WorkingImage {
            width,
            height,
            luma: vec![0.86; width * height],
        };
        for y in 24..216 {
            for x in 24..312 {
                image.luma[y * width + x] = 0.3 + 0.08 * ((x + 3 * y) as f64 * 0.05).cos();
            }
        }
        let level = detect_auto_evaluation(&image, 10.0).unwrap();
        assert!(level.best.boundary_valid && level.best.angle_degrees.abs() < 0.1);
        assert!(level.evaluated_angle_count <= 11, "{level:?}");

        for angle in [-6.0, 5.0] {
            let tilted = rotate_working_image(&image, angle, 0.86);
            let full = detect_auto_evaluation(&tilted, 10.0).unwrap();
            assert!(full.evaluated_angle_count >= 21, "restricted a tilted scan");
            assert!(
                full.best.boundary_valid && (full.best.angle_degrees + angle).abs() < 0.3,
                "{:?}",
                full.best
            );
        }
    }

    /// A perforated strip with a half-frame (18x24mm) exposure between the
    /// hole rows, at 16.8 working pixels per millimetre.
    fn half_frame_strip() -> (WorkingImage, (usize, usize, usize, usize)) {
        let (width, height) = (800, 580);
        let scale = 16.8;
        let row_centres = [40.0, 40.0 + 29.02 * scale];
        let top = (row_centres[0] + 2.0 * scale) as usize;
        let bottom = (row_centres[1] - 2.0 * scale) as usize;
        let frame = (250, top, 250 + (bottom - top) * 3 / 4, bottom);
        let mut luma = vec![0.08; width * height];
        for y in 0..height {
            for x in 0..width {
                let on_film = y as f64 > row_centres[0] - 3.0 * scale
                    && (y as f64) < row_centres[1] + 3.0 * scale;
                let mut value = if on_film { 0.62 } else { 0.08 };
                for centre in row_centres {
                    let in_row = (y as f64 - centre).abs() <= 1.0 * scale;
                    let in_hole = (x % 80) < 47;
                    if in_row && in_hole {
                        value = 0.98;
                    }
                }
                if x >= frame.0 && x < frame.2 && y >= frame.1 && y < frame.3 {
                    value = 0.30 + 0.08 * ((x as f64 * 0.07).sin() * (y as f64 * 0.05).cos());
                }
                luma[y * width + x] = value;
            }
        }
        (
            WorkingImage {
                width,
                height,
                luma,
            },
            frame,
        )
    }

    #[test]
    fn completed_sweeps_drop_scratch_and_allow_new_formats_on_retry() {
        let image = WorkingImage {
            width: 113,
            height: 97,
            luma: (0..113 * 97)
                .map(|p| ((p * 43) % 109) as f64 / 109.)
                .collect(),
        };
        let photo = PhotoContext::new(&image, false);
        let presets = [format_preset("6x17"), format_preset("6x6")];
        let first = photo.sweep_angle(1.0, &presets[..1], false);
        assert!(first[0].complete);
        assert!(photo.angles.lock().unwrap()[&1_f64.to_bits()]
            .memo
            .is_none());
        let next = photo.sweep_angle(1.0, &presets, true);
        let fresh = PhotoContext::new(&image, false).sweep_angle(1.0, &presets, true);
        assert_eq!(format!("{next:?}"), format!("{fresh:?}"));
    }

    #[test]
    fn full_auto_reuses_level_sweeps_without_reopening_scratch() {
        let (image, _) = half_frame_strip();
        let photo = PhotoContext::new(&image, false);
        // A wide Auto search first takes a quick look at near-level turns.
        let _ = detect_auto_in(&photo, 10.0);
        let presets = AUTO_FAMILIES.map(format_preset);
        let narrow = photo.sweep_angle(1.0, &presets, false);
        assert!(narrow.iter().any(|set| !set.complete));
        let wide = photo.sweep_angle(1.0, &presets, true);
        for (expanded, expected) in [(false, narrow), (true, wide)] {
            let again = photo.sweep_angle(1.0, &presets, expanded);
            assert_eq!(format!("{again:?}"), format!("{expected:?}"));
            let angles = photo.angles.lock().unwrap();
            assert!(
                angles
                    .get(&1.0_f64.to_bits())
                    .is_some_and(|s| s.memo.is_none()),
                "repeating a completed turn should keep just the small results"
            );
        }
    }

    #[test]
    fn interrupted_shortlists_resume_in_the_same_order_on_retry() {
        let (image, _) = half_frame_strip();
        let photo = PhotoContext::new(&image, false);
        let presets = AUTO_FAMILIES.map(format_preset);
        let first = photo.sweep_angle(1.0, &presets, false);
        let incomplete = first.iter().filter(|set| !set.complete).count();
        assert!(incomplete > 0);
        {
            let angles = photo.angles.lock().unwrap();
            let saved = &angles[&1.0_f64.to_bits()]
                .memo
                .as_ref()
                .unwrap()
                .interrupted;
            assert_eq!(saved.len(), incomplete);
            assert!(saved
                .iter()
                .all(|(_, rects, count)| rects.len() == (*count).min(1000)));
        }
        let next = photo.sweep_angle(1.0, &presets, true);
        assert!(next.iter().all(|set| set.complete));
        let fresh = PhotoContext::new(&image, false).sweep_angle(1.0, &presets, true);
        assert_eq!(format!("{next:?}"), format!("{fresh:?}"));
        assert!(photo.angles.lock().unwrap().is_empty());
    }

    #[test]
    fn invalid_first_pass_waits_for_retry_before_checking_stability() {
        let (image, _) = half_frame_strip();
        let photo = PhotoContext::new(&image, false);
        let preset = format_preset("half_frame");
        let mut frame = detect_auto_in(&PhotoContext::new(&image, false), 0.0)
            .unwrap()
            .best;
        frame.boundary_valid = false;
        let first = apply_preprocessing_stability_score(frame, &photo, preset, false);
        assert!(!first.boundary_valid);
        assert!(photo.thresholds.get().is_none());
        let final_frame = apply_preprocessing_stability_score(frame, &photo, preset, true);
        assert!(!final_frame.boundary_valid);
        assert!(photo.thresholds.get().is_some());
        assert_eq!(
            final_frame.stability_score,
            preprocessing_stability_score(frame, &photo, preset)
        );
    }

    #[test]
    fn wider_pass_reuses_completed_angles_only() {
        let (image, _) = half_frame_strip();
        let photo = PhotoContext::new(&image, false);
        let presets = ["35mm", "6x6", "half_frame"].map(format_preset);
        let first = photo.sweep_angle(1.0, &presets, false);
        let completed = first.iter().filter(|set| set.complete).count();
        assert!(completed > 0);
        assert_eq!(
            photo.angles.lock().unwrap()[&1.0_f64.to_bits()]
                .completed
                .len(),
            completed
        );
        let wider = photo.sweep_angle(1.0, &presets, true);
        let alone = PhotoContext::new(&image, false).sweep_angle(1.0, &presets, true);
        assert_eq!(format!("{wider:?}"), format!("{alone:?}"));
    }

    #[test]
    fn holes_can_corroborate_only_a_verified_gate_of_the_right_size() {
        let (image, _) = half_frame_strip();
        let photo = PhotoContext::new(&image, false);
        let mut frame = detect_auto_in(&photo, 0.0).unwrap().best;
        let half = format_preset("half_frame");
        assert!(perforations_confirm_gate(frame, &photo, half));
        for other in ["35mm", "6x7", "6x9"] {
            assert!(
                !perforations_confirm_gate(frame, &photo, format_preset(other)),
                "{other}"
            );
        }
        frame.boundary_valid = false;
        assert!(!perforations_confirm_gate(frame, &photo, half));
        frame.boundary_valid = true;
        frame.left += 80;
        assert!(!perforations_confirm_gate(frame, &photo, half));
        frame.left -= 80;
        frame.bottom -= 50;
        assert!(!perforations_confirm_gate(frame, &photo, half));
    }

    #[test]
    fn blank_previews_skip_the_angle_search() {
        let image = WorkingImage {
            width: 120,
            height: 80,
            luma: vec![0.4; 120 * 80],
        };
        let photo = PhotoContext::new(&image, false);
        assert!(detect_auto_in(&photo, 10.0).is_none());
        assert!(photo.angles.lock().unwrap().is_empty());
    }

    #[test]
    fn formats_finishing_together_share_one_stability_check_per_angle() {
        let (image, _) = half_frame_strip();
        let photo = PhotoContext::new(&image, true);
        let ready = std::sync::Barrier::new(4);
        std::thread::scope(|scope| {
            for _ in 0..4 {
                scope.spawn(|| {
                    ready.wait();
                    assert_eq!(photo.stability_profiles(0.5).len(), 4);
                });
            }
        });
        assert_eq!(
            photo
                .profile_builds
                .load(std::sync::atomic::Ordering::Relaxed),
            1
        );
    }

    #[test]
    fn scratch_profiles_match_independent_views_and_only_build_new_turns() {
        for (width, height) in [(1, 1), (2, 1), (17, 7), (101, 83)] {
            let image = WorkingImage {
                width,
                height,
                luma: (0..width * height)
                    .map(|i| ((i * 43 ^ i / 3) % 97) as f64 / 97.)
                    .collect(),
            };
            // Independent, angle-first reference. Sort all samples and keep all
            // four views so overwriting a source or swapping profiles is visible.
            let mut sorted = image.luma.clone();
            sorted.sort_by(f64::total_cmp);
            let cuts = [0.05, 0.55, 0.95]
                .map(|p| sorted[((sorted.len() - 1) as f64 * p).round() as usize]);
            let [low, threshold, high] = cuts;
            let mut contrast = image.clone();
            let mut gradient = image.clone();
            let mut binary = image.clone();
            for (i, &v) in image.luma.iter().enumerate() {
                let x = i % width;
                let y = i / width;
                let right = image.px((x + 1).min(width - 1), y);
                let below = image.px(x, (y + 1).min(height - 1));
                contrast.luma[i] = ((v - low) / (high - low).max(0.001)).clamp(0., 1.);
                gradient.luma[i] = (((right - v).abs() + (below - v).abs()) / 0.35).clamp(0., 1.);
                binary.luma[i] = if v >= threshold { 1. } else { 0. };
            }
            let views = [&image, &contrast, &gradient, &binary];
            for parallel in [false, true] {
                let photo = PhotoContext::new(&image, parallel);
                photo.prepare_stability_profiles(&[]);
                assert!(photo.thresholds.get().is_none());
                let first = [-0.125, -0.0, 0.12, 0.125, 0.125];
                let retry = [0.125_f64.next_up(), -0.125, 1.75, -0.12, 0.125];
                for (angles, count) in [(&first, 3), (&retry, 5), (&first, 5)] {
                    photo.prepare_stability_profiles(angles);
                    assert_eq!(photo.thresholds.get(), Some(&cuts));
                    assert_eq!(photo.stability.lock().unwrap().len(), count);
                    assert_eq!(
                        photo
                            .profile_builds
                            .load(std::sync::atomic::Ordering::Relaxed),
                        count
                    );
                    for &angle in angles {
                        let profiles = photo.stability_profiles(angle);
                        assert_eq!(profiles.len(), views.len());
                        for (source, got) in views.iter().zip(profiles.iter()) {
                            let turn = if angle.abs() >= 0.125 { angle } else { 0. };
                            let rotated =
                                rotate_working_image(source, turn, border_luma_median(source));
                            let expected = angle_profile(&rotated, None);
                            let bits =
                                |v: &[f64]| v.iter().map(|x| x.to_bits()).collect::<Vec<_>>();
                            assert_eq!(bits(&got.row_edges), bits(&expected.row_edges));
                            assert_eq!(bits(&got.col_edges), bits(&expected.col_edges));
                            assert_eq!(got.x_peaks, expected.x_peaks);
                            assert_eq!(got.y_peaks, expected.y_peaks);
                            assert_eq!(got.edge_norm.to_bits(), expected.edge_norm.to_bits());
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn stability_profiles_are_shared_only_for_identical_turns() {
        let image = WorkingImage {
            width: 80,
            height: 50,
            luma: (0..4000).map(|i| (i % 37) as f64 / 37.0).collect(),
        };
        let photo = PhotoContext::new(&image, false);
        for angle in [0.0, -0.12, 0.125, -0.125, 0.125] {
            let profiles = photo.stability_profiles(angle);
            assert_eq!(profiles.len(), 4);
            let mut iter = profiles.iter();
            photo.visit_stability_views(|variant| {
                let profile = iter.next().unwrap();
                let turned = rotate_working_image(
                    variant,
                    if angle.abs() >= 0.125 { angle } else { 0.0 },
                    border_luma_median(variant),
                );
                let expected = angle_profile(&turned, None);
                assert_eq!(profile.row_edges, expected.row_edges);
                assert_eq!(profile.col_edges, expected.col_edges);
            });
            assert!(iter.next().is_none());
        }
        assert_eq!(photo.stability.lock().unwrap().len(), 3);
    }

    /// Spreading one photo's work over threads is only a matter of speed.
    #[test]
    fn threads_do_not_change_the_result() {
        let (image, _) = half_frame_strip();
        let one_thread = detect_auto_in(&PhotoContext::new(&image, false), 2.0);
        let many_threads = detect_auto_in(&PhotoContext::new(&image, true), 2.0);
        assert!(one_thread.is_some());
        assert_eq!(format!("{one_thread:?}"), format!("{many_threads:?}"));
    }

    /// Formats share turned images and rectangle measurements. Each must
    /// still get exactly the result it gets when detected alone.
    #[test]
    fn formats_detected_together_match_formats_detected_alone() {
        let (image, _) = half_frame_strip();
        let presets = ["35mm", "half_frame", "6x6", "6x4.5"].map(format_preset);
        let together = detect_formats(&PhotoContext::new(&image, false), 2.0, &presets);
        assert!(together.iter().any(|evaluation| evaluation.is_some()));
        for (preset, expected) in presets.iter().zip(&together) {
            let alone = detect_formats(&PhotoContext::new(&image, false), 2.0, &[*preset])
                .pop()
                .flatten();
            assert_eq!(
                format!("{alone:?}"),
                format!("{expected:?}"),
                "{:?}",
                preset.ratios
            );
        }
    }

    #[test]
    fn auto_retry_fit_bound_keeps_the_whole_family_on_a_possible_tie() {
        let (image, _) = half_frame_strip();
        let preset = format_preset("6x6");
        let seed = Candidate {
            angle_degrees: 5.3671875,
            confidence: 0.1,
            aspect_score: 0.37,
            boundary_valid: false,
            ..detect_auto_evaluation(&image, 0.).unwrap().best
        };
        let weak = Candidate {
            left: seed.left + 1,
            confidence: 1.0,
            edge_score: 0.0,
            center_score: 0.0,
            area_score: 0.0,
            ..seed
        };
        let fit = FrameFit {
            bounds: PixelBounds {
                left: 10,
                top: 10,
                right: 410,
                bottom: 410,
            },
            angle: 0.0,
            valid: true,
            support: Some([1.0; 4]),
        };
        let mut ideal = fit.apply(seed, None);
        ideal.confidence = clamp(ideal.confidence * 0.88 + 0.12, 0.0, 1.0);
        let tie = auto_selection_score(ideal, preset);
        let check = |fits: &HashMap<FitKey, FrameFit>, floor, keep| {
            let mut lists = [vec![weak, seed, weak]];
            let before = format!("{lists:?}");
            prune_auto_retries(&mut lists, &[preset], fits, None, floor);
            if keep {
                assert_eq!(format!("{lists:?}"), before);
            } else {
                assert!(lists[0].is_empty());
            }
        };
        let mut fits = HashMap::new();
        check(&fits, Some(tie), true);
        check(&fits, Some(tie.next_up()), false);
        fits.insert(fit_key(seed), fit);
        check(&fits, Some(tie), true);
        fits.get_mut(&fit_key(seed)).unwrap().angle = 0.125;
        check(&fits, Some(tie), false);
        let cached = fits.get_mut(&fit_key(seed)).unwrap();
        cached.angle = 0.0;
        cached.valid = false;
        check(&fits, Some(tie), false);
        check(&fits, None, true);
    }

    #[test]
    fn auto_retry_preserves_raw_ties_and_every_possible_winner() {
        let (image, _) = half_frame_strip();
        let base = detect_auto_evaluation(&image, 0.).unwrap().best;
        for preset in ["35mm", "half_frame", "6x8", "6x6"].map(format_preset) {
            for c in [0.0, 0.588, 0.699999, 0.89, 1.0] {
                for seed_aspect in [0., 0.4, 1.] {
                    let seed = Candidate {
                        confidence: c,
                        aspect_score: seed_aspect,
                        angle_degrees: 5.3671875,
                        boundary_valid: true,
                        ..base
                    };
                    let upper = auto_selection_score(
                        Candidate {
                            confidence: clamp(c * 0.88 + 0.12, 0., 1.),
                            ..seed
                        },
                        preset,
                    );
                    assert!(can_win_auto(seed, preset, Some(upper)));
                    assert!(!can_win_auto(seed, preset, Some(upper.next_up())));
                    assert!(can_win_auto(seed, preset, None));
                    assert!(!can_win_auto(
                        Candidate {
                            boundary_valid: false,
                            ..seed
                        },
                        preset,
                        Some(-0.2)
                    ));
                    for stability in [0., 0.125, 0.4, 0.999999999999, 1.] {
                        let after = Candidate {
                            confidence: clamp(c * 0.88 + 0.12 * stability, 0., 1.),
                            ..seed
                        };
                        let floor = auto_selection_score(after, preset);
                        assert!(can_win_auto(seed, preset, Some(floor)));
                    }
                }
            }
        }
    }

    #[test]
    fn auto_with_witness_selects_same_diagnostics_as_every_family_scored() {
        let (image, _) = half_frame_strip();
        let mut saw_omission = false;
        for presets in [PERFORATED_FAMILIES.as_slice(), AUTO_FAMILIES.as_slice()] {
            let group: Vec<_> = presets.iter().map(|name| format_preset(name)).collect();
            let brute = detect_formats(&PhotoContext::new(&image, false), 2., &group);
            let quick = detect_group(&PhotoContext::new(&image, true), 2., &group, true);
            saw_omission |= brute
                .iter()
                .zip(&quick)
                .any(|(before, after)| before.is_some() && after.is_none());
            assert_eq!(
                format!("{:?}", select_family(brute, &group)),
                format!("{:?}", select_family(quick, &group))
            );
        }
        if !trace_enabled() {
            assert!(saw_omission, "expected a certified losing retry");
        }
    }

    #[test]
    fn auto_keeps_half_frame_on_perforated_film() {
        let (image, truth) = half_frame_strip();
        assert!(
            !detect_perforation_bands(&image).is_empty(),
            "perforations expected"
        );
        let evaluation = detect_auto_evaluation(&image, 2.0).expect("a frame");
        let best = evaluation.best;
        assert!(best.boundary_valid && best.confidence >= 0.65, "{best:?}");
        for (found, expected) in [
            (best.left, truth.0),
            (best.top, truth.1),
            (best.right, truth.2),
            (best.bottom, truth.3),
        ] {
            assert!(
                found.abs_diff(expected) <= 6,
                "edge {found} vs {expected}: {best:?}"
            );
        }
    }
}
