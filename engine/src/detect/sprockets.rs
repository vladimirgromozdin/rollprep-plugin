/// A row (or column) of film perforations found in the working image.
///
/// `start..=end` is the band of lines crossed by the holes, `pitch` the hole
/// spacing in working pixels. Horizontal bands (`vertical == false`) index
/// rows and run along x; vertical bands index columns and run along y.
#[derive(Debug, Clone, Copy)]
pub struct PerforationBand {
    pub vertical: bool,
    pub start: usize,
    pub end: usize,
    pub pitch: f64,
}

impl PerforationBand {
    pub fn center(&self) -> f64 {
        (self.start + self.end) as f64 / 2.0
    }

    pub fn thickness(&self) -> usize {
        self.end - self.start + 1
    }
}

/// Maximal runs of `true` as (start, length).
fn bright_runs(bright: &[bool]) -> Vec<(usize, usize)> {
    let mut runs = Vec::new();
    let mut index = 0;
    while index < bright.len() {
        if bright[index] {
            let start = index;
            while index < bright.len() && bright[index] {
                index += 1;
            }
            runs.push((start, index - start));
        } else {
            index += 1;
        }
    }
    runs
}

/// Periodic bright runs along one line: (pitch, hole length) when the line
/// crosses a row of perforations.
fn line_perforation_pitch(bright: &[bool]) -> Option<(f64, f64)> {
    let length = bright.len();
    if length < 32 {
        return None;
    }
    let lit = bright.iter().filter(|b| **b).count() as f64 / length as f64;
    if !(0.10..=0.80).contains(&lit) {
        return None;
    }
    let runs = bright_runs(bright);
    if runs.len() < 5 {
        return None;
    }
    let mut lengths = runs.iter().map(|r| r.1 as f64).collect::<Vec<_>>();
    lengths.sort_by(|a, b| a.total_cmp(b));
    let typical = lengths[lengths.len() / 2];
    // Drop dust and tiny highlights; keep runs comparable to the typical hole.
    let holes = runs
        .iter()
        .filter(|r| r.1 as f64 >= typical * 0.5 && r.1 as f64 <= typical * 1.8)
        .copied()
        .collect::<Vec<_>>();
    if holes.len() < 5 {
        return None;
    }
    let periods = holes
        .windows(2)
        .map(|w| (w[1].0 - w[0].0) as f64)
        .collect::<Vec<_>>();
    let mut sorted = periods.clone();
    sorted.sort_by(|a, b| a.total_cmp(b));
    let pitch = sorted[sorted.len() / 2];
    // A 36mm frame spans 7.6 pitches, so a usable frame needs a coarse pitch.
    if pitch < (length as f64 * 0.03).max(12.0) || pitch > length as f64 / 4.0 {
        return None;
    }
    // Every spacing must be a whole number of pitches (a hidden hole is fine).
    let regular = periods.iter().all(|p| {
        let multiple = (p / pitch).round().max(1.0);
        multiple <= 2.0 && ((p / pitch) - multiple).abs() <= 0.18
    });
    let hole = typical;
    if !regular || hole < pitch * 0.25 || hole > pitch * 0.80 {
        return None;
    }
    Some((pitch, hole))
}

// Keep each line contiguous so overlapping windows can sum bright flags
// directly, even when the film runs vertically.
fn bright_pixels(image: &WorkingImage, threshold: f64, vertical: bool) -> Vec<u8> {
    if !vertical {
        return image
            .luma
            .iter()
            .map(|&v| u8::from(v >= threshold))
            .collect();
    }
    let mut flags = vec![0; image.luma.len()];
    for (y, row) in image.luma.chunks_exact(image.width).enumerate() {
        for (x, &value) in row.iter().enumerate() {
            flags[x * image.height + y] = u8::from(value >= threshold);
        }
    }
    flags
}

/// Rows and columns of 35mm-style perforations: periodic bright holes seen
/// across a band of consecutive lines. Lines are pooled over small windows so
/// a tilted strip, or holes half hidden by a holder edge, still line up.
/// Nothing is reported for images without holes.
fn detect_perforation_bands(image: &WorkingImage) -> Vec<PerforationBand> {
    let threshold = clamp(percentile(&image.luma, 0.999) - 0.06, 0.70, 0.90);
    let mut bands: Vec<PerforationBand> = Vec::new();
    for vertical in [false, true] {
        let (lines, length) = if vertical {
            (image.width, image.height)
        } else {
            (image.height, image.width)
        };
        if lines == 0 || length == 0 {
            continue;
        }
        let flags = bright_pixels(image, threshold, vertical);
        // The largest window has only 28 lines.
        let mut counts = vec![0_u8; length];
        let mut found: Vec<(usize, usize, f64)> = Vec::new();
        for window in [4_usize, 8, 16, 28] {
            if window >= lines {
                continue;
            }
            let step = (window / 2).max(1);
            let mut start = 0;
            while start + window <= lines {
                counts.fill(0);
                for line in flags[start * length..(start + window) * length].chunks_exact(length) {
                    for (count, &value) in counts.iter_mut().zip(line) {
                        *count += value;
                    }
                }
                // Holes cut by a holder edge or drifting with film tilt only
                // light a few lines of each window.
                let needed = ((window / 8) as u8).max(1);
                let profile = counts.iter().map(|c| *c >= needed).collect::<Vec<_>>();
                if let Some((pitch, _)) = line_perforation_pitch(&profile) {
                    // Trim the window to the lines that actually cross the
                    // holes, so pooling does not stretch a band past them. A
                    // line counts when it lights a quarter of the pooled
                    // holes (any pixel of a tilted or half-hidden hole will
                    // do, and a tilted row crosses each line only briefly);
                    // a bright strip beside the film, such as a light table
                    // or holder cut-out, is a single run and never counts on
                    // its own.
                    let runs = bright_runs(&profile);
                    let lit = |line: usize| {
                        let hit = runs
                            .iter()
                            .filter(|(start, len)| {
                                let i = line * length + start;
                                flags[i..i + len].contains(&1)
                            })
                            .count();
                        hit >= 2 && hit * 4 >= runs.len()
                    };
                    let first = (start..start + window).find(|l| lit(*l));
                    let last = (start..start + window).rev().find(|l| lit(*l));
                    if let (Some(first), Some(last)) = (first, last) {
                        found.push((first, last, pitch));
                    }
                }
                start += step;
            }
        }
        found.sort_by_key(|f| f.0);
        for (start, end, pitch) in found {
            match bands.last_mut() {
                Some(last)
                    if last.vertical == vertical
                        && start <= last.end + 2
                        && (pitch / last.pitch - 1.0).abs() <= 0.15 =>
                {
                    last.end = last.end.max(end);
                    last.pitch = (last.pitch + pitch) / 2.0;
                }
                _ => bands.push(PerforationBand {
                    vertical,
                    start,
                    end,
                    pitch,
                }),
            }
        }
        // Holes are about 0.42 pitches tall and sit near the film edge. A
        // band that is much thinner (unless cut by the image border; a
        // holder may hide all but a sliver of each hole), much thicker, or
        // deep inside the picture is scene detail, not a row of perforations.
        bands.retain(|b| {
            if b.vertical != vertical {
                return true;
            }
            let thickness = b.thickness() as f64;
            let at_border = b.start == 0 || b.end + 1 >= lines;
            let centre = b.center() / lines as f64;
            thickness <= b.pitch
                && (at_border || thickness >= b.pitch * 0.12)
                && (centre <= 0.35 || centre >= 0.65)
        });
    }
    trace!("perforation bands (threshold {threshold:.3}): {bands:?}");
    bands
}

/// Where a 35mm exposed frame must lie between two rows of perforations.
///
/// `low..high` is the predicted frame extent along the axis perpendicular to
/// the bands (y for horizontal bands), `tolerance` the allowed error in
/// working pixels.
#[derive(Debug, Clone, Copy)]
pub struct FramePrior {
    pub vertical: bool,
    pub low: f64,
    pub high: f64,
    pub tolerance: f64,
    /// Working pixels per millimetre of film.
    pub scale: f64,
    /// Luminance of the clear film base measured between the holes and the
    /// predicted frame edges, when a few lines of it are visible.
    pub base_luma: Option<f64>,
}

impl FramePrior {
    /// Predicted position of a vouched edge (left, right, top, bottom).
    pub fn position(&self, edge: usize) -> f64 {
        if edge == 0 || edge == 2 {
            self.low
        } else {
            self.high
        }
    }

    /// Edges along the strip (left/right for horizontal film) of a vouched
    /// candidate that is wider than any 35mm gate, so at least one of them
    /// still includes rebate or the gap to the next frame.
    pub fn overlong_edges(&self, candidate: Candidate) -> [bool; 4] {
        let supports = self.supports(candidate);
        let (vouched, length) = if self.vertical {
            (supports[0] && supports[1], candidate.bottom - candidate.top)
        } else {
            (supports[2] && supports[3], candidate.right - candidate.left)
        };
        let overlong = vouched && (length as f64) > 37.5 * self.scale;
        if self.vertical {
            [false, false, overlong, overlong]
        } else {
            [overlong, overlong, false, false]
        }
    }

    /// Which candidate edges (left, right, top, bottom) this prior vouches for.
    pub fn supports(&self, candidate: Candidate) -> [bool; 4] {
        let near = |value: usize, target: f64| (value as f64 - target).abs() <= self.tolerance;
        if self.vertical {
            [near(candidate.left, self.low), near(candidate.right, self.high), false, false]
        } else {
            [false, false, near(candidate.top, self.low), near(candidate.bottom, self.high)]
        }
    }
}

/// Two parallel perforation rows with matching pitch fix the film scale:
/// hole rows are 29.02mm apart centre to centre and holes 4.75mm apart along
/// the strip, which places the exposed image between them.
/// Median luminance of two strips of lines (`a0..a1` and `b0..b1`) over the
/// middle three fifths of their length.
fn base_luminance(image: &WorkingImage, vertical: bool, a0: usize, a1: f64, b0: f64, b1: usize) -> Option<f64> {
    let (lines, length) = if vertical {
        (image.width, image.height)
    } else {
        (image.height, image.width)
    };
    let mut values = Vec::new();
    for (start, end) in [(a0, a1.floor().max(0.0) as usize), (b0.ceil().max(0.0) as usize, b1)] {
        for line in start..end.min(lines) {
            for along in (length / 5..length * 4 / 5).step_by(3) {
                values.push(if vertical { image.px(line, along) } else { image.px(along, line) });
            }
        }
    }
    if values.len() < 100 {
        return None;
    }
    values.sort_by(|a, b| a.total_cmp(b));
    Some(values[values.len() / 2])
}

fn perforation_frame_prior(image: &WorkingImage, bands: &[PerforationBand]) -> Option<FramePrior> {
    for vertical in [false, true] {
        let rows = bands.iter().filter(|b| b.vertical == vertical).collect::<Vec<_>>();
        if rows.len() != 2 {
            continue;
        }
        let (a, b) = (rows[0], rows[1]);
        if (a.pitch / b.pitch - 1.0).abs() > 0.10 {
            continue;
        }
        let distance = (b.center() - a.center()).abs();
        let scale_rows = distance / 29.02;
        let scale_pitch = (a.pitch + b.pitch) / 2.0 / 4.75;
        if (scale_rows / scale_pitch - 1.0).abs() > 0.08 {
            continue;
        }
        // Nominal geometry puts the 24mm image 2.5mm inside the hole row
        // centres; real gates expose a little more, and measured scans sit
        // about 2.0mm inside.
        let inset = 2.0 * scale_rows;
        let (first, second) = if a.center() < b.center() { (a, b) } else { (b, a) };
        let low = first.center() + inset;
        let high = second.center() - inset;
        // The strip between each hole row and the frame edge is unexposed
        // film base; its luminance tells clear rebate from pale picture.
        let base_luma = base_luminance(image, vertical, first.end + 2, low - 1.0, high + 1.0, second.start.saturating_sub(2));
        trace!("perforation prior: vertical={vertical} scale_rows={scale_rows:.2} scale_pitch={scale_pitch:.2} low={low:.1} high={high:.1} base={base_luma:?}");
        return Some(FramePrior {
            vertical,
            low,
            high,
            tolerance: (0.75 * scale_rows).max(3.0),
            scale: scale_rows,
            base_luma,
        });
    }
    None
}

/// True when a perforation band runs through the candidate rectangle, which
/// an exposed-image crop can never contain. `angle_degrees` widens the
/// margin for candidates measured on a rotated image.
fn candidate_contains_perforations(candidate: Candidate, bands: &[PerforationBand]) -> bool {
    let tilt = candidate.angle_degrees.to_radians().tan().abs();
    bands.iter().any(|band| {
        let (low, high, span) = if band.vertical {
            (candidate.left, candidate.right, candidate.bottom - candidate.top)
        } else {
            (candidate.top, candidate.bottom, candidate.right - candidate.left)
        };
        // The band was measured on the unrotated image; across the candidate
        // it drifts by half the span times the tilt. A holder edge may cut
        // the holes, so the band centre is what must lie inside.
        let margin = span as f64 / 2.0 * tilt + 2.0;
        (low as f64) + margin < band.center() && (high as f64) - margin > band.center()
    })
}

#[cfg(test)]
mod sprocket_tests {
    use super::*;

    fn film_strip(holes: bool) -> WorkingImage {
        let (width, height) = (600, 400);
        let mut luma = vec![0.45; width * height];
        for y in 0..height {
            for x in 0..width {
                let in_top = (30..52).contains(&y);
                let in_bottom = (348..370).contains(&y);
                if holes && (in_top || in_bottom) && (x % 60) < 34 {
                    luma[y * width + x] = 0.98;
                } else if y < 70 || y >= 330 {
                    luma[y * width + x] = 0.55;
                }
            }
        }
        WorkingImage { width, height, luma }
    }

    #[test]
    fn pooled_brightness_matches_each_original_pixel_in_both_orientations() {
        for (width, height) in [(1, 41), (32, 3), (77, 47), (800, 533)] {
            let image = WorkingImage {
                width,
                height,
                luma: (0..width * height)
                    .map(|i| ((i * 13 + i / 7) % 11) as f64 / 10.0)
                    .collect(),
            };
            for vertical in [false, true] {
                let mask = bright_pixels(&image, 0.9, vertical);
                for y in 0..height {
                    for x in 0..width {
                        let index = if vertical {
                            x * height + y
                        } else {
                            y * width + x
                        };
                        assert_eq!(mask[index], u8::from(image.px(x, y) >= 0.9));
                    }
                }
            }
        }
    }

    #[test]
    fn empty_axes_have_no_bands() {
        for (width, height) in [(0, 0), (0, 60), (60, 0)] {
            let image = WorkingImage {
                width,
                height,
                luma: Vec::new(),
            };
            assert!(detect_perforation_bands(&image).is_empty());
        }
    }

    #[test]
    fn finds_two_horizontal_perforation_rows() {
        let bands = detect_perforation_bands(&film_strip(true));
        let rows = bands.iter().filter(|b| !b.vertical).collect::<Vec<_>>();
        assert_eq!(rows.len(), 2, "{bands:?}");
        assert!((rows[0].pitch - 60.0).abs() < 3.0);
        assert!(rows[0].start >= 29 && rows[0].end <= 52);
    }

    #[test]
    fn plain_strip_has_no_perforations() {
        assert!(detect_perforation_bands(&film_strip(false)).is_empty());
    }
}
