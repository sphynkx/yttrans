"""
Cue markup that must survive machine translation.

Supported in cue text (the yurtube player renders them): <b> <i> <u> <s> <sub> <sup> <a href="...">,
plus WebVTT <c.class> and <v Name>. Unicode sub/superscripts (C₈, x²) and emoji are protected too.

Translation models know nothing about this: NLLB normalises "C₈" to "C8", drops or moves tags and
sometimes drops emoji. So the text is prepared before translation and repaired after it:

  split_markup  - cuts the tags at the very ends of a line (they wrap the whole line, or continue on
                  the neighbouring line of a multi-line cue). A tag that is paired with another tag
                  inside the line is not touched here (this is why "C<sub>8</sub>" stays whole).
  protect       - for the text that goes to the translator:
                    * leading/trailing emoji are taken off,
                    * words with <sub>/<sup> or Unicode sub/superscripts are flattened to plain ASCII
                      ("C<sub>8</sub>-C<sub>12</sub>" and "C₈-C₁₂" -> "C8-C12"),
                    * other inner tags (<b>..</b>) stay in the text.
  unprotect     - for the translated text:
                    * the flat words are found again (in order) and replaced by the original markup,
                    * inner tags are kept only if they came back intact (same tags, properly nested);
                      otherwise the tags of this line are removed (plain text, but never broken HTML),
                    * emoji that were lost in the middle of the text are appended to its end,
                    * the leading/trailing emoji are put back.
Everything degrades to "plain translated text"; nothing here can raise on odd input.
"""

import re
import unicodedata
from collections import Counter

TAG_RE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9]*)((?:\.[^\s<>.]+)*)(?:\s+[^<>]*)?>")
_LOOSE_TAG_RE = re.compile(r"<\s*/?\s*[A-Za-z][A-Za-z0-9]*(?:\.[^\s<>.]+)*(?:\s[^<>]*)?>")
_SUBSUP_TAG_RE = re.compile(r"</?su[bp]\s*>", re.I)

_EMO = (
    "[\U0001F300-\U0001FAFF\U0001F000-\U0001F2FF\U0001F1E6-\U0001F1FF"
    "\u2600-\u27BF\u2B50\u2B55\u2B1B\u2B1C\u2934\u2935\u231A\u231B\u23E9-\u23F3\u23F8-\u23FA\u2705\u2728]"
)
_EMO_RUN = f"(?:{_EMO}[\uFE0F\u200D\U0001F3FB-\U0001F3FF]*(?:\u200D{_EMO}[\uFE0F\U0001F3FB-\U0001F3FF]*)*)"
_EMO_RUN_RE = re.compile(_EMO_RUN)
_EMO_LEAD_RE = re.compile(rf"^\s*(?:{_EMO_RUN}\s*)+")
_EMO_TRAIL_RE = re.compile(rf"(?:\s*{_EMO_RUN})+\s*$")

_PUNCT = r"""[.,;:!?()\[\]{}"'«»“”„‘’…]"""
_TOKEN_RE = re.compile(r"(?:<[^<>]*>|\S)+")
_EDGE_TAG = r"<(?!/?su[bp]\b)[^<>]*>"
_EDGE_RE = re.compile(rf"^((?:{_EDGE_TAG}|{_PUNCT})*)(.*?)((?:{_EDGE_TAG}|{_PUNCT})*)$", re.S)
_DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2212"


# ---------------------------------------------------------------- tags

def _pair_tags(tags):
    """tags: list of regex matches. Returns {index: partner_index} for tags that have a partner."""
    partner = {}
    stack = []
    for i, m in enumerate(tags):
        name = m.group(2).lower()
        if m.group(1) != "/":
            stack.append((name, i))
            continue
        for k in range(len(stack) - 1, -1, -1):
            if stack[k][0] == name:
                j = stack[k][1]
                partner[i] = j
                partner[j] = i
                del stack[k:]
                break
    return partner


def has_markup(text):
    s = text or ""
    return "<" in s or any(_is_script_char(ch) for ch in s) or bool(_EMO_RUN_RE.search(s))


def split_markup(text):
    """
    "<c.spk1>Hello</c>" -> ("<c.spk1>", "Hello", "</c>").  "C<sub>8</sub>" -> ("", "C<sub>8</sub>", "").
    Surrounding whitespace goes to pre/suf. Only tags at the very ends are cut, and only those that are
    unpaired within the line (a multi-line cue continues on another line) or paired with each other
    across the whole line.
    """
    s = text or ""
    tags = list(TAG_RE.finditer(s))
    if not tags:
        lead = len(s) - len(s.lstrip())
        trail = len(s) - len(s.rstrip())
        if lead == len(s):
            return s, "", ""
        return s[:lead], s[lead : len(s) - trail], s[len(s) - trail :]

    partner = _pair_tags(tags)

    # runs of tags at the start and at the end (only whitespace between them)
    L = []
    pos = 0
    for i, m in enumerate(tags):
        if s[pos : m.start()].strip() == "":
            L.append(i)
            pos = m.end()
        else:
            break
    if len(L) == len(tags) and s[pos:].strip() == "":
        return s, "", ""  # nothing but tags
    R = []
    pos = len(s)
    for i in range(len(tags) - 1, len(L) - 1, -1):
        m = tags[i]
        if s[m.end() : pos].strip() == "":
            R.append(i)
            pos = m.start()
        else:
            break
    R.reverse()

    p, q = len(L), len(R)
    changed = True
    while changed:
        changed = False
        rset = set(R[len(R) - q :]) if q else set()
        np_ = 0
        for k in range(p):
            i = L[k]
            j = partner.get(i)
            if j is None or (tags[i].group(1) != "/" and j in rset):
                np_ = k + 1
            else:
                break
        lset = set(L[:np_])
        nq = 0
        for k in range(q):
            i = R[len(R) - 1 - k]
            j = partner.get(i)
            if j is None or (tags[i].group(1) == "/" and j in lset):
                nq = k + 1
            else:
                break
        if np_ != p or nq != q:
            p, q = np_, nq
            changed = True

    pre_end = tags[L[p - 1]].end() if p else 0
    suf_start = tags[R[len(R) - q]].start() if q else len(s)
    while pre_end < len(s) and s[pre_end].isspace() and pre_end < suf_start:
        pre_end += 1
    while suf_start > pre_end and s[suf_start - 1].isspace():
        suf_start -= 1
    return s[:pre_end], s[pre_end:suf_start], s[suf_start:]


def _tags_ok(source_tags, text):
    """True if `text` has exactly the tags of the source and they are properly nested."""
    found = list(TAG_RE.finditer(text))
    if Counter(m.group(0) for m in found) != Counter(source_tags):
        return False
    stack = []
    for m in found:
        name = m.group(2).lower()
        if m.group(1) != "/":
            stack.append(name)
        else:
            if not stack or stack[-1] != name:
                return False
            stack.pop()
    return not stack


# ---------------------------------------------------------------- unicode sub/superscripts

def _is_script_char(ch):
    if ord(ch) < 0xB2:
        return False
    d = unicodedata.decomposition(ch)
    return d.startswith("<sub>") or d.startswith("<super>")


def _flatten(core):
    """Plain ASCII form of a word with sub/superscripts. None if the word has other tags."""
    t = _SUBSUP_TAG_RE.sub("", core)
    t = "".join(unicodedata.normalize("NFKC", ch) if _is_script_char(ch) else ch for ch in t)
    if "<" in t and TAG_RE.search(t):
        return None
    return t


def _atom_re(flat):
    parts = []
    for ch in flat:
        parts.append(f"[{_DASHES}]" if ch in _DASHES else re.escape(ch))
    return re.compile(r"(?<![\w])" + "".join(parts) + r"(?![\w])")


# ---------------------------------------------------------------- protect / unprotect

def protect(text):
    """Returns (text_for_translator, ctx). ctx is None when nothing was changed."""
    s = text or ""
    if not has_markup(s):
        return s, None

    ctx = {"atoms": [], "tags": [], "emo_pre": "", "emo_suf": "", "emo_mid": []}

    # leading / trailing emoji
    m = _EMO_LEAD_RE.match(s)
    if m and s[m.end():].strip():
        ctx["emo_pre"] = m.group(0)
        s = s[m.end():]
    m = _EMO_TRAIL_RE.search(s)
    if m and s[: m.start()].strip():
        ctx["emo_suf"] = m.group(0)
        s = s[: m.start()]

    # words with sub/superscripts -> flat ASCII
    out = []
    pos = 0
    for tm in _TOKEN_RE.finditer(s):
        tok = tm.group(0)
        em = _EDGE_RE.match(tok)
        lead, core, trail = em.group(1), em.group(2), em.group(3)
        if not core:
            continue
        if not (_SUBSUP_TAG_RE.search(core) or any(_is_script_char(c) for c in core)):
            continue
        flat = _flatten(core)
        if not flat or flat == core:
            continue
        ctx["atoms"].append((core, flat))
        out.append(s[pos : tm.start()])
        out.append(lead + flat + trail)
        pos = tm.end()
    out.append(s[pos:])
    s = "".join(out)

    # sub/sup tags that are not part of a recognised word: drop them (never send half a markup)
    s = _SUBSUP_TAG_RE.sub("", s)

    ctx["tags"] = [m.group(0) for m in TAG_RE.finditer(s)]
    ctx["sent"] = s
    ctx["emo_mid"] = _EMO_RUN_RE.findall(s)

    if not (ctx["atoms"] or ctx["tags"] or ctx["emo_pre"] or ctx["emo_suf"] or ctx["emo_mid"]):
        return text, None
    return s, ctx


def unprotect(translated, ctx):
    t = translated if translated is not None else ""
    if not ctx:
        return t

    try:
        if ctx["tags"] and not _tags_ok(ctx["tags"], t):
            t = _LOOSE_TAG_RE.sub("", t)
            t = re.sub(r"[ \t]{2,}", " ", t)

        if ctx["emo_mid"]:
            have = Counter(_EMO_RUN_RE.findall(t))
            need = Counter(ctx["emo_mid"])
            lost = []
            for e, n in need.items():
                lost.extend([e] * max(0, n - have.get(e, 0)))
            if lost:
                t = t.rstrip() + " " + "".join(lost)

        cursor = 0
        for core, flat in ctx["atoms"]:
            m = _atom_re(flat).search(t, cursor)
            if not m:
                continue
            t = t[: m.start()] + core + t[m.end():]
            cursor = m.start() + len(core)

        t = ctx["emo_pre"] + t + ctx["emo_suf"]
    except Exception:
        return translated if translated is not None else ""
    return t


def protect_texts(texts):
    sent = []
    ctxs = []
    for x in texts or []:
        s, c = protect(x)
        sent.append(s)
        ctxs.append(c)
    return sent, ctxs


_TERMINAL = ".!?\u2026"


def _split_pieces(sent):
    """'A <b>B</b>,' -> [('t','A '), ('g','<b>'), ('t','B'), ('g','</b>'), ('t',',')]"""
    out = []
    pos = 0
    for m in TAG_RE.finditer(sent):
        if m.start() > pos:
            out.append(("t", sent[pos : m.start()]))
        out.append(("g", m.group(0)))
        pos = m.end()
    if pos < len(sent):
        out.append(("t", sent[pos:]))
    return out


def _tidy_piece(src_core, tr):
    """A fragment translated on its own: no capital letter / full stop that it does not have in the source."""
    t = (tr or "").strip()
    if not t:
        return src_core
    first = next((c for c in src_core if c.isalpha()), "")
    if first and first.islower() and t[0].isupper() and (len(t) == 1 or t[1].islower()):
        t = t[0].lower() + t[1:]
    if t.endswith(".") and src_core.rstrip()[-1:] not in _TERMINAL:
        t = t[:-1]
    return t


def _needs_pieces(t, ctx):
    return bool(ctx and ctx.get("tags") and ctx.get("sent") and not _tags_ok(ctx["tags"], t))


def unprotect_texts(translated, ctxs, retranslate=None):
    """
    retranslate(list_of_str) -> list_of_str (optional): used for lines whose inline tags the translator did not
    return intact (NLLB usually drops them). Such a line is cut at its tags, the text pieces are translated
    separately and put back between the original tags: slightly less fluent, but the markup stays in its place.
    """
    if len(translated) != len(ctxs):
        return translated
    res = list(translated)
    if retranslate is not None:
        try:
            todo = []
            flat = []
            for i, (t, c) in enumerate(zip(res, ctxs)):
                if not _needs_pieces(t, c):
                    continue
                pieces = _split_pieces(c["sent"])
                pos = set()
                for k, (kind, txt) in enumerate(pieces):
                    if kind == "t" and re.search(r"\w", txt):
                        pos.add(k)
                        flat.append(txt.strip())
                if pos:
                    todo.append((i, pieces, pos))
            if flat:
                tr = retranslate(flat)
                if len(tr) == len(flat):
                    n = 0
                    for i, pieces, pos in todo:
                        out = []
                        for k, (kind, txt) in enumerate(pieces):
                            if k in pos:
                                lead = txt[: len(txt) - len(txt.lstrip())]
                                trail = txt[len(txt.rstrip()) :]
                                out.append(lead + _tidy_piece(txt.strip(), tr[n]) + trail)
                                n += 1
                            else:
                                out.append(txt)
                        res[i] = "".join(out)
        except Exception:
            res = list(translated)
    return [unprotect(t, c) for t, c in zip(res, ctxs)]
