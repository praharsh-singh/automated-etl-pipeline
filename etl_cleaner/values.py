"""Read one written value: a number with a currency sign, or a date. Nothing is guessed."""
import re
from datetime import datetime

# How numbers can be written, named by example: (whole part, thousands separator, decimal point).
SPACE = "[ \u00a0\u202f]"
NUMBER_STYLES = {
    "1234.56": (r"[0-9]+", "", "."),
    "1,234.56": (r"[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+", ",", "."),
    "1,23,456.78": (r"[0-9]{1,2}(?:,[0-9]{2})*,[0-9]{3}|[0-9]+", ",", "."),
    "1.234,56": (r"[0-9]{1,3}(?:\.[0-9]{3})+|[0-9]+", ".", ","),
    "1 234,56": (rf"[0-9]{{1,3}}(?:{SPACE}[0-9]{{3}})+|[0-9]+", " ", ","),
}
DEFAULT_STYLE = "1234.56"

DAY_FIRST, MONTH_FIRST = "day first", "month first"
DATE_ORDERS = (DAY_FIRST, MONTH_FIRST)
MONTHS = {name: number for number, names in enumerate([
    "january jan", "february feb", "march mar", "april apr", "may", "june jun", "july jul", "august aug",
    "september sep sept", "october oct", "november nov", "december dec"], start=1) for name in names.split()}

TIME = r"(?:[ T]+(?P<hour>[0-9]{1,2}):(?P<minute>[0-9]{2})(?::(?P<second>[0-9]{2})(?:\.(?P<part>[0-9]{1,6}))?)?(?: ?(?P<half>[ap]m))?)?"
YEAR_FIRST = re.compile(r"(?P<year>[0-9]{4})([-/.])(?P<month>[0-9]{1,2})\2(?P<day>[0-9]{1,2})" + TIME, re.I)
NUMERIC = re.compile(r"(?P<first>[0-9]{1,2})([-/.])(?P<second_number>[0-9]{1,2})\2(?P<year>[0-9]{4})" + TIME, re.I)
SHORT_YEAR = re.compile(r"[0-9]{1,2}([-/.])[0-9]{1,2}\1[0-9]{2}" + TIME, re.I)
DAY_NAME = re.compile(r"(?P<day>[0-9]{1,2})[- /](?P<name>[a-z]+)\.?,?[- /](?P<year>[0-9]{4})" + TIME, re.I)
NAME_DAY = re.compile(r"(?P<name>[a-z]+)\.? (?P<day>[0-9]{1,2}),? (?P<year>[0-9]{4})" + TIME, re.I)


def number_reader(style: str, currency: tuple[str, ...]):
    """Return a function that turns written numbers into plain text such as -1234.56, or None."""
    whole, _, point = NUMBER_STYLES[style]
    # Longer signs first, so that "Rs." is not read as "Rs" with a dot left over.
    sign = "|".join(re.escape(c) for c in sorted(currency, key=len, reverse=True))
    money = f"(?:{sign})" if sign else "(?!)"  # (?!) never matches
    pattern = re.compile(
        rf"(?P<minus1>[+\-\u2212]?)\s*(?P<money1>{money}\s*)?(?P<minus2>[+\-\u2212]?)"
        rf"(?:(?P<whole>{whole})(?:{re.escape(point)}(?P<part>[0-9]*))?|{re.escape(point)}(?P<only>[0-9]+))"
        rf"(?P<money2>\s*{money})?", re.IGNORECASE)

    def read(text: str) -> str | None:
        found = pattern.fullmatch(text)
        if not found or (found["money1"] and found["money2"]) or (found["minus1"] and found["minus2"]):
            return None
        digits = re.sub(r"[^0-9]", "", found["whole"] or "") or "0"
        part = found["part"] or found["only"] or ""
        minus = "-" if (found["minus1"] or found["minus2"]) in ("-", "\u2212") else ""
        return minus + digits + (f".{part}" if part else "")

    return read


def read_date(text: str, order: str | None) -> datetime | str:
    """Return the date, or a text that says why it cannot be read."""
    found = YEAR_FIRST.fullmatch(text)
    if found:
        month, day = int(found["month"]), int(found["day"])
    elif found := NUMERIC.fullmatch(text):
        if order is None:
            return "could be day first or month first; set 'order' in the settings"
        month, day = int(found["second_number"]), int(found["first"])
        if order == MONTH_FIRST:
            month, day = day, month
    elif found := DAY_NAME.fullmatch(text) or NAME_DAY.fullmatch(text):
        month, day = MONTHS.get(found["name"].lower(), 0), int(found["day"])
    elif SHORT_YEAR.fullmatch(text):
        return "has a year of two digits"
    else:
        return "is not a date"

    hour = int(found["hour"] or 0)
    if found["half"]:
        if not 1 <= hour <= 12:
            return "is not a date"
        hour = hour % 12 + (12 if found["half"].lower() == "pm" else 0)
    try:
        return datetime(int(found["year"]), month, day, hour, int(found["minute"] or 0),
                        int(found["second"] or 0), int((found["part"] or "0").ljust(6, "0")))
    except ValueError:
        return f"is not a real {order} date" if order and NUMERIC.fullmatch(text) else "is not a real date"


def date_text(value: datetime) -> str:
    """2024-03-05, with the time only when there is one."""
    if (value.hour, value.minute, value.second, value.microsecond) == (0, 0, 0, 0):
        return value.date().isoformat()
    return value.isoformat(sep=" ")
