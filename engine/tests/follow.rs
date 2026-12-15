//! Exercise the real CLI and compare every response byte to a v1 replay.
use serde_json::{json, Value};
use std::{
    fs::{self, File},
    io::Write,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, Instant},
};

const ENGINE: &str = env!("CARGO_BIN_EXE_rollprep-engine");

struct Scratch(PathBuf);
impl Scratch {
    fn new(label: &str) -> Self {
        let path = std::env::temp_dir().join(format!("rollprep-{label}-{}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
}
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn wait_for_count(engine: &mut Child, progress: &Path, expected: usize) {
    let until = Instant::now() + Duration::from_secs(30);
    loop {
        if let Some(status) = engine.try_wait().unwrap() {
            panic!("exited with {status} before receiving the closing record");
        }
        if let Ok(raw) = fs::read(progress) {
            let state: Value = serde_json::from_slice(&raw).unwrap();
            assert_eq!(state["total"], 9);
            if state["completed"] == expected {
                break;
            }
        }
        if Instant::now() > until {
            let _ = engine.kill();
            let _ = engine.wait();
            panic!("frame {expected} was never detected during rendering");
        }
        thread::sleep(Duration::from_millis(10));
    }
}

#[test]
fn cancel_only_the_owned_job_while_waiting_for_more_previews() {
    let dir = Scratch::new("cancel série & photos");
    let manifest = dir.0.join("manifest.json");
    let progress = dir.0.join("progress.json");
    let cancel = dir.0.join("response.json.cancel");
    let settings = json!({
        "format": "35mm", "target": "inside_image", "minConfidence": 0.5,
        "maxRotationDegrees": 0.0, "progressPath": progress,
    });
    let record = json!({"id":"1","path":dir.0.join("missing.jpg")});
    fs::write(
        &manifest,
        format!("{{\"version\":1,\"settings\":{settings},\"photos\":[\n{record}\n"),
    )
    .unwrap();
    let mut engine = Command::new(ENGINE)
        .arg(&manifest)
        .args(["--follow", "9", "--cancel-file"])
        .arg(&cancel)
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    wait_for_count(&mut engine, &progress, 1);
    fs::write(dir.0.join("another-job.cancel"), b"").unwrap();
    thread::sleep(Duration::from_millis(150));
    assert!(engine.try_wait().unwrap().is_none());
    fs::write(&cancel, b"").unwrap();
    let until = Instant::now() + Duration::from_secs(3);
    while engine.try_wait().unwrap().is_none() {
        if Instant::now() >= until {
            let _ = engine.kill();
            let _ = engine.wait();
            panic!("engine ignored cancellation");
        }
        thread::sleep(Duration::from_millis(10));
    }
    let output = engine.wait_with_output().unwrap();
    assert_eq!(output.status.code(), Some(130));
    assert!(output.stdout.is_empty());

    // Cancel can precede the background task's first instruction.
    fs::write(
        &manifest,
        format!("{{\"version\":1,\"settings\":{settings},\"photos\":[]}}"),
    )
    .unwrap();
    let output = Command::new(ENGINE)
        .arg(&manifest)
        .arg("--cancel-file")
        .arg(&cancel)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(130));
    assert!(output.stdout.is_empty());
}

#[test]
fn follow_reads_only_published_previews_then_replays_exactly() {
    let dir = Scratch::new("follow");
    let preview = dir.0.join("série 1.png");
    let image = image::RgbImage::from_fn(900, 620, |x, y| {
        if (165..735).contains(&x) && (120..500).contains(&y) {
            let v = ((x * 7 + y * 11) % 120) as u8;
            image::Rgb([35 + v / 3, 45 + v / 4, 55 + v / 5])
        } else if (115..785).contains(&x) && (90..530).contains(&y) {
            image::Rgb([206, 126, 72])
        } else {
            image::Rgb([238, 232, 210])
        }
    });
    image.save(&preview).unwrap();
    let corrupt = dir.0.join("bad.png");
    fs::write(&corrupt, b"not a PNG").unwrap();

    let manifest = dir.0.join("manifest.json");
    let progress = dir.0.join("progress.json");
    let debug = dir.0.join("debug");
    let settings = json!({
        "format": "35mm", "target": "inside_image", "minConfidence": 0.5,
        "maxRotationDegrees": 0.0, "progressPath": progress, "debugPath": debug,
        "saveCandidates": true, "stabilizeRoll": true,
    });
    let photos = json!([
        {"id":"1","path":preview},
        {"id":"3","path":preview},
        {"id":"4","path":corrupt},
        {"id":"6","path":dir.0.join("missing.png")},
        {"id":"7","path":preview},
        {"id":"8","path":preview},
        {"id":"9","path":preview},
    ]);
    let mut file = File::create(&manifest).unwrap();
    writeln!(file, r#"{{"version":1,"settings":{settings},"photos":["#).unwrap();
    writeln!(file, "{}", photos[0]).unwrap();
    // Simulate a short write ending in the middle of a UTF-8 character.
    let second = format!(",{}\n", photos[1]);
    let split = second.find('é').unwrap() + 1;
    file.write_all(&second.as_bytes()[..split]).unwrap();

    let mut engine = Command::new(ENGINE)
        .arg(&manifest)
        .args(["--follow", "9"])
        .env("RAYON_NUM_THREADS", "1")
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    wait_for_count(&mut engine, &progress, 1);
    assert!(debug.join("1.svg").exists());
    assert!(!debug.join("3.svg").exists());
    file.write_all(&second.as_bytes()[split..]).unwrap();
    // Require a global count across separately drained groups.
    wait_for_count(&mut engine, &progress, 2);
    let first_overlay = fs::read(debug.join("1.svg")).unwrap();
    for photo in &photos.as_array().unwrap()[2..] {
        writeln!(file, ",{photo}").unwrap();
    }
    writeln!(file, "]}}").unwrap();
    drop(file);
    let output = engine.wait_with_output().unwrap();
    assert!(output.status.success());
    let final_state: Value = serde_json::from_slice(&fs::read(&progress).unwrap()).unwrap();
    assert_eq!(
        final_state,
        json!({"completed":7,"total":7,"caption":"Detection complete"})
    );

    let actual_manifest: Value = serde_json::from_slice(&fs::read(&manifest).unwrap()).unwrap();
    assert_eq!(
        actual_manifest,
        json!({"version":1,"settings":settings,"photos":photos})
    );
    let replay = Command::new(ENGINE)
        .arg(&manifest)
        .env("RAYON_NUM_THREADS", "3")
        .output()
        .unwrap();
    assert!(replay.status.success());
    assert_eq!(output.stdout, replay.stdout);
    assert_eq!(first_overlay, fs::read(debug.join("1.svg")).unwrap());
    let response: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert!(
        response["results"][0]["diagnostics"]["roll"].is_object(),
        "{}",
        response["results"][0]
    );
    assert_eq!(response["results"][2]["reasonCode"], "engine_error");
    assert_eq!(response["results"][3]["reasonCode"], "preview_missing");
}

#[test]
fn follow_rejects_bad_separators_and_excess_entries_without_partial_output() {
    let dir = Scratch::new("follow-invalid");
    let path = dir.0.join("manifest.json");
    let header = r#"{"version":1,"settings":{"format":"auto","target":"inside_image","minConfidence":0.5,"maxRotationDegrees":0.0},"photos":["#;
    let entry = r#"{"id":"1","path":"missing.png"}"#;
    for (separator, count) in [("", "2"), (",", "1")] {
        fs::write(
            &path,
            format!("{header}\n{entry}\n{separator}{entry}\n]}}\n"),
        )
        .unwrap();
        let output = Command::new(ENGINE)
            .arg(&path)
            .args(["--follow", count])
            .output()
            .unwrap();
        assert!(!output.status.success());
        assert!(output.stdout.is_empty());
    }
}
