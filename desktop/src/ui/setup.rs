use super::*;
use crate::{files, i18n};
use std::{
    cell::RefCell,
    fs,
    io::{self, BufRead, BufReader, Read},
    os::windows::process::CommandExt,
    path::Path,
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Arc,
    },
    thread,
    time::Duration,
};
use windows_sys::Win32::System::Threading::CREATE_NO_WINDOW;

const RUNTIME_MARKER: &str = ".venv/.foliolingo-ready-hy-mt3-7b-q4-k-m";
const REQUIRED: &[(&str, u64)] = &[
    (".runtime/cpython-3.12.16-20261215/python.exe", 0),
    (".venv/Scripts/python.exe", 0),
    (".venv/Lib/site-packages/pymupdf/__init__.py", 0),
    (".venv/Lib/site-packages/onnxruntime/__init__.py", 0),
    (
        ".venv/Lib/site-packages/rapidocr_onnxruntime/__init__.py",
        0,
    ),
    (
        ".venv/Lib/site-packages/rapidocr_onnxruntime/models/ch_PP-OCRv3_det_infer.onnx",
        2_432_880,
    ),
    (
        ".venv/Lib/site-packages/rapidocr_onnxruntime/models/ch_PP-OCRv3_rec_infer.onnx",
        10_690_752,
    ),
    (
        ".venv/Lib/site-packages/rapidocr_onnxruntime/models/ch_ppocr_mobile_v2.0_cls_infer.onnx",
        585_532,
    ),
    ("bin/llama/folio-engine.json", 0),
    ("bin/llama/llama-server.exe", 0),
    ("bin/llama/llama-server-impl.dll", 0),
    ("bin/llama/ggml.dll", 0),
    ("bin/llama/ggml-base.dll", 0),
    ("bin/llama/llama.dll", 0),
    ("bin/llama/llama-common.dll", 0),
    ("bin/llama/mtmd.dll", 0),
    ("bin/llama/libomp.dll", 0),
    ("models/Hy-MT3-7B-Q4_K_M.gguf", 5_145_531_232),
];

fn valid(root: &Path, files: &[(&str, u64)]) -> bool {
    let Ok(marker) = fs::read_to_string(root.join(RUNTIME_MARKER)) else {
        return false;
    };
    let path = root.canonicalize().unwrap_or_else(|_| root.to_owned());
    let normalized = match path.to_string_lossy().strip_prefix(r"\\?\") {
        Some(unc) if unc.starts_with("UNC\\") => format!(r"\\{}", &unc[4..]),
        Some(local) => local.to_owned(),
        None => path.to_string_lossy().into_owned(),
    };
    marker.trim().eq_ignore_ascii_case(&normalized)
        && files.iter().all(|&(name, size)| {
            root.join(name)
                .metadata()
                .is_ok_and(|m| m.is_file() && m.len() > 0 && (size == 0 || m.len() == size))
        })
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct Step(&'static str, u8);
const CHECK: Step = Step("Проверяем компоненты", 0);
const DAMAGED: &str = "Некоторые файлы отсутствуют или повреждены. Распакуйте программу полностью и повторите попытку.";
impl Step {
    fn parse(line: &str) -> Option<Self> {
        let mut fields = line.trim_start_matches('\u{feff}').split_ascii_whitespace();
        if fields.next()? != "FOLIO" {
            return None;
        }
        let label = match fields.next()? {
            "python" => "Устанавливаем Python",
            "deps" => "Устанавливаем библиотеки",
            "llama" => "Устанавливаем движок перевода",
            "model" => "Загружаем файлы перевода",
            "ocr" => "Настраиваем распознавание текста",
            "verify" => "Завершаем настройку",
            "check" => CHECK.0,
            _ => return None,
        };
        let percent = fields.next()?.parse::<u8>().ok()?;
        (percent <= 100).then_some(Self(label, percent))
    }
}

enum Update {
    Progress(Step),
    Done(Result<(), String>),
}

fn read_output(pipe: impl Read, sender: Option<mpsc::Sender<Update>>) -> String {
    let mut tail = std::collections::VecDeque::new();
    for bytes in BufReader::new(pipe).split(b'\n').map_while(Result::ok) {
        let raw = String::from_utf8_lossy(&bytes);
        let line = raw.trim();
        if let Some(step) = Step::parse(line) {
            if let Some(tx) = &sender {
                if tx.send(Update::Progress(step)).is_err() {
                    break;
                }
            }
        } else if !line.is_empty() {
            if tail.len() == 6 {
                tail.pop_front();
            }
            tail.push_back(line.chars().take(500).collect::<String>());
        }
    }
    tail.into_iter().collect::<Vec<_>>().join("\r\n")
}

fn launch(root: &Path, tx: mpsc::Sender<Update>, cancel: &AtomicBool) -> io::Result<()> {
    let script = root.join("packaging/setup.ps1");
    if !script.is_file() {
        return Err(io::Error::other(tr(DAMAGED)));
    }
    let windows = std::env::var_os("SystemRoot").ok_or_else(|| io::Error::other("SystemRoot"))?;
    let mut command =
        Command::new(PathBuf::from(windows).join("System32/WindowsPowerShell/v1.0/powershell.exe"));
    command
        .current_dir(root)
        .creation_flags(CREATE_NO_WINDOW)
        .args([
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
        ])
        .arg(script)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if root.join(RUNTIME_MARKER).is_file() {
        command.arg("--repair");
    }
    let mut child = command.spawn()?;
    let job = files::helper_job(&child).inspect_err(|_| {
        let _ = child.kill();
        let _ = child.wait();
    })?;
    let stdout = child.stdout.take().unwrap();
    let stderr = child.stderr.take().unwrap();
    let out = thread::spawn(move || read_output(stdout, Some(tx)));
    let err = thread::spawn(move || read_output(stderr, None));
    let status = loop {
        if cancel.load(Ordering::Acquire) {
            drop(job);
            let _ = child.wait();
            return Err(io::ErrorKind::Interrupted.into());
        }
        if let Some(status) = child.try_wait()? {
            break status;
        }
        thread::sleep(Duration::from_millis(80));
    };
    drop(job);
    let output = out.join().unwrap_or_default();
    let error = err.join().unwrap_or_default();
    if !status.success() {
        let details = if error.is_empty() { output } else { error };
        return Err(io::Error::other(if details.is_empty() {
            status.to_string()
        } else {
            details
        }));
    }
    Ok(())
}

struct Running {
    rx: mpsc::Receiver<Update>,
    cancel: Arc<AtomicBool>,
}
impl Running {
    fn start(root: PathBuf) -> Self {
        let (tx, rx) = mpsc::channel();
        let cancel = Arc::new(AtomicBool::new(false));
        let flag = cancel.clone();
        thread::spawn(move || {
            let result = launch(&root, tx.clone(), &flag)
                .map_err(|e| e.to_string())
                .and_then(|_| {
                    if valid(&root, REQUIRED) {
                        Ok(())
                    } else {
                        Err(tr(DAMAGED).to_owned())
                    }
                });
            let _ = tx.send(Update::Done(result));
        });
        Self { rx, cancel }
    }
}
impl Drop for Running {
    fn drop(&mut self) {
        self.cancel.store(true, Ordering::Release);
    }
}

const HEADING: i32 = 301;
const INFO: i32 = 302;
const BAR: i32 = 303;
const ERROR_BOX: i32 = 304;
const LANGUAGE: i32 = 305;
const LANG_MENU: i32 = 306;
const TIMER: usize = 1;

struct Setup {
    root: PathBuf,
    work: Option<Running>,
    step: Step,
    error: Option<String>,
}

impl Setup {
    unsafe fn begin(&mut self, hwnd: HWND) {
        self.error = None;
        self.step = CHECK;
        self.work = Some(Running::start(self.root.clone()));
        self.render(hwnd);
    }

    unsafe fn render(&self, hwnd: HWND) {
        let label = |id, text: &str| SetDlgItemTextW(hwnd, id, wide(text).as_ptr());
        let show = |id, on| ShowWindow(GetDlgItem(hwnd, id), if on { SW_SHOWNA } else { SW_HIDE });
        let failed = self.error.is_some();
        let stopping = self
            .work
            .as_ref()
            .is_some_and(|w| w.cancel.load(Ordering::Acquire));
        label(IDOK, tr("Повторить"));
        label(IDCANCEL, tr("Отмена"));
        label(LANGUAGE, tr("Язык интерфейса"));
        show(IDOK, failed);
        show(ERROR_BOX, failed);
        show(BAR, !failed);
        EnableWindow(GetDlgItem(hwnd, IDOK), failed.into());
        EnableWindow(GetDlgItem(hwnd, IDCANCEL), (!stopping).into());
        let bar = GetDlgItem(hwnd, BAR);
        let marquee = !failed && self.step.1 == 0;
        let style = GetWindowLongW(bar, GWL_STYLE);
        if marquee != (style & PBS_MARQUEE as i32 != 0) {
            SetWindowLongW(bar, GWL_STYLE, style ^ PBS_MARQUEE as i32);
            SendMessageW(bar, PBM_SETMARQUEE, marquee as usize, 30);
        }
        if let Some(error) = &self.error {
            label(HEADING, tr("Не удалось завершить настройку"));
            label(INFO,tr("Проверьте подключение к интернету, свободное место и доступ к папке приложения. Затем повторите попытку."));
            label(ERROR_BOX, error);
        } else {
            let mut heading = tr(self.step.0).to_owned();
            if stopping {
                heading = tr("Останавливаю…").into();
            } else if !marquee {
                heading.push_str(&format!("  ·  {}%", self.step.1));
                SendMessageW(bar, PBM_SETPOS, self.step.1 as usize, 0);
            }
            label(HEADING, &heading);
            label(INFO,tr("Local LLM · Загрузка Hy-MT3-7B и других компонентов — около 6 ГБ. Затем можно переводить без интернета."));
        }
        SetWindowTextW(hwnd, wide(tr("Подготовка FolioLingo")).as_ptr());
    }

    unsafe fn poll(&mut self, hwnd: HWND) {
        let Some(work) = &self.work else { return };
        let mut step = self.step;
        let done = loop {
            match work.rx.try_recv() {
                Ok(Update::Progress(s)) => step = s,
                Ok(Update::Done(result)) => break Some(result),
                Err(mpsc::TryRecvError::Empty) => break None,
                Err(mpsc::TryRecvError::Disconnected) => {
                    break Some(Err(tr("Не удалось выполнить операцию.").into()))
                }
            }
        };
        if let Some(result) = done {
            let cancelled = work.cancel.load(Ordering::Acquire);
            self.work = None;
            if cancelled {
                EndDialog(hwnd, IDCANCEL as isize);
            } else if let Err(message) = result {
                self.error = Some(message);
                self.render(hwnd);
                SetFocus(GetDlgItem(hwnd, IDOK));
            } else {
                EndDialog(hwnd, IDOK as isize);
            }
        } else if step != self.step {
            self.step = step;
            self.render(hwnd);
        }
    }
}

unsafe fn language_menu(hwnd: HWND) {
    let combo = GetDlgItem(hwnd, LANG_MENU);
    SendMessageW(combo, CB_RESETCONTENT, 0, 0);
    for name in i18n::menu() {
        SendMessageW(combo, CB_ADDSTRING, 0, wide(name).as_ptr() as isize);
    }
    SendMessageW(combo, CB_SETCURSEL, i18n::selected(), 0);
}

unsafe extern "system" fn dialog(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> isize {
    if msg == WM_INITDIALOG {
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, lp);
    }
    let ptr = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *const RefCell<Setup>;
    let Some(cell) = ptr.as_ref() else { return 0 };
    let Ok(mut state) = cell.try_borrow_mut() else {
        return 0;
    };
    let id = (wp & 0xffff) as i32;
    match msg {
        WM_INITDIALOG => {
            if SetTimer(hwnd, TIMER, 100, None) == 0 {
                EndDialog(hwnd, -1);
                return 1;
            }
            let icon = LoadIconW(GetModuleHandleW(null()), 1 as _);
            SendMessageW(hwnd, WM_SETICON, ICON_SMALL as usize, icon as isize);
            language_menu(hwnd);
            state.begin(hwnd);
            SetFocus(GetDlgItem(hwnd, LANG_MENU));
            return 0;
        }
        WM_TIMER if wp == TIMER => state.poll(hwnd),
        WM_COMMAND if id == LANG_MENU && (wp >> 16) as u32 == CBN_SELCHANGE => {
            let selection = SendDlgItemMessageW(hwnd, LANG_MENU, CB_GETCURSEL, 0, 0) as usize;
            if selection < i18n::COUNT {
                if !i18n::set(selection) {
                    MessageBoxW(
                        hwnd,
                        wide_caption("Не удалось сохранить язык интерфейса."),
                        w!("FolioLingo"),
                        MB_OK | MB_ICONWARNING,
                    );
                }
                language_menu(hwnd);
                state.render(hwnd);
            }
        }
        WM_COMMAND if id == IDOK && state.work.is_none() => state.begin(hwnd),
        WM_CLOSE | WM_COMMAND if msg == WM_CLOSE || id == IDCANCEL => {
            if let Some(work) = &state.work {
                work.cancel.store(true, Ordering::Release);
                state.render(hwnd);
            } else {
                EndDialog(hwnd, IDCANCEL as isize);
            }
        }
        _ => return 0,
    }
    1
}

pub fn prepare(root: &Path) -> bool {
    if valid(root, REQUIRED) {
        return true;
    }
    let state = RefCell::new(Setup {
        root: root.into(),
        work: None,
        step: CHECK,
        error: None,
    });
    let result = unsafe {
        let controls = INITCOMMONCONTROLSEX {
            dwSize: size_of::<INITCOMMONCONTROLSEX>() as u32,
            dwICC: ICC_PROGRESS_CLASS,
        };
        InitCommonControlsEx(&controls);
        DialogBoxParamW(
            GetModuleHandleW(null()),
            13 as _,
            null_mut(),
            Some(dialog),
            std::ptr::from_ref(&state) as isize,
        )
    };
    if result < 1 {
        startup_error(tr("Не удалось открыть диалоговое окно."));
    }
    result == IDOK as isize
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reuse_verified_hy_mt3_only_in_the_same_folder_with_valid_files() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path().join("Пробная папка");
        fs::create_dir_all(root.join(".venv")).unwrap();
        let required = &[("engine", 4)];
        let marker = root.join(RUNTIME_MARKER);
        let engine = root.join("engine");
        fs::write(&engine, "data").unwrap();
        fs::write(
            root.join(".venv/.foliolingo-ready-1.1.0"),
            root.to_string_lossy().as_bytes(),
        )
        .unwrap();
        assert!(!valid(&root, required));
        fs::write(&marker, "another root").unwrap();
        assert!(!valid(&root, required));
        fs::write(&marker, root.to_string_lossy().as_bytes()).unwrap();
        assert!(valid(&root, required));
        fs::write(&engine, "x").unwrap();
        assert!(!valid(&root, required));
        fs::write(&engine, "").unwrap();
        assert!(!valid(&root, &[("engine", 0)]));
        assert!(!valid(&root, REQUIRED));
    }

    #[test]
    fn setup_progress_and_retry_are_localized() {
        let step = Step::parse("\u{feff}FOLIO model 42").unwrap();
        assert!(Step::parse("FOLIO model 102").is_none());
        assert!(Step::parse("FOLIO unknown 10").is_none());
        assert!(Step::parse("network diagnostic").is_none());
        let mut state = Setup {
            root: PathBuf::new(),
            work: None,
            step,
            error: None,
        };
        unsafe {
            InitCommonControlsEx(&INITCOMMONCONTROLSEX {
                dwSize: size_of::<INITCOMMONCONTROLSEX>() as u32,
                dwICC: ICC_PROGRESS_CLASS,
            });
            let hwnd = CreateDialogParamW(GetModuleHandleW(null()), 13 as _, null_mut(), None, 0);
            assert!(!hwnd.is_null());
            for index in 1..i18n::COUNT {
                i18n::set(index);
                language_menu(hwnd);
                assert_eq!(
                    SendDlgItemMessageW(hwnd, LANG_MENU, CB_GETCOUNT, 0, 0) as usize,
                    i18n::COUNT
                );
                state.error = None;
                state.render(hwnd);
                assert_eq!(title(hwnd), tr("Подготовка FolioLingo"));
                assert!(title(GetDlgItem(hwnd, INFO)).contains("Local LLM"));
                assert!(title(GetDlgItem(hwnd, INFO)).contains("Hy-MT3-7B"));
                assert!(title(GetDlgItem(hwnd, HEADING)).contains("42%"));
                assert_eq!(SendDlgItemMessageW(hwnd, BAR, PBM_GETPOS, 0, 0), 42);
                assert!(visible(hwnd, BAR) && !visible(hwnd, IDOK));
                state.error = Some("Synthetic details".into());
                state.render(hwnd);
                assert!(visible(hwnd, ERROR_BOX) && visible(hwnd, IDOK) && !visible(hwnd, BAR));
                assert_eq!(title(GetDlgItem(hwnd, IDOK)), tr("Повторить"));
                assert_eq!(title(GetDlgItem(hwnd, ERROR_BOX)), "Synthetic details");
                assert_eq!(
                    title(GetDlgItem(hwnd, HEADING)),
                    tr("Не удалось завершить настройку")
                );
            }
            DestroyWindow(hwnd);
        }
        i18n::set(1);
    }

    #[test]
    fn setup_process_reports_failure_can_retry_and_can_be_cancelled() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("Программа с пробелами");
        fs::create_dir_all(root.join("packaging")).unwrap();
        let script = root.join("packaging/setup.ps1");
        let cancel = AtomicBool::new(false);
        let (tx, rx) = mpsc::channel();
        fs::write(
            &script,
            "Write-Output 'FOLIO python 25'\n[Console]::Error.WriteLine('sample failure')\nexit 7",
        )
        .unwrap();
        let err = launch(&root, tx.clone(), &cancel).unwrap_err();
        assert!(err.to_string().contains("sample failure"));
        assert!(matches!(rx.try_recv(), Ok(Update::Progress(Step(_, 25)))));
        fs::create_dir_all(root.join(".venv")).unwrap();
        fs::write(root.join(RUNTIME_MARKER), "old").unwrap();
        fs::write(
            &script,
            "if ($args[0] -ne '--repair') { exit 8 }\nWrite-Output 'FOLIO verify 100'\nexit 0",
        )
        .unwrap();
        launch(&root, tx, &cancel).unwrap();
        assert!(matches!(rx.try_recv(), Ok(Update::Progress(Step(_, 100)))));
        fs::write(
            &script,
            "Write-Output 'FOLIO deps 0'\nStart-Sleep -Seconds 60",
        )
        .unwrap();
        let running = Running::start(root);
        assert!(matches!(
            running.rx.recv_timeout(Duration::from_secs(15)),
            Ok(Update::Progress(Step(_, 0)))
        ));
        running.cancel.store(true, Ordering::Release);
        assert!(matches!(
            running.rx.recv_timeout(Duration::from_secs(4)),
            Ok(Update::Done(Err(_)))
        ));
    }
}
