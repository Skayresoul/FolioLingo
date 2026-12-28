use std::{
    collections::HashMap,
    fs,
    io::{self, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicUsize, Ordering},
        LazyLock,
    },
};
use windows::Win32::Globalization::{GetUserDefaultUILanguage, LCIDToLocaleName};

const LANGUAGES: &[(&str, &str, &str)] = &[
    ("ru", "Русский", include_str!("i18n/ru.txt")),
    ("en", "English", include_str!("i18n/en.txt")),
    ("zh-Hans", "简体中文", include_str!("i18n/zh-Hans.txt")),
    ("ja", "日本語", include_str!("i18n/ja.txt")),
    ("de", "Deutsch", include_str!("i18n/de.txt")),
    ("fr", "Français", include_str!("i18n/fr.txt")),
    ("es", "Español", include_str!("i18n/es.txt")),
    ("it", "Italiano", include_str!("i18n/it.txt")),
    (
        "pt-BR",
        "Português (Brasil)",
        include_str!("i18n/pt-BR.txt"),
    ),
    ("ko", "한국어", include_str!("i18n/ko.txt")),
    ("uk", "Українська", include_str!("i18n/uk.txt")),
];
pub const COUNT: usize = LANGUAGES.len() + 1;
const AUTO: usize = 0;
const RUSSIAN: usize = 1;
const ENGLISH: usize = 2;
const UKRAINIAN: usize = 11;
pub const BRAND: &str = "FolioLingo";
static SYSTEM: LazyLock<usize> = LazyLock::new(|| {
    let mut buf = [0u16; 85];
    let n = unsafe { LCIDToLocaleName(GetUserDefaultUILanguage().into(), Some(&mut buf), 0) };
    if n <= 1 {
        return ENGLISH;
    }
    closest(&String::from_utf16_lossy(&buf[..n as usize - 1]))
});

fn closest(tag: &str) -> usize {
    let base = |s: &str| {
        s.split(['-', '_'])
            .next()
            .unwrap_or("")
            .to_ascii_lowercase()
    };
    let target = base(tag);
    LANGUAGES
        .iter()
        .position(|(code, _, _)| base(code) == target)
        .map_or(ENGLISH, |i| i + 1)
}

fn setting() -> Option<PathBuf> {
    let root = PathBuf::from(std::env::var_os("LOCALAPPDATA")?);
    root.is_absolute()
        .then(|| root.join(BRAND).join("language.txt"))
}

fn load(path: &Path) -> usize {
    let Ok(code) = fs::read_to_string(path) else {
        return AUTO;
    };
    LANGUAGES
        .iter()
        .position(|(key, _, _)| code.trim() == *key)
        .map_or(AUTO, |i| i + 1)
}

fn store(path: &Path, index: usize) -> io::Result<()> {
    let code = if index == AUTO {
        "auto"
    } else {
        LANGUAGES[index - 1].0
    };
    let folder = path.parent().unwrap();
    fs::create_dir_all(folder)?;
    let mut file = tempfile::NamedTempFile::new_in(folder)?;
    file.write_all(code.as_bytes())?;
    file.persist(path)?;
    Ok(())
}

static CHOICE: AtomicUsize = AtomicUsize::new(RUSSIAN);
#[cfg(test)]
thread_local! {
    static TEST_LANGUAGE: std::cell::Cell<Option<usize>> = const {std::cell::Cell::new(None)};
}
pub fn init() {
    CHOICE.store(setting().as_deref().map_or(AUTO, load), Ordering::Relaxed);
}
pub fn selected() -> usize {
    #[cfg(test)]
    if let Some(choice) = TEST_LANGUAGE.get() {
        return choice;
    }
    CHOICE.load(Ordering::Relaxed)
}
fn current() -> usize {
    match selected() {
        AUTO => *SYSTEM,
        n => n,
    }
}
pub fn set(index: usize) -> bool {
    if index >= COUNT {
        return false;
    }
    #[cfg(test)]
    {
        TEST_LANGUAGE.set(Some(index));
        true
    }
    #[cfg(not(test))]
    {
        CHOICE.store(index, Ordering::Relaxed);
        setting().is_some_and(|path| store(&path, index).is_ok())
    }
}

pub fn menu() -> Vec<&'static str> {
    std::iter::once(tr("Язык системы"))
        .chain(LANGUAGES.iter().map(|row| row.1))
        .collect()
}

struct Caption {
    text: &'static str,
    utf16: Vec<u16>,
}

static CATALOG: LazyLock<Vec<HashMap<&'static str, Caption>>> = LazyLock::new(|| {
    LANGUAGES
        .iter()
        .map(|(_, _, translations)| {
            LANGUAGES[0]
                .2
                .lines()
                .zip(translations.lines())
                .map(|(key, text)| {
                    let utf16 = text.encode_utf16().chain([0]).collect();
                    (key, Caption { text, utf16 })
                })
                .collect()
        })
        .collect()
});

pub fn tr(key: &str) -> &str {
    CATALOG[current() - 1]
        .get(key)
        .map_or(key, |caption| caption.text)
}

pub fn wide_caption(key: &'static str) -> *const u16 {
    CATALOG[current() - 1]
        .get(key)
        .map_or(windows_sys::core::w!("FolioLingo"), |caption| {
            caption.utf16.as_ptr()
        })
}

pub fn elapsed(seconds: f64) -> String {
    let mut time = format!("{seconds:.1}");
    if !matches!(LANGUAGES[current() - 1].0, "en" | "ja" | "zh-Hans" | "ko") {
        time = time.replace('.', ",");
    }
    format!("{} {time} {}", tr("Готово за"), tr("с"))
}

pub fn count(n: usize, one: &str, few: &str, many: &str) -> String {
    let language = current();
    let form = if matches!(language, RUSSIAN | UKRAINIAN) {
        match (n % 10, n % 100) {
            (_, 11..=14) => many,
            (1, _) => one,
            (2..=4, _) => few,
            _ => many,
        }
    } else if n == 1 || (n == 0 && matches!(LANGUAGES[language - 1].0, "fr" | "pt-BR")) {
        one
    } else {
        many
    };
    let gap = if matches!(LANGUAGES[language - 1].0, "zh-Hans" | "ja" | "ko") {
        ""
    } else {
        " "
    };
    format!("{n}{gap}{}", tr(form))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn full_catalogs_and_language_fallback() {
        let count = LANGUAGES[0].2.lines().count();
        for (index, (code, _, catalog)) in LANGUAGES.iter().enumerate() {
            assert_eq!(catalog.lines().count(), count, "{code}");
            assert_eq!(CATALOG[index].len(), count, "{code}");
            assert!(
                catalog
                    .lines()
                    .all(|s| !s.trim().is_empty() && !s.contains('\0')),
                "{code}"
            );
            assert_eq!(closest(code), index + 1);
            assert!(set(index + 1));
            assert_eq!(tr("Открыть файл"), catalog.lines().nth(11).unwrap());
            if *code != "ru" {
                for key in [
                    "Перевести",
                    "Пакетная обработка",
                    "Язык интерфейса",
                    "Открыть файл",
                ] {
                    assert_ne!(tr(key), key, "{code}");
                }
            }
        }
        assert_eq!(closest("ru-RU"), RUSSIAN);
        assert_eq!(closest("zh-CN"), closest("zh-Hans"));
        assert_eq!(closest("pt_PT"), closest("pt-BR"));
        assert_eq!(closest("nl-NL"), ENGLISH);
    }

    #[test]
    fn preference_roundtrip() {
        let temp = tempfile::tempdir().unwrap();
        let path = temp.path().join("FolioLingo/language.txt");
        assert_eq!(load(&path), AUTO);
        for index in 0..COUNT {
            store(&path, index).unwrap();
            assert_eq!(load(&path), index);
        }
        fs::write(&path, "unknown").unwrap();
        assert_eq!(load(&path), AUTO);
    }
}
