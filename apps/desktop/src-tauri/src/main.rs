#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    io::{BufRead, BufReader, Write},
    process::{Child, ChildStdout, Command, Stdio},
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc, Mutex,
    },
    time::Duration,
};
use tauri::{AppHandle, Emitter, Manager, State};

/// The single desktop window reconnects on WebView reload. Its backend
/// belongs to the host, so reloading must not start a second scheduler.
struct Sidecar {
    id: u64,
    child: Child,
}
struct Procs(Mutex<Option<Sidecar>>);
static NEXT_ID: AtomicU64 = AtomicU64::new(1);

fn attach_sidecar(
    slot: &mut Option<Sidecar>,
    command: &mut Command,
) -> std::io::Result<(u64, Option<ChildStdout>)> {
    if let Some(proc) = slot {
        if proc.child.try_wait()?.is_none() {
            return Ok((proc.id, None));
        }
    }
    let mut child = command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let stdout = child.stdout.take();
    let id = NEXT_ID.fetch_add(1, Ordering::Relaxed);
    *slot = Some(Sidecar { id, child });
    Ok((id, stdout))
}

fn take_sidecar(slot: &mut Option<Sidecar>, id: u64) -> Option<Sidecar> {
    // A reader from an exited process may still be draining its stdout.
    if slot.as_ref()?.id == id {
        slot.take()
    } else {
        None
    }
}

#[tauri::command]
fn sidecar_spawn(
    app: AppHandle,
    procs: State<Procs>,
    program: String,
    args: Vec<String>,
    cwd: String,
) -> Result<u64, String> {
    let (id, stdout) = {
        let mut slot = procs.0.lock().map_err(|_| "sidecar lock".to_string())?;
        attach_sidecar(&mut slot, Command::new(program).args(args).current_dir(cwd))
            .map_err(|e| e.to_string())?
    };
    let Some(stdout) = stdout else {
        return Ok(id);
    };
    let out_event = format!("sidecar://{id}/stdout");
    let exit_event = format!("sidecar://{id}/exit");
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines() {
            match line {
                Ok(l) => {
                    let _ = app.emit(&out_event, l);
                }
                Err(_) => break,
            }
        }
        let proc = app
            .state::<Procs>()
            .0
            .lock()
            .ok()
            .and_then(|mut slot| take_sidecar(&mut slot, id));
        if let Some(mut proc) = proc {
            let _ = proc.child.wait();
        }
        let _ = app.emit(&exit_event, ());
    });
    Ok(id)
}

#[tauri::command]
fn sidecar_write(procs: State<Procs>, id: u64, line: String) -> Result<(), String> {
    let mut slot = procs.0.lock().map_err(|_| "sidecar lock".to_string())?;
    let proc = slot
        .as_mut()
        .filter(|p| p.id == id)
        .ok_or("unknown sidecar id")?;
    let stdin = proc.child.stdin.as_mut().expect("piped sidecar stdin");
    // The line arrives with a trailing newline already; write raw so the
    // sidecar never sees a phantom empty request after each real one.
    if line.ends_with('\n') {
        stdin
            .write_all(line.as_bytes())
            .map_err(|e| e.to_string())?;
    } else {
        writeln!(stdin, "{line}").map_err(|e| e.to_string())?;
    }
    stdin.flush().map_err(|e| e.to_string())
}

#[tauri::command]
fn sidecar_close(procs: State<Procs>, id: u64) -> Result<(), String> {
    let mut slot = procs.0.lock().map_err(|_| "sidecar lock".to_string())?;
    if let Some(mut proc) = take_sidecar(&mut slot, id) {
        let _ = proc.child.kill();
        let _ = proc.child.wait();
    }
    Ok(())
}

/// Managed code-server IDE instance (FE-04B) — the host owns the whole
/// lifecycle: one isolated standalone instance bound to a workspace
/// folder, restarted on rebind, killed on request or app exit. The brew
/// service on :8080 is NOT this instance.
struct IdeProc {
    child: Child,
    port: u16,
    workspace: String,
    open_file: Option<std::path::PathBuf>,
}

struct Ide(Mutex<Option<IdeProc>>);

#[derive(serde::Serialize)]
struct IdeInfo {
    url: String,
    port: u16,
    workspace: String,
}

fn code_server_program() -> String {
    if let Ok(p) = std::env::var("TSAGENT_CODE_SERVER") {
        return p;
    }
    // Homebrew binaries are not on a packaged .app's launchd PATH.
    for candidate in ["/opt/homebrew/bin/code-server", "/usr/local/bin/code-server"] {
        if std::path::Path::new(candidate).exists() {
            return candidate.to_string();
        }
    }
    "code-server".to_string()
}

/// "HTTP server listening on http://127.0.0.1:<port>/" — the readiness
/// signal the FE-04A probe established for standalone instances.
fn parse_listen_port(line: &str) -> Option<u16> {
    let marker = "HTTP server listening on http://127.0.0.1:";
    let start = line.find(marker)? + marker.len();
    let digits: String = line[start..]
        .chars()
        .take_while(|c| c.is_ascii_digit())
        .collect();
    digits.parse().ok()
}

fn ide_info(proc: &IdeProc) -> IdeInfo {
    IdeInfo {
        url: format!("http://127.0.0.1:{}", proc.port),
        port: proc.port,
        workspace: proc.workspace.clone(),
    }
}

/// `async` runs this sync body on Tauri's thread pool — the boot wait
/// below must never block the main (WebView) thread, and the registry
/// lock is only held for the take/store, never across the boot wait.
#[tauri::command(async)]
fn ide_start(
    app: AppHandle,
    ide: State<'_, Ide>,
    workspace: String,
    file: Option<String>,
) -> Result<IdeInfo, String> {
    let open_file = if let Some(relative) = file {
        let root = std::fs::canonicalize(&workspace).map_err(|e| e.to_string())?;
        let path = std::fs::canonicalize(root.join(relative)).map_err(|e| e.to_string())?;
        if !path.starts_with(root) || !path.is_file() {
            return Err("source file is outside the workspace or is not a file".into());
        }
        Some(path)
    } else {
        None
    };
    let previous = ide.0.lock().map_err(|_| "ide lock".to_string())?.take();
    if let Some(mut proc) = previous {
        let alive = proc.child.try_wait().map(|s| s.is_none()).unwrap_or(false);
        if alive && proc.workspace == workspace && proc.open_file == open_file {
            let info = ide_info(&proc);
            store_ide(&ide, proc)?;
            return Ok(info);
        }
        let _ = proc.child.kill();
        let _ = proc.child.wait();
    }
    // Isolated user data + extensions — the hosted instance must not share
    // state with the user's brew service or another install.
    let data_dir = app
        .path()
        .app_data_dir()
        .map_err(|e| e.to_string())?
        .join("code-server");
    let ext_dir = data_dir.join("extensions");
    std::fs::create_dir_all(&ext_dir).map_err(|e| e.to_string())?;
    // The hosted instance is app-managed, so its bound workspace is
    // always trusted — seed user settings to skip the Restricted Mode
    // prompt instead of letting it degrade the IDE.
    seed_code_server_settings(&data_dir.join("User"))?;
    // Bundle the active-editor reporter so rails can offer the focused
    // file as submission context.
    seed_active_editor_extension(&ext_dir)?;
    let mut child = Command::new(code_server_program())
        .env("TSAGENT_ACTIVE_FILE", active_editor_marker(&data_dir))
        .env("TSAGENT_IDE_OPEN_FILE", open_file.as_deref().unwrap_or_else(|| std::path::Path::new("")))
        .args([
            "--bind-addr",
            "127.0.0.1:0",
            "--auth",
            "none",
            "--user-data-dir",
            data_dir.to_str().ok_or("app data dir not utf-8")?,
            "--extensions-dir",
            ext_dir.to_str().ok_or("extensions dir not utf-8")?,
            &workspace,
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .map_err(|e| e.to_string())?;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "ide stdout unavailable".to_string())?;
    let (tx, rx) = mpsc::channel();
    // Drain stdout for the life of the process — the port line is sent
    // once, everything after is discarded but must still be consumed.
    std::thread::spawn(move || {
        let mut sent = false;
        for line in BufReader::new(stdout).lines() {
            match line {
                Ok(l) => {
                    if !sent {
                        if let Some(port) = parse_listen_port(&l) {
                            let _ = tx.send(port);
                            sent = true;
                        }
                    }
                }
                Err(_) => break,
            }
        }
    });
    // 30s, not a fast-path timeout — a cold VS Code server booting while
    // the host rebuilds itself (cargo saturating cores) can legitimately
    // take well over 15s to reach its listen line.
    let port = match rx.recv_timeout(Duration::from_secs(30)) {
        Ok(port) => port,
        Err(_) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err("code-server did not report a listen port within 30s".to_string());
        }
    };
    let proc = IdeProc {
        child,
        port,
        workspace,
        open_file,
    };
    let info = ide_info(&proc);
    store_ide(&ide, proc)?;
    Ok(info)
}

/// One hosted instance at a time — a start that finished while another
/// was booting replaces it, and the replaced child is killed and reaped.
fn store_ide(ide: &Ide, proc: IdeProc) -> Result<(), String> {
    let replaced = ide.0.lock().map_err(|_| "ide lock".to_string())?.replace(proc);
    if let Some(mut old) = replaced {
        let _ = old.child.kill();
        let _ = old.child.wait();
    }
    Ok(())
}

/// Write `security.workspace.trust.enabled=false` into the isolated
/// user-data dir's settings.json, preserving any existing keys — the
/// hosted instance opens its bound workspace without Restricted Mode.
fn seed_code_server_settings(user_dir: &std::path::Path) -> Result<(), String> {
    std::fs::create_dir_all(user_dir).map_err(|e| e.to_string())?;
    let path = user_dir.join("settings.json");
    let mut settings: serde_json::Value = std::fs::read_to_string(&path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_else(|| serde_json::json!({}));
    let obj = settings.as_object_mut().ok_or("settings.json not an object")?;
    obj.insert(
        "security.workspace.trust.enabled".to_string(),
        serde_json::json!(false),
    );
    std::fs::write(&path, settings.to_string()).map_err(|e| e.to_string())
}

/// Marker file the bundled extension keeps in sync with code-server's
/// focused editor — workspace rails attach it to submissions so
/// "explain this code" resolves without the user retyping the path.
fn active_editor_marker(data_dir: &std::path::Path) -> std::path::PathBuf {
    data_dir.join("active-editor.json")
}

/// The extension reports through `TSAGENT_ACTIVE_FILE`, which `ide_start`
/// points at the marker inside the isolated user-data dir.
const ACTIVE_EDITOR_JS: &str = r#"const vscode = require("vscode");
const fs = require("fs");
const out = process.env.TSAGENT_ACTIVE_FILE || "";
function report() {
  if (!out) return;
  const ed = vscode.window.activeTextEditor;
  const p = ed && ed.document.uri.scheme === "file" ? ed.document.uri.fsPath : "";
  try {
    const tmp = out + ".tmp";
    fs.writeFileSync(tmp, JSON.stringify({ path: p }));
    fs.renameSync(tmp, out);
  } catch {}
}
exports.activate = async (ctx) => {
  ctx.subscriptions.push(vscode.window.onDidChangeActiveTextEditor(report));
  report();
  const file = process.env.TSAGENT_IDE_OPEN_FILE;
  if (file) {
    const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(file));
    await vscode.window.showTextDocument(doc);
  }
};
exports.deactivate = () => {};
"#;

fn seed_active_editor_extension(ext_dir: &std::path::Path) -> Result<(), String> {
    let dir = ext_dir.join("tsagent-active-editor");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    // Idempotent writes — a touched mtime would make code-server rescan
    // and rewrite its extension manifest on every launch.
    let pkg = serde_json::json!({
        "name": "tsagent-active-editor",
        "publisher": "tsagent",
        "version": "0.0.1",
        "engines": { "vscode": "^1.74.0" },
        "activationEvents": ["onStartupFinished"],
        "main": "./extension.js",
    })
    .to_string();
    for (file, content) in [
        (dir.join("package.json"), pkg),
        (dir.join("extension.js"), ACTIVE_EDITOR_JS.to_string()),
    ] {
        if std::fs::read_to_string(&file).ok().as_deref() != Some(content.as_str()) {
            std::fs::write(&file, content).map_err(|e| e.to_string())?;
        }
    }
    // Folder drops alone are ignored — the installed-extensions manifest
    // is the authoritative list, so the reporter must be registered here
    // (as a VSIX install would) or activate() never runs.
    let manifest_path = ext_dir.join("extensions.json");
    let mut manifest: Vec<serde_json::Value> = std::fs::read_to_string(&manifest_path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_default();
    manifest.retain(|e| {
        e["identifier"]["id"].as_str() != Some("tsagent.tsagent-active-editor")
    });
    let dir_str = dir.to_str().ok_or("extensions dir not utf-8")?;
    manifest.push(serde_json::json!({
        "identifier": { "id": "tsagent.tsagent-active-editor" },
        "version": "0.0.1",
        "location": {
            "$mid": 1,
            "scheme": "file",
            "fsPath": dir_str,
            "path": dir_str,
        },
        "relativeLocation": "tsagent-active-editor",
        "metadata": {
            "isBuiltin": false,
            "isApplicationScoped": false,
            "isPreReleaseVersion": false,
            "pinned": false,
            "installedTimestamp": std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_millis() as u64)
                .unwrap_or_default(),
        },
    }));
    let manifest_str = serde_json::to_string(&manifest).map_err(|e| e.to_string())?;
    if std::fs::read_to_string(&manifest_path).ok() != Some(manifest_str.clone()) {
        std::fs::write(&manifest_path, manifest_str).map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[tauri::command]
fn ide_active_file(app: AppHandle) -> Result<String, String> {
    let marker = active_editor_marker(
        &app.path()
            .app_data_dir()
            .map_err(|e| e.to_string())?
            .join("code-server"),
    );
    let raw = std::fs::read_to_string(&marker).unwrap_or_default();
    let parsed: serde_json::Value = serde_json::from_str(&raw).unwrap_or_default();
    Ok(parsed["path"].as_str().unwrap_or_default().to_string())
}

#[tauri::command]
fn ide_status(ide: State<Ide>) -> Result<Option<IdeInfo>, String> {
    let mut guard = ide.0.lock().map_err(|_| "ide lock".to_string())?;
    if let Some(mut proc) = guard.take() {
        let alive = proc.child.try_wait().map(|s| s.is_none()).unwrap_or(false);
        if alive {
            let info = ide_info(&proc);
            *guard = Some(proc);
            return Ok(Some(info));
        }
        let _ = proc.child.wait();
    }
    Ok(None)
}

#[tauri::command]
fn ide_stop(ide: State<Ide>) -> Result<(), String> {
    let mut guard = ide.0.lock().map_err(|_| "ide lock".to_string())?;
    if let Some(mut proc) = guard.take() {
        let _ = proc.child.kill();
        let _ = proc.child.wait();
    }
    Ok(())
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(Procs(Mutex::new(None)))
        .manage(Ide(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![
            sidecar_spawn,
            sidecar_write,
            sidecar_close,
            ide_start,
            ide_status,
            ide_stop,
            ide_active_file
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                if let Ok(mut slot) = app.state::<Procs>().0.lock() {
                    if let Some(mut proc) = slot.take() {
                        let _ = proc.child.kill();
                        let _ = proc.child.wait();
                    }
                }
                // Same ownership for the hosted IDE instance.
                if let Ok(mut guard) = app.state::<Ide>().0.lock() {
                    if let Some(mut proc) = guard.take() {
                        let _ = proc.child.kill();
                        let _ = proc.child.wait();
                    }
                }
            }
        });
}

#[cfg(test)]
mod tests {
    use super::{parse_listen_port, seed_active_editor_extension, seed_code_server_settings};

    #[cfg(unix)]
    #[test]
    fn reload_reuses_sidecar_and_stale_eof_cannot_remove_replacement() {
        use super::{attach_sidecar, take_sidecar, BufRead, BufReader, Command, Write};
        let mut slot = None;
        let mut cmd = Command::new("/bin/cat");
        let (id, stdout) = attach_sidecar(&mut slot, &mut cmd).unwrap();
        let pid = slot.as_ref().unwrap().child.id();
        for _ in 0..3 {
            let (same_id, reader) = attach_sidecar(&mut slot, &mut cmd).unwrap();
            assert_eq!(same_id, id);
            assert!(reader.is_none());
        }
        let child = &mut slot.as_mut().unwrap().child;
        assert_eq!(child.id(), pid);
        writeln!(child.stdin.as_mut().unwrap(), "hello").unwrap();
        assert_eq!(
            BufReader::new(stdout.unwrap())
                .lines()
                .next()
                .unwrap()
                .unwrap(),
            "hello"
        );
        child.kill().unwrap();
        child.wait().unwrap();
        let (new_id, new_reader) = attach_sidecar(&mut slot, &mut cmd).unwrap();
        assert_ne!(new_id, id);
        assert!(new_reader.is_some());
        assert!(take_sidecar(&mut slot, id).is_none());
        let mut replacement = take_sidecar(&mut slot, new_id).unwrap();
        replacement.child.kill().unwrap();
        replacement.child.wait().unwrap();
    }

    #[test]
    fn parses_the_standalone_listen_line() {
        // The FE-04A probe's real stdout shape.
        assert_eq!(
            parse_listen_port(
                "[2026-11-15T11:54:21.484Z] info  HTTP server listening on http://127.0.0.1:58840/"
            ),
            Some(58840)
        );
        assert_eq!(
            parse_listen_port("info    - Authentication is disabled"),
            None
        );
        // Other bind forms must not leak a bogus port.
        assert_eq!(
            parse_listen_port("info  HTTP server listening on http://0.0.0.0:8080/"),
            None
        );
    }

    #[test]
    fn seeds_workspace_trust_and_preserves_existing_settings() {
        let dir = std::env::temp_dir().join(format!("tsagent-ide-test-{}", std::process::id()));
        let user_dir = dir.join("User");
        std::fs::create_dir_all(&user_dir).unwrap();
        std::fs::write(
            user_dir.join("settings.json"),
            r#"{"workbench.colorTheme": "Default Dark+"}"#,
        )
        .unwrap();
        seed_code_server_settings(&user_dir).unwrap();
        let parsed: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(user_dir.join("settings.json")).unwrap())
                .unwrap();
        assert_eq!(parsed["security.workspace.trust.enabled"], false);
        assert_eq!(parsed["workbench.colorTheme"], "Default Dark+");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn seeds_the_active_editor_reporter_as_a_loadable_extension() {
        let dir = std::env::temp_dir().join(format!("tsagent-ext-test-{}", std::process::id()));
        seed_active_editor_extension(&dir).unwrap();
        let ext = dir.join("tsagent-active-editor");
        let pkg: serde_json::Value = serde_json::from_str(
            &std::fs::read_to_string(ext.join("package.json")).unwrap(),
        )
        .unwrap();
        assert_eq!(pkg["main"], "./extension.js");
        assert!(std::fs::read_to_string(ext.join("extension.js"))
            .unwrap()
            .contains("onDidChangeActiveTextEditor"));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
