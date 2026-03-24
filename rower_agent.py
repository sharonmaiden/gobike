#!/usr/bin/env python3
"""
🚴 Agent Rowerowy — Tłuczań
Pobiera prognozę pogody z Open-Meteo i wysyła raport e-mailem przez Gmail.

Uruchamianie:
    python rower_agent.py

Automatyzacja (cron):
    0 7 * * * /usr/bin/python3 /path/to/rower_agent.py

Wymagania:
    pip install requests

Konfiguracja:
    Uzupełnij sekcję CONFIG poniżej lub ustaw zmienne środowiskowe:
    GMAIL_USER, GMAIL_APP_PASSWORD, REPORT_EMAIL
"""

import os
import sys
import json
import smtplib
import requests
from datetime import datetime, timezone, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# ─────────────────────────────────────────────
# KONFIGURACJA — uzupełnij przed uruchomieniem
# ─────────────────────────────────────────────
CONFIG = {
    # Twój adres Gmail (nadawca)
    "gmail_user": os.getenv("GMAIL_USER", "twoj.adres@gmail.com"),

    # Hasło aplikacji Gmail (NIE zwykłe hasło!)
    # Generuj: https://myaccount.google.com/apppasswords
    # (wymagane: włącz 2FA na koncie Google)
    "gmail_app_password": os.getenv("GMAIL_APP_PASSWORD", "xxxx xxxx xxxx xxxx"),

    # Adres odbiorcy raportu
    "report_email": os.getenv("REPORT_EMAIL", "joanna.kubarek@gmail.com"),

    # Lokalizacja: Tłuczań, gmina Brzeźnica
    "lat": 49.953,
    "lon": 19.576,
    "location_name": "Tłuczań",

    # Kryteria rowerowe
    "min_temp_c": 8,       # minimalna temperatura
    "max_wind_kmh": 35,    # maksymalna prędkość wiatru
    "max_rain_mm": 0.5,    # maksymalne opady (suma)

    # Godzina od której liczymy w dni robocze
    "weekday_hour_from": 16,
}

# WMO weather codes → opis po polsku
WMO_CODES = {
    0: "Bezchmurnie ☀️", 1: "Przeważnie pogodnie 🌤️", 2: "Częściowe zachmurzenie ⛅",
    3: "Zachmurzenie całkowite ☁️", 45: "Mgła 🌫️", 48: "Szron mgielny 🌫️",
    51: "Mżawka słaba 🌦️", 53: "Mżawka umiarkowana 🌦️", 55: "Mżawka gęsta 🌧️",
    61: "Deszcz słaby 🌧️", 63: "Deszcz umiarkowany 🌧️", 65: "Deszcz silny 🌧️",
    71: "Śnieg słaby 🌨️", 73: "Śnieg umiarkowany 🌨️", 75: "Śnieg silny 🌨️",
    80: "Przelotny deszcz słaby 🌦️", 81: "Przelotny deszcz umiarkowany 🌧️",
    82: "Przelotny deszcz silny ⛈️", 95: "Burza ⛈️", 96: "Burza z gradem ⛈️",
}


def fetch_forecast(lat: float, lon: float) -> dict:
    """Pobiera prognozę godzinową z Open-Meteo."""
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,windspeed_10m,precipitation,weathercode",
        "daily": "weathercode,temperature_2m_max,temperature_2m_min,precipitation_sum,windspeed_10m_max",
        "timezone": "Europe/Warsaw",
        "forecast_days": 3,
    }
    resp = requests.get(url, params=params, timeout=15)
    resp.raise_for_status()
    return resp.json()


def get_cycling_window(now: datetime, cfg: dict) -> tuple[list[str], bool, str]:
    """
    Zwraca (lista godzin ISO do analizy, czy_weekend, opis_okna).
    Pn-Pt: od godziny cfg['weekday_hour_from']
    Sob-Nd: cały dzień
    """
    day = now.weekday()  # 0=pon, 5=sob, 6=nd
    is_weekend = day >= 5
    today_str = now.strftime("%Y-%m-%d")

    if is_weekend:
        window_label = "Weekend — ocena całodniowa 🗓️"
        hours = list(range(0, 24))
    else:
        window_label = f"Dzień roboczy — jazda po {cfg['weekday_hour_from']}:00 🕔"
        hours = list(range(cfg["weekday_hour_from"], 24))

    # Buduj pełne timestampy (format Open-Meteo: "2024-03-24T16:00")
    target_hours = {f"{today_str}T{h:02d}:00" for h in hours}
    return target_hours, is_weekend, window_label


def assess_conditions(forecast: dict, target_hours: set, cfg: dict) -> dict:
    """Ocenia warunki rowerowe dla zadanego okna czasowego."""
    hourly = forecast["hourly"]
    times = hourly["time"]

    temps, winds, rains = [], [], []
    wcodes = []

    for i, t in enumerate(times):
        if t in target_hours:
            temps.append(hourly["temperature_2m"][i])
            winds.append(hourly["windspeed_10m"][i])
            rains.append(hourly["precipitation"][i])
            wcodes.append(hourly["weathercode"][i])

    if not temps:
        raise ValueError("Brak danych dla wybranego okna czasowego.")

    avg_temp  = sum(temps) / len(temps)
    max_wind  = max(winds)
    total_rain = sum(rains)
    # Najczęstszy kod pogody
    wmo = max(set(wcodes), key=wcodes.count)
    weather_desc = WMO_CODES.get(wmo, f"Kod {wmo}")

    checks = {
        "temp":  {"ok": avg_temp   >= cfg["min_temp_c"],    "val": f"{avg_temp:.1f}°C",      "thr": f"min {cfg['min_temp_c']}°C"},
        "wind":  {"ok": max_wind   <= cfg["max_wind_kmh"],  "val": f"{max_wind:.0f} km/h",   "thr": f"max {cfg['max_wind_kmh']} km/h"},
        "rain":  {"ok": total_rain <= cfg["max_rain_mm"],   "val": f"{total_rain:.1f} mm",   "thr": f"max {cfg['max_rain_mm']} mm"},
    }

    failed = sum(1 for c in checks.values() if not c["ok"])
    score  = "GO" if failed == 0 else "MAYBE" if failed == 1 else "NO"

    return {
        "score": score,
        "checks": checks,
        "avg_temp": avg_temp,
        "max_wind": max_wind,
        "total_rain": total_rain,
        "weather_desc": weather_desc,
    }


def build_email(result: dict, window_label: str, cfg: dict, now: datetime) -> tuple[str, str]:
    """Buduje temat i treść e-maila."""
    score_labels = {"GO": "JEDŹ! 🚴", "MAYBE": "MOŻE 🤔", "NO": "ZOSTAŃ 🌧️"}
    score_verdicts = {
        "GO":    "✅ ZIELONE ŚWIATŁO — Warunki idealne na rower!",
        "MAYBE": "🟡 UWAGA — Warunki akceptowalne, miej oko na pogodę",
        "NO":    "❌ ZOSTAŃ W DOMU — Dzisiaj lepiej odpuścić rower",
    }

    date_str = now.strftime("%-d %B %Y").lower()
    # Polskie nazwy dni i miesięcy
    PL_DAYS = ["poniedziałek","wtorek","środa","czwartek","piątek","sobota","niedziela"]
    PL_MONTHS = ["","stycznia","lutego","marca","kwietnia","maja","czerwca",
                 "lipca","sierpnia","września","października","listopada","grudnia"]
    date_pl = f"{PL_DAYS[now.weekday()]}, {now.day} {PL_MONTHS[now.month]} {now.year}"

    subject = (
        f"🚴 Raport Rowerowy {cfg['location_name']} — "
        f"{now.strftime('%d.%m.%Y')} — {score_labels[result['score']]}"
    )

    sep = "─" * 50
    rows = ""
    icons = {"temp": "🌡️", "wind": "💨", "rain": "🌧️"}
    labels = {"temp": "Temperatura", "wind": "Wiatr", "rain": "Opady"}
    for key, c in result["checks"].items():
        ok_str = "✓" if c["ok"] else f"✗  (próg: {c['thr']})"
        rows += f"  {icons[key]} {labels[key]:<14} {c['val']:<12} {ok_str}\n"

    body = f"""🚴 RAPORT ROWEROWY — {date_pl.upper()}
{sep}
📍 Lokalizacja : {cfg['location_name']}, gmina Brzeźnica, pow. wadowicki
🌤️  Pogoda       : {result['weather_desc']}
📋 Okno jazdy  : {window_label}

{score_verdicts[result['score']]}

{sep}
📊 TRZY KRYTERIA ROWEROWE:

{rows}
{sep}
⏰ TWOJE OKNO ROWEROWE:
   Poniedziałek – Piątek  →  jazda po {cfg['weekday_hour_from']}:00
   Sobota – Niedziela     →  cały dzień

{sep}
🤖 Agent Rowerowy | open-meteo.com | {now.strftime('%H:%M %Z')}
"""
    return subject, body


def send_email(subject: str, body: str, cfg: dict) -> None:
    """Wysyła e-mail przez Gmail SMTP z hasłem aplikacji."""
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = cfg["gmail_user"]
    msg["To"]      = cfg["report_email"]

    msg.attach(MIMEText(body, "plain", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(cfg["gmail_user"], cfg["gmail_app_password"])
        server.sendmail(cfg["gmail_user"], cfg["report_email"], msg.as_string())


def main():
    cfg = CONFIG
    now = datetime.now()

    print(f"[{now.strftime('%H:%M:%S')}] 🚴 Agent Rowerowy — {cfg['location_name']}")
    print(f"[{now.strftime('%H:%M:%S')}] 🌐 Pobieranie prognozy z Open-Meteo...")

    try:
        forecast = fetch_forecast(cfg["lat"], cfg["lon"])
        print(f"[{now.strftime('%H:%M:%S')}] ✅ Prognoza pobrana")
    except Exception as e:
        print(f"[{now.strftime('%H:%M:%S')}] ❌ Błąd pobierania: {e}")
        sys.exit(1)

    target_hours, is_weekend, window_label = get_cycling_window(now, cfg)

    try:
        result = assess_conditions(forecast, target_hours, cfg)
    except Exception as e:
        print(f"[{now.strftime('%H:%M:%S')}] ❌ Błąd oceny: {e}")
        sys.exit(1)

    score_emoji = {"GO": "🟢", "MAYBE": "🟡", "NO": "🔴"}[result["score"]]
    print(f"[{now.strftime('%H:%M:%S')}] {score_emoji} Ocena: {result['score']}")
    print(f"  🌡️  {result['avg_temp']:.1f}°C  |  💨 {result['max_wind']:.0f} km/h  |  🌧️ {result['total_rain']:.1f} mm")

    subject, body = build_email(result, window_label, cfg, now)

    print(f"[{now.strftime('%H:%M:%S')}] 📧 Wysyłam raport → {cfg['report_email']}...")
    try:
        send_email(subject, body, cfg)
        print(f"[{now.strftime('%H:%M:%S')}] ✅ E-mail wysłany!")
    except smtplib.SMTPAuthenticationError:
        print(f"[{now.strftime('%H:%M:%S')}] ❌ Błąd logowania Gmail!")
        print("   → Upewnij się że używasz HASŁA APLIKACJI (nie zwykłego hasła)")
        print("   → Generuj: https://myaccount.google.com/apppasswords")
        sys.exit(1)
    except Exception as e:
        print(f"[{now.strftime('%H:%M:%S')}] ❌ Błąd wysyłki: {e}")
        sys.exit(1)

    print(f"[{now.strftime('%H:%M:%S')}] ✅ Agent zakończył pracę.")


if __name__ == "__main__":
    main()
