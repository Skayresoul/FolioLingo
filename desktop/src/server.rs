use crate::i18n::tr;
use serde_json::{json, Value};
use std::io;
use std::net::{Ipv4Addr, TcpListener};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use ureq::Agent;
use windows_sys::Win32::System::Threading::CREATE_NO_WINDOW;

const MODEL_FILE: &str = "models/translation.gguf";

#[derive(Clone, Default)]
pub struct StopHandle(Arc<Mutex<Option<(Child, u16)>>>);

impl StopHandle {
    pub fn stop(&self) {
        let mut slot = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if let Some((mut child, _)) = slot.take() {
            if child.kill().is_ok() {
                let _ = child.wait();
            }
        }
    }

    fn running_port(&self) -> Result<Option<u16>, String> {
        let mut slot = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if let Some((child, port)) = slot.as_mut() {
            if child.try_wait().map_err(|e| e.to_string())?.is_none() {
                return Ok(Some(*port));
            }
            *slot = None;
        }
        Ok(None)
    }
}

enum State {
    Idle,
    Ready(u16),
    TimedOut,
}

pub struct Server {
    root: PathBuf,
    process: StopHandle,
    http: Agent,
    state: State,
    authorization: String,
}

impl Drop for Server {
    fn drop(&mut self) {
        self.process.stop();
    }
}

fn check(cancelled: &AtomicBool) -> Result<(), String> {
    if cancelled.load(Ordering::Acquire) {
        return Err(tr("Перевод отменён.").into());
    }
    Ok(())
}

impl Server {
    pub fn new(root: PathBuf) -> Self {
        let config = Agent::config_builder()
            .proxy(None)
            .max_redirects(0)
            .http_status_as_error(false)
            .timeout_connect(Some(Duration::from_secs(4)))
            .timeout_global(Some(Duration::from_secs(180)))
            .build();
        Self {
            root,
            process: StopHandle::default(),
            http: Agent::new_with_config(config),
            state: State::Idle,
            authorization: String::new(),
        }
    }

    pub fn stop_handle(&self) -> StopHandle {
        self.process.clone()
    }

    fn command(&self, port: u16, key: &str) -> Command {
        let mut command = Command::new(self.root.join("bin/llama/llama-server.exe"));
        for (name, _) in std::env::vars_os() {
            if name
                .as_encoded_bytes()
                .get(..6)
                .is_some_and(|s| s.eq_ignore_ascii_case(b"LLAMA_"))
            {
                command.env_remove(name);
            }
        }
        command
            .env("LLAMA_API_KEY", key)
            .current_dir(&self.root)
            .arg("-m")
            .arg(self.root.join(MODEL_FILE))
            .args(["--alias", "foliolingo", "--host", "127.0.0.1", "--port"])
            .arg(port.to_string())
            .args(["-c", "8192", "-np", "1", "-ngl", "0"])
            .args(["--no-webui", "--offline", "--log-disable", "--jinja"])
            .creation_flags(CREATE_NO_WINDOW)
            .stdin(Stdio::null());
        command
    }

    fn spawn(&self, port: u16, key: &str) -> io::Result<Child> {
        self.command(port, key)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
    }

    fn start_private(&mut self, cancelled: &AtomicBool) -> Result<u16, String> {
        let mut slot = self.process.0.lock().unwrap_or_else(|e| e.into_inner());
        check(cancelled)?;
        if !self.root.join(MODEL_FILE).is_file() {
            return Err(
                tr("Файл models/translation.gguf отсутствует. Перезапустите FolioLingo.").into(),
            );
        }
        let port = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
            .and_then(|listener| listener.local_addr())
            .map_err(|e| format!("{} {e}", tr("Не удалось выбрать локальный порт.")))?
            .port();
        let mut bytes = [0u8; 32];
        getrandom::fill(&mut bytes)
            .map_err(|e| format!("{} {e}", tr("Ошибка запуска llama-server.exe.")))?;
        let key = bytes
            .as_chunks::<16>()
            .0
            .iter()
            .map(|chunk| format!("{:032x}", u128::from_ne_bytes(*chunk)))
            .collect::<String>();
        let child = self
            .spawn(port, &key)
            .map_err(|e| format!("{} {e}", tr("Ошибка запуска llama-server.exe.")))?;
        self.authorization = format!("Bearer {key}");
        *slot = Some((child, port));
        Ok(port)
    }

    fn has_model(&self, port: u16) -> bool {
        let Ok(mut response) = self
            .http
            .get(format!("http://127.0.0.1:{port}/v1/models"))
            .header("Authorization", self.authorization.as_str())
            .config()
            .timeout_global(Some(Duration::from_millis(900)))
            .build()
            .call()
        else {
            return false;
        };
        response.status().as_u16() == 200
            && response
                .body_mut()
                .read_json::<Value>()
                .is_ok_and(|value| advertises_engine(&value))
    }

    pub fn ensure_ready(&mut self, cancelled: &AtomicBool) -> Result<(), String> {
        self.state = State::Idle;
        check(cancelled)?;
        let port = match self.process.running_port()? {
            Some(port) => port,
            None => self.start_private(cancelled)?,
        };
        let deadline = Instant::now() + Duration::from_secs(180);
        while Instant::now() < deadline {
            check(cancelled)?;
            let available = self.has_model(port);
            check(cancelled)?;
            if self.process.running_port()? != Some(port) {
                return Err(
                    tr("Не удалось загрузить переводчик. Проверьте свободную память и перезапустите FolioLingo.").into(),
                );
            }
            if available {
                self.state = State::Ready(port);
                return Ok(());
            }
            thread::sleep(Duration::from_millis(350));
        }
        self.process.stop();
        Err(tr("Переводчик не успел загрузиться за три минуты.").into())
    }

    pub fn chat(
        &mut self,
        system: &str,
        text: &str,
        cancelled: &AtomicBool,
    ) -> Result<String, String> {
        check(cancelled)?;
        if matches!(self.state, State::TimedOut) {
            self.ensure_ready(cancelled)?;
        }
        let State::Ready(port) = self.state else {
            return Err(tr("Переводчик ещё не загружен.").into());
        };
        let (format, max_tokens) = translation_options(text);
        let mut payload = json!({
            "model": "foliolingo", "temperature": 0.1, "max_tokens": max_tokens,
            "repeat_penalty": 1.08, "repeat_last_n": 64,
            "response_format": format,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text}
            ]
        });
        let mut retries = 0;
        loop {
            check(cancelled)?;
            if self.process.running_port()? != Some(port) {
                return Err(tr("Переводчик недоступен. Запустите перевод ещё раз.").into());
            }
            check(cancelled)?;
            let client = self.http.clone();
            let data = payload.clone();
            let authorization = self.authorization.clone();
            let (tx, rx) = mpsc::channel();
            thread::spawn(move || {
                let _ = tx.send(post(&client, port, &data, &authorization));
            });
            let response = loop {
                check(cancelled)?;
                match rx.recv_timeout(Duration::from_millis(100)) {
                    Ok(reply) => break reply,
                    Err(mpsc::RecvTimeoutError::Timeout) => continue,
                    Err(_) => return Err(tr("Соединение с переводчиком прервано.").into()),
                }
            };
            check(cancelled)?;
            match response? {
                Reply::Text(text) => return Ok(text),
                Reply::TimedOut => {
                    self.process.stop();
                    self.authorization.clear();
                    self.state = State::TimedOut;
                    check(cancelled)?;
                    return Ok(String::new());
                }
                Reply::Status(400 | 422) if payload["response_format"]["type"] == "json_schema" => {
                    payload["response_format"] = json!({"type":"json_object"});
                }
                Reply::Status(429 | 502 | 503 | 504) if retries < 2 => {
                    retries += 1;
                    thread::sleep(Duration::from_secs(retries));
                }
                Reply::Status(status) => {
                    return Err(format!(
                        "{} {status}. {}",
                        tr("Сервер перевода ответил HTTP"),
                        tr("Проверьте движок перевода и контекст.")
                    ));
                }
            }
        }
    }
}

fn translation_options(message: &str) -> (Value, usize) {
    let request = serde_json::from_str::<Value>(message).unwrap_or_default();
    let Some(lines) = request["lines"].as_object().filter(|m| !m.is_empty()) else {
        return (json!({"type":"json_object"}), 512);
    };
    let ids: Vec<_> = lines.keys().collect();
    let chars: usize = lines
        .values()
        .filter_map(Value::as_str)
        .map(|s| s.chars().count())
        .sum();
    let max_tokens = (128 + 20 * ids.len() + 3 * chars).clamp(256, 3072);
    let fields: serde_json::Map<_, _> = lines
        .keys()
        .map(|id| (id.clone(), json!({"type":"string","minLength":1})))
        .collect();
    let format = json!({
        "type": "json_schema",
        "json_schema": {
            "name": "translation", "strict": true,
            "schema": {
                "type":"object", "additionalProperties":false,
                "properties": {
                    "lines": {
                        "type": "object", "properties": fields, "required": ids,
                        "additionalProperties": false
                    },
                    "uncertain": {"type":"array","maxItems":ids.len(),"items":{"type":"string","enum":ids}}
                },
                "required":["lines","uncertain"]
            }
        }
    });
    (format, max_tokens)
}

enum Reply {
    Text(String),
    Status(u16),
    TimedOut,
}

fn advertises_engine(info: &Value) -> bool {
    info["data"]
        .as_array()
        .is_some_and(|models| models.iter().any(|model| model["id"] == "foliolingo"))
}

fn context_overflow(body: &Value) -> bool {
    let error = &body["error"];
    let overflow = |value: &Value| {
        matches!(
            value.as_str(),
            Some("exceed_context_size_error" | "context_length_exceeded")
        )
    };
    let message = error["message"]
        .as_str()
        .unwrap_or_default()
        .to_ascii_lowercase();
    overflow(&error["type"])
        || overflow(&error["code"])
        || message.contains("exceeds the available context size")
        || message.contains("maximum context length")
}

fn timed_out(err: &ureq::Error) -> bool {
    matches!(err, ureq::Error::Timeout(_))
        || matches!(err, ureq::Error::Io(e) if e.kind() == io::ErrorKind::TimedOut)
}

fn post(client: &Agent, port: u16, payload: &Value, authorization: &str) -> Result<Reply, String> {
    let budget = Duration::from_secs(45 + payload["max_tokens"].as_u64().unwrap_or(0) / 8);
    let timeout = client
        .config()
        .timeouts()
        .global
        .map_or(budget, |limit| limit.min(budget));
    let mut response = match client
        .post(format!("http://127.0.0.1:{port}/v1/chat/completions"))
        .header("Authorization", authorization)
        .config()
        .timeout_global(Some(timeout))
        .build()
        .send_json(payload)
    {
        Ok(response) => response,
        Err(e) if timed_out(&e) => return Ok(Reply::TimedOut),
        Err(e) => return Err(format!("{} {e}", tr("Нет ответа от переводчика."))),
    };
    let status = response.status().as_u16();
    if !matches!(status, 200 | 400 | 413 | 422) {
        return Ok(Reply::Status(status));
    }
    let bytes = match response.body_mut().read_to_vec() {
        Ok(bytes) => bytes,
        Err(e) if timed_out(&e) => return Ok(Reply::TimedOut),
        Err(_) if status != 200 => return Ok(Reply::Status(status)),
        Err(_) => return Err(tr("Некорректный ответ переводчика.").into()),
    };
    let result = serde_json::from_slice::<Value>(&bytes);
    if status != 200 {
        if result.as_ref().is_ok_and(context_overflow) {
            return Ok(Reply::Text(String::new()));
        }
        return Ok(Reply::Status(status));
    }
    let result = result.map_err(|_| tr("Некорректный ответ переводчика."))?;
    completion(&result).map(Reply::Text)
}

fn completion(response: &Value) -> Result<String, String> {
    let choice = &response["choices"][0];
    if choice["finish_reason"] == "length" {
        return Ok(String::new());
    }
    choice["message"]["content"]
        .as_str()
        .map(str::to_owned)
        .ok_or_else(|| tr("Переводчик не вернул текст.").into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn generation_requires_each_original_id_without_copying_dialogue() {
        let (formatted, tokens) = translation_options(r#"{"lines":{"9":"Hello","3":"Goodbye"}}"#);
        assert_eq!(tokens, 256);
        let fields = &formatted["json_schema"]["schema"]["properties"];
        let required = fields["lines"]["required"].as_array().unwrap();
        assert_eq!(required.len(), 2);
        assert!(required.contains(&json!("9")) && required.contains(&json!("3")));
        assert_eq!(
            fields["uncertain"]["items"]["enum"],
            fields["lines"]["required"]
        );
        assert_eq!(fields["lines"]["additionalProperties"], false);
        assert_eq!(fields["uncertain"]["maxItems"], 2);
        assert!(!formatted.to_string().contains("Hello"));
    }

    #[test]
    fn generation_budget_follows_only_the_requested_dialogue() {
        let budget = |n: usize| {
            let message = json!({"lines":{"1":"駅".repeat(n)}, "previous":["a".repeat(900)]});
            translation_options(&message.to_string()).1
        };
        assert_eq!(budget(5), 256);
        assert!(budget(120) > budget(5));
        assert_eq!(budget(1600), 3072);
    }

    #[test]
    fn only_context_errors_request_a_smaller_batch() {
        assert!(context_overflow(
            &json!({"error":{"type":"exceed_context_size_error"}})
        ));
        assert!(context_overflow(
            &json!({"error":{"code":"context_length_exceeded"}})
        ));
        assert!(context_overflow(
            &json!({"error":{"message":"request exceeds the available context size"}})
        ));
        assert!(!context_overflow(
            &json!({"error":{"message":"unsupported json_schema"}})
        ));
        assert!(!context_overflow(&json!({"error":{"code":400}})));
    }

    #[test]
    fn stalled_chat_releases_its_own_child_and_defers_restart() {
        const CHILD: &str = "FOLIOLINGO_STALLED_TEST_CHILD";
        if std::env::var_os(CHILD).is_some() {
            thread::sleep(Duration::from_secs(10));
            return;
        }
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let root = tempfile::tempdir().unwrap();
        let mut server = Server::new(root.path().to_owned());
        server.http = Agent::new_with_config(
            Agent::config_builder()
                .proxy(None)
                .timeout_global(Some(Duration::from_millis(200)))
                .build(),
        );
        let child = Command::new(std::env::current_exe().unwrap())
            .arg("stalled_chat_releases_its_own_child_and_defers_restart")
            .env(CHILD, "1")
            .creation_flags(CREATE_NO_WINDOW)
            .stdout(Stdio::null())
            .spawn()
            .unwrap();
        *server.process.0.lock().unwrap() = Some((child, port));
        server.state = State::Ready(port);
        server.authorization = "Bearer synthetic-key".into();
        let cancelled = AtomicBool::new(false);
        let text = r#"{"lines":{"1":"Where?"}}"#;
        assert_eq!(server.chat("", text, &cancelled).unwrap(), "");
        assert!(matches!(server.state, State::TimedOut));
        assert!(server.process.0.lock().unwrap().is_none());
        assert!(server.authorization.is_empty());
        cancelled.store(true, Ordering::Release);
        assert!(server.chat("", text, &cancelled).is_err());
        assert!(matches!(server.state, State::TimedOut));
        cancelled.store(false, Ordering::Release);
        let missing = server.chat("", text, &cancelled).unwrap_err();
        assert!(missing.contains("translation.gguf"));
        assert!(matches!(server.state, State::Idle));
    }

    #[test]
    fn cpu_server_uses_a_private_loopback_port_and_standard_options() {
        let server = Server::new(PathBuf::from(r"C:\Программа 1"));
        let command = server.command(49721, "synthetic-key");
        assert!(command
            .get_envs()
            .any(|(name, value)| name == "LLAMA_API_KEY"
                && value.is_some_and(|s| s == "synthetic-key")));
        assert!(command.get_envs().all(|(name, value)| {
            let name = name.to_string_lossy().to_ascii_uppercase();
            !name.starts_with("LLAMA_") || name == "LLAMA_API_KEY" || value.is_none()
        }));
        let args = command
            .get_args()
            .map(|s| s.to_string_lossy())
            .collect::<Vec<_>>();
        assert_eq!(
            args,
            [
                "-m",
                r"C:\Программа 1\models/translation.gguf",
                "--alias",
                "foliolingo",
                "--host",
                "127.0.0.1",
                "--port",
                "49721",
                "-c",
                "8192",
                "-np",
                "1",
                "-ngl",
                "0",
                "--no-webui",
                "--offline",
                "--log-disable",
                "--jinja"
            ]
        );
    }

    #[test]
    #[ignore = "requires the local CPU translation engine"]
    fn private_engine_returns_structured_text() {
        let root = std::env::var_os("FOLIOLINGO_ENGINE_ROOT")
            .map(PathBuf::from)
            .unwrap_or_else(crate::project_root);
        let mut server = Server::new(root);
        let cancel = AtomicBool::new(false);
        server.ensure_ready(&cancel).unwrap();
        let State::Ready(port) = server.state else {
            panic!("translation engine did not start");
        };
        let anonymous = server
            .http
            .get(format!("http://127.0.0.1:{port}/v1/models"))
            .call()
            .unwrap();
        assert_eq!(anonymous.status().as_u16(), 401);
        let reply = server.chat(
            "Translate the lines to Russian. Return JSON with lines and uncertain. Use an empty list if all lines are clear.",
            r#"{"lines":{"1":"The train leaves at nine."}}"#,
            &cancel
        ).unwrap();
        let result: Value = serde_json::from_str(&reply).unwrap();
        assert!(result["lines"]["1"]
            .as_str()
            .is_some_and(|s| s.chars().any(|c| ('а'..='я').contains(&c))));
        assert!(result["uncertain"].is_array());
    }

    #[test]
    fn only_accept_the_expected_model() {
        assert!(!advertises_engine(&json!({"message": "Hello"})));
        assert!(!advertises_engine(&json!({"data": [{"id": "other"}]})));
        assert!(advertises_engine(
            &json!({"data": [{"id": "other"}, {"id": "foliolingo"}]})
        ));
    }

    #[test]
    fn extracts_content_and_discards_truncated_responses() {
        let mut response = json!({"choices": [{"message": {"content": "Привет!"}}]});
        assert_eq!(completion(&response).unwrap(), "Привет!");
        response["choices"][0]["finish_reason"] = json!("length");
        assert_eq!(completion(&response).unwrap(), "");
        assert!(completion(&json!({"choices": []})).is_err());
    }

    #[test]
    fn cancelled_job_never_starts_a_model() {
        let cancelled = AtomicBool::new(true);
        let mut server = Server::new(PathBuf::new());
        assert!(server.ensure_ready(&cancelled).is_err());
        assert!(server.chat("", "", &cancelled).is_err());
        server.stop_handle().stop();
    }
}
