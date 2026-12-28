use super::*;
use std::{cell::RefCell, collections::HashSet, path::Path};
use windows_sys::Win32::{
    System::Com::{CoInitializeEx, CoTaskMemFree, CoUninitialize, COINIT_APARTMENTTHREADED},
    UI::Shell::{
        SHBrowseForFolderW, SHGetPathFromIDListEx, StrCmpLogicalW, BIF_EDITBOX, BIF_NEWDIALOGSTYLE,
        BIF_NONEWFOLDERBUTTON, BIF_RETURNONLYFSDIRS, BROWSEINFOW, GPFIDL_DEFAULT,
    },
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    Separate,
    TranslateMerged,
    MergeOnly,
}

pub struct BatchPlan {
    pub inputs: Vec<PathBuf>,
    pub mode: Mode,
    pub destination: PathBuf,
}

const SEPARATE: i32 = 201;
const TRANSLATED: i32 = 202;
const MERGE: i32 = 203;
const ADD_FILES: i32 = 204;
const ADD_FOLDER: i32 = 205;
const LIST: i32 = 206;
const UP: i32 = 207;
const DOWN: i32 = 208;
const REMOVE: i32 = 209;
const RESET: i32 = 210;
const DETAIL: i32 = 211;
const TOTAL: i32 = 212;
const HINT: i32 = 213;

fn is_image(path: &Path) -> bool {
    matches!(
        path.extension()
            .and_then(|s| s.to_str())
            .unwrap_or_default()
            .to_ascii_lowercase()
            .as_str(),
        "png" | "jpg" | "jpeg" | "jpe" | "jfif" | "webp" | "bmp" | "tif" | "tiff"
    )
}

fn name(path: &Path) -> std::borrow::Cow<'_, str> {
    path.file_name()
        .unwrap_or(path.as_os_str())
        .to_string_lossy()
}

fn sorted(paths: Vec<PathBuf>) -> Vec<PathBuf> {
    let mut rows: Vec<_> = paths
        .into_iter()
        .map(|path| (wide(&name(&path)), path))
        .collect();
    rows.sort_by(|(a, _), (b, _)| unsafe { StrCmpLogicalW(a.as_ptr(), b.as_ptr()).cmp(&0) });
    rows.into_iter().map(|(_, path)| path).collect()
}

fn expand_images(paths: &[PathBuf]) -> Result<Vec<PathBuf>, String> {
    let mut result = Vec::new();
    for path in paths {
        if !path.is_dir() {
            result.push(path.clone());
            continue;
        }
        let fail = |e: std::io::Error| {
            format!(
                "{} {}. {e}",
                tr("Не удалось прочитать папку."),
                path.display()
            )
        };
        let mut images = Vec::new();
        for item in std::fs::read_dir(path).map_err(fail)? {
            let item = item.map_err(fail)?;
            if is_image(&item.path()) && item.file_type().map_err(fail)?.is_file() {
                images.push(item.path());
            }
        }
        if images.is_empty() {
            return Err(format!("{} {}", tr("В папке нет изображений."), name(path)));
        }
        result.extend(sorted(images));
    }
    Ok(result)
}

fn unique(paths: &mut Vec<PathBuf>) {
    let mut seen = HashSet::new();
    paths.retain(|p| seen.insert(p.to_string_lossy().to_lowercase()));
}

fn parse_files(buffer: &[u16]) -> Vec<PathBuf> {
    let mut names = buffer
        .split(|&c| c == 0)
        .take_while(|s| !s.is_empty())
        .map(OsString::from_wide);
    let Some(first) = names.next() else {
        return vec![];
    };
    let first = PathBuf::from(first);
    let paths: Vec<_> = names.map(|name| first.join(name)).collect();
    if paths.is_empty() {
        vec![first]
    } else {
        paths
    }
}

unsafe fn notice(hwnd: HWND, text: &str) {
    MessageBoxW(
        hwnd,
        wide(text).as_ptr(),
        wide_caption("Пакетная обработка"),
        MB_OK | MB_ICONINFORMATION,
    );
}

unsafe fn folder(hwnd: HWND, output: bool) -> Option<PathBuf> {
    let initialized = CoInitializeEx(null(), COINIT_APARTMENTTHREADED as u32) >= 0;
    let mut display = [0u16; 260];
    let options = BROWSEINFOW {
        hwndOwner: hwnd,
        pszDisplayName: display.as_mut_ptr(),
        lpszTitle: if output {
            wide_caption("Выберите папку для готовых PDF")
        } else {
            wide_caption("Выберите папку с изображениями")
        },
        ulFlags: BIF_RETURNONLYFSDIRS
            | BIF_EDITBOX
            | if initialized { BIF_NEWDIALOGSTYLE } else { 0 }
            | if output { 0 } else { BIF_NONEWFOLDERBUTTON },
        ..Default::default()
    };
    let pidl = SHBrowseForFolderW(&options);
    let mut buffer = vec![0u16; 32768];
    let picked = !pidl.is_null();
    let ok = picked
        && SHGetPathFromIDListEx(
            pidl,
            buffer.as_mut_ptr(),
            buffer.len() as u32,
            GPFIDL_DEFAULT,
        ) != 0;
    CoTaskMemFree(pidl.cast());
    if initialized {
        CoUninitialize();
    }
    if picked && !ok {
        notice(hwnd, tr("Выберите папку на диске."));
    }
    if !ok {
        return None;
    }
    let n = buffer.iter().position(|&x| x == 0)?;
    Some(PathBuf::from(OsString::from_wide(&buffer[..n])))
}

unsafe fn files(hwnd: HWND, mode: Mode, save: bool) -> Vec<PathBuf> {
    let filter = file_filter(if save {
        "Документ PDF (*.pdf)\0*.pdf\0"
    } else if mode == Mode::Separate {
        concat!(
            "Все поддерживаемые файлы\0*.pdf;*.cbz;*.zip;*.txt;*.md;*.json;",
            "*.png;*.jpg;*.jpeg;*.jpe;*.jfif;*.webp;*.bmp;*.tif;*.tiff\0",
            "Книги и архивы\0*.pdf;*.cbz;*.zip\0Текст и OCR\0*.txt;*.md;*.json\0",
            "Изображения\0*.png;*.jpg;*.jpeg;*.jpe;*.jfif;*.webp;*.bmp;*.tif;*.tiff\0"
        )
    } else {
        "Изображения\0*.png;*.jpg;*.jpeg;*.jpe;*.jfif;*.webp;*.bmp;*.tif;*.tiff\0"
    });
    let mut buffer = if save {
        let mut path = wide(&format!(
            "{}.pdf",
            if mode == Mode::MergeOnly {
                tr("Страницы")
            } else {
                tr("Перевод")
            }
        ));
        path.resize(32768, 0);
        path
    } else {
        vec![0; 1_048_576]
    };
    let mut dialog = OPENFILENAMEW {
        lStructSize: size_of::<OPENFILENAMEW>() as u32,
        hwndOwner: hwnd,
        lpstrFilter: filter.as_ptr(),
        lpstrFile: buffer.as_mut_ptr(),
        nMaxFile: buffer.len() as u32,
        nFilterIndex: 1,
        lpstrTitle: if save {
            wide_caption("Сохранить общий PDF")
        } else {
            wide_caption("Добавить файлы")
        },
        lpstrDefExt: if save { w!("pdf") } else { null() },
        Flags: OFN_EXPLORER
            | OFN_NOCHANGEDIR
            | OFN_HIDEREADONLY
            | OFN_PATHMUSTEXIST
            | OFN_DONTADDTORECENT
            | if save {
                OFN_OVERWRITEPROMPT
            } else {
                OFN_FILEMUSTEXIST | OFN_ALLOWMULTISELECT
            },
        ..Default::default()
    };
    let ok = if save {
        GetSaveFileNameW(&mut dialog)
    } else {
        GetOpenFileNameW(&mut dialog)
    };
    if ok == 0 {
        match CommDlgExtendedError() {
            0 => {}
            FNERR_BUFFERTOOSMALL => notice(
                hwnd,
                tr("Слишком много файлов. Добавьте их в несколько приёмов."),
            ),
            code => notice(
                hwnd,
                &format!("{} {code:#x}.", tr("Ошибка окна выбора файлов Windows")),
            ),
        }
        return vec![];
    }
    if !save {
        return parse_files(&buffer);
    }
    let n = buffer.iter().position(|&c| c == 0).unwrap_or(buffer.len());
    let path = PathBuf::from(OsString::from_wide(&buffer[..n]));
    if !path
        .extension()
        .and_then(|s| s.to_str())
        .is_some_and(|s| s.eq_ignore_ascii_case("pdf"))
    {
        notice(hwnd, tr("Укажите имя с расширением .pdf."));
        return vec![];
    }
    vec![path]
}

unsafe fn selection(hwnd: HWND) -> usize {
    SendDlgItemMessageW(hwnd, LIST, LB_GETCURSEL, 0, 0) as usize
}

impl BatchPlan {
    unsafe fn update(&self, hwnd: HWND) {
        let index = selection(hwnd);
        let count = self.inputs.len();
        let valid = index < count;
        let subtitle = if let Some(path) = self.inputs.get(index) {
            path.to_string_lossy()
        } else {
            tr("Добавьте файлы или перетащите их в это окно.").into()
        };
        SetDlgItemTextW(hwnd, DETAIL, wide(&subtitle).as_ptr());
        for (id, active) in [
            (UP, valid && index > 0),
            (DOWN, valid && index + 1 < count),
            (REMOVE, valid),
            (RESET, count > 0),
            (IDOK, count > 0),
        ] {
            EnableWindow(GetDlgItem(hwnd, id), active.into());
        }
    }

    unsafe fn show_list(&self, hwnd: HWND, index: usize) {
        let list = GetDlgItem(hwnd, LIST);
        SendMessageW(list, WM_SETREDRAW, 0, 0);
        SendMessageW(list, LB_RESETCONTENT, 0, 0);
        for (i, path) in self.inputs.iter().enumerate() {
            let row = wide(&format!("  {}.    {}", i + 1, name(path)));
            SendMessageW(list, LB_ADDSTRING, 0, row.as_ptr() as isize);
        }
        let count = self.inputs.len();
        if count > 0 {
            SendMessageW(list, LB_SETCURSEL, index.min(count - 1), 0);
        }
        SendMessageW(list, WM_SETREDRAW, 1, 0);
        InvalidateRect(list, null(), 1);
        let total = if self.mode == Mode::Separate {
            format!("{}  {count}", tr("В очереди"))
        } else {
            format!("{}  {count}", tr("Страниц"))
        };
        SetDlgItemTextW(hwnd, TOTAL, wide(&total).as_ptr());
        SetDlgItemTextW(
            hwnd,
            HINT,
            if self.mode == Mode::Separate {
                wide_caption("После нажатия «Начать» выберите папку для готовых PDF.")
            } else {
                wide_caption("Порядок страниц в PDF можно менять кнопками «Вверх» и «Вниз».")
            },
        );
        self.update(hwnd);
    }

    unsafe fn add(&mut self, hwnd: HWND, paths: Vec<PathBuf>) -> Result<(), String> {
        if paths.is_empty() {
            return Ok(());
        }
        let mut paths = sorted(paths);
        if self.mode != Mode::Separate {
            paths = expand_images(&paths)?;
        }
        let start = self.inputs.len();
        self.inputs.extend(paths);
        unique(&mut self.inputs);
        self.show_list(hwnd, start);
        Ok(())
    }

    unsafe fn start(&mut self, hwnd: HWND) -> Result<(), String> {
        if self.inputs.is_empty() {
            return Ok(());
        }
        for (i, path) in self.inputs.iter().enumerate() {
            let valid = if self.mode == Mode::Separate {
                path.is_dir()
                    || path.is_file()
                        && (is_image(path)
                            || matches!(
                                path.extension()
                                    .and_then(|s| s.to_str())
                                    .unwrap_or_default()
                                    .to_ascii_lowercase()
                                    .as_str(),
                                "pdf" | "cbz" | "zip" | "txt" | "md" | "json"
                            ))
            } else {
                path.is_file() && is_image(path)
            };
            if !valid {
                SendDlgItemMessageW(hwnd, LIST, LB_SETCURSEL, i, 0);
                self.update(hwnd);
                return Err(if self.mode == Mode::Separate {
                    format!(
                        "{} {}",
                        tr("Файл недоступен или его формат не поддерживается."),
                        name(path)
                    )
                } else {
                    format!("{} {}",tr("Общий PDF можно собрать только из изображений. Уберите этот файл из списка."), name(path))
                });
            }
        }
        let output = if self.mode == Mode::Separate {
            folder(hwnd, true)
        } else {
            files(hwnd, self.mode, true).pop()
        };
        let Some(output) = output else { return Ok(()) };
        if self.mode != Mode::Separate && output.exists() {
            let dest = output.canonicalize().map_err(|e| e.to_string())?;
            for path in &self.inputs {
                if path.canonicalize().map_err(|e| e.to_string())? == dest {
                    return Err(tr("Выберите другое имя, чтобы сохранить оригинал.").into());
                }
            }
        }
        self.destination = output;
        EndDialog(hwnd, IDOK as isize);
        Ok(())
    }

    unsafe fn command(&mut self, hwnd: HWND, id: i32) -> Result<(), String> {
        match id {
            IDOK => return self.start(hwnd),
            ADD_FILES => return self.add(hwnd, files(hwnd, self.mode, false)),
            ADD_FOLDER => {
                if let Some(dir) = folder(hwnd, false) {
                    self.add(hwnd, vec![dir])?;
                }
            }
            SEPARATE | TRANSLATED | MERGE => {
                if id != SEPARATE && self.mode == Mode::Separate {
                    match expand_images(&self.inputs) {
                        Ok(paths) => self.inputs = paths,
                        Err(e) => {
                            CheckRadioButton(hwnd, SEPARATE, MERGE, SEPARATE);
                            return Err(e);
                        }
                    }
                    unique(&mut self.inputs);
                }
                self.mode = match id {
                    TRANSLATED => Mode::TranslateMerged,
                    MERGE => Mode::MergeOnly,
                    _ => Mode::Separate,
                };
                self.show_list(hwnd, selection(hwnd));
            }
            RESET => {
                self.inputs.clear();
                self.show_list(hwnd, 0);
            }
            UP | DOWN | REMOVE => {
                let i = selection(hwnd);
                if i >= self.inputs.len() {
                    return Ok(());
                }
                if id == REMOVE {
                    self.inputs.remove(i);
                    self.show_list(hwnd, i);
                } else {
                    let next = if id == UP {
                        i.saturating_sub(1)
                    } else {
                        (i + 1).min(self.inputs.len() - 1)
                    };
                    self.inputs.swap(i, next);
                    self.show_list(hwnd, next);
                }
            }
            _ => {}
        }
        Ok(())
    }
}

unsafe extern "system" fn batch_proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> isize {
    if msg == WM_INITDIALOG {
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, lp);
    }
    let ptr = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *const RefCell<BatchPlan>;
    let Some(cell) = ptr.as_ref() else { return 0 };
    let Ok(mut plan) = cell.try_borrow_mut() else {
        return 0;
    };
    let id = (wp & 0xffff) as i32;
    match msg {
        WM_INITDIALOG => {
            localize_dialog(hwnd);
            CheckRadioButton(hwnd, SEPARATE, MERGE, SEPARATE);
            plan.show_list(hwnd, 0);
        }
        WM_CLOSE | WM_COMMAND if msg == WM_CLOSE || id == IDCANCEL => {
            EndDialog(hwnd, IDCANCEL as isize);
        }
        WM_COMMAND if id == LIST && (wp >> 16) as u32 == LBN_SELCHANGE => plan.update(hwnd),
        WM_COMMAND if (wp >> 16) as u32 == BN_CLICKED => {
            if let Err(e) = plan.command(hwnd, id) {
                notice(hwnd, &e);
            }
        }
        WM_DROPFILES => {
            let drop = wp as HDROP;
            let mut paths = Vec::new();
            for i in 0..DragQueryFileW(drop, u32::MAX, null_mut(), 0) {
                let n = DragQueryFileW(drop, i, null_mut(), 0);
                let mut file = vec![0; n as usize + 1];
                if DragQueryFileW(drop, i, file.as_mut_ptr(), n + 1) > 0 {
                    paths.push(PathBuf::from(OsString::from_wide(&file[..n as usize])));
                }
            }
            DragFinish(drop);
            if let Err(e) = plan.add(hwnd, paths) {
                notice(hwnd, &e);
            }
        }
        _ => return 0,
    }
    1
}

impl Window {
    pub fn batch(&self, initial: Vec<PathBuf>) -> Option<BatchPlan> {
        let mut inputs = sorted(initial);
        unique(&mut inputs);
        let state = RefCell::new(BatchPlan {
            inputs,
            mode: Mode::Separate,
            destination: PathBuf::new(),
        });
        let result = unsafe {
            DialogBoxParamW(
                GetModuleHandleW(null()),
                12 as _,
                self.0,
                Some(batch_proc),
                std::ptr::from_ref(&state) as isize,
            )
        };
        if result == IDOK as isize {
            return Some(state.into_inner());
        }
        if result != IDCANCEL as isize {
            self.inform(tr("Не удалось открыть окно пакетной обработки."));
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn explorer_selection_preserves_unicode_and_sorts_numbers() {
        let files = parse_files(&wide("C:\\Страницы\0page10.JPG\0page2.png\0"));
        assert_eq!(
            sorted(files),
            [
                PathBuf::from(r"C:\Страницы\page2.png"),
                PathBuf::from(r"C:\Страницы\page10.JPG")
            ]
        );
        assert_eq!(
            parse_files(&wide("C:\\Одна книга.pdf\0")),
            [PathBuf::from(r"C:\Одна книга.pdf")]
        );
    }

    #[test]
    fn image_folder_preserves_manual_position() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path().to_owned();
        for file in ["10.tiff", "3.JpG", "notes.txt"] {
            std::fs::write(dir.join(file), []).unwrap();
        }
        let manual = dir.join("first.webp");
        let inputs = [manual.clone(), dir.clone()];
        assert_eq!(
            expand_images(&inputs).unwrap(),
            [manual, dir.join("3.JpG"), dir.join("10.tiff")]
        );
    }
}
