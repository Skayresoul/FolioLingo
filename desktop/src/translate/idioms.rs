const LIMIT: usize = 3;
type Rule = (&'static [&'static str], &'static str);

const EN: &[Rule] = &[
    (&[" wait for me ", " wait for us ", " wait up "],
     "Wait for me! — «Подожди меня!», wait for us — «Подожди нас!», wait up — «Постой!». Сохрани, кого просят подождать."),
    (&[" wake up ", " wake me up ", " wake him up ", " wake her up "],
     "Wake up! — «Проснись!» или «Очнись!». Wake someone up — «разбудить кого-то». Не добавляй обращения, извинения или ругательства."),
    (&[" welcome home ", " welcome back "],
     "Welcome home! — приветствие вернувшегося домой «С возвращением!» или «Добро пожаловать домой!». Welcome back! — «С возвращением!»."),
    (&[" look outside ", " look out ", " look after "],
     "Look outside — «выгляни наружу», из комнаты — «выгляни в окно». Look out! — «Осторожно!». Look after — «присмотреть за кем-то»."),
    (&[" in your shoes ", " in my shoes ", " in his shoes ", " in her shoes "],
     "In someone's shoes о похожей ситуации — «на чьём-то месте». I've been in your shoes — «Мне это знакомо»."),
    (&[" im dead ", " i am dead "],
     "I'm dead — от смеха «я сейчас умру!», при угрозе «мне конец». Dead serious — «совершенно серьёзно»."),
    (&[" im cooked ", " i am cooked ", " were cooked ", " were so cooked ", " we are cooked ", " im so cooked "],
     "I'm cooked — в беде «мне конец», от усталости «я без сил». We're cooked — «нам крышка»."),
    (&[" no way "],
     "No way! — удивление «Да ладно!», отказ «Ни за что!», невозможность «Никак»."),
    (&[" you wish "],
     "You wish! как насмешка — «Мечтай!» или «Ага, разбежался!». As you wish — «Как хочешь»."),
    (&[" give me a break "],
     "Give me a break — недоверие «Да брось!», раздражение «Отстань!», просьба «Дай передохнуть»."),
    (&[" my bad "], "My bad как самостоятельная реплика — «Моя вина» или «Ой, извини»."),
    (&[" for real "], "For real? — «Серьёзно?» или «Правда?». В утверждении — «и вправду»."),
    (&[" pulling my leg ", " pull my leg ", " pulled my leg ", " pulling your leg "],
     "Pull someone's leg — подшутить, разыграть. Вопрос собеседнику — «Ты меня разыгрываешь?»"),
    (&[" second glance "],
     "At second glance — «присмотревшись». Without a second glance — «даже не оглянувшись». Not worth a second glance — «даже смотреть не стоит»."),
    (&[" nice view "],
     "Nice view — о пейзаже «Красивый вид», при поддразнивании «Вид что надо!»."),
    (&[" sick "],
     "Sick как одобрение трюка или вещи — «Круто!», как отвращение — «Мерзость!». О болезни — «болен» или «плохо»."),
    (&[" nailed it ", " nailed that "], "Nailed it! — «Получилось!» или похвала «Здорово вышло!»"),
    (&[" messing with me ", " messing with you "], "Mess with — подшучивать, дурачить, приставать или задевать, смотри по реакции."),
    (&[" give you a lift ", " give me a lift ", " give you a ride ", " give me a ride "],
     "Give someone a lift — подвезти, если речь о поездке."),
    (&[" hmm ", " hmmm ", " hmmmm "], "Hmm… — задумчивое «Хм…», согласие «Угу» или вопрос «М-м?» по интонации."),
    (&[" wha "], "Wha- — оборванное от удивления «Что…» или «Чт…»."),
    (&[" yeah right "], "Yeah, right — при сарказме «Ну да, конечно» или «Как же»."),
    (&[" come on ", " cmon "],
     "Come on — призыв «Давай!», протест «Ну хватит!», недоверие «Да ладно!»."),
    (&[" hang on "], "Hang on — просьба «Погоди!», при опасности «Держись!»."),
    (&[" you got this ", " youve got this "], "Подбадривающее You got this! — «Ты справишься!»"),
    (&[" cut it out "], "Cut it out! в перепалке — «Прекрати!» или «Хватит уже!»"),
    (&[" gotcha "], "Gotcha — понимание «Ясно!», поимка «Попался!», розыгрыш «Купился!»"),
    (&[" tee hee ", " teehee ", " hee hee ", " heehee ", " hehe ", " hehehe ", " hehehehe "],
     "Tee-hee, hee-hee — смешок «хи-хи» или «хе-хе» по настроению."),
    (&[" heh "], "Heh — короткий смешок «хех» или усмешка «хм»."),
    (&[" ha ha ", " haha ", " hahaha "], "Смех — «ха-ха» или «ха-ха-ха», сохрани интенсивность."),
    (&[" thump ", " thud "],
     "Thump, thud — сердцебиение «тук-тук», глухой удар «бух», тяжёлый шаг «топ»."),
    (&[" gulp "], "Gulp как звук — «глоть» от волнения или «бульк» при питье."),
    (&[" gasp "], "Gasp как внезапный вдох — «Ах!» или «Ох!»."),
    (&[" phew "], "Phew — выдох облегчения «Фух!» или реакция на жару «Уф!»."),
];

const ZH: &[Rule] = &[
    (&["哈哈"], "哈哈 — смех «ха-ха», сохрани его интенсивность."),
    (
        &["末班车", "末班車"],
        "末班车 — «последний рейс». Поезд или автобус называй только при наличии контекста.",
    ),
    (
        &["真的假的"],
        "真的假的 — удивление или недоверие, например «Да ладно?», «Серьёзно?»",
    ),
    (
        &["靠谱", "靠譜"],
        "靠谱 — «надёжный», «на него можно положиться». 不靠谱 — наоборот.",
    ),
    (
        &["别闹", "別鬧"],
        "别闹 — «Да брось!», «Хватит дурачиться!» или возмущённое «Перестань!»",
    ),
    (
        &["我服了", "我真服了"],
        "我服了 — по контексту восхищение, раздражение или «Ну всё, сдаюсь».",
    ),
    (
        &["无语了", "無語了"],
        "无语了 — «У меня нет слов», часто от возмущения или неловкости.",
    ),
    (
        &["笑死我了", "笑死了"],
        "笑死了 — «Умора!», «Я сейчас лопну от смеха!»",
    ),
];

const JA: &[Rule] = &[
    (
        &["やばい", "ヤバい", "ヤバイ"],
        "やばい — тревога «Дело плохо!», восторг «Вот это да!»",
    ),
    (
        &["マジか", "まじか", "マジで", "まじで"],
        "マジで — «Серьёзно?» или усиление «правда», «реально».",
    ),
    (
        &["ドキドキ", "どきどき", "ドキッ", "どきっ"],
        "ドキドキ — биение сердца «тук-тук», ドキッ — одиночное «тук!»",
    ),
    (
        &["えへへ", "ふふっ", "フフッ"],
        "Смешок — смущённое «хе-хе» или тихое «хи-хи».",
    ),
    (
        &["ゴクリ", "ごくり"],
        "ゴクリ — сглатывание, например «глоть».",
    ),
];

fn english(text: &str) -> (String, bool) {
    let text = text
        .to_ascii_lowercase()
        .replace(['\'', '’', '‘', 'ʼ', '＇'], "");
    let mut line = String::from(" ");
    let mut stutter = false;
    let dash = ['-', '‐', '‑', '–', '—'];
    for token in text.split(|c: char| !c.is_alphanumeric() && c != '_' && !dash.contains(&c)) {
        let mut parts = token.split(dash).filter(|s| !s.is_empty()).peekable();
        while let Some(part) = parts.next() {
            if part.len() <= 2
                && part.bytes().all(|c| c.is_ascii_alphabetic())
                && parts.peek().is_some_and(|n| {
                    n.starts_with(part) && (part.len() == 1 || n.len() > part.len())
                })
            {
                stutter = true;
                continue;
            }
            line.push_str(part);
            line.push(' ');
        }
    }
    (line, stutter)
}

pub(super) fn hints(source: &str, target: &str, text: &str) -> Vec<&'static str> {
    let language = |s: &str| {
        s.trim()
            .split(['-', '_'])
            .next()
            .unwrap_or_default()
            .to_lowercase()
    };
    if !matches!(language(target).as_str(), "ru" | "русский" | "russian") {
        return vec![];
    }
    let source = language(source);
    let auto = matches!(source.as_str(), "" | "auto");
    let mut out = Vec::new();
    if (auto || matches!(source.as_str(), "en" | "английский" | "english"))
        && text.bytes().any(|c| c.is_ascii_alphabetic())
    {
        let (line, stutter) = english(text);
        if stutter {
            out.push("Передай запинку повтором первого звука русского слова, например «п-постой».");
        }
        for &(keys, hint) in EN {
            if keys.iter().any(|&key| line.contains(key)) {
                out.push(match keys[0] {
                    " sick " if line.contains(" sick of ") => {
                        "Sick of — «надоело» или «сыт по горло»."
                    }
                    " sick " if line.contains(" feel sick ") || line.contains(" feeling sick ") => {
                        "I feel sick — сейчас «мне плохо», «меня тошнит»."
                    }
                    _ => hint,
                });
                if out.len() == LIMIT {
                    return out;
                }
            }
        }
    }
    if auto || matches!(source.as_str(), "ja" | "японский" | "japanese") {
        for &(keys, hint) in JA {
            if keys.iter().any(|&key| text.contains(key)) {
                out.push(hint);
            }
        }
    }
    if (auto || source == "ko") && text.contains("ㅋㅋ") {
        out.push("ㅋㅋ — смех в переписке, например «ахах» или «ха-ха».");
    }
    if auto || matches!(source.as_str(), "zh" | "китайский" | "chinese") {
        for &(keys, hint) in ZH {
            if keys.iter().any(|&key| text.contains(key)) {
                out.push(hint);
            }
        }
    }
    out.truncate(LIMIT);
    out
}

#[cfg(test)]
mod tests {
    use super::hints;

    #[test]
    fn different_spellings_give_the_same_guidance() {
        for (a, b) in [
            ("I'm dead!", "«I’M… DEAD!»"),
            ("tee-hee", "TEE‑HEE!"),
            ("I'm cooked", "I AM COOKED."),
            ("Give me a break.", "GIVE ME — A BREAK!"),
        ] {
            let guide = hints("en-US", "ru-RU", a);
            assert_eq!(guide.len(), 1);
            assert_eq!(guide, hints("auto", "Русский", b));
        }
    }

    #[test]
    fn distinguishes_short_requests_and_phrasal_verbs() {
        for (line, meaning) in [
            ("Please wait for us!", "Подожди нас"),
            ("WAIT UP!", "Постой"),
            ("Wake her up, please.", "разбудить"),
            ("Welcome back!", "С возвращением"),
            ("Look after them.", "присмотреть"),
            ("I was in his shoes.", "месте"),
        ] {
            let guide = hints("auto", "ru", line);
            assert!(guide.iter().any(|note| note.contains(meaning)), "{line}");
        }
        assert!(hints("auto", "ru", "A wake upstream").is_empty());
        assert!(hints("auto", "ru", "Wait for medicine").is_empty());
    }

    #[test]
    fn ignores_substrings_and_other_language_pairs() {
        assert!(hints(
            "auto",
            "ru",
            "Homesick, thumping, emblematic. No wayward souls."
        )
        .is_empty());
        assert!(hints("de", "ru", "sick!").is_empty());
        assert!(hints("en", "fr", "you wish!").is_empty());
        assert!(hints("en", "ru", "A new day.").is_empty());
    }

    #[test]
    fn preserves_stammer_and_limits_repetition() {
        assert_eq!(hints("auto", "ru", "N-n-no way!").len(), 2);
        assert_eq!(hints("en", "ru", "HEH... heh-heh!").len(), 1);
        assert_eq!(
            hints("en", "ru", "For real? My bad. Heh... thump!").len(),
            3
        );
        assert_eq!(hints("auto", "ru", "ドキドキ！").len(), 1);
        assert_eq!(hints("zh-Hans", "ru", "哈哈！").len(), 1);
        assert_eq!(hints("zh-Hans", "ru", "别闹，笑死我了！").len(), 2);
        assert_eq!(hints("zh-Hant", "ru", "真不靠譜！").len(), 1);
        assert!(hints("zh-Hans", "en", "别闹！").is_empty());
        assert_eq!(hints("ko", "ru", "ㅋㅋㅋ").len(), 1);
    }
}
