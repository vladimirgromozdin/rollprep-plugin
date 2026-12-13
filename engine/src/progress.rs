use std::{fs, path::Path};

pub fn write(path: Option<&Path>, completed: usize, total: usize, caption: &str) {
    let Some(path) = path else { return };
    let total = total.max(1);
    let payload = format!(
        r#"{{"completed":{completed},"total":{total},"caption":{caption_json}}}"#,
        caption_json = serde_json::Value::String(caption.to_string()),
    );

    let temp = path.with_extension("progress.tmp");
    if fs::write(&temp, payload).is_ok() {
        let _ = fs::rename(&temp, path);
    }
}
