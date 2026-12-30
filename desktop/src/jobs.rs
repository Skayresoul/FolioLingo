use crate::i18n::tr;
use crate::{
    files::Converter,
    server::Server,
    translate,
    ui::batch::{BatchPlan, Mode},
    Page,
};
use std::{
    io::{ErrorKind, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
};

#[derive(Clone, Copy, Debug)]
pub struct Lettering {
    pub font: usize,
    pub size: usize,
}

impl Default for Lettering {
    fn default() -> Self {
        Self { font: 0, size: 1 }
    }
}

pub struct Settings {
    pub from: String,
    pub to: String,
    pub polish: bool,
    pub glossary: String,
    pub lettering: Lettering,
}

impl Settings {
    pub fn translate(
        &self,
        pages: &[Page],
        checkpoint: &mut translate::Checkpoint,
        server: &Mutex<Server>,
        cancel: &AtomicBool,
        notify: impl Fn(String),
    ) -> Result<(Vec<Page>, Vec<String>), String> {
        let mut engine = server.lock().unwrap_or_else(|e| e.into_inner());
        let mut ready = false;
        let current = std::cell::Cell::new(0);
        let mut interrupted = None;
        translate::resume(
            pages,
            (&self.from, &self.to, &self.glossary, self.polish),
            checkpoint,
            |system, text| {
                if !ready {
                    notify(tr("Подготовка движка перевода…").into());
                    engine.ensure_ready(cancel)?;
                    ready = true;
                }
                let step = if interrupted == Some(current.get()) {
                    tr("Повторный перевод")
                } else if text.contains("\"draft\":") {
                    tr("Вычитка")
                } else {
                    tr("Перевод")
                };
                notify(if pages.len() > 1 {
                    format!("{step} · {}/{}", current.get(), pages.len())
                } else {
                    format!("{step}…")
                });
                let reply = engine.chat(system, text, cancel)?;
                interrupted = reply.is_empty().then_some(current.get());
                Ok(reply)
            },
            |i, _| current.set(i),
        )
    }
}

pub struct Report {
    pub summary: String,
    pub details: String,
    pub output: Option<PathBuf>,
}

fn publish(
    mut staged: tempfile::TempPath,
    folder: &Path,
    stem: &str,
    ext: &str,
) -> Result<PathBuf, String> {
    for i in 1..=100_000 {
        let suffix = if i == 1 {
            String::new()
        } else {
            format!(" ({i})")
        };
        let path = folder.join(format!("{stem}{suffix}.{ext}"));
        match staged.persist_noclobber(&path) {
            Ok(()) => return Ok(path),
            Err(e) if e.error.kind() == ErrorKind::AlreadyExists => staged = e.path,
            Err(e) => return Err(e.error.to_string()),
        }
    }
    Err(tr("Не удалось подобрать свободное имя.").into())
}

fn save_pdf(
    input: &Path,
    folder: &Path,
    cancel: &AtomicBool,
    render: impl FnOnce(&Path) -> Result<Vec<String>, String>,
) -> Result<(PathBuf, Vec<String>), String> {
    if cancel.load(Ordering::Acquire) {
        return Err(tr("Операция отменена.").into());
    }
    let stem = if input.is_dir() {
        input.file_name()
    } else {
        input.file_stem()
    }
    .ok_or(tr("Не удалось определить имя исходного файла."))?
    .to_string_lossy();
    let scratch = tempfile::tempdir_in(folder).map_err(|e| {
        format!(
            "{} «{}». {e}",
            tr("Не удалось сохранить PDF в папке"),
            folder.display()
        )
    })?;
    let stage = tempfile::TempPath::try_from_path(scratch.path().join("output.pdf"))
        .map_err(|e| e.to_string())?;
    let notes = render(&stage)?;
    if cancel.load(Ordering::Acquire) {
        return Err(tr("Операция отменена.").into());
    }
    if !stage.metadata().is_ok_and(|m| m.is_file() && m.len() > 0) {
        return Err(tr("Не удалось создать PDF.").into());
    }
    let output = publish(stage, folder, &format!("{stem} — {}", tr("перевод")), "pdf")?;
    Ok((output, notes))
}

#[allow(clippy::too_many_arguments)]
pub fn save_illustrated(
    files: &mut Converter<'_>,
    original: &Path,
    layout: &serde_json::Value,
    pages: &[Page],
    target: &str,
    lettering: Lettering,
    cancel: &AtomicBool,
    notify: impl Fn(String),
) -> Result<(PathBuf, Vec<String>), String> {
    let original = std::path::absolute(original).map_err(|e| e.to_string())?;
    let folder = original
        .parent()
        .ok_or(tr("Не удалось определить папку для PDF."))?;
    save_pdf(&original, folder, cancel, |stage| {
        files.save_bubbles(
            stage,
            &original,
            layout,
            pages,
            target,
            lettering,
            cancel,
            |i, n| {
                notify(format!("{} · {i}/{n}", tr("Вёрстка PDF")));
            },
        )
    })
}

struct Queue<'a> {
    files: Converter<'a>,
    server: &'a Mutex<Server>,
    settings: Settings,
    cancel: &'a AtomicBool,
}

impl Queue<'_> {
    fn book(
        &mut self,
        input: &Path,
        output: &Path,
        notify: impl Fn(String),
    ) -> Result<Vec<String>, String> {
        let (pages, mut notes, layout) =
            self.files
                .read(input, &self.settings.from, self.cancel, |i, n| {
                    notify(format!("{} · {i}/{n}", tr("Чтение")))
                })?;
        let (translated, warnings) = self.settings.translate(
            &pages,
            &mut translate::Checkpoint::default(),
            self.server,
            self.cancel,
            &notify,
        )?;
        notes.extend(warnings);
        if let Some(layout) = layout {
            notes.extend(self.files.save_bubbles(
                output,
                input,
                &layout,
                &translated,
                &self.settings.to,
                self.settings.lettering,
                self.cancel,
                |i, n| notify(format!("{} · {i}/{n}", tr("Вёрстка"))),
            )?);
        } else {
            self.files.save(output, &translated, self.cancel)?;
        }
        Ok(notes)
    }

    fn separate(
        &mut self,
        input: &Path,
        folder: &Path,
        notify: impl Fn(String),
    ) -> Result<(PathBuf, Vec<String>), String> {
        let cancel = self.cancel;
        save_pdf(input, folder, cancel, |stage| {
            self.book(input, stage, notify)
        })
    }
}

pub fn run(
    plan: BatchPlan,
    settings: Settings,
    root: &Path,
    server: &Mutex<Server>,
    cancel: &AtomicBool,
    notify: impl Fn(String),
) -> Result<Report, String> {
    let BatchPlan {
        mode,
        inputs,
        destination,
    } = plan;
    let total = inputs.len();
    if total == 0 {
        return Err(tr("Добавьте файлы в список.").into());
    }
    let mut queue = Queue {
        files: Converter::new(root),
        server,
        settings,
        cancel,
    };
    if mode != Mode::Separate {
        if inputs
            .iter()
            .any(|path| crate::same_path(path, &destination))
        {
            return Err(tr("Выберите имя, отличное от исходных файлов.").into());
        }
        let progress = |i, n| notify(format!("{} · {i}/{n}", tr("Сборка PDF")));
        let notes = if mode == Mode::MergeOnly {
            queue.files.merge(&inputs, &destination, cancel, progress)?;
            vec![]
        } else {
            let temp = tempfile::tempdir().map_err(|e| e.to_string())?;
            let original = temp.path().join("images.pdf");
            queue.files.merge(&inputs, &original, cancel, progress)?;
            queue.book(&original, &destination, &notify)?
        };
        return Ok(Report {
            summary: if notes.is_empty() {
                format!(
                    "{} · {}",
                    tr("PDF сохранён"),
                    crate::i18n::count(total, "страница", "страницы", "страниц")
                )
            } else {
                tr("PDF сохранён · Замечания").into()
            },
            details: format!("{}\n\n{}", destination.display(), notes.join("\n")),
            output: Some(destination),
        });
    }
    if !destination.is_dir() {
        return Err(tr("Выберите папку для результатов.").into());
    }
    let mut lines = Vec::new();
    let mut saved = 0;
    let mut errors = 0;
    let mut reviews = 0;
    for (index, input) in inputs.iter().enumerate() {
        if cancel.load(Ordering::Acquire) {
            break;
        }
        let name = input.file_name().unwrap_or_default().to_string_lossy();
        let progress = |stage: String| notify(format!("{}/{total} · {stage} · {name}", index + 1));
        progress(tr("Открытие").into());
        match queue.separate(input, &destination, progress) {
            Ok((path, notes)) => {
                saved += 1;
                if !notes.is_empty() {
                    reviews += 1;
                }
                lines.push(format!("{} → {}", input.display(), path.display()));
                lines.extend(notes.into_iter().map(|n| format!("  {n}")));
            }
            Err(_) if cancel.load(Ordering::Acquire) => break,
            Err(error) => {
                errors += 1;
                lines.push(format!("{} · {} — {error}", tr("Ошибка"), input.display()));
            }
        }
    }
    let state = if cancel.load(Ordering::Acquire) {
        tr("Остановлено")
    } else {
        tr("Готово")
    };
    let summary = format!("{state} · PDF {saved}/{total} · {}", tr("Отчёт"));
    let header = format!(
        "{}\n{} — {saved}/{total}\n{} — {errors}\n{} — {reviews}",
        destination.display(),
        tr("Сохранено PDF"),
        tr("Ошибок"),
        tr("Файлов с замечаниями")
    );
    let body = lines.join("\r\n");
    let saved_log = write_report(&destination, &format!("{header}\r\n\r\n{body}"));
    let details = match saved_log {
        Ok(path) => format!(
            "{header}\n\n{} {}\n\n{}",
            tr("Отчёт сохранён в"),
            path.display(),
            lines
                .iter()
                .take(10)
                .cloned()
                .collect::<Vec<_>>()
                .join("\n")
        ),
        Err(e) => format!(
            "{header}\n\n{} {e}\n{body}",
            tr("Не удалось сохранить отчёт.")
        ),
    };
    Ok(Report {
        summary,
        details,
        output: Some(destination),
    })
}

fn write_report(folder: &Path, text: &str) -> Result<PathBuf, String> {
    let mut file = tempfile::NamedTempFile::new_in(folder).map_err(|e| e.to_string())?;
    file.write_all(text.as_bytes()).map_err(|e| e.to_string())?;
    publish(file.into_temp_path(), folder, tr("Отчёт о переводе"), "txt")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn punctuation_only_pages_do_not_start_the_model() {
        let settings = Settings {
            from: "auto".into(),
            to: "ru".into(),
            polish: false,
            glossary: String::new(),
            lettering: Lettering::default(),
        };
        let pages = vec![Page {
            number: 1,
            text: "…?!\n123".into(),
        }];
        let server = Mutex::new(Server::new(tempfile::tempdir().unwrap().path().to_owned()));
        let (result, _) = settings
            .translate(
                &pages,
                &mut translate::Checkpoint::default(),
                &server,
                &AtomicBool::new(false),
                |_| panic!("unexpected engine startup"),
            )
            .unwrap();
        assert_eq!(result, pages);
    }

    #[test]
    fn automatic_name_is_a_sibling_and_preserves_existing_files() {
        let temp = tempfile::tempdir().unwrap();
        let folder = temp.path();
        let original = folder.join("Глава.2.pdf");
        let images = folder.join("Глава.2");
        fs::write(&original, "original").unwrap();
        fs::create_dir(&images).unwrap();
        let save = |input: &Path, content: &str| {
            save_pdf(input, folder, &AtomicBool::new(false), |stage| {
                fs::write(stage, content).unwrap();
                Ok(vec!["Проверить страницу".into()])
            })
            .unwrap()
        };
        let (one, notes) = save(&original, "first");
        let (two, _) = save(&images, "second");
        let (three, _) = save(&original, "third");
        assert_eq!(one, folder.join("Глава.2 — перевод.pdf"));
        assert_eq!(two, folder.join("Глава.2 — перевод (2).pdf"));
        assert_eq!(three, folder.join("Глава.2 — перевод (3).pdf"));
        assert_eq!(notes, ["Проверить страницу"]);
        assert_eq!(fs::read_to_string(original).unwrap(), "original");
        assert_eq!(fs::read_to_string(one).unwrap(), "first");
        assert_eq!(fs::read_to_string(two).unwrap(), "second");
        assert_eq!(fs::read_to_string(three).unwrap(), "third");
        assert_eq!(fs::read_dir(images).unwrap().count(), 0);
        assert_eq!(fs::read_dir(folder).unwrap().count(), 5);
    }

    #[test]
    fn failed_or_cancelled_export_removes_staging_files() {
        let temp = tempfile::tempdir().unwrap();
        let folder = temp.path();
        let input = folder.join("source.png");
        fs::write(&input, "original").unwrap();
        let cancel = AtomicBool::new(false);
        let result = save_pdf(&input, folder, &cancel, |stage| {
            fs::write(stage, "partial").unwrap();
            fs::write(stage.with_extension("tmp"), "converter scratch").unwrap();
            Err("render error".into())
        });
        assert_eq!(result.unwrap_err(), "render error");
        assert!(save_pdf(&input, folder, &cancel, |_| Ok(vec![])).is_err());
        let stopped = save_pdf(&input, folder, &cancel, |stage| {
            fs::write(stage, "completed but cancelled").unwrap();
            cancel.store(true, Ordering::Release);
            Ok(vec![])
        });
        assert!(stopped.is_err());
        assert_eq!(fs::read_dir(folder).unwrap().count(), 1);
        assert_eq!(fs::read_to_string(input).unwrap(), "original");
    }

    #[test]
    #[ignore = "requires Python, local translation service and OCR"]
    fn batch_end_to_end() {
        let root = crate::project_root();
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path();
        let images = vec![dir.join("2.png"), dir.join("10.png")];
        let fixture = r#"
import pymupdf as f
with f.open() as book:
    for name, words in [('2','GOOD MORNING!'),('10','THANK YOU!')]:
        page=book.new_page(width=500,height=360)
        page.draw_oval((25,75,475,285),width=3)
        page.insert_text((119,190),words,fontname='hebo',fontsize=30)
        page.get_pixmap(matrix=f.Matrix(2,2)).save(name+'.png')
    book.save('book.pdf')
"#;
        let python = std::env::var_os("MANGA_PYTHON").unwrap_or_else(|| "python.exe".into());
        assert!(std::process::Command::new(python)
            .args(["-c", fixture])
            .current_dir(dir)
            .status()
            .unwrap()
            .success());
        let cancel = AtomicBool::new(false);
        let server = Mutex::new(Server::new(root.clone()));
        let run_mode = |mode, inputs, destination: PathBuf| {
            let plan = BatchPlan {
                mode,
                inputs,
                destination: destination.clone(),
            };
            let opts = Settings {
                from: "en".into(),
                to: "ru".into(),
                polish: false,
                glossary: String::new(),
                lettering: Lettering::default(),
            };
            let report = run(plan, opts, &root, &server, &cancel, |s| println!("{s}")).unwrap();
            assert_eq!(report.output, Some(destination));
            println!("{}", report.details);
            report.summary
        };
        let merged = dir.join("merged.pdf");
        run_mode(Mode::MergeOnly, images.clone(), merged.clone());
        assert!(merged.is_file());
        let translated = dir.join("translated.pdf");
        run_mode(Mode::TranslateMerged, images.clone(), translated.clone());
        let mut converter = Converter::new(&root);
        let (pages, _, _) = converter
            .read(&translated, "ru", &cancel, |_, _| {})
            .unwrap();
        assert_eq!(pages.len(), 2);
        assert!(pages[0].text.to_lowercase().contains("утр"), "{pages:?}");
        assert!(pages[1].text.to_lowercase().contains("спасиб"), "{pages:?}");
        let bad = dir.join("bad.pdf");
        std::fs::write(&bad, "not a PDF").unwrap();
        let summary = run_mode(
            Mode::Separate,
            vec![dir.join("book.pdf"), bad, images[1].clone()],
            dir.to_owned(),
        );
        assert!(summary.contains("2/3"), "{summary}");
        assert!(dir.join("book — перевод.pdf").is_file());
        assert!(dir.join("10 — перевод.pdf").is_file());
        assert!(dir.join("Отчёт о переводе.txt").is_file());

        let input = dir.join("book.pdf");
        let (mut pages, _, layout) = converter.read(&input, "en", &cancel, |_, _| {}).unwrap();
        pages[0].text = "Доброе утро!".into();
        pages[1].text = "Спасибо!".into();
        let (auto, _) = save_illustrated(
            &mut converter,
            &input,
            &layout.unwrap(),
            &pages,
            "ru",
            Lettering { font: 1, size: 2 },
            &cancel,
            |_| {},
        )
        .unwrap();
        assert_eq!(auto, dir.join("book — перевод (2).pdf"));
        assert!(auto.is_file());
    }
    #[test]
    fn preserve_existing_outputs() {
        let temp = tempfile::tempdir().unwrap();
        let a = write_report(temp.path(), "first").unwrap();
        let b = write_report(temp.path(), "second").unwrap();
        assert_ne!(a, b);
        assert_eq!(std::fs::read_to_string(a).unwrap(), "first");
        assert_eq!(std::fs::read_to_string(b).unwrap(), "second");
    }
}
