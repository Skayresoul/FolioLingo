use std::{
    ffi::OsString,
    mem::size_of,
    os::windows::ffi::OsStringExt,
    path::PathBuf,
    ptr::{null, null_mut},
};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        System::LibraryLoader::{GetModuleHandleW, LoadLibraryExW, LOAD_LIBRARY_SEARCH_SYSTEM32},
        UI::{
            Controls::{Dialogs::*, *},
            HiDpi::GetDpiForWindow,
            Input::KeyboardAndMouse::*,
            Shell::{DefSubclassProc, DragFinish, DragQueryFileW, SetWindowSubclass, HDROP},
            WindowsAndMessaging::*,
        },
    },
};

use crate::i18n::{tr, wide_caption};
pub mod batch;
mod dialogs;
mod draw;
pub mod setup;
use draw::{Layout, Scale};

pub const SOURCE: i32 = 101;
pub const RESULT: i32 = 102;
pub const FROM: i32 = 103;
pub const TO: i32 = 104;
pub const SWAP: i32 = 105;
pub const PASTE: i32 = 106;
pub const CLEAR: i32 = 107;
pub const COPY: i32 = 108;
pub const SAVE: i32 = 109;
pub const OPEN: i32 = 110;
pub const TRANSLATE: i32 = 111;
pub const PREV: i32 = 112;
pub const NEXT: i32 = 113;
pub const POLISH: i32 = 114;
pub const GLOSSARY: i32 = 115;
pub const STATUS: i32 = 116;
pub const COUNT: i32 = 117;
pub const PAGES: i32 = 118;
pub const CANCEL: i32 = 119;
pub const BUBBLES: i32 = 120;
pub const BATCH: i32 = 121;
pub const MORE: i32 = 122;
pub const EDITOR: i32 = 123;
pub const HELP: i32 = 124;
pub const FOLDER: i32 = 125;
pub const NOTES: i32 = 126;
pub const CONTEXT_SAVE: i32 = 127;
pub const REEXPORT: i32 = 128;
pub const FONT_BASE: i32 = 130;
pub const SIZE_BASE: i32 = 140;
pub const LOCALE_BASE: i32 = 160;

const ACTION: u32 = WM_APP + 1;
const WAKE: u32 = WM_APP + 2;
const CLOSE: u32 = WM_APP + 3;
const DROP_FILE: u32 = WM_APP + 4;
const EDITED: u32 = WM_APP + 5;
const EM_SETTEXTMODE: u32 = WM_USER + 89;
const EM_SETEVENTMASK: u32 = WM_USER + 69;
const EM_SETBKGNDCOLOR: u32 = WM_USER + 67;
const TM_PLAINTEXT: usize = 1;
const ENM_CHANGE: isize = 1;
const BUTTONS: &[(i32, &str)] = &[
    (FROM, "Определить язык"),
    (SWAP, "Поменять местами"),
    (TO, "Русский"),
    (PASTE, "Вставить"),
    (CLEAR, "Очистить"),
    (COPY, "Копировать"),
    (SAVE, "Сохранить"),
    (BUBBLES, "PDF как…"),
    (BATCH, "Несколько файлов"),
    (EDITOR, "Ввести текст"),
    (MORE, "Ещё"),
    (FOLDER, ""),
    (NOTES, ""),
    (OPEN, "Открыть файл"),
    (TRANSLATE, "Перевести"),
    (PREV, "Назад"),
    (NEXT, "Вперёд"),
    (STATUS, ""),
    (COUNT, ""),
    (PAGES, ""),
];
pub const LANGUAGES: &[(&str, &str)] = &[
    ("Определить язык", "auto"),
    ("Русский", "ru"),
    ("Английский", "en"),
    ("Японский", "ja"),
    ("Китайский · упрощённый", "zh-Hans"),
    ("Китайский · традиционный", "zh-Hant"),
    ("Корейский", "ko"),
    ("Арабский", "ar"),
    ("Вьетнамский", "vi"),
    ("Иврит", "he"),
    ("Индонезийский", "id"),
    ("Испанский", "es"),
    ("Итальянский", "it"),
    ("Немецкий", "de"),
    ("Польский", "pl"),
    ("Португальский", "pt"),
    ("Тайский", "th"),
    ("Турецкий", "tr"),
    ("Украинский", "uk"),
    ("Французский", "fr"),
    ("Хинди", "hi"),
];

fn detection_caption((code, confidence): (&str, f64)) -> Option<String> {
    if !(0.0..=1.0).contains(&confidence) {
        return None;
    }
    let name = match code {
        "mixed" => tr("Несколько языков"),
        "zh" | "zh-CN" => tr("Китайский · упрощённый"),
        "zh-TW" => tr("Китайский · традиционный"),
        "auto" => return None,
        _ => tr(LANGUAGES.iter().find(|(_, lang)| *lang == code)?.0),
    };
    let level = if confidence >= 0.85 {
        tr("Авто · Высокая уверенность")
    } else if confidence >= 0.60 {
        tr("Авто · Средняя уверенность")
    } else {
        tr("Авто · Низкая уверенность")
    };
    Some(format!("{}\n{level}\n{name}", tr("Определить язык")))
}

pub enum Event {
    Click(i32),
    Edited(i32),
    Dropped(Vec<PathBuf>),
    Wake,
    Close,
}

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain([0]).collect()
}

fn file_filter(template: &str) -> Vec<u16> {
    let mut result = Vec::new();
    for (i, part) in template.split('\0').enumerate() {
        let label = if i % 2 == 0 { tr(part) } else { part };
        result.extend(label.encode_utf16());
        result.push(0);
    }
    result
}

unsafe fn localize_dialog(hwnd: HWND) {
    let localize = |ctrl| {
        let key = title(ctrl);
        if !key.is_empty() && tr(&key) != key {
            SetWindowTextW(ctrl, wide(tr(&key)).as_ptr());
        }
    };
    localize(hwnd);
    let mut ctrl = GetWindow(hwnd, GW_CHILD);
    while !ctrl.is_null() {
        if !matches!(GetDlgCtrlID(ctrl), 100 | 206) {
            localize(ctrl);
        }
        ctrl = GetWindow(ctrl, GW_HWNDNEXT);
    }
}

unsafe fn visible(hwnd: HWND, id: i32) -> bool {
    GetWindowLongW(GetDlgItem(hwnd, id), GWL_STYLE) as u32 & WS_VISIBLE != 0
}

pub fn startup_error(error: &str) {
    unsafe {
        MessageBoxW(
            null_mut(),
            wide(error).as_ptr(),
            w!("FolioLingo"),
            MB_OK | MB_ICONERROR,
        );
    }
}

unsafe fn title(window: HWND) -> String {
    let mut buffer = vec![0; GetWindowTextLengthW(window) as usize + 1];
    let n = GetWindowTextW(window, buffer.as_mut_ptr(), buffer.len() as i32);
    String::from_utf16_lossy(&buffer[..n as usize])
}

unsafe extern "system" fn proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match msg {
        WM_GETMINMAXINFO => {
            let s = Scale::new(hwnd);
            (*(lp as *mut MINMAXINFO)).ptMinTrackSize = POINT {
                x: s.px(790),
                y: s.px(440),
            };
        }
        WM_DPICHANGED => {
            let r = &*(lp as *const RECT);
            SetWindowPos(
                hwnd,
                null_mut(),
                r.left,
                r.top,
                r.right - r.left,
                r.bottom - r.top,
                SWP_NOACTIVATE | SWP_NOZORDER,
            );
            draw::set_editor_font(hwnd);
            Layout::new(hwnd).arrange(hwnd);
        }
        WM_SIZE if wp != SIZE_MINIMIZED as usize => {
            Layout::new(hwnd).arrange(hwnd);
            InvalidateRect(hwnd, null(), 0);
        }
        WM_CTLCOLORSTATIC | WM_CTLCOLOREDIT => {
            SetTextColor(wp as HDC, draw::rgb(draw::INK));
            SetBkColor(wp as HDC, 0xffffff);
            return GetStockObject(WHITE_BRUSH) as isize;
        }
        WM_ERASEBKGND => return 1,
        WM_PAINT => {
            let mut ps = PAINTSTRUCT::default();
            let dc = BeginPaint(hwnd, &mut ps);
            draw::window(hwnd, dc);
            EndPaint(hwnd, &ps);
        }
        WM_PRINTCLIENT => draw::window(hwnd, wp as HDC),
        WM_DRAWITEM if wp != 0 => {
            draw::button(&*(lp as *const DRAWITEMSTRUCT));
            return 1;
        }
        WM_COMMAND => {
            let id = (wp & 0xffff) as i32;
            let notify = (wp >> 16) as u32;
            if notify == EN_CHANGE && matches!(id, SOURCE | RESULT) {
                InvalidateRect(lp as HWND, null(), 0);
                PostMessageW(hwnd, EDITED, id as usize, 0);
            } else if notify == BN_CLICKED && !matches!(id, SOURCE | RESULT) {
                PostMessageW(hwnd, ACTION, id as usize, 0);
            }
        }
        WM_DROPFILES => {
            PostMessageW(hwnd, DROP_FILE, wp, 0);
        }
        WM_CLOSE => {
            PostMessageW(hwnd, CLOSE, 0, 0);
        }
        WM_DESTROY => {
            let font = SendDlgItemMessageW(hwnd, SOURCE, WM_GETFONT, 0, 0);
            if font != 0 {
                DeleteObject(font as HGDIOBJ);
            }
            PostQuitMessage(0);
        }
        _ => return DefWindowProcW(hwnd, msg, wp, lp),
    }
    0
}

unsafe extern "system" fn subclass(
    hwnd: HWND,
    msg: u32,
    wp: WPARAM,
    lp: LPARAM,
    id: usize,
    _: usize,
) -> LRESULT {
    let id = id as i32;
    if matches!(id, SOURCE | RESULT) {
        let result = DefSubclassProc(hwnd, msg, wp, lp);
        if matches!(msg, WM_PAINT | WM_PRINTCLIENT) && GetWindowTextLengthW(hwnd) == 0 {
            let dc = if wp == 0 { GetDC(hwnd) } else { wp as HDC };
            draw::hint(hwnd, dc, id);
            if wp == 0 {
                ReleaseDC(hwnd, dc);
            }
        }
        return result;
    }
    if !matches!(id, COUNT | PAGES) {
        match msg {
            WM_SETCURSOR => {
                SetCursor(LoadCursorW(null_mut(), IDC_HAND));
                return 1;
            }
            WM_MOUSEMOVE if GetWindowLongPtrW(hwnd, GWLP_USERDATA) == 0 => {
                SetWindowLongPtrW(hwnd, GWLP_USERDATA, 1);
                let mut track = TRACKMOUSEEVENT {
                    cbSize: size_of::<TRACKMOUSEEVENT>() as u32,
                    dwFlags: TME_LEAVE,
                    hwndTrack: hwnd,
                    dwHoverTime: 0,
                };
                TrackMouseEvent(&mut track);
                InvalidateRect(hwnd, null(), 0);
            }
            WM_MOUSELEAVE => {
                SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
                InvalidateRect(hwnd, null(), 0);
            }
            _ => {}
        }
    }
    DefSubclassProc(hwnd, msg, wp, lp)
}

pub struct Window(HWND);

impl Window {
    pub fn new() -> Result<Self, String> {
        unsafe {
            let instance = GetModuleHandleW(null());
            if LoadLibraryExW(w!("Msftedit.dll"), null_mut(), LOAD_LIBRARY_SEARCH_SYSTEM32)
                .is_null()
            {
                return Err(tr("Не удалось загрузить системный редактор текста Windows.").into());
            }
            let class = WNDCLASSEXW {
                cbSize: size_of::<WNDCLASSEXW>() as u32,
                lpfnWndProc: Some(proc),
                hInstance: instance,
                lpszClassName: w!("MangaDeskWindow"),
                hCursor: LoadCursorW(null_mut(), IDC_ARROW),
                hIcon: LoadIconW(instance, 1 as _),
                hIconSm: LoadImageW(instance, 1 as _, IMAGE_ICON, 16, 16, LR_SHARED) as HICON,
                ..Default::default()
            };
            if RegisterClassExW(&class) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
                return Err(std::io::Error::last_os_error().to_string());
            }
            let hwnd = CreateWindowExW(
                WS_EX_ACCEPTFILES,
                class.lpszClassName,
                w!("FolioLingo"),
                WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN,
                CW_USEDEFAULT,
                CW_USEDEFAULT,
                1000,
                640,
                null_mut(),
                null_mut(),
                instance,
                null(),
            );
            if hwnd.is_null() {
                return Err(std::io::Error::last_os_error().to_string());
            }
            let window = Self(hwnd);
            for &(id, label) in BUTTONS.iter().chain(&[(SOURCE, ""), (RESULT, "")]) {
                let edit = matches!(id, SOURCE | RESULT);
                let style = if edit {
                    (ES_MULTILINE | ES_WANTRETURN | ES_AUTOVSCROLL) as u32 | WS_VSCROLL
                } else {
                    BS_OWNERDRAW as u32
                };
                let tab = if matches!(id, COUNT | PAGES) {
                    0
                } else {
                    WS_TABSTOP
                };
                let ctrl = CreateWindowExW(
                    0,
                    if edit {
                        w!("RICHEDIT50W")
                    } else {
                        w!("BUTTON")
                    },
                    wide(tr(label)).as_ptr(),
                    WS_CHILD | WS_VISIBLE | tab | style,
                    0,
                    0,
                    1,
                    1,
                    hwnd,
                    id as HMENU,
                    instance,
                    null(),
                );
                if ctrl.is_null() {
                    return Err(std::io::Error::last_os_error().to_string());
                }
                SetWindowSubclass(ctrl, Some(subclass), id as usize, 0);
                if edit {
                    SendMessageW(ctrl, EM_SETTEXTMODE, TM_PLAINTEXT, 0);
                    SendMessageW(ctrl, EM_SETEVENTMASK, 0, ENM_CHANGE);
                    SendMessageW(ctrl, EM_SETBKGNDCOLOR, 0, 0xffffff);
                    SendMessageW(ctrl, EM_SETLIMITTEXT, 100_000_000, 0);
                    SendMessageW(ctrl, EM_SETMARGINS, 3, 0);
                }
            }
            window.view(false, false, None, 1, "");
            window.notes(0);
            window.pager(0, 1);
            let s = Scale::new(hwnd);
            let mut work = RECT::default();
            SystemParametersInfoW(SPI_GETWORKAREA, 0, (&mut work as *mut RECT).cast(), 0);
            let (w, h) = (
                s.px(880).min(work.right - work.left),
                s.px(510).min(work.bottom - work.top),
            );
            SetWindowPos(
                hwnd,
                null_mut(),
                (work.left + work.right - w) / 2,
                (work.top + work.bottom - h) / 2,
                w,
                h,
                SWP_NOZORDER,
            );
            draw::set_editor_font(hwnd);
            Layout::new(hwnd).arrange(hwnd);
            Ok(window)
        }
    }
    pub fn show(&self) {
        unsafe {
            ShowWindow(self.0, SW_SHOWDEFAULT);
            UpdateWindow(self.0);
            SetFocus(self.child(OPEN));
        }
    }
    fn child(&self, id: i32) -> HWND {
        unsafe { GetDlgItem(self.0, id) }
    }
    pub fn focus(&self, id: i32) {
        unsafe {
            SetFocus(self.child(id));
        }
    }
    pub fn text(&self, id: i32) -> String {
        let mut text = unsafe { title(self.child(id)) };
        // The first line is the selection. Page-specific labels never enter OCR or translation.
        if id == FROM {
            if let Some(end) = text.find('\n') {
                text.truncate(end);
            }
        }
        text
    }
    pub fn show_detection(&self, detected: Option<(&str, f64)>) {
        let caption = unsafe { title(self.child(FROM)) };
        let auto = tr("Определить язык");
        if caption.lines().next() != Some(auto) {
            return;
        }
        let hint = detected.and_then(detection_caption);
        let next = hint.as_deref().unwrap_or(auto);
        if caption != next {
            self.set(FROM, next);
        }
    }
    pub fn set(&self, id: i32, text: &str) {
        unsafe {
            let child = self.child(id);
            SetWindowTextW(child, wide(text).as_ptr());
            InvalidateRect(child, null(), 0);
        }
    }
    pub fn locale(&self, index: usize) -> bool {
        let choices = [FROM, TO].map(|id| {
            let name = self.text(id);
            (id, LANGUAGES.iter().find(|(key, _)| tr(key) == name))
        });
        let saved = crate::i18n::set(index);
        for (id, choice) in choices {
            if let Some((key, _)) = choice {
                self.set(id, tr(key));
            }
        }
        for &(id, label) in BUTTONS {
            if !label.is_empty() && !matches!(id, FROM | TO) {
                self.set(id, tr(label));
            }
        }
        unsafe {
            InvalidateRect(self.0, null(), 1);
            for id in [SOURCE, RESULT] {
                InvalidateRect(self.child(id), null(), 1);
            }
        }
        saved
    }

    pub fn caption(&self, filename: &str) {
        let s = if filename.is_empty() {
            crate::i18n::BRAND.into()
        } else {
            format!("{filename} — {}", crate::i18n::BRAND)
        };
        unsafe {
            SetWindowTextW(self.0, wide(&s).as_ptr());
        }
    }
    pub fn enabled(&self, id: i32, value: bool) {
        unsafe {
            let ctrl = self.child(id);
            if (IsWindowEnabled(ctrl) != 0) != value {
                EnableWindow(ctrl, value.into());
                InvalidateRect(ctrl, null(), 0);
            }
        }
    }
    pub fn busy(&self, busy: bool) {
        unsafe {
            if busy {
                SetTimer(self.0, 1, 400, None);
            } else {
                KillTimer(self.0, 1);
            }
        }
        for id in [
            FROM, TO, SWAP, OPEN, PASTE, CLEAR, SAVE, COPY, BUBBLES, STATUS, PREV, NEXT, MORE,
            EDITOR, BATCH, FOLDER, NOTES,
        ] {
            self.enabled(id, !busy);
        }
        for id in [SOURCE, RESULT] {
            unsafe {
                SendDlgItemMessageW(self.0, id, EM_SETREADONLY, busy as usize, 0);
            }
        }
        self.set(
            TRANSLATE,
            if busy {
                tr("Отменить")
            } else {
                tr("Перевести")
            },
        );
        self.enabled(TRANSLATE, true);
    }
    fn display(&self, id: i32, show: bool) {
        unsafe {
            if visible(self.0, id) != show {
                ShowWindow(self.child(id), if show { SW_SHOWNA } else { SW_HIDE });
            }
        }
    }
    fn arrange(&self) {
        unsafe {
            Layout::new(self.0).arrange(self.0);
            InvalidateRect(self.0, null(), 0);
        }
    }
    pub fn view(
        &self,
        editor: bool,
        illustrated: bool,
        path: Option<&std::path::Path>,
        total: usize,
        destination: &str,
    ) {
        for id in [SOURCE, RESULT, PASTE, CLEAR, COPY, COUNT, SAVE] {
            self.display(id, editor);
        }
        self.display(BUBBLES, editor && illustrated);
        self.display(FOLDER, !editor && !destination.is_empty());
        self.display(TRANSLATE, editor || !destination.is_empty());
        self.set(FOLDER, destination);
        self.set(
            SAVE,
            if illustrated {
                tr("Текст")
            } else {
                tr("Сохранить")
            },
        );
        self.set(
            EDITOR,
            if editor {
                tr("К файлам")
            } else if path.is_some() || !self.text(SOURCE).is_empty() {
                tr("Править текст")
            } else {
                tr("Ввести текст")
            },
        );
        if let Some(path) = path.filter(|_| !editor) {
            let name = path.file_name().unwrap_or_default().to_string_lossy();
            let pages = crate::i18n::count(total, "страница", "страницы", "страниц");
            self.set(OPEN, &format!("{name}\n{pages}"));
        } else {
            self.set(OPEN, tr("Открыть файл"));
        }
        self.arrange();
        unsafe {
            if GetFocus() == self.child(SOURCE) && !editor {
                self.focus(OPEN);
            }
        }
    }
    pub fn notes(&self, count: usize) {
        self.display(NOTES, count > 0);
        self.set(NOTES, &format!("{} · {count}", tr("Замечания")));
        self.arrange();
    }
    pub fn progress(&self, active: bool) {
        let show = unsafe { visible(self.0, SOURCE) || visible(self.0, FOLDER) };
        self.display(TRANSLATE, show || active);
        self.arrange();
    }
    pub fn pager(&self, index: usize, total: usize) {
        unsafe {
            for id in [PREV, NEXT, PAGES] {
                self.display(id, total > 1 && visible(self.0, SOURCE));
            }
            self.enabled(PREV, index > 0);
            self.enabled(NEXT, index + 1 < total);
            self.set(PAGES, &format!("{} / {total}", index + 1));
            Layout::new(self.0).arrange(self.0);
        }
    }
    pub fn paste(&self) {
        unsafe {
            SetFocus(self.child(SOURCE));
            SendDlgItemMessageW(self.0, SOURCE, WM_PASTE, 0, 0);
        }
    }
    pub fn copy(&self) -> bool {
        unsafe {
            let ctrl = self.child(RESULT);
            let (mut start, mut end) = (0u32, 0u32);
            SendMessageW(
                ctrl,
                EM_GETSEL,
                &mut start as *mut u32 as usize,
                &mut end as *mut u32 as isize,
            );
            SendMessageW(ctrl, EM_SETSEL, 0, -1);
            let seq = windows_sys::Win32::System::DataExchange::GetClipboardSequenceNumber();
            SendMessageW(ctrl, WM_COPY, 0, 0);
            SendMessageW(ctrl, EM_SETSEL, start as usize, end as isize);
            seq != windows_sys::Win32::System::DataExchange::GetClipboardSequenceNumber()
        }
    }
    pub fn inform(&self, text: &str) {
        unsafe {
            MessageBoxW(
                self.0,
                wide(text).as_ptr(),
                w!("FolioLingo"),
                MB_OK | MB_ICONINFORMATION,
            );
        }
    }
    pub fn confirm(&self, text: &str) -> bool {
        unsafe {
            MessageBoxW(
                self.0,
                wide(text).as_ptr(),
                w!("FolioLingo"),
                MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2,
            ) == IDYES
        }
    }
    pub fn notifier(&self) -> impl Fn() + Send + 'static {
        let hwnd = self.0 as usize;
        move || unsafe {
            PostMessageW(hwnd as HWND, WAKE, 0, 0);
        }
    }
    pub fn event(&self) -> Event {
        unsafe {
            let mut m = MSG::default();
            while GetMessageW(&mut m, null_mut(), 0, 0) > 0 {
                if m.hwnd == self.0 {
                    match m.message {
                        ACTION => return Event::Click(m.wParam as i32),
                        EDITED => return Event::Edited(m.wParam as i32),
                        WAKE => return Event::Wake,
                        WM_TIMER if m.wParam == 1 => return Event::Wake,
                        CLOSE => return Event::Close,
                        DROP_FILE => {
                            let drop = m.wParam as HDROP;
                            let count = DragQueryFileW(drop, u32::MAX, null_mut(), 0);
                            let mut paths = Vec::new();
                            for i in 0..count {
                                let n = DragQueryFileW(drop, i, null_mut(), 0);
                                let mut file = vec![0; n as usize + 1];
                                if n > 0 && DragQueryFileW(drop, i, file.as_mut_ptr(), n + 1) == n {
                                    paths.push(PathBuf::from(OsString::from_wide(
                                        &file[..n as usize],
                                    )));
                                }
                            }
                            DragFinish(drop);
                            if !paths.is_empty() {
                                return Event::Dropped(paths);
                            }
                            continue;
                        }
                        _ => {}
                    }
                }
                if m.message == WM_KEYDOWN {
                    let key = m.wParam as u16;
                    if key == VK_TAB {
                        let dest = GetNextDlgTabItem(
                            self.0,
                            GetFocus(),
                            (GetKeyState(VK_SHIFT as i32) < 0).into(),
                        );
                        SetFocus(dest);
                        continue;
                    }
                    if key == VK_ESCAPE {
                        return Event::Click(CANCEL);
                    }
                    if GetKeyState(VK_CONTROL as i32) < 0 {
                        match key {
                            VK_RETURN => return Event::Click(TRANSLATE),
                            VK_O => return Event::Click(OPEN),
                            VK_B => return Event::Click(BATCH),
                            VK_S if GetKeyState(VK_SHIFT as i32) < 0 => {
                                return Event::Click(BUBBLES)
                            }
                            VK_S => return Event::Click(CONTEXT_SAVE),
                            VK_A if matches!(GetDlgCtrlID(m.hwnd), SOURCE | RESULT) => {
                                SendMessageW(m.hwnd, EM_SETSEL, 0, -1);
                                continue;
                            }
                            _ => {}
                        }
                    }
                    if key == VK_RETURN && !matches!(GetDlgCtrlID(m.hwnd), SOURCE | RESULT) {
                        SendMessageW(m.hwnd, BM_CLICK, 0, 0);
                        continue;
                    }
                }
                TranslateMessage(&m);
                DispatchMessageW(&m);
            }
            Event::Close
        }
    }
}

impl Drop for Window {
    fn drop(&mut self) {
        unsafe {
            DestroyWindow(self.0);
        }
    }
}

#[test]
fn language_hint_tracks_pages_without_changing_auto_selection() {
    use crate::{App, Document, Page};
    let mut app = App::new(Window::new().unwrap());
    let pages = ["駅まで", "你好", "Hi!"]
        .into_iter()
        .enumerate()
        .map(|(i, text)| Page {
            number: i + 1,
            text: text.into(),
        })
        .collect();
    app.doc = Document::new(pages, None);
    app.doc.layout = Some(std::sync::Arc::new(serde_json::json!({
        "pages": [
            {"language":{"code":"ja","confidence":0.91},"groups":[{"source":"駅まで"}]},
            {"language":{"code":"zh-Hant","confidence":0.42},"groups":[{"source":"你好"}]},
            {"groups":[{"source":"Hi!"}]}
        ]
    })));
    let caption = |app: &App| unsafe { title(app.ui.child(FROM)) };
    app.render();
    assert!(caption(&app).ends_with("Авто · Высокая уверенность\nЯпонский"));
    assert_eq!(app.settings().from, "auto");
    app.editor = true;
    app.click(NEXT);
    assert!(caption(&app).ends_with("Авто · Низкая уверенность\nКитайский · традиционный"));
    app.click(LOCALE_BASE + 2);
    assert!(caption(&app).ends_with("Auto · Low confidence\nChinese · Traditional"));
    assert_eq!(app.settings().from, "auto");
    app.click(NEXT);
    assert_eq!(caption(&app), "Detect language");
    app.click(PREV);
    app.ui.set(SOURCE, "Hello");
    assert!(app.doc.edits(&app.ui, SOURCE));
    app.update();
    assert_eq!(caption(&app), "Detect language");
    app.click(PREV);
    assert!(caption(&app).ends_with("Japanese"));
    app.ui.set(FROM, "English");
    app.render();
    assert_eq!(caption(&app), "English");
    assert_eq!(app.settings().from, "en");
}

#[test]
fn detection_labels_are_localized_and_ignore_unusable_metadata() {
    for i in 1..crate::i18n::COUNT {
        assert!(crate::i18n::set(i));
        let caption = detection_caption(("mixed", 0.7)).unwrap();
        assert!(caption.ends_with(tr("Несколько языков")));
        assert!(caption.contains(tr("Авто · Средняя уверенность")));
        assert_eq!(
            detection_caption(("zh", 0.9)),
            detection_caption(("zh-Hans", 0.9))
        );
        for invalid in [("und", 0.9), ("auto", 0.9), ("ru", -0.1), ("ja", 1.1)] {
            assert!(detection_caption(invalid).is_none());
        }
    }
}

#[test]
fn localized_native_dialogs_and_filters() {
    for index in 1..crate::i18n::COUNT {
        assert!(crate::i18n::set(index));
        let filter = file_filter("Изображения\0*.png;*.jpg\0Все файлы\0*.*\0");
        assert_eq!(
            String::from_utf16(&filter).unwrap(),
            format!(
                "{}\0*.png;*.jpg\0{}\0*.*\0\0",
                tr("Изображения"),
                tr("Все файлы")
            )
        );
        for (resource, heading, action) in [
            (10, "Другой язык", "Выбрать"),
            (11, "Словарь", "Применить"),
            (12, "Пакетная обработка", "Начать…"),
        ] {
            unsafe {
                let hwnd = CreateDialogParamW(
                    GetModuleHandleW(null()),
                    resource as _,
                    null_mut(),
                    None,
                    0,
                );
                assert!(!hwnd.is_null(), "dialog {resource}");
                localize_dialog(hwnd);
                assert_eq!(title(hwnd), tr(heading));
                assert_eq!(title(GetDlgItem(hwnd, IDOK)), tr(action));
                assert_eq!(title(GetDlgItem(hwnd, IDCANCEL)), tr("Отмена"));
                if resource == 12 {
                    assert_eq!(title(GetDlgItem(hwnd, 205)), tr("Добавить папку…"));
                }
                DestroyWindow(hwnd);
            }
        }
    }
    assert!(crate::i18n::set(1));
}
