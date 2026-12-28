
use crate::i18n::tr;
use serde_json::{json, Value};
use std::fs::{self, OpenOptions};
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

const SHARED_PORT: u16 = 8080;
const MODEL_FILE: &str = "models/translation.gguf";

fn free_vram_mib() -> Option<u32> {
    let windows = std::env::var_os("SystemRoot")?;
    let utility = PathBuf::from(windows).join("System32/nvidia-smi.exe");
    if !utility.is_file() {
        return None;
    }
    let Ok(mut probe) = Command::new(utility)
        .args(["--query-gpu=memory.free", "--format=csv,noheader,nounits"])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
    else {
        return None;
    };
    let deadline = Instant::now() + Duration::from_secs(2);
    while Instant::now() < deadline {
        match probe.try_wait() {
            Ok(Some(status)) if status.success() => {
                return probe.wait_with_output().ok().and_then(|output| {
                    String::from_utf8_lossy(&output.stdout)
                        .lines()
                        .filter_map(|v| v.trim().parse::<u32>().ok())
                        .max()
                });
            }
            Ok(Some(_)) => return None,
            Err(_) => break,
            Ok(None) => thread::sleep(Duration::from_millis(30)),
        }
    }
    let _ = probe.kill();
    let _ = probe.wait();
    None
}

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

pub struct Server {
    root: PathBuf,
    process: StopHandle,
    http: Agent,
    ready: Option<u16>,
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
            .timeout_global(Some(Duration::from_secs(420)))
            .build();
        Self {
            root,
            process: StopHandle::default(),
            http: Agent::new_with_config(config),
            ready: None,
        }
    }

    pub fn stop_handle(&self) -> StopHandle {
        self.process.clone()
    }

    fn spawn(&self, port: u16) -> io::Result<Child> {
        let logs = self.root.join("logs");
        fs::create_dir_all(&logs)?;
        let log = OpenOptions::new()
            .create(true)
            .append(true)
            .open(logs.join("manga-translator.log"))?;
        let mut command = Command::new(self.root.join("bin/llama/llama-server.exe"));
        let free = free_vram_mib();
        let cache = std::env::var("LLAMA_ARG_MOE_CACHE_MIB")
            .ok()
            .and_then(|s| s.parse::<u32>().ok())
            .unwrap_or(0);
        if free.is_some_and(|mb| mb < 4096u32.saturating_add(cache)) {
            command.env("LLAMA_ARG_MOE_CACHE_MIB", "0");
        }
        if free.is_some_and(|mb| mb < 4096) {
            command
                .env("CUDA_VISIBLE_DEVICES", "-1")
                .args(["-ngl", "0"]);
        } else {
            command.args(["-ngl", "24", "--n-cpu-moe", "99"]);
        }
        command
            .current_dir(&self.root)
            .arg("-m")
            .arg(self.root.join(MODEL_FILE))
            .args(["--alias", "foliolingo", "--host", "127.0.0.1", "--port"])
            .arg(port.to_string())
            .args(["-c", "12288", "-np", "1"])
            .args(["-t", "10", "--jinja", "-rea", "off", "-fa", "on"])
            .args(["-ctk", "q8_0", "-ctv", "q8_0", "-lm", "mmap", "-lzm", "on"])
            .creation_flags(CREATE_NO_WINDOW)
            .stdin(Stdio::null())
            .stdout(log.try_clone()?)
            .stderr(log)
            .spawn()
    }

    fn start_private(&self, cancelled: &AtomicBool) -> Result<u16, String> {
        let mut slot = self.process.0.lock().unwrap_or_else(|e| e.into_inner());
        check(cancelled)?;
        if !self.root.join(MODEL_FILE).is_file() {
            return Err(tr("Запустите службу перевода или добавьте models/translation.gguf.").into());
        }
        let port = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
            .and_then(|listener| listener.local_addr())
            .map_err(|e| format!("{} {e}", tr("Не удалось выбрать локальный порт.")))?
            .port();
        let child = self
            .spawn(port)
            .map_err(|e| format!("{} {e}", tr("Ошибка запуска llama-server.exe.")))?;
        *slot = Some((child, port));
        Ok(port)
    }

    fn has_model(&self, port: u16) -> bool {
        let Ok(mut response) = self
            .http
            .get(format!("http://127.0.0.1:{port}/v1/models"))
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
        self.ready = None;
        check(cancelled)?;
        let port = match self.process.running_port()? {
            Some(port) => port,
            None if self.has_model(SHARED_PORT) => {
                check(cancelled)?;
                self.ready = Some(SHARED_PORT);
                return Ok(());
            }
            None => self.start_private(cancelled)?,
        };
        let deadline = Instant::now() + Duration::from_secs(180);
        while Instant::now() < deadline {
            check(cancelled)?;
            let available = self.has_model(port);
            check(cancelled)?;
            if self.process.running_port()? != Some(port) {
                return Err(
                    tr("Не удалось загрузить переводчик. См. logs/manga-translator.log.").into(),
                );
            }
            if available {
                self.ready = Some(port);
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
        let port = self.ready.ok_or(tr("Переводчик ещё не загружен."))?;
        let mut payload = json!({
            "model": "foliolingo", "temperature": 0.1, "max_tokens": 4096,
            "response_format": translation_format(text),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text}
            ]
        });
        let mut retries = 0;
        loop {
            check(cancelled)?;
            if (port == SHARED_PORT && !self.has_model(port))
                || (port != SHARED_PORT && self.process.running_port()? != Some(port))
            {
                return Err(tr("Переводчик недоступен. Запустите перевод ещё раз.").into());
            }
            check(cancelled)?;
            let client = self.http.clone();
            let data = payload.clone();
            let (tx, rx) = mpsc::channel();
            thread::spawn(move || {
                let _ = tx.send(post(&client, port, &data));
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

fn translation_format(message: &str) -> Value {
    let request = serde_json::from_str::<Value>(message).unwrap_or_default();
    let Some(lines) = request["lines"].as_object().filter(|m| !m.is_empty()) else {
        return json!({"type":"json_object"});
    };
    let ids: Vec<_> = lines.keys().collect();
    let fields: serde_json::Map<_, _> = lines
        .keys()
        .map(|id| (id.clone(), json!({"type":"string","minLength":1})))
        .collect();
    json!({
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
                    "uncertain": {"type":"array","items":{"type":"string","enum":ids}}
                },
                "required":["lines","uncertain"]
            }
        }
    })
}

enum Reply {
    Text(String),
    Status(u16),
}

fn advertises_engine(info: &Value) -> bool {
    info["data"]
        .as_array()
        .is_some_and(|models| models.iter().any(|model| model["id"] == "foliolingo"))
}

fn post(client: &Agent, port: u16, payload: &Value) -> Result<Reply, String> {
    let mut response = client
        .post(format!("http://127.0.0.1:{port}/v1/chat/completions"))
        .send_json(payload)
        .map_err(|e| format!("{} {e}", tr("Нет ответа от переводчика.")))?;
    let status = response.status().as_u16();
    if status != 200 {
        return Ok(Reply::Status(status));
    }
    let result = response
        .body_mut()
        .read_json::<Value>()
        .map_err(|_| tr("Некорректный ответ переводчика."))?;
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
        let formatted = translation_format(r#"{"lines":{"9":"Hello","3":"Goodbye"}}"#);
        let fields = &formatted["json_schema"]["schema"]["properties"];
        let required = fields["lines"]["required"].as_array().unwrap();
        assert_eq!(required.len(), 2);
        assert!(required.contains(&json!("9")) && required.contains(&json!("3")));
        assert_eq!(
            fields["uncertain"]["items"]["enum"],
            fields["lines"]["required"]
        );
        assert_eq!(fields["lines"]["additionalProperties"], false);
        assert!(!formatted.to_string().contains("Hello"));
    }

    #[test]
    fn only_reuse_servers_with_the_expected_model() {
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
