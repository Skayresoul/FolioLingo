use super::russian;

fn russian_letter(c: char) -> bool {
    matches!(c, 'А'..='я' | 'Ё' | 'ё')
}

fn participle_ending(stem: &str, tail: &str) -> bool {
    const ENDINGS: &[&str] = &[
        "ий", "ая", "ее", "ие", "им", "ими", "их", "его", "ей", "ему", "ем", "ую",
    ];
    stem.ends_with(['а', 'я', 'е', 'у', 'и', 'о', 'ю'])
        && tail
            .strip_prefix(['ю', 'у', 'а', 'я'])
            .unwrap_or(tail)
            .strip_prefix('щ')
            .is_some_and(|ending| ENDINGS.contains(&ending))
}

// Join only unmistakable participle endings. Other isolated digits at a
// broken word boundary need a second reading, never blind deletion.
pub(super) fn review_word_breaks(target: &str, original: &str, draft: &mut String) -> bool {
    const BREAK: [char; 3] = ['-', '‐', '\u{ad}'];
    if !draft.contains(BREAK)
        || !russian(target)
        || original == draft.as_str()
        || original.contains(char::is_numeric)
    {
        return false;
    }
    let mut joins = Vec::new();
    let mut review = false;
    for (pos, dash) in draft.match_indices(BREAK) {
        let stem = draft[..pos]
            .rsplit(char::is_whitespace)
            .next()
            .unwrap_or("")
            .trim_start_matches(['«', '“', '"', '(']);
        if stem.chars().count() < 4 || !stem.chars().all(russian_letter) {
            continue;
        }
        let rest = &draft[pos + dash.len()..];
        let next = rest.trim_start();
        let digit = next
            .strip_prefix(|c: char| c.is_ascii_digit())
            .filter(|s| s.starts_with(char::is_whitespace));
        let suffix = digit.unwrap_or(next).trim_start();
        let tail = suffix
            .split_whitespace()
            .next()
            .unwrap_or("")
            .trim_end_matches(['.', ',', '!', '?', '…', '»', '”', '"', ')', ':', ';']);
        if participle_ending(stem, tail) {
            joins.push(pos..draft.len() - suffix.len());
        } else if digit.is_some()
            && rest != next
            && tail.chars().count() >= 3
            && tail.chars().all(|c| matches!(c, 'а'..='я' | 'ё'))
        {
            review = true;
        }
    }
    for gap in joins.into_iter().rev() {
        draft.replace_range(gap, "");
    }
    review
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
    fn only_joins_clear_participle_endings_without_source_numbers() {
        let mut draft = "«Чита- 4 ющие», танцую‐щие и рису\u{ad} ющие.".to_string();
        assert!(!review_word_breaks(
            "ru-RU",
            "Readers, dancers and artists.",
            &mut draft
        ));
        assert_eq!(draft, "«Читающие», танцующие и рисующие.");

        for (target, source, text) in [
            ("ru", "Flight 7", "Рейс- 7 задержан"),
            ("ru", "Seven minutes", "Ждать — 7 минут"),
            ("ru", "The satellite", "Спутник-7 запущен"),
            ("ru", "Model A17-05", "Модель A17-05"),
            ("ru", "Boom!", "Ба-а-ах!"),
            ("ru", "Hey!", "Э-э-эй!"),
            ("ru", "Чита- ющие", "Чита- ющие"),
            ("uk", "Readers", "Чита- 4 ющие"),
        ] {
            let mut draft = text.to_string();
            assert!(!review_word_breaks(target, source, &mut draft));
            assert_eq!(draft, text);
        }
    }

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
