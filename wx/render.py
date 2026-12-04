"""Turn a report into display text, an HTML page fragment, and a plain-text email.

Every value from outside (API data, Gemini text) is escaped before it goes into HTML.
"""
from __future__ import annotations

from html import escape

ROWS = [
    ("temperature", "Temperature"),
    ("wind", "Wind speed"),
    ("visibility", "Visibility"),
    ("uv", "UV"),
    ("humidity", "Humidity"),
    ("rain", "Rain"),
    ("snow", "Snow"),
    ("road", "Suggested road conditions"),
    ("dressing", "Suggested dressing"),
    ("accessories", "Suggested accessories to carry"),
]
FACT_ROWS = {"temperature", "wind", "visibility", "uv", "humidity", "rain", "snow"}


def show_fact(name: str, fact: dict | None) -> str:
    """One fact as text. Missing facts say why."""
    if not fact:
        return "Not available"
    if fact.get("status") != "ok":
        return f"Not available ({fact.get('reason', 'no data')})"
    if name == "temperature":
        text = (f"{fact['low']} °F" if fact["low"] == fact["high"]
                else f"{fact['low']} to {fact['high']} °F")
        if fact.get("feels_like_low") is not None:
            text += f" (feels like {fact['feels_like_low']} °F)"
    elif name == "wind":
        text = f"{fact['sustained_max']} mph"
        if fact.get("gust_max") is not None:
            text += f", gusts to {fact['gust_max']} mph"
    elif name == "visibility":
        text = f"{fact['lowest']} miles at worst ({fact['level']})"
    elif name == "uv":
        text = f"{fact['peak']} ({fact['level']})"
    elif name == "humidity":
        text = f"{fact['average']} % (range {fact['low']} to {fact['high']} %)"
    elif name in ("rain", "snow"):
        parts = [fact["category"]]
        if fact.get("chance_max") is not None:
            parts.append(f"chance up to {fact['chance_max']} %")
        if fact.get("total") is not None:
            parts.append(f"{fact['total']} in")
        text = parts[0] + (f" ({', '.join(parts[1:])})" if len(parts) > 1 else "")
    else:
        raise KeyError(name)
    if fact.get("note"):
        text += f" [{fact['note']}]"
    return text


def cell(report: dict, period: str, row: str) -> tuple[str, str]:
    """(text, source) for one cell of the report."""
    data = report["periods"][period]
    if data.get("status") != "ok":
        return data.get("message", "Not available"), ""
    if row in FACT_ROWS:
        fact = data["items"].get(row)
        return show_fact(row, fact), (fact or {}).get("source", "")
    advice = (report.get("advice") or {}).get(period)
    if not advice:
        return "Not available", ""
    label = "Gemini" if report.get("advice_source") == "gemini" else "Rule-based (Gemini unavailable)"
    return advice[row], label


def render_html(report: dict) -> str:
    """The report table as an HTML fragment. Every piece of text is escaped."""
    head = (f"<h2>{escape(report['city'])}, {escape(report['state'])} "
            f"{escape(report['zip'])}, {escape(report['date'])}</h2>")
    rows = []
    for key, label in ROWS:
        cells = []
        for period in ("morning", "night"):
            text, source = cell(report, period, key)
            small = f"<br><small>Source: {escape(source)}</small>" if source else ""
            cells.append(f"<td>{escape(text)}{small}</td>")
        rows.append(f"<tr><th>{escape(label)}</th>{''.join(cells)}</tr>")
    table = ("<table><thead><tr><th></th><th>Morning (6 to noon)</th><th>Night (6 pm to midnight)</th>"
             "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>")
    times = f"<p><small>Times are local ({escape(report['time_zone'])}).</small></p>"
    credits = "".join(f"<li>{escape(a)}</li>" for a in report.get("attribution", []))
    return head + table + times + f"<ul class='credits'>{credits}</ul>"


def render_text(report: dict) -> str:
    """Plain-text version for email: each row is a label with a Morning line and a Night line."""
    lines = [f"Weather report for {report['city']}, {report['state']} {report['zip']} on {report['date']}",
             f"Times are local ({report['time_zone']}).", ""]
    for key, label in ROWS:
        lines.append(label)
        for period, name in (("morning", "Morning"), ("night", "Night")):
            text, source = cell(report, period, key)
            lines.append(f"  {name}: {text}" + (f"  (source: {source})" if source else ""))
        lines.append("")
    lines.extend(report.get("attribution", []))
    return "\n".join(lines)
