"""คำนวณเวลาที่ดาวเทียม NOAA-20 และ NOAA-21 ผ่านเขาใหญ่ จากข้อมูลวงโคจร (TLE) ล่าสุด"""
import json
import math
import os
import urllib.request
from datetime import datetime, timedelta, timezone

from sgp4.api import Satrec, jday

SATELLITES = {"NOAA-20": 43013, "NOAA-21": 54234}
PARK_LAT, PARK_LON = 14.35, 101.45     # กลางอุทยาน
MAX_KM = 1500                          # VIIRS กวาดภาพกว้างราว 3,000 กม. (ข้างละประมาณ 1,500)
GOOD_KM = 1100                         # ไกลกว่านี้ดาวเทียมมองเฉียงมาก ตรวจจับได้แย่ลง
OUTPUT = "site/passes.json"
THAI_TIME = timezone(timedelta(hours=7))


def read_url(url):
    request = urllib.request.Request(url, headers={"User-Agent": "khaoyai-firemap/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def get_tle(number):
    """ลอง CelesTrak ก่อน ถ้าไม่ได้ใช้ TLE API สำรอง"""
    try:
        text = read_url(f"https://celestrak.org/NORAD/elements/gp.php?CATNR={number}&FORMAT=TLE")
        lines = [line.rstrip() for line in text.splitlines() if line.startswith(("1 ", "2 "))]
        if len(lines) == 2:
            return lines
    except Exception as error:
        print("CelesTrak ดึงไม่สำเร็จ:", type(error).__name__)
    data = json.loads(read_url(f"https://tle.ivanstanojevic.me/api/tle/{number}"))
    return [data["line1"], data["line2"]]


def distance_to_park(satellite, moment):
    """ระยะ (กม.) บนพื้นโลก จากจุดใต้ดาวเทียมถึงกลางอุทยาน"""
    jd, fraction = jday(moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second)
    error, (x, y, z), _ = satellite.sgp4(jd, fraction)
    if error:
        raise ValueError("TLE ใช้คำนวณไม่ได้")
    # มุมที่โลกหมุนไป (GMST) ใช้แปลงพิกัดในอวกาศเป็นลองจิจูด
    days = jd - 2451545.0 + fraction
    gmst = math.radians((280.46061837 + 360.98564736629 * days) % 360)
    lon = math.atan2(y, x) - gmst
    lat = math.atan2(z, math.hypot(x, y) * (1 - 0.00669438))   # ละติจูดแบบแผนที่ (โลกแป้นเล็กน้อย)
    p1 = math.radians(PARK_LAT)
    a = (math.sin((lat - p1) / 2) ** 2
         + math.cos(p1) * math.cos(lat) * math.sin((lon - math.radians(PARK_LON)) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(a))


def find_passes(name, lines, start, end):
    """เวลาที่ดาวเทียมเข้าใกล้อุทยานที่สุดในแต่ละรอบโคจร"""
    satellite = Satrec.twoline2rv(*lines)
    step = timedelta(seconds=20)
    moment = start
    before, now = distance_to_park(satellite, moment - step), distance_to_park(satellite, moment)
    passes = []
    while moment <= end:
        after = distance_to_park(satellite, moment + step)
        if now < before and now <= after and now <= MAX_KM:
            passes.append({"satellite": name, "time": moment.astimezone(THAI_TIME).isoformat(timespec="minutes"),
                           "km": round(now), "good": now <= GOOD_KM})
        before, now = now, after
        moment += step
    return passes


def predict(start, days=4):
    start = start.astimezone(timezone.utc).replace(second=0, microsecond=0)
    passes = []
    for name, number in SATELLITES.items():
        passes += find_passes(name, get_tle(number), start, start + timedelta(days=days))
    return sorted(passes, key=lambda p: p["time"])


def main():
    now = datetime.now(THAI_TIME)
    if os.path.exists(OUTPUT):          # เพิ่งคำนวณไปไม่ถึง 12 ชม. ไม่ต้องขอ TLE ซ้ำ
        with open(OUTPUT, encoding="utf-8") as f:
            if now - datetime.fromisoformat(json.load(f)["updated"]) < timedelta(hours=12):
                print("ตารางดาวเทียมยังใหม่อยู่")
                return
    passes = predict(now - timedelta(hours=6))
    if not passes:
        raise SystemExit("คำนวณรอบดาวเทียมไม่ได้")
    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump({"updated": now.isoformat(timespec="minutes"), "passes": passes}, f, separators=(",", ":"))
    for p in passes:
        print(p["satellite"], p["time"], p["km"], "กม.")


if __name__ == "__main__":
    main()
