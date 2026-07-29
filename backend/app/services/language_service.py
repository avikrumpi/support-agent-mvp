"""
Language detection.

We use `langdetect` (a fast, local, statistical detector) instead of asking
the LLM to guess, for two reasons: it's ~1000x cheaper/faster than an extra
model round trip, and it keeps the "what language is this" decision
deterministic and testable in isolation from the LLM's behaviour.

Short messages (a couple of words) are genuinely ambiguous for any detector,
so we fall back to "en" rather than returning a low-confidence guess that
would silently steer the whole reply into the wrong language.
"""
from langdetect import DetectorFactory, LangDetectException, detect

# langdetect's detector is non-deterministic by default (it samples n-grams);
# pinning the seed makes results reproducible, which matters for the eval
# harness in eval/run_eval.py.
DetectorFactory.seed = 0

_MIN_CHARS_FOR_DETECTION = 12


def detect_language(text: str) -> str:
    if len(text.strip()) < _MIN_CHARS_FOR_DETECTION:
        return "en"
    try:
        return detect(text)
    except LangDetectException:
        return "en"
