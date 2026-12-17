//! The bundled gately: its Python and its code, started directly, never through a shell.
use serde::Deserialize;
use serde_json::Value;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;
use tauri::{AppHandle, Manager};

#[derive(Clone)]
pub struct Gately {
    python: PathBuf,
    main: PathBuf,
}

/// One approval that waits for the person, as `gately app watch` prints it.
#[derive(Deserialize, Clone, PartialEq, Debug)]
pub struct Waiting {
    pub run: String,
    pub link: String,
    pub opened: f64,
    pub text: String,
}

/// The approvals in one line from `gately app watch`, or None when the line is not one.
pub fn parse_waiting(line: &str) -> Option<Vec<Waiting>> {
    let mut data: Value = serde_json::from_str(line).ok()?;
    serde_json::from_value(data.get_mut("waiting")?.take()).ok()
}

impl Gately {
    pub fn new(app: &AppHandle) -> Gately {
        let dir = app.path().resource_dir().unwrap_or_default();
        let python = if cfg!(windows) {
            dir.join("python").join("python.exe")
        } else {
            dir.join("python").join("bin").join("python3")
        };
        Gately { python, main: dir.join("gately").join("gately_main.py") }
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut command = Command::new(&self.python);
        command.arg("-I").arg("-B").arg(&self.main).args(args);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        }
        command
    }

    /// Runs gately with `stdin` as its whole input and returns the last non-empty line it prints, read as JSON.
    /// The error is the last line gately wrote to stderr, or why it could not run.
    pub fn run_json(&self, args: &[&str], stdin: &str) -> Result<Value, String> {
        let mut child = self
            .command(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|error| error.to_string())?;
        // Dropping the pipe closes it: `setup --app` reads to the end. A gately that stopped early says why on stderr.
        if let Some(mut input) = child.stdin.take() {
            let _ = input.write_all(stdin.as_bytes());
        }
        let output = child.wait_with_output().map_err(|error| error.to_string())?;
        let last = |bytes: &[u8]| {
            String::from_utf8_lossy(bytes).lines().rev().map(str::trim).find(|line| !line.is_empty()).map(String::from)
        };
        match last(&output.stdout).and_then(|line| serde_json::from_str(&line).ok()) {
            Some(value) => Ok(value),
            None => Err(last(&output.stderr).unwrap_or_else(|| format!("it stopped ({})", output.status))),
        }
    }

    /// Runs `gately app watch` in a thread and calls `on_change` with each list it prints. Its stdin stays open
    /// while the app runs, so the helper ends with the app. It starts again 5 s after it stops.
    pub fn watch(&self, on_change: impl Fn(Vec<Waiting>) + Send + 'static) -> Arc<Mutex<Option<Child>>> {
        let helper = Arc::new(Mutex::new(None));
        let (gately, held) = (self.clone(), helper.clone());
        thread::spawn(move || loop {
            let started = gately.command(&["app", "watch"]).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn();
            if let Ok(mut child) = started {
                let stdout = child.stdout.take().expect("stdout is piped");
                *held.lock().unwrap() = Some(child);
                for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                    if let Some(now) = parse_waiting(&line) {
                        on_change(now);
                    }
                }
                if let Some(mut child) = held.lock().unwrap().take() {
                    let _ = child.kill();
                    let _ = child.wait();
                }
            }
            thread::sleep(Duration::from_secs(5));
        });
        helper
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_helpers_lines_are_read() {
        assert_eq!(Some(vec![]), parse_waiting(r#"{"waiting": []}"#));
        assert_eq!(None, parse_waiting("not json"));
    }

    #[test]
    fn gately_reads_its_input_to_the_end_and_its_last_line_is_the_answer() {
        let script = std::env::temp_dir().join(format!("gately-run-json-{}.py", std::process::id()));
        let code = "import json, sys\ndata = sys.stdin.read()\nif data == 'fail':\n    sys.exit('gately: it broke')\n\
                    print('first')\nprint(json.dumps({'got': data}))\nprint()\n";
        std::fs::write(&script, code).unwrap();
        let gately = Gately { python: "python3".into(), main: script.clone() };
        assert_eq!(Ok(serde_json::json!({"got": r#"{"port": 1}"#})), gately.run_json(&[], r#"{"port": 1}"#));
        assert_eq!(Err("gately: it broke".to_string()), gately.run_json(&[], "fail"));
        std::fs::remove_file(script).unwrap();
    }

    #[test]
    fn the_helper_is_heard_and_stopped() {
        let script = std::env::temp_dir().join(format!("gately-watch-{}.py", std::process::id()));
        std::fs::write(&script, "import sys\nprint('{\"waiting\": []}', flush=True)\nsys.stdin.read()\n").unwrap();
        let (sent, heard) = std::sync::mpsc::channel();
        let gately = Gately { python: "python3".into(), main: script.clone() };
        let helper = gately.watch(move |now| sent.send(now).unwrap());
        assert_eq!(Ok(vec![]), heard.recv_timeout(Duration::from_secs(20)));
        let mut child = helper.lock().unwrap().take().expect("the helper runs");
        child.kill().unwrap();
        child.wait().unwrap();
        std::fs::remove_file(script).unwrap();
    }
}
