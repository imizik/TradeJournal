"""Desk-only scope and conflict checks for a dated pair and a separate zero quote."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from functools import cached_property

# An explicit window outside this observation cannot be refuted by it. Match ET labels only.
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_WHEN = re.compile(
    rf"\b(?:{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?|\d{{1,2}}\s+{_MONTH}|(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?"
    r"|(?:19|20)\d{2}(?:-\d{1,2}-\d{1,2})?|\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{1,2}:\d{2}(?:\s*[ap]m)?)\b", re.I)
_OTHER_WINDOW = re.compile(
    rf"\b(?:today|yesterday|tomorrow|(?:in|for|during)\s+{_MONTH}(?!\.?\s+\d)"
    r"|(?:last|past|previous|prior|this|next)\s+(?:\d+\s+)?(?:weeks?|months?|quarters?|years?)"
    r"|weekly|monthly|quarterly|annual|yearly|YTD|MTD|Q[1-4]|UTC|GMT|PT|CT|(?<!:)\d{1,2}\s*[ap]m)\b"
    r"|\d{2}T\d{2}:|\d{1,2}:\d{2}:\d{2}", re.I)


def _labels(at: datetime | None) -> frozenset[str]:
    if not at:
        return frozenset()
    return frozenset(at.strftime(fmt).lower() for fmt in (
        "%a", "%A", "%b %-d", "%B %-d", "%-d %b", "%-d %B", "%Y", "%Y-%m-%d", "%-m/%-d", "%m/%d",
        "%m/%d/%Y", "%-m/%-d/%Y", "%-m/%-d/%y", "%H:%M", "%-H:%M", "%-I:%M%p"))


def _references(words: str) -> set[str]:
    return {re.sub(r"\s+(?=[ap]m$)", "", match[0].lower().replace(".", "")) for match in _WHEN.finditer(words)}


_POINT_WORDS = {word: str(n) for n, word in enumerate("zero one two three four five six seven eight nine ten".split())}
_POINTS = re.compile(r"(?<![\w.])([+-]?\d+(?:\.\d+)?|" + "|".join(_POINT_WORDS)
                     + r")[ -](?:percentage[ -])?(?:points?|pts?|pp)\b", re.I)


@dataclass(frozen=True)
class ReadingCheck:
    """Scope the observation and look for concrete conflicts. Silence here never certifies prose."""
    symbol: str
    etf: str
    text: str
    gap: float | None
    observed: datetime
    quoted: datetime | None
    question: str
    prior_questions: tuple[str, ...] = ()

    def _covers(self, words: str) -> bool:
        """The quote can qualify the pass. On its own it cannot establish a different session's comparison."""
        if _OTHER_WINDOW.search(words):
            return False
        refs = _references(words)
        if not refs:
            return True
        paired = _labels(self.observed)
        if refs <= paired:
            return bool(refs - {str(self.observed.year)})
        # Permit an explanation naming both sessions, but never pair Friday with Monday's clock.
        quoted = _labels(self.quoted)
        dates = {ref for ref in refs if ":" not in ref}
        return refs <= paired | quoted and bool(dates & (paired - quoted)) and bool(dates & (quoted - paired))

    @cached_property
    def earlier_window(self) -> bool:
        """Only the user's own consecutive comparison questions can scope an undated follow-up."""
        for index, words in enumerate((self.question, *self.prior_questions)):
            if self._other_subject(words) or re.search(r"\b(?:latest|most recent|current) (?:pass|reading|snapshot)\b", words, re.I):
                break
            if not self._applies(words) and not re.match(r"^(?:and on|what about|how about|on)\b", words, re.I):
                break
            if _WHEN.search(words) or _OTHER_WINDOW.search(words):
                return index > 0 and not self._covers(words)
        return False

    @cached_property
    def in_scope(self) -> bool:
        return not self.earlier_window and self._covers(self.question) and not self._other_subject(self.question)

    @cached_property
    def asked(self) -> bool:
        return self.in_scope and self._applies(self.question)

    def relevant(self, body: str) -> bool:
        return self.in_scope and self._covers(body) and (self.asked or self._applies(body))

    def resolve(self, body: str) -> tuple[str, str]:
        """Return the checked answer or a separate qualification. A time mismatch cannot refute a claim."""
        if self.earlier_window and self.conflicts(body):
            return "", ("Separate readings · This pass does not cover the time in your earlier question. "
                        "It cannot verify this claim. Check a source from that session.")
        if not self.relevant(body):
            return "", ""
        return (self.text, "") if self.conflicts(body) else ("", self.note)

    @property
    def note(self) -> str:
        return "Separate readings · " + self.text.replace("\n\n", " ")

    def _other_subject(self, words: str) -> bool:
        named = set(re.findall(r"\b[A-Z]{2,10}\b", words)) - {"ET", "PM", "AM", "ETF", "VS"}
        pair = {self.symbol, self.etf}
        return bool(named - pair and not pair <= named)

    def _applies(self, words: str) -> bool:
        # Do not announce the previous pair on an unrelated report or a different subject.
        if self._other_subject(words):
            return False
        subject = re.search(rf"\b(?:{re.escape(self.symbol)}|it|stock|price)\b", words, re.I)
        peer = re.search(rf"\b{re.escape(self.etf)}\b", words, re.I)
        if subject and (peer or (re.search(r"\b(?:sector|peers?)\b", words, re.I)
                                 and re.search(r"%|\b(?:flat|ahead|behind|relative)\b", words, re.I))):
            return True
        if subject and re.search(r"\b(?:close[ds]?(?!\s+(?:a|an|its|the)\s+(?!day|session))|closing|finish\w*|ended|bell|"
                                 r"beat|led|held|compare[ds]?|versus|vs|"
                                 r"lagged|trailed|(?:out|under)perform\w*)\b", words, re.I):
            return True
        return bool(re.search(
            rf"\bhow (?:did|does) (?:{re.escape(self.symbol)}|it) compare[.?!\s]*$"
            r"|\b(?:at the close|into the (?:bell|close)|closing (?:move|print|price|change)|"
            r"two readings|paired (?:gap|pass)|points? (?:ahead|behind)|relative (?:strength|performance))\b",
            words, re.I))

    def conflicts(self, body: str) -> bool:
        # The question can supply the predicate for a short answer, and the second leg may be
        # in the following sentence. Do not turn a bare quote into a claim about the close.
        if self._contrary(body):
            return True
        agrees = re.match(r"[\s*_>]*(?:yes|correct|right|agreed|exactly|it did|that's right)\b", body, re.I)
        return bool(agrees and self._contrary(self.question))

    def _contrary(self, text: str) -> bool:
        own = rf"(?:{re.escape(self.symbol)}|it|stock|price|name)"
        peer = rf"(?:{re.escape(self.etf)}|sector|peers?)"
        separate = _labels(self.quoted) - _labels(self.observed)
        distinguished = re.search(r"\b(?:different|separate|distinct) (?:sessions|observations|snapshots|readings|dates|days|times)\b", text, re.I)
        # Separate claims before checking qualifications. A denial cannot clear the next claim.
        plain = re.sub(r"[*_\x60]", "", text.replace("’", "'").replace("−", "-"))
        for clause in re.split(r"[;\n!?]|(?<!\bvs)\.(?!\d)|\b(?:but|yet|however|no,)\s+", plain, flags=re.I):
            if self._other_subject(clause) or re.search(
                    r"\b(?:not|never|no(?! loss)|unknown|whether|unverified|unsupported|unconfirmed|cannot)\b|n't\b", clause, re.I):
                continue
            # The nearest named leg can have a number and a timestamp between it and its verb.
            legs = list(re.finditer(rf"\b(?P<own>{own})\b|\b{peer}\b", clause, re.I))
            paired = any(not leg["own"] for leg in legs)
            close = re.search(r"\b(?:close[ds]?|closing|finish(?:ed|ing)?|bell|end(?:ed|ing))\b", clause, re.I)
            zero = re.search(r"\b(?:flat|unchanged|held (?:its )?ground|no loss|zero percent)\b|"
                             r"\b(?:closed|finished|ended) even\b|(?<![\d.])0(?:\.0+)?\s*%", clause, re.I)
            if zero:
                own_zero = _own_leg(legs, zero.start())
                # Attribute a bare value only to a nearby subject. “FENN kept its budget flat”
                # does not describe the move. A dated quote is allowed to show zero.
                direct = re.search(rf"\b{own}\b(?:\s+(?:was|is|at|stands?|stood|held|remained|finished|ended|closed))*"
                                   r"[\s:,=+-]*$", clause[:zero.start()], re.I)
                quote = re.search(r"\b(?:quote|separate|different sessions?)\b", clause, re.I) or _references(clause) & separate
                if (close and own_zero is not False) or (direct and not quote and not distinguished):
                    return True
            if self.gap is None:
                continue
            direction = re.search(r"\b(ahead|outperformed|beat|led|behind|trailed|lagged|underperformed|tied)\b", clause, re.I)
            if direction and (subject := _own_leg(legs, direction.start())) is not None:
                verb = direction[1].lower()
                leading = self.gap > 0 if subject else self.gap < 0
                if verb == "tied" and self.gap != 0:
                    return True
                if verb != "tied" and (self.gap == 0 or (verb in {"ahead", "outperformed", "beat", "led"}) != leading):
                    return True
            # Compare only a stated spread, never unrelated points (e.g. a score in a second sentence).
            if not (direction or paired or re.search(r"\b(?:gap|lead|margin)\b", clause, re.I)):
                continue
            for match in _POINTS.finditer(clause):
                magnitude = _POINT_WORDS.get(match[1].lower(), match[1])
                if abs(Decimal(magnitude)) not in {abs(Decimal(str(self.gap))), abs(Decimal(f"{self.gap:.2f}"))}:
                    return True
                if magnitude.startswith(("+", "-")) and self.gap != 0:
                    leg = _own_leg(legs, match.start())
                    if leg is not None and (magnitude[0] == "+") != (self.gap > 0 if leg else self.gap < 0):
                        return True
        return False


def _own_leg(legs: list[re.Match], before: int) -> bool | None:
    return next((bool(leg["own"]) for leg in reversed(legs) if leg.end() <= before), None)
