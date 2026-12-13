//! Follow the plugin's append-only, line-framed v1 manifest. Each group uses
//! the normal batch detector and its single Rayon pool. No worker waits for
//! Lightroom and no per-group stabilization can change the final roll.
use crate::{
    process_group, process_photo, progress, DetectSettings, Manifest, ManifestPhoto, PhotoResult,
};
use anyhow::{ensure, Context, Result};
use std::{
    fs::File,
    io::{BufRead, BufReader},
    process::ExitCode,
    thread,
    time::{Duration, Instant},
};

// If Lightroom disappears during an export, do not leave a reader behind.
// A very slow export can still be processed as a normal batch once complete.
const MAX_IDLE: Duration = Duration::from_secs(120);

#[derive(Debug)]
struct PublisherIdle;

impl std::fmt::Display for PublisherIdle {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("timed out waiting for previews")
    }
}

impl std::error::Error for PublisherIdle {}

/// Only an idle publisher is retryable after detection has begun. This
/// matches FOLLOW_IDLE_STATUS in EngineRunner.lua regardless of when the
/// shell publishes the exit code relative to the final manifest write.
pub(super) fn failure(error: anyhow::Error) -> Result<ExitCode> {
    if !error.is::<PublisherIdle>() {
        return Err(error);
    }
    eprintln!("{error}");
    Ok(ExitCode::from(75))
}

pub(super) fn process(path: &str, expected: usize) -> Result<(DetectSettings, Vec<PhotoResult>)> {
    let mut reader = BufReader::new(File::open(path)?);
    let mut line = Vec::new();
    // Lua closes the header and first photo before launching us.
    reader.read_until(b'\n', &mut line)?;
    ensure!(line.ends_with(b",\"photos\":[\n"), "invalid preview header");
    line.extend_from_slice(b"]}");
    let header: Manifest = serde_json::from_slice(&line).context("invalid preview settings")?;
    ensure!(
        header.version == 1,
        "unsupported manifest version: {}",
        header.version
    );
    line.clear();

    let settings = header.settings;
    let progress = settings.progress_path.as_deref();
    progress::write(progress, 0, expected, "Starting detection");
    let mut results = Vec::new();
    loop {
        let previous = results.len();
        let (photos, finished) = ready(&mut reader, &mut line, previous, expected, MAX_IDLE)?;
        if !photos.is_empty() {
            // Failed renders have no manifest entries. The exact count is
            // available only after the closing record.
            let total = if finished {
                previous + photos.len()
            } else {
                expected
            };
            results.extend(process_group(
                photos,
                &settings,
                progress,
                previous,
                total,
                process_photo,
            ));
        }
        if finished {
            return Ok((settings, results));
        }
    }
}

fn ready(
    reader: &mut impl BufRead,
    line: &mut Vec<u8>,
    previous: usize,
    expected: usize,
    timeout: Duration,
) -> Result<(Vec<ManifestPhoto>, bool)> {
    let mut photos = Vec::new();
    let idle = Instant::now();
    let mut delay = Duration::from_millis(2);
    loop {
        // Keep the bytes of a short write across EOF, including a split
        // UTF-8 character. Only a newline publishes a complete record.
        reader.read_until(b'\n', line)?;
        if line.last() != Some(&b'\n') {
            if !photos.is_empty() {
                return Ok((photos, false));
            }
            ensure!(idle.elapsed() < timeout, PublisherIdle);
            thread::sleep(delay);
            delay = (delay * 2).min(Duration::from_millis(16));
            continue;
        }
        line.pop();
        if line == b"]}" {
            ensure!(
                reader.fill_buf()?.is_empty(),
                "unexpected data after preview list"
            );
            return Ok((photos, true));
        }
        let count = previous + photos.len();
        ensure!(count < expected, "too many preview records");
        let entry = if count == 0 {
            line.as_slice()
        } else {
            line.strip_prefix(b",")
                .context("missing preview separator")?
        };
        photos.push(serde_json::from_slice(entry).context("invalid preview entry")?);
        line.clear();
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn publisher_disappearing_mid_record_does_not_hang_or_publish() {
        let mut bytes = &b"{\"id\":\"1\"}"[..];
        let error =
            super::ready(&mut bytes, &mut Vec::new(), 0, 1, std::time::Duration::ZERO).unwrap_err();
        assert!(error.to_string().contains("timed out"));
        assert_eq!(
            super::failure(error).unwrap(),
            std::process::ExitCode::from(75)
        );
        assert!(super::failure(anyhow::anyhow!("malformed preview")).is_err());
    }
}
