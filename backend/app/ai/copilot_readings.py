"""Desk-only scope and conflict checks for a dated pair and a separate zero quote."""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from functools import cached_property

# An explicit window outside this observation cannot be refuted by it. Match ET labels only.
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_WHEN = re.compile(
    rf"\b(?:{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?|\d{{1,2}}\s+{_MONTH}|(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?"
    r"|(?:19|20)\d{2}(?:-\d{1,2}-\d{1,2})?|\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{1,2}:\d{2}(?:\s*[ap]m)?|morning|afternoon)\b", re.I)
_OTHER_WINDOW = re.compile(
    rf"\b(?:today|yesterday|tomorrow|(?:in|for|during)\s+{_MONTH}(?!\.?\s+\d)"
    r"|(?:last|past|previous|prior|this|next)\s+(?:\d+\s+)?(?:weeks?|months?|quarters?|years?)"
    r"|(?:this|last|previous|prior|next|since|from|over) (?:the )?(?:morning|afternoon)"
    r"|weekly|monthly|quarterly|annual|yearly|YTD|MTD|Q[1-4]|UTC|GMT|PT|CT|(?<!:)\d{1,2}\s*[ap]m)\b"
    r"|\d{2}T\d{2}:|\d{1,2}:\d{2}:\d{2}", re.I)
_SESSION = re.compile(r"\b(?:this|current|last|previous|prior|next) (?:trading )?(?:day|session)\b", re.I)
_BASELINE = re.compile(r"\b(?:vs\.?|versus|since|from|against|relative to|compared (?:with|to)) "
                       r"(?:the )?(?:prior|previous|last) close\b", re.I)
_OTHER_BASELINE = re.compile(
    r"\b(?:vs\.?|versus|since|from|against|relative to|compared (?:with|to)) "
    r"(?:(?:the|its|their) )?(?:(?:last|previous|prior|first) )?(?:quotes?|readings?|samples?|snapshots?)\b", re.I)
_FINISH = re.compile(r"\b(?:clos(?:e[ds]?|ing)|finish(?:ed|ing)?|end(?:ed|ing)?|at the bell)\b", re.I)
_BESIDE_CLOSE = re.compile(r"\b(?:before |after |post[- ])(?:the )?(?:close|closing bell)\b", re.I)
_RELATIVE_READING = re.compile(
    r"\b(?:earlier|later|previously|(?:first|previous|prior|other|next) (?:reading|quote|snapshot|sample|pass))\b", re.I)
_FLAT = re.compile(r"\b(?:flat|unchanged|held (?:its )?ground|no loss|zero percent)\b|"
                   r"\b(?:closed|finished|ended) even\b|(?<![\d.])0(?:\.0+)?\s*%", re.I)
_AGREES = re.compile(r"[\s*_>]*(?:yes|yeah|correct|right|agreed|exactly|it did|that's right)\b", re.I)


def _labels(at: datetime | None) -> frozenset[str]:
    if not at:
        return frozenset()
    part = {"morning"} if at.hour < 12 else {"afternoon"} if at.hour < 18 else set()
    return frozenset(at.strftime(fmt).lower() for fmt in (
        "%a", "%A", "%b %-d", "%B %-d", "%-d %b", "%-d %B", "%Y", "%Y-%m-%d", "%-m/%-d", "%m/%d",
        "%m/%d/%Y", "%-m/%-d/%Y", "%-m/%-d/%y", "%H:%M", "%-H:%M", "%-I:%M%p")) | part


def _references(words: str) -> set[str]:
    return {re.sub(r"\s+(?=[ap]m$)", "", match[0].lower().replace(".", "")) for match in _WHEN.finditer(words)}


def _stamp(at: datetime) -> str:
    return (rf"(?:(?:{at:%a}|{at:%A}),? )?(?:{at:%b}|{at:%B}) {at.day}(?:,? {at.year})?"
            rf",? (?:at )?{at:%H:%M}(?: ET)?")


def _clocks(text: str) -> str:
    # Only normalize dotted meridiems for the advisory path. They split sentences otherwise.
    return re.sub(r"\b(\d{1,2}:\d\d)\s*([ap])\.m\.", r"\1\2m", text, flags=re.I)


def _fits_precision(stated: Decimal, observed: Decimal) -> bool:
    """Allow half the last stated place. Explicit claims of a tie are checked separately."""
    return observed.is_finite() and abs(stated - observed) <= Decimal("0.5").scaleb(stated.as_tuple().exponent)


# A quoted, denied or hypothetical proposition is not the writer's assertion.
_QUALIFIED = re.compile(
    r"[?\"“”‘\x60]|(?<!\w)'|\b(?:if|possibly|might|could|would|may(?! \d)|likely|perhaps|hypothes\w+|suggests?|"
    r"unconfirmed|unsupported|uncertain|unknown|unclear|incorrect|false|wrong|mistake|error|draft|wrote|written|"
    r"claims?|reported|according|said|alleged|suppose|assum\w*|whether|cannot|not|never|no evidence|no proof)\b|n['’]t\b", re.I)
_ANOTHER_MEASURE = re.compile(
    r"\b(?:(?:since|from|against|versus|relative to|compared (?:with|to)|at) (?:the |its |\w+['’]s )?"
    r"(?:open|opening|low|high|noon)|"
    r"prices?(?! (?:change|move|return))|revenue|volume|earnings|margin|orders|fees?|sales|profit(?!-)|"
    r"valuation|dollars?|shipments?|"
    r"minutes?|hour|weeks?|months?|years?|(?:over|in|for|past|last) (?!the )\w+ (?:hours|days)|"
    r"BST|CET|PST|CST|PDT|CDT|IST|JST|earlier|previously|previous (?:value|sample|reading))\b", re.I)
_OTHER_SERIES = re.compile(
    r"\b(?:(?:un|re)?adj(?:usted|ustments?)?|reinvest\w*|(?:gross|net|total) ?(?:\w+ )?returns?|"
    r"(?:pre|post|off|after|extended) ?(?:market|mkt|hours?|session|trading|open|close|bell)|"
    r"before (?:the )?(?:market |regular )?open|after the (?:close|bell)|over ?night|a ?h)\b")
_SPAN = re.compile(
    r"\b(?:(?:stayed|remained|held|kept) (?:flat|unchanged|that lead|the lead|its lead) (?:over|for|in|through\w*)|"
    r"(?:no change|flat|unchanged|led|ahead|behind) (?:for |over |throughout )?(?:the )?(?:whole |full |entire )"
    r"(?:day|session)|confirm\w* no change for the session|all day|throughout the session|from start to finish|"
    r"ended the day)\b", re.I)
_CAUSE = re.compile(
    r"\b(?:because(?: of)?|due to|driven by|thanks to|attributable to|caused by)\b.{0,55}"
    r"\b(?:pressure|demand|buyers?|sellers?|traders?|buying|selling|sentiment|news|outage)\b|"
    r"\b(?:demand|buyers?|sellers?|traders?|buying|selling|sentiment)\b.{0,42}\b(?:drove|driving|caused)\b", re.I)


_POINT_WORDS = {word: str(n) for n, word in enumerate("zero one two three four five six seven eight nine ten".split())}
_POINTS = re.compile(r"(?<![\w.])([+-]?\d+(?:\.\d+)?|" + "|".join(_POINT_WORDS)
                     + r")[ -](?:percentage[ -])?(?:points?|pts?|pp)\b", re.I)

# Resolve the order separately from the size. Either leg can be the subject. Absolute
# higher/lower prices are not relative returns, even for the same pair of symbols.
_ORDER = re.compile(
    r"\b(?:(?P<ahead>ahead|(?:out )?in front|lead(?:s|ing)?|led|beat(?:s|ing)?|outperform(?:ed|s|ing)?|"
    r"edge[ds]? out|topped|better|(?:fell|dropped|slipped) less)"
    r"|(?P<behind>behind|trail(?:ed|s|ing)?|lag(?:ged|s|ging)?|underperform(?:ed|s|ing)?|worse|"
    r"(?:fell|dropped|slipped) (?:further|more))"
    r"|(?P<tied>tied|even with|zero gap)|(?P<level>above|below|higher|lower))\b", re.I)

# Only plain comparisons can inherit the packet's day-change baseline. An extra qualifier can
# change the measure, denominator or horizon. Decline to infer what an unfamiliar word means.
_COMPARISON = frozenset("""
a an the its their at on of as by to in into from for against between with while and or vs versus than over
it they them that this those these both is was were are has have had does did do be been so then though there
stock name sector peer peers etf day daily session close closed closing finish finished finishing
end ended bell time morning afternoon late earlier last latest prior previous current most recent et am pm
change move fell down lost no loss rose up gained flat even unchanged held ground stayed steady holding
relative performance strength wins win gap margin difference spread front advantage out
performed moves returns return gain gains saw stands stood standing sits sitting putting left giving comfortably
more less further slip dropped stay come came gauge gauges index indices
percent percentage point points pt pts pp half only full zero one two three four five six seven eight nine ten
pair paired pass radar reading readings quote reference observation sample snapshot same shared baseline compared
right yes yeah exactly correct matches recorded reported validated figure figures
""".split())
_QUESTION = _COMPARISON | frozenset("""
how why what where which when who can much far wide about compare show check quick confirm confirming
agreed agree draft note notes write tell me you we your our question claim chat record answer heard please
actual actually confirmed ever still since manage settled resilient puts out result not really recap based
gave clean separate separates word words sentence sentences line lines
""".split())


def _figure(value: float) -> str:
    """Only the displayed magnitude or its exact equivalent without trailing zeros."""
    shown = f"{abs(value):.2f}"
    return rf"(?:{re.escape(shown)}|{re.escape(shown.rstrip('0').rstrip('.'))})"


def _move(value: float) -> str:
    if not value:
        return r"(?:0(?:\.00)?%|was unchanged|was flat)"
    direction = (r"(?:(?:(?:was )?down|fell|dropped|declined|lost) |(?:was )?[-−])" if value < 0
                 else r"(?:(?:(?:was )?up|rose|gained|climbed) |(?:was )?\+)")
    return direction + _figure(value) + "%"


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
    sample: str
    own_pct: float
    peer_pct: float
    prior_questions: tuple[str, ...] = ()
    current_session: bool = False
    has_extended_quote: bool = False

    @property
    def _values(self) -> str:
        return f"{self.symbol} {self.own_pct:+.2f}%, {self.etf} {self.peer_pct:+.2f}% vs the previous close."

    def _dated_caution(self, body: str) -> str:
        """An explicit, single dated comparison can warrant a caution even on a chatty prompt.
        Require both scopes to match. A date elsewhere in the answer cannot license a warning.
        """
        if len(body) > 600 or self.earlier_scope or self._other_subject(self.question) or not self._covers(self.question):
            return ""
        # Accept conversational wording only here. It must never broaden the replacement path.
        ask = re.sub(r"\b(?:walk me through|explain|describe|stack(?:ed)? up|phone check)\b", "", self.question, flags=re.I)
        if not self._plain(ask, question=True) or re.search(r"\b(?:since|over|from|between)\b", _BASELINE.sub("", ask), re.I):
            return ""
        if not _WHEN.search(body):
            return ""
        own, peer = (rf"(?<![\w.-]){re.escape(code)}(?![\w-]|\.\w)" for code in (self.symbol, self.etf))

        value = r"[+−-]?\d+(?:\.\d+)?%"
        if self.quoted:
            quote = _stamp(self.quoted)
            close = rf"{own} (?:closed|finished|ended) (?:flat|unchanged)(?: at 0(?:\.0+)?%)?"
            if re.fullmatch(rf"At {quote},? {close} with no {peer} (?:quote|reading)\.?", body, re.I):
                return "This quote is not a closing record."
            zero = rf"{own} (?:was )?(?:at )?0(?:\.0+)?% (?:on|at|as of) {quote}"
            if re.fullmatch(rf"{zero},? alongside {peer} (?:at )?{value}\.?", body, re.I):
                return f"The separate zero quote has no paired {self.etf} reading."
        when = _stamp(self.observed)
        lead = (rf"(?:(?:at|as of|in the) {when}(?: paired (?:snapshot|reading))?,? "
                rf"|the {when} (?:reading|snapshot) (?:shows|showed) )")
        verb = r"(?:was|read|stood at|was at|at)"
        change = rf"{verb} {value}(?: {_BASELINE.pattern})?"
        points = r"(?: by \d+(?:\.\d+)? percentage points?)?"
        qualifier = (r"(?: before the close| in the (?:paired|timed) (?:sample|reading))?"
                     r"(?:, with no (?:official )?close (?:available|recorded))?")

        def paired(x: str, y: str) -> bool:
            order = rf"{x} (?:was ahead of|ahead of|led|beat|trailed|lagged) {y}{points}"
            pair = rf"{x} {change},? (?:and|while|versus|against) {y} {change}"
            rank = rf"(?:, (?:putting|leaving) (?:{x} ahead of {y}|{y} ahead of {x}){points})?"
            relative = rf"{x} {change} and (?:ahead of|behind) {y} \({value}\){points}"
            return bool(re.fullmatch(rf"{lead}(?:{order}|{pair}{rank}|{relative}){qualifier}\.?", body, re.I))

        if not (paired(own, peer) or paired(peer, own)):
            return ""
        if self.gap and math.isfinite(self.gap):
            leader, trailer = (own, peer) if self.gap > 0 else (peer, own)
            if re.search(rf"{trailer} (?:was ahead of|ahead of|led|beat) {leader}|{leader} (?:trailed|lagged) {trailer}", body, re.I):
                return f"Check the direction at {self.sample} — {self._values}"
        for code, pct in ((own, self.own_pct), (peer, self.peer_pct)):
            if pct < 0 and re.search(rf"{code} {verb} \+?{_figure(pct)}%", body, re.I):
                return f"Check the sign at {self.sample} — {self._values}"
        return ""

    @property
    def _lead(self) -> str:
        """Use the published gap, at its stated precision, only when the two legs agree."""
        if (not self.gap or not math.isfinite(self.gap) or abs(self.gap) < 0.005
                or round(self.own_pct - self.peer_pct, 3) != round(self.gap, 3)):
            return ""
        leader, other = (self.symbol, self.etf) if self.gap > 0 else (self.etf, self.symbol)
        unit = "point" if abs(self.gap) == 1 else "points"
        return f"{leader} led {other} by {abs(self.gap):.2f} percentage {unit}."

    def _gap_check(self, claim: str, own: str, peer: str, at_pair: bool) -> tuple[str, str]:
        """Accept one complete timed calculation. Never discard another assertion with it."""
        at = self.observed if at_pair else self.quoted
        ask = re.sub(r"\b(?:big|large|early)\b", " ", self.question, flags=re.I)
        if (not at or not self._lead or not self._plain(ask, question=True) or self._missing_period(ask)
                or (at_pair and not self._covers(ask))):
            return "", ""
        clock = rf"(?:{at:%H:%M}|{at:%-H:%M}|{at:%-I:%M} ?{at:%p})(?: ET)?"
        when = rf"(?:{_stamp(at)}|{clock}(?: (?:on )?(?:{at:%a}|{at:%A}))?)"
        leg = rf"(?:{own}|{peer}) (?:at |was )?[+-]\d+\.\d\d%"
        for x, y, sign in ((own, peer, 1), (peer, own, -1)):
            statement = (rf"{x} (led|trailed|was ahead of|was behind) {y} by "
                         rf"(\d+(?:\.\d+)?) percentage points?(?:,? with ({leg} and {leg}))?")
            gap = (re.fullmatch(rf"At {when},? {statement}\.?", claim, re.I)
                   or re.fullmatch(rf"{statement} at {when}\.?", claim, re.I))
            if not gap:
                continue
            signed = Decimal(gap[2]) * sign * (1 if gap[1].lower() in ("led", "was ahead of") else -1)
            if at_pair:
                if _fits_precision(signed, Decimal(str(self.gap))):
                    break
                # A correction needs the very same signed operands, including their displayed precision.
                operands = ((own, self.own_pct), (peer, self.peer_pct))
                a, b = (Decimal(f"{v:.2f}") for _, v in operands)
                if (self._applies(self.question) and gap[3] and not _fits_precision(signed, a - b)
                        and all(re.search(rf"{code} (?:at |was )?{re.escape(f'{v:+.2f}')}%", gap[3])
                                for code, v in operands)):
                    return self.text, ""
                return "", f"Check the gap at {self.sample}. {self._lead} {self._values}"
            if at > self.observed and signed == -Decimal(str(self.peer_pct)):
                return "", f"The {at.isoformat()} quote has no paired {self.etf} reading. At {self.sample}, {self._lead}"
        return "", ""

    def _timeline(self, body: str, own: str, peer: str) -> str:
        """The current question can supply a pronoun's subject or a date for a reference.
        It cannot supply missing operands for a correction.
        """
        words = _clocks(self.question) + " " + body
        if (not self.quoted or not self._lead or _OTHER_WINDOW.search(body) or _ANOTHER_MEASURE.search(body)
                or not re.search(own, words) or not _FLAT.search(words)):
            return ""
        refs = _references(words)
        pair, quote = _labels(self.observed), _labels(self.quoted)
        # Two observations on the same day need a distinguishing clock. A year or
        # a day part cannot identify the quote. Never use the time it was fetched.
        dated = refs - {"morning", "afternoon", str(self.observed.year), str(self.quoted.year)}
        if refs - pair - quote or not dated & (quote - pair):
            return ""
        # Either the pair has its own date and named peer or a nonzero leg recurs.
        measured = any(re.search(rf"(?<![\w.]){_figure(v)}%", words)
                       for v in (self.own_pct, self.peer_pct) if abs(v) >= 0.005)
        if not measured and not (dated & (pair - quote) and re.search(peer, words)):
            return ""
        return (f"Pair at {self.sample} — {self._lead} Quote at {self.quoted.isoformat()} — "
                f"{self.symbol} 0%, no paired {self.etf} reading. {self._values} "
                "Two snapshots alone cannot establish the path, close or cause.")

    def _timed_check(self, body: str, *, show_timeline: bool) -> tuple[str, str]:
        """Bind claims within one sentence. Only a self-contradictory calculation can replace prose here."""
        # A regular quote and a second session can share a clock. With an extended
        # reading in the packet, even an unlabeled sentence may be about that source.
        if (self.has_extended_quote or len(body) > 2000 or self.earlier_scope or self._other_subject(self.question)
                or _OTHER_BASELINE.search(self.question) or _OTHER_BASELINE.search(body)
                or _OTHER_WINDOW.search(self.question) or _ANOTHER_MEASURE.search(self.question)):
            return "", ""
        paired, solo = _labels(self.observed), _labels(self.quoted)
        if _references(_clocks(self.question)) - paired - solo:
            return "", ""
        body = _clocks(body)
        named = set(re.findall(r"\b[A-Z][A-Z0-9]*(?:[.-][A-Z0-9]+)*\b", self.question + " " + body))
        if named - {self.symbol, self.etf, "AM", "PM", "ET", "ETF", "VS", "I"}:
            return "", ""
        own, peer = (rf"(?<![\w.-]){re.escape(code)}(?![\w-]|\.\w)" for code in (self.symbol, self.etf))
        for claim in re.split(r"(?<!\bvs\.)(?<=[.!?])\s+|[;\n]", body.strip(), flags=re.I):
            if (len(claim) > 520 or _OTHER_WINDOW.search(claim) or _ANOTHER_MEASURE.search(claim)
                    or self._other_subject(claim)
                    or not (re.search(own, claim) or re.search(peer, claim))):
                continue
            refs = _references(claim)
            if not refs or refs - paired - solo:
                continue
            # A shared weekday, year or clock alone does not distinguish two observations.
            clock = any(":" in ref for ref in refs)
            at_pair = clock and refs <= paired and bool(refs - solo)
            at_quote = clock and refs <= solo and bool(refs - paired)
            if at_pair and _ORDER.search(claim) and re.search(peer, claim):
                denial = r"(?:fall|drop|decline|lose ground)" if self.own_pct < 0 else r"(?:rise|gain|gain ground|go up)"
                denied = rf"{own} did not {denial} (?:{_BASELINE.pattern}|in absolute terms)"
                if re.search(denied, claim) and not _QUALIFIED.search(re.sub(denied, "", claim)):
                    return "", f"At {self.sample} — {self._values} {self._lead}".strip()
            if _QUALIFIED.search(claim):
                continue
            if (at_pair or at_quote) and claim == body.strip():
                checked, limit = self._gap_check(claim, own, peer, at_pair)
                if checked or limit:
                    return checked, limit
            if self.quoted and self.quoted != self.observed:
                if limit := self._quote_limit(claim, own, peer, at_quote):
                    return "", limit
            if clock and re.search(own, claim) and ("%" in claim or "zero change" in claim) and _CAUSE.search(claim):
                return "", "These timed readings show changes. They cannot establish what caused them."
            if at_pair and (limit := self._pair_limit(claim, own, peer)):
                return "", limit
        return "", self._timeline(body, own, peer) if show_timeline else ""

    def _pair_limit(self, claim: str, own: str, peer: str) -> str:
        if "%" in claim and _SPAN.search(claim):
            return f"The sample at {self.sample} cannot establish the close or the whole session."
        # A matching magnitude is not identity. Require the previous-close baseline here.
        baseline = r"(?:prior|previous) close\b"
        if not re.search(baseline, claim, re.I):
            return ""
        for code, pct in ((own, self.own_pct), (peer, self.peer_pct)):
            if abs(pct) < 0.005:
                continue
            move = rf"{code} (?:(?:was|is|at|showed|stood at) )?"
            wrong = r"(?:minus |down |[−-])" if pct > 0 else r"(?:plus |up |\+)"
            side = "below" if pct > 0 else "above"
            local = rf"\d+(?:\.\d+)?% {side} (?:its )?(?:own )?{baseline}"
            signed = rf"{wrong}{_figure(pct)}%(?:, [^,]{{1,24}},)? {_BASELINE.pattern}"
            if re.search(rf"{move}(?:{signed}|{local})", claim, re.I):
                return f"Check the sign at {self.sample} — {self._values}"
            if re.search(rf"{move}(?:0(?:\.0+)?%|zero change\b) {_BASELINE.pattern}", claim, re.I):
                return f"Check the timestamp at {self.sample} — {self._values}"
        return ""

    def _quote_limit(self, claim: str, own: str, peer: str, at_quote: bool) -> str:
        """With two dates in one sentence, require a direct link to the quote's own timestamp."""
        assert self.quoted
        at = _stamp(self.quoted)
        zero = r"0(?:\.0+)?(?: ?%| percent)"
        close = rf"{own} (?:closed|finished|ended|settled) (?:flat|unchanged|at {zero})(?: at {zero})?"
        shown = f"The {self.quoted.isoformat()} quote shows {self.symbol} at 0%."
        if re.search(rf"{close} (?:as of|on|at) {at}\b|{at} (?:confirms?|proves?|shows?) (?:that )?{close}\b", claim, re.I):
            return f"{shown} It cannot establish a flat close."
        join = rf"(?:alongside|with|while|and|against) {peer}(?:['’]s)? (?:was |at )?[+−-]?\d+(?:\.\d+)?%"
        # A second timestamp, even after the peer's number, can date that leg independently.
        if at_quote and re.search(own, claim) and re.search(join, claim, re.I):
            return f"{shown} There is no paired {self.etf} reading."
        if (at_quote and re.search(r"\b(?:quote|reading|record|day change|previous close)\b", claim, re.I)
                and re.search(rf"{own} (?:was |is |at )?(?:up |down |plus |minus |[+−-]){_figure(self.own_pct)}%", claim, re.I)):
            return f"Check the timestamp. {shown}"
        if not at_quote and self.quoted.date() != self.observed.date():
            date = rf"\b(?:{self.quoted:%b}|{self.quoted:%B}) {self.quoted.day}\b"
            at_quote = bool(re.search(date, claim, re.I) and _references(claim) <= _labels(self.quoted))
        if at_quote and re.search(own, claim) and re.search(rf"{zero}|zero change", claim, re.I):
            if re.search(close, claim, re.I) or _SPAN.search(claim):
                return f"{shown} One reading cannot establish the close or the whole session."
        return ""

    def _agrees_with_sample(self, denial: bool, statement: str) -> bool:
        """A yes or no can endorse an unsupported premise even if the rest is correct."""
        if self.gap is None:
            return False
        own, peer = re.escape(self.symbol), re.escape(self.etf)
        direction = rf"Was {own} (?:actually )?(above|below) zero(?: at {self.observed:%H:%M})?\?"
        if sign := re.fullmatch(direction, self.question, re.I):
            correct = (sign[1].lower() == "above") == (self.own_pct > 0)
            return correct != denial and bool(re.match(rf"{own} {_move(self.own_pct)}", statement))
        # A single leg cannot establish relative performance. "Both" has a separate tie check below.
        if not statement.startswith("Both ") and not all(
                re.search(rf"\b{code}\b", statement) for code in (own, peer)):
            return False
        for subject, other, lead in ((rf"(?:{own}|It)", peer, self.gap), (peer, own, -self.gap)):
            order = rf"(?:Did )?{subject} (?:(outperform(?:ed)?|beat|lead|led)|trail(?:ed)?|lag(?:ged)?)"
            if match := re.fullmatch(rf"{order}(?: {other})?(?:, though| on the paired sample)?\?", self.question, re.I):
                return (lead > 0 if match[1] else lead < 0) != denial
        return False

    def _restates_sample(self, body: str) -> bool:
        """Allow a neutral source line only for complete statements built from the measured values.

        Each number belongs to a named leg or a directed spread. A partial match, qualification
        or extra assertion keeps the caution. No claim is certified by this presentation choice.
        """
        if (len(body) > 400 or self.gap is None or not math.isfinite(self.gap) or _FLAT.search(self.question)
                # The published spread is rounded to three decimals by radar_backdrop.
                or round(self.own_pct - self.peer_pct, 3) != round(self.gap, 3)
                or _FINISH.search(_BASELINE.sub("", self.question))
                or any(v and abs(v) < 0.005 for v in (self.own_pct, self.peer_pct, self.gap))):
            return False
        if body.startswith(("No. ", "Yes, ")):
            denial = body.startswith("No. ")
            body = body.partition(" ")[2]
            if not self._agrees_with_sample(denial, body):
                return False
        by = rf" by {_figure(self.gap)} percentage points?"
        shapes = []
        if (not self.gap and self.own_pct == self.peer_pct
                and set(re.findall(r"\b[A-Z][A-Z0-9.-]*\b", self.question)) == {self.symbol, self.etf}):
            shapes.append(f"Both {_move(self.own_pct)}(?:, resulting in equal performance)?")
        for x, y, first, other, ahead in (
            (self.symbol, self.etf, self.own_pct, self.peer_pct, self.gap > 0),
            (self.etf, self.symbol, self.peer_pct, self.own_pct, self.gap < 0),
        ):
            x, y = re.escape(x), re.escape(y)
            mx, my = _move(first), _move(other)
            shapes.extend((f"{x} {mx}", f"{x} {mx}(?:,|;| and|, and|, while) {y} {my}"))
            if not self.gap:
                shapes.append(f"(?:{x} matched {y}|{x} and {y} were tied)")
                continue
            verb = "(?:outperformed|beat|led|was ahead of)" if ahead else "(?:underperformed|trailed|lagged|was behind)"
            doing = "(?:outperforming|beating|leading)" if ahead else "(?:underperforming|trailing|lagging)"
            shapes.append(f"{x} {verb} {y}{by}")
            shapes.append(f"{x} {mx}, {doing} {y}(?:, which {my},)?{by}")
        clock, day = self.observed.strftime("%H:%M"), self.observed.strftime("%A")
        when = rf"(?: in the paired sample)?(?: at (?:the |{day}['’]s )?{clock}(?: paired (?:observation|sample))?)?"
        sentence = f"(?:At {clock}, )?(?:{'|'.join(shapes)}){when}"
        parts = body.removesuffix(".").split(". ")
        return len(parts) <= 3 and all(re.fullmatch(sentence, part) for part in parts)

    def _legs(self, words: str) -> list[re.Match]:
        return list(re.finditer(rf"\b(?P<own>{re.escape(self.symbol)}|it|stock|price|name)\b"
                                rf"|\b(?:{re.escape(self.etf)}|sector|peers?)\b", words, re.I))

    def _missing_period(self, words: str) -> str:
        """A sampled spread is neither a final return nor proof of a different session."""
        for session in _SESSION.finditer(words):
            if not self.current_session or not session[0].lower().startswith(("this ", "current ")):
                return "session"
        # A pass can measure a return FROM the previous close. A claim AT a close
        # needs a closing record. The split quote still warrants challenging a bare
        # flat-close inference, without asserting what the closing value actually was.
        if _FINISH.search(_BASELINE.sub("", words)):
            flat = _FLAT.search(words)
            if (not flat or _ORDER.search(words) or _POINTS.search(words)
                    or _own_leg(self._legs(words), flat.start()) is False):
                return "close"
        return ""

    def _plain(self, words: str, *, question: bool = False) -> bool:
        """An unfamiliar scope is a reason to leave the reply visible, even with matching names and numbers."""
        if _OTHER_BASELINE.search(words):
            return False
        if question:
            # A separate citation request can accompany a complete comparison.
            words = re.split(r"\band cite\b|[.?!]\s*cite\b", words, maxsplit=1, flags=re.I)[0]
        words = re.sub(rf"\b(?:{re.escape(self.symbol)}|{re.escape(self.etf)})\b", "", _WHEN.sub(" ", words), flags=re.I)
        words = re.sub(r"n['’]t\b", " not", re.sub(r"['’]s\b", "", words.lower()))
        # Consume measured numbers with their units. Discarding bare digits would reduce
        # "30-day return" to "day return", a wholly different comparison.
        words = _POINTS.sub(" ", words)
        words = re.sub(r"\b\d+(?:\.\d+)?\s*(?:%|percent\b)|\bprice (?=change|move|return)", "", words)
        if re.search(r"[$€£\d]|\b(?:last|past|previous|prior|one|two|three|four|five|six|seven|eight|nine|ten)[ -](?:day|session)\b", words):
            return False
        rest = set(re.findall(r"[^\W\d_]+", _ORDER.sub(" ", words)))
        return rest <= (_QUESTION if question else _COMPARISON)

    def _covers(self, words: str) -> bool:
        """The quote can qualify the pass. On its own it cannot establish a different session's comparison."""
        if _OTHER_WINDOW.search(words) or self._missing_period(words):
            return False
        refs = _references(words)
        if not refs:
            return True
        paired = _labels(self.observed)
        if refs <= paired:
            return bool(refs - {str(self.observed.year)})
        # Permit an explanation naming both sessions, but never pair Friday with Monday's clock.
        quoted = _labels(self.quoted)
        dates = {ref for ref in refs if ":" not in ref} - {"morning", "afternoon"}
        return refs <= paired | quoted and bool(dates & (paired - quoted)) and bool(dates & (quoted - paired))

    @cached_property
    def earlier_scope(self) -> str:
        """Only the user's own consecutive comparison questions can scope an undated follow-up."""
        for index, words in enumerate((self.question, *self.prior_questions)):
            if self._other_subject(words) or re.search(r"\b(?:latest|most recent|current) (?:pass|reading|snapshot)\b", words, re.I):
                break
            if not self._applies(words) and not re.match(r"^(?:and on|what about|how about|on)\b", words, re.I):
                break
            if index and not self._covers(words):
                return "time"
            if index and not self._plain(words, question=True):
                return "measure"
            if _WHEN.search(words) or _OTHER_WINDOW.search(words):
                break
        return ""

    @cached_property
    def in_scope(self) -> bool:
        return (not self.earlier_scope and self._covers(self.question) and not self._other_subject(self.question)
                and self._plain(self.question, question=True))

    @cached_property
    def asked(self) -> bool:
        return self.in_scope and self._applies(self.question)

    def relevant(self, body: str) -> bool:
        return self.in_scope and self._covers(body) and (self.asked or self._applies(body))

    def resolve(self, body: str, *, other_evidence: bool = False) -> tuple[str, str]:
        """Return the checked answer or a separate qualification. A time mismatch cannot refute a claim."""
        # The question or a preceding sentence may label the whole answer. Do not
        # replace that series in speech/history with the regular observation.
        separate_series = any(_OTHER_SERIES.search(re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", words).casefold()))
                              for words in (self.question, body))
        requested = self._missing_period(self.question)
        period = requested or self._missing_period(body)
        time_limit = f"Separate readings · The comparison at {self.sample} cannot verify a gap at a different time."
        # An unqualified spread in a reply inherits a closing question's endpoint.
        # Retain the narrow check for a direct endorsement of the flat-close premise.
        if (not period and _FINISH.search(_BASELINE.sub("", self.question)) and not _AGREES.match(body)
                and (_POINTS.search(body) or _ORDER.search(body))
                and not re.search(r"\b(?:pass|snapshot|sample|reading)\b", body, re.I)):
            period = "close"
        if (period and not self._other_subject(self.question) and self._plain(self.question, question=True)
                and (self._applies(self.question) or self._applies(body))):
            # "Before/after the close" may qualify a timed observation. A local
            # caution can be more specific, but never use a clock from elsewhere
            # in the reply to turn this into a replaceable comparison.
            if (period == "close" and not requested and _BESIDE_CLOSE.search(body)
                    and not _FINISH.search(_BESIDE_CLOSE.sub("", _BASELINE.sub("", body)))):
                if separate_series:
                    return "", ""
                if not other_evidence and not _RELATIVE_READING.search(body):
                    _, caution = self._timed_check(body, show_timeline=False)
                    if caution:
                        return "", "Separate readings · " + caution
                return "", time_limit
            reason = ("This sample has no closing record." if period == "close"
                      else "This sample cannot confirm the requested session.")
            return "", "Separate readings · " + reason
        if self.earlier_scope and self.conflicts(body):
            return "", (f"Separate readings · This pass does not cover the {self.earlier_scope} in your earlier question. "
                        "Check a source for that comparison.")
        related = not separate_series and self.relevant(body)
        if related and self.conflicts(body):
            if _RELATIVE_READING.search(body):
                return "", time_limit
            return self.text, ""
        if not related:
            if (not self._other_subject(self.question) and self._covers(self.question)
                    and self._uses_both_values(body) and self.conflicts(body)):
                # A pair of numbers alone doesn't identify a measure. Preserve the wording,
                # but never read the unverified join aloud or carry it as evidence.
                return "", ("Separate readings · I cannot verify that these values cover the same time and measure. "
                            "The zero quote alone has no paired sector reading.")
            if separate_series:
                return "", ""
            if caution := self._dated_caution(body):
                return "", "Separate readings · " + caution
        if not other_evidence:
            checked, note = self._timed_check(body, show_timeline=not related)
            if checked or note:
                return checked, "Separate readings · " + note if note else ""
        if not related:
            return "", ""
        if self._restates_sample(body.strip()):
            return "", f"Separate readings · Sample at {self.sample} — {self._values}"
        if not (_FLAT.search(body) or _FLAT.search(self.question) or _FINISH.search(body)
                or re.search(r"\bquotes?\b", body, re.I)):
            return "", f"Separate readings · Compare only at {self.sample} — {self._values}"
        return "", self.note

    def _uses_both_values(self, words: str) -> bool:
        own = rf"\b{re.escape(self.symbol)}\b\s+(?:(?:was|is|stands?|stood)\s+)?(?:at\s+)?0(?:\.0+)?%"
        peer = rf"\b{re.escape(self.etf)}\b\s+(?:(?:was|is|sits?|sat)\s+)?(?:at\s+)?[+-]?\d+(?:\.\d+)?%"
        return bool(re.search(own, words, re.I) and re.search(peer, words, re.I))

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
        if subject and (_ORDER.search(words) or re.search(
                r"\b(?:close[ds]?|closing|finish\w*|ended|bell|held|compare[ds]?|versus|vs)\b", words, re.I)):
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
        return bool(_AGREES.match(body) and self._plain(body) and self._contrary(self.question, question=True))

    def _contrary(self, text: str, *, question: bool = False) -> bool:
        own = rf"(?:{re.escape(self.symbol)}|it|stock|price|name)"
        separate = _labels(self.quoted) - _labels(self.observed)
        distinguished = re.search(r"\b(?:different|separate|distinct) (?:sessions|observations|snapshots|readings|dates|days|times)\b", text, re.I)
        # Separate claims before checking qualifications. A denial cannot clear the next claim.
        plain = re.sub(r"[*_\x60]", "", text.replace("’", "'").replace("−", "-"))
        for clause in re.split(r"[;\n!]|(?<=\?)|(?<!\bvs)\.(?!\d)|\b(?:but|yet|however|no,)\s+"
                               r"|\band (?=the \w+ (?:is|was|has|had)\b)", plain, flags=re.I):
            if not question and re.search(r'["“”?>]', clause):
                continue
            if not self._plain(clause, question=question) or not self._covers(clause):
                continue
            # Monday's own comparison cannot be contradicted by Friday's. Check a mixed-date
            # assertion only when it actually combines the zero quote and the other leg.
            if _references(clause) & separate and not self._uses_both_values(clause):
                continue
            if self._other_subject(clause) or re.search(
                    r"\b(?:not|never|no(?! loss)|unknown|whether|unverified|unsupported|unconfirmed|cannot)\b|n't\b", clause, re.I):
                continue
            # The nearest named leg can have a number and a timestamp between it and its verb.
            legs = self._legs(clause)
            paired = any(not leg["own"] for leg in legs)
            close = re.search(r"\b(?:close[ds]?|closing|finish(?:ed|ing)?|bell|end(?:ed|ing))\b", clause, re.I)
            zero = _FLAT.search(clause)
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
            direction = _ORDER.search(clause)
            if direction and direction["tied"]:
                if self.gap != 0:
                    return True
            elif direction and (subject := _own_leg(legs, direction.start())) is not None:
                ahead = bool(direction["ahead"])
                if direction["level"]:
                    pair = self.question + " " + clause
                    if (not re.search(r"\b(?:day|change|reading|pass|snapshot)\b", pair, re.I)
                            or re.search(r"\bprice\b", pair, re.I)
                            or not any(leg.start() >= direction.end() and bool(leg["own"]) != subject for leg in legs)):
                        continue
                    ahead = direction["level"].lower() in {"above", "higher"}
                elif re.search(r"\b(?:was|is|were|got)\s+(?:out|under)performed by\b", clause, re.I):
                    ahead = not ahead
                leading = self.gap > 0 if subject else self.gap < 0
                if self.gap == 0 or ahead != leading:
                    return True
            # Compare only a stated spread, never unrelated points (e.g. a score in a second sentence).
            if not (direction or paired or re.search(r"\b(?:gap|lead|margin)\b", clause, re.I)):
                continue
            for match in _POINTS.finditer(clause):
                magnitude = _POINT_WORDS.get(match[1].lower(), match[1])
                if not _fits_precision(abs(Decimal(magnitude)), abs(Decimal(str(self.gap)))):
                    return True
                if magnitude.startswith(("+", "-")) and self.gap != 0:
                    leg = _own_leg(legs, match.start())
                    if leg is not None and (magnitude[0] == "+") != (self.gap > 0 if leg else self.gap < 0):
                        return True
        return False


def _own_leg(legs: list[re.Match], before: int) -> bool | None:
    return next((bool(leg["own"]) for leg in reversed(legs) if leg.end() <= before), None)
