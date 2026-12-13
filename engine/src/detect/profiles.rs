const MAX_WORKING_DIMENSION: usize = 1200;
const ASPECT_REPAIR_TOLERANCE: f64 = 0.035;
const MAX_DIAGNOSTIC_CANDIDATES: usize = 5;
const EXPENSIVE_CANDIDATE_LIMIT: usize = 100;

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DetectSettings {
    pub format: String,
    pub target: String,
    #[serde(default)]
    pub inset_percent: Option<f64>,
    #[serde(default)]
    pub inset_mode: Option<String>,
    #[serde(default)]
    pub inset_pixels: Option<f64>,
    #[serde(default = "default_mask_safety")]
    pub mask_safety: String,
    #[serde(default = "default_aspect_lock")]
    pub aspect_lock: bool,
    pub min_confidence: f64,
    pub max_rotation_degrees: f64,
    pub debug_path: Option<PathBuf>,
    #[serde(default)]
    pub save_candidates: bool,
    #[serde(default)]
    pub stabilize_roll: bool,
    #[serde(default)]
    pub progress_path: Option<PathBuf>,
    /// Internal only. Idle workers can help with the remaining scans,
    /// including the end of a full batch.
    #[serde(skip)]
    pub parallel_within_photo: bool,
}

fn default_mask_safety() -> String {
    "minimal".to_string()
}

fn default_aspect_lock() -> bool {
    true
}


#[derive(Debug, Clone, Copy, PartialEq)]
struct FormatPreset {
    ratios: &'static [f64],
    area: f64,
}

fn format_preset(format: &str) -> FormatPreset {
    match format {
        "35mm" => FormatPreset {
            ratios: &[1.5, 2.0 / 3.0],
            area: 0.43,
        },
        "half_frame" => FormatPreset {
            ratios: &[0.75, 4.0 / 3.0, 0.60],
            area: 0.40,
        },
        "6x4.5" => FormatPreset {
            ratios: &[4.0 / 3.0, 3.0 / 4.0],
            area: 0.52,
        },
        "6x6" => FormatPreset {
            ratios: &[1.0],
            area: 0.40,
        },
        "6x7" => FormatPreset {
            ratios: &[70.0 / 56.0, 56.0 / 70.0],
            area: 0.55,
        },
        "6x8" => FormatPreset {ratios: &[76.0 / 56.0, 56.0 / 76.0], area: 0.55},
        "6x9" => FormatPreset {
            ratios: &[1.5, 2.0 / 3.0],
            area: 0.55,
        },
        // Panoramic gates. Kept out of Auto so the Auto ratio prior stays unchanged.
        "65x24" => FormatPreset {
            ratios: &[65.0 / 24.0, 24.0 / 65.0],
            area: 0.40,
        },
        "6x12" => FormatPreset {
            ratios: &[112.0 / 56.0, 56.0 / 112.0],
            area: 0.45,
        },
        "6x17" => FormatPreset {
            ratios: &[168.0 / 56.0, 56.0 / 168.0],
            area: 0.40,
        },
        _ => FormatPreset {
            ratios: &[
                1.5,
                2.0 / 3.0,
                1.0,
                4.0 / 3.0,
                3.0 / 4.0,
                70.0 / 56.0,
                56.0 / 70.0,
                76.0 / 56.0,
                56.0 / 76.0,
            ],
            area: 0.50,
        },
    }
}

/// Percent of the frame's size to move each crop edge by: positive moves it
/// inward, negative leaves a margin outside the frame.
///
/// `insetPercent` is the plugin's inside-crop setting and is sent with every
/// target. It applies to the tight target only; a border target keeps its own
/// outward margin.
fn target_inset_percent(settings: &DetectSettings) -> f64 {
    if settings.target == "inside_image" {
        if let Some(inset_percent) = settings.inset_percent {
            return inset_percent;
        }
        return match settings.mask_safety.as_str() {
            "nlp_safe" => 2.0,
            "aggressive" => 3.0,
            _ => 1.0,
        };
    }
    match settings.target.as_str() {
        "thin_border" => -0.75,
        "rebate" => -4.0,
        "sprockets" => -8.0,
        _ => 1.0,
    }
}

fn aspect_repair_max_percent(settings: &DetectSettings) -> f64 {
    match settings.mask_safety.as_str() {
        "aggressive" => 12.0,
        "minimal" => 6.0,
        _ => 8.0,
    }
}

#[cfg(test)]
mod target_inset_tests {
    use super::*;

    fn settings(target: &str, mask_safety: &str, inset_percent: Option<f64>) -> DetectSettings {
        DetectSettings {
            format: "35mm".to_string(),
            target: target.to_string(),
            inset_percent,
            inset_mode: Some("percent".to_string()),
            inset_pixels: Some(30.0),
            mask_safety: mask_safety.to_string(),
            aspect_lock: false,
            min_confidence: 0.65,
            max_rotation_degrees: 0.0,
            debug_path: None,
            save_candidates: false,
            stabilize_roll: false,
            progress_path: None,
            parallel_within_photo: false,
        }
    }

    /// The plugin sends its inside-crop percent with every target. A border
    /// target adds a margin outside the frame, so that percent must not apply.
    #[test]
    fn border_targets_ignore_the_inside_crop_percent() {
        assert_eq!(target_inset_percent(&settings("thin_border", "nlp_safe", Some(2.0))), -0.75);
        assert_eq!(target_inset_percent(&settings("rebate", "nlp_safe", Some(5.0))), -4.0);
        assert_eq!(target_inset_percent(&settings("sprockets", "minimal", Some(1.0))), -8.0);
    }

    #[test]
    fn tight_target_uses_the_inside_crop_percent() {
        assert_eq!(target_inset_percent(&settings("inside_image", "nlp_safe", Some(2.5))), 2.5);
        assert_eq!(target_inset_percent(&settings("inside_image", "nlp_safe", None)), 2.0);
        assert_eq!(target_inset_percent(&settings("inside_image", "aggressive", None)), 3.0);
        assert_eq!(target_inset_percent(&settings("inside_image", "minimal", None)), 1.0);
    }
}
