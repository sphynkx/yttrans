import json
import logging
import urllib.error
import urllib.request

log = logging.getLogger("yttrans.llamacpp")

# Language list offered to clients (ISO 639-1) -> English name used in the prompt.
_LANGS = {
    "af": "Afrikaans", "ar": "Arabic", "az": "Azerbaijani", "be": "Belarusian", "bg": "Bulgarian",
    "bn": "Bengali", "bs": "Bosnian", "ca": "Catalan", "cs": "Czech", "cy": "Welsh", "da": "Danish",
    "de": "German", "el": "Greek", "en": "English", "es": "Spanish", "et": "Estonian", "eu": "Basque",
    "fa": "Persian", "fi": "Finnish", "fr": "French", "ga": "Irish", "gl": "Galician", "he": "Hebrew",
    "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian", "hy": "Armenian", "id": "Indonesian",
    "is": "Icelandic", "it": "Italian", "ja": "Japanese", "ka": "Georgian", "kk": "Kazakh",
    "ko": "Korean", "lt": "Lithuanian", "lv": "Latvian", "mk": "Macedonian", "ms": "Malay",
    "mt": "Maltese", "nl": "Dutch", "no": "Norwegian", "pl": "Polish", "pt": "Portuguese",
    "ro": "Romanian", "ru": "Russian", "sk": "Slovak", "sl": "Slovenian", "sq": "Albanian",
    "sr": "Serbian", "sv": "Swedish", "sw": "Swahili", "ta": "Tamil", "th": "Thai", "tr": "Turkish",
    "uk": "Ukrainian", "ur": "Urdu", "uz": "Uzbek", "vi": "Vietnamese", "zh": "Chinese (Simplified)",
    "zh-cn": "Chinese (Simplified)", "zh-tw": "Chinese (Traditional)",
}

_DEFAULT_SYSTEM = (
    "You are a professional subtitle translator. You translate one subtitle line at a time. "
    "The surrounding lines are given only as context and must NOT be translated or repeated. "
    "Keep the meaning, the register and the line length natural for subtitles. "
    "If the text is a song, keep it poetic but accurate. "
    "The context lines are for understanding only: never translate, repeat or continue them. "
    "Translate exactly the text after [LINE], do not add words that are not in it. "
    "If that text has several lines, return the same number of lines in the same order. "
    "Reply with the translation only: no quotes, no comments, no notes."
)


class LlamaCppProvider:
    name = "llamacpp"
    multiline = True  # glued cues arrive as lines of one text; the model must keep the line breaks

    def __init__(self, cfg):
        self.cfg = cfg
        self.max_concurrency = int(cfg.get("llamacpp_max_concurrency") or 1)

    def get_meta(self):
        return {
            "engine": self.name,
            "model": (self.cfg.get("llamacpp_model") or "").strip() or "(server default)",
        }

    def list_languages(self):
        return sorted(_LANGS.keys())

    def _endpoint(self):
        base = (self.cfg.get("llamacpp_url") or "http://127.0.0.1:8080").strip().rstrip("/")
        return base + "/v1/chat/completions"

    def _chat(self, system, user):
        body = {
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": float(self.cfg.get("llamacpp_temperature") or 0.0),
            "max_tokens": int(self.cfg.get("llamacpp_max_new_tokens") or 256),
            "stream": False,
        }
        model = (self.cfg.get("llamacpp_model") or "").strip()
        if model:
            body["model"] = model

        headers = {"Content-Type": "application/json"}
        key = (self.cfg.get("llamacpp_api_key") or "").strip()
        if key:
            headers["Authorization"] = f"Bearer {key}"

        req = urllib.request.Request(
            self._endpoint(), data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
        )
        timeout = int(self.cfg.get("llamacpp_timeout_sec") or 300)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"llamacpp http {e.code}: {e.read()[:200]!r}")
        except Exception as e:
            raise RuntimeError(f"llamacpp request failed: {e}")

        try:
            return (data["choices"][0]["message"]["content"] or "").strip()
        except Exception:
            raise RuntimeError(f"llamacpp bad response: {str(data)[:200]}")

    @staticmethod
    def _clean(text, keep_lines=False):
        t = (text or "").strip()
        if len(t) >= 2 and t[0] in "\"«“" and t[-1] in "\"»”":
            t = t[1:-1].strip()
        # models sometimes echo the marker
        for mark in ("[LINE]", "LINE:", "Translation:"):
            if t.startswith(mark):
                t = t[len(mark):].strip()
        if "\n" in t:
            lines = [x.strip() for x in t.split("\n") if x.strip()]
            return "\n".join(lines) if keep_lines else (lines[0] if lines else "")
        return t

    def warmup(self):
        try:
            self.translate(text="Hello", src_lang="en", tgt_lang="ru")
        except Exception:
            log.exception("warmup translate failed")

    def translate_batch(self, texts, src_lang, tgt_lang):
        tgt = (tgt_lang or "").strip().lower()
        if not tgt:
            raise RuntimeError("tgt_lang is required")
        tgt_name = _LANGS.get(tgt) or _LANGS.get(tgt.split("-")[0]) or tgt

        src = (src_lang or "auto").strip().lower()
        src_name = _LANGS.get(src) or _LANGS.get(src.split("-")[0]) if src != "auto" else ""

        system = (self.cfg.get("llamacpp_system_prompt") or "").strip() or _DEFAULT_SYSTEM
        ctx_n = max(0, int(self.cfg.get("llamacpp_context_cues") or 0))

        out = []
        n = len(texts)
        for i, t in enumerate(texts):
            if t is None or t.strip() == "":
                out.append(t or "")
                continue

            before = [x.replace("\n", " ") for x in texts[max(0, i - ctx_n) : i] if x and x.strip()]
            after = [x.replace("\n", " ") for x in texts[i + 1 : i + 1 + ctx_n] if x and x.strip()]

            parts = []
            parts.append(
                f"Translate the subtitle line into {tgt_name}"
                + (f" (source language: {src_name})." if src_name else " (detect the source language).")
            )
            if before:
                parts.append("Context before:\n" + "\n".join(before))
            n_lines = t.strip().count("\n") + 1
            if n_lines > 1:
                parts.append(
                    f"The text below has {n_lines} subtitle lines. Return exactly {n_lines} lines: "
                    "line i of the answer is the translation of line i (words may move between neighbouring "
                    "lines only when the grammar of the target language requires it)."
                )
            parts.append("[LINE]\n" + t.strip())
            if after:
                parts.append("Context after:\n" + "\n".join(after))

            res = self._clean(self._chat(system, "\n\n".join(parts)), keep_lines=n_lines > 1)
            out.append(res)

        return out

    def translate(self, text, src_lang, tgt_lang):
        if text is None:
            return ""
        if text.strip() == "":
            return text
        res = self.translate_batch([text], src_lang=src_lang, tgt_lang=tgt_lang)
        return res[0] if res else ""
