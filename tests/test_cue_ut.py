import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.cue_ut import prepare, clean_translation, _split_by_ratio

SRC = """WEBVTT

00:00:19.660 --> 00:00:25.620
<c.spk1>mind, then we get much higher I can't</c>

00:00:25.620 --> 00:00:28.280
<c.spk1>deny, you came in time</c>

00:00:28.280 --> 00:00:31.140
<c.spk1>To set the night on fire.</c>

00:00:32.700 --> 00:00:37.260
<c.spk2>Close your eyes</c>
"""


def test_glue_and_markup_kept():
    p = prepare(SRC)
    assert p.texts == [
        "mind, then we get much higher I can't deny, you came in time To set the night on fire.",
        "Close your eyes",
    ]
    tr = ["Подумай, мы поднимемся намного выше, я не могу отрицать, ты пришел вовремя. Чтобы зажечь ночь.", "Закрой глаза"]
    out = p.render(tr, "ru")
    assert out.count("<c.spk1>") == 3
    assert out.count("</c>") == 4
    assert "<c.spk2>Закрой глаза</c>" in out


def test_no_glue_across_speakers_or_gap():
    p = prepare(SRC, glue=False)
    assert len(p.texts) == 4


def test_render_count_mismatch():
    p = prepare(SRC)
    try:
        p.render(["x"], "ru")
        assert False
    except ValueError:
        pass


def test_clean():
    assert clean_translation("Скажи , что хочешь .", "Say what you like", "ru") == "Скажи, что хочешь."
    assert clean_translation("- Тогда мы", "then we", "ru") == "Тогда мы"
    assert clean_translation("- Тогда мы", "- then we", "ru") == "- Тогда мы"
    assert clean_translation("Quoi ?", "What?", "fr") == "Quoi ?"


def test_split_ratio_words():
    parts = _split_by_ratio("один два три четыре пять шесть", [10, 10, 10])
    assert len(parts) == 3 and all(parts) and " ".join(parts) == "один два три четыре пять шесть"


def test_split_ratio_cjk():
    parts = _split_by_ratio("我不能否认你来得正是时候", [10, 10])
    assert len(parts) == 2 and "".join(parts) == "我不能否认你来得正是时候"


def test_empty_translation_keeps_source():
    p = prepare(SRC, glue=False)
    out = p.render([""] * len(p.texts), "ru")
    assert "Close your eyes" in out


def test_multiline_roundtrip():
    p = prepare(SRC, multiline=True)
    assert p.texts[0].count("\n") == 2 and "\n" not in p.texts[1]
    tr = ["Строка один\nстрока два\nстрока три.", "Закрой глаза"]
    out = p.render(tr, "ru")
    assert "<c.spk1>Строка один</c>" in out
    assert "<c.spk1>строка два</c>" in out
    assert "<c.spk1>строка три.</c>" in out


def test_multiline_count_mismatch_falls_back_to_ratio():
    p = prepare(SRC, multiline=True)
    out = p.render(["раз два три четыре пять шесть.", "Закрой глаза"], "ru")
    assert out.count("<c.spk1>") == 3 and "<c.spk2>Закрой глаза</c>" in out


def test_stray_quote_removed():
    assert clean_translation('"О, ты единственный, не так ли?', "Oh, you're the one", "ru") == "О, ты единственный, не так ли?"
    assert clean_translation('Он сказал "да"', "He said yes", "ru") == 'Он сказал "да"'
