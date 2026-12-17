//! Updates: a check once a day, and when asked. The only network use gately's app has.
use crate::tray;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use std::{fs, thread};
use tauri::{AppHandle, Manager};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_updater::{Update, UpdaterExt};

const DAY: u64 = 86_400;

/// The update that was found and waits for the person to install it.
static FOUND: Mutex<Option<Update>> = Mutex::new(None);

/// True while an update downloads, so a second click does not start a second download.
static INSTALLING: AtomicBool = AtomicBool::new(false);

/// The last check this run made (0: none). Backs up the file, which may not be writable.
static LAST: AtomicU64 = AtomicU64::new(0);

/// The later of the saved time and the one in memory.
pub fn latest(saved: Option<u64>, memory: u64) -> Option<u64> {
    saved.max((memory > 0).then_some(memory))
}

/// True when the last check was never, or a day ago or more.
pub fn due(last: Option<u64>, now: u64) -> bool {
    last.is_none_or(|last| now.saturating_sub(last) >= DAY)
}

/// An update never installs while an approval waits: the restart would lose the person's answer.
pub fn may_install(waiting: usize) -> bool {
    waiting == 0
}

/// The version that waits to be installed, for the menu.
pub fn found() -> Option<String> {
    FOUND.lock().unwrap().as_ref().map(|update| update.version.clone())
}

fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |time| time.as_secs())
}

fn tell(app: &AppHandle, text: String) {
    let _ = app.notification().builder().title("gately").body(text).show();
}

/// Checks when a day has passed, looking once an hour (the app may run for weeks, or sleep).
pub fn start(app: AppHandle) {
    thread::spawn(move || loop {
        let saved = app.path().app_data_dir().ok().map(|folder| folder.join("update-checked"));
        let last = saved.as_ref().and_then(|file| fs::read_to_string(file).ok()).and_then(|text| text.trim().parse().ok());
        if due(latest(last, LAST.load(Ordering::Relaxed)), now()) {
            // Saved before the attempt: until a release exists the answer is an error, and it still counts as the day's check.
            LAST.store(now(), Ordering::Relaxed);
            if let Some(file) = saved {
                let _ = file.parent().map(fs::create_dir_all);
                let _ = fs::write(file, now().to_string());
            }
            check_now(&app, false);
        }
        thread::sleep(Duration::from_secs(3600));
    });
}

/// Asks the public releases for a newer version. It waits for the answer, so call it
/// from a thread. Only the person's click (`by_hand`) says "up to date" or "could not check".
pub fn check_now(app: &AppHandle, by_hand: bool) {
    let result = match app.updater_builder().timeout(Duration::from_secs(30)).build() {
        Ok(updater) => tauri::async_runtime::block_on(updater.check()),
        Err(error) => Err(error),
    };
    match result {
        Ok(Some(update)) => {
            let version = update.version.clone();
            *FOUND.lock().unwrap() = Some(update);
            tray::refresh(app);
            tell(app, format!("gately {version} is ready. Install it from the gately icon's menu."));
        }
        Ok(None) if by_hand => tell(app, "gately is up to date.".into()),
        Err(_) if by_hand => tell(app, "Could not check for updates. Try again later.".into()),
        _ => {}
    }
}

/// Installs the update that was found, then starts gately again. It waits for the download, so call it from a thread.
pub fn install(app: &AppHandle) {
    if INSTALLING.swap(true, Ordering::SeqCst) {
        return tell(app, "gately is already downloading the update.".into());
    }
    try_install(app); // returns only when gately did not restart
    INSTALLING.store(false, Ordering::SeqCst);
}

fn try_install(app: &AppHandle) {
    if !may_install(tray::waiting(app)) {
        return tell(app, "Finish the waiting approval first, then install the update.".into());
    }
    let Some(mut update) = FOUND.lock().unwrap().clone() else { return };
    update.timeout = None; // the check's 30 seconds must not cut off a 50 MB download
    tell(app, format!("Downloading gately {}. gately restarts when it is ready.", update.version));
    let failed = |error| {
        let text = format!("Could not install the update: {error}. You can download the new version from the gately page.");
        tell(app, text);
    };
    let bytes = match tauri::async_runtime::block_on(update.download(|_, _| {}, || {})) {
        Ok(bytes) => bytes,
        Err(error) => return failed(error),
    };
    // The download takes a while: an approval may have started since. Restarting now would cut it off.
    if !may_install(tray::waiting(app)) {
        return tell(app, "Finish the waiting approval first, then install the update.".into());
    }
    match update.install(bytes) {
        Ok(()) => {
            crate::stop_helper(app);
            app.restart()
        }
        Err(error) => failed(error),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn checks_once_a_day() {
        assert!(due(None, 1_000));
        assert!(!due(Some(1_000), 1_000 + 86_399));
        assert!(due(Some(1_000), 1_000 + 86_400));
    }

    #[test]
    fn the_newer_of_the_file_and_memory_counts() {
        assert_eq!(None, latest(None, 0));
        assert_eq!(Some(5), latest(None, 5));
        assert_eq!(Some(9), latest(Some(9), 5));
        assert_eq!(Some(9), latest(Some(3), 9));
    }

    #[test]
    fn an_update_waits_while_an_approval_is_open() {
        assert!(may_install(0));
        assert!(!may_install(1));
    }
}
