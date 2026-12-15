#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    Manager, WindowEvent,
};
use tauri_plugin_shell::{process::CommandChild, ShellExt};

struct SidecarState(Mutex<Vec<CommandChild>>);
struct SystemChildState(Mutex<Vec<std::process::Child>>);

fn port_available(port: u16) -> bool {
    TcpListener::bind(("127.0.0.1", port)).is_ok()
}

fn pick_port(preferred: u16) -> u16 {
    if port_available(preferred) {
        preferred
    } else {
        TcpListener::bind(("127.0.0.1", 0))
            .map(|l| l.local_addr().unwrap().port())
            .unwrap_or(preferred)
    }
}

fn desktop_models_dir() -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        let base = std::env::var_os("LOCALAPPDATA")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("."));
        base.join("Frogger").join("models")
    }
    #[cfg(target_os = "macos")]
    {
        let home = std::env::var_os("HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("."));
        home.join("Library")
            .join("Application Support")
            .join("Frogger")
            .join("models")
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        let data = std::env::var_os("XDG_DATA_HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| {
                std::env::var_os("HOME")
                    .map(PathBuf::from)
                    .unwrap_or_else(|| PathBuf::from("."))
                    .join(".local")
                    .join("share")
            });
        data.join("frogger").join("models")
    }
}

fn find_active_llm_model() -> Option<PathBuf> {
    let models = desktop_models_dir();
    let active_bin = models.join("active").join("llm.bin");
    if active_bin.is_file() {
        return Some(active_bin);
    }
    let active_json = models.join("active").join("llm.json");
    if let Ok(raw) = std::fs::read_to_string(&active_json) {
        if let Ok(val) = serde_json::from_str::<serde_json::Value>(&raw) {
            if let Some(p) = val.get("path").and_then(|v| v.as_str()) {
                let pb = PathBuf::from(p);
                if pb.is_file() {
                    return Some(pb);
                }
            }
        }
    }
    let default_gguf = models.join("llm").join("Qwen4-35B-A3B-Q4_K_M.gguf");
    if default_gguf.is_file() {
        return Some(default_gguf);
    }
    for sub in ["llm", "mobile"] {
        let dir = models.join(sub);
        if let Ok(entries) = std::fs::read_dir(dir) {
            for entry in entries.flatten() {
                let p = entry.path();
                if p.is_file() && p.extension().and_then(|e| e.to_str()) == Some("gguf") {
                    return Some(p);
                }
            }
        }
    }
    None
}

fn wait_for_backend(port: u16, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    let addr = format!("127.0.0.1:{port}");
    while Instant::now() < deadline {
        if let Ok(mut stream) = TcpStream::connect(&addr) {
            let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
            let req = format!(
                "GET /api/v1/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
            );
            if stream.write_all(req.as_bytes()).is_ok() {
                let mut buf = [0u8; 64];
                if let Ok(n) = stream.read(&mut buf) {
                    if n > 0 && String::from_utf8_lossy(&buf[..n]).contains("200") {
                        return true;
                    }
                }
            }
        }
        std::thread::sleep(Duration::from_millis(150));
    }
    false
}

fn main() {
    let api_port = pick_port(8420);
    let llama_port = pick_port(8080);
    let sd_port = pick_port(8082);

    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .manage(SidecarState(Mutex::new(Vec::new())))
        .manage(SystemChildState(Mutex::new(Vec::new())))
        .setup(move |app| {
            let handle = app.handle().clone();
            let mut children = Vec::new();
            let mut sys_children = Vec::new();
            let exe_dir = std::env::current_exe()
                .ok()
                .and_then(|p| p.parent().map(|d| d.to_string_lossy().to_string()))
                .unwrap_or_default();

            // 1. Spawn llama-server if a local GGUF model is already installed (bundled sidecar or PATH)
            if let Some(model_path) = find_active_llm_model() {
                if let Ok((_, llama_child)) = handle
                    .shell()
                    .sidecar("llama-server")
                    .and_then(|cmd| {
                        cmd.args([
                            "-m",
                            &model_path.to_string_lossy(),
                            "--host",
                            "127.0.0.1",
                            "--port",
                            &llama_port.to_string(),
                            "--flash-attn",
                            "on",
                        ])
                        .spawn()
                    })
                {
                    children.push(llama_child);
                } else if let Ok(llama_proc) = std::process::Command::new("llama-server")
                    .args([
                        "-m",
                        &model_path.to_string_lossy(),
                        "--host",
                        "127.0.0.1",
                        "--port",
                        &llama_port.to_string(),
                        "--flash-attn",
                        "on",
                    ])
                    .spawn()
                {
                    sys_children.push(llama_proc);
                }
            }

            // 2. Spawn Frogger FastAPI backend (binds 0.0.0.0; LanGateMiddleware blocks LAN unless enabled)
            let bind_host = std::env::var("FROGGER_BIND_HOST")
                .unwrap_or_else(|_| "0.0.0.0".to_string());
            let mut api_args = vec![
                "--host".to_string(),
                bind_host,
                "--port".to_string(),
                api_port.to_string(),
                "--llama-port".to_string(),
                llama_port.to_string(),
                "--sd-port".to_string(),
                sd_port.to_string(),
                "--desktop-mode".to_string(),
            ];
            if !exe_dir.is_empty() {
                api_args.push("--bin-dir".to_string());
                api_args.push(exe_dir);
            }
            if let Ok((_, api_child)) = handle
                .shell()
                .sidecar("frogger-api")
                .and_then(|cmd| cmd.args(api_args).spawn())
            {
                children.push(api_child);
            }

            *app.state::<SidecarState>().0.lock().unwrap() = children;
            *app.state::<SystemChildState>().0.lock().unwrap() = sys_children;

            // Wait for frogger-api health in background, then navigate main WebView to live port
            let nav_handle = handle.clone();
            std::thread::spawn(move || {
                wait_for_backend(api_port, Duration::from_secs(20));
                if let Some(w) = nav_handle.get_webview_window("main") {
                    if let Ok(url) = format!("http://127.0.0.1:{api_port}").parse::<url::Url>() {
                        let _ = w.navigate(url);
                    }
                }
            });

            // System tray: Show / Quit (keeps localhost/Wi-Fi serving alive when window closes)
            let show_i = MenuItem::with_id(app, "show", "Open Frogger", true, None::<&str>)?;
            let quit_i = MenuItem::with_id(app, "quit", "Quit Frogger", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_i, &quit_i])?;

            let _tray = TrayIconBuilder::new()
                .menu(&menu)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "quit" => {
                        app.exit(0);
                    }
                    _ => {}
                })
                .build(app)?;

            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                let _ = window.hide();
                api.prevent_close();
            }
        })
        .on_exit(|app_handle| {
            if let Some(state) = app_handle.try_state::<SidecarState>() {
                if let Ok(mut children) = state.0.lock() {
                    for child in children.drain(..) {
                        let _ = child.kill();
                    }
                }
            }
            if let Some(state) = app_handle.try_state::<SystemChildState>() {
                if let Ok(mut children) = state.0.lock() {
                    for mut child in children.drain(..) {
                        let _ = child.kill();
                    }
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Frogger desktop");
}
