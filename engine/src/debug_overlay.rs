use crate::geometry::{Candidate, NormalizedCrop};
use anyhow::Result;
use std::{fs, path::Path};

// Windows canonicalize() returns verbatim paths. Convert drive letters
// and UNC shares to file URLs before escaping the SVG attribute.
fn file_url(path: &str, windows: bool) -> String {
    let path = if windows {
        let normalized = path.replace('\\', "/");
        if let Some(share) = normalized.strip_prefix("//?/UNC/") {
            format!("//{share}")
        } else if let Some(drive) = normalized.strip_prefix("//?/") {
            format!("///{drive}")
        } else if normalized.starts_with("//") {
            normalized
        } else {
            format!("///{normalized}")
        }
    } else {
        format!("//{path}")
    };
    let mut url = String::from("file:");
    for byte in path.bytes() {
        if byte.is_ascii_alphanumeric() || b"/:-._~".contains(&byte) {
            url.push(byte as char);
        } else {
            url.push_str(&format!("%{byte:02X}"));
        }
    }
    url
}

/// A rectangle is measured on the image turned by `angle_degrees` about its
/// centre. Drawn over the unturned image, it is turned back by that angle.
fn turn(angle_degrees: f64, width: usize, height: usize) -> String {
    if angle_degrees == 0.0 {
        return String::new();
    }
    format!(
        r#" transform="rotate({:.2} {:.2} {:.2})""#,
        -angle_degrees,
        (width as f64 - 1.0) / 2.0,
        (height as f64 - 1.0) / 2.0,
    )
}

pub fn write_debug_overlay(
    debug_dir: &Path,
    photo_id: &str,
    source_path: &Path,
    width: usize,
    height: usize,
    candidate: Option<Candidate>,
    crop: Option<NormalizedCrop>,
    reason: &str,
    candidates: &[Candidate],
) -> Result<()> {
    fs::create_dir_all(debug_dir)?;

    let output = debug_dir.join(format!("{}.svg", safe_filename(photo_id)));
    let href = file_url(&source_path.canonicalize()?.to_string_lossy(), cfg!(windows));

    let raw_rect = candidate
        .map(|candidate| {
            format!(
                r##"<rect x="{}" y="{}" width="{}" height="{}" fill="none" stroke="#ff3b30" stroke-width="2" stroke-dasharray="8 6"{}/>"##,
                candidate.left,
                candidate.top,
                candidate.right - candidate.left,
                candidate.bottom - candidate.top,
                turn(candidate.angle_degrees, width, height),
            )
        })
        .unwrap_or_default();

    let candidate_rects = candidates
        .iter()
        .enumerate()
        .filter(|(_, item)| {
            let Some(selected) = candidate else {
                return true;
            };
            selected.left != item.left
                || selected.top != item.top
                || selected.right != item.right
                || selected.bottom != item.bottom
                || (selected.angle_degrees - item.angle_degrees).abs() >= 1e-9
        })
        .map(|(index, item)| {
            let opacity = if index == 0 { 0.45 } else { 0.28 };
            format!(
                r##"<rect x="{}" y="{}" width="{}" height="{}" fill="none" stroke="#0a84ff" stroke-width="2" opacity="{opacity:.2}"{}/>"##,
                item.left,
                item.top,
                item.right - item.left,
                item.bottom - item.top,
                turn(item.angle_degrees, width, height),
            )
        })
        .collect::<Vec<_>>()
        .join("\n  ");

    let crop_rect = crop
        .map(|crop| {
            let x = crop.left * width as f64;
            let y = crop.top * height as f64;
            let w = (crop.right - crop.left) * width as f64;
            let h = (crop.bottom - crop.top) * height as f64;
            let turn = turn(crop.angle_degrees, width, height);
            format!(
                r##"<rect x="{x:.2}" y="{y:.2}" width="{w:.2}" height="{h:.2}" fill="none" stroke="#00ff66" stroke-width="4"{turn}/>"##
            )
        })
        .unwrap_or_default();

    let svg = format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <image href="{href}" x="0" y="0" width="{width}" height="{height}" preserveAspectRatio="none"/>
  {candidate_rects}
  {raw_rect}
  {crop_rect}
  <rect x="12" y="12" width="760" height="56" fill="rgba(0,0,0,0.72)"/>
  <text x="24" y="48" font-family="Menlo, monospace" font-size="22" fill="#ffffff">{reason}</text>
</svg>
"##,
        href = escape_xml(&href),
        reason = escape_xml(reason),
    );

    fs::write(output, svg)?;
    Ok(())
}

fn safe_filename(value: &str) -> String {
    value
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() || ch == '-' || ch == '_' {
                ch
            } else {
                '_'
            }
        })
        .collect()
}

fn escape_xml(value: &str) -> String {
    value
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preview_link_handles_windows_canonical_paths_and_url_characters() {
        assert_eq!(
            file_url(r"\\?\C:\Sam & Lee\Print #1\café%.jpg", true),
            "file:///C:/Sam%20%26%20Lee/Print%20%231/caf%C3%A9%25.jpg"
        );
        assert_eq!(file_url(r"\\?\UNC\files\roll\p.jpg", true), "file://files/roll/p.jpg");
        assert_eq!(file_url(r"\\files\roll\p.jpg", true), "file://files/roll/p.jpg");
        assert_eq!(file_url(r"D:\temp\1.jpg", true), "file:///D:/temp/1.jpg");
        assert_eq!(file_url("/tmp/a\\b#1.jpg", false), "file:///tmp/a%5Cb%231.jpg");
    }

    fn candidate(angle_degrees: f64) -> Candidate {
        Candidate {
            left: 100,
            top: 80,
            right: 700,
            bottom: 480,
            angle_degrees,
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

    /// A rectangle is measured on the image turned by its angle. The overlay
    /// shows the unturned image, so the rectangle is drawn turned back.
    #[test]
    fn tilted_rectangles_are_drawn_tilted() {
        let dir = std::env::temp_dir().join(format!("rollprep-overlay-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let source = dir.join("photo.jpg");
        fs::write(&source, b"x").unwrap();
        let crop = NormalizedCrop { left: 0.13, top: 0.15, right: 0.87, bottom: 0.9, angle_degrees: 3.0 };
        write_debug_overlay(
            &dir,
            "tilted",
            &source,
            800,
            533,
            Some(candidate(3.0)),
            Some(crop),
            "ok",
            &[candidate(3.0), candidate(0.0), candidate(-1.5)],
        )
        .unwrap();
        let svg = fs::read_to_string(dir.join("tilted.svg")).unwrap();
        let _ = fs::remove_dir_all(&dir);

        // The chosen rectangle and the final crop, both at 3 degrees.
        assert_eq!(svg.matches(r#"transform="rotate(-3.00 399.50 266.00)""#).count(), 2, "{svg}");
        // Another candidate at -1.5 degrees; the level one has no turn.
        assert_eq!(svg.matches(r#"transform="rotate(1.50 399.50 266.00)""#).count(), 1, "{svg}");
        assert_eq!(svg.matches("transform=").count(), 3, "{svg}");
    }
}
