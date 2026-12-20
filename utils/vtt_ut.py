import re
import uuid

from utils.markup_ut import protect, split_markup, unprotect, unprotect_texts


def is_timestamp_line(line):
    return "-->" in line


# Cue text may be wrapped in WebVTT class/voice spans, e.g. speaker colouring from ytcms:
#   <c.spk1>Hello there.</c>      or a multi-line cue: first line starts with <c.spk1>, last line ends with </c>
#   <v Name>Hello</v>
# Translators must not see these tags (they get translated, moved or dropped), so the wrappers
# are cut off before translation and put back around the translated text.
_WRAP_OPEN_RE = re.compile(r"^(\s*(?:<c(?:\.[^\s>]*)*>|<v(?:\.[^\s>]*)*\s[^>]*>)+)")
_WRAP_CLOSE_RE = re.compile(r"((?:</c>|</v>)+\s*)$")


def split_wrappers(text):
    """
    "<c.spk1>Hello</c>" -> ("<c.spk1>", "Hello", "</c>").  Text without wrappers -> ("", text, "").
    Tags paired inside the line (C<sub>8</sub>) are not wrappers: see utils/markup_ut.py.
    """
    return split_markup(text)


def prepare_texts(idxs, texts):
    """
    Cut the wrappers off every translatable line.
    Returns (idxs2, texts2, wrappers2). A line that is only wrappers/whitespace is not sent to the
    translator at all (it stays in the source lines as is), so idxs2/texts2 may be shorter than the input.
    """
    idxs2 = []
    texts2 = []
    wrappers2 = []
    for i, t in zip(idxs or [], texts or []):
        pre, inner, suf = split_wrappers(t)
        if inner.strip() == "":
            continue
        idxs2.append(i)
        texts2.append(inner)
        wrappers2.append((pre, suf))
    return idxs2, texts2, wrappers2


def restore_texts(translated_texts, wrappers):
    if len(translated_texts) != len(wrappers):
        raise ValueError(f"translated lines count mismatch: {len(translated_texts)} != {len(wrappers)}")
    return [f"{pre}{t}{suf}" for t, (pre, suf) in zip(translated_texts, wrappers)]


def extract_translatable_lines(src_vtt):
    if src_vtt is None:
        return [], [], []

    lines = src_vtt.splitlines()
    idxs = []
    texts = []

    for i, raw in enumerate(lines):
        s = raw.strip()

        if s == "" or is_timestamp_line(s) or s == "WEBVTT" or s.startswith("NOTE"):
            continue

        if s.isdigit():
            continue

        idxs.append(i)
        texts.append(raw)

    return lines, idxs, texts


def inject_translated_lines(lines, idxs, translated_texts):
    if len(idxs) != len(translated_texts):
        raise ValueError(f"translated lines count mismatch: {len(translated_texts)} != {len(idxs)}")

    out = list(lines)
    for i, t in zip(idxs, translated_texts):
        out[i] = t

    return "\n".join(out)


# Use rare unicode brackets to make delimiter less likely to be changed by MT models.
# Marker itself is also structured to avoid underscores/words that can be normalized.
def _make_delimiter(token: str) -> str:
    # Keep delimiter on its own lines, but marker itself is a single atomic-looking chunk.
    return f"\n⟦YTTRANS:{token}⟧\n"


def _pick_unique_token(texts):
    token = uuid.uuid4().hex[:12]
    hay = "\n".join(texts or [])
    while f"YTTRANS:{token}" in hay:
        token = uuid.uuid4().hex[:12]
    return token


_SENT_BOUNDARY_RE = re.compile(r"(.+?[\.!?…]+)(\s+|$)", flags=re.DOTALL)


def _split_hard_with_space_preference(text: str, max_len: int):
    """
    Always returns chunks <= max_len.
    Prefer splitting on whitespace if possible.
    """
    if max_len <= 0:
        return [text]
    if len(text) <= max_len:
        return [text]

    out = []
    pos = 0
    n = len(text)
    while pos < n:
        end = min(n, pos + max_len)
        window = text[pos:end]

        # prefer last whitespace to avoid breaking words
        cut = window.rfind(" ")
        if cut <= 0:
            cut = len(window)

        out.append(text[pos : pos + cut])
        pos += cut

        # skip leading spaces in next chunk
        while pos < n and text[pos] == " ":
            pos += 1

    return out


def _split_large_text(text: str, max_len: int):
    """
    Split text into chunks <= max_len trying:
      1) sentence boundaries
      2) whitespace
      3) hard cut
    """
    if max_len <= 0:
        return [text]
    if len(text) <= max_len:
        return [text]

    chunks = []
    pos = 0
    n = len(text)

    while pos < n:
        end = min(n, pos + max_len)
        window = text[pos:end]

        # 1) try last sentence boundary within window
        last_end = None
        for m in _SENT_BOUNDARY_RE.finditer(window):
            last_end = m.end()

        if last_end and last_end > 0:
            cut = last_end
            chunks.append(text[pos : pos + cut])
            pos += cut
            continue

        # 2) fallback: split by whitespace preference
        ws_chunks = _split_hard_with_space_preference(text[pos:], max_len)
        chunks.extend(ws_chunks)
        break

    # final safety: ensure all <= max_len
    safe = []
    for ch in chunks:
        if len(ch) <= max_len:
            safe.append(ch)
        else:
            safe.extend(_split_hard_with_space_preference(ch, max_len))

    return safe


def _split_by_delim_token(translated_text: str, token: str):
    # Try strict match first (best case).
    marker = f"⟦YTTRANS:{token}⟧"
    if marker in translated_text:
        pieces = translated_text.split(marker)
    else:
        # Fallback: allow some whitespace around marker and tolerate rare bracket normalization.
        # We still keep it strict enough to avoid accidental splits.
        pat = re.compile(
            rf"\s*[⟦\[\(]YTTRANS:{re.escape(token)}[⟧\]\)]\s*",
            flags=re.MULTILINE,
        )
        pieces = pat.split(translated_text)

    # cleanup: strip only surrounding newlines/spaces introduced by delimiter lines
    out = []
    for p in pieces:
        if p is None:
            continue
        # remove only one leading/trailing newline possibly introduced by delimiter placement
        out.append(p.strip("\n"))
    # remove potential empty head/tail
    if out and out[0] == "":
        out = out[1:]
    if out and out[-1] == "":
        out = out[:-1]
    return out


def batch_translate_texts(texts, translate_text_fn, max_total_chars=4500):
    if not texts:
        return []

    token = _pick_unique_token(texts)
    delim = _make_delimiter(token)

    joined = delim.join(texts)
    chunks = _split_large_text(joined, max_total_chars)

    translated_joined = ""
    for ch in chunks:
        translated_joined += translate_text_fn(ch)

    pieces = _split_by_delim_token(translated_joined, token)
    if len(pieces) != len(texts):
        raise ValueError(
            "delimiter split mismatch after translation: "
            f"got {len(pieces)} pieces expected {len(texts)}. "
            "Likely translator modified delimiter."
        )

    return pieces


def translate_vtt(src_vtt, translate_line_fn):
    if src_vtt is None:
        return ""

    lines = src_vtt.splitlines()
    out = []
    for line in lines:
        raw = line
        s = line.strip()

        if s == "" or is_timestamp_line(s) or s == "WEBVTT" or s.startswith("NOTE"):
            out.append(raw)
            continue

        if s.isdigit():
            out.append(raw)
            continue

        pre, inner, suf = split_wrappers(raw)
        if inner.strip() == "":
            out.append(raw)
            continue
        sent, ctx = protect(inner)
        tr = translate_line_fn(sent)
        if ctx and ctx.get("tags"):
            tr = unprotect_texts([tr], [ctx], lambda pieces: [translate_line_fn(x) for x in pieces])[0]
        else:
            tr = unprotect(tr, ctx)
        out.append(f"{pre}{tr}{suf}")

    return "\n".join(out) + ("\n" if src_vtt.endswith("\n") else "")