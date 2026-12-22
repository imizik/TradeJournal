"""
Robinhood email parser.

Handles two email types:
  - "Option order executed" -> ParsedFill with instrument_type="option"
  - "Your order has been executed" -> ParsedFill with instrument_type="stock"

  - "Option Order Executed" naming a 2-Option Strategy -> ParsedRoll (no legs or leg prices in it)

All other subjects are silently ignored.
"""

import re
from calendar import isleap
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

_TICKER = r"([A-Z]+(?:\.[A-Z]+)?)"  # a share class keeps its suffix: BRK.B

_OPT_FILL_RE = re.compile(
    rf"to (buy|sell) ([\d,]+) contracts? of {_TICKER} \$([\d,]+\.?\d*) (Call|Put) (\d{{1,2}}/\d{{1,2}}(?:/(?:\d{{4}}|\d{{2}}))?)",
    re.IGNORECASE,
)
_OPT_PRICE_RE = re.compile(r"average price of \$([\d,]+\.?\d*) per contract", re.IGNORECASE)

# Robinhood changed the option confirmation wording on 2026-09-18. The sentence
# still reads "average price of $X per contract", but X is now the per-share
# premium ($3.30) where it used to be the per-contract total ($785.00). Fills
# store option price as dollars per contract, so emails executed on or after
# the switch need the x100 multiplier. Older emails (including anything
# re-imported during a resync) must keep their literal value — pre-switch
# totals under $100 are common and would otherwise be inflated 100x.
_PER_SHARE_PRICE_FROM = date(2026, 9, 18)

_STK_FILL_RE = re.compile(
    rf"to (buy|sell) ([\d,]+\.?\d*) shares? of {_TICKER}",
    re.IGNORECASE,
)
_STK_DOLLAR_RE = re.compile(
    rf"to (buy|sell) \$([\d,]+\.?\d*) of {_TICKER}",
    re.IGNORECASE,
)
_STK_PAID_SHARES_RE = re.compile(
    r"for ([\d,]+\.?\d*) shares?",
    re.IGNORECASE,
)
_STK_PRICE_RE = re.compile(
    r"average price of \$([\d,]+\.?\d*)(?!\s*per contract)",
    re.IGNORECASE,
)

_DATETIME_RE = re.compile(
    r"on ([A-Za-z]+ \d{1,2}, \d{4}) at (\d{1,2}:\d{2} [AP]M) ET",
    re.IGNORECASE,
)

_ROLL_RE = re.compile(
    rf"order for (\d+) {_TICKER} 2-Option Strateg(?:y|ies) executed at an average price of \$([\d,]+\.?\d*) "
    r"for a total of \$([\d,]+\.?\d*)",
    re.IGNORECASE,
)

_ACCOUNT_LAST4_RE = re.compile(r"\([^0-9]*(\d{4})\)")
_ACCOUNT_TYPE_RE = re.compile(r"(Roth IRA|Individual|Traditional IRA|Brokerage)", re.IGNORECASE)

_ACCOUNT_TYPE_MAP = {
    "roth ira": "roth_ira",
    "individual": "individual",
    "traditional ira": "traditional_ira",
    "brokerage": "individual",
}

OPTION_SUBJECT = "Option order executed"
OPTION_PARTIAL_SUBJECT = "Option order partially executed"
STOCK_SUBJECT = "Your order has been executed"
ROLL_SUBJECT = "Option Order Executed"
OPTION_SUBJECTS = (OPTION_SUBJECT,)  # Skip partial-fill emails — they report cumulative
# counts that duplicate the complete-fill email. See scripts/find_phantoms.py.

@dataclass
class ParsedFill:
    ticker: str
    side: str
    contracts: Decimal
    price: Decimal
    executed_at: datetime
    instrument_type: str
    raw_email_id: str
    account_last4: str
    account_type: str
    option_type: str | None = None
    strike: Decimal | None = None
    expiration: date | None = None


@dataclass
class ParsedRoll:
    ticker: str
    contracts: Decimal
    net_per_contract: Decimal  # the email's total / quantity: dollars per contract, unaffected by the price-format switch
    credit_mentioned: bool
    executed_at: datetime
    raw_email_id: str


class EmailParseError(Exception):
    pass


def _to_decimal(value: str) -> Decimal:
    return Decimal(value.replace(",", ""))


def parse_option_email(subject: str, body: str, imap_uid: str) -> ParsedFill | ParsedRoll | None:
    s = subject.strip()
    if s == ROLL_SUBJECT:
        return _parse_roll(body, imap_uid)
    if s in OPTION_SUBJECTS:
        return _parse_option(body, imap_uid)
    if s == STOCK_SUBJECT:
        return _parse_stock(body, imap_uid)
    return None


def _parse_roll(body: str, imap_uid: str) -> ParsedRoll | None:
    match = _ROLL_RE.search(body)
    if not match:
        if "2-Option Strateg" in body:
            raise EmailParseError(f"Could not parse two-leg order from email uid={imap_uid!r}")
        return None  # this subject on anything else stays ignored, as before
    dt_match = _DATETIME_RE.search(body)
    if not dt_match:
        raise EmailParseError(f"Could not parse datetime from email uid={imap_uid!r}")
    contracts, price, total = (_to_decimal(match.group(i)) for i in (1, 3, 4))
    # The average is shown to the cent, so several fills can round it by up to half a cent a share.
    if not contracts or abs(contracts * price * 100 - total) > contracts / 2:
        raise EmailParseError(f"Two-leg total does not match its price in email uid={imap_uid!r}")
    return ParsedRoll(ticker=match.group(2).upper(), contracts=contracts, net_per_contract=total / contracts,
                      credit_mentioned="credit" in body[max(0, match.start() - 80):match.end() + 80].lower(),
                      executed_at=_parse_dt(dt_match), raw_email_id=imap_uid)


def _parse_option(body: str, imap_uid: str) -> ParsedFill:
    fill_match = _OPT_FILL_RE.search(body)
    price_match = _OPT_PRICE_RE.search(body)
    dt_match = _DATETIME_RE.search(body)

    if not fill_match:
        raise EmailParseError(f"Could not parse fill line from email uid={imap_uid!r}")
    if not price_match:
        raise EmailParseError(f"Could not parse price from email uid={imap_uid!r}")
    if not dt_match:
        raise EmailParseError(f"Could not parse datetime from email uid={imap_uid!r}")

    action = fill_match.group(1).lower()
    contracts = _to_decimal(fill_match.group(2))
    ticker = fill_match.group(3).upper()
    strike = _to_decimal(fill_match.group(4))
    option_type = fill_match.group(5).lower()
    exp_str = fill_match.group(6)
    executed_at = _parse_dt(dt_match)
    price = _option_price_per_contract(_to_decimal(price_match.group(1)), executed_at.date())
    expiration = _infer_expiration(exp_str, executed_at.date())
    account_last4, account_type = _parse_account(body)
    side = "buy_to_open" if action == "buy" else "sell_to_close"

    return ParsedFill(
        ticker=ticker,
        side=side,
        contracts=contracts,
        price=price,
        executed_at=executed_at,
        instrument_type="option",
        option_type=option_type,
        strike=strike,
        expiration=expiration,
        raw_email_id=imap_uid,
        account_last4=account_last4,
        account_type=account_type,
    )


def _parse_stock(body: str, imap_uid: str) -> ParsedFill:
    fill_match = _STK_FILL_RE.search(body)
    dollar_match = _STK_DOLLAR_RE.search(body) if not fill_match else None
    price_match = _STK_PRICE_RE.search(body)
    dt_match = _DATETIME_RE.search(body)

    if not fill_match and not dollar_match:
        raise EmailParseError(f"Could not parse stock fill from email uid={imap_uid!r}")
    if not price_match:
        raise EmailParseError(f"Could not parse stock price from email uid={imap_uid!r}")
    if not dt_match:
        raise EmailParseError(f"Could not parse datetime from email uid={imap_uid!r}")

    if fill_match:
        action = fill_match.group(1).lower()
        shares = _to_decimal(fill_match.group(2))
        ticker = fill_match.group(3).upper()
    else:
        action = dollar_match.group(1).lower()  # type: ignore[union-attr]
        ticker = dollar_match.group(3).upper()  # type: ignore[union-attr]
        paid_match = _STK_PAID_SHARES_RE.search(body)
        if not paid_match:
            raise EmailParseError(f"Could not parse share count from email uid={imap_uid!r}")
        shares = _to_decimal(paid_match.group(1))
    price = _to_decimal(price_match.group(1))

    executed_at = _parse_dt(dt_match)
    account_last4, account_type = _parse_account(body)
    side = "buy" if action == "buy" else "sell"

    return ParsedFill(
        ticker=ticker,
        side=side,
        contracts=shares,
        price=price,
        executed_at=executed_at,
        instrument_type="stock",
        raw_email_id=imap_uid,
        account_last4=account_last4,
        account_type=account_type,
    )


def _option_price_per_contract(price: Decimal, executed_on: date) -> Decimal:
    """Normalize the quoted option price to dollars per contract."""
    if executed_on >= _PER_SHARE_PRICE_FROM:
        return price * Decimal("100")
    return price


def _parse_dt(dt_match: re.Match) -> datetime:
    dt = datetime.strptime(f"{dt_match.group(1)} {dt_match.group(2)}", "%B %d, %Y %I:%M %p")
    return dt.replace(tzinfo=ET)


def _parse_account(body: str) -> tuple[str, str]:
    last4_match = _ACCOUNT_LAST4_RE.search(body)
    type_match = _ACCOUNT_TYPE_RE.search(body)
    account_type = _ACCOUNT_TYPE_MAP.get(type_match.group(1).lower(), "individual") if type_match else "unknown"
    account_last4 = last4_match.group(1) if last4_match else ""
    return account_last4, account_type


def _infer_expiration(exp_str: str, execution_date: date) -> date:
    """The email's own year when it gives one, else the next such date on or after the order."""
    month, day, *given = (int(x) for x in exp_str.split("/"))
    if given:
        return date(given[0] + 2000 if given[0] < 100 else given[0], month, day)
    year = execution_date.year
    if (month, day) < (execution_date.month, execution_date.day):
        year += 1
    if (month, day) == (2, 29):
        while not isleap(year):
            year += 1
    return date(year, month, day)
