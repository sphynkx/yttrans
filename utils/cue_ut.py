"""
Cue-aware preparation of WebVTT text for translation.

Why: speech recognition often cuts one sentence into several cues
("Don't" / "mind, then we get much higher" / "deny, you came in time").
Translating such fragments one by one gives broken sentences. Here:

  1. Speaker/markup wrappers (<c.spk1>...</c>) are cut off before translation and put back after it,
     so models never see (and never damage) the markup.
  2. Neighbouring cues of one speaker that obviously continue each other are glued into one
     text, translated as a whole, and the translation is split back into the same number of cues
     (proportionally to the source length, preferring punctuation as the cut place).
  3. Typical model artefacts are cleaned: spaces before punctuation, invented leading dashes.

Everything is switchable (see config/app_cfg.py: YTTRANS_GLUE_*, YTTRANS_CLEAN_ENABLED).
The plan object works with any provider: it only produces a list of strings to translate
and puts the translated list back into VTT.
"""

import re

from utils.markup_ut import has_markup, split_markup

_TS_RE = re.compile(
    r"^\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
)
_WRAP_RE = re.compile(r"^(\s*(?:<[^>]*>)*\s*)(.*?)(\s*(?:</[^>]*>)*\s*)$", re.S)
_TERMINAL_RE = re.compile(r"[.!?…。！？][\"'»”’)\]]*$")
_DASH_RE = re.compile(r"^[-–—]\s+")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?…»)\]])")
_SPACE_AFTER_OPEN_RE = re.compile(r"([«(\[])\s+")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_SOFT_BREAK_RE = re.compile(r"[,;:.!?…]$")

# Languages where a space before ? ! : ; is correct typography: do not touch them.
_KEEP_SPACE_BEFORE_PUNCT = ("fr", "fra", "fr-")


def _ts_to_sec(h, m, s, ms):
    ms = (ms + "000")[:3]
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_ts_line(line):
    m = _TS_RE.match(line or "")
    if not m:
        return None
    a = _ts_to_sec(m.group(1), m.group(2), m.group(3), m.group(4))
    b = _ts_to_sec(m.group(5), m.group(6), m.group(7), m.group(8))
    return a, b


def split_wrapper(raw):
    """'<c.spk1>Hello</c>' -> ('<c.spk1>', 'Hello', '</c>'). Inner markup (C<sub>8</sub>) stays in the core."""
    return split_markup(raw or "")


def _is_terminal(core):
    return bool(_TERMINAL_RE.search((core or "").strip()))


class _Unit:
    """One text line of one cue."""

    __slots__ = ("line_idx", "prefix", "core", "suffix", "start", "end", "single", "had_dash")

    def __init__(self, line_idx, prefix, core, suffix, start, end, single):
        self.line_idx = line_idx
        self.prefix = prefix
        self.core = core
        self.suffix = suffix
        self.start = start
        self.end = end
        self.single = single  # the only text line of its cue (may be glued)
        self.had_dash = bool(_DASH_RE.match(core or ""))


def _split_by_ratio(text, weights):
    """
    Split translated text into len(weights) parts, proportionally to weights.
    Cuts at word borders; prefers a nearby punctuation mark.
    """
    n = len(weights)
    text = (text or "").strip()
    if n <= 1:
        return [text]

    words = text.split()
    total_w = float(sum(max(1, w) for w in weights))

    # no spaces (CJK etc.): split by characters
    if len(words) < n and len(text) >= n and " " not in text:
        chars = list(text)
        bounds = []
        acc = 0.0
        for w in weights[:-1]:
            acc += max(1, w)
            bounds.append(int(round(acc / total_w * len(chars))))
        parts = []
        prev = 0
        for b in bounds + [len(chars)]:
            b = max(prev, min(b, len(chars)))
            parts.append("".join(chars[prev:b]))
            prev = b
        return parts

    W = len(words)
    cuts = []
    acc = 0.0
    prev = 0
    for k, w in enumerate(weights[:-1]):
        acc += max(1, w)
        ideal = int(round(acc / total_w * W))
        # keep at least one word per part when possible
        lo = prev + 1 if W - prev >= (n - k) else prev
        hi = W - (n - k - 1) if W >= n else W
        ideal = max(lo, min(ideal, hi))

        best = ideal
        if ideal < W:
            # look +-2 words around for a punctuation break
            for d in (0, -1, 1, -2, 2):
                c = ideal + d
                if c < lo or c > hi or c <= 0 or c > W:
                    continue
                if _SOFT_BREAK_RE.search(words[c - 1]):
                    best = c
                    break
        cuts.append(best)
        prev = best

    parts = []
    start = 0
    for c in cuts + [W]:
        parts.append(" ".join(words[start:c]))
        start = c
    return parts


def clean_translation(text, src_core, tgt_lang):
    t = (text or "").strip()
    if not t:
        return t
    # models like to invent a dialogue dash
    if _DASH_RE.match(t) and not _DASH_RE.match(src_core or ""):
        t = _DASH_RE.sub("", t, count=1)
    # an unpaired quote that the source does not have is a model artefact
    for q in ('"', "«", "»", "“", "”"):
        if q not in (src_core or "") and t.count(q) == 1 and (t.startswith(q) or t.endswith(q)):
            t = t.strip(q).strip()
    tl = (tgt_lang or "").lower()
    if not any(tl == k or tl.startswith(k) for k in _KEEP_SPACE_BEFORE_PUNCT):
        t = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", t)
    t = _SPACE_AFTER_OPEN_RE.sub(r"\1", t)
    t = _MULTI_SPACE_RE.sub(" ", t)
    return t.strip()


class Plan:
    """Result of prepare(): what to translate and how to put it back."""

    def __init__(self, lines, units, groups, clean, multiline=False):
        self.multiline = multiline  # glued cues are sent as separate lines of one text
        self.lines = lines
        self.units = units
        self.groups = groups  # list of list[int] (indexes into units)
        self.clean = clean

    @property
    def texts(self):
        out = []
        for g in self.groups:
            sep = "\n" if (self.multiline and len(g) > 1) else " "
            out.append(sep.join(self.units[i].core.strip() for i in g).strip())
        return out

    def render(self, translated, tgt_lang=""):
        if len(translated) != len(self.groups):
            raise ValueError(f"translated count mismatch: {len(translated)} != {len(self.groups)}")

        out = list(self.lines)
        for g, tr in zip(self.groups, translated):
            units = [self.units[i] for i in g]
            src_join = " ".join(u.core.strip() for u in units)
            tr = tr if tr is not None else ""

            parts = None
            if self.multiline and len(units) > 1:
                # the translator was asked to keep the line breaks: use them if the count matches
                tr_lines = [x.strip() for x in tr.split("\n") if x.strip()]
                if len(tr_lines) == len(units):
                    parts = [clean_translation(x, u.core, tgt_lang) if self.clean else x for x, u in zip(tr_lines, units)]
                else:
                    tr = " ".join(tr_lines)

            if parts is None:
                if self.clean:
                    tr = clean_translation(tr, src_join, tgt_lang)
                if not tr.strip():
                    # model returned nothing: keep the source rather than leave a hole
                    tr = src_join
                if len(units) == 1:
                    parts = [tr]
                else:
                    parts = _split_by_ratio(tr, [len(u.core.strip()) for u in units])

            for u, part in zip(units, parts):
                out[u.line_idx] = f"{u.prefix}{part}{u.suffix}"
        return "\n".join(out)


def prepare(src_vtt, glue=True, clean=True, max_gap=0.7, max_chars=240, max_cues=3, multiline=False):
    """
    Build a translation Plan for a WebVTT text.
    clean=False: no markup stripping (the whole line goes to the translator as it is).
    multiline=True: a glued group is sent as several lines of one text (for LLM translators that keep
    line breaks); the translation is cut back by those line breaks instead of by proportion.
    """
    lines = (src_vtt or "").splitlines()
    units = []

    i = 0
    n = len(lines)
    while i < n:
        if not lines[i].strip():
            i += 1
            continue
        # one block: up to the next empty line
        j = i
        while j < n and lines[j].strip():
            j += 1
        block = list(range(i, j))
        ts_pos = None
        for k in block:
            if "-->" in lines[k]:
                ts_pos = k
                break
        if ts_pos is not None:
            ts = parse_ts_line(lines[ts_pos]) or (0.0, 0.0)
            text_idx = [k for k in block if k > ts_pos]
            for k in text_idx:
                raw = lines[k]
                if clean:
                    prefix, core, suffix = split_wrapper(raw)
                else:
                    prefix, core, suffix = "", raw, ""
                units.append(_Unit(k, prefix, core, suffix, ts[0], ts[1], len(text_idx) == 1))
        i = j

    # drop units without anything to translate (markup only)
    units = [u for u in units if u.core.strip()]

    groups = []
    cur = []
    for idx, u in enumerate(units):
        if not cur:
            cur = [idx]
            continue
        prev = units[cur[-1]]
        ok = (
            glue
            and u.single
            and prev.single
            and not has_markup(u.core)
            and not has_markup(prev.core)
            and u.prefix == prev.prefix
            and not _is_terminal(prev.core)
            and (u.start - prev.end) <= max_gap
            and (u.start - prev.end) >= -0.05
            and len(cur) < max_cues
            and sum(len(units[x].core) for x in cur) + len(u.core) + 1 <= max_chars
        )
        if ok:
            cur.append(idx)
        else:
            groups.append(cur)
            cur = [idx]
    if cur:
        groups.append(cur)

    return Plan(lines, units, groups, clean, multiline)
