use crate::i18n::tr;
use crate::{jobs::Lettering, Page};
use serde::Deserialize;
use serde_json::{json, Value};
use std::fs;
use std::io::{self, BufRead, BufReader, Write};
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::os::windows::process::CommandExt;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::time::Duration;
use windows_sys::Win32::System::{JobObjects::*, Threading::CREATE_NO_WINDOW};

type Document = (Vec<Page>, Vec<String>, Option<Value>);

fn extension(path: &Path) -> String {
    path.extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase()
}

fn valid_layout(layout: Option<&Value>, pages: &[Page]) -> bool {
    layout
        .and_then(|data| data.get("pages"))
        .and_then(Value::as_array)
        .is_some_and(|plan| {
            plan.len() == pages.len()
                && plan.iter().zip(pages).all(|(item, page)| {
                    item["number"].as_u64() == Some(page.number as u64) && item["groups"].is_array()
                })
        })
}

fn check(cancelled: &AtomicBool) -> Result<(), String> {
    if cancelled.load(Ordering::Relaxed) {
        Err(tr("Операция отменена.").into())
    } else {
        Ok(())
    }
}

fn decode(bytes: Vec<u8>) -> Result<String, String> {
    let text = match bytes.as_slice() {
        [0xff, 0xfe, rest @ ..] | [0xfe, 0xff, rest @ ..] => {
            let (pairs, trailing) = rest.as_chunks::<2>();
            if !trailing.is_empty() {
                return Err(tr("Повреждённый файл UTF-16.").into());
            }
            let words = pairs.iter().map(|p| {
                if bytes[0] == 0xff {
                    u16::from_le_bytes(*p)
                } else {
                    u16::from_be_bytes(*p)
                }
            });
            char::decode_utf16(words)
                .collect::<Result<String, _>>()
                .map_err(|_| tr("Повреждённый файл UTF-16."))?
        }
        _ => {
            let mut s = String::from_utf8(bytes)
                .map_err(|_| tr("Сохраните текст в UTF-8 или UTF-16 с отметкой BOM."))?;
            if s.starts_with('\u{feff}') {
                s.remove(0);
            }
            s
        }
    };
    if text.contains('\0') || text.trim().is_empty() {
        return Err(tr("В файле нет читаемого текста.").into());
    }
    Ok(text)
}

fn bubble_request(
    path: &Path,
    original: &Path,
    layout: &Value,
    pages: &[Page],
    target: &str,
    lettering: Lettering,
) -> Value {
    let font = match lettering.font {
        1 => "bold",
        2 => "classic",
        _ => "comic",
    };
    let scale = match lettering.size {
        0 => 0.85,
        2 => 1.15,
        3 => 1.30,
        _ => 1.0,
    };
    json!({
        "op":"bubbles", "path":path, "original":original,
        "layout":layout, "items":pages, "target":target, "font":font, "scale":scale,
    })
}

pub struct Converter<'a> {
    root: &'a Path,
    worker: Option<Worker>,
}
impl<'a> Converter<'a> {
    pub fn new(root: &'a Path) -> Self {
        Self { root, worker: None }
    }
    pub fn merge(
        &mut self,
        paths: &[std::path::PathBuf],
        output: &Path,
        cancel: &AtomicBool,
        progress: impl FnMut(usize, usize),
    ) -> Result<(), String> {
        let paths = paths
            .iter()
            .map(std::path::absolute)
            .collect::<io::Result<Vec<_>>>()
            .map_err(|e| e.to_string())?;
        let output = std::path::absolute(output).map_err(|e| e.to_string())?;
        self.helper(
            json!({"op":"merge","paths":paths,"path":output}),
            cancel,
            progress,
        )?;
        Ok(())
    }
    fn helper(
        &mut self,
        request: Value,
        cancelled: &AtomicBool,
        progress: impl FnMut(usize, usize),
    ) -> Result<Document, String> {
        check(cancelled)?;
        if self.worker.is_none() {
            self.worker = Some(Worker::new(self.root)?);
        }
        let result = self
            .worker
            .as_ref()
            .unwrap()
            .call(request, cancelled, progress);
        if result.is_err() {
            self.worker = None;
        }
        result
    }
    pub fn read(
        &mut self,
        path: &Path,
        source: &str,
        cancelled: &AtomicBool,
        mut progress: impl FnMut(usize, usize),
    ) -> Result<Document, String> {
        check(cancelled)?;
        if !path.is_dir() && matches!(extension(path).as_str(), "txt" | "md") {
            let text = decode(
                fs::read(path).map_err(|e| format!("{} {e}", tr("Не удалось прочитать файл.")))?,
            )?;
            let pages: Vec<Page> = text
                .split('\x0c')
                .enumerate()
                .map(|(i, s)| Page {
                    number: i + 1,
                    text: s.into(),
                })
                .collect();
            check(cancelled)?;
            progress(pages.len(), pages.len());
            return Ok((pages, vec![], None));
        }
        let path = std::path::absolute(path).map_err(|e| e.to_string())?;
        let (pages, notes, layout) = self.helper(
            json!({"op":"read", "path":path, "source":source, "with_layout":true}),
            cancelled,
            progress,
        )?;
        if (path.is_dir() || extension(&path) != "json") && !valid_layout(layout.as_ref(), &pages) {
            return Err(tr("Для сохранения нужны разметка страниц и перевод.").into());
        }
        Ok((pages, notes, layout))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn save_bubbles(
        &mut self,
        path: &Path,
        original: &Path,
        layout: &Value,
        pages: &[Page],
        target: &str,
        lettering: Lettering,
        cancelled: &AtomicBool,
        progress: impl FnMut(usize, usize),
    ) -> Result<Vec<String>, String> {
        check(cancelled)?;
        if extension(path) != "pdf" {
            return Err(tr("Для перевода в облачках выберите файл PDF.").into());
        }
        if layout.is_null() || !pages.iter().any(|p| !p.text.trim().is_empty()) {
            return Err(tr("Для сохранения нужны разметка страниц и перевод.").into());
        }
        let path = std::path::absolute(path).map_err(|e| e.to_string())?;
        let original = std::path::absolute(original).map_err(|e| e.to_string())?;
        if path == original
            || path
                .canonicalize()
                .is_ok_and(|p| original.canonicalize().is_ok_and(|o| o == p))
        {
            return Err(tr("Выберите другое имя, чтобы сохранить оригинал.").into());
        }
        let (_, notes, _) = self.helper(
            bubble_request(&path, &original, layout, pages, target, lettering),
            cancelled,
            progress,
        )?;
        Ok(notes)
    }

    pub fn save(
        &mut self,
        path: &Path,
        pages: &[Page],
        cancelled: &AtomicBool,
    ) -> Result<(), String> {
        check(cancelled)?;
        if !pages.iter().any(|p| !p.text.trim().is_empty()) {
            return Err(tr("Нет перевода для сохранения.").into());
        }
        match extension(path).as_str() {
            "pdf" => {
                let path = std::path::absolute(path).map_err(|e| e.to_string())?;
                self.helper(
                    json!({"op":"save", "path":path, "items":pages}),
                    cancelled,
                    |_, _| {},
                )?;
                Ok(())
            }
            "txt" | "md" => {
                let parent = path
                    .parent()
                    .filter(|p| !p.as_os_str().is_empty())
                    .unwrap_or(Path::new("."));
                let fail = |e: io::Error| format!("{} {e}", tr("Не удалось сохранить файл."));
                let mut temp = tempfile::NamedTempFile::new_in(parent).map_err(fail)?;
                for (i, page) in pages.iter().enumerate() {
                    check(cancelled)?;
                    if i != 0 {
                        temp.write_all(b"\x0c").map_err(fail)?;
                    }
                    temp.write_all(page.text.as_bytes()).map_err(fail)?;
                }
                temp.as_file().sync_all().map_err(fail)?;
                check(cancelled)?;
                temp.persist(path).map_err(|e| fail(e.error))?;
                Ok(())
            }
            _ => Err(tr("Выберите формат TXT, MD или PDF.").into()),
        }
    }
}

pub(crate) fn helper_job(child: &Child) -> io::Result<OwnedHandle> {
    let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    unsafe {
        let raw = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if raw.is_null() {
            return Err(io::Error::last_os_error());
        }
        let job = OwnedHandle::from_raw_handle(raw);
        if SetInformationJobObject(
            raw,
            JobObjectExtendedLimitInformation,
            std::ptr::from_ref(&limits).cast(),
            size_of_val(&limits) as u32,
        ) == 0
            || AssignProcessToJobObject(raw, child.as_raw_handle()) == 0
        {
            return Err(io::Error::last_os_error());
        }
        Ok(job)
    }
}

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "lowercase")]
enum Reply {
    Progress {
        index: usize,
        total: usize,
    },
    Result {
        items: Vec<Page>,
        notes: Vec<String>,
        layout: Option<Value>,
    },
    Error {
        message: String,
    },
}

struct Worker {
    _job: OwnedHandle,
    commands: mpsc::Sender<Value>,
    replies: mpsc::Receiver<Reply>,
}

impl Worker {
    fn new(root: &Path) -> Result<Self, String> {
        if !root.join("manga_translator/desktop_worker.py").is_file() {
            return Err(
                tr("Для этого формата нужна папка проекта с модулем manga_translator.").into(),
            );
        }
        let python = std::env::var_os("MANGA_PYTHON")
            .filter(|s| !s.is_empty())
            .or_else(|| {
                let bundled = root.join(".venv/Scripts/python.exe");
                bundled.is_file().then(|| bundled.into_os_string())
            })
            .unwrap_or_else(|| "python.exe".into());
        let mut child = Command::new(python)
            .args(["-X", "utf8", "-u", "-m", "manga_translator.desktop_worker"])
            .current_dir(root)
            .creation_flags(CREATE_NO_WINDOW)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| {
                format!(
                    "{} {e}",
                    tr("Не удалось запустить Python. Проверьте MANGA_PYTHON.")
                )
            })?;
        let job = helper_job(&child).map_err(|e| {
            let _ = child.kill();
            let _ = child.wait();
            format!("{} {e}", tr("Не удалось запустить обработчик файлов."))
        })?;
        let mut input = child.stdin.take().unwrap();
        let output = child.stdout.take().unwrap();

        let (commands, requests) = mpsc::channel::<Value>();
        let (tx, replies) = mpsc::channel();
        std::thread::spawn(move || {
            let mut lines = BufReader::new(output).lines();
            for request in requests {
                if writeln!(input, "{request}").is_err() {
                    return;
                }
                loop {
                    let Some(Ok(line)) = lines.next() else {
                        return;
                    };
                    let Ok(reply) = serde_json::from_str::<Reply>(&line) else {
                        return;
                    };
                    let done = !matches!(reply, Reply::Progress { .. });
                    if tx.send(reply).is_err() {
                        return;
                    }
                    if done {
                        break;
                    }
                }
            }
        });
        Ok(Self {
            _job: job,
            commands,
            replies,
        })
    }
    fn call(
        &self,
        request: Value,
        cancelled: &AtomicBool,
        mut progress: impl FnMut(usize, usize),
    ) -> Result<Document, String> {
        self.commands
            .send(request)
            .map_err(|_| tr("Программа чтения документов завершилась."))?;
        loop {
            check(cancelled)?;
            match self.replies.recv_timeout(Duration::from_millis(80)) {
                Ok(Reply::Progress { index, total }) => progress(index, total),
                Ok(Reply::Result {
                    items,
                    notes,
                    layout,
                }) => break Ok((items, notes, layout)),
                Ok(Reply::Error { message }) => break Err(message),
                Err(RecvTimeoutError::Timeout) => continue,
                Err(RecvTimeoutError::Disconnected) => break Err(tr(
                    "Нет ответа от обработчика файлов. Проверьте Python и requirements-manga.txt.",
                )
                .into()),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bubble_request_preserves_selected_language_and_script() {
        for (label, expected) in [
            ("Китайский · упрощённый", "zh-Hans"),
            ("Китайский · традиционный", "zh-Hant"),
            ("Японский", "ja"),
            ("Английский", "en"),
            ("Русский", "ru"),
            ("zh-HK", "zh-HK"),
        ] {
            let request = bubble_request(
                Path::new("translated.pdf"),
                Path::new("source.pdf"),
                &json!({}),
                &[],
                &crate::language(label),
                Lettering::default(),
            );
            assert_eq!(request["target"], expected);
        }
    }

    #[test]
    fn lettering_indices_map_to_pdf_options() {
        let request = |style| {
            bubble_request(
                Path::new("translated.pdf"),
                Path::new("source.pdf"),
                &json!({}),
                &[],
                "ru",
                style,
            )
        };
        for (font, name) in ["comic", "bold", "classic"].into_iter().enumerate() {
            for (size, scale) in [0.85, 1.0, 1.15, 1.30].into_iter().enumerate() {
                let data = request(Lettering { font, size });
                assert_eq!(data["font"], name);
                assert_eq!(data["scale"], scale);
            }
        }
        let default = request(Lettering::default());
        assert_eq!(default["font"], "comic");
        assert_eq!(default["scale"], 1.0);
        assert_eq!(request(Lettering { font: 99, size: 99 }), default);
    }

    #[test]
    fn utf16_both_byte_orders() {
        let sentence = "Книга 📚";
        for bytes in [u16::to_le_bytes, u16::to_be_bytes] {
            let data = std::iter::once(0xfeff)
                .chain(sentence.encode_utf16())
                .flat_map(bytes)
                .collect();
            assert_eq!(decode(data).unwrap(), sentence);
        }
        assert!(decode(vec![0xff, 0xfe, 1]).is_err());
        assert!(decode(vec![0xff]).is_err());
        assert!(decode(vec![0; 3]).is_err());
    }

    #[test]
    fn native_roundtrip_including_blank_page_and_crlf() {
        let root = tempfile::tempdir().unwrap();
        let path = root.path().join("Пример.MD");
        let text = "  Начало  \r\n\x0c\x0c次の章\n";
        fs::write(&path, format!("\u{feff}{text}")).unwrap();
        let running = AtomicBool::new(false);
        let mut converter = Converter::new(root.path());
        let (pages, _, layout) = converter.read(&path, "auto", &running, |_, _| {}).unwrap();
        assert!(layout.is_none());
        assert_eq!(pages.len(), 3);
        assert_eq!(pages[1].text, "");
        assert_eq!(pages[2].number, 3);
        let output = root.path().join("out.txt");
        fs::write(&output, "Old").unwrap();
        assert!(converter
            .save(&output, &pages, &AtomicBool::new(true))
            .is_err());
        assert_eq!(fs::read_to_string(&output).unwrap(), "Old");
        converter.save(&output, &pages, &running).unwrap();
        assert_eq!(fs::read_to_string(&output).unwrap(), text);
    }

    #[test]
    fn illustrated_inputs_require_a_complete_layout_in_page_order() {
        let pages = [
            Page {
                number: 1,
                text: "Hello".into(),
            },
            Page {
                number: 2,
                text: String::new(),
            },
        ];
        let mut data = json!({"pages":[{"number":1,"groups":[]},{"number":2,"groups":[]}]});
        assert!(valid_layout(Some(&data), &pages));
        assert!(!valid_layout(None, &pages));
        assert!(!valid_layout(Some(&data), &pages[..1]));
        data["pages"][1]["number"] = json!(1);
        assert!(!valid_layout(Some(&data), &pages));
    }

    #[test]
    fn helper_layout_is_optional_and_opaque() {
        let mut response = json!({"type":"result", "items":[], "notes":[]});
        let layout = json!({"pages":[{"number":1,"boxes":[[0, 0, 40, 30]]}]});
        let parse = |value| match serde_json::from_value::<Reply>(value).unwrap() {
            Reply::Result { layout, .. } => layout,
            _ => panic!("expected result"),
        };
        assert_eq!(parse(response.clone()), None);
        response["layout"] = layout.clone();
        assert_eq!(parse(response), Some(layout));
    }
}
