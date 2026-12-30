import pytest

from manga_translator.language_hint import guess


@pytest.mark.parametrize("code, text", [
    ("en", "We don’t know who called."),
    ("ja", "次はどこに行こう？"),
    ("zh", "请帮我打开门。"),
    ("zh-Hant", "請幫我打開門。"),
    ("ko", "눈이 내리고 있어요."),
    ("ru", "Почему ты здесь?"),
    ("uk", "Він уже пішов звідси."),
    ("it", "Dove sono gli altri?"),
    ("fr", "Où est mon livre ?"),
    ("de", "Was willst du sehen?"),
    ("pt", "Você não quer vir?"),
    ("es", "¿Qué está pasando aquí?"),
    ("vi", "Tôi không biết anh ấy."),
    ("tr", "Sen şimdi ne yapıyorsun?"),
    ("pl", "Gdzie jest mój rower?"),
    ("id", "Saya sudah makan tadi pagi."),
    ("ar", "أين صديقي؟"),
    ("hi", "क्या तुम आ रहे हो?"),
    ("he", "בוקר טוב לכולם"),
    ("th", "สวัสดีตอนเช้า"),
])
def test_dialogue_in_supported_scripts(code, text):
    detected, strength = guess(text)
    assert detected == code
    assert .7 <= strength <= 1.


@pytest.mark.parametrize("value", [
    "", "…?!", "--- \n 9940", "Ａ１７-０２", "😮", "Ж", "ー", "NO", "OK", "山", "東京",
    "http://example.com/what?is=your", "we@hello.com", "0000", "QzF QRxT", "xyz qwr",
])
def test_insufficient_evidence_stays_unlabelled(value):
    assert guess(value) == ("", 0.)


def test_normalization_and_mixed_dialogue():
    assert guess("ｻﾖﾅﾗ")[0] == "ja"
    assert guess("DZIĘKUJĘ")[0] == "pl"
    assert guess("내 일 출 발 합 니 다")[0] == "ko"
    assert guess("그럼 가자!\nWhere are you?")[0] == "mixed"
    assert guess("Спасибо, Alex!")[0] == "ru"
    assert guess("Napisałem do ciebie. support@you.com")[0] == "pl"
    assert guess("Переведи это на русский, Джон. OK?")[0] == "ru"


def test_weak_signals_do_not_rival_longer_context():
    assert guess("HELP!")[1] < guess("Can you help me?")[1]
    assert guess("hello hello hello") == guess("hello")
    assert guess("你好")[1] < guess("你好，請問圖書館在哪裡？")[1]
    assert guess("谢谢")[0] == "zh"
    assert guess("謝謝")[0] == "zh-Hant"
    assert guess("駅前")[0] == "ja"
    assert guess("駅前")[1] < guess("どこにいるの？")[1]
