mod debug_overlay;
mod detect;
mod follow;
mod geometry;
mod progress;

use anyhow::{Context, Result};
use detect::{detect_crop, AspectRepair, DetectSettings, MaskCleanup};
use geometry::Candidate;
use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use std::{
    any::Any,
    env, fs,
    panic::{self, AssertUnwindSafe},
    path::PathBuf,
    process::ExitCode,
    sync::Mutex,
};

/// Reported in diagnostics; Cargo.toml is the single Rust-side version source.
const ENGINE_VERSION: &str = concat!("rust-v", env!("CARGO_PKG_VERSION"));

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Manifest {
    version: u32,
    settings: DetectSettings,
    photos: Vec<ManifestPhoto>,
}

#[derive(Debug, Deserialize)]
struct ManifestPhoto {
    id: String,
    path: PathBuf,
}

#[derive(Debug, Serialize)]
struct EngineResponse {
    version: u32,
    results: Vec<PhotoResult>,
}

#[derive(Debug, Clone, Copy, Serialize)]
#[serde(rename_all = "camelCase")]
struct CropResult {
    left: f64,
    top: f64,
    right: f64,
    bottom: f64,
    angle_degrees: f64,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct PhotoResult {
    id: String,
    status: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    confidence: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    crop: Option<CropResult>,
    #[serde(skip_serializing_if = "Option::is_none")]
    reason: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    reason_code: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    diagnostics: Option<Diagnostics>,
    #[serde(skip_serializing_if = "Option::is_none")]
    candidates: Option<Vec<CandidateDiagnostics>>,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct Diagnostics {
    engine_version: String,
    format: String,
    target: String,
    mask_safety: String,
    candidate_count: usize,
    evaluated_angle_count: usize,
    scores: ScoreDiagnostics,
    #[serde(skip_serializing_if = "Option::is_none")]
    mask_cleanup: Option<MaskCleanup>,
    #[serde(skip_serializing_if = "Option::is_none")]
    aspect_repair: Option<AspectRepair>,
    #[serde(skip_serializing_if = "Option::is_none")]
    roll: Option<RollDiagnostics>,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct ScoreDiagnostics {
    edge: f64,
    aspect: f64,
    area: f64,
    center: f64,
    symmetry: f64,
    texture: f64,
    inside_outside_contrast: f64,
    edge_support: f64,
    edge_continuity: f64,
    stability: f64,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct CandidateDiagnostics {
    left: f64,
    top: f64,
    right: f64,
    bottom: f64,
    angle_degrees: f64,
    confidence: f64,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct RollDiagnostics {
    distance_from_median: f64,
}

// The Windows plugin waits for this process in another Lightroom task.
// Only this invocation observes its run's marker, even during a long
// detection or while blocked waiting for the next preview.
fn watch_cancel(path: PathBuf) -> Result<()> {
    let check = move || {
        if path.is_file() {
            std::process::exit(130);
        }
    };
    check();
    std::thread::Builder::new().spawn(move || loop {
        std::thread::sleep(std::time::Duration::from_millis(50));
        check();
    })?;
    Ok(())
}

fn main() -> Result<ExitCode> {
    install_panic_hook();
    let mut args = env::args().skip(1).peekable();
    let path = args.next().context("usage: rollprep-engine <manifest.json>")?;
    let follow = if args.next_if(|arg| arg == "--follow").is_some() {
        Some(args.next().context("expected preview count")?.parse()?)
    } else {
        None
    };
    if args.next_if(|arg| arg == "--cancel-file").is_some() {
        watch_cancel(args.next().context("expected cancellation path")?.into())?;
    }
    let (settings, mut results) = if let Some(count) = follow {
        match follow::process(&path, count) {
            Ok(batch) => batch,
            Err(error) => return follow::failure(error),
        }
    } else {
        let raw = fs::read_to_string(&path)
            .with_context(|| format!("failed to read manifest: {path}"))?;
        let manifest: Manifest = serde_json::from_str(&raw).context("invalid manifest JSON")?;
        if manifest.version != 1 {
            anyhow::bail!("unsupported manifest version: {}", manifest.version);
        }
        let settings = manifest.settings;
        let progress = settings.progress_path.as_deref();
        progress::write(progress, 0, manifest.photos.len(), "Starting detection");
        let results = process_batch(manifest.photos, &settings, progress, process_photo);
        (settings, results)
    };

    let total = results.len();
    let progress_path = settings.progress_path;
    if settings.stabilize_roll {
        progress::write(
            progress_path.as_deref(),
            total,
            total,
            "Stabilizing similar scans",
        );
        stabilize_roll(&mut results);
    }
    progress::write(progress_path.as_deref(), total, total, "Detection complete");

    let response = EngineResponse {
        version: 1,
        results,
    };
    println!("{}", serde_json::to_string(&response)?);
    Ok(ExitCode::SUCCESS)
}

fn process_batch<F>(
    photos: Vec<ManifestPhoto>,
    settings: &DetectSettings,
    progress_path: Option<&std::path::Path>,
    process: F,
) -> Vec<PhotoResult>
where
    F: Fn(ManifestPhoto, &DetectSettings) -> PhotoResult + Sync,
{
    let total = photos.len();
    process_group(photos, settings, progress_path, 0, total, process)
}

fn process_group<F>(
    photos: Vec<ManifestPhoto>,
    settings: &DetectSettings,
    progress_path: Option<&std::path::Path>,
    previous: usize,
    total: usize,
    process: F,
) -> Vec<PhotoResult>
where
    F: Fn(ManifestPhoto, &DetectSettings) -> PhotoResult + Sync,
{
    let completed = Mutex::new(previous);
    // Keep individual scans stealable first. Once all are in progress,
    // idle workers can take turns and refinements from the slowest scans.
    // Nested work stays in the same bounded Rayon pool.
    let mut settings = settings.clone();
    settings.parallel_within_photo = rayon::current_num_threads() > 1;
    let mut results: Vec<(usize, PhotoResult)> = photos
        .into_par_iter()
        .enumerate()
        .with_max_len(1)
        .map(|(index, photo)| {
            let result = process_isolated(photo, &settings, &process);
            // Counting and writing under one lock keeps the reported count
            // rising, and stops two threads writing the progress file at
            // once: they share one temporary file, so a late writer could
            // otherwise leave an older count behind.
            {
                let mut done = completed.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
                *done += 1;
                let done = *done;
                progress::write(
                    progress_path,
                    done,
                    total,
                    &format!("Detecting film frame {done} of {total}"),
                );
            }
            (index, result)
        })
        .collect();

    results.sort_by_key(|(index, _)| *index);
    results.into_iter().map(|(_, r)| r).collect()
}

/// Runs one photo, converting a panic into a per-photo `engine_error` entry so
/// a single bad frame cannot abort the batch (matches the Python engine, which
/// catches per-photo exceptions in `rollprep/main.py`).
fn process_isolated<F>(photo: ManifestPhoto, settings: &DetectSettings, process: &F) -> PhotoResult
where
    F: Fn(ManifestPhoto, &DetectSettings) -> PhotoResult,
{
    let id = photo.id.clone();
    match panic::catch_unwind(AssertUnwindSafe(|| process(photo, settings))) {
        Ok(result) => result,
        Err(payload) => failed_result(
            id,
            format!("Internal engine error: {}", panic_message(payload.as_ref())),
            "engine_error",
        ),
    }
}

fn panic_message(payload: &(dyn Any + Send)) -> &str {
    payload
        .downcast_ref::<&str>()
        .copied()
        .or_else(|| payload.downcast_ref::<String>().map(String::as_str))
        .unwrap_or("panic with non-string payload")
}

/// Replace the default panic output with one concise stderr line per panic.
/// The photo still gets a structured error entry in the JSON response; set
/// RUST_BACKTRACE to get the full default report instead.
fn install_panic_hook() {
    if env::var_os("RUST_BACKTRACE").is_some() {
        return;
    }
    panic::set_hook(Box::new(|info| {
        let location = info
            .location()
            .map(|loc| format!("{}:{}", loc.file(), loc.line()))
            .unwrap_or_else(|| "unknown location".to_string());
        eprintln!(
            "rollprep-engine: internal panic at {location}: {}",
            panic_message(info.payload())
        );
    }));
}

fn process_photo(photo: ManifestPhoto, settings: &DetectSettings) -> PhotoResult {
    let detection = if photo.path.exists() {
        detect_crop(&photo.path, &photo.id, settings)
    } else {
        Err(anyhow::anyhow!("Preview image does not exist"))
    };
    match detection {
        Ok(detected) if detected.confidence >= settings.min_confidence && detected.candidate.is_some_and(|c| c.boundary_valid) => {
            let (diagnostics, candidates) = diagnostic_payload(&detected, settings);
            PhotoResult {
                id: photo.id,
                status: "ok".to_string(),
                confidence: Some(round4(detected.confidence)),
                crop: Some(CropResult {
                    left: round6(detected.crop.left),
                    top: round6(detected.crop.top),
                    right: round6(detected.crop.right),
                    bottom: round6(detected.crop.bottom),
                    angle_degrees: round6(detected.crop.angle_degrees),
                }),
                reason: None,
                reason_code: None,
                diagnostics,
                candidates,
            }
        }
        Ok(detected) => {
            let (diagnostics, candidates) = diagnostic_payload(&detected, settings);
            PhotoResult {
                id: photo.id,
                status: "skipped".to_string(),
                confidence: Some(round4(detected.confidence)),
                crop: None,
                reason: Some(detected.reason),
                reason_code: Some(detected.reason_code),
                diagnostics,
                candidates,
            }
        }
        Err(err) => {
            let reason_code = if photo.path.exists() {
                "engine_error"
            } else {
                "preview_missing"
            };
            failed_result(photo.id, format!("{err:#}"), reason_code)
        }
    }
}

fn failed_result(id: String, reason: String, reason_code: &str) -> PhotoResult {
    PhotoResult {
        id,
        status: "failed".to_string(),
        confidence: None,
        crop: None,
        reason: Some(reason),
        reason_code: Some(reason_code.to_string()),
        diagnostics: None,
        candidates: None,
    }
}

fn round4(value: f64) -> f64 {
    (value * 10_000.0).round() / 10_000.0
}

fn round6(value: f64) -> f64 {
    (value * 1_000_000.0).round() / 1_000_000.0
}

fn diagnostic_payload(
    detected: &detect::DetectedCrop,
    settings: &DetectSettings,
) -> (Option<Diagnostics>, Option<Vec<CandidateDiagnostics>>) {
    if !settings.save_candidates {
        return (None, None);
    }

    let Some(candidate) = detected.candidate else {
        return (None, None);
    };

    (
        Some(diagnostics_for_candidate(
            candidate,
            settings,
            detected.candidate_count,
            detected.evaluated_angle_count,
            detected.mask_cleanup.clone(),
            detected.aspect_repair.clone(),
        )),
        Some(
            detected
                .candidates
                .iter()
                .map(|candidate| {
                    candidate_diagnostics(*candidate, detected.image_width, detected.image_height)
                })
                .collect(),
        ),
    )
}

fn diagnostics_for_candidate(
    candidate: Candidate,
    settings: &DetectSettings,
    candidate_count: usize,
    evaluated_angle_count: usize,
    mask_cleanup: Option<MaskCleanup>,
    aspect_repair: Option<AspectRepair>,
) -> Diagnostics {
    Diagnostics {
        engine_version: ENGINE_VERSION.to_string(),
        format: settings.format.clone(),
        target: settings.target.clone(),
        mask_safety: settings.mask_safety.clone(),
        candidate_count,
        evaluated_angle_count,
        scores: ScoreDiagnostics {
            edge: round4(candidate.edge_score),
            aspect: round4(candidate.aspect_score),
            area: round4(candidate.area_score),
            center: round4(candidate.center_score),
            symmetry: round4(candidate.symmetry_score),
            texture: round4(candidate.texture_score),
            inside_outside_contrast: round4(candidate.inside_outside_score),
            edge_support: round4(candidate.edge_support_score),
            edge_continuity: round4(candidate.edge_continuity_score),
            stability: round4(candidate.stability_score),
        },
        mask_cleanup,
        aspect_repair,
        roll: None,
    }
}

fn candidate_diagnostics(
    candidate: Candidate,
    width: usize,
    height: usize,
) -> CandidateDiagnostics {
    CandidateDiagnostics {
        left: round6(candidate.left as f64 / width as f64),
        top: round6(candidate.top as f64 / height as f64),
        right: round6(candidate.right as f64 / width as f64),
        bottom: round6(candidate.bottom as f64 / height as f64),
        angle_degrees: round6(candidate.angle_degrees),
        confidence: round4(candidate.confidence),
    }
}

include!("roll.rs");

#[cfg(test)]
mod batch_tests {
    use super::*;

    fn test_settings() -> DetectSettings {
        serde_json::from_str(
            r#"{"format":"auto","target":"inside_image","minConfidence":0.5,"maxRotationDegrees":0.0,"debugPath":null}"#,
        )
        .expect("test settings")
    }

    fn ok_result(id: String) -> PhotoResult {
        PhotoResult {
            id,
            status: "ok".to_string(),
            confidence: Some(0.9),
            crop: Some(CropResult {
                left: 0.1,
                top: 0.1,
                right: 0.9,
                bottom: 0.9,
                angle_degrees: 0.0,
            }),
            reason: None,
            reason_code: None,
            diagnostics: None,
            candidates: None,
        }
    }

    fn test_candidate() -> Candidate {
        Candidate {
            left: 10,
            top: 10,
            right: 90,
            bottom: 60,
            angle_degrees: 0.0,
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
        }
    }

    #[test]
    fn engine_version_is_derived_from_cargo_package_version() {
        assert_eq!(ENGINE_VERSION, concat!("rust-v", env!("CARGO_PKG_VERSION")));
        let diagnostics =
            diagnostics_for_candidate(test_candidate(), &test_settings(), 2, 1, None, None);
        assert_eq!(diagnostics.engine_version, ENGINE_VERSION);
    }

    #[test]
    fn decode_failure_reason_keeps_cause_chain() {
        let dir = env::temp_dir().join(format!("rollprep-engine-test-{}", std::process::id()));
        fs::create_dir_all(&dir).expect("temp dir");
        let path = dir.join("corrupt.bmp");
        fs::write(&path, b"BM this is not a bitmap").expect("write corrupt file");

        let result = process_photo(
            ManifestPhoto {
                id: "corrupt".to_string(),
                path: path.clone(),
            },
            &test_settings(),
        );
        let _ = fs::remove_dir_all(&dir);

        assert_eq!(result.status, "failed");
        assert_eq!(result.reason_code.as_deref(), Some("engine_error"));
        let reason = result.reason.unwrap_or_default();
        let context = format!("failed to decode image: {}", path.display());
        assert!(
            reason.starts_with(&format!("{context}: ")) && reason.len() > context.len() + 2,
            "reason should include the decoder cause after the context: {reason}"
        );
    }

    #[test]
    fn idle_workers_can_help_finish_a_full_batch_in_input_order() {
        for workers in [1, 3] {
            let pool = rayon::ThreadPoolBuilder::new()
                .num_threads(workers)
                .build()
                .unwrap();
            let photos = (0..11)
                .map(|id| ManifestPhoto {
                    id: id.to_string(),
                    path: PathBuf::from("scan.jpg"),
                })
                .collect();
            let results = pool.install(|| {
                process_batch(photos, &test_settings(), None, |photo, settings| {
                    if settings.parallel_within_photo != (workers > 1) {
                        return failed_result(photo.id, "worker mismatch".to_owned(), "test");
                    }
                    ok_result(photo.id)
                })
            });
            for (id, result) in results.iter().enumerate() {
                assert_eq!(result.status, "ok");
                assert_eq!(result.id, id.to_string());
            }
        }
    }

    /// Photos finish on several threads at once. The progress file must
    /// still hold whole JSON and end on the full count.
    #[test]
    fn progress_ends_on_the_full_count() {
        let dir = std::env::temp_dir().join(format!("rollprep-progress-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("progress.json");
        for _ in 0..20 {
            let photos: Vec<ManifestPhoto> = (0..300)
                .map(|index| ManifestPhoto {
                    id: format!("p{index}"),
                    path: PathBuf::from("p.jpg"),
                })
                .collect();
            let results =
                process_batch(photos, &test_settings(), Some(&path), |photo, _settings| ok_result(photo.id));
            assert_eq!(results.len(), 300);
            let written: serde_json::Value =
                serde_json::from_str(&fs::read_to_string(&path).unwrap()).expect("whole JSON");
            assert_eq!(written["completed"], 300);
            assert_eq!(written["total"], 300);
        }
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn panicking_photo_becomes_engine_error_while_sibling_succeeds() {
        let photos = vec![
            ManifestPhoto {
                id: "good".to_string(),
                path: PathBuf::from("good.jpg"),
            },
            ManifestPhoto {
                id: "boom".to_string(),
                path: PathBuf::from("boom.jpg"),
            },
        ];
        let results = process_batch(photos, &test_settings(), None, |photo, _settings| {
            if photo.id == "boom" {
                panic!("synthetic detector panic");
            }
            ok_result(photo.id)
        });

        assert_eq!(results.len(), 2);
        assert_eq!(results[0].id, "good");
        assert_eq!(results[0].status, "ok");
        assert_eq!(results[1].id, "boom");
        assert_eq!(results[1].status, "failed");
        assert_eq!(results[1].reason_code.as_deref(), Some("engine_error"));
        assert!(results[1].confidence.is_none());
        assert!(results[1].crop.is_none());
        let reason = results[1].reason.as_deref().unwrap_or_default();
        assert!(
            reason.contains("synthetic detector panic"),
            "panic message should be kept in the reason: {reason}"
        );

        let json = serde_json::to_value(&results[1]).expect("serialize");
        let mut keys: Vec<&str> = json.as_object().unwrap().keys().map(String::as_str).collect();
        keys.sort_unstable();
        assert_eq!(keys, ["id", "reason", "reasonCode", "status"]);
    }
}
