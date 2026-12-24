"""Rule-based check that AI-rewritten resume text adds no facts of its own.

It errs on the side of refusing: a refused line keeps the candidate's own wording. It is not a proof of
truthfulness: a false claim phrased without a number, name, seniority word or credential is not detected.
"""
from __future__ import annotations

import re
from typing import List, Set, Tuple

from .skill_matching import stem

_WORD_NUMBERS = {
    "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "fifteen": "15", "twenty": "20", "thirty": "30", "forty": "40",
    "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80", "ninety": "90",
}
_WORD_NUMBER = re.compile(r"\b(" + "|".join(_WORD_NUMBERS) + r")\b")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# Quantities without digits. Each group is one meaning; the source must express the same one.
_VAGUE_AMOUNTS = {
    "doubled": r"\bdoubl(?:e|ed|es|ing)\b|\btwo-?fold\b", "halved": r"\bhalv(?:e|ed|es|ing)\b|\bin half\b",
    "tripled": r"\btripl(?:e|ed|es|ing)\b|\bthree-?fold\b", "quadrupled": r"\bquadrupl\w+", "tenfold": r"\bten-?fold\b",
    "dozens": r"\bdozens?\b", "hundreds": r"\bhundreds?\b", "thousands": r"\bthousands?\b",
    "millions": r"\bmillions?\b", "billions": r"\bbillions?\b",
}
_STATUS = {
    "senior": r"\bsenior\b", "principal": r"\bprincipal\b", "head of": r"\bhead of\b", "director": r"\bdirector\b",
    "executive role": r"\b(?:chief \w+ officer|c[etfo]o|vice president|vp)\b", "founder": r"\b(?:co-?)?found(?:er|ed)\b",
    "leadership": r"\b(?:led|lead(?:s|ing|er|ership)?|spearhead\w*|head(?:ed|ing) up)\b",
    "people management": r"\b(?:supervis\w+|line[- ]manag\w+|manag\w+ (?:\w+ ){0,4}(?:team|department|staff|people|engineers|developers|analysts|reports)\b)",
    "manager": r"\bmanager\b", "mentoring": r"\bmentor\w*", "master's degree": r"\b(?:msc|m\.sc|mba|master'?s|meng|mtech|m\.tech)\b",
    "doctorate": r"\b(?:ph\.?d|doctorate|doctoral)\b", "bachelor's degree": r"\b(?:bsc|b\.sc|bachelor'?s?|beng|btech|b\.tech|b\.e)\b",
    "honours": r"\b(?:first[- ]class|distinction|cum laude|honours|honors)\b",
    "certification": r"\b(?:certifi\w+|accredit\w+|chartered|licen[sc]ed)\b", "award": r"\b(?:award\w*|prize\w*|winner|won)\b",
    "clearance": r"\b(?:security[- ]cleared|(?:security|sc|dv) clearance)\b", "patent": r"\bpatent\w*",
    "publication": r"\b(?:publish\w*|publication\w*|peer[- ]review\w*)\b",
}
_AMOUNT_RULES = {k: re.compile(v) for k, v in _VAGUE_AMOUNTS.items()}
_STATUS_RULES = {k: re.compile(v) for k, v in _STATUS.items()}
# "at Google", "from Oxford University": a capitalised name after a preposition.
_NAME = re.compile(r"\b(?:at|for|with|from|by|to|of|in|joined|across)\s+(?:the\s+)?((?:[A-Z][\w&'.-]*)(?:\s+[A-Z][\w&'.-]*)*)")
_SEGMENT = re.compile(r'"\s*,|\.\s|;|\\n|\n|\.$')
# Words that say only that something changed, so they cannot tie a number to what it measured.
_GENERIC = {stem(w) for w in (
    "reduced reduce reduction cut lowered decreased improved improvement increased increase raised grew boosted "
    "achieved delivered saved launched built created led managed handled resulting over more than under about around "
    "approximately nearly up by while using through across within into our their his her its was were has had have "
    "bullets description title dates a an the and of to for in with on at from per as is that this").split()}
_LETTERS = re.compile(r"[a-z]+")


def _plain(text: str) -> str:
    """Lower case, with small number words as digits, so "twelve" and "12" compare equal."""
    return _WORD_NUMBER.sub(lambda m: _WORD_NUMBERS[m.group(1)], text.lower())


def _numbers(text: str) -> List[Tuple[str, bool, bool, Set[str]]]:
    """(value, is percentage, is a year or part of a name like "s3", content words of its sentence)."""
    found = []
    for segment in _SEGMENT.split(text):
        words = {stem(w) for w in _LETTERS.findall(segment)} - _GENERIC
        for m in _NUMBER.finditer(segment):
            value = m.group(0).replace(",", "")
            before, after = segment[: m.start()][-1:], segment[m.end():].lstrip()
            named = before.isalpha() or bool(re.fullmatch(r"(?:19|20)\d{2}", value))
            found.append((value, after.startswith(("%", "percent", "per cent")), named, words))
    return found


def unsupported_facts(text: str, source: str) -> Set[str]:
    """Facts stated in ``text`` that ``source`` does not support, as short labels."""
    new, old = _plain(text), _plain(source)
    problems: Set[str] = set()

    known = _numbers(old)
    for value, percent, named, words in _numbers(new):
        same = [k for k in known if k[0] == value]
        if not named:
            # The number must measure the same thing: "latency by 30%" does not support "costs by 30%".
            same = [k for k in same if k[1] == percent and (not words or words & k[3])]
        if not same:
            problems.add(value + ("%" if percent else ""))

    for rules in (_AMOUNT_RULES, _STATUS_RULES):
        problems.update(label for label, rule in rules.items() if rule.search(new) and not rule.search(old))

    known_words = set(re.findall(r"[a-z0-9]+", source.lower()))
    known_words |= {w.rstrip("s") for w in known_words}
    for match in _NAME.finditer(text):
        parts = re.findall(r"[a-z0-9]+", re.sub(r"'s\b", "", match.group(1).lower()))
        if any(p not in known_words and p.rstrip("s") not in known_words for p in parts):
            problems.add(match.group(1).strip(" .").lower())
    return problems
