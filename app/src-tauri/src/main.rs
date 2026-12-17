// No console window on Windows.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod confirm;
mod gately;
mod tray;
mod updates;

use gately::Gately;
use std::process::Child;
use std::sync::{Arc, Mutex};
use std::thread;
use tauri::{AppHandle, Manager, RunEvent};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt as _};
use tauri_plugin_dialog::{DialogExt, MessageDialogKind};

/// The `gately app watch` helper, so Quit can stop it.
struct Helper(Arc<Mutex<Option<Child>>>);

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| page(app, "welcome", "welcome", "gately: welcome")))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, None))
        .plugin(tauri_plugin_updater::Builder::new().build())
        .on_menu_event(|app, event| on_menu(app, event.id().as_ref()))
        .setup(|app| {
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            let (server, port) = confirm::bind();
            let token = confirm::new_token();
            let dialog_app = app.handle().clone();
            confirm::serve(server, port, token.clone(), move |ask| confirm::dialog(&dialog_app, ask));
            let gately = Gately::new(app.handle());
            let request = serde_json::json!({"port": port, "token": token}).to_string();
            let answer = gately
                .run_json(&["setup", "--app"], &request)
                .map_err(|error| format!("gately could not set itself up: {error}"))
                .and_then(|answer| match answer["problem"].as_str() {
                    Some(problem) => Err(problem.to_string()),
                    None => Ok(answer),
                });
            let answer = match answer {
                Ok(answer) => answer,
                Err(text) => {
                    // Free the lock, so a copy opened from Applications can start.
                    tauri_plugin_single_instance::destroy(app);
                    let handle = app.handle().clone();
                    let dialog = app.dialog().message(text).title("gately").kind(MessageDialogKind::Error);
                    dialog.show(move |_| handle.exit(1));
                    return Ok(());
                }
            };
            if answer["first"] == true {
                if let Some(url) = answer["welcome"].as_str() {
                    tray::open_window(app.handle(), "welcome", url, "gately: welcome");
                }
                let _ = app.autolaunch().enable();
            }
            tray::build(app.handle())?;
            let handle = app.handle().clone();
            app.manage(Helper(gately.watch(move |now| tray::update(&handle, now))));
            app.manage(gately);
            updates::start(app.handle().clone());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("gately could not start")
        .run(|app, event| match event {
            // Closing the last window keeps the app in the menu bar; only Quit ends it.
            RunEvent::ExitRequested { code: None, api, .. } => api.prevent_exit(),
            // Opening the app again while it runs (macOS does not start a second copy).
            #[cfg(target_os = "macos")]
            RunEvent::Reopen { .. } => page(app, "welcome", "welcome", "gately: welcome"),
            _ => {}
        });
}

/// Stops the `gately app watch` helper.
pub fn stop_helper(app: &AppHandle) {
    if let Some(helper) = app.try_state::<Helper>() {
        if let Some(mut child) = helper.0.lock().unwrap().take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

fn on_menu(app: &AppHandle, id: &str) {
    match id {
        "taste" => page(app, "taste", "page-taste", "gately: your taste"),
        "guides" => page(app, "guides", "page-guides", "gately: guides"),
        "login" => {
            let login = app.autolaunch();
            let _ = if login.is_enabled().unwrap_or(false) { login.disable() } else { login.enable() };
            tray::refresh(app); // the tick shows what macOS has, even when the change failed
        }
        "updates" => {
            // Waits for the network, so not in the menu's own handler.
            let app = app.clone();
            thread::spawn(move || if updates::found().is_some() { updates::install(&app) } else { updates::check_now(&app, true) });
        }
        "quit" => {
            stop_helper(app);
            app.exit(0);
        }
        _ => {
            if let Some(run) = id.strip_prefix("open:") {
                // Not in the menu's own handler: on Windows, making a window there never finishes.
                let (app, run) = (app.clone(), run.to_string());
                thread::spawn(move || tray::open_approval(&app, &run));
            }
        }
    }
}

/// Opens one of gately's pages in its own window. gately may start its page server first, so this runs in a thread.
fn page(app: &AppHandle, name: &'static str, label: &'static str, title: &'static str) {
    let app = app.clone();
    thread::spawn(move || {
        let Some(gately) = app.try_state::<Gately>() else { return };
        match gately.run_json(&["app", "page", name], "") {
            Ok(answer) => {
                if let Some(url) = answer["url"].as_str() {
                    tray::open_window(&app, label, url, title);
                }
            }
            Err(error) => {
                app.dialog().message(format!("Could not open the page: {error}")).title("gately").show(|_| ());
            }
        }
    });
}
