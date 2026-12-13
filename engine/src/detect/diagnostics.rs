#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MaskCleanup {
    pub mask_safety: String,
    pub edges: Vec<String>,
    pub extra_pixels: EdgePixels,
    pub extra_normalized: EdgeNormalized,
    pub max_extra_pixels: MaxExtraPixels,
}

#[derive(Debug, Clone, Copy, Serialize)]
pub struct EdgePixels {
    pub left: usize,
    pub top: usize,
    pub right: usize,
    pub bottom: usize,
}

#[derive(Debug, Clone, Copy, Serialize)]
pub struct EdgeNormalized {
    pub left: f64,
    pub top: f64,
    pub right: f64,
    pub bottom: f64,
}

#[derive(Debug, Clone, Copy, Serialize)]
pub struct MaxExtraPixels {
    pub x: usize,
    pub y: usize,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AspectRepair {
    pub enabled: bool,
    pub format: String,
    pub expected_ratio: Option<f64>,
    pub before_ratio: f64,
    pub after_ratio: f64,
    pub repaired_edges: Vec<String>,
    pub strategy: String,
    pub reason: String,
}


#[derive(Debug)]
pub struct DetectedCrop {
    pub confidence: f64,
    pub crop: NormalizedCrop,
    pub reason: String,
    /// Stable machine-readable counterpart of `reason`; additive to the
    /// version 1 contract. Empty for accepted crops.
    pub reason_code: String,
    pub candidate: Option<Candidate>,
    pub candidates: Vec<Candidate>,
    pub candidate_count: usize,
    pub evaluated_angle_count: usize,
    pub image_width: usize,
    pub image_height: usize,
    pub mask_cleanup: Option<MaskCleanup>,
    pub aspect_repair: Option<AspectRepair>,
}
