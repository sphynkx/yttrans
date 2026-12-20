import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.cue_ut import prepare
from utils.markup_ut import protect, unprotect, split_markup
from utils.vtt_ut import extract_translatable_lines, inject_translated_lines, prepare_texts, restore_texts, translate_vtt


def roundtrip(src, fake):
    sent, ctx = protect(src)
    return sent, unprotect(fake(sent), ctx)


def test_split_markup():
    assert split_markup("<c.spk1>Hello</c>") == ("<c.spk1>", "Hello", "</c>")
    assert split_markup("  <b>Hi</b> ") == ("  <b>", "Hi", "</b> ")
    assert split_markup("C<sub>8</sub>") == ("", "C<sub>8</sub>", "")
    assert split_markup("x<sup>2</sup>") == ("", "x<sup>2</sup>", "")
    assert split_markup("<c.spk1>first line") == ("<c.spk1>", "first line", "")
    assert split_markup("last line</c>") == ("", "last line", "</c>")
    assert split_markup("<b>one</b> and <i>two</i>") == ("", "<b>one</b> and <i>two</i>", "")
    assert split_markup("<c.spk1><b>x</b></c>") == ("<c.spk1><b>", "x", "</b></c>")
    assert split_markup("<b>x</b>") == ("<b>", "x", "</b>")
    assert split_markup("plain") == ("", "plain", "")


def test_unicode_subscripts_survive_nfkc_translator():
    # a translator that normalises like NLLB: C₈ -> C8
    sent, out = roundtrip("The C₈-C₁₂ fraction and H₂O, x² + y³.", lambda t: "Фракция " + t.split("The ")[1])
    assert "₈" not in sent and "C8-C12" in sent
    assert "C₈-C₁₂" in out and "H₂O," in out and "x²" in out and "y³" in out


def test_tags_sub_sup_flattened_and_restored():
    src = "The C<sub>8</sub>-C<sub>12</sub> fraction, E=mc<sup>2</sup>."
    sent, out = roundtrip(src, lambda t: "Фракция C8-C12, E=mc2.")
    assert "<" not in sent
    assert out == "Фракция C<sub>8</sub>-C<sub>12</sub>, E=mc<sup>2</sup>."


def test_dash_variants_and_missing():
    sent, out = roundtrip("C₈-C₁₂ here", lambda t: "тут C8–C12")
    assert out == "тут C₈-C₁₂"
    sent, out = roundtrip("C₈ here", lambda t: "тут нет")
    assert out == "тут нет"


def test_same_flat_word_twice_in_order():
    sent, out = roundtrip("H₂O and H₂O", lambda t: "вода H2O и H2O")
    assert out == "вода H₂O и H₂O"


def test_inner_tags_kept_when_intact():
    src = "This is <b>very</b> <i>important</i>."
    sent, out = roundtrip(src, lambda t: "Это <b>очень</b> <i>важно</i>.")
    assert sent == src
    assert out == "Это <b>очень</b> <i>важно</i>."
    # reorder is fine
    sent, out = roundtrip(src, lambda t: "<i>Важно</i>: это <b>очень</b>.")
    assert out == "<i>Важно</i>: это <b>очень</b>."


def test_inner_tags_broken_by_translator_are_removed():
    src = "This is <b>very</b> important."
    for bad in ("Это < b >очень< /b > важно.", "Это <b>очень важно.", "Это очень важно.", "Это <b>очень</i> важно."):
        sent, out = roundtrip(src, lambda t, bad=bad: bad)
        assert "<" not in out, out


def test_link_survives_or_is_removed():
    src = 'See <a href="https://x.org/a b?c=1">the site</a> now'
    sent, out = roundtrip(src, lambda t: 'Смотри <a href="https://x.org/a b?c=1">сайт</a> сейчас')
    assert out == 'Смотри <a href="https://x.org/a b?c=1">сайт</a> сейчас'
    sent, out = roundtrip(src, lambda t: 'Смотри <a href="https://x.org/a">сайт</a> сейчас')
    assert out == "Смотри сайт сейчас"


def test_emoji_ends_and_middle():
    sent, out = roundtrip("🔥 Hello world 🚀", lambda t: "Привет мир")
    assert sent == "Hello world" and out == "🔥 Привет мир 🚀"
    sent, out = roundtrip("Hello 🔥 world", lambda t: "Привет мир")
    assert out == "Привет мир 🔥"
    sent, out = roundtrip("Hello 🔥 world", lambda t: "Привет 🔥 мир")
    assert out == "Привет 🔥 мир"
    sent, out = roundtrip("👍🏽 ok ❤️", lambda t: "хорошо")
    assert out == "👍🏽 хорошо ❤️"
    # only an emoji: nothing is cut
    sent, out = roundtrip("🔥", lambda t: t)
    assert out == "🔥"


def test_plain_text_untouched():
    sent, ctx = protect("Just plain text, 5 > 3 and a < b.")
    assert ctx is None and sent == "Just plain text, 5 > 3 and a < b."
    assert unprotect("Привет", None) == "Привет"


def test_classic_path_vtt():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<c.spk1>The C₈ part <b>now</b></c>\n"
    base, idxs, texts = extract_translatable_lines(vtt)
    idxs, texts, wr = prepare_texts(idxs, texts)
    assert texts == ["The C₈ part <b>now</b>"]
    sent, ctxs = [], []
    for t in texts:
        s, c = protect(t)
        sent.append(s)
        ctxs.append(c)
    tr = [unprotect("Часть C8 <b>сейчас</b>", ctxs[0])]
    out = inject_translated_lines(base, idxs, restore_texts(tr, wr))
    assert "<c.spk1>Часть C₈ <b>сейчас</b></c>" in out


def test_line_by_line_fallback():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nThe C₈-C₁₂ range\n"
    out = translate_vtt(vtt, lambda t: "Диапазон " + t.split()[1])
    assert "Диапазон C₈-C₁₂" in out


def test_plan_path_no_glue_over_markup():
    vtt = (
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nthe C<sub>8</sub> and\n\n"
        "00:00:02.100 --> 00:00:03.000\nthe rest of it\n"
    )
    p = prepare(vtt)
    assert len(p.texts) == 2
    assert p.texts[0] == "the C<sub>8</sub> and"
    sent, ctxs = [], []
    for t in p.texts:
        s, c = protect(t)
        sent.append(s)
        ctxs.append(c)
    tr = ["и C8 и", "остальное"]
    res = p.render([unprotect(x, c) for x, c in zip(tr, ctxs)], "ru")
    assert "и C<sub>8</sub> и" in res


def test_font_span_style_tags_roundtrip():
    src = 'Heat <font color="red" size="5">H₂O</font> and <span style="background:#222;color:#ff0" title="t">C<sub>8</sub></span> ok'
    sent, ctx = protect(src)
    assert "₂" not in sent and "<sub>" not in sent
    assert '<font color="red" size="5">' in sent and "H2O" in sent
    tr = 'Нагрев <font color="red" size="5">H2O</font> и <span style="background:#222;color:#ff0" title="t">C8</span> ок'
    assert unprotect(tr, ctx) == (
        'Нагрев <font color="red" size="5">H₂O</font> и <span style="background:#222;color:#ff0" title="t">C<sub>8</sub></span> ок'
    )
    broken = 'Нагрев <font color=red>H2O</font> и C8 ок'
    out = unprotect(broken, ctx)
    assert "<font" not in out and "<span" not in out and "H₂O" in out and "C<sub>8</sub>" in out


def test_dropped_tags_are_restored_by_piecewise_translation():
    from utils.markup_ut import protect_texts, unprotect_texts
    src = "Значит, поскольку наш семинар называется <b>«В поисках следов»</b>, мы начнём."
    sent, ctxs = protect_texts([src])
    assert sent == [src]
    # the model returns the sentence without tags
    first = ["So, since our seminar is called \"In Search of Traces\", we will begin."]
    table = {
        "Значит, поскольку наш семинар называется": "So, since our seminar is called",
        "«В поисках следов»": "\"In Search of Traces\".",
        ", мы начнём.": ", we will begin.",
    }
    out = unprotect_texts(first, ctxs, lambda ps: [table[p] for p in ps])
    assert out == ['So, since our seminar is called <b>"In Search of Traces"</b>, we will begin.']
    # no retranslation possible -> plain text, never broken tags
    out = unprotect_texts(first, ctxs)
    assert "<" not in out[0]
    # retranslation that fails -> plain text
    def boom(ps):
        raise RuntimeError("x")
    assert "<" not in unprotect_texts(first, ctxs, boom)[0]
    # tags kept by the model: nothing is retranslated
    ok = ['So, <b>"X"</b>, we begin.']
    src2 = "Значит, <b>«Х»</b>, мы начнём."
    s2, c2 = protect_texts([src2])
    called = []
    assert unprotect_texts(ok, c2, lambda ps: called.append(ps) or ps) == ok and not called


def test_piece_lowercase_and_no_full_stop():
    from utils.markup_ut import protect_texts, unprotect_texts
    s, c = protect_texts(["наш <b>семинар</b> начался"])
    tab = {"наш": "Our", "семинар": "Seminar.", "начался": "Started"}
    out = unprotect_texts(["Our seminar started"], c, lambda ps: [tab[p] for p in ps])
    assert out == ["Our <b>seminar</b> started"] or out == ["our <b>seminar</b> started"]
    assert "Seminar" not in out[0] and ".<" not in out[0]
