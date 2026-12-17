//! The menu bar icon, its menu, and the windows that show gately's pages.
use crate::gately::Waiting;
use std::collections::HashMap;
use std::sync::{LazyLock, Mutex};
use tauri::image::Image;
use tauri::menu::{CheckMenuItemBuilder, Menu, MenuBuilder, MenuItemBuilder};
use tauri::tray::{TrayIcon, TrayIconBuilder};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_autostart::ManagerExt as _;
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_opener::OpenerExt;
use url::Url;

const TRAY: &str = "gately";
const ICON: &[u8] = include_bytes!("../icons/tray.png");
const ICON_WAITING: &[u8] = include_bytes!("../icons/tray-waiting.png");

/// The approvals that wait now, as the menu shows them.
#[derive(Default)]
struct Shown(Mutex<Vec<Waiting>>);

pub fn build(app: &AppHandle) -> tauri::Result<TrayIcon> {
    app.manage(Shown::default());
    TrayIconBuilder::with_id(TRAY)
        .icon_templated(Image::from_bytes(ICON)?)
        .menu(&menu(app, &[])?)
        .build(app)
}

fn menu(app: &AppHandle, waiting: &[Waiting]) -> tauri::Result<Menu<tauri::Wry>> {
    let mut menu = MenuBuilder::new(app);
    for approval in waiting {
        let text: String = approval.text.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(50).collect();
        menu = menu.text(format!("open:{}", approval.run), format!("Open: {text}"));
    }
    if !waiting.is_empty() {
        menu = menu.separator();
    }
    let version = format!("gately {}: checks for updates once a day", app.package_info().version);
    let login = app.autolaunch().is_enabled().unwrap_or(false);
    menu.text("taste", "Your taste")
        .text("guides", "Guides")
        .separator()
        .item(&MenuItemBuilder::with_id("version", version).enabled(false).build(app)?)
        .text("updates", crate::updates::found().map_or("Check for updates".into(), |version| format!("Install gately {version}")))
        .item(&CheckMenuItemBuilder::with_id("login", "Open at login").checked(login).build(app)?)
        .separator()
        .text("quit", "Quit")
        .build()
}

/// Which approvals to open (new runs, or asked again with a new `opened`) and which runs' windows to close.
pub fn changes(previous: &HashMap<String, f64>, now: &[Waiting]) -> (Vec<Waiting>, Vec<String>) {
    let open = now.iter().filter(|approval| previous.get(&approval.run) != Some(&approval.opened)).cloned().collect();
    let close = previous.keys().filter(|run| !now.iter().any(|approval| &approval.run == *run)).cloned().collect();
    (open, close)
}

/// Shows what `gately app watch` printed: opens and closes approval windows, and sets the icon and the menu.
pub fn update(app: &AppHandle, now: Vec<Waiting>) {
    let previous: HashMap<String, f64> = {
        let shown = app.state::<Shown>();
        let mut shown = shown.0.lock().unwrap();
        let previous = shown.iter().map(|approval| (approval.run.clone(), approval.opened)).collect();
        *shown = now.clone();
        previous
    };
    let (open, close) = changes(&previous, &now);
    for approval in open {
        open_window(app, &label_for(&approval.run), &approval.link, "gately: approval");
        let _ = app.notification().builder().title("A plan is waiting for you").body(approval.text).show();
    }
    for run in close {
        if let Some(window) = app.get_webview_window(&label_for(&run)) {
            let _ = window.close();
        }
    }
    if let Some(tray) = app.tray_by_id(TRAY) {
        let icon = Image::from_bytes(if now.is_empty() { ICON } else { ICON_WAITING });
        let _ = icon.and_then(|icon| tray.set_icon_templated(Some(icon)));
        let _ = menu(app, &now).and_then(|menu| tray.set_menu(Some(menu)));
    }
}

/// How many approvals wait now.
pub fn waiting(app: &AppHandle) -> usize {
    app.state::<Shown>().0.lock().unwrap().len()
}

/// Builds the menu again from what is true now: the waiting approvals, the update, and the login tick.
pub fn refresh(app: &AppHandle) {
    let now = app.state::<Shown>().0.lock().unwrap().clone();
    if let Some(tray) = app.tray_by_id(TRAY) {
        let _ = menu(app, &now).and_then(|menu| tray.set_menu(Some(menu)));
    }
}

/// Opens the window of a waiting approval again, from the menu.
pub fn open_approval(app: &AppHandle, run: &str) {
    let found = app.state::<Shown>().0.lock().unwrap().iter().find(|approval| approval.run == run).cloned();
    if let Some(approval) = found {
        open_window(app, &label_for(&approval.run), &approval.link, "gately: approval");
    }
}

pub fn label_for(run: &str) -> String {
    let safe: String = run.chars().filter(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '-').collect();
    format!("approval-{safe}")
}

/// The server each window shows, by label. Its navigation guard reads this, so it follows the window to a new server.
// shortcut: entries stay after their window closes (a few bytes per run); clear them if that ever adds up.
static STARTS: LazyLock<Mutex<HashMap<String, Url>>> = LazyLock::new(Default::default);

/// Creates the window, or brings it to the front, loading `url` only when gately's page server has moved (a reload
/// on the same server would lose what the person was doing). The window shows only gately's own server: any other
/// navigation is cancelled, even one a design in an iframe starts by itself. Only a click on a link that opens a new
/// window (target="_blank") goes to the person's browser.
pub fn open_window(app: &AppHandle, label: &str, url: &str, title: &str) {
    let Ok(start) = Url::parse(url) else { return };
    if !allowed(&start, &start) {
        return; // a link from ~/.gately that is not gately's own server
    }
    if let Some(window) = app.get_webview_window(label) {
        if moved(window.url().ok().as_ref(), &start) {
            STARTS.lock().unwrap().insert(label.to_string(), start.clone());
            let _ = window.navigate(start);
        }
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
        return;
    }
    STARTS.lock().unwrap().insert(label.to_string(), start.clone());
    let (guarded, browser) = (label.to_string(), app.clone());
    let built = WebviewWindowBuilder::new(app, label, WebviewUrl::External(start))
        .title(title)
        .inner_size(1100.0, 800.0)
        .on_navigation(move |next| stays(&guarded, next))
        .on_new_window(move |next, _| {
            in_browser(&browser, &next);
            NewWindowResponse::Deny
        })
        .build();
    // An Accessory app is not active, so a new window may open behind other apps.
    if let Ok(window) = built {
        let _ = window.set_focus();
    }
}

/// Whether a window showing `current` must load `start`: it is on another server, or its address is unknown.
fn moved(current: Option<&Url>, start: &Url) -> bool {
    !current.is_some_and(|current| allowed(current, start))
}

/// The navigation guard of the window `label`: only its own server.
fn stays(label: &str, next: &Url) -> bool {
    STARTS.lock().unwrap().get(label).is_some_and(|start| allowed(start, next))
}

/// Opens an http(s) or mailto address in the person's browser or mail app.
fn in_browser(app: &AppHandle, url: &Url) {
    if matches!(url.scheme(), "http" | "https" | "mailto") {
        let _ = app.opener().open_url(url.as_str(), None::<&str>);
    }
}

/// True only for gately's own server: http on 127.0.0.1, on the port the window started on.
pub fn allowed(start: &Url, next: &Url) -> bool {
    next.scheme() == "http"
        && next.host_str() == Some("127.0.0.1")
        && next.port_or_known_default() == start.port_or_known_default()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gately::Waiting;
    use std::collections::HashMap;
    use url::Url;

    #[test]
    fn pages_stay_on_their_own_server() {
        let start = Url::parse("http://127.0.0.1:5000/t/x/").unwrap();
        assert!(allowed(&start, &Url::parse("http://127.0.0.1:5000/t/x/files/a.html").unwrap()));
        for other in ["http://127.0.0.1:5001/", "http://localhost:5000/", "https://example.com/", "file:///etc/passwd"] {
            assert!(!allowed(&start, &Url::parse(other).unwrap()), "{other}");
        }
    }

    #[test]
    fn approvals_open_once_reopen_when_asked_and_close_when_done() {
        let a = Waiting { run: "a".into(), link: "l".into(), opened: 1.0, text: "t".into() };
        let (open, close) = changes(&HashMap::new(), &[a.clone()]);
        assert_eq!((vec![a.clone()], vec![] as Vec<String>), (open, close));
        let seen = HashMap::from([("a".to_string(), 1.0)]);
        assert!(changes(&seen, &[a.clone()]).0.is_empty());
        assert_eq!(1, changes(&seen, &[Waiting { opened: 2.0, ..a.clone() }]).0.len());
        assert_eq!(vec!["a".to_string()], changes(&seen, &[]).1);
    }

    #[test]
    fn a_window_follows_its_server_when_it_moves() {
        let old = Url::parse("http://127.0.0.1:5000/t/x/").unwrap();
        let new = Url::parse("http://127.0.0.1:6000/t/y/").unwrap();
        assert!(!moved(Some(&Url::parse("http://127.0.0.1:5000/t/x/files/a.html").unwrap()), &old));
        assert!(moved(Some(&old), &new));
        assert!(moved(None, &old));
        assert!(!stays("test-window", &old), "a window gately did not open goes nowhere");
        STARTS.lock().unwrap().insert("test-window".into(), old.clone());
        assert!(stays("test-window", &old) && !stays("test-window", &new));
        STARTS.lock().unwrap().insert("test-window".into(), new.clone());
        assert!(stays("test-window", &new) && !stays("test-window", &old));
        assert!(!stays("test-window", &Url::parse("https://example.com/").unwrap()));
    }

    #[test]
    fn window_labels_are_safe() {
        assert_eq!("approval-study-timer_1x", label_for("study-timer_1/../x?"));
    }
}
