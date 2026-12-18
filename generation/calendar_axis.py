"""Daily temporal axes. Keep the calendar value independent of the tick label."""

from datetime import date

MONTH_DAY = "%m-%d"
ISO_DATE = "%Y-%m-%d"
SHORT_LABEL = "%b %d"
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def day_ir(value, *, yearless):
    """Normalize daily observations, including legacy 'Jun 12' or hidden ISO years."""
    if not yearless:
        return date.fromisoformat(value).isoformat()
    if value[:3] in _MONTHS:
        value = f"{_MONTHS.index(value[:3]) + 1:02d}-{int(value[4:]):02d}"
    if len(value) == 5:
        # Use a leap year only for validating the month/day pair.
        value = "2000-" + value
    return date.fromisoformat(value).isoformat()[5:]


def normalize_daily_axis(spec, axis="x", *, drawing=False):
    """Apply one calendar convention across all tables on a shared axis."""
    channel = spec["encoding"][axis]
    if channel["type"] != "temporal":
        return
    field = channel["field"]
    first = spec["data"]["values"][0][field]
    label = (channel.get("axis") or {}).get("format")
    yearless = label in (MONTH_DAY, SHORT_LABEL) or len(first) == 5 or first[:3] in _MONTHS
    for view in [spec, *spec.get("layer", [])]:
        data = view.get("data")
        if not data:
            continue
        for row in data["values"]:
            row[field] = day_ir(row[field], yearless=yearless)
        if drawing and yearless:
            data.setdefault("format", {}).setdefault("parse", {})[field] = f"utc:'{MONTH_DAY}'"
    if drawing:
        channel.setdefault("scale", {})["type"] = "utc"
        channel.setdefault("axis", {}).setdefault("format", SHORT_LABEL if yearless else ISO_DATE)
