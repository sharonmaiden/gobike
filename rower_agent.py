#!/usr/bin/env python3
"""
🚴 Agent Rowerowy — Tłuczań
Pobiera prognozę pogody + jakość powietrza z Open-Meteo
i wysyła raport e-mailem przez Gmail.

Uruchamianie:
    python rower_agent.py

Automatyzacja (cron):
    0 7 * * * /usr/bin/python3 /path/to/rower_agent.py

Wymagania:
    pip install requests

Konfiguracja:
    Uzupełnij sekcję CONFIG lub ustaw zmienne środowiskowe:
    GMAIL_USER, GMAIL_APP_PASSWORD, REPORT_EMAIL
"""

import os
import sys
import smtplib
import requests
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# ─────────────────────────────────────────────
# KONFIGURACJA
# ─────────────────────────────────────────────
CONFIG = {
    "gmail_user":         os.getenv("GMAIL_USER",         "twoj.adres@gmail.com"),
    "gmail_app_password": os.getenv("GMAIL_APP_PASSWORD", "xxxx xxxx xxxx xxxx"),
    "report_email":       os.getenv("REPORT_EMAIL",       "joanna.kubarek@gmail.com"),

    # Lokalizacja: Tłuczań, gmina Brzeźnica
    "lat":           49.953,
    "lon":           19.576,
    "location_name": "Tłuczań",

    # Kryteria rowerowe
    "min_temp_c":    10,   # minimalna temperatura (°C)
    "max_wind_kmh":  35,   # maksymalny wiatr (km/h)
    "max_rain_mm":   0.5,  # maksymalne opady (mm, suma okna)

    # Godzina od której liczymy w dni robocze (pn-pt)
    "weekday_hour_from": 16,

    # Liczba kolejnych dni w prognozie (bez dziś)
    "forecast_days": 3,
}

# WMO weather codes -> opis
WMO = {
    0: "Bezchmurnie ☀️", 1: "Pogodnie 🌤️", 2: "Częściowe zachmurzenie ⛅",
    3: "Pochmurno ☁️", 45: "Mgła 🌫️", 48: "Szron mgielny 🌫️",
    51: "Mżawka słaba 🌦️", 53: "Mżawka 🌦️", 55: "Mżawka gęsta 🌧️",
    61: "Deszcz słaby 🌧️", 63: "Deszcz 🌧️", 65: "Deszcz silny 🌧️",
    71: "Śnieg słaby 🌨️", 73: "Śnieg 🌨️", 75: "Śnieg silny 🌨️",
    80: "Przelotny deszcz 🌦️", 81: "Przelotny deszcz 🌧️", 82: "Przelotny deszcz silny ⛈️",
    95: "Burza ⛈️", 96: "Burza z gradem ⛈️", 99: "Burza z silnym gradem ⛈️",
}

PL_DAYS   = ["poniedziałek","wtorek","środa","czwartek","piątek","sobota","niedziela"]
PL_MONTHS = ["","stycznia","lutego","marca","kwietnia","maja","czerwca",
             "lipca","sierpnia","września","października","listopada","grudnia"]


def date_pl(dt: datetime) -> str:
    return f"{PL_DAYS[dt.weekday()]}, {dt.day} {PL_MONTHS[dt.month]}"


# ─────────────────────────────────────────────
# POBIERANIE DANYCH
# ─────────────────────────────────────────────

def fetch_forecast(lat: float, lon: float, days: int) -> dict:
    """Prognoza pogody godzinowa z Open-Meteo."""
    resp = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude":      lat,
            "longitude":     lon,
            "hourly":        "temperature_2m,windspeed_10m,precipitation,weathercode",
            "timezone":      "Europe/Warsaw",
            "forecast_days": days + 1,
        },
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def fetch_air_quality(lat: float, lon: float) -> dict:
    """Jakość powietrza z Open-Meteo Air Quality API (Copernicus CAMS)."""
    resp = requests.get(
        "https://air-quality-api.open-meteo.com/v1/air-quality",
        params={
            "latitude":      lat,
            "longitude":     lon,
            "hourly":        "pm2_5,pm10,european_aqi",
            "timezone":      "Europe/Warsaw",
            "forecast_days": 1,
        },
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


# ─────────────────────────────────────────────
# ANALIZA
# ─────────────────────────────────────────────

def caqi_from_pm25(pm25: float) -> tuple:
    """Europejski indeks CAQI oparty na PM2.5."""
    if pm25 <= 10:  return int(pm25 * 2.5),           "Bardzo dobra 🟢",  "🟢"
    if pm25 <= 20:  return int(25 + (pm25-10) * 2.5), "Dobra 🟢",         "🟢"
    if pm25 <= 25:  return int(50 + (pm25-20) * 2),   "Umiarkowana 🟡",   "🟡"
    if pm25 <= 50:  return int(60 + (pm25-25) * 1.6), "Zła 🟠",           "🟠"
    if pm25 <= 75:  return int(100 + (pm25-50)),       "Bardzo zła 🔴",    "🔴"
    return min(int(125 + (pm25-75)), 500),              "Niebezpieczna 🟣", "🟣"


def get_air_quality(aq_data: dict, now: datetime) -> dict:
    """Pobiera jakość powietrza dla bieżącej godziny."""
    hour_str = now.strftime("%Y-%m-%dT%H:00")
    times    = aq_data["hourly"]["time"]
    idx      = next((i for i, t in enumerate(times) if t == hour_str), 0)

    pm25   = aq_data["hourly"]["pm2_5"][idx]   or 0.0
    pm10   = aq_data["hourly"]["pm10"][idx]    or 0.0
    eu_aqi = aq_data["hourly"]["european_aqi"][idx] or 0

    caqi_val, caqi_label, caqi_emoji = caqi_from_pm25(pm25)

    # Porada zdrowotna
    if "Zła" in caqi_label or "Niebezpieczna" in caqi_label:
        advice = "  ⚠️  Rozważ maskę antysmogową lub skróć trening!"
    elif "Bardzo zła" in caqi_label:
        advice = "  🚫 Bardzo złe warunki — zaleca się rezygnację z jazdy."
    elif "Umiarkowana" in caqi_label:
        advice = "  ℹ️  Osoby wrażliwe (astma, alergie) powinny ograniczyć wysiłek."
    else:
        advice = "  ✓  Powietrze czyste — można jeździć bez ograniczeń."

    return {
        "pm25":       pm25,
        "pm10":       pm10,
        "eu_aqi":     eu_aqi,
        "caqi_val":   caqi_val,
        "caqi_label": caqi_label,
        "caqi_emoji": caqi_emoji,
        "advice":     advice,
    }


def assess_day(forecast: dict, date_str: str, weekday: int, cfg: dict) -> dict | None:
    """Ocenia jeden dzień pod kątem jazdy na rowerze."""
    is_weekend = weekday >= 5
    hours      = range(0, 24) if is_weekend else range(cfg["weekday_hour_from"], 24)
    target     = {f"{date_str}T{h:02d}:00" for h in hours}

    hourly = forecast["hourly"]
    temps, winds, rains, wcodes = [], [], [], []

    for i, t in enumerate(hourly["time"]):
        if t in target:
            temps.append(hourly["temperature_2m"][i])
            winds.append(hourly["windspeed_10m"][i])
            rains.append(hourly["precipitation"][i])
            wcodes.append(hourly["weathercode"][i])

    if not temps:
        return None

    avg_temp   = sum(temps) / len(temps)
    max_wind   = max(winds)
    total_rain = sum(rains)
    wmo        = max(set(wcodes), key=wcodes.count)

    checks = {
        "temp": {
            "ok":  avg_temp   >= cfg["min_temp_c"],
            "val": f"{avg_temp:.1f}°C",
            "thr": f"min {cfg['min_temp_c']}°C",
        },
        "wind": {
            "ok":  max_wind   <= cfg["max_wind_kmh"],
            "val": f"{max_wind:.0f} km/h",
            "thr": f"max {cfg['max_wind_kmh']} km/h",
        },
        "rain": {
            "ok":  total_rain <= cfg["max_rain_mm"],
            "val": f"{total_rain:.1f} mm",
            "thr": f"max {cfg['max_rain_mm']} mm",
        },
    }

    failed = sum(1 for c in checks.values() if not c["ok"])
    score  = "GO" if failed == 0 else "MAYBE" if failed == 1 else "NO"

    return {
        "score":      score,
        "checks":     checks,
        "avg_temp":   avg_temp,
        "max_wind":   max_wind,
        "total_rain": total_rain,
        "weather":    WMO.get(wmo, f"Kod {wmo}"),
        "is_weekend": is_weekend,
    }


# ─────────────────────────────────────────────
# BUDOWANIE E-MAILA
# ─────────────────────────────────────────────

SCORE_LABEL = {
    "GO":    "JEDŹ! 🚴",
    "MAYBE": "MOŻE 🤔",
    "NO":    "ZOSTAŃ 🌧️",
}
SCORE_VERDICT = {
    "GO":    "✅ ZIELONE ŚWIATŁO — Warunki idealne na rower!",
    "MAYBE": "🟡 UWAGA — Warunki akceptowalne, miej oko na pogodę",
    "NO":    "❌ ZOSTAŃ W DOMU — Dzisiaj lepiej odpuścić rower",
}
SCORE_ICON = {"GO": "🟢", "MAYBE": "🟡", "NO": "🔴"}
CRIT_ICON  = {"temp": "🌡️", "wind": "💨", "rain": "🌧️"}
CRIT_LABEL = {"temp": "Temperatura", "wind": "Wiatr", "rain": "Opady"}


def format_checks(checks: dict) -> str:
    lines = []
    for key, c in checks.items():
        status = "✓" if c["ok"] else f"✗  (próg: {c['thr']})"
        lines.append(f"  {CRIT_ICON[key]} {CRIT_LABEL[key]:<14} {c['val']:<12} {status}")
    return "\n".join(lines)


def build_email(today: dict, next_days: list, aq: dict,
                cfg: dict, now: datetime) -> tuple:

    sep  = "─" * 52
    sep2 = "· " * 26

    window = (
        "Weekend — ocena całodniowa 🗓️"
        if today["is_weekend"]
        else f"Dzień roboczy — jazda po {cfg['weekday_hour_from']}:00 🕔"
    )

    subject = (
        f"🚴 Raport Rowerowy {cfg['location_name']} — "
        f"{now.strftime('%d.%m.%Y')} — {SCORE_LABEL[today['score']]}"
    )

    # Prognoza na kolejne dni
    forecast_lines = []
    for day in next_days:
        dt         = datetime.strptime(day["date"], "%Y-%m-%d")
        label      = date_pl(dt).capitalize()
        wt         = "(całodziennie)" if dt.weekday() >= 5 else f"(po {cfg['weekday_hour_from']}:00)"
        icon       = SCORE_ICON[day["result"]["score"]]
        score_lbl  = SCORE_LABEL[day["result"]["score"]]
        chk        = day["result"]["checks"]
        details    = (
            f"🌡️ {chk['temp']['val']}  "
            f"💨 {chk['wind']['val']}  "
            f"🌧️ {chk['rain']['val']}"
        )
        forecast_lines.append(
            f"  {icon} {label} {wt}\n"
            f"     → {score_lbl}\n"
            f"     {details}\n"
            f"     {day['result']['weather']}"
        )

    body = f"""🚴 RAPORT ROWEROWY — {date_pl(now).upper()}, {now.year}
{sep}
📍 Lokalizacja : {cfg['location_name']}, gmina Brzeźnica, pow. wadowicki
🌤️  Pogoda dziś  : {today['weather']}
📋 Okno jazdy  : {window}

{SCORE_VERDICT[today['score']]}

{sep}
📊 KRYTERIA ROWEROWE — DZIŚ:

{format_checks(today['checks'])}

{sep}
💨 JAKOŚĆ POWIETRZA — TERAZ:

  {aq['caqi_emoji']} Poziom  : {aq['caqi_label']}  (CAQI: {aq['caqi_val']})
  🔬 PM2.5  : {aq['pm25']:.1f} µg/m³    (norma EU dobowa: ≤ 25 µg/m³)
  🔬 PM10   : {aq['pm10']:.1f} µg/m³    (norma EU dobowa: ≤ 50 µg/m³)
  📊 EU AQI : {aq['eu_aqi']}
{aq['advice']}

{sep}
📅 PROGNOZA ROWEROWA — KOLEJNE {cfg['forecast_days']} DNI:

{chr(10).join(forecast_lines)}

{sep}
⏰ TWOJE OKNO ROWEROWE:
   Poniedziałek – Piątek  →  jazda po {cfg['weekday_hour_from']}:00
   Sobota – Niedziela     →  cały dzień

{sep2}
🤖 Agent Rowerowy | open-meteo.com | {now.strftime('%H:%M')}
"""
    return subject, body


# ─────────────────────────────────────────────
# WYSYŁKA
# ─────────────────────────────────────────────

def send_email(subject: str, body: str, cfg: dict) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = cfg["gmail_user"]
    msg["To"]      = cfg["report_email"]
    msg.attach(MIMEText(body, "plain", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(cfg["gmail_user"], cfg["gmail_app_password"])
        server.sendmail(cfg["gmail_user"], cfg["report_email"], msg.as_string())


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def main():
    cfg = CONFIG
    now = datetime.now()
    ts  = now.strftime("%H:%M:%S")

    print(f"[{ts}] 🚴 Agent Rowerowy — {cfg['location_name']}")

    # 1. Prognoza pogody
    print(f"[{ts}] 🌐 Pobieranie prognozy (Open-Meteo)...")
    try:
        forecast = fetch_forecast(cfg["lat"], cfg["lon"], cfg["forecast_days"])
        print(f"[{ts}] ✅ Prognoza pobrana")
    except Exception as e:
        print(f"[{ts}] ❌ Błąd prognozy: {e}")
        sys.exit(1)

    # 2. Jakość powietrza
    print(f"[{ts}] 💨 Pobieranie jakości powietrza...")
    try:
        aq_raw = fetch_air_quality(cfg["lat"], cfg["lon"])
        aq     = get_air_quality(aq_raw, now)
        print(f"[{ts}] ✅ AQ: {aq['caqi_emoji']} {aq['caqi_label']}  "
              f"PM2.5={aq['pm25']:.1f}  PM10={aq['pm10']:.1f}")
    except Exception as e:
        print(f"[{ts}] ⚠️  Błąd AQ (pomijam): {e}")
        aq = {
            "pm25": 0, "pm10": 0, "eu_aqi": 0, "caqi_val": 0,
            "caqi_label": "Brak danych", "caqi_emoji": "⚪",
            "advice": "  ⚪ Dane o jakości powietrza niedostępne.",
        }

    # 3. Ocena dzisiejszego okna
    today_str    = now.strftime("%Y-%m-%d")
    today_result = assess_day(forecast, today_str, now.weekday(), cfg)
    if not today_result:
        print(f"[{ts}] ❌ Brak danych dla dzisiejszego okna")
        sys.exit(1)

    si = {"GO": "🟢", "MAYBE": "🟡", "NO": "🔴"}[today_result["score"]]
    print(f"[{ts}] {si} Dziś: {today_result['score']}  "
          f"🌡️ {today_result['avg_temp']:.1f}°C  "
          f"💨 {today_result['max_wind']:.0f} km/h  "
          f"🌧️ {today_result['total_rain']:.1f} mm")

    # 4. Prognoza kolejnych dni
    next_days = []
    for i in range(1, cfg["forecast_days"] + 1):
        dt       = now + timedelta(days=i)
        date_str = dt.strftime("%Y-%m-%d")
        result   = assess_day(forecast, date_str, dt.weekday(), cfg)
        if result:
            next_days.append({"date": date_str, "result": result})
            icon = {"GO": "🟢", "MAYBE": "🟡", "NO": "🔴"}[result["score"]]
            print(f"[{ts}] {icon} {date_pl(dt).capitalize()}: {result['score']}  "
                  f"🌡️ {result['avg_temp']:.1f}°C  "
                  f"💨 {result['max_wind']:.0f} km/h")

    # 5. Buduj i wyślij e-mail
    subject, body = build_email(today_result, next_days, aq, cfg, now)

    print(f"[{ts}] 📧 Wysyłam raport → {cfg['report_email']}...")
    try:
        send_email(subject, body, cfg)
        print(f"[{ts}] ✅ E-mail wysłany pomyślnie!")
    except smtplib.SMTPAuthenticationError:
        print(f"[{ts}] ❌ Błąd logowania Gmail!")
        print("   → Użyj HASŁA APLIKACJI (nie zwykłego hasła)")
        print("   → Generuj: https://myaccount.google.com/apppasswords")
        sys.exit(1)
    except Exception as e:
        print(f"[{ts}] ❌ Błąd wysyłki: {e}")
        sys.exit(1)

    print(f"[{ts}] ✅ Gotowe.")


if __name__ == "__main__":
    main()
