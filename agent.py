#!/usr/bin/env python3
"""Weather Mail Agent: asks 4 details and emails the weather. Run: python agent.py"""

import json
import re
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from getpass import getpass
from html import escape
from urllib.parse import urlencode
from urllib.request import urlopen

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"

MONSOON_GUIDE = (
    ("Before Monsoon", "Mar-May", "Hot and sunny. Carry water and an umbrella."),
    ("Southwest Monsoon", "Jun-Sep", "Rainy in most of India."),
    ("Northeast Monsoon", "Oct-Dec", "Rainy on the Tamil Nadu coast."),
    ("After the Monsoons", "Jan-Feb", "Drier; usually mild and sunny."),
)

DEFAULT_BADGE_STYLE = ("#e2e8f0", "#334155", "#cbd5e1")
CONDITION_BADGE_STYLES = {
    "Sunny / mostly clear": ("#fef3c7", "#92400e", "#fde68a"),
    "Cloudy": ("#e2e8f0", "#334155", "#cbd5e1"),
    "Fog": ("#e2e8f0", "#334155", "#cbd5e1"),
    "Rainy": ("#e0f2fe", "#075985", "#bae6fd"),
    "Snow": ("#e0f2fe", "#075985", "#bae6fd"),
    "Thunderstorm": ("#fee2e2", "#991b1b", "#fecaca"),
}


def get_json(url, params):
    with urlopen(f"{url}?{urlencode(params)}", timeout=15) as response:
        return json.load(response)


def ask_email(label):
    while True:
        address = input(f"{label}: ").strip()
        if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
            return address
        print("Invalid mail address. Try again.")


def ask_location():
    while True:
        name = input("Location (city name): ").split(",")[0].strip()
        if name:
            results = get_json(GEO_URL, {"name": name, "count": 1}).get("results")
            if results:
                place = results[0]
                parts = (place["name"], place.get("admin1"), place.get("country"))
                place["full_name"] = ", ".join(p for p in parts if p)
                print(f"Using: {place['full_name']}")
                return place
        print("Place not found. Try again.")


def describe(code):
    """Turn a WMO weather code into words."""
    if code in (0, 1):
        return "Sunny / mostly clear"
    if code in (2, 3):
        return "Cloudy"
    if code in (45, 48):
        return "Fog"
    if 51 <= code <= 67 or 80 <= code <= 82:
        return "Rainy"
    if 71 <= code <= 77 or code in (85, 86):
        return "Snow"
    if code >= 95:
        return "Thunderstorm"
    return "Unknown"


def precautions(now):
    condition = describe(now["weather_code"])
    temp = now["temperature_2m"]
    tips = []
    if condition == "Rainy":
        tips.append("Rainy: use an umbrella and drink hot water.")
    if condition == "Thunderstorm":
        tips.append("Thunderstorm: stay indoors and away from trees.")
    if condition.startswith("Sunny") and now["is_day"]:
        tips.append("Sunny: use an umbrella to block the sunlight.")
    if temp >= 32:
        tips.append("Hot: drink plenty of water and avoid the midday sun.")
    if temp <= 18:
        tips.append("Cold: wear warm clothes; a hot water bottle can help.")
    return tips or ["The weather is comfortable. No special care needed."]


def _safe_item(values, index):
    return values[index] if index < len(values) else None


def _make_timeline_entry(time_text, label, kind, temp, humidity, rain, wind, code):
    return {
        "time": time_text,
        "label": label,
        "kind": kind,
        "weather": describe(code) if code is not None else "Unknown",
        "temp": f"{temp} °C" if temp is not None else "-",
        "humidity": f"{humidity} %" if humidity is not None else "-",
        "rain": f"{rain} mm" if rain is not None else "-",
        "wind": f"{wind} km/h" if wind is not None else "-",
    }


def _format_timeline_time(dt, current_dt):
    if dt.date() != current_dt.date():
        return dt.strftime("%b %d, %H:%M")
    return dt.strftime("%H:%M")


def _build_hourly_timeline(data):
    """Build ordered hourly weather entries: past 5h, current, and next 5h."""
    now = data["current"]
    hourly = data.get("hourly") or {}
    times = hourly.get("time") or []
    if not times:
        return []

    current_dt = datetime.fromisoformat(now["time"])
    current_hour = current_dt.replace(minute=0, second=0, microsecond=0)
    temps = hourly.get("temperature_2m", [])
    humidities = hourly.get("relative_humidity_2m", [])
    rains = hourly.get("precipitation", [])
    winds = hourly.get("wind_speed_10m", [])
    codes = hourly.get("weather_code", [])

    past = []
    future = []
    for i, time_str in enumerate(times):
        entry_dt = datetime.fromisoformat(time_str)
        if entry_dt == current_hour:
            continue
        offset = round((entry_dt - current_hour).total_seconds() / 3600)
        is_past = entry_dt < current_hour
        entry = _make_timeline_entry(
            _format_timeline_time(entry_dt, current_dt),
            f"Previous ({offset}h)" if is_past else f"Predicted (+{offset}h)",
            "past" if is_past else "predicted",
            _safe_item(temps, i),
            _safe_item(humidities, i),
            _safe_item(rains, i),
            _safe_item(winds, i),
            _safe_item(codes, i),
        )
        (past if is_past else future).append(entry)

    current_entry = _make_timeline_entry(
        current_dt.strftime("%H:%M"),
        "Current (Now)",
        "current",
        now.get("temperature_2m"),
        now.get("relative_humidity_2m"),
        now.get("precipitation"),
        now.get("wind_speed_10m"),
        now.get("weather_code"),
    )
    return [*past[-5:], current_entry, *future[:5]]


def build_report(place):
    """Fetch current and hourly weather and return a structured report dictionary."""
    data = get_json(WEATHER_URL, {
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "current": "temperature_2m,relative_humidity_2m,precipitation,"
                   "wind_speed_10m,weather_code,is_day",
        "hourly": "temperature_2m,relative_humidity_2m,precipitation,"
                  "wind_speed_10m,weather_code",
        "past_hours": 6,
        "forecast_hours": 7,
        "timezone": "auto",
    })
    now = data["current"]
    observed_time = f"{now['time'].replace('T', ' ')} ({data['timezone']})"
    return {
        "location": place["full_name"],
        "time": observed_time,
        "weather": describe(now["weather_code"]),
        "details": [
            ("Location", place["full_name"]),
            ("Latitude", str(place["latitude"])),
            ("Longitude", str(place["longitude"])),
            ("Time", observed_time),
        ],
        "metrics": [
            ("Temp", f"{now['temperature_2m']} °C"),
            ("Humidity", f"{now['relative_humidity_2m']} %"),
            ("Rain", f"{now['precipitation']} mm"),
            ("Wind", f"{now['wind_speed_10m']} km/h"),
        ],
        "precautions": precautions(now),
        "timeline": _build_hourly_timeline(data),
        "monsoon_guide": list(MONSOON_GUIDE) if place.get("country_code") == "IN" else [],
    }


def _format_kv_lines(pairs):
    width = max(len(label) for label, _ in pairs)
    return [f"{label:<{width}} : {value}" for label, value in pairs]


def _format_table_lines(headers, rows):
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows))
        for i in range(len(headers))
    ]
    fmt = " | ".join(f"{{:<{w}}}" for w in widths)
    return [fmt.format(*headers), "-+-".join("-" * w for w in widths), *(fmt.format(*row) for row in rows)]


def format_text_report(report):
    """Render the structured weather report as clean plain text."""
    weather_rows = [("Weather", report["weather"]), *report["metrics"]]
    lines = [
        "CURRENT WEATHER REPORT",
        "=" * 48,
        "",
        "CURRENT WEATHER",
        "-" * 15,
        *_format_kv_lines(weather_rows),
        "",
        "LOCATION & OBSERVATION",
        "-" * 22,
        *_format_kv_lines(report["details"]),
        "",
        "HOW TO PREVENT PROBLEMS IN THIS WEATHER",
        "-" * 39,
        *(f"* {tip}" for tip in report["precautions"]),
    ]
    if report["timeline"]:
        timeline_rows = [
            (e["time"], e["label"], e["weather"], e["temp"], e["humidity"], e["rain"], e["wind"])
            for e in report["timeline"]
        ]
        lines += [
            "",
            "5-HOUR PAST & PREDICTED WEATHER",
            "-" * 31,
            *_format_table_lines(
                ("Time", "Window", "Weather", "Temp", "Humidity", "Rain", "Wind"),
                timeline_rows,
            ),
        ]
    if report["monsoon_guide"]:
        guide_rows = [(f"{season} ({period})", summary) for season, period, summary in report["monsoon_guide"]]
        lines += [
            "",
            "MONSOON GUIDE (general pattern, not a forecast)",
            "-" * 48,
            *(f"* {line}" for line in _format_kv_lines(guide_rows)),
        ]
    return "\n".join(lines)


def _format_tip_html(tip):
    if ":" in tip:
        head, tail = tip.split(":", 1)
        return f"<strong>{escape(head)}:</strong>{escape(tail)}"
    return escape(tip)


def _render_metrics_html(metrics):
    cells = []
    for label, value in metrics:
        cells.append(
            f'<td width="25%" valign="top" style="padding:12px 10px;'
            f'border:1px solid #e2e8f0;background-color:#ffffff;text-align:center;">'
            f'<div style="font-size:11px;font-weight:700;letter-spacing:0.6px;'
            f'text-transform:uppercase;color:#64748b;margin-bottom:4px;">{escape(label)}</div>'
            f'<div style="font-size:16px;font-weight:700;color:#0f172a;">{escape(value)}</div>'
            f"</td>"
        )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="border-collapse:collapse;width:100%;margin-top:12px;">'
        f'<tr>{"".join(cells)}</tr>'
        "</table>"
    )


def _render_details_html(details):
    rows = []
    for index, (label, value) in enumerate(details):
        bg = "#f8fafc" if index % 2 == 0 else "#ffffff"
        rows.append(
            f'<tr style="background-color:{bg};">'
            f'<td width="32%" style="padding:9px 12px;border:1px solid #e2e8f0;'
            f'font-size:13px;font-weight:600;color:#475569;">{escape(label)}</td>'
            f'<td width="68%" style="padding:9px 12px;border:1px solid #e2e8f0;'
            f'font-size:13px;color:#0f172a;">{escape(value)}</td>'
            f"</tr>"
        )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="border-collapse:collapse;width:100%;">'
        f'{"".join(rows)}'
        "</table>"
    )


def _render_timeline_html(timeline):
    if not timeline:
        return ""
    rows = []
    for index, entry in enumerate(timeline):
        is_current = entry["kind"] == "current"
        bg = "#eff6ff" if is_current else ("#f8fafc" if index % 2 == 1 else "#ffffff")
        label_color = "#0369a1" if is_current else "#64748b"
        label_weight = "700" if is_current else "500"
        rows.append(
            f'<tr style="background-color:{bg};">'
            f'<td style="padding:8px 10px;border:1px solid #e2e8f0;white-space:nowrap;">'
            f'<div style="font-size:13px;font-weight:700;color:#0f172a;">{escape(entry["time"])}</div>'
            f'<div style="font-size:11px;font-weight:{label_weight};color:{label_color};">'
            f'{escape(entry["label"])}</div>'
            f"</td>"
            f'<td style="padding:8px 10px;border:1px solid #e2e8f0;font-size:13px;'
            f'color:#334155;">{escape(entry["weather"])}</td>'
            f'<td align="right" style="padding:8px 10px;border:1px solid #e2e8f0;font-size:13px;'
            f'font-weight:600;color:#0f172a;white-space:nowrap;">{escape(entry["temp"])}</td>'
            f'<td align="right" style="padding:8px 10px;border:1px solid #e2e8f0;font-size:13px;'
            f'color:#475569;white-space:nowrap;">{escape(entry["humidity"])}</td>'
            f'<td align="right" style="padding:8px 10px;border:1px solid #e2e8f0;font-size:13px;'
            f'color:#475569;white-space:nowrap;">{escape(entry["rain"])}</td>'
            f'<td align="right" style="padding:8px 10px;border:1px solid #e2e8f0;font-size:13px;'
            f'color:#475569;white-space:nowrap;">{escape(entry["wind"])}</td>'
            f"</tr>"
        )
    return (
        '<tr><td style="padding:0 24px 20px 24px;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:0.8px;'
        'text-transform:uppercase;color:#475569;margin-bottom:4px;">'
        "5-Hour Past &amp; Predicted Weather</div>"
        '<div style="font-size:12px;color:#64748b;margin-bottom:10px;">'
        "Previous 5 hours, current observation, and next 5-hour forecast</div>"
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="border-collapse:collapse;width:100%;">'
        '<tr style="background-color:#f1f5f9;">'
        '<th align="left" style="padding:8px 10px;border:1px solid #e2e8f0;'
        'font-size:12px;font-weight:700;color:#334155;">Time</th>'
        '<th align="left" style="padding:8px 10px;border:1px solid #e2e8f0;'
        'font-size:12px;font-weight:700;color:#334155;">Weather</th>'
        '<th align="right" style="padding:8px 10px;border:1px solid #e2e8f0;'
        'font-size:12px;font-weight:700;color:#334155;">Temp</th>'
        '<th align="right" style="padding:8px 10px;border:1px solid #e2e8f0;'
        'font-size:12px;font-weight:700;color:#334155;">Humidity</th>'
        '<th align="right" style="padding:8px 10px;border:1px solid #e2e8f0;'
        'font-size:12px;font-weight:700;color:#334155;">Rain</th>'
        '<th align="right" style="padding:8px 10px;border:1px solid #e2e8f0;'
        'font-size:12px;font-weight:700;color:#334155;">Wind</th>'
        "</tr>"
        f'{"".join(rows)}'
        "</table>"
        "</td></tr>"
    )


def _render_monsoon_html(guide):
    if not guide:
        return ""
    rows = []
    for index, (season, period, summary) in enumerate(guide):
        bg = "#f8fafc" if index % 2 == 1 else "#ffffff"
        rows.append(
            f'<tr style="background-color:{bg};">'
            f'<td style="padding:9px 10px;border:1px solid #e2e8f0;font-size:13px;'
            f'font-weight:600;color:#0f172a;">{escape(season)}</td>'
            f'<td style="padding:9px 10px;border:1px solid #e2e8f0;font-size:13px;'
            f'color:#475569;white-space:nowrap;">{escape(period)}</td>'
            f'<td style="padding:9px 10px;border:1px solid #e2e8f0;font-size:13px;'
            f'color:#334155;">{escape(summary)}</td>'
            f"</tr>"
        )
    return (
        '<tr><td style="padding:0 24px 20px 24px;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:0.8px;'
        'text-transform:uppercase;color:#475569;margin-bottom:4px;">Monsoon Guide</div>'
        '<div style="font-size:12px;color:#64748b;margin-bottom:10px;">'
        'General pattern, not a forecast</div>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="border-collapse:collapse;width:100%;">'
        '<tr style="background-color:#f1f5f9;">'
        '<th align="left" style="padding:8px 10px;border:1px solid #e2e8f0;'
        'font-size:12px;font-weight:700;color:#334155;">Season</th>'
        '<th align="left" style="padding:8px 10px;border:1px solid #e2e8f0;'
        'font-size:12px;font-weight:700;color:#334155;">Period</th>'
        '<th align="left" style="padding:8px 10px;border:1px solid #e2e8f0;'
        'font-size:12px;font-weight:700;color:#334155;">Typical Pattern</th>'
        "</tr>"
        f'{"".join(rows)}'
        "</table>"
        "</td></tr>"
    )


def format_html_report(report):
    """Render the structured weather report as an email-safe HTML document."""
    bg, fg, border = CONDITION_BADGE_STYLES.get(report["weather"], DEFAULT_BADGE_STYLE)
    tip_items = "".join(
        f'<li style="margin:4px 0;font-size:13px;line-height:1.5;color:#0f172a;">'
        f"{_format_tip_html(tip)}</li>"
        for tip in report["precautions"]
    )
    font = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif"
    return (
        "<!DOCTYPE html>"
        '<html lang="en">'
        '<head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1.0"></head>'
        f'<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:{font};">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="background-color:#f1f5f9;padding:24px 12px;">'
        '<tr><td align="center">'
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" '
        f'style="max-width:600px;width:100%;background-color:#ffffff;font-family:{font};'
        'border:1px solid #cbd5e1;border-radius:10px;overflow:hidden;">'
        '<tr><td style="background-color:#0f2942;padding:20px 24px;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:1.2px;'
        'text-transform:uppercase;color:#93c5fd;margin-bottom:6px;">'
        "Current Weather Report</div>"
        f'<div style="font-size:20px;font-weight:700;color:#ffffff;line-height:1.3;">'
        f'{escape(report["location"])}</div>'
        f'<div style="font-size:13px;color:#cbd5e1;margin-top:4px;">'
        f'{escape(report["time"])}</div>'
        "</td></tr>"
        '<tr><td style="background-color:#f8fafc;padding:18px 24px;'
        'border-bottom:1px solid #e2e8f0;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:0.8px;'
        'text-transform:uppercase;color:#475569;margin-bottom:8px;">Current Conditions</div>'
        f'<span style="display:inline-block;padding:5px 12px;border-radius:999px;'
        f'background-color:{bg};color:{fg};border:1px solid {border};'
        f'font-size:13px;font-weight:600;">{escape(report["weather"])}</span>'
        f'{_render_metrics_html(report["metrics"])}'
        "</td></tr>"
        '<tr><td style="padding:20px 24px;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:0.8px;'
        'text-transform:uppercase;color:#475569;margin-bottom:10px;">'
        "Location &amp; Observation</div>"
        f'{_render_details_html(report["details"])}'
        "</td></tr>"
        '<tr><td style="padding:0 24px 20px 24px;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:0.8px;'
        'text-transform:uppercase;color:#475569;margin-bottom:10px;">'
        "How to Prevent Problems in This Weather</div>"
        '<div style="background-color:#f0f9ff;border:1px solid #bae6fd;'
        'border-left:4px solid #0284c7;border-radius:6px;padding:12px 16px;">'
        f'<ul style="margin:0;padding-left:18px;">{tip_items}</ul>'
        "</div>"
        "</td></tr>"
        f'{_render_timeline_html(report["timeline"])}'
        f'{_render_monsoon_html(report["monsoon_guide"])}'
        '<tr><td style="background-color:#f8fafc;border-top:1px solid #e2e8f0;'
        'padding:12px 24px;font-size:12px;color:#64748b;">'
        "Weather Mail Agent &middot; Data via Open-Meteo"
        "</td></tr>"
        "</table>"
        "</td></tr>"
        "</table>"
        "</body></html>"
    )


def send_mail(sender, password, receiver, place, report):
    message = EmailMessage()
    message["Subject"] = f"Weather report: {place['full_name']}"
    message["From"] = sender
    message["To"] = receiver
    message.set_content(format_text_report(report))
    message.add_alternative(format_html_report(report), subtype="html")
    context = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context, timeout=20) as server:
        server.login(sender, password)
        server.send_message(message)


def main():
    print("=== WEATHER MAIL AGENT ===")
    try:
        sender = ask_email("Sender mail (Gmail)")
        password = getpass("App lock (Gmail App Password, hidden): ").replace(" ", "")
        place = ask_location()
        receiver = ask_email("Receiver mail")
        print("Sending...")
        send_mail(sender, password, receiver, place, build_report(place))
        print(f"Mail sent to {receiver}")
    except smtplib.SMTPAuthenticationError:
        print("NOT SENT: login failed. Use a Gmail App Password, not your normal password.")
    except (OSError, smtplib.SMTPException) as error:
        print(f"NOT SENT: {error}")
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled. Mail not sent.")


if __name__ == "__main__":
    main()