use crate::i18n::tr;
use serde_json::{json, Value};
use std::io;
use std::net::{Ipv4Addr, TcpListener};
use std::os::windows::io::OwnedHandle;
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use ureq::Agent;
use windows_sys::Win32::System::Threading::{BELOW_NORMAL_PRIORITY_CLASS, CREATE_NO_WINDOW};

const MODEL_FILE: &str = "models/Hy-MT3-7B-Q4_K_M.gguf";

const CUDA_SERVER: &str = "bin/llama-cuda/llama-server.exe";
const CPU_SERVER: &str = "bin/llama/llama-server.exe";

fn cooldown(duration: Duration) -> Duration {
    duration.mul_f64(1.5).min(Duration::from_secs(3))
}

struct RunningServer {
    child: Child,
    port: u16,
    job: OwnedHandle,
}

#[derive(Clone, Default)]
pub struct StopHandle(Arc<Mutex<Option<RunningServer>>>);

impl StopHandle {
    pub fn stop(&self) {
        let mut slot = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(mut running) = slot.take() {
            // The job also owns any descendants. Release it before starting a replacement.
            drop(running.job);
            let _ = running.child.kill();
            let _ = running.child.wait();
        }
    }

    fn running_port(&self) -> Result<Option<u16>, String> {
        let mut slot = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(running) = slot.as_mut() {
            if running
                .child
                .try_wait()
                .map_err(|e| e.to_string())?
                .is_none()
            {
                return Ok(Some(running.port));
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

#[cfg(test)]
type TestSpawn = fn(bool, u16, &str) -> io::Result<Child>;

pub struct Server {
    root: PathBuf,
    process: StopHandle,
    http: Agent,
    state: State,
    authorization: String,
    cuda: bool,
    next_request: Option<Instant>,
    #[cfg(test)]
    test_spawn: Option<TestSpawn>,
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

fn wait_until(deadline: Instant, cancelled: &AtomicBool) -> Result<(), String> {
    while let Some(delay) = deadline.checked_duration_since(Instant::now()) {
        check(cancelled)?;
        thread::sleep(delay.min(Duration::from_millis(40)));
    }
    check(cancelled)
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
        let cuda = root.join(CUDA_SERVER).is_file()
            && root.join("bin/llama-cuda/ggml-cuda.dll").is_file()
            && std::env::var_os("FOLIOLINGO_CPU_ONLY").is_none();
        Self {
            root,
            cuda,
            next_request: None,
            #[cfg(test)]
            test_spawn: None,
            process: StopHandle::default(),
            http: Agent::new_with_config(config),
            state: State::Idle,
            authorization: String::new(),
        }
    }

    pub fn stop_handle(&self) -> StopHandle {
        self.process.clone()
    }

    pub(crate) fn reset(&mut self) {
        self.process.stop();
        self.state = State::Idle;
        self.authorization.clear();
        self.next_request = None;
    }

    fn command(&self, port: u16, key: &str) -> Command {
        let executable = if self.cuda { CUDA_SERVER } else { CPU_SERVER };
        let mut command = Command::new(self.root.join(executable));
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
            .args([
                "-c",
                "4096",
                "-np",
                "1",
                "-ngl",
                if self.cuda { "auto" } else { "0" },
                "--cache-ram",
                "256",
            ])
            .args([
                "-t",
                "3",
                "-tb",
                "3",
                "--prio",
                "-1",
                "--poll",
                "0",
                "--poll-batch",
                "0",
            ])
            .args(["-fa", "on", "-b", "256", "-ub", "128", "--reasoning", "off"])
            .args(["--no-webui", "--offline", "--log-disable", "--jinja"])
            .creation_flags(CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS)
            .stdin(Stdio::null());
        command
    }

    fn spawn(&self, port: u16, key: &str) -> io::Result<Child> {
        #[cfg(test)]
        if let Some(spawn) = self.test_spawn {
            return spawn(self.cuda, port, key);
        }
        self.command(port, key)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
    }

    fn start_private(&mut self, cancelled: &AtomicBool) -> Result<u16, String> {
        let mut slot = self.process.0.lock().unwrap_or_else(|e| e.into_inner());
        check(cancelled)?;
        if !self.root.join(MODEL_FILE).is_file() {
            return Err(tr(
                "Файл models/Hy-MT3-7B-Q4_K_M.gguf отсутствует. Перезапустите FolioLingo.",
            )
            .into());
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
        let mut child = self
            .spawn(port, &key)
            .map_err(|e| format!("{} {e}", tr("Ошибка запуска llama-server.exe.")))?;
        let job = crate::files::helper_job(&child).map_err(|e| {
            let _ = child.kill();
            let _ = child.wait();
            format!("{} {e}", tr("Ошибка запуска llama-server.exe."))
        })?;
        self.authorization = format!("Bearer {key}");
        *slot = Some(RunningServer { child, port, job });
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
        loop {
            match self.load(cancelled) {
                Ok(()) => return Ok(()),
                Err(err) => {
                    self.reset();
                    check(cancelled)?;
                    if !self.cuda {
                        return Err(err);
                    }
                    self.cuda = false;
                }
            }
        }
    }

    fn load(&mut self, cancelled: &AtomicBool) -> Result<(), String> {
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
            wait_until(Instant::now() + Duration::from_millis(350), cancelled)?;
        }
        Err(tr("Переводчик не успел загрузиться за три минуты.").into())
    }

    pub fn chat(
        &mut self,
        system: &str,
        text: &str,
        cancelled: &AtomicBool,
    ) -> Result<String, String> {
        let reply = self.request(system, text, cancelled);
        if reply.is_err() && matches!(self.state, State::Ready(_)) {
            self.reset();
        }
        reply
    }

    fn request(
        &mut self,
        system: &str,
        text: &str,
        cancelled: &AtomicBool,
    ) -> Result<String, String> {
        check(cancelled)?;
        if matches!(self.state, State::TimedOut) {
            self.ensure_ready(cancelled)?;
        }
        let State::Ready(mut port) = self.state else {
            return Err(tr("Переводчик ещё не загружен.").into());
        };
        let mut payload = crate::hy_mt::payload(system, text);
        if let Some(next) = self.next_request.take() {
            wait_until(next, cancelled)?;
        }
        let mut retries = 0;
        let mut reconnects = 0;
        loop {
            check(cancelled)?;
            if self.process.running_port()? != Some(port) {
                if reconnects >= 2 {
                    return Err(tr("Переводчик недоступен. Запустите перевод ещё раз.").into());
                }
                // A previously ready CUDA process crashed. Do not start CUDA again.
                check(cancelled)?;
                self.cuda = false;
                self.ensure_ready(cancelled)?;
                let State::Ready(new_port) = self.state else {
                    unreachable!()
                };
                port = new_port;
                reconnects += 1;
            }
            check(cancelled)?;
            let client = self.http.clone();
            let data = payload.clone();
            let authorization = self.authorization.clone();
            let started = Instant::now();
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
                Reply::Text(text) => {
                    if self.cuda {
                        self.next_request = Some(Instant::now() + cooldown(started.elapsed()));
                    }
                    return Ok(crate::hy_mt::normalize(text));
                }
                Reply::Disconnected if reconnects < 2 => {
                    check(cancelled)?;
                    if (!self.cuda || reconnects == 0)
                        && self.process.running_port()? == Some(port)
                        && self.has_model(port)
                    {
                        reconnects += 1;
                    } else {
                        self.reset();
                    }
                    wait_until(Instant::now() + Duration::from_millis(120), cancelled)?;
                }
                Reply::Disconnected => return Err(tr("Соединение с переводчиком прервано.").into()),
                Reply::TimedOut => {
                    self.reset();
                    self.cuda = false;
                    self.state = State::TimedOut;
                    check(cancelled)?;
                    return Ok(String::new());
                }
                Reply::Status(400 | 422) if payload["response_format"]["type"] == "json_schema" => {
                    payload["response_format"] = json!({"type":"json_object"});
                }
                Reply::Status(429 | 502 | 503 | 504) if retries < 2 => {
                    retries += 1;
                    wait_until(Instant::now() + Duration::from_secs(retries), cancelled)?;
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

enum Reply {
    Disconnected,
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
        .header("Connection", "close")
        .config()
        .timeout_global(Some(timeout))
        .build()
        .send_json(payload)
    {
        Ok(response) => response,
        Err(e) if timed_out(&e) => return Ok(Reply::TimedOut),
        Err(ureq::Error::Io(_)) => return Ok(Reply::Disconnected),
        Err(e) => return Err(format!("{} {e}", tr("Нет ответа от переводчика."))),
    };
    let status = response.status().as_u16();
    if !matches!(status, 200 | 400 | 413 | 422) {
        return Ok(Reply::Status(status));
    }
    let bytes = match response.body_mut().read_to_vec() {
        Ok(bytes) => bytes,
        Err(e) if timed_out(&e) => return Ok(Reply::TimedOut),
        Err(ureq::Error::Io(_)) => return Ok(Reply::Disconnected),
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
    use std::io::{BufRead, BufReader, Read, Write};

    fn fake_child(mode: &str, port: u16, key: &str) -> io::Result<Child> {
        Command::new(std::env::current_exe()?)
            .args(["--exact", "server::tests::fake_engine"])
            .env("FOLIOLINGO_TEST_ENGINE", mode)
            .env("FOLIOLINGO_TEST_PORT", port.to_string())
            .env("FOLIOLINGO_TEST_KEY", key)
            .creation_flags(CREATE_NO_WINDOW)
            .stdout(Stdio::null())
            .spawn()
    }

    // Exercise the real Windows child, cancellation and HTTP code without a model.
    #[test]
    fn fake_engine() {
        let Ok(mode) = std::env::var("FOLIOLINGO_TEST_ENGINE") else {
            return;
        };
        let port: u16 = std::env::var("FOLIOLINGO_TEST_PORT")
            .unwrap()
            .parse()
            .unwrap();
        let key = std::env::var("FOLIOLINGO_TEST_KEY").unwrap();
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, port)).unwrap();
        let mut posts = 0;
        'clients: for stream in listener.incoming() {
            let mut socket = stream.unwrap();
            let mut reader = BufReader::new(&socket);
            let mut headers = String::new();
            while !headers.ends_with("\r\n\r\n") {
                match reader.read_line(&mut headers) {
                    Ok(0) => continue 'clients,
                    Ok(_) => {}
                    Err(err) if peer_closed(&err) => continue 'clients,
                    Err(err) => panic!("request headers: {err}"),
                }
            }
            assert!(headers.contains(&format!("Bearer {key}")));
            let body = if headers.starts_with("GET /v1/models ") {
                r#"{"data":[{"id":"foliolingo"}]}"#
            } else {
                assert!(headers.starts_with("POST /v1/chat/completions "));
                let size: usize = headers
                    .to_lowercase()
                    .lines()
                    .find_map(|s| s.strip_prefix("content-length: "))
                    .unwrap()
                    .parse()
                    .unwrap();
                reader.read_exact(&mut vec![0; size]).unwrap();
                posts += 1;
                match mode.as_str() {
                    "exit" => return,
                    "disconnect-all" => continue,
                    "disconnect" if posts == 1 => continue,
                    "truncated" if posts == 1 => {
                        write!(socket, "HTTP/1.1 200 OK\r\nContent-Length: 42\r\n\r\n{{").unwrap();
                        continue;
                    }
                    "stall" => {
                        thread::sleep(Duration::from_secs(10));
                        return;
                    }
                    _ => r#"{"choices":[{"message":{"content":"ok"}}]}"#,
                }
            };
            if let Err(err) = write!(
                socket,
                "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{body}",
                body.len()
            ) {
                assert!(
                    headers.starts_with("GET /v1/models ") && peer_closed(&err),
                    "{err}"
                );
            }
        }
    }

    fn peer_closed(err: &io::Error) -> bool {
        matches!(
            err.kind(),
            io::ErrorKind::ConnectionAborted
                | io::ErrorKind::ConnectionReset
                | io::ErrorKind::BrokenPipe
        )
    }

    fn fake_server(root: &std::path::Path, spawn: TestSpawn) -> Server {
        std::fs::create_dir(root.join("models")).unwrap();
        std::fs::write(root.join(MODEL_FILE), []).unwrap();
        let mut server = Server::new(root.to_owned());
        server.cuda = true;
        server.test_spawn = Some(spawn);
        server.ensure_ready(&AtomicBool::new(false)).unwrap();
        server
    }

    #[test]
    fn abandoned_probe_does_not_terminate_the_test_engine() {
        let root = tempfile::tempdir().unwrap();
        let mut server = fake_server(root.path(), |_, port, key| fake_child("ok", port, key));
        let port = server.process.running_port().unwrap().unwrap();
        drop(std::net::TcpStream::connect((Ipv4Addr::LOCALHOST, port)).unwrap());
        assert_eq!(
            server.chat("", "test", &AtomicBool::new(false)).unwrap(),
            "ok"
        );
        assert_eq!(server.process.running_port().unwrap(), Some(port));
        assert!(server.cuda);
    }

    #[test]
    fn retries_disconnects_before_and_during_body_on_the_same_healthy_server() {
        let cases: [TestSpawn; 2] = [
            |_, port, key| fake_child("disconnect", port, key),
            |_, port, key| fake_child("truncated", port, key),
        ];
        for spawn in cases {
            let root = tempfile::tempdir().unwrap();
            let mut server = fake_server(root.path(), spawn);
            let key = server.authorization.clone();
            assert_eq!(
                server.chat("", "test", &AtomicBool::new(false)).unwrap(),
                "ok"
            );
            assert!(server.cuda);
            assert_eq!(server.authorization, key);
        }
    }

    #[test]
    fn cuda_startup_failure_loads_cpu() {
        let root = tempfile::tempdir().unwrap();
        let mut server = fake_server(root.path(), |cuda, port, key| {
            if cuda {
                return Err(io::ErrorKind::NotFound.into());
            }
            fake_child("ok", port, key)
        });
        assert!(!server.cuda);
        assert_eq!(
            server.chat("", "test", &AtomicBool::new(false)).unwrap(),
            "ok"
        );
    }

    #[test]
    fn dead_or_repeatedly_disconnecting_cuda_is_replaced_by_cpu_with_fresh_credentials() {
        let cases: [TestSpawn; 2] = [
            |cuda, port, key| fake_child(if cuda { "exit" } else { "ok" }, port, key),
            |cuda, port, key| fake_child(if cuda { "disconnect-all" } else { "ok" }, port, key),
        ];
        for spawn in cases {
            let root = tempfile::tempdir().unwrap();
            let mut server = fake_server(root.path(), spawn);
            let key = server.authorization.clone();
            assert_eq!(
                server.chat("", "test", &AtomicBool::new(false)).unwrap(),
                "ok"
            );
            assert!(!server.cuda);
            assert_ne!(server.authorization, key);
            let stop = server.stop_handle();
            drop(server);
            assert!(stop.running_port().unwrap().is_none());
        }
    }

    #[test]
    fn repeated_exits_are_bounded_and_release_the_child() {
        use std::sync::atomic::AtomicUsize;
        static LAUNCHES: AtomicUsize = AtomicUsize::new(0);
        let root = tempfile::tempdir().unwrap();
        let mut server = fake_server(root.path(), |_, port, key| {
            assert!(LAUNCHES.fetch_add(1, Ordering::Relaxed) < 3);
            fake_child("exit", port, key)
        });
        assert!(server.chat("", "test", &AtomicBool::new(false)).is_err());
        assert_eq!(LAUNCHES.load(Ordering::Relaxed), 3);
        assert!(!server.cuda);
        assert!(server.process.running_port().unwrap().is_none());
        assert!(server.authorization.is_empty());
    }

    #[test]
    fn cancelling_an_inflight_request_does_not_restart_or_disable_cuda() {
        let root = tempfile::tempdir().unwrap();
        let mut server = fake_server(root.path(), |_, port, key| fake_child("stall", port, key));
        let cancel = AtomicBool::new(false);
        thread::scope(|scope| {
            scope.spawn(|| {
                thread::sleep(Duration::from_millis(150));
                cancel.store(true, Ordering::Release);
            });
            assert_eq!(
                server.chat("", "test", &cancel).unwrap_err(),
                tr("Перевод отменён.")
            );
        });
        assert!(server.cuda);
        assert!(server.process.running_port().unwrap().is_none());
        assert!(server.authorization.is_empty());
    }

    #[test]
    fn gpu_cooldown_is_proportional_and_bounded() {
        assert_eq!(
            cooldown(Duration::from_millis(200)),
            Duration::from_millis(300)
        );
        assert_eq!(cooldown(Duration::from_secs(12)), Duration::from_secs(3));
    }

    #[test]
    fn cuda_uses_a_separate_server_and_one_queue() {
        let mut server = Server::new(PathBuf::from("test-root"));
        server.cuda = true;
        let cmd = server.command(37201, "test-key");
        assert!(std::path::Path::new(cmd.get_program()).ends_with(CUDA_SERVER));
        let args = cmd.get_args().collect::<Vec<_>>();
        assert!(args.windows(2).any(|a| a == ["-ngl", "auto"]));
        assert!(args.windows(2).any(|a| a == ["-np", "1"]));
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
        let root = tempfile::tempdir().unwrap();
        let mut server = fake_server(root.path(), |_, port, key| fake_child("stall", port, key));
        server.http = Agent::new_with_config(
            Agent::config_builder()
                .proxy(None)
                .timeout_global(Some(Duration::from_millis(200)))
                .build(),
        );
        let cancelled = AtomicBool::new(false);
        let text = r#"{"lines":{"1":"Where?"}}"#;
        assert_eq!(server.chat("", text, &cancelled).unwrap(), "");
        assert!(matches!(server.state, State::TimedOut));
        assert!(!server.cuda);
        assert!(server.process.0.lock().unwrap().is_none());
        assert!(server.authorization.is_empty());
        cancelled.store(true, Ordering::Release);
        assert!(server.chat("", text, &cancelled).is_err());
        assert!(matches!(server.state, State::TimedOut));
        cancelled.store(false, Ordering::Release);
        drop(root);
        let missing = server.chat("", text, &cancelled).unwrap_err();
        assert!(missing.contains("Hy-MT3-7B-Q4_K_M.gguf"));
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
                r"C:\Программа 1\models/Hy-MT3-7B-Q4_K_M.gguf",
                "--alias",
                "foliolingo",
                "--host",
                "127.0.0.1",
                "--port",
                "49721",
                "-c",
                "4096",
                "-np",
                "1",
                "-ngl",
                "0",
                "--cache-ram",
                "256",
                "-t",
                "3",
                "-tb",
                "3",
                "--prio",
                "-1",
                "--poll",
                "0",
                "--poll-batch",
                "0",
                "-fa",
                "on",
                "-b",
                "256",
                "-ub",
                "128",
                "--reasoning",
                "off",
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
