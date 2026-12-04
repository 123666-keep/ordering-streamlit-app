"""Daily weather and bounded category-level rules for stock planning."""
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from json import dumps, load, loads
from math import isfinite
from urllib.parse import urlencode
from urllib.request import urlopen

CONDITIONS = ("晴", "多云", "雨", "雪", "高温", "寒潮")
FACTOR_MIN, FACTOR_MAX = 0.85, 1.20
MIN_HISTORY_DAYS, MIN_MATCHING_DAYS = 21, 3
FORECAST_DAYS = 7
CACHE_AGE = timedelta(hours=2)
STORE_TIMEZONE = timezone(timedelta(hours=8))
RULES = {
    "烘焙": {"雨": 0.94, "雪": 0.88, "高温": 0.96, "寒潮": 0.95},
    "饮品": {"雨": 0.90, "雪": 0.85, "高温": 1.15, "寒潮": 0.90},
    "冷藏": {"雨": 0.94, "雪": 0.88, "高温": 1.08, "寒潮": 0.92},
    "轻食": {"雨": 0.93, "雪": 0.87, "高温": 1.05, "寒潮": 0.92},
    "热食": {"雨": 0.97, "雪": 0.92, "高温": 0.92, "寒潮": 1.08},
}
CATEGORY_ALIASES = {"面包": "烘焙", "饼干": "烘焙", "日配": "冷藏", "鲜食": "热食"}


def ensure_tables(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS weather_day (
            day TEXT PRIMARY KEY, condition TEXT NOT NULL,
            temp_high REAL, temp_low REAL, precip REAL,
            source TEXT NOT NULL CHECK (source IN ('api', 'manual')), fetched_at TEXT NOT NULL,
            latitude REAL, longitude REAL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS weather_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1), city TEXT NOT NULL DEFAULT '',
            latitude REAL, longitude REAL, automatic INTEGER NOT NULL DEFAULT 0,
            overrides TEXT NOT NULL DEFAULT '{}'
        )"""
    )


def today():
    return datetime.now(STORE_TIMEZONE).date()


def settings(conn):
    row = conn.execute(
        "SELECT city, latitude, longitude, automatic, overrides FROM weather_settings WHERE id=1"
    ).fetchone()
    if row is None:
        return {"city": "", "latitude": None, "longitude": None, "automatic": False, "overrides": {}}
    return {**dict(row), "automatic": bool(row["automatic"]), "overrides": loads(row["overrides"])}


def save_settings(conn, city, latitude, longitude, automatic):
    if (latitude is None) != (longitude is None) or (automatic and latitude is None):
        raise ValueError("请填写门店的纬度和经度。")
    if latitude is not None:
        latitude, longitude = float(latitude), float(longitude)
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("纬度须在 −90 至 90，经度须在 −180 至 180。")
    with conn:
        conn.execute(
            """INSERT INTO weather_settings (id, city, latitude, longitude, automatic)
               VALUES (1, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET
               city=excluded.city, latitude=excluded.latitude, longitude=excluded.longitude,
               automatic=excluded.automatic""",
            (city.strip(), latitude, longitude, int(automatic)),
        )


def clamp_factor(value):
    value = float(value)
    if not isfinite(value):
        raise ValueError("天气系数必须是有限数字。")
    return max(FACTOR_MIN, min(FACTOR_MAX, value))


def factor_for(category, condition, overrides):
    defaults = RULES.get(CATEGORY_ALIASES.get(category, category), {})
    return clamp_factor(overrides.get(category, {}).get(condition, defaults.get(condition, 1.0)))


def save_factors(conn, category, factors):
    if not category.strip() or (factors is not None and set(factors) != set(CONDITIONS)):
        raise ValueError("请为选定品类填写六种天气的系数。")
    values = None if factors is None else {
        condition: clamp_factor(factor) for condition, factor in factors.items()
    }
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        overrides = settings(conn)["overrides"]
        if values is None:
            overrides.pop(category, None)
        else:
            overrides[category] = values
        conn.execute(
            """INSERT INTO weather_settings (id, overrides) VALUES (1, ?)
               ON CONFLICT(id) DO UPDATE SET overrides=excluded.overrides""",
            (dumps(overrides, ensure_ascii=False),),
        )


def classify(code, high, low, previous_low=None):
    if code in (71, 73, 75, 77, 85, 86):
        return "雪"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99):
        return "雨"
    if high >= 35:
        return "高温"
    if previous_low is not None and previous_low - low >= 8 and low <= 4:
        return "寒潮"
    if code in (0, 1):
        return "晴"
    if code in (2, 3, 45, 48):
        return "多云"
    raise ValueError("未知天气代码")


def _fetch_daily(day, latitude, longitude):
    target = date.fromisoformat(day)
    query = urlencode({
        "latitude": latitude,
        "longitude": longitude,
        "timezone": "Asia/Shanghai",
        "start_date": (target - timedelta(days=1)).isoformat(),
        "end_date": day,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum",
    })
    with urlopen("https://api.open-meteo.com/v1/forecast?" + query, timeout=4) as response:
        daily = load(response)["daily"]
    index = daily["time"].index(day)
    high = float(daily["temperature_2m_max"][index])
    low = float(daily["temperature_2m_min"][index])
    precip = float(daily["precipitation_sum"][index])
    previous_low = daily["temperature_2m_min"][index - 1] if index > 0 else None
    if not all(isfinite(value) for value in (high, low, precip)):
        raise ValueError("天气数据不完整")
    return classify(daily["weather_code"][index], high, low, previous_low), high, low, precip


def _read_day(conn, day):
    row = conn.execute("SELECT * FROM weather_day WHERE day=?", (day,)).fetchone()
    return dict(row) if row is not None else {}


def set_manual(conn, day, condition):
    date.fromisoformat(day)
    if condition is not None and condition not in CONDITIONS:
        raise ValueError("请选择有效的天气类型。")
    with conn:
        if condition is None:
            conn.execute("DELETE FROM weather_day WHERE day=? AND source='manual'", (day,))
        else:
            conn.execute(
                """INSERT OR REPLACE INTO weather_day (day, condition, source, fetched_at)
                   VALUES (?, ?, 'manual', ?)""",
                (day, condition, datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )


def for_day(conn, day, *, fetch=False):
    """Resolve one exact target date. Read-only callers only use saved forecasts."""
    config = settings(conn)
    context = {"day": day, "city": config["city"], "overrides": config["overrides"],
               "condition": None, "source": None, "temp_high": None, "temp_low": None,
               "precip": None, "fetched_at": None}
    row = _read_day(conn, day)
    if row.get("source") == "manual":
        return {**context, **row, "status": "manual"}
    if not config["automatic"]:
        return {**context, "status": "off"}
    latitude, longitude = config["latitude"], config["longitude"]
    if latitude is None or longitude is None:
        return {**context, "status": "location"}
    ahead = (date.fromisoformat(day) - today()).days
    if not 0 <= ahead < FORECAST_DAYS:
        return {**context, "status": "out_of_range"}
    now = datetime.now(timezone.utc)
    if (row.get("source") == "api" and row["latitude"] == latitude and row["longitude"] == longitude
            and now - datetime.fromisoformat(row["fetched_at"]) < CACHE_AGE):
        return {**context, **row, "status": "forecast"}
    if not fetch:
        return {**context, "status": "pending"}
    try:
        condition, high, low, precip = _fetch_daily(day, latitude, longitude)
    except (OSError, HTTPException, ValueError, TypeError, KeyError, IndexError):
        return {**context, "status": "unavailable"}
    with conn:
        conn.execute(
            """INSERT INTO weather_day
               (day, condition, temp_high, temp_low, precip, source, fetched_at, latitude, longitude)
               SELECT ?, ?, ?, ?, ?, 'api', ?, ?, ?
               WHERE EXISTS (SELECT 1 FROM weather_settings
                             WHERE id=1 AND automatic=1 AND latitude=? AND longitude=?)
               ON CONFLICT(day) DO UPDATE SET
               condition=excluded.condition, temp_high=excluded.temp_high, temp_low=excluded.temp_low,
               precip=excluded.precip, fetched_at=excluded.fetched_at,
               latitude=excluded.latitude, longitude=excluded.longitude
               WHERE weather_day.source='api'""",
            (day, condition, high, low, precip, now.isoformat(timespec="seconds"),
             latitude, longitude, latitude, longitude),
        )
    return for_day(conn, day)
