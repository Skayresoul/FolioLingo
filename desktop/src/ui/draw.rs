use super::*;

pub const INK: u32 = 0x20243d;
const MUTED: u32 = 0x626b84;
const DIM: u32 = 0x8991a6;
const LINE: u32 = 0xdde1ee;
const BACK: u32 = 0xf4f6fa;
const WHITE: u32 = 0xffffff;
const ACCENT: u32 = 0x5143ce;
const HOVER: u32 = 0xeceafe;

pub fn rgb(c: u32) -> u32 {
    c.swap_bytes() >> 8
}

#[derive(Clone, Copy)]
pub struct Scale(i32);
impl Scale {
    pub unsafe fn new(hwnd: HWND) -> Self {
        Self((GetDpiForWindow(hwnd) as i32).max(96))
    }
    pub fn px(self, d: i32) -> i32 {
        (d * self.0 + 48) / 96
    }
    fn dip(self, px: i32) -> i32 {
        (px * 96 + self.0 / 2) / self.0
    }
    fn rect(self, x: i32, y: i32, w: i32, h: i32) -> RECT {
        RECT {
            left: self.px(x),
            top: self.px(y),
            right: self.px(x + w),
            bottom: self.px(y + h),
        }
    }
    unsafe fn font(self, size: i32, weight: i32, icon: bool) -> HFONT {
        let face = if icon {
            w!("Segoe MDL2 Assets")
        } else {
            w!("Segoe UI")
        };
        CreateFontW(
            -self.px(size),
            0,
            0,
            0,
            weight,
            0,
            0,
            0,
            DEFAULT_CHARSET as u32,
            0,
            0,
            CLEARTYPE_QUALITY as u32,
            0,
            face,
        )
    }
}

pub unsafe fn set_editor_font(hwnd: HWND) {
    let prev = SendDlgItemMessageW(hwnd, SOURCE, WM_GETFONT, 0, 0);
    let font = Scale::new(hwnd).font(19, 400, false);
    for id in [SOURCE, RESULT] {
        SendDlgItemMessageW(hwnd, id, WM_SETFONT, font as usize, 1);
    }
    if prev != 0 {
        DeleteObject(prev as _);
    }
}

const PAD: i32 = 24;
const TOP: i32 = 74;
const GAP: i32 = 18;
const BAR: i32 = 58;

pub struct Layout {
    s: Scale,
    w: i32,
    h: i32,
    card: i32,
    bottom: i32,
}

impl Layout {
    pub unsafe fn new(hwnd: HWND) -> Self {
        let mut r = RECT::default();
        GetClientRect(hwnd, &mut r);
        let s = Scale::new(hwnd);
        let (w, h) = (s.dip(r.right), s.dip(r.bottom));
        Self {
            s,
            w,
            h,
            card: (w - PAD * 2 - GAP) / 2,
            bottom: h - 84,
        }
    }
    pub unsafe fn arrange(&self, hwnd: HWND) {
        let Self {
            s,
            w,
            h,
            card: c,
            bottom: b,
        } = *self;
        let place = |id, x, y, width: i32, height: i32| {
            let rect = s.rect(x, y, width.max(1), height.max(1));
            SetWindowPos(
                GetDlgItem(hwnd, id),
                null_mut(),
                rect.left,
                rect.top,
                rect.right - rect.left,
                rect.bottom - rect.top,
                SWP_NOZORDER | SWP_NOACTIVATE,
            );
        };
        let right = PAD + c + GAP;
        place(EDITOR, w - PAD - 425, 18, 152, 38);
        place(BATCH, w - PAD - 268, 18, 185, 38);
        place(MORE, w - PAD - 76, 18, 76, 38);
        place(FROM, PAD + 10, TOP + 8, c - 28, 50);
        place(TO, right + 18, TOP + 8, c - 28, 50);
        place(SWAP, w / 2 - 20, TOP + 13, 40, 40);
        let file_mode = !visible(hwnd, SOURCE);
        let primary = if visible(hwnd, TRANSLATE) { 255 } else { 0 };
        let notes = if visible(hwnd, NOTES) { 143 } else { 0 };
        place(TRANSLATE, w - PAD - primary, h - 65, primary, 47);
        if file_mode {
            let output = if visible(hwnd, FOLDER) { 90 } else { 0 };
            let file_y = TOP + 80;
            place(OPEN, PAD, file_y, w - 2 * PAD, b - file_y - output);
            place(FOLDER, PAD, b - 76, w - 2 * PAD, 76);
            let end = w - PAD - primary - 12;
            place(NOTES, end - notes, h - 60, notes - 8, 38);
            place(STATUS, PAD, h - 60, end - notes - PAD, 38);
            return;
        }
        for (x, id) in [(PAD, SOURCE), (right, RESULT)] {
            place(id, x + 20, TOP + 84, c - 40, b - TOP - 84 - BAR - 14);
        }
        let row = b - BAR + 10;
        place(PASTE, PAD + 10, row, 108, 38);
        place(CLEAR, PAD + c - 50, row, 38, 38);
        place(COUNT, PAD + 122, row, c - 175, 38);
        if visible(hwnd, BUBBLES) {
            place(COPY, right + 10, row, 128, 38);
            place(SAVE, right + c - 208, row, 79, 38);
            place(BUBBLES, right + c - 123, row, 112, 38);
        } else {
            place(COPY, right + 10, row, 128, 38);
            place(SAVE, right + c - 135, row, 124, 38);
        }
        place(OPEN, PAD, h - 65, 157, 47);
        let pages = visible(hwnd, PAGES);
        let x = PAD + 161;
        place(PREV, x, h - 60, 32, 36);
        place(PAGES, x + 32, h - 60, 80, 36);
        place(NEXT, x + 112, h - 60, 32, 36);
        let start = if pages { x + 148 } else { x };
        let space = w - PAD - primary - start - 8;
        let label = if notes > 0 && space < 300 {
            0
        } else {
            space - notes
        };
        place(STATUS, start, h - 60, label, 38);
        place(NOTES, start + label, h - 60, notes - 8, 38);
    }
}

struct Canvas {
    dc: HDC,
    s: Scale,
}

impl Canvas {
    unsafe fn shape(&self, r: RECT, radius: i32, fill: u32, edge: u32) {
        let brush = CreateSolidBrush(rgb(fill));
        let pen = CreatePen(PS_SOLID, self.s.px(1), rgb(edge));
        let oldbrush = SelectObject(self.dc, brush);
        let oldpen = SelectObject(self.dc, pen);
        let d = self.s.px(2 * radius);
        RoundRect(self.dc, r.left, r.top, r.right, r.bottom, d, d);
        SelectObject(self.dc, oldpen);
        SelectObject(self.dc, oldbrush);
        DeleteObject(pen);
        DeleteObject(brush);
    }
    unsafe fn fill(&self, r: RECT, color: u32) {
        let brush = CreateSolidBrush(rgb(color));
        FillRect(self.dc, &r, brush);
        DeleteObject(brush);
    }
    unsafe fn label(
        &self,
        mut r: RECT,
        text: &str,
        size: i32,
        weight: i32,
        color: u32,
        align: u32,
    ) {
        let text = wide(text);
        let mut font = self.s.font(size, weight.abs(), weight < 0);
        let old = SelectObject(self.dc, font);
        if weight > 0 && (13..=18).contains(&size) && r.right > r.left {
            let mut extent = SIZE::default();
            let width = r.right - r.left - self.s.px(3);
            if GetTextExtentPoint32W(self.dc, text.as_ptr(), text.len() as i32 - 1, &mut extent)
                != 0
                && extent.cx > width.max(0)
            {
                let fit = (size * width / extent.cx).clamp(12, size - 1);
                let smaller = self.s.font(fit, weight, false);
                if !smaller.is_null() {
                    SelectObject(self.dc, smaller);
                    DeleteObject(font);
                    font = smaller;
                }
            }
        }
        SetTextColor(self.dc, rgb(color));
        SetBkMode(self.dc, TRANSPARENT as i32);
        DrawTextW(
            self.dc,
            text.as_ptr(),
            -1,
            &mut r,
            DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX | DT_END_ELLIPSIS | align,
        );
        SelectObject(self.dc, old);
        DeleteObject(font);
    }
}

pub unsafe fn window(hwnd: HWND, dc: HDC) {
    let Layout {
        s,
        w,
        h,
        card: c,
        bottom: b,
    } = Layout::new(hwnd);
    if w <= 0 || h <= 0 {
        return;
    }
    let mem = CreateCompatibleDC(dc);
    let bmp = CreateCompatibleBitmap(dc, s.px(w + 1), s.px(h + 1));
    let old = SelectObject(mem, bmp);
    let p = Canvas { dc: mem, s };
    p.fill(s.rect(0, 0, w + 1, h + 1), BACK);
    let ico = LoadImageW(
        GetModuleHandleW(null()),
        1 as _,
        IMAGE_ICON,
        s.px(48),
        s.px(48),
        LR_SHARED,
    );
    DrawIconEx(
        mem,
        s.px(PAD),
        s.px(19),
        ico,
        s.px(42),
        s.px(42),
        0,
        null_mut(),
        DI_NORMAL,
    );
    p.label(
        s.rect(PAD + 52, 16, 180, 46),
        crate::i18n::BRAND,
        25,
        600,
        INK,
        DT_LEFT,
    );
    if visible(hwnd, SOURCE) {
        for x in [PAD, PAD + c + GAP] {
            p.shape(s.rect(x, TOP, c, b - TOP), 14, WHITE, LINE);
            for y in [TOP + 65, b - BAR] {
                p.fill(s.rect(x + 16, y, c - 32, 1), 0xe8eaf2);
            }
        }
    } else {
        p.shape(s.rect(PAD, TOP, w - 2 * PAD, 66), 12, WHITE, LINE);
    }
    BitBlt(dc, 0, 0, s.px(w + 1), s.px(h + 1), mem, 0, 0, SRCCOPY);
    SelectObject(mem, old);
    DeleteObject(bmp);
    DeleteDC(mem);
}

pub unsafe fn hint(hwnd: HWND, dc: HDC, id: i32) {
    let s = Scale::new(hwnd);
    let text = if id == SOURCE {
        tr("Введите текст или откройте файл")
    } else {
        tr("Здесь появится перевод")
    };
    let mut r = RECT::default();
    GetClientRect(hwnd, &mut r);
    r.left = s.px(4);
    let font = s.font(if r.right < s.px(340) { 16 } else { 18 }, 400, false);
    let old = SelectObject(dc, font);
    SetTextColor(dc, rgb(DIM));
    SetBkMode(dc, TRANSPARENT as i32);
    DrawTextW(
        dc,
        wide(text).as_ptr(),
        -1,
        &mut r,
        DT_WORDBREAK | DT_NOPREFIX,
    );
    SelectObject(dc, old);
    DeleteObject(font);
}

pub unsafe fn button(d: &DRAWITEMSTRUCT) {
    let id = d.CtlID as i32;
    let hwnd = d.hwndItem;
    let s = Scale::new(hwnd);
    let p = Canvas { dc: d.hDC, s };
    let r = d.rcItem;
    let (w, h) = (s.dip(r.right), s.dip(r.bottom));
    let label = title(hwnd);
    let file_mode = !visible(GetParent(hwnd), SOURCE);
    let disabled = d.itemState & ODS_DISABLED != 0;
    let pressed = d.itemState & ODS_SELECTED != 0;
    let hot = !disabled && (GetWindowLongPtrW(hwnd, GWLP_USERDATA) != 0 || pressed);
    let focused = d.itemState & (ODS_FOCUS | ODS_NOFOCUSRECT) == ODS_FOCUS;
    let bg = if matches!(
        id,
        FROM | TO | PASTE | COPY | CLEAR | COUNT | SAVE | BUBBLES
    ) {
        WHITE
    } else {
        BACK
    };
    if id == SWAP && !file_mode {
        p.fill(r, WHITE);
        p.fill(s.rect((w - GAP) / 2, 0, GAP, h), BACK);
    } else {
        p.fill(r, if id == SWAP { WHITE } else { bg });
    }
    let color = if disabled {
        0xa2a8bb
    } else if hot {
        ACCENT
    } else {
        INK
    };
    let feel = if pressed {
        0xded9ff
    } else if hot {
        HOVER
    } else {
        bg
    };
    let edge = if focused { ACCENT } else { feel };
    let rect = |x, width| s.rect(x, 0, width, h);
    match id {
        OPEN if file_mode => {
            let border = if hot || focused { ACCENT } else { LINE };
            p.shape(r, 13, if hot { 0xfafaff } else { WHITE }, border);
            let mid = h / 2;
            if let Some((name, pages)) = label.split_once('\n') {
                p.shape(s.rect(22, mid - 29, 54, 58), 10, HOVER, HOVER);
                p.label(
                    s.rect(22, mid - 29, 54, 58),
                    "\u{e8a5}",
                    27,
                    -400,
                    ACCENT,
                    DT_CENTER,
                );
                p.label(
                    s.rect(94, mid - 32, w - 278, 36),
                    name,
                    22,
                    600,
                    INK,
                    DT_LEFT,
                );
                p.label(
                    s.rect(94, mid + 4, w - 278, 26),
                    pages,
                    15,
                    400,
                    MUTED,
                    DT_LEFT,
                );
                p.shape(
                    s.rect(w - 167, mid - 20, 144, 40),
                    8,
                    if hot { HOVER } else { WHITE },
                    border,
                );
                p.label(
                    s.rect(w - 167, mid - 20, 144, 40),
                    tr("Другой файл"),
                    15,
                    600,
                    color,
                    DT_CENTER,
                );
            } else if visible(GetParent(hwnd), FOLDER) {
                p.label(r, tr("Открыть другой файл"), 18, 600, color, DT_CENTER);
            } else {
                p.shape(s.rect(w / 2 - 29, mid - 65, 58, 55), 13, HOVER, HOVER);
                p.label(
                    s.rect(w / 2 - 29, mid - 65, 58, 55),
                    "\u{e8e5}",
                    27,
                    -400,
                    ACCENT,
                    DT_CENTER,
                );
                p.label(
                    s.rect(12, mid, w - 24, 34),
                    tr("Открыть файл"),
                    22,
                    600,
                    if hot { ACCENT } else { INK },
                    DT_CENTER,
                );
                p.label(
                    s.rect(12, mid + 37, w - 24, 27),
                    tr("Или перетащите сюда PDF, CBZ, ZIP или изображение"),
                    15,
                    400,
                    MUTED,
                    DT_CENTER,
                );
            }
        }
        FOLDER => {
            let (heading, path) = label.split_once('\n').unwrap_or((&label, ""));
            let done = heading != tr("Новый PDF будет сохранён рядом с оригиналом");
            let accent = if done { 0x087356 } else { ACCENT };
            p.shape(
                r,
                11,
                if done { 0xecf8f3 } else { WHITE },
                if hot || focused {
                    accent
                } else if done {
                    0xcce8dc
                } else {
                    LINE
                },
            );
            let mark = if done { "\u{e73e}" } else { "\u{e74e}" };
            p.label(rect(20, 32), mark, 21, -400, accent, DT_CENTER);
            p.label(
                s.rect(66, 12, w - 238, 24),
                heading,
                15,
                600,
                if done { accent } else { INK },
                DT_LEFT,
            );
            p.label(
                s.rect(66, 36, w - 238, 26),
                path,
                14,
                400,
                MUTED,
                DT_LEFT | DT_PATH_ELLIPSIS,
            );
            p.label(rect(w - 164, 22), "\u{e8da}", 15, -400, accent, DT_CENTER);
            p.label(
                rect(w - 136, 131),
                tr("Открыть папку"),
                15,
                600,
                accent,
                DT_LEFT,
            );
        }
        EDITOR | BATCH | MORE => {
            p.shape(r, 8, feel, edge);
            let icon = match id {
                EDITOR if file_mode => "\u{e70f}",
                EDITOR => "\u{e8a5}",
                BATCH => "\u{e8fd}",
                _ => "\u{e70d}",
            };
            if id == MORE {
                p.label(rect(6, w - 28), &label, 15, 500, color, DT_CENTER);
                p.label(rect(w - 26, 19), icon, 12, -400, MUTED, DT_CENTER);
            } else {
                p.label(rect(6, 24), icon, 16, -400, color, DT_CENTER);
                p.label(rect(35, w - 37), &label, 15, 500, color, DT_LEFT);
            }
        }
        NOTES => {
            p.shape(r, 8, feel, edge);
            p.label(
                r,
                &label,
                14,
                500,
                if hot { ACCENT } else { MUTED },
                DT_CENTER,
            );
        }
        BUBBLES => {
            let (fill, ink) = if disabled {
                (BACK, DIM)
            } else if hot {
                (ACCENT, WHITE)
            } else {
                (HOVER, ACCENT)
            };
            p.shape(r, 9, fill, if focused { ACCENT } else { fill });
            p.label(rect(9, 23), "\u{e8f2}", 16, -400, ink, DT_CENTER);
            p.label(rect(37, w - 39), &label, 15, 600, ink, DT_LEFT);
        }
        COPY if w < 60 => {
            p.shape(r, 8, feel, edge);
            p.label(r, "\u{e8c8}", 16, -400, color, DT_CENTER);
        }
        FROM | TO => {
            p.shape(r, 9, feel, edge);
            let (sub, language) = if id == FROM {
                label
                    .split_once('\n')
                    .and_then(|(_, hint)| hint.split_once('\n'))
                    .unwrap_or((tr("Оригинал"), label.as_str()))
            } else {
                (tr("Перевод"), label.as_str())
            };
            p.label(s.rect(10, 2, w - 38, 17), sub, 13, 400, MUTED, DT_LEFT);
            p.label(
                s.rect(10, 19, w - 44, 29),
                language,
                18,
                600,
                color,
                DT_LEFT,
            );
            p.label(rect(w - 33, 24), "\u{e70d}", 13, -400, MUTED, DT_CENTER);
        }
        SWAP => {
            p.shape(
                r,
                20,
                if hot { HOVER } else { WHITE },
                if focused || hot { ACCENT } else { LINE },
            );
            p.label(
                r,
                "\u{e8ab}",
                18,
                -400,
                if disabled { DIM } else { ACCENT },
                DT_CENTER,
            );
        }
        TRANSLATE => {
            let fill = if disabled {
                0xa8a2df
            } else if pressed {
                0x392e9e
            } else if hot {
                0x4436b5
            } else {
                ACCENT
            };
            p.shape(r, 10, fill, if focused { INK } else { fill });
            p.label(rect(8, w - 16), &label, 16, 600, WHITE, DT_CENTER);
        }
        COUNT => p.label(s.rect(0, 0, w - 5, h), &label, 13, 400, MUTED, DT_RIGHT),
        PAGES => p.label(r, &label, 14, 600, INK, DT_CENTER),
        STATUS => {
            p.shape(r, 6, feel, edge);
            p.label(
                rect(7, w - 14),
                &label,
                14,
                400,
                if hot { ACCENT } else { MUTED },
                DT_LEFT,
            );
        }
        NEXT | PREV | CLEAR => {
            p.shape(r, 8, feel, edge);
            let glyph = match id {
                NEXT => "\u{e76c}",
                PREV => "\u{e76b}",
                _ => "\u{e74d}",
            };
            p.label(
                r,
                glyph,
                if id == CLEAR { 16 } else { 13 },
                -400,
                color,
                DT_CENTER,
            );
        }
        _ => {
            let (glyph, size) = match id {
                GLOSSARY => ("\u{e82d}", 15),
                OPEN => ("\u{e8b7}", 16),
                PASTE => ("\u{e77f}", 15),
                COPY => ("\u{e8c8}", 15),
                SAVE => ("\u{e74e}", 15),
                _ => ("", 15),
            };
            let x = if id == OPEN { 13 } else { 6 };
            if id == OPEN {
                p.shape(
                    r,
                    10,
                    if hot { feel } else { WHITE },
                    if focused || hot { ACCENT } else { LINE },
                );
            } else {
                p.shape(r, 8, feel, edge);
            }
            p.label(rect(x, 23), glyph, 16, -400, color, DT_CENTER);
            p.label(
                rect(x + 29, w - x - 29),
                &label,
                size,
                if id == OPEN { 600 } else { 400 },
                color,
                DT_LEFT,
            );
        }
    }
}
