use super::*;
use std::os::windows::ffi::OsStrExt;
use std::path::Path;
use windows_sys::Win32::UI::Shell::ShellExecuteW;

const LANGUAGE_DIALOG: usize = 10;
const GLOSSARY_DIALOG: usize = 11;
const INPUT: i32 = 100;

struct Prompt {
    text: String,
    resource: usize,
    allow_auto: bool,
}

unsafe fn add_choices(
    parent: HMENU,
    title: &str,
    base: i32,
    labels: &[&str],
    selected: usize,
) -> bool {
    let submenu = CreatePopupMenu();
    if submenu.is_null() {
        return false;
    }
    if AppendMenuW(parent, MF_POPUP, submenu as usize, wide(title).as_ptr()) == 0 {
        DestroyMenu(submenu);
        return false;
    }
    for (i, label) in labels.iter().enumerate() {
        let flags = if i == selected { MF_CHECKED } else { MF_STRING };
        if AppendMenuW(submenu, flags, base as usize + i, wide(label).as_ptr()) == 0 {
            return false;
        }
    }
    true
}

unsafe fn center(dialog: HWND) {
    let owner = GetParent(dialog);
    let (mut parent, mut rect) = (RECT::default(), RECT::default());
    if GetWindowRect(owner, &mut parent) == 0 || GetWindowRect(dialog, &mut rect) == 0 {
        return;
    }
    let width = rect.right - rect.left;
    let height = rect.bottom - rect.top;
    let mut x = (parent.left + parent.right - width) / 2;
    let mut y = (parent.top + parent.bottom - height) / 2;
    let mut info = MONITORINFO {
        cbSize: size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    if GetMonitorInfoW(
        MonitorFromWindow(owner, MONITOR_DEFAULTTONEAREST),
        &mut info,
    ) != 0
    {
        let work = info.rcWork;
        x = x.min(work.right - width).max(work.left);
        y = y.min(work.bottom - height).max(work.top);
    }
    SetWindowPos(
        dialog,
        null_mut(),
        x,
        y,
        0,
        0,
        SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
    );
}

unsafe extern "system" fn prompt_proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> isize {
    match msg {
        WM_INITDIALOG => {
            localize_dialog(hwnd);
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, lp);
            let state = lp as *const Prompt;
            let limit = if (*state).resource == LANGUAGE_DIALOG {
                90
            } else {
                2400
            };
            SendDlgItemMessageW(hwnd, INPUT, EM_SETLIMITTEXT, limit, 0);
            SetDlgItemTextW(hwnd, INPUT, wide(&(*state).text).as_ptr());
            SendDlgItemMessageW(hwnd, INPUT, EM_SETSEL, 0, -1);
            center(hwnd);
        }
        WM_COMMAND if wp & 0xffff == IDOK as usize => {
            let state = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *mut Prompt;
            if state.is_null() {
                return 0;
            }
            let edit = GetDlgItem(hwnd, INPUT);
            let mut text = title(edit);
            if (*state).resource == LANGUAGE_DIALOG {
                text = text.trim().to_owned();
                let auto = text.eq_ignore_ascii_case("auto") || text == tr(LANGUAGES[0].0);
                if text.is_empty() || (auto && !(*state).allow_auto) {
                    MessageBoxW(
                        hwnd,
                        wide_caption("Укажите язык, например «Португальский» или pt-BR."),
                        wide_caption("Другой язык"),
                        MB_OK | MB_ICONINFORMATION,
                    );
                    SetFocus(edit);
                    SendMessageW(edit, EM_SETSEL, 0, -1);
                    return 1;
                }
                if auto {
                    text = tr(LANGUAGES[0].0).to_owned();
                }
            }
            (*state).text = text;
            EndDialog(hwnd, IDOK as isize);
        }
        WM_CLOSE | WM_COMMAND if msg == WM_CLOSE || wp & 0xffff == IDCANCEL as usize => {
            EndDialog(hwnd, IDCANCEL as isize);
        }
        _ => return 0,
    }
    1
}

impl Window {
    fn prompt(&self, resource: usize, text: &str, allow_auto: bool) -> Option<String> {
        let mut state = Prompt {
            text: text.to_owned(),
            resource,
            allow_auto,
        };
        let result = unsafe {
            DialogBoxParamW(
                GetModuleHandleW(null()),
                resource as _,
                self.0,
                Some(prompt_proc),
                std::ptr::from_mut(&mut state) as isize,
            )
        };
        if result == IDOK as isize {
            return Some(state.text);
        }
        if result != IDCANCEL as isize {
            self.inform(tr("Не удалось открыть диалоговое окно."));
        }
        None
    }

    pub fn glossary(&self, text: &str) -> Option<String> {
        self.prompt(GLOSSARY_DIALOG, text, false)
    }

    pub fn more_menu(
        &self,
        polish: bool,
        layout: bool,
        translated: bool,
        font: usize,
        size: usize,
    ) -> Option<i32> {
        unsafe {
            let mut anchor = RECT::default();
            if GetWindowRect(self.child(MORE), &mut anchor) == 0 {
                return None;
            }
            let menu = CreatePopupMenu();
            if menu.is_null() {
                self.inform(tr("Не удалось открыть меню."));
                return None;
            }
            let item = |id: i32, label| {
                let flags = if id == POLISH && polish {
                    MF_CHECKED
                } else {
                    MF_STRING
                };
                AppendMenuW(menu, flags, id as usize, label) != 0
            };
            let separator = || AppendMenuW(menu, MF_SEPARATOR, 0, null()) != 0;
            let mut ok =
                item(GLOSSARY, wide_caption("Словарь…")) && item(POLISH, wide_caption("Вычитка"));
            ok &= separator()
                && add_choices(
                    menu,
                    tr("Шрифт PDF"),
                    FONT_BASE,
                    &[tr("Комикс"), tr("Комикс жирный"), tr("Обычный")],
                    font,
                )
                && add_choices(
                    menu,
                    tr("Размер текста в PDF"),
                    SIZE_BASE,
                    &["85%", tr("100% · Авто"), "115%", "130%"],
                    size,
                );
            ok &= separator()
                && add_choices(
                    menu,
                    tr("Язык интерфейса"),
                    LOCALE_BASE,
                    &crate::i18n::menu(),
                    crate::i18n::selected(),
                );
            if translated {
                ok &= separator() && item(SAVE, wide_caption("Сохранить текст как…"));
                if layout {
                    ok &= item(BUBBLES, wide_caption("Сохранить PDF как…"));
                    ok &= item(REEXPORT, wide_caption("Обновить PDF без перевода"));
                    ok &= item(TRANSLATE, wide_caption("Перевести заново"));
                }
            }
            ok &= separator() && item(HELP, wide_caption("Сочетания клавиш"));
            if !ok {
                DestroyMenu(menu);
                self.inform(tr("Не удалось заполнить меню."));
                return None;
            }
            let chosen = TrackPopupMenu(
                menu,
                TPM_RETURNCMD | TPM_NONOTIFY | TPM_WORKAREA | TPM_RIGHTALIGN,
                anchor.right,
                anchor.bottom,
                0,
                self.0,
                null(),
            );
            DestroyMenu(menu);
            (chosen != 0).then_some(chosen)
        }
    }

    pub fn open_output(&self, path: &Path) -> Result<(), String> {
        let path =
            std::path::absolute(path).map_err(|e| format!("{} {e}", tr("Некорректный путь.")))?;
        let resolved = path
            .canonicalize()
            .map_err(|e| format!("{} {e}", tr("Результат недоступен.")))?;
        let pdf = |p: &Path| {
            p.extension()
                .and_then(|s| s.to_str())
                .is_some_and(|s| s.eq_ignore_ascii_case("pdf"))
                && p.file_name()
                    .is_some_and(|s| !s.as_encoded_bytes().contains(&b':'))
        };
        let is_pdf = resolved.is_file() && pdf(&path) && pdf(&resolved);
        if !resolved.is_dir() && !is_pdf {
            return Err(tr("Можно открыть только папку или документ PDF.").into());
        }
        let file: Vec<u16> = path.as_os_str().encode_wide().chain([0]).collect();
        let code = unsafe {
            ShellExecuteW(
                self.0,
                w!("open"),
                file.as_ptr(),
                null(),
                null(),
                SW_SHOWNORMAL,
            )
        } as isize;
        if code <= 32 {
            return Err(format!(
                "{} {code}.",
                tr("Не удалось открыть результат. Код ошибки Windows")
            ));
        }
        Ok(())
    }

    pub fn choose_language(&self, id: i32, allow_auto: bool) -> Option<String> {
        let current = self.text(id);
        let custom = !LANGUAGES.iter().any(|&(name, _)| current == tr(name));
        let other_id = LANGUAGES.len() + 1;
        let selected = unsafe {
            let menu = CreatePopupMenu();
            if menu.is_null() {
                self.inform(tr("Не удалось открыть список языков."));
                return None;
            }
            let mut anchor = RECT::default();
            let mut ok = GetWindowRect(self.child(id), &mut anchor) != 0;
            for (i, &(name, code)) in LANGUAGES.iter().enumerate() {
                if !allow_auto && code == "auto" {
                    continue;
                }
                let flags = if current == tr(name) {
                    MF_CHECKED
                } else {
                    MF_STRING
                };
                ok &= AppendMenuW(menu, flags, i + 1, wide(tr(name)).as_ptr()) != 0;
            }
            ok &= AppendMenuW(menu, MF_SEPARATOR, 0, null()) != 0;
            let flags = if custom { MF_CHECKED } else { MF_STRING };
            ok &= AppendMenuW(menu, flags, other_id, wide_caption("Другой язык…")) != 0;
            if !ok {
                DestroyMenu(menu);
                self.inform(tr("Не удалось заполнить список языков."));
                return None;
            }
            let chosen = TrackPopupMenu(
                menu,
                TPM_RETURNCMD | TPM_NONOTIFY | TPM_WORKAREA,
                anchor.left,
                anchor.bottom,
                0,
                self.0,
                null(),
            );
            DestroyMenu(menu);
            chosen as usize
        };
        if selected == other_id {
            return self.prompt(
                LANGUAGE_DIALOG,
                if custom { &current } else { "" },
                allow_auto,
            );
        }
        LANGUAGES
            .get(selected.checked_sub(1)?)
            .map(|&(name, _)| tr(name).to_owned())
    }

    pub fn choose_file(&self, save_as: Option<&str>) -> Option<PathBuf> {
        self.file_dialog(save_as, false)
    }

    pub fn choose_bubble_pdf(&self, stem: &str) -> Option<PathBuf> {
        let path = self.file_dialog(Some(stem), true)?;
        if !path
            .extension()
            .and_then(|ext| ext.to_str())
            .is_some_and(|ext| ext.eq_ignore_ascii_case("pdf"))
        {
            self.inform(tr(
                "Для перевода в облачках укажите имя файла с расширением .pdf.",
            ));
            return None;
        }
        Some(path)
    }

    fn file_dialog(&self, save_as: Option<&str>, bubbles: bool) -> Option<PathBuf> {
        let save = save_as.is_some();
        let filters = file_filter(if bubbles {
            "PDF с переводом в облачках (*.pdf)\0*.pdf\0"
        } else if save {
            "Текст UTF-8 (*.txt)\0*.txt\0Текстовый PDF (*.pdf)\0*.pdf\0Markdown (*.md)\0*.md\0"
        } else {
            concat!(
                "Все поддерживаемые файлы\0*.txt;*.md;*.pdf;*.cbz;*.zip;*.json;",
                "*.png;*.jpg;*.jpeg;*.jpe;*.jfif;*.webp;*.bmp;*.tif;*.tiff\0",
                "Текст (*.txt, *.md)\0*.txt;*.md\0PDF (*.pdf)\0*.pdf\0",
                "Архивы (*.cbz, *.zip)\0*.cbz;*.zip\0",
                "Изображения\0*.png;*.jpg;*.jpeg;*.jpe;*.jfif;*.webp;*.bmp;*.tif;*.tiff\0",
                "Текст OCR (*.json)\0*.json\0Все файлы\0*.*\0"
            )
        });
        let mut file = wide(save_as.unwrap_or_default());
        file.resize(32768, 0);
        file[32767] = 0;
        let mut dialog = OPENFILENAMEW {
            lStructSize: size_of::<OPENFILENAMEW>() as u32,
            hwndOwner: self.0,
            lpstrTitle: if bubbles {
                wide_caption("Сохранить PDF с переводом в облачках")
            } else if save {
                wide_caption("Сохранить перевод")
            } else {
                wide_caption("Открыть оригинал")
            },
            lpstrFilter: filters.as_ptr(),
            nFilterIndex: 1,
            lpstrFile: file.as_mut_ptr(),
            nMaxFile: file.len() as u32,
            lpstrDefExt: if bubbles {
                w!("pdf")
            } else if save {
                w!("txt")
            } else {
                null()
            },
            Flags: OFN_EXPLORER
                | OFN_NOCHANGEDIR
                | OFN_HIDEREADONLY
                | OFN_DONTADDTORECENT
                | OFN_PATHMUSTEXIST
                | if save {
                    OFN_OVERWRITEPROMPT
                } else {
                    OFN_FILEMUSTEXIST
                },
            ..Default::default()
        };
        let ok = unsafe {
            if save {
                GetSaveFileNameW(&mut dialog)
            } else {
                GetOpenFileNameW(&mut dialog)
            }
        };
        if ok == 0 {
            let error = unsafe { CommDlgExtendedError() };
            if error != 0 {
                self.inform(&format!(
                    "{} {error:#x}.",
                    tr("Не удалось выбрать файл. Код ошибки Windows")
                ));
            }
            return None;
        }
        let end = file.iter().position(|c| *c == 0)?;
        let mut path = PathBuf::from(OsString::from_wide(&file[..end]));
        if save && path.extension().is_none() {
            let extension = match dialog.nFilterIndex {
                _ if bubbles => "pdf",
                2 => "pdf",
                3 => "md",
                _ => "txt",
            };
            path.set_extension(extension);
            if path.exists()
                && !self.confirm(&format!("{} «{}»?", tr("Заменить файл"), path.display()))
            {
                return None;
            }
        }
        Some(path)
    }
}
