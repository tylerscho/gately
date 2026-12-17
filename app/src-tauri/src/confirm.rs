//! The app's server on 127.0.0.1, behind a token. gately asks it whether this app runs (GET /ping).
use std::io::Read;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Instant;
use tauri::AppHandle;
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogResult};
use tauri_plugin_notification::NotificationExt;
use tiny_http::{Header, Request, Response, Server};

/// A server on a free port of 127.0.0.1, and that port.
pub fn bind() -> (Server, u16) {
    let server = Server::http("127.0.0.1:0").expect("gately could not listen on 127.0.0.1");
    let port = server.server_addr().to_ip().map_or(0, |address| address.port());
    (server, port)
}

/// 64 hex characters from the system's random numbers.
pub fn new_token() -> String {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).expect("gately could not get random numbers from the system");
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// The most a request may carry. gately escapes non-ASCII as \uXXXX, so 1,800 emoji and a long title come to about 25 KB.
const BODY_LIMIT: u64 = 32 * 1024;
const TEXT_LIMIT: usize = 1800;

#[derive(Debug)]
pub struct Ask {
    pub title: String,
    pub text: String,
    pub label: String,
    pub seconds: u64,
}

#[derive(Debug)]
pub enum Route {
    Ping,
    Confirm(Ask),
}

/// Checks a request in this order: token, host, path, size, shape. Nothing is shown to the person before all pass.
pub fn route(
    method: &str,
    path: &str,
    host: Option<&str>,
    auth: Option<&str>,
    body: &[u8],
    port: u16,
    token: &str,
) -> Result<Route, (u16, &'static str)> {
    if !auth.is_some_and(|given| same(given, &format!("Bearer {token}"))) {
        return Err((401, "no"));
    }
    if host != Some(format!("127.0.0.1:{port}").as_str()) {
        return Err((403, "no"));
    }
    match (method, path) {
        ("GET", "/ping") => return Ok(Route::Ping),
        ("POST", "/confirm") => {}
        _ => return Err((404, "no")),
    }
    if body.len() as u64 > BODY_LIMIT {
        return Err((413, "too big"));
    }
    let bad = (400, "bad question");
    let serde_json::Value::Object(map) = serde_json::from_slice(body).map_err(|_| bad)? else { return Err(bad) };
    if map.len() != 5 {
        return Err(bad);
    }
    let text_of = |key: &str| map.get(key).and_then(|value| value.as_str()).ok_or(bad);
    let (title, text, mode, label) = (text_of("title")?, text_of("text")?, text_of("mode")?, text_of("label")?);
    let seconds = map.get("seconds").and_then(|value| value.as_u64()).ok_or(bad)?;
    if mode != "two" {
        return Err((501, "only two buttons"));
    }
    if text.chars().count() > TEXT_LIMIT {
        return Err((413, "too long"));
    }
    if !(1..=200).contains(&title.chars().count()) || !(1..=40).contains(&label.chars().count()) || !(1..=3600).contains(&seconds) {
        return Err(bad);
    }
    Ok(Route::Confirm(Ask { title: title.into(), text: text.into(), label: label.into(), seconds }))
}

/// The label of the approving button, or "Cancel" for anything else (closing the dialog included).
pub fn pressed(result: &MessageDialogResult, label: &str) -> String {
    match result {
        MessageDialogResult::Ok => label.to_string(),
        MessageDialogResult::Custom(pressed) if pressed == label => label.to_string(),
        _ => "Cancel".to_string(),
    }
}

/// An answer after the time was up counts as Cancel, because gately has already stopped waiting.
pub fn outcome(pressed: &str, elapsed_secs: u64, seconds: u64) -> (String, bool) {
    if expired(elapsed_secs, seconds) {
        ("Cancel".to_string(), true)
    } else {
        (pressed.to_string(), false)
    }
}

/// True when the question's time ran out before its turn came.
pub fn expired(elapsed_secs: u64, seconds: u64) -> bool {
    elapsed_secs > seconds
}

pub fn reply(button: &str, gave_up: bool) -> String {
    format!(r#"{{"button":{},"gave_up":{gave_up},"text":""}}"#, serde_json::Value::from(button))
}

const TOO_LONG: &str = "That approval waited too long, so nothing was approved. Ask your AI to open it again.";

/// One dialog at a time. The wait for the turn counts against the question's time.
pub fn dialog(app: &AppHandle, ask: Ask) -> String {
    static ONE_AT_A_TIME: Mutex<()> = Mutex::new(());
    let started = Instant::now();
    let _turn = ONE_AT_A_TIME.lock().unwrap_or_else(|stale| stale.into_inner());
    if expired(started.elapsed().as_secs(), ask.seconds) {
        // gately has stopped waiting: showing the dialog could only end as Cancel.
        let _ = app.notification().builder().title("gately").body(TOO_LONG).show();
        return reply("Cancel", true);
    }
    let result = app
        .dialog()
        .message(ask.text)
        .title(ask.title)
        .buttons(MessageDialogButtons::OkCancelCustom(ask.label.clone(), "Cancel".to_string()))
        .blocking_show_with_result();
    let (button, gave_up) = outcome(&pressed(&result, &ask.label), started.elapsed().as_secs(), ask.seconds);
    if gave_up {
        let _ = app
            .notification()
            .builder()
            .title("gately")
            .body(TOO_LONG)
            .show();
    }
    reply(&button, gave_up)
}

/// Answers each request in its own thread. `ask` shows a question and returns gately's reply.
pub fn serve<F>(server: Server, port: u16, token: String, ask: F)
where
    F: Fn(Ask) -> String + Send + Sync + 'static,
{
    let (token, ask) = (Arc::new(token), Arc::new(ask));
    thread::spawn(move || {
        for request in server.incoming_requests() {
            let (token, ask) = (token.clone(), ask.clone());
            thread::spawn(move || answer(request, port, &token, &*ask));
        }
    });
}

fn answer(mut request: Request, port: u16, token: &str, ask: &dyn Fn(Ask) -> String) {
    let mut body = Vec::new();
    // One byte over the limit is enough for route to say 413.
    let _ = request.as_reader().take(BODY_LIMIT + 1).read_to_end(&mut body);
    let header = |name: &'static str| {
        request.headers().iter().find(|header| header.field.equiv(name)).map(|header| header.value.as_str())
    };
    let routed = route(request.method().as_str(), request.url(), header("Host"), header("Authorization"), &body, port, token);
    let (status, body) = match routed {
        Ok(Route::Ping) => (200, serde_json::json!({"app": "gately", "version": env!("CARGO_PKG_VERSION")}).to_string()),
        Ok(Route::Confirm(question)) => (200, ask(question)),
        Err((status, _)) => (status, String::new()),
    };
    let json = Header::from_bytes("Content-Type", "application/json").expect("a valid header");
    let _ = request.respond(Response::from_string(body).with_status_code(status).with_header(json));
}

/// Compares in constant time, so the token cannot be found by timing the answers.
fn same(given: &str, expected: &str) -> bool {
    given.len() == expected.len() && given.bytes().zip(expected.bytes()).fold(0, |diff, (a, b)| diff | (a ^ b)) == 0
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpStream;

    fn get(port: u16, path: &str, host: &str, token: &str) -> String {
        let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
        let headers = format!("Host: {host}\r\nAuthorization: Bearer {token}\r\nConnection: close\r\n");
        stream.write_all(format!("GET {path} HTTP/1.1\r\n{headers}\r\n").as_bytes()).unwrap();
        let mut answer = String::new();
        stream.read_to_string(&mut answer).unwrap();
        answer
    }

    #[test]
    fn only_gately_with_the_token_gets_an_answer() {
        let (server, port) = bind();
        let token = new_token();
        assert_eq!(64, token.len());
        assert!(token.chars().all(|c| c.is_ascii_hexdigit()));
        serve(server, port, token.clone(), |_| unreachable!("this test never asks"));
        let host = format!("127.0.0.1:{port}");
        let ok = get(port, "/ping", &host, &token);
        assert!(ok.starts_with("HTTP/1.1 200"), "{ok}");
        assert!(ok.ends_with(&format!(r#"{{"app":"gately","version":"{}"}}"#, env!("CARGO_PKG_VERSION"))), "{ok}");
        assert!(get(port, "/ping", &host, &"0".repeat(64)).starts_with("HTTP/1.1 401"));
        assert!(get(port, "/ping", &format!("localhost:{port}"), &token).starts_with("HTTP/1.1 403"));
        assert!(get(port, "/confirm", &host, &token).starts_with("HTTP/1.1 404"));
    }

    const T: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    fn ask(body: &str) -> Result<Route, (u16, &'static str)> {
        route("POST", "/confirm", Some("127.0.0.1:4000"), Some(&format!("Bearer {T}")), body.as_bytes(), 4000, T)
    }
    const GOOD: &str = r#"{"title":"gately: Confirm: approve","text":"Approve?","mode":"two","label":"Approve","seconds":900}"#;

    #[test]
    fn the_token_is_needed() {
        assert_eq!(401, route("GET", "/ping", Some("127.0.0.1:4000"), None, b"", 4000, T).unwrap_err().0);
        assert_eq!(401, route("GET", "/ping", Some("127.0.0.1:4000"), Some("Bearer nope"), b"", 4000, T).unwrap_err().0);
    }
    #[test]
    fn only_this_address_may_call() {
        for host in [Some("localhost:4000"), Some("127.0.0.1:4001"), Some("evil.example"), None] {
            assert_eq!(403, route("POST", "/confirm", host, Some(&format!("Bearer {T}")), GOOD.as_bytes(), 4000, T).unwrap_err().0);
        }
    }
    #[test]
    fn a_two_button_question_is_read() {
        assert!(matches!(ask(GOOD), Ok(Route::Confirm(a)) if a.label == "Approve" && a.seconds == 900));
    }
    #[test]
    fn three_buttons_text_boxes_and_long_text_are_declined() {
        assert_eq!(501, ask(&GOOD.replace(r#""two""#, r#""three""#)).unwrap_err().0);
        assert_eq!(501, ask(&GOOD.replace(r#""two""#, r#""field""#)).unwrap_err().0);
        assert_eq!(413, ask(&GOOD.replace("Approve?", &"x".repeat(1801))).unwrap_err().0);
        assert!(ask(&GOOD.replace("Approve?", &"é".repeat(1800))).is_ok());
    }
    #[test]
    fn bad_questions_are_refused() {
        for body in ["{}".to_string(), GOOD.replace(r#","seconds":900"#, ""), GOOD.replace("900", "0"), GOOD.replace("900", "3601"),
                     GOOD.replace(r#""label":"Approve""#, r#""label":"""#), GOOD.replace("}", r#","more":1}"#)] {
            assert_eq!(400, ask(&body).unwrap_err().0, "{body}");
        }
        assert_eq!(413, ask(&" ".repeat(33 * 1024)).unwrap_err().0);
    }
    #[test]
    fn only_the_label_approves() {
        assert_eq!("Approve", pressed(&MessageDialogResult::Ok, "Approve"));
        assert_eq!("Approve", pressed(&MessageDialogResult::Custom("Approve".into()), "Approve"));
        for other in [MessageDialogResult::Cancel, MessageDialogResult::Yes, MessageDialogResult::No,
                      MessageDialogResult::Custom("Cancel".into())] {
            assert_eq!("Cancel", pressed(&other, "Approve"));
        }
    }
    #[test]
    fn a_late_answer_is_cancel() {
        assert_eq!(("Cancel".to_string(), true), outcome("Approve", 901, 900));
        assert_eq!(("Approve".to_string(), false), outcome("Approve", 899, 900));
    }
    #[test]
    fn a_question_that_waited_out_its_time_is_not_shown() {
        assert!(!expired(899, 900));
        assert!(!expired(900, 900));
        assert!(expired(901, 900));
    }
    #[test]
    fn a_good_question_gets_gatelys_reply_over_the_socket() {
        let (server, port) = bind();
        let token = new_token();
        serve(server, port, token.clone(), |ask| reply(&ask.label, false));
        let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
        let head = format!("POST /confirm HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", GOOD.len());
        stream.write_all(head.as_bytes()).unwrap();
        stream.write_all(GOOD.as_bytes()).unwrap();
        let mut answer = String::new();
        stream.read_to_string(&mut answer).unwrap();
        assert!(answer.starts_with("HTTP/1.1 200"), "{answer}");
        assert!(answer.ends_with(r#"{"button":"Approve","gave_up":false,"text":""}"#), "{answer}");
    }
    #[test]
    fn the_size_limit_fits_what_gately_sends() {
        // json.dumps escapes each emoji as two \uXXXX units: 12 bytes per character.
        let body = format!(r#"{{"title":"{}","text":"{}","mode":"two","label":"Approve","seconds":900}}"#, "t".repeat(200), r"\ud83d\ude00".repeat(1800));
        assert!(body.len() as u64 <= BODY_LIMIT, "{}", body.len());
        assert!(matches!(ask(&body), Ok(Route::Confirm(a)) if a.text.chars().count() == 1800));
    }
    #[test]
    fn the_reply_is_exactly_what_gately_accepts() {
        assert_eq!(r#"{"button":"Approve","gave_up":false,"text":""}"#, reply("Approve", false));
    }
}
