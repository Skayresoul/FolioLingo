use windows::{
    core::{w, HSTRING, PWSTR},
    Win32::{
        Globalization::{ISpellChecker, ISpellCheckerFactory, SpellCheckerFactory},
        System::Com::{
            CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize, CLSCTX_INPROC_SERVER,
            COINIT_MULTITHREADED,
        },
    },
};

#[rustfmt::skip]
const PREPOSITIONS: &[&str] = &[
    "в", "во", "к", "ко", "с", "со", "у", "о", "об", "из", "от", "до", "на", "по", "за",
    "под", "над", "для", "при", "про", "без", "через", "перед", "после", "между",
];

struct Apartment;
impl Drop for Apartment {
    fn drop(&mut self) {
        unsafe { CoUninitialize() }
    }
}

struct Dictionary {
    spell: ISpellChecker,
    _apartment: Apartment,
}

impl Dictionary {
    fn open() -> Option<Self> {
        unsafe {
            CoInitializeEx(None, COINIT_MULTITHREADED).ok().ok()?;
            let apartment = Apartment;
            let factory: ISpellCheckerFactory =
                CoCreateInstance(&SpellCheckerFactory, None, CLSCTX_INPROC_SERVER).ok()?;
            let spell = factory.CreateSpellChecker(w!("ru-RU")).ok()?;
            Some(Self {
                spell,
                _apartment: apartment,
            })
        }
    }

    fn valid(&self, word: &str) -> Option<bool> {
        unsafe {
            let errors = self.spell.Check(&HSTRING::from(word)).ok()?;
            let mut error = None;
            match (errors.Next(&mut error).0, error) {
                (1, None) => Some(true),
                (0, Some(e))
                    if e.StartIndex().ok()? == 0
                        && e.Length().ok()? as usize == word.encode_utf16().count() =>
                {
                    Some(false)
                }
                _ => None,
            }
        }
    }

    fn split(&self, word: &str) -> Option<usize> {
        if self.valid(word)? {
            return None;
        }
        let suggestions = unsafe { self.spell.Suggest(&HSTRING::from(word)).ok()? };
        let mut split = None;
        loop {
            let mut item = [PWSTR::null()];
            let suggestion = unsafe {
                match suggestions.Next(&mut item, None).0 {
                    1 => break,
                    0 if !item[0].is_null() => {}
                    _ => return None,
                }
                let s = item[0].to_string();
                CoTaskMemFree(Some(item[0].as_ptr().cast()));
                s.ok()?
            };
            if let Some((left, right)) = suggestion.split_once([' ', '-']) {
                if word.strip_prefix(left) == Some(right) && PREPOSITIONS.contains(&left) {
                    if split.is_some() || suggestion.contains('-') || right.chars().count() < 3 {
                        return None;
                    }
                    split = Some(left.len());
                }
            }
        }
        let index = split?;
        self.valid(&word[index..])?.then_some(index)
    }
}

#[derive(Default)]
pub(super) struct Checker {
    dictionary: std::cell::OnceCell<Option<Dictionary>>,
    boundaries: std::collections::HashMap<String, Option<usize>>,
}

impl Checker {
    pub(super) fn separate(&mut self, text: &str) -> String {
        let mut out = String::with_capacity(text.len());
        for chunk in text.split_inclusive(char::is_whitespace) {
            let word = chunk.trim_end().trim_matches([
                '«', '»', '"', '„', '“', '”', '(', ')', ',', '.', '!', '?', ':', ';', '…',
            ]);
            if (5..=40).contains(&word.chars().count())
                && word.chars().all(|c| matches!(c, 'а'..='я' | 'ё'))
                && PREPOSITIONS.iter().any(|&p| word.starts_with(p))
            {
                let Some(dict) = self.dictionary.get_or_init(Dictionary::open) else {
                    return text.to_owned();
                };
                let split = self
                    .boundaries
                    .entry(word.into())
                    .or_insert_with(|| dict.split(word));
                if let Some(offset) = *split {
                    let (before, after) = chunk.split_at(chunk.find(word).unwrap() + offset);
                    out.push_str(before);
                    out.push(' ');
                    out.push_str(after);
                    continue;
                }
            }
            out.push_str(chunk);
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserves_words_and_non_dialogue() {
        let line = "состав совсем соответственно открыли по-настоящему понастоящему\n\
                    Отстанции ИЗГОРОДА Измайлов сИваном https://пример.рф/наработу \
                    код_наработу изгорода-то user@изгорода.рф";
        assert_eq!(Checker::default().separate(line), line);
    }

    #[test]
    fn lazy_and_unchanged_if_unavailable() {
        let mut checker = Checker::default();
        assert_eq!(checker.separate("Hello!"), "Hello!");
        assert!(checker.dictionary.get().is_none());
        assert!(checker.dictionary.set(None).is_ok());
        assert_eq!(checker.separate("уже наработу"), "уже наработу");
    }

    #[test]
    fn restores_only_spaces_with_russian_dictionary() {
        let text = "«отстанции»,  сособственной\r\nнаработу\tизгорода!";
        let mut checker = Checker::default();
        let actual = checker.separate(text);
        let expected = if checker.dictionary.get().unwrap().is_some() {
            "«от станции»,  со собственной\r\nна работу\tиз города!"
        } else {
            text
        };
        assert_eq!(actual, expected);
        assert_eq!(checker.separate(expected), expected);
    }
}
