"""ABD hisse piyasası seans takvimi (yaz/kış saati + NYSE tatilleri).

Seans kodları (userscript ile aynı):
  0 = KAPALI (hafta içi gece, 20:00-04:00 ET)     "Off Hours"
  1 = PRE-MARKET (04:00-09:30 ET)
  2 = AÇIK / normal seans (09:30-16:00 ET; yarım günlerde 13:00'e kadar)
  3 = AFTER-HOURS (16:00-20:00 ET; yarım günlerde 13:00-17:00)
  4 = HAFTA SONU (Cuma 20:00 ET'den Pazar 24:00 ET'ye kadar)
  5 = TATİL (NYSE kapalı)

Yaz saati (EDT, UTC-4): Mart'ın 2. Pazarı 02:00 yerel  -> Kasım'ın 1. Pazarı 02:00 yerel.
Kış saati (EST, UTC-5): diğer zamanlar.
"""
from __future__ import annotations

import datetime as dt

import numpy as np

SESSION_NAMES = {0: "KAPALI", 1: "PRE-MARKET", 2: "AÇIK", 3: "AFTER-HOURS", 4: "HAFTA SONU", 5: "TATİL"}

# NYSE tam gün tatilleri ve yarım günler (13:00 ET kapanış). Yıllık güncellenmeli.
HOLIDAYS = [
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19",
    "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
    "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
    "2028-01-17", "2028-02-21", "2028-04-14", "2028-05-29", "2028-06-19", "2028-07-04",
    "2028-09-04", "2028-11-23", "2028-12-25",
]
EARLY_CLOSES = ["2026-11-27", "2026-12-24", "2027-11-26", "2028-07-03", "2028-11-24"]

CALENDAR = {"holidays": HOLIDAYS, "early_closes": EARLY_CLOSES}


def _nth_sunday(year: int, month: int, n: int) -> dt.date:
    d = dt.date(year, month, 1)
    first_sun = d + dt.timedelta(days=(6 - d.weekday()) % 7)
    return first_sun + dt.timedelta(days=7 * (n - 1))


def dst_bounds_utc_ms(year: int) -> tuple[int, int]:
    """Yaz saati başlangıç/bitişinin UTC milisaniyesi."""
    s = _nth_sunday(year, 3, 2)
    e = _nth_sunday(year, 11, 1)
    start = dt.datetime(s.year, s.month, s.day, 7, tzinfo=dt.timezone.utc)   # 02:00 EST = 07:00 UTC
    end = dt.datetime(e.year, e.month, e.day, 6, tzinfo=dt.timezone.utc)     # 02:00 EDT = 06:00 UTC
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def et_offset_minutes(ts_ms: int) -> int:
    y = dt.datetime.fromtimestamp(ts_ms / 1000, dt.timezone.utc).year
    s, e = dst_bounds_utc_ms(y)
    return -240 if s <= ts_ms < e else -300


def session_info(ts_ms: int, calendar: dict = CALENDAR) -> dict:
    """Verilen UTC anı için seans bilgisi. ts_ms: dakika barının KAPANIŞ anı önerilir."""
    off = et_offset_minutes(ts_ms)
    et_ms = ts_ms + off * 60_000
    et = dt.datetime.fromtimestamp(et_ms / 1000, dt.timezone.utc)   # 'naive' ET duvar saati
    day = et.date().isoformat()
    m = et.hour * 60 + et.minute
    dow = et.weekday()  # 0=Pzt
    early = day in calendar["early_closes"]
    close = 13 * 60 if early else 16 * 60
    ah_end = 17 * 60 if early else 20 * 60
    if dow >= 5 or (dow == 4 and m >= ah_end and day not in calendar["holidays"]) or (dow == 4 and day in calendar["holidays"] and m >= 20 * 60):
        code = 4
    elif day in calendar["holidays"]:
        code = 5
    elif 4 * 60 <= m < 9 * 60 + 30:
        code = 1
    elif 9 * 60 + 30 <= m < close:
        code = 2
    elif close <= m < ah_end:
        code = 3
    else:
        code = 0
    return {"code": code, "name": SESSION_NAMES[code], "et_min": m, "dow": dow, "dst": off == -240,
            "min_to_open": (9 * 60 + 30 - m) if code in (0, 1) and m < 9 * 60 + 30 else -1,
            "min_since_open": (m - (9 * 60 + 30)) if code == 2 else -1,
            "min_to_close": (close - m) if code == 2 else -1}


def session_arrays(ts_ms: np.ndarray, calendar: dict = CALENDAR) -> dict[str, np.ndarray]:
    """Vektörel sürüm (eğitim için). Sonuç session_info ile birebir aynıdır (testte doğrulanır)."""
    ts = np.asarray(ts_ms, dtype=np.int64)
    years = range(int(dt.datetime.fromtimestamp(ts.min() / 1000, dt.timezone.utc).year),
                  int(dt.datetime.fromtimestamp(ts.max() / 1000, dt.timezone.utc).year) + 1)
    off = np.full(ts.shape, -300, dtype=np.int64)
    for y in years:
        s, e = dst_bounds_utc_ms(y)
        off[(ts >= s) & (ts < e)] = -240
    et_ms = ts + off * 60_000
    et_min = (et_ms // 60_000) % 1440
    et_day = et_ms // 86_400_000                    # gün numarası (1970-01-01'den)
    dow = (et_day + 3) % 7                          # 1970-01-01 Perşembe -> 0=Pzt
    def daynums(lst):
        return np.array([(dt.date.fromisoformat(x) - dt.date(1970, 1, 1)).days for x in lst], dtype=np.int64)
    hol = np.isin(et_day, daynums(calendar["holidays"]))
    early = np.isin(et_day, daynums(calendar["early_closes"]))
    close = np.where(early, 13 * 60, 16 * 60)
    ah_end = np.where(early, 17 * 60, 20 * 60)
    code = np.zeros(ts.shape, dtype=np.int64)
    code[(et_min >= 240) & (et_min < 570)] = 1
    code[(et_min >= 570) & (et_min < close)] = 2
    code[(et_min >= close) & (et_min < ah_end)] = 3
    code[hol] = 5
    code[(dow >= 5) | ((dow == 4) & ~hol & (et_min >= ah_end)) | ((dow == 4) & hol & (et_min >= 1200))] = 4
    return {"sess": code, "et_min": et_min, "dow": dow}
