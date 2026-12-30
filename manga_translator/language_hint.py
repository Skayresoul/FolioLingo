"""Small offline language hints. Scores measure evidence, not probabilities."""
from __future__ import annotations

from collections import Counter
import re
import unicodedata


_WORDS = {
    "en": ("a about again an and are at back be but bye can come could did do does don't down for from get go "
           "good has have he hello help her here hey him how i if in is it just know look love me morning my "
           "night no not now of off on only or out please really right see she so sorry stop take tell thank "
           "thanks that the then there these they think this those time to up us wait want we well what when where who why "
           "will with work would yes you your"),
    "de": ("aber als am auch auf aus bin bist bitte danke das dein dem den der die dir doch du ein eine er es "
           "euch für geht guten habe habt hallo hat hier ich im in ist ja kann kein komm mein mit nein nicht "
           "noch oder schon sie sind so tschüss und warum was wenn wer werden wie willst wir wo zu"),
    "fr": ("alors au aux avec beaucoup bien bon bonjour c'est ce chez comme dans de des donc du elle en est et "
           "faire ici il je la le les lui maintenant mais merci moi mon ne non nous ou oui où pas pour pourquoi "
           "que qui quoi salut suis sur tu un une va vais viens voilà vous à ça"),
    "es": ("a adiós ahora al aquí bien buenos con cuando cómo de del días dónde el en es esto está gracias hasta "
           "hay hola la las lo los mañana me mi muy nada no nos para pero por porque que quién qué se sin somos "
           "soy sí también te tienes tu tú un una vamos y yo él"),
    "it": ("a anche bene buono che chi ciao come con cosa da di dov'è dove e gli grazie hai ho il in io la le lo "
           "ma mi mia molto non oggi ora per perché posso presto quando qui scusa sei si sono stai sì ti tu un "
           "una va voglio vorrei è"),
    "pt": ("a agora ao aqui as bem boa bom com como da de do dos e ela ele em está eu foi hoje isso mais me meu "
           "minha muito na no não o obrigada obrigado olá onde os para por porque prazer que quem quero se sim "
           "sou só também tem tudo um uma vamos você é"),
    "tr": ("ama bana ben beni benim bir biz bu burada da daha de değil ederim evet gel geldin hayır hoş ile iyi "
           "için ki merhaba mi nasıl ne neden nerede o sana sen seni senin tamam teşekkür var ve ya yok çok "
           "şimdi"),
    "pl": ("ale bo co cześć czy dla do dobry dobrze dzień dziękuję gdzie jak jest jestem już mam mnie można mój "
           "na nie o od po proszę się tak ten to ty w wiem za że"),
    "vi": ("anh biết bạn chào chưa có cũng cảm em gì không là làm mà một nào này phải rồi sao sẽ trong tôi và "
           "với xin đi đây được ơn ở"),
    "id": ("ada akan aku apa atau ayo bisa datang dengan di dia ini itu jangan kamu karena kasih ke kita lagi "
           "mau mengapa mereka pagi pergi saya selamat sudah tapi terima tidak untuk yang"),
    "ru": ("бы было встречи где да давай до его если есть ещё завтра зачем здесь здравствуйте как когда кто куда "
           "меня мне мой мы на не нет но она они очень по подожди пожалуйста пока почему привет сейчас спасибо тебя "
           "ты что чтобы это я"),
    "uk": ("але було вже ви вона він де до добрий дуже дякую зараз коли мене ми моє на ні ось привіт так тебе ти "
           "треба тут це чи чому що я як якщо"),
}
_VOCAB: dict[str, set[str]] = {}
for _code, _tokens in _WORDS.items():
    for _word in _tokens.split():
        _VOCAB.setdefault(_word, set()).add(_code)

_SIGNALS = {
    "es": "ñ¿¡", "pt": "ãõ", "de": "ß", "fr": "œ", "pl": "ąęłńśźż",
    "vi": "đơư", "tr": "ğış", "uk": "іїєґ", "ru": "ыёэъ",
}
_SCRIPTS = {"HEBREW": "he", "ARABIC": "ar", "THAI": "th", "DEVANAGARI": "hi"}
# Frequently encountered variants, with ambiguous Japanese forms kept weak.
_HAN = (
    set("还这们说会为没吗请对让过时见点开关国风书汉气后车门话来边从里爱听学买帮猫电头发实觉给当难龙欢样问长东梦读准备认识简体写应该兴进间现网观声种钱机满带动场选轻变报几谢语乐别个将总华远师儿齐陈张饭亲郑经刚条"),
    set("還這們說會為沒嗎請對讓過時見點開關國風書漢氣後車門話來邊從裡愛聽學買幫貓電頭發實覺給當難龍歡樣問長東夢讀準備認識簡體寫應該興進間現網觀聲種錢機滿帶動場選輕變報幾謝語樂別個將總華遠師兒齊陳張飯親鄭經剛條"),
)
_CHINESE = set("你妳她吗嗎呢吧啊呀啦嗯麼么这這們们谁誰谢謝很哪啥怎给給让讓请請说說找跟帮幫")
_JAPANESE = set("駅気図読転帰辺仮県広楽沢鉄桜続対売発円仏実黒歳竜渋単経両観覚脳戦")
_TRADITIONAL = set("點會氣實樂網變應為經還錢華聲歡體讀這發輕邊裡學貓從對幫來")
_NON_TEXT = re.compile(r"(?:https?://|www\.)\S+|[\w.+-]{1,100}@[\w.-]+|\b\w*\d\w*\b", re.I | re.ASCII)


def _alphabet(text: str, letters: set[str], cyrillic: bool) -> tuple[str, float]:
    if cyrillic and letters.intersection("ўќљњћђџј"):
        return "", 0.
    scores: Counter[str] = Counter()
    for word in set(re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text)):
        candidates = _VOCAB.get(word, ())
        for code in candidates:
            if (code in ("ru", "uk")) == cyrillic:
                scores[code] += (1 if len(word) > 1 else .55) / len(candidates)
    for code, chars in _SIGNALS.items():
        if (code in ("ru", "uk")) == cyrillic and letters.intersection(chars):
            scores[code] += 1.8
    if not cyrillic and any(0x1EA0 <= ord(c) <= 0x1EF9 for c in letters):
        scores["vi"] += 1.8
    if not scores:
        return ("ru", .42) if cyrillic and sum(c.isalpha() for c in letters) >= 5 else ("", 0.)
    best, score = scores.most_common(1)[0]
    second = max((v for k, v in scores.items() if k != best), default=0.)
    if score - second < .35:
        return "", 0.
    return best, round(min(.95, .40 + .21 * (score - second)), 2)


def _east_asian(letters: set[str], kana: int, hangul: int) -> tuple[str, float]:
    if hangul >= 2 and kana >= 2:
        return "mixed", .8
    if hangul:
        return "ko", .96 if hangul >= 2 else .55
    if kana:
        return "ja", .96 if kana >= 2 else .7
    simplified, traditional = (len(letters & form) for form in _HAN)
    signals = len(letters & _CHINESE)
    if not signals and letters & _JAPANESE:
        return "ja", .56
    if not signals and not simplified and not letters & _TRADITIONAL:
        # Traditional forms can also be Japanese kanji without any kana.
        return ("zh-Hant", .52) if traditional >= 3 else ("", 0.)
    if traditional > simplified:
        return "zh-Hant", .91 if signals else .75
    if simplified > traditional:
        return "zh", .91 if signals or simplified >= 2 else .64
    return "zh", .6 if signals else .42


def guess(text: str) -> tuple[str, float]:
    """Return a supported language code and heuristic strength, or an empty hint."""
    text = _NON_TEXT.sub(" ", unicodedata.normalize("NFKC", text)).lower().replace("’", "'")
    letters = [ch for ch in text if ch.isalpha() and ch != "ー"]
    distinct = set(letters)
    if len(letters) < 2 or (len(distinct) == 1 and not distinct & _CHINESE):
        return "", 0.
    counts = Counter(unicodedata.name(ch, "").split(" ", 1)[0] for ch in letters)
    kana = counts["HIRAGANA"] + counts["KATAKANA"]
    scripts = {s: counts[s] for s in (*_SCRIPTS, "LATIN", "CYRILLIC")}
    scripts["east"] = kana + counts["CJK"] + counts["HANGUL"]
    (first, n), (second, m) = Counter(scripts).most_common(2)
    if n < 2:
        return "", 0.
    # A single foreign name or acronym is common in otherwise monolingual dialogue.
    latin_name = (second == "LATIN" and m >= 3 and len(re.findall("[a-z]+", text)) == 1
                  and not _alphabet(text, set(text), False)[0])
    if m >= 3 and m >= len(letters) * .2 and not latin_name:
        return "mixed", .8
    if n < len(letters) * .65 and not latin_name:
        return "", 0.
    if first == "east":
        code, score = _east_asian(distinct, kana, counts["HANGUL"])
    elif first in _SCRIPTS:
        code, score = _SCRIPTS[first], .93 if n >= 4 else .7
    else:
        code, score = _alphabet(text, set(text), first == "CYRILLIC")
    return code, round(score * n / len(letters), 2)
