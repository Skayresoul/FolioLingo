#![windows_subsystem = "windows"]

use i18n::tr;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Arc, Mutex,
    },
    time::Instant,
};
use ui::*;
mod files;
mod hy_mt;
mod i18n;
mod jobs;
mod review;
mod server;
mod translate;
mod ui;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Page {
    pub number: usize,
    pub text: String,
}

fn project_root() -> PathBuf {
    #[cfg(test)]
    if let Some(root) = std::env::var_os("FOLIOLINGO_ENGINE_ROOT") {
        return PathBuf::from(root);
    }
    let dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_owned))
        .unwrap_or_default();
    #[cfg(any(test, debug_assertions))]
    if !dir.join("manga_translator/desktop_worker.py").is_file()
        && !dir.join("bin/llama/llama-server.exe").is_file()
        && !dir.join("packaging/setup.ps1").is_file()
    {
        return Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .to_owned();
    }
    dir
}

fn language(name: &str) -> String {
    LANGUAGES
        .iter()
        .find(|(label, _)| tr(label) == name || *label == name)
        .map_or(name, |(_, code)| code)
        .into()
}

fn windows_text(text: &str) -> String {
    text.replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\n', "\r\n")
}

fn has_text(pages: &[Page]) -> bool {
    pages.iter().any(|p| !p.text.trim().is_empty())
}

struct SavedPdf {
    path: PathBuf,
    lettering: jobs::Lettering,
}

struct Document {
    source: Vec<Page>,
    checkpoint: Arc<Mutex<translate::Checkpoint>>,
    result: Vec<Page>,
    path: Option<PathBuf>,
    layout: Option<Arc<Value>>,
    pdf: Option<SavedPdf>,
    page: usize,
    manual: bool,
    source_edited: bool,
    stale: bool,
}
impl Document {
    fn new(source: Vec<Page>, path: Option<PathBuf>) -> Self {
        let result = source
            .iter()
            .map(|p| Page {
                number: p.number,
                text: String::new(),
            })
            .collect();
        Self {
            source,
            checkpoint: Arc::default(),
            result,
            path,
            layout: None,
            pdf: None,
            page: 0,
            manual: false,
            source_edited: false,
            stale: false,
        }
    }
    fn blank() -> Self {
        Self::new(
            vec![Page {
                number: 1,
                text: String::new(),
            }],
            None,
        )
    }
    fn edits(&mut self, ui: &Window, id: i32) -> bool {
        let page = if id == SOURCE {
            &mut self.source[self.page]
        } else {
            &mut self.result[self.page]
        };
        let text = ui.text(id);
        if text == windows_text(&page.text) {
            return false;
        }
        page.text = text;
        if id == RESULT {
            self.manual = has_text(&self.result);
            self.pdf = None;
        } else {
            self.source_edited = true;
            self.stale = has_text(&self.result);
        }
        true
    }
    fn can_replace(&self, ui: &Window) -> bool {
        !self.manual
            || ui.confirm(tr(
                "В переводе есть несохранённые правки. Продолжить и потерять их?",
            ))
    }
}

enum Work {
    Open(PathBuf, String),
    Translate(
        Vec<Page>,
        jobs::Settings,
        Option<(PathBuf, Arc<Value>)>,
        Arc<Mutex<translate::Checkpoint>>,
    ),
    Batch(batch::BatchPlan, jobs::Settings),
    Save(PathBuf, Vec<Page>),
    Bubbles {
        output: Option<PathBuf>,
        original: PathBuf,
        pages: Vec<Page>,
        layout: Arc<Value>,
        target: String,
        lettering: jobs::Lettering,
    },
}
enum Output {
    Opened(PathBuf, Vec<Page>, Vec<String>, Option<Value>),
    Translated {
        pages: Vec<Page>,
        notes: Vec<String>,
        elapsed: f64,
        pdf: Option<Result<PathBuf, String>>,
    },
    Saved(PathBuf, Vec<String>, bool),
    Finished(jobs::Report),
}
enum Message {
    Progress(String),
    Done(Result<Output, String>),
}

impl Work {
    fn run(
        self,
        root: &Path,
        server: &Mutex<server::Server>,
        cancel: &AtomicBool,
        notify: impl Fn(String),
    ) -> Result<Output, String> {
        let mut files = files::Converter::new(root);
        match self {
            Work::Open(path, source) => {
                let (pages, notes, layout) = files.read(&path, &source, cancel, |i, n| {
                    notify(format!("{} · {i}/{n}", tr("Чтение страниц")))
                })?;
                if pages.is_empty() {
                    return Err(tr("Текст не найден.").into());
                }
                Ok(Output::Opened(path, pages, notes, layout))
            }
            Work::Batch(plan, opts) => {
                jobs::run(plan, opts, root, server, cancel, notify).map(Output::Finished)
            }
            Work::Translate(pages, opts, illustrated, checkpoint) => {
                let start = Instant::now();
                let recovery =
                    illustrated
                        .as_ref()
                        .filter(|_| pages.len() > 1)
                        .and_then(|(_, layout)| {
                            translate::recovery::Recovery::for_book(
                                layout["stamp"].as_str()?,
                                &opts.from,
                                &opts.to,
                                &opts.glossary,
                                opts.polish,
                            )
                        });
                let (pages, mut notes) = {
                    let mut checkpoint = checkpoint.lock().unwrap_or_else(|e| e.into_inner());
                    if let Some(cache) = &recovery {
                        cache.attach(&mut checkpoint);
                    }
                    opts.translate(&pages, &mut checkpoint, server, cancel, &notify)
                        .map_err(|error| {
                            let count = checkpoint.completed();
                            if count == 0 {
                                error
                            } else {
                                format!(
                                    "{error}\n\n{} ({count}/{}).",
                                    tr("Продолжить с последней готовой страницы"),
                                    pages.len()
                                )
                            }
                        })?
                };
                let pdf = illustrated.map(|(original, layout)| {
                    notify(tr("Сохраняю PDF…").into());
                    jobs::save_illustrated(
                        &mut files,
                        &original,
                        &layout,
                        &pages,
                        &opts.to,
                        opts.lettering,
                        cancel,
                        &notify,
                    )
                    .map(|(path, warnings)| {
                        notes.extend(warnings);
                        if let Some(cache) = recovery {
                            cache.clear();
                        }
                        path
                    })
                });
                Ok(Output::Translated {
                    pages,
                    notes,
                    pdf,
                    elapsed: start.elapsed().as_secs_f64(),
                })
            }
            Work::Save(path, pages) => {
                files.save(&path, &pages, cancel)?;
                Ok(Output::Saved(path, vec![], false))
            }
            Work::Bubbles {
                output,
                original,
                pages,
                layout,
                target,
                lettering,
            } => {
                let (output, notes) = if let Some(output) = output {
                    let notes = files.save_bubbles(
                        &output,
                        &original,
                        &layout,
                        &pages,
                        &target,
                        lettering,
                        cancel,
                        |i, n| notify(format!("{} · {i}/{n}", tr("Вёрстка PDF"))),
                    )?;
                    (output, notes)
                } else {
                    jobs::save_illustrated(
                        &mut files, &original, &layout, &pages, &target, lettering, cancel, &notify,
                    )?
                };
                Ok(Output::Saved(output, notes, true))
            }
        }
    }
}

struct App {
    ui: Window,
    doc: Document,
    root: PathBuf,
    server: Arc<Mutex<server::Server>>,
    stop: server::StopHandle,
    active: Option<(Arc<AtomicBool>, mpsc::Receiver<Message>)>,
    glossary: String,
    polish: bool,
    lettering: jobs::Lettering,
    details: String,
    note_count: usize,
    editor: bool,
    batch_output: Option<PathBuf>,
    read_notes: Vec<String>,
}

fn intro() -> &'static str {
    tr("Hy-MT3-7B · Экорежим · Перевод на этом компьютере")
}
#[derive(Debug, PartialEq, Eq, Clone, Copy)]
enum Primary {
    Translate,
    TranslatePdf,
    Save,
    Restyle,
    Pdf,
    Folder,
}
impl Primary {
    fn title(self) -> &'static str {
        match self {
            Self::Translate => tr("Перевести"),
            Self::TranslatePdf => tr("Перевести и сохранить PDF"),
            Self::Save => tr("Сохранить PDF"),
            Self::Restyle => tr("Обновить PDF"),
            Self::Pdf => tr("Открыть PDF"),
            Self::Folder => tr("Открыть папку"),
        }
    }
    fn needs_source(self) -> bool {
        matches!(self, Self::Translate | Self::TranslatePdf)
    }
}
impl App {
    fn new(ui: Window) -> Self {
        let root = project_root();
        let server = server::Server::new(root.clone());
        let stop = server.stop_handle();
        Self {
            ui,
            doc: Document::blank(),
            root,
            server: Arc::new(Mutex::new(server)),
            stop,
            active: None,
            glossary: String::new(),
            polish: false,
            lettering: jobs::Lettering::default(),
            details: String::new(),
            note_count: 0,
            editor: false,
            batch_output: None,
            read_notes: Vec::new(),
        }
    }
    fn output(&self) -> Option<&Path> {
        self.batch_output
            .as_deref()
            .or_else(|| self.doc.pdf.as_ref().map(|pdf| pdf.path.as_path()))
    }
    fn style_changed(&self) -> bool {
        self.doc.pdf.as_ref().is_some_and(|pdf| {
            pdf.lettering.font != self.lettering.font || pdf.lettering.size != self.lettering.size
        })
    }
    fn primary(&self) -> Primary {
        if self.style_changed()
            && self.batch_output.is_none()
            && self.doc.layout.is_some()
            && !self.doc.stale
            && has_text(&self.doc.result)
        {
            return Primary::Restyle;
        }
        if !self.editor {
            if let Some(path) = self.output() {
                if self.batch_output.is_some() && path.is_dir() {
                    return Primary::Folder;
                }
                if self.batch_output.is_some() || !self.doc.stale {
                    return Primary::Pdf;
                }
            }
        }
        if self.doc.layout.is_some() {
            if has_text(&self.doc.result) && !self.doc.stale {
                return if self.doc.pdf.is_some() {
                    Primary::Pdf
                } else {
                    Primary::Save
                };
            }
            Primary::TranslatePdf
        } else {
            Primary::Translate
        }
    }
    fn update(&self) {
        let doc = &self.doc;
        let source = &doc.source[doc.page].text;
        let count = source.chars().filter(|c| *c != '\r').count();
        self.ui
            .set(COUNT, &i18n::count(count, "символ", "символа", "символов"));
        self.ui.enabled(COPY, !doc.result[doc.page].text.is_empty());
        if self.active.is_none() {
            let action = self.primary();
            self.ui.set(TRANSLATE, action.title());
            self.ui.enabled(SAVE, has_text(&doc.result));
            self.ui
                .enabled(BUBBLES, doc.layout.is_some() && has_text(&doc.result));
            self.ui
                .enabled(TRANSLATE, !action.needs_source() || has_text(&doc.source));
            self.ui.enabled(
                CLEAR,
                doc.path.is_some() || has_text(&doc.source) || has_text(&doc.result),
            );
        }
    }
    fn render(&self) {
        self.refresh(true);
    }
    fn refresh(&self, reset_editors: bool) {
        let doc = &self.doc;
        let file = doc
            .path
            .as_deref()
            .filter(|_| self.batch_output.is_none() && (self.editor || doc.layout.is_some()));
        let output = self.output();
        let destination = if let Some(path) = output {
            let heading = if path.is_dir() {
                tr("Папка с результатами")
            } else if self.style_changed() && self.batch_output.is_none() {
                tr("Предыдущая версия PDF")
            } else {
                tr("PDF сохранён")
            };
            format!("{heading}\n{}", path.display())
        } else if let Some(parent) = file.and_then(Path::parent) {
            format!(
                "{}\n{}",
                tr("Новый PDF будет сохранён рядом с оригиналом"),
                parent.display()
            )
        } else {
            String::new()
        };
        self.ui.view(
            self.editor,
            doc.layout.is_some(),
            file,
            doc.source.len(),
            &destination,
        );
        if reset_editors {
            self.ui
                .set(SOURCE, &windows_text(&doc.source[doc.page].text));
            self.ui
                .set(RESULT, &windows_text(&doc.result[doc.page].text));
        }
        self.ui.pager(doc.page, doc.source.len());
        self.ui.caption(
            file.and_then(Path::file_name)
                .and_then(|s| s.to_str())
                .unwrap_or(""),
        );
        self.update();
    }
    fn status(&mut self, text: &str, notes: Vec<String>) {
        self.details = notes.join("\n");
        self.ui.set(STATUS, text);
        self.note_count = notes.len();
        self.ui.notes(self.note_count);
    }
    fn start(&mut self, work: Work) {
        let initial = match work {
            Work::Open(..) => tr("Открываю файл…"),
            Work::Save(..) => tr("Сохраняю перевод…"),
            Work::Bubbles { .. } => tr("Подготовка PDF с облачками…"),
            Work::Batch(..) => tr("Подготовка файлов…"),
            Work::Translate(..) => tr("Подготовка переводчика…"),
        };
        self.ui.busy(true);
        self.ui.progress(true);
        self.status(initial, vec![]);
        let (send, recv) = mpsc::channel();
        let cancel = Arc::new(AtomicBool::new(false));
        self.active = Some((cancel.clone(), recv));
        let wake = self.ui.notifier();
        let root = self.root.clone();
        let server = self.server.clone();
        std::thread::spawn(move || {
            let emit = |event| {
                if send.send(event).is_ok() {
                    wake();
                }
            };
            let result = std::panic::catch_unwind(|| {
                work.run(&root, &server, &cancel, |s| emit(Message::Progress(s)))
            })
            .unwrap_or_else(|_| Err(tr("Не удалось выполнить операцию.").into()));
            if let Ok(server) = server.lock() {
                server.stop_handle().stop();
            }
            emit(Message::Done(result));
        });
    }
    fn receive(&mut self) {
        while let Some((cancel, rx)) = &self.active {
            let Ok(message) = rx.try_recv() else {
                break;
            };
            let stopped = cancel.load(Ordering::Acquire);
            match message {
                Message::Progress(s) => {
                    if !stopped {
                        self.ui.set(STATUS, &s);
                    }
                }
                Message::Done(result) => {
                    self.active = None;
                    self.ui.busy(false);
                    self.ui.progress(false);
                    self.ui.pager(self.doc.page, self.doc.source.len());
                    if stopped
                        && !matches!(
                            &result,
                            Ok(Output::Saved(..)
                                | Output::Finished(_)
                                | Output::Translated { pdf: Some(_), .. })
                        )
                    {
                        self.status(tr("Операция отменена"), vec![]);
                    } else {
                        match result {
                            Ok(Output::Opened(path, pages, notes, layout)) => {
                                self.doc = Document::new(pages, Some(path));
                                self.doc.layout = layout.map(Arc::new);
                                self.editor = self.doc.layout.is_none();
                                self.batch_output = None;
                                self.read_notes = notes.clone();
                                self.render();
                                self.status(
                                    if !has_text(&self.doc.source) {
                                        tr("Текст не найден. Проверьте язык оригинала")
                                    } else {
                                        tr("Готово к переводу")
                                    },
                                    notes,
                                );
                            }
                            Ok(Output::Translated {
                                pages,
                                notes,
                                elapsed,
                                pdf,
                            }) => {
                                self.doc.result = pages;
                                self.doc.manual = matches!(pdf, Some(Err(_)));
                                self.doc.stale = false;
                                self.batch_output = None;
                                self.doc.pdf = None;
                                let mut all = notes;
                                all.extend(self.read_notes.iter().cloned());
                                match pdf {
                                    Some(Ok(path)) => {
                                        self.doc.pdf = Some(SavedPdf {
                                            path,
                                            lettering: self.lettering,
                                        });
                                        self.editor = false;
                                        let summary = if all.is_empty() {
                                            tr("Перевод сохранён")
                                        } else {
                                            tr("PDF сохранён · Замечания")
                                        };
                                        self.status(summary, all);
                                    }
                                    Some(Err(error)) => {
                                        self.editor = true;
                                        all.push(error.clone());
                                        self.status(tr("Текст готов. PDF не сохранён"), all);
                                        if !stopped {
                                            self.ui.inform(&format!(
                                                "{}\n\n{error}\n\n{}", tr("Текст переведён. Не удалось сохранить PDF."),tr("Текст доступен в редакторе. Выберите «Сохранить PDF» для повтора.")
                                            ));
                                        }
                                    }
                                    None => self.status(&i18n::elapsed(elapsed), all),
                                }
                                self.render();
                            }
                            Ok(Output::Finished(report)) => {
                                self.ui.set(STATUS, &report.summary);
                                self.details = report.details;
                                self.batch_output = report.output;
                                if self.batch_output.is_some() {
                                    self.editor = false;
                                }
                                self.render();
                            }
                            Ok(Output::Saved(path, notes, illustrated)) => {
                                self.doc.manual = false;
                                if illustrated {
                                    self.doc.pdf = Some(SavedPdf {
                                        path: path.clone(),
                                        lettering: self.lettering,
                                    });
                                    self.batch_output = None;
                                    self.doc.stale = false;
                                    self.editor = false;
                                    self.render();
                                }
                                self.status(tr("Перевод сохранён"), notes);
                                if self.details.is_empty() {
                                    self.details = path.display().to_string();
                                } else {
                                    self.ui.set(STATUS, tr("PDF сохранён · Замечания"));
                                    self.details =
                                        format!("{}\n\n{}", path.display(), self.details);
                                }
                            }
                            Err(e) => {
                                let short = e.lines().next().unwrap_or_default();
                                let status = format!("{} · {short}", tr("Ошибка"));
                                self.status(&status, vec![]);
                                self.details = e;
                                self.ui.inform(&self.details);
                            }
                        }
                    }
                    self.update();
                    break;
                }
            }
        }
    }
    fn settings(&self) -> jobs::Settings {
        jobs::Settings {
            from: language(&self.ui.text(FROM)),
            to: language(&self.ui.text(TO)),
            polish: self.polish,
            lettering: self.lettering,
            glossary: self.glossary.clone(),
        }
    }
    fn batch(&mut self, paths: Vec<PathBuf>) {
        if self.active.is_none() {
            if let Some(plan) = self.ui.batch(paths) {
                self.start(Work::Batch(plan, self.settings()));
            }
        }
    }
    fn load(&mut self, mut paths: Vec<PathBuf>) {
        match paths.len() {
            0 => {}
            1 => self.open(paths.pop().unwrap()),
            _ => self.batch(paths),
        }
    }
    fn open(&mut self, path: PathBuf) {
        if self.active.is_none() && self.doc.can_replace(&self.ui) {
            let path = std::path::absolute(&path).unwrap_or(path);
            self.start(Work::Open(path, language(&self.ui.text(FROM))));
        }
    }
    fn translate(&mut self) {
        if !has_text(&self.doc.source) || !self.doc.can_replace(&self.ui) {
            return;
        }
        let illustrated = self.doc.path.clone().zip(self.doc.layout.clone());
        self.start(Work::Translate(
            self.doc.source.clone(),
            self.settings(),
            illustrated,
            Arc::clone(&self.doc.checkpoint),
        ));
    }
    fn reveal(&self, folder: bool) {
        let output = self.output();
        let target = if folder {
            output.or(self.doc.path.as_deref()).and_then(|path| {
                if output.is_some() && path.is_dir() {
                    Some(path)
                } else {
                    path.parent()
                }
            })
        } else {
            output
        };
        if let Some(path) = target {
            if let Err(message) = self.ui.open_output(path) {
                self.ui.inform(&format!("{message}\n\n{}", path.display()));
            }
        }
    }
    fn save(&mut self, bubbles: bool) {
        if !has_text(&self.doc.result) {
            return;
        }
        if bubbles && self.doc.layout.is_none() {
            return;
        }
        let name = self
            .doc
            .path
            .as_deref()
            .and_then(Path::file_stem)
            .and_then(|n| n.to_str())
            .map(|s| format!("{s} — {}", tr("перевод")))
            .unwrap_or_else(|| tr("Перевод").into());
        let path = if bubbles {
            if self.doc.stale
                && !self.ui.confirm(tr(
                    "Оригинал или язык изменились. Вставить текущий перевод из правого поля?",
                ))
            {
                return;
            }
            self.ui
                .choose_bubble_pdf(&format!("{name} {}", tr("в облачках")))
        } else {
            self.ui.choose_file(Some(&name))
        };
        let Some(path) = path else {
            return;
        };
        if self.doc.path.as_ref().is_some_and(|p| same_path(p, &path)) {
            self.ui
                .inform(tr("Выберите другое имя, чтобы сохранить оригинал."));
            return;
        }
        if bubbles {
            self.export(Some(path));
        } else {
            self.start(Work::Save(path, self.doc.result.clone()));
        }
    }
    fn export(&mut self, output: Option<PathBuf>) {
        if !has_text(&self.doc.result) {
            return;
        }
        if output.is_none()
            && self.doc.stale
            && !self.ui.confirm(tr(
                "Оригинал или язык изменились. Использовать текущий текст перевода?",
            ))
        {
            return;
        }
        if let (Some(original), Some(layout)) = (&self.doc.path, &self.doc.layout) {
            self.start(Work::Bubbles {
                output,
                original: original.clone(),
                pages: self.doc.result.clone(),
                layout: Arc::clone(layout),
                target: language(&self.ui.text(TO)),
                lettering: self.lettering,
            });
        }
    }
    fn change_style(&mut self, id: i32) {
        let prev = (self.lettering.font, self.lettering.size);
        if id >= SIZE_BASE {
            self.lettering.size = (id - SIZE_BASE) as usize;
        } else {
            self.lettering.font = (id - FONT_BASE) as usize;
        }
        if prev == (self.lettering.font, self.lettering.size) {
            return;
        }
        if self.primary() == Primary::Restyle {
            self.status(tr("Нажмите «Обновить PDF» для новой копии"), vec![]);
        } else {
            let name = [tr("Комикс"), tr("Комикс жирный"), tr("Обычный")][self.lettering.font];
            let scale = [85, 100, 115, 130][self.lettering.size];
            self.status(&format!("{} · {name} · {scale}%", tr("Шрифт PDF")), vec![]);
        }
        if !self.editor && self.batch_output.is_none() && self.doc.pdf.is_some() {
            self.render();
        } else {
            self.update();
        }
    }
    fn changed(&mut self) {
        if has_text(&self.doc.result) {
            self.doc.stale = true;
            self.status(tr("Перевод нужно обновить"), vec![]);
        }
        self.update();
    }
    fn cancel(&self) {
        if let Some((flag, _)) = &self.active {
            flag.store(true, Ordering::Release);
            self.ui.set(STATUS, tr("Останавливаю…"));
            self.stop.stop();
        }
    }
    fn click(&mut self, id: i32) {
        if self.active.is_some() {
            if matches!(id, CANCEL | TRANSLATE) {
                self.cancel();
            }
            return;
        }
        match id {
            MORE => {
                if let Some(choice) = self.ui.more_menu(
                    self.polish,
                    self.doc.layout.is_some(),
                    has_text(&self.doc.result),
                    self.lettering.font,
                    self.lettering.size,
                ) {
                    if choice == TRANSLATE {
                        self.translate();
                    } else {
                        self.click(choice);
                    }
                }
            }
            choice if (LOCALE_BASE..LOCALE_BASE + i18n::COUNT as i32).contains(&choice) => {
                let index = (choice - LOCALE_BASE) as usize;
                if index != i18n::selected() {
                    let saved = self.ui.locale(index);
                    self.ui.notes(self.note_count);
                    self.refresh(false);
                    self.ui.set(
                        STATUS,
                        &format!("{} · {}", tr("Язык интерфейса"), i18n::menu()[index]),
                    );
                    if !saved {
                        self.ui.inform(tr("Не удалось сохранить язык интерфейса."));
                    }
                }
            }
            REEXPORT => self.export(None),
            choice
                if (FONT_BASE..FONT_BASE + 3).contains(&choice)
                    || (SIZE_BASE..SIZE_BASE + 4).contains(&choice) =>
            {
                self.change_style(choice)
            }
            EDITOR => {
                self.batch_output = None;
                self.editor = !self.editor;
                self.render();
                let text = if self.editor && self.doc.layout.is_some() {
                    tr("Одна строка на реплику")
                } else if self.doc.manual {
                    tr("Есть несохранённые правки")
                } else if self.doc.pdf.is_some() {
                    tr("Перевод сохранён")
                } else if self.doc.path.is_some() {
                    tr("Файл открыт")
                } else {
                    intro()
                };
                self.status(text, self.read_notes.clone());
                self.ui.focus(if self.editor { SOURCE } else { OPEN });
            }
            FOLDER => self.reveal(true),
            FROM | TO => {
                if let Some(label) = self.ui.choose_language(id, id == FROM) {
                    if label != self.ui.text(id) {
                        self.ui.set(id, &label);
                        self.changed();
                        if id == FROM
                            && self.doc.layout.is_some()
                            && self.batch_output.is_none()
                            && !self.doc.source_edited
                            && !has_text(&self.doc.result)
                        {
                            if let Some(path) = self.doc.path.clone() {
                                self.open(path);
                            }
                        }
                    }
                }
            }
            SWAP => {
                let mut from = self.ui.text(FROM);
                if language(&from) == "auto" {
                    let Some(choice) = self.ui.choose_language(FROM, false) else {
                        return;
                    };
                    from = choice;
                }
                self.ui.set(FROM, &self.ui.text(TO));
                self.ui.set(TO, &from);
                if has_text(&self.doc.result) {
                    std::mem::swap(&mut self.doc.source, &mut self.doc.result);
                    self.doc.stale = false;
                    self.doc.pdf = None;
                    self.render();
                }
                self.status(tr("Языки поменялись местами"), vec![]);
            }
            POLISH => {
                self.polish = !self.polish;
                self.status(
                    if self.polish {
                        tr("Второй проход для проверки перевода")
                    } else {
                        tr("Быстрый перевод за один проход")
                    },
                    vec![],
                );
            }
            GLOSSARY => {
                if let Some(value) = self.ui.glossary(&self.glossary) {
                    self.glossary = value;
                    self.status(
                        if self.glossary.trim().is_empty() {
                            tr("Словарь пуст")
                        } else {
                            tr("Словарь будет учтён при переводе")
                        },
                        vec![],
                    );
                }
            }
            OPEN => {
                if let Some(path) = self.ui.choose_file(None) {
                    self.open(path);
                }
            }
            BATCH => self.batch(Vec::new()),
            SAVE => self.save(false),
            CONTEXT_SAVE => self.save(self.doc.layout.is_some()),
            BUBBLES => self.save(true),
            PASTE => self.ui.paste(),
            COPY => {
                let copied = self.ui.copy();
                self.status(
                    if copied {
                        tr("Перевод страницы скопирован")
                    } else {
                        tr("Буфер обмена недоступен")
                    },
                    vec![],
                );
            }
            CLEAR => {
                if self.doc.can_replace(&self.ui) {
                    self.doc = Document::blank();
                    self.batch_output = None;
                    self.read_notes.clear();
                    self.render();
                    self.status(intro(), vec![]);
                }
            }
            PREV | NEXT => {
                if id == PREV {
                    self.doc.page = self.doc.page.saturating_sub(1);
                } else {
                    self.doc.page = (self.doc.page + 1).min(self.doc.source.len() - 1);
                }
                self.render();
            }
            STATUS | NOTES | HELP => {
                let help = format!(
                    "Ctrl + O    {}\nCtrl + B    {}\nCtrl + Enter    {}\nCtrl + S    {}\nCtrl + Shift + S    {}\nEsc    {}\n\n{} {}\n\n{}",
                    tr("Открыть файл"), tr("Несколько файлов и сборка PDF"), tr("Основное действие"),
                    tr("Сохранить как…"), tr("PDF с рисунками"), tr("Отменить операцию"),
                    tr("Для PDF с рисунками сохраняйте по одной реплике на строку."),
                    tr("Пустая строка оставляет исходную реплику на месте."),
                    tr("Для сканов сначала укажите язык оригинала. Переводчик получает только текст.")
                );
                self.ui.inform(if id == HELP || self.details.is_empty() {
                    &help
                } else {
                    &self.details
                });
            }
            TRANSLATE => match self.primary() {
                Primary::Translate if !self.editor => self.click(OPEN),
                Primary::Translate | Primary::TranslatePdf => self.translate(),
                Primary::Save => self.save(true),
                Primary::Restyle => self.export(None),
                Primary::Pdf => self.reveal(false),
                Primary::Folder => self.reveal(true),
            },
            _ => {}
        }
    }
    fn run(mut self, arguments: Vec<PathBuf>) {
        self.render();
        self.status(intro(), vec![]);
        self.ui.show();
        self.load(arguments.into_iter().filter(|path| path.exists()).collect());
        loop {
            match self.ui.event() {
                Event::Wake => self.receive(),
                Event::Dropped(paths) => self.load(paths),
                Event::Click(id) => self.click(id),
                Event::Edited(id) => {
                    if self.active.is_none() && self.doc.edits(&self.ui, id) {
                        self.update();
                        if self.doc.stale {
                            self.status(tr("Перевод нужно обновить"), vec![]);
                        } else if id == RESULT {
                            self.status(tr("Перевод отредактирован"), vec![]);
                        }
                    }
                }
                Event::Close => {
                    if self.doc.can_replace(&self.ui) {
                        self.cancel();
                        self.stop.stop();
                        break;
                    }
                }
            }
        }
    }
}

fn same_path(a: &Path, b: &Path) -> bool {
    let key = |p: &Path| {
        p.canonicalize()
            .unwrap_or_else(|_| p.into())
            .to_string_lossy()
            .to_lowercase()
    };
    key(a) == key(b)
}

fn main() {
    i18n::init();
    let arguments: Vec<PathBuf> = std::env::args_os().skip(1).map(PathBuf::from).collect();
    if !ui::setup::prepare(&project_root()) {
        return;
    }
    if arguments
        .first()
        .is_some_and(|v| v == Path::new("--review") || v == Path::new("--letter"))
    {
        if let Err(error) = review::run(&project_root(), &arguments) {
            eprintln!("{error}");
            std::process::exit(1);
        }
        return;
    }
    match Window::new() {
        Ok(ui) => App::new(ui).run(arguments),
        Err(e) => ui::startup_error(&e),
    }
}

#[test]
fn locale_change_preserves_live_text_paths_notes_and_language_codes() {
    let mut app = App::new(Window::new().unwrap());
    app.editor = true;
    app.doc.source[0].text = "Открыть файл".into();
    app.doc.result[0].text = "Перевести".into();
    app.doc.manual = true;
    app.glossary = "Файл = File".into();
    app.ui.set(FROM, "Китайский · традиционный");
    app.ui.set(TO, "en-AU");
    app.status("Готово", vec!["Файл открыт".into()]);
    app.render();
    app.ui.set(RESULT, "Файл открыт");
    for index in 1..i18n::COUNT {
        app.click(LOCALE_BASE + index as i32);
        assert_eq!(i18n::selected(), index);
        assert_eq!(app.ui.text(OPEN), tr("Открыть файл"));
        assert_eq!(app.ui.text(SOURCE), "Открыть файл");
        assert_eq!(app.ui.text(RESULT), "Файл открыт");
        assert_eq!(app.doc.result[0].text, "Перевести");
        assert!(app.doc.manual);
        assert_eq!(app.settings().from, "zh-Hant");
        assert_eq!(app.settings().to, "en-AU");
        assert_eq!(app.settings().glossary, "Файл = File");
        assert_eq!(app.details, "Файл открыт");
        assert_eq!(app.ui.text(NOTES), format!("{} · 1", tr("Замечания")));
        for &(label, code) in LANGUAGES {
            assert_eq!(language(tr(label)), code);
        }
    }
    app.editor = false;
    app.doc.layout = Some(Arc::new(Value::Null));
    app.doc.path = Some(PathBuf::from(r"C:\Открыть файл\Перевести.pdf"));
    app.click(LOCALE_BASE + 2);
    assert!(app.ui.text(OPEN).starts_with("Перевести.pdf"));
    assert!(app.ui.text(FOLDER).ends_with(r"C:\Открыть файл"));
    assert_eq!(app.ui.text(MORE), "More");
    app.click(LOCALE_BASE + 1);
}

#[test]
fn illustrated_file_shows_exact_pdf_path_and_keeps_unsaved_translation() {
    let temp = tempfile::tempdir().unwrap();
    let source = temp.path().join("Глава.pdf");
    let saved = temp.path().join("Глава — перевод (2).pdf");
    let mut app = App::new(Window::new().unwrap());
    let finish = |app: &mut App, output: Output| {
        let (tx, rx) = mpsc::channel();
        app.active = Some((Arc::new(AtomicBool::new(false)), rx));
        tx.send(Message::Done(Ok(output))).unwrap();
        app.receive();
    };
    let pages = |word: &str| {
        (1..=88)
            .map(|number| Page {
                number,
                text: word.into(),
            })
            .collect()
    };
    finish(
        &mut app,
        Output::Opened(
            source,
            pages("Hello"),
            vec!["Проверьте строку".into()],
            Some(Value::Null),
        ),
    );
    assert!(!app.editor);
    assert!(app.ui.text(OPEN).contains("88 страниц"));
    assert_eq!(app.ui.text(TRANSLATE), "Перевести и сохранить PDF");
    assert_eq!(app.ui.text(STATUS), "Готово к переводу");
    let translated = |pdf| Output::Translated {
        pages: pages("Привет"),
        notes: vec![],
        elapsed: 2.,
        pdf: Some(pdf),
    };
    finish(&mut app, translated(Ok(saved.clone())));
    assert_eq!(app.ui.text(TRANSLATE), "Открыть PDF");
    assert!(app.ui.text(FOLDER).contains(saved.to_str().unwrap()));
    app.click(EDITOR);
    assert!(app.editor);
    app.click(NEXT);
    assert_eq!(app.ui.text(RESULT), "Привет");
    app.ui.set(RESULT, "Здравствуй");
    assert!(app.doc.edits(&app.ui, RESULT));
    assert_eq!(app.primary(), Primary::Save);
    assert!(app.output().is_none());
    app.click(EDITOR);
    assert_eq!(app.ui.text(TRANSLATE), "Сохранить PDF");
    assert!(!app.ui.text(FOLDER).contains(saved.to_str().unwrap()));
    let (tx, rx) = mpsc::channel();
    app.active = Some((Arc::new(AtomicBool::new(true)), rx));
    tx.send(Message::Done(Ok(translated(Err(
        "Операция отменена".into()
    )))))
    .unwrap();
    app.receive();
    assert!(app.editor && app.doc.manual);
    assert_eq!(app.ui.text(RESULT), "Привет");
    assert_eq!(app.ui.text(TRANSLATE), "Сохранить PDF");
}

#[test]
fn pdf_style_tracks_only_successful_exports() {
    let temp = tempfile::tempdir().unwrap();
    let first = temp.path().join("Глава — перевод.pdf");
    let second = temp.path().join("Глава — перевод (2).pdf");
    let mut app = App::new(Window::new().unwrap());
    app.doc.path = Some(temp.path().join("Глава.pdf"));
    app.doc.layout = Some(Arc::new(Value::Null));
    app.doc.source[0].text = "Hello".into();
    let finish = |app: &mut App, result: Result<Output, String>| {
        let (tx, rx) = mpsc::channel();
        app.active = Some((Arc::new(AtomicBool::new(false)), rx));
        if result.is_err() {
            app.click(CANCEL);
        }
        tx.send(Message::Done(result)).unwrap();
        app.receive();
    };
    finish(
        &mut app,
        Ok(Output::Translated {
            pages: vec![Page {
                number: 1,
                text: "Привет".into(),
            }],
            notes: vec![],
            elapsed: 0.,
            pdf: Some(Ok(first.clone())),
        }),
    );
    assert_eq!(app.primary(), Primary::Pdf);
    app.click(SIZE_BASE + 2);
    assert_eq!(app.primary(), Primary::Restyle);
    assert_eq!(app.ui.text(TRANSLATE), "Обновить PDF");
    assert!(app.ui.text(FOLDER).contains("Предыдущая версия PDF"));
    app.click(SIZE_BASE + 1);
    assert_eq!(app.primary(), Primary::Pdf);
    assert_eq!(app.ui.text(TRANSLATE), "Открыть PDF");
    assert!(app.ui.text(FOLDER).contains("PDF сохранён"));

    app.click(FONT_BASE + 1);
    app.click(SIZE_BASE + 3);
    finish(&mut app, Err("Операция отменена.".into()));
    assert_eq!(app.output(), Some(first.as_path()));
    assert_eq!(app.primary(), Primary::Restyle);
    assert_eq!((app.lettering.font, app.lettering.size), (1, 3));
    assert_eq!(app.doc.result[0].text, "Привет");

    finish(&mut app, Ok(Output::Saved(second.clone(), vec![], true)));
    assert_eq!(app.output(), Some(second.as_path()));
    assert_eq!(app.primary(), Primary::Pdf);
    assert!(app.ui.text(FOLDER).contains(second.to_str().unwrap()));
    app.click(FONT_BASE);
    app.click(SIZE_BASE + 1);
    app.click(FONT_BASE + 1);
    assert_eq!(app.primary(), Primary::Restyle);
    app.click(SIZE_BASE + 3);
    assert_eq!(app.primary(), Primary::Pdf);
    assert_eq!(app.ui.text(TRANSLATE), "Открыть PDF");
}

#[test]
fn page_edits_and_line_breaks_survive_navigation() {
    let mut app = App::new(Window::new().unwrap());
    app.doc = Document::new(
        vec![
            Page {
                number: 1,
                text: "First\nSecond".into(),
            },
            Page {
                number: 2,
                text: "次のページ".into(),
            },
        ],
        None,
    );
    app.render();
    assert_eq!(app.ui.text(SOURCE), "First\r\nSecond");
    assert!(!app.doc.edits(&app.ui, SOURCE));
    app.ui.set(RESULT, "Первая\r\nВторая");
    assert!(app.doc.edits(&app.ui, RESULT));
    app.click(NEXT);
    assert_eq!(app.ui.text(SOURCE), "次のページ");
    assert!(app.ui.text(RESULT).is_empty());
    app.click(PREV);
    assert_eq!(app.ui.text(RESULT), "Первая\r\nВторая");
    assert!(app.doc.manual);
    assert_eq!(app.doc.source[0].text, "First\nSecond");
}

#[test]
#[ignore = "requires the optional Python PDF helper"]
fn document_conversion() {
    let temp = tempfile::tempdir().unwrap();
    let path = temp.path().join("Тест.pdf");
    let cancel = AtomicBool::new(false);
    let root = project_root();
    let pages = vec![
        Page {
            number: 1,
            text: "Доброе утро!".into(),
        },
        Page {
            number: 2,
            text: "Thank you.".into(),
        },
    ];
    let mut files = files::Converter::new(&root);
    files.save(&path, &pages, &cancel).unwrap();
    let (loaded, _, layout) = files.read(&path, "auto", &cancel, |_, _| {}).unwrap();
    assert!(layout.is_some());
    assert_eq!(loaded.len(), 2);
    for (out, original) in loaded.iter().zip(&pages) {
        assert!(out.text.contains(&original.text), "{out:?}");
    }
    let before = std::fs::read(&path).unwrap();
    let old = temp.path().join("Тест — перевод.pdf");
    std::fs::write(&old, b"keep").unwrap();
    let mut edit = loaded;
    edit[0].text = edit[0].text.replace("Доброе утро!", "Good morning!");
    edit[1].text = edit[1].text.replace("Thank you.", "Спасибо!");
    let (output, _) = jobs::save_illustrated(
        &mut files,
        &path,
        &layout.unwrap(),
        &edit,
        "ru",
        jobs::Lettering::default(),
        &cancel,
        |_| {},
    )
    .unwrap();
    assert_eq!(output, temp.path().join("Тест — перевод (2).pdf"));
    assert_eq!(std::fs::read(&path).unwrap(), before);
    assert_eq!(std::fs::read(&old).unwrap(), b"keep");
    let (translated, _, _) = files.read(&output, "auto", &cancel, |_, _| {}).unwrap();
    assert_eq!(translated.len(), 2);
    assert!(translated[1].text.contains("Спасибо"));
}

#[test]
#[ignore = "requires the local translation service"]
fn local_model() {
    let start = Instant::now();
    let cancel = AtomicBool::new(false);
    let mut engine = server::Server::new(project_root());
    engine.ensure_ready(&cancel).unwrap();
    println!("Ready in {:?}", start.elapsed());
    for text in [
        "Good morning! The train leaves at nine.",
        "駅はどこですか？",
    ] {
        let time = Instant::now();
        let (result, notes) = translate::translate(
            &[Page {
                number: 1,
                text: text.into(),
            }],
            "auto",
            "ru",
            "",
            false,
            |s, t| engine.chat(s, t, &cancel),
            |_, _| {},
        )
        .unwrap();
        println!("{:?}, {:?} in {:?}", result, notes, time.elapsed());
        assert!(result[0].text.contains(['а', 'е', 'о', 'и']));
    }
}

#[test]
#[ignore = "requires the local model and PDF helper"]
fn reopen_book_and_resume_automatic_export() {
    let root = project_root();
    let temp = tempfile::tempdir().unwrap();
    let original = temp.path().join("Book.pdf");
    let cancel = AtomicBool::new(false);
    let server = Mutex::new(server::Server::new(root.clone()));
    let run = |work: Work| work.run(&root, &server, &cancel, |_| {}).unwrap();
    let initial = ["Good morning!", "Where is the station?"]
        .iter()
        .enumerate()
        .map(|(i, text)| Page {
            number: i + 1,
            text: text.to_string(),
        })
        .collect();
    run(Work::Save(original.clone(), initial));
    let open = || {
        let Output::Opened(_, pages, _, Some(layout)) =
            run(Work::Open(original.clone(), "en".into()))
        else {
            panic!("missing layout")
        };
        (pages, layout)
    };
    let (pages, layout) = open();
    let cache = translate::recovery::Recovery::for_book(
        layout["stamp"].as_str().unwrap(),
        "en",
        "ru",
        "",
        false,
    )
    .unwrap();
    let mut saved = translate::Checkpoint::default();
    cache.attach(&mut saved);
    let mut calls = 0;
    let interrupted = translate::resume(
        &pages,
        ("en", "ru", "", false),
        &mut saved,
        |_, _| {
            calls += 1;
            if calls == 1 {
                Ok(r#"{"lines":{"1":"Утренний привет!"}}"#.into())
            } else {
                Err("interrupted".into())
            }
        },
        |_, _| {},
    );
    assert!(interrupted.is_err());
    assert_eq!(saved.completed(), 1);
    drop(saved);
    let settings = jobs::Settings {
        from: "en".into(),
        to: "ru".into(),
        glossary: String::new(),
        polish: false,
        lettering: jobs::Lettering::default(),
    };
    let (pages, layout) = open();
    let Output::Translated {
        pages,
        pdf: Some(Ok(output)),
        ..
    } = run(Work::Translate(
        pages,
        settings,
        Some((original.clone(), Arc::new(layout))),
        Arc::default(),
    ))
    else {
        panic!("missing export")
    };
    assert!(pages[0].text.contains("Утренний привет!"));
    assert!(pages[1].text.contains(['а', 'е', 'и', 'о']));
    assert_ne!(original, output);
    let Output::Opened(_, exported, _, _) = run(Work::Open(output, "ru".into())) else {
        panic!("cannot open exported PDF")
    };
    assert_eq!(exported.len(), 2);
    assert!(exported[0].text.contains("Утренний привет!"));
    let mut check = translate::Checkpoint::default();
    cache.attach(&mut check);
    assert_eq!(check.completed(), 0);
}
