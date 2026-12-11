// SPDX-License-Identifier: AGPL-3.0-or-later
//! Desktop shell of J.O.B.S. (Job Opportunity Builder System).
//!
//! The shell does very little on purpose:
//!   1. creates a random launch token,
//!   2. starts the Python core (the "sidecar") with that token,
//!   3. waits for the core to print the port it listens on (127.0.0.1 only),
//!   4. opens a window on that local address, passing the token after "#",
//!   5. stops the core when the window closes.
//!
//! The page in the window gets no Tauri APIs at all (no capabilities are granted),
//! so even a bug in the web UI can't use the shell to touch the computer. All the
//! work happens in the core, behind its own checks.

// No extra console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Mutex;

use tauri::{Manager, RunEvent, Url, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

/// The running core, kept so it can be stopped on exit.
struct CoreProcess(Mutex<Option<CommandChild>>);

/// 32 random bytes from the operating system, as hex.
fn launch_token() -> String {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).expect("the OS random generator is not available");
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// The core's first stdout line is {"event": "listening", "port": N}.
/// A message the core prints on its standard output, as one JSON line:
/// {"event": "listening", "port": N, "window": MODE} once at start, then
/// {"event": "window", "mode": MODE} whenever the user changes the window mode.
enum CoreMessage {
    Listening { port: u16, window: String },
    Window(String),
}

fn parse_message(line: &[u8]) -> Option<CoreMessage> {
    let value: serde_json::Value = serde_json::from_slice(line).ok()?;
    let mode = |key: &str| {
        value
            .get(key)
            .and_then(|m| m.as_str())
            .unwrap_or("fullscreen")
            .to_string()
    };
    match value.get("event")?.as_str()? {
        "listening" => Some(CoreMessage::Listening {
            port: u16::try_from(value.get("port")?.as_u64()?).ok()?,
            window: mode("window"),
        }),
        "window" => Some(CoreMessage::Window(mode("mode"))),
        _ => None,
    }
}

/// Window modes: "fullscreen" (the default), "maximized" or "window".
fn apply_mode(window: &tauri::WebviewWindow, mode: &str) {
    match mode {
        "fullscreen" => {
            let _ = window.set_fullscreen(true);
        }
        "maximized" => {
            let _ = window.set_fullscreen(false);
            let _ = window.maximize();
        }
        _ => {
            let _ = window.set_fullscreen(false);
            let _ = window.unmaximize();
        }
    }
}

fn open_window(app: &tauri::AppHandle, port: u16, token: &str, mode: &str) -> tauri::Result<()> {
    let url: Url = format!("http://127.0.0.1:{port}/#token={token}")
        .parse()
        .expect("valid local URL");
    let builder = WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
        .title("J.O.B.S. — Job Opportunity Builder System")
        .inner_size(1100.0, 760.0)
        .min_inner_size(420.0, 520.0)
        .fullscreen(mode == "fullscreen")
        .maximized(mode == "maximized")
        // Only our own local page may load in the window. Links to anywhere else
        // are blocked here (later milestones will open them in the normal browser).
        .on_navigation(move |url| {
            url.scheme() == "http"
                && url.host_str() == Some("127.0.0.1")
                && url.port() == Some(port)
        });
    // Windows: Tauri always sets its own WebView2 arguments, which makes WebView2 drop the standard
    // WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS variable. When that variable is set, add it to Tauri's
    // defaults, as WebView2 does for any app. Our automatic Windows test uses it to reach the window
    // (desktop/tests/windows_e2e.py). Unset (normal use), nothing changes.
    #[cfg(target_os = "windows")]
    let builder = match std::env::var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS") {
        Ok(extra) if !extra.trim().is_empty() => builder.additional_browser_args(&format!(
            "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --autoplay-policy=no-user-gesture-required {extra}"
        )),
        _ => builder,
    };
    #[cfg_attr(not(target_os = "linux"), allow(unused_variables))]
    let window = builder.build()?;
    #[cfg(target_os = "linux")]
    allow_microphone(&window);
    Ok(())
}

/// Linux: WebKitGTK has no permission prompt of its own and silently denies the microphone and desktop
/// notifications unless the app answers. Only our own local page can load in this window (see
/// `on_navigation`); it asks for the microphone only when the user presses "Speak" in a practice interview,
/// and for notifications only when the user turns them on. Audio only: anything else (camera, screen,
/// location...) keeps WebKit's default answer, which is no.
#[cfg(target_os = "linux")]
fn allow_microphone(window: &tauri::WebviewWindow) {
    use webkit2gtk::glib::prelude::Cast;
    use webkit2gtk::{
        NotificationPermissionRequest, PermissionRequestExt, SettingsExt, UserMediaPermissionRequest,
        UserMediaPermissionRequestExt, WebViewExt,
    };
    let result = window.with_webview(|webview| {
        let view = webview.inner();
        if let Some(settings) = WebViewExt::settings(&view) {
            settings.set_enable_media_stream(true);
        }
        view.connect_permission_request(|_, request| {
            match request.downcast_ref::<UserMediaPermissionRequest>() {
                Some(media) if media.is_for_audio_device() && !media.is_for_video_device() => {
                    request.allow();
                    true
                }
                // Desktop notifications, which the user turns on in Settings (off by default).
                _ if request.downcast_ref::<NotificationPermissionRequest>().is_some() => {
                    request.allow();
                    true
                }
                _ => false,
            }
        });
    });
    if let Err(err) = result {
        eprintln!("J.O.B.S.: could not set up the microphone: {err}");
    }
}

fn main() {
    let token = launch_token();

    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .manage(CoreProcess(Mutex::new(None)))
        .setup(move |app| {
            let (mut events, child) = app
                .shell()
                .sidecar("jobs-core")?
                .env("JOBS_LAUNCH_TOKEN", &token)
                // The core exits when our stdin pipe to it closes (see core/server.py).
                .env("JOBS_EXIT_WITH_PARENT", "1")
                .spawn()?;
            app.state::<CoreProcess>().0.lock().unwrap().replace(child);

            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut window_open = false;
                while let Some(event) = events.recv().await {
                    match event {
                        CommandEvent::Stdout(line) => match parse_message(&line) {
                            Some(CoreMessage::Listening { port, window }) if !window_open => {
                                window_open = true;
                                if let Err(err) = open_window(&handle, port, &token, &window) {
                                    eprintln!("J.O.B.S.: could not open the window: {err}");
                                    handle.exit(1);
                                }
                            }
                            Some(CoreMessage::Window(mode)) => {
                                if let Some(window) = handle.get_webview_window("main") {
                                    apply_mode(&window, &mode);
                                }
                            }
                            _ => {}
                        },
                        CommandEvent::Stderr(line) => {
                            eprintln!("[core] {}", String::from_utf8_lossy(&line).trim_end());
                        }
                        CommandEvent::Terminated(status) => {
                            // Without the core the window is useless: close the app.
                            eprintln!("J.O.B.S.: the core stopped (exit code {:?}).", status.code);
                            handle.exit(1);
                            break;
                        }
                        _ => {}
                    }
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while starting J.O.B.S.")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                if let Some(child) = app.state::<CoreProcess>().0.lock().unwrap().take() {
                    let _ = child.kill();
                }
            }
        });
}
