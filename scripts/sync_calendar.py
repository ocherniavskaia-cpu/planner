"""Забирает встречи из календарей iCloud (ссылки webcal) и кладёт их
в приватный Gist планера файлом events.json.

Переменные окружения (секреты репозитория):
  GIST_TOKEN    — токен GitHub с доступом «gist» (тот же, что для входа в планер)
  CAL_WORK      — ссылка на рабочий календарь (webcal://… или https://…)
  CAL_PERSONAL  — ссылка на личный календарь
Можно указать несколько ссылок через пробел или перевод строки.
"""
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events
import requests

TZ = ZoneInfo("Europe/Moscow")
GIST_DESC = "Планер — данные"
EVENTS_FILE = "events.json"
DAYS_BACK, DAYS_AHEAD = 14, 60
API = "https://api.github.com"


def gh(method, path, token, **kw):
    r = requests.request(method, API + path, timeout=30, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
    }, **kw)
    if r.status_code == 401:
        sys.exit("GIST_TOKEN не подходит: GitHub ответил 401")
    r.raise_for_status()
    return r.json()


def find_gist(token):
    for page in range(1, 11):
        gists = gh("GET", f"/gists?per_page=100&page={page}", token)
        if not gists:
            break
        for g in gists:
            if g.get("description") == GIST_DESC and "planner.json" in (g.get("files") or {}):
                return g["id"]
    return None


def fetch_calendar(url):
    url = url.strip()
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    r = requests.get(url, timeout=30, headers={"User-Agent": "planner-sync"})
    r.raise_for_status()
    return icalendar.Calendar.from_ical(r.content)


def as_local(v):
    if isinstance(v, datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=TZ)
        return v.astimezone(TZ)
    return v


def collect(urls, start, end):
    out, seen = [], set()
    for url in urls:
        try:
            cal = fetch_calendar(url)
        except Exception as e:  # один сломанный календарь не должен ронять остальные
            print(f"Не удалось прочитать календарь: {e}", file=sys.stderr)
            continue
        for ev in recurring_ical_events.of(cal).between(start, end):
            if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                continue
            title = str(ev.get("SUMMARY", "")).strip() or "Без названия"
            ds = ev.get("DTSTART").dt
            de = ev.get("DTEND").dt if ev.get("DTEND") else None
            if isinstance(ds, datetime):
                s = as_local(ds)
                e = as_local(de) if isinstance(de, datetime) else s
                key = (title, s.isoformat())
                if key in seen:
                    continue
                seen.add(key)
                out.append({"t": title, "s": s.isoformat(), "e": e.isoformat(), "allDay": False})
            else:
                last = de if isinstance(de, date) and de > ds else ds + timedelta(days=1)
                d = ds
                while d < last and (d - ds).days < 31:
                    key = (title, d.isoformat())
                    if key not in seen:
                        seen.add(key)
                        out.append({"t": title, "s": d.isoformat(), "allDay": True})
                    d += timedelta(days=1)
    out.sort(key=lambda x: (x["s"][:10], not x["allDay"], x["s"]))
    return out


def urls_from(name):
    return [u for u in os.environ.get(name, "").split() if u]


def main():
    token = os.environ.get("GIST_TOKEN", "").strip()
    if not token:
        sys.exit("Нет секрета GIST_TOKEN")
    today = datetime.now(TZ).date()
    start, end = today - timedelta(days=DAYS_BACK), today + timedelta(days=DAYS_AHEAD)
    data = {
        "work": collect(urls_from("CAL_WORK"), start, end),
        "personal": collect(urls_from("CAL_PERSONAL"), start, end),
    }
    print(f"Встреч: работа {len(data['work'])}, личное {len(data['personal'])}")

    gist_id = find_gist(token)
    if not gist_id:
        sys.exit("Gist планера не найден — сначала войди в планер с этим токеном")
    gist = gh("GET", f"/gists/{gist_id}", token)
    old = (gist.get("files") or {}).get(EVENTS_FILE)
    if old and not old.get("truncated"):
        try:
            prev = json.loads(old.get("content") or "{}")
            if prev.get("work") == data["work"] and prev.get("personal") == data["personal"]:
                print("Без изменений")
                return
        except ValueError:
            pass
    data["updated"] = int(time.time() * 1000)
    gh("PATCH", f"/gists/{gist_id}", token,
       json={"files": {EVENTS_FILE: {"content": json.dumps(data, ensure_ascii=False)}}})
    print("events.json обновлён")


if __name__ == "__main__":
    main()
