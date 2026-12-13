use crate::debug_overlay::write_debug_overlay;
use crate::geometry::{
    area_score_for_target, aspect_score_for_ratios, center_axis_squared, center_from_axes,
    center_score, clamp, symmetry_score, Candidate, NormalizedCrop,
};
use anyhow::{Context, Result};
use image::ImageReader;
use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};

/// Developer trace: set `ROLLPREP_TRACE=1` to print detection internals to stderr.
macro_rules! trace {
    ($($arg:tt)*) => {
        if trace_enabled() {
            eprintln!($($arg)*);
        }
    };
}

/// The environment is read once; traces sit in hot loops.
fn trace_enabled() -> bool {
    static ENABLED: OnceLock<bool> = OnceLock::new();
    *ENABLED.get_or_init(|| std::env::var_os("ROLLPREP_TRACE").is_some())
}

include!("detect/profiles.rs");
include!("detect/diagnostics.rs");
include!("detect/io.rs");
include!("detect/refinement.rs");
include!("detect/ranking.rs");
include!("detect/scoring.rs");
include!("detect/boundaries.rs");
include!("detect/corners.rs");
include!("detect/sprockets.rs");
include!("detect/squares.rs");
include!("detect/close.rs");
include!("detect/detection.rs");

#[cfg(test)]
#[path = "detect/close_tests.rs"]
mod close_gate_tests;
#[cfg(test)]
#[path = "detect/squares_tests.rs"]
mod tests_strip;
