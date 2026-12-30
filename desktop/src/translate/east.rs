use super::{russian, Line};
use serde_json::{json, Value};

fn kana(c: char) -> bool {
    matches!(c, 'ぁ'..='ゖ' | 'ァ'..='ヺ' | 'ｦ'..='ﾝ')
}

fn east(c: char) -> bool {
    kana(c) || matches!(c, '㐀'..='䶿' | '一'..='鿿' | '豈'..='﫿' | '\u{20000}'..='\u{323af}')
}

fn digit(c: char) -> Option<u32> {
    match c {
        '〇' | '零' => Some(0),
        '两' | '兩' => Some(2),
        '一' | '二' | '三' | '四' | '五' | '六' | '七' | '八' | '九' => {
            "〇一二三四五六七八九"
                .chars()
                .position(|d| d == c)
                .map(|n| n as u32)
        }
        '０'..='９' => Some(c as u32 - '０' as u32),
        _ => c.to_digit(10),
    }
}

fn number(chars: &[char]) -> Option<u32> {
    match chars {
        [a] if *a == '十' => Some(10),
        [a] => digit(*a),
        ['十', b] => Some(10 + digit(*b)?),
        [a, '十'] => Some(digit(*a)? * 10),
        [a, '十', b] => Some(digit(*a)? * 10 + digit(*b)?),
        [a, b] => Some(10 * digit(*a)? + digit(*b)?),
        _ => None,
    }
}

fn clocks(text: &str) -> (String, Vec<String>) {
    let chars: Vec<_> = text.chars().collect();
    let numeric = |c: &char| *c == '十' || digit(*c).is_some();
    let mut result = Vec::new();
    let mut normalized = String::new();
    let mut cursor = 0;
    for (i, c) in chars.iter().enumerate() {
        if !matches!(c, '点' | '點' | '時' | '时') {
            continue;
        }
        let start = chars[..i]
            .iter()
            .rposition(|v| !numeric(v))
            .map_or(0, |p| p + 1);
        let Some(hour @ 0..=23) = number(&chars[start..i]) else {
            continue;
        };
        let rest = &chars[i + 1..];
        let (minute, suffix) = if rest.starts_with(&['半']) {
            (30, 1)
        } else {
            let n = rest.iter().take_while(|v| numeric(v)).count();
            if n == 0
                && *c == '時'
                && chars[start..i]
                    .iter()
                    .all(|v| v.is_ascii_digit() || matches!(v, '０'..='９'))
                && !matches!(rest.first(), Some('間' | '代' | '期' | '差'))
            {
                (0, 0)
            } else {
                if rest.get(n) != Some(&'分') {
                    continue;
                }
                let Some(m @ 0..=59) = number(&rest[..n]) else {
                    continue;
                };
                (m, n + 1)
            }
        };
        let prefix = &chars[..start];
        let pm = prefix.ends_with(&['午', '後']) || prefix.ends_with(&['下', '午']);
        let am = prefix.ends_with(&['午', '前']) || prefix.ends_with(&['上', '午']);
        let hour = match hour {
            1..=11 if pm => hour + 12,
            12 if am => 0,
            _ => hour,
        };
        let begin = if am || pm { start - 2 } else { start };
        normalized.extend(&chars[cursor..begin]);
        let value = format!("{hour}:{minute:02}");
        normalized.push_str(&value);
        result.push(value);
        cursor = i + 1 + suffix;
    }
    normalized.extend(&chars[cursor..]);
    (normalized, result)
}

fn missing_time(original: &str, draft: &str) -> bool {
    let (_, expected) = clocks(original);
    if expected.is_empty() {
        return false;
    }
    let mut rendered = draft
        .split(|c: char| !c.is_ascii_digit() && c != ':')
        .map(|token| token.trim_matches(':').trim_start_matches('0'));
    expected
        .iter()
        .any(|t| !rendered.any(|s| s == t.trim_start_matches('0')))
}

pub(super) fn negative_question(text: &str) -> bool {
    text.split(['。', '？', '！', '?', '!']).any(|s| {
        s.split_once(['没', '沒'])
            .is_some_and(|(_, rest)| rest.contains('吧'))
    })
}

// A topicalized dish followed by 我请 is an offer to pay. Expand it only
// for the model, keeping the original line and punctuation for the editor.
fn meal_offer(text: &str) -> Option<String> {
    let clause = text.trim_end_matches(['。', '！', '!', '.', '…']);
    let item = clause
        .strip_suffix("我请")
        .or_else(|| clause.strip_suffix("我請"))?;
    let item = item.trim_end_matches(['，', ',', ' ']);
    let mut words = item.chars();
    if !matches!(words.next(), Some('这' | '這' | '那'))
        || !matches!(
            words.next(),
            Some('碗' | '杯' | '顿' | '頓' | '盘' | '盤' | '瓶' | '份')
        )
        || !(1..=10).contains(&words.clone().count())
        || !words.clone().all(|c| matches!(c, '一'..='龿'))
        || !words.as_str().ends_with([
            '茶', '面', '麵', '饭', '飯', '啡', '酒', '菜', '汤', '湯', '粉', '奶', '水', '汁',
            '乐', '樂', '餐', '粥', '肉', '鱼', '魚', '糕', '饺', '餃', '串', '蛋',
        ])
    {
        return None;
    }
    let suffix = &text[clause.len()..];
    Some(format!("{item}算我的{suffix}"))
}

pub(super) fn guide(lines: &[Line<'_>], target: &str, request: &mut Value, rules: &mut String) {
    if !lines.iter().any(|l| l.text.chars().any(east)) {
        return;
    }
    let instruction = match target {
        "ja" => "日本の漫画のセリフとして自然に訳してください。文脈から主語と時制を判断してください。予定や約束の伝聞には「～するって」「～してくれるって」を使い、既に進行中と決めつけないこと。否定疑問や念押しのニュアンスを保ち、「～じゃないよね？」と「～でしょ？」を混同しないこと。日本語だけで書いてください。",
        "zh-Hans" | "zh" => "用简体中文写出自然的对白，不要保留日语假名。考虑对话中说话人的变化。根据上下句判断日语中省略的主语和物品的归属。回答上一句的人通常在对提问者说话；不确定时可省略代词。保持人物关系、动作的时间和反问的语气。",
        "zh-Hant" => "用繁體中文寫出自然的對白，不要保留日語假名。根據上下文判斷省略的主詞，保留人物關係、時態和反問的語氣。",
        "en" => "Write only natural English. Resolve omitted subjects and possessives from speaker turns. Keep who does what to whom, family relationships, future plans, times and negative questions accurate. Never include a source-language echo.",
        _ if russian(target) => "В каждой реплике только русский перевод, без иероглифов, транскрипции и альтернатив на других языках. Проверь по соседним репликам, кто говорит, кому принадлежит вещь, кто обещал действие и когда оно произойдёт. Учитывай родственные связи и смысл отрицательных вопросов. Не уточняй вид транспорта без оснований. Время из поля times передавай цифрами в формате Ч:ММ. Если время суток не указано, не прибавляй 12 часов.",
        _ => return,
    };
    rules.push('\n');
    rules.push_str(instruction);
    if target == "ja" && lines.iter().any(|l| negative_question(l.text)) {
        rules.push_str(" 中国語の「没…吧？」は否定の確認です。原文の動詞を訳して、否定の形で確認してください。");
    }
    if target == "en" && lines.iter().any(|l| l.text.chars().any(kana)) {
        rules.push_str(" Japanese often drops pronouns. A reply normally addresses the person who asked the preceding question. Avoid guessing a subject or an owner when unclear.");
    }
    if !russian(target) {
        return;
    }
    if lines.iter().any(|l| l.text.contains('你')) {
        rules.push_str(" В разговоре на «ты» сохраняй обращение к одному собеседнику, в том числе в повелительных фразах. Отличай 你 от 您 и 你们.");
    }
    for line in lines {
        if request["glossary"].as_str().is_none_or(|s| s.is_empty()) {
            if let Some(offer) = meal_offer(line.text) {
                request["lines"][line.id.to_string()] = json!(offer);
                continue;
            }
        }
        let (normalized, times) = clocks(line.text);
        if !times.is_empty() {
            request["lines"][line.id.to_string()] = json!(normalized);
            request["times"][line.id.to_string()] = json!(times);
        }
    }
}

pub(super) fn suspect(source: &str, target: &str, original: &str, draft: &str) -> bool {
    if !original.chars().any(east) {
        return false;
    }
    let from_ja = original.chars().any(kana);
    match target {
        "en" => draft.chars().filter(|&c| east(c)).count() >= 2,
        "zh-Hans" | "zh-Hant" | "zh" => from_ja && draft.chars().any(kana),
        "ja" => {
            source.starts_with("zh")
                && original == draft
                && !from_ja
                && original.chars().filter(|&c| east(c)).count() >= 6
        }
        _ if russian(target) => {
            draft.chars().any(east)
                || draft.split(|c: char| !c.is_ascii_alphabetic()).any(|word| {
                    word.len() >= 4
                        && word.bytes().all(|c| c.is_ascii_lowercase())
                        && !original.contains(word)
                })
                || missing_time(original, draft)
        }
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn meal_offer_expands_only_complete_statements_without_a_glossary() {
        assert_eq!(
            meal_offer("那杯茶我请！").as_deref(),
            Some("那杯茶算我的！")
        );
        assert_eq!(
            meal_offer("這頓飯，我請。").as_deref(),
            Some("這頓飯算我的。")
        );
        for s in [
            "我请你来。",
            "这碗面我请？",
            "这杯咖啡我请你喝。",
            "这件事我请",
            "这碗面不该由我请。",
        ] {
            assert_eq!(meal_offer(s), None);
        }
        let lines = [Line {
            id: 1,
            start: 0,
            text: "那杯茶我请！",
        }];
        let mut request = json!({"lines":{"1": lines[0].text},"glossary":"茶 = чай"});
        guide(&lines, "ru", &mut request, &mut String::new());
        assert_eq!(request["lines"]["1"], lines[0].text);
        request["glossary"] = json!("");
        guide(&lines, "ru", &mut request, &mut String::new());
        assert_eq!(request["lines"]["1"], "那杯茶算我的！");
        assert_eq!(lines[0].text, "那杯茶我请！");
    }
    #[test]
    fn distinguishes_times_from_decimals_and_durations() {
        assert_eq!(
            clocks("十二点半、２１時０５分、七點四十五分、午後3時").1,
            ["12:30", "21:05", "7:45", "15:00"]
        );
        assert!(clocks("三点五米、12時間、24点半").1.is_empty());
        assert_eq!(clocks("八点半到9時15分！").0, "8:30到9:15！");
        assert_eq!(clocks("午後3時から午前12時半").0, "15:00から0:30");
        assert!(suspect("ja", "ru", "8時半だよ！", "Половина восьмого!"));
        assert!(suspect("ja", "ru", "8時半だよ！", "В 18:30!"));
        assert!(!suspect("ja", "ru", "8時半だよ！", "В 08:30!"));
    }
    #[test]
    fn checks_source_leakage_but_keeps_shared_words() {
        assert!(negative_question("你沒忘吧？"));
        assert!(!negative_question("没有。我们走吧！"));
        assert!(suspect("zh-Hans", "ru", "回家了", "Я 回家了"));
        assert!(suspect("ja", "zh-Hans", "行くぞ！", "行く吧"));
        assert!(!suspect("zh-Hans", "ja", "学生", "学生"));
        assert!(!suspect("ja", "en", "USBです。", "It's USB."));
    }
}
