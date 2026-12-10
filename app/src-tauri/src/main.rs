// Prevents additional console window on Windows in release, DO NOT REMOVE!!
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::PathBuf;
use std::process::Command;

#[tauri::command]
fn invoke_crateforge_bridge(action: String, payload: String) -> Result<String, String> {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let workspace_root = manifest_dir
        .parent()
        .and_then(|p| p.parent())
        .ok_or_else(|| "Failed to resolve CrateForge workspace root".to_string())?;

    let python_bin = workspace_root.join("engine/venv/bin/python");
    let output = Command::new(python_bin)
        .current_dir(workspace_root)
        .args(["-m", "engine.bridge", &action, "--payload", &payload])
        .output()
        .map_err(|e| format!("Failed to spawn CrateForge Python engine: {e}"))?;

    if output.status.success() {
        String::from_utf8(output.stdout).map_err(|e| e.to_string())
    } else {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let stdout = String::from_utf8_lossy(&output.stdout);
        Err(format!("CrateForge bridge error: {stderr} {stdout}"))
    }
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![invoke_crateforge_bridge])
        .run(tauri::generate_context!())
        .expect("error while running CrateForge Tauri application");
}
