use super::russian;

fn russian_letter(c: char) -> bool {
    matches!(c, 'А'..='я' | 'Ё' | 'ё')
}

pub(super) fn already_russian(source: &str, target: &str, line: &str) -> bool {
    if !russian(target)
        || !(source.is_empty() || source.eq_ignore_ascii_case("auto") || russian(source))
    {
        return false;
    }
    let mut letters = line.chars().filter(|c| c.is_alphabetic());
    letters.clone().any(russian_letter) && letters.all(russian_letter)
}

pub(super) fn added_language_label(source: &str, target: &str, line: &str, draft: &str) -> bool {
    let Some(suffix) = draft.strip_prefix(line) else {
        return false;
    };
    already_russian(source, target, line)
        && matches!(
            suffix.trim().to_lowercase().as_str(),
            "(русский)"
                | "(русский язык)"
                | "(на русском)"
                | "(russian)"
                | "[русский]"
                | "[russian]"
        )
}

pub(super) fn loses_script(target: &str, draft: &str, edit: &str) -> bool {
    russian(target)
        && draft.chars().any(russian_letter)
        && !edit.chars().any(russian_letter)
        && edit.chars().any(char::is_alphabetic)
}

pub(super) fn copied_caption(target: &str, source: &str, draft: &str) -> bool {
    if !(russian(target)
        || matches!(
            target,
            "uk" | "ja" | "zh-Hans" | "zh-Hant" | "ko" | "ar" | "he" | "hi" | "th"
        ))
        || source.contains(['@', '/', '_'])
        || source.chars().any(|c| c.is_alphabetic() && !c.is_ascii())
    {
        return false;
    }
    let words = |c: char| !c.is_alphanumeric();
    let mut original = source.split(words).filter(|w| !w.is_empty());
    let translated = draft.split(words).filter(|w| !w.is_empty());
    if !original
        .clone()
        .map(str::to_ascii_lowercase)
        .eq(translated.map(str::to_ascii_lowercase))
    {
        return false;
    }
    let letters = source.chars().filter(char::is_ascii_alphabetic).count();
    letters >= 2
        && (source.ends_with(['!', '?', '…'])
            || source.ends_with("...")
            || source.split_whitespace().count() >= 3
            || original.clone().count() == 1
                && matches!(
                    original
                        .next()
                        .unwrap_or_default()
                        .to_ascii_lowercase()
                        .as_str(),
                    "wait"
                        | "stop"
                        | "hello"
                        | "yes"
                        | "no"
                        | "please"
                        | "thanks"
                        | "sorry"
                        | "help"
                        | "run"
                        | "hurry"
                        | "really"
                        | "why"
                        | "what"
                        | "where"
                        | "when"
                        | "who"
                        | "listen"
                        | "look"
                ))
}

// Keep only unambiguous literals. Dates, quantities and units may legitimately change form.
fn literal_tokens(line: &str) -> impl Iterator<Item = &str> {
    line.split_whitespace()
        .map(|word| {
            word.trim_matches([
                '.', ',', '!', '?', '…', '«', '»', '"', '\'', '(', ')', '[', ']', ';', ':', '。',
                '，', '！', '？',
            ])
        })
        .filter(|word| !word.is_empty())
}

#[derive(PartialEq, Eq)]
enum Kind {
    Url,
    Email,
    Order,
    Code,
}

fn kind(word: &str) -> Option<Kind> {
    if ["https://", "http://", "www."]
        .iter()
        .any(|s| word.starts_with(s))
    {
        return Some(Kind::Url);
    }
    if word
        .split_once('@')
        .is_some_and(|(name, host)| !name.is_empty() && host.contains('.'))
    {
        return Some(Kind::Email);
    }
    let bytes = word.as_bytes();
    let digits = bytes.iter().filter(|n| n.is_ascii_digit()).count();
    if word.starts_with('#') && digits >= 2 && digits + 1 == bytes.len() {
        return Some(Kind::Order);
    }
    // Uppercase identifiers with numbers, e.g. A17-04. Avoid ordinals and "10PM".
    (bytes.first().is_some_and(u8::is_ascii_uppercase)
        && digits >= 2
        && bytes
            .iter()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || *b == b'-'))
    .then_some(Kind::Code)
}

pub(super) fn missing_literals<'a>(source: &'a str, draft: &str) -> Vec<&'a str> {
    literal_tokens(source)
        .filter(|w| {
            kind(w).is_some()
                && !literal_tokens(draft).any(|d| {
                    d == *w || (w.starts_with('#') && d.trim_start_matches('№') == &w[1..])
                })
        })
        .collect()
}

// Only repair an unambiguous one-for-one substitution after the model's retry.
pub(super) fn restore_literal(source: &str, draft: &mut String) {
    fn unique(line: &str) -> Option<&str> {
        let mut tokens = literal_tokens(line).filter(|w| kind(w).is_some());
        let value = tokens.next()?;
        tokens.next().is_none().then_some(value)
    }
    let (Some(wanted), Some(actual)) = (unique(source), unique(draft)) else {
        return;
    };
    if kind(wanted) == kind(actual) {
        let Some(start) = draft.find(actual) else {
            return;
        };
        if draft.rfind(actual) != Some(start) {
            return;
        }
        draft.replace_range(start..start + actual.len(), wanted);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn checks_source_words_even_when_punctuation_or_case_changed() {
        for (a, b) in [
            ("Wait!", "WAIT."),
            ("Please wait here.", "please wait here!"),
            ("Wait", "Wait…"),
        ] {
            assert!(copied_caption("ru-RU", a, b));
        }
        for text in [
            "NASA",
            "Mira",
            "example.org",
            "https://example.org/help?",
            "A-27",
            "Wi-Fi",
            "Joe",
        ] {
            assert!(!copied_caption("ru", text, text));
        }
        assert!(!copied_caption("en", "Wait!", "Wait!"));
        assert!(!copied_caption("ru", "Wait!", "Жди!"));
    }

    #[test]
    fn protects_literals_without_treating_numbers_as_codes() {
        let original = "Use A17-04, #3085. Go to https://example.org/doc?id=3 or a+b@x.org.";
        assert_eq!(
            missing_literals(
                original,
                "Код A17-04, № 3086. Адреса https://example.org/doc?id=34 и a+b@x.org."
            ),
            vec!["#3085", "https://example.org/doc?id=3"]
        );
        assert!(missing_literals(
            "Meet me at 8:30 PM on the 15th, 2km away.",
            "Встретимся 15-го в 20:30 за два километра."
        )
        .is_empty());
        assert!(missing_literals(
            "Visit https://example.org.",
            "Открой «https://example.org»!"
        )
        .is_empty());
    }

    #[test]
    fn restores_a_unique_identifier_but_never_guesses_between_candidates() {
        let mut line = "Введи «A17-05»!".to_string();
        restore_literal("Enter A17-04!", &mut line);
        assert_eq!(line, "Введи «A17-04»!");
        restore_literal("Compare A17-09 and A17-10", &mut line);
        restore_literal("Send to a@site.org", &mut line);
        assert_eq!(line, "Введи «A17-04»!");
    }

    #[test]
    fn russian_already_present_in_auto_mode_is_distinct_from_mixed_dialogue() {
        assert!(already_russian("auto", "ru", "«Я всё понял!»"));
        for s in ["Yes! Я тут.", "明天, да?", "12:30", "А це місто."] {
            assert!(!already_russian("auto", "ru", s));
        }
        assert!(!already_russian("uk", "ru", "Добре!"));
    }
}
