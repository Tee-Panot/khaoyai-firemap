"""ดึงจุดความร้อนย้อนหลังรายปีงบประมาณจาก NASA FIRMS (ดาวเทียม Suomi NPP ระบบ VIIRS)

รันใน GitHub Actions (workflow update-history) แล้วเก็บผลไว้ที่ site/history/hotspots.json
ครั้งแรกดึงตั้งแต่ปีงบ 2561 ครั้งต่อไปดึงใหม่เฉพาะปีงบก่อนหน้าและปีปัจจุบัน
"""
import csv
import io
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

from fetch import BOUNDARY_FILE, BOX, BUFFER_FILE, THAI_TIME, download, read_shape, zone_of

FIRST_YEAR = 2561                    # ปีงบ พ.ศ. แรกที่เก็บ
STEP = 5                             # FIRMS ให้ขอได้ครั้งละไม่เกิน 5 วัน
OUTPUT = "site/history/hotspots.json"
API = "https://firms.modaps.eosdis.nasa.gov/api"


def fiscal_year(day):
    """ปีงบประมาณไทยเริ่ม 1 ตุลาคม"""
    return day.year + 543 + (1 if day.month >= 10 else 0)


def request_csv(url, first_column):
    for attempt in range(4):
        try:
            text = download(url)
            if text.startswith(first_column):
                return list(csv.DictReader(io.StringIO(text)))
            problem = "คำตอบไม่ใช่ CSV"
        except Exception as error:
            # ห้ามพิมพ์ URL หรือข้อความ error เต็ม เพราะมี key อยู่ข้างใน
            problem = f"{type(error).__name__} {getattr(error, 'code', '')}"
        print("ขอข้อมูลไม่สำเร็จ ครั้งที่", attempt + 1, problem, flush=True)
        time.sleep(30 * (attempt + 1))
    sys.exit("ดึงข้อมูลจาก FIRMS ไม่ครบ จึงไม่บันทึกไฟล์")


def fetch_range(key, source, start, end, park, buffer):
    points = []
    day = start
    count = 0
    while day <= end:
        days = min(STEP, (end - day).days + 1)
        url = f"{API}/area/csv/{key}/{source}/{BOX}/{days}/{day.isoformat()}"
        for row in request_csv(url, "latitude"):
            lat = float(row["latitude"])
            lon = float(row["longitude"])
            zone = zone_of(lon, lat, park, buffer)
            if not zone:
                continue
            utc = datetime.strptime(row["acq_date"] + row["acq_time"].zfill(4), "%Y-%m-%d%H%M")
            thai = utc.replace(tzinfo=timezone.utc).astimezone(THAI_TIME)
            points.append([fiscal_year(thai), thai.strftime("%Y-%m-%d %H:%M"), lat, lon,
                           "p" if zone == "park" else "b", row["confidence"]])
        day += timedelta(days=days)
        count += 1
        if count % 50 == 0:
            print(source, "ถึงวันที่", day, "พบแล้ว", len(points), "จุด", flush=True)
        time.sleep(0.2)
    return points


def main():
    key = os.environ.get("FIRMS_MAP_KEY", "").strip()
    if not key:
        sys.exit("ยังไม่ได้ตั้ง FIRMS_MAP_KEY")
    park = read_shape(BOUNDARY_FILE)
    buffer = read_shape(BUFFER_FILE)
    now = datetime.now(THAI_TIME)
    today = now.date()

    old = []
    first = FIRST_YEAR
    if os.path.exists(OUTPUT):
        with open(OUTPUT, encoding="utf-8") as f:
            saved = json.load(f)["points"]
        first = fiscal_year(today) - 1
        old = [p for p in saved if p[0] < first]
    start = date(first - 544, 10, 1)

    dates = {row["data_id"]: row for row in
             request_csv(f"{API}/data_availability/csv/{key}/ALL", "data_id")}
    points = []
    # SP = ข้อมูลมาตรฐานที่ตรวจแก้แล้ว ส่วนช่วงล่าสุดที่ยังไม่มี SP ใช้ NRT
    last_sp = date.fromisoformat(dates["VIIRS_SNPP_SP"]["max_date"])
    if start <= last_sp:
        points += fetch_range(key, "VIIRS_SNPP_SP", start, min(last_sp, today), park, buffer)
    nrt_start = max(start, last_sp + timedelta(days=1),
                    date.fromisoformat(dates["VIIRS_SNPP_NRT"]["min_date"]))
    if nrt_start > last_sp + timedelta(days=1) and start <= last_sp + timedelta(days=1):
        print("คำเตือน: ไม่มีข้อมูลช่วง", last_sp + timedelta(days=1), "ถึง", nrt_start)
    points += fetch_range(key, "VIIRS_SNPP_NRT", nrt_start, today, park, buffer)

    points = sorted(old + points, key=lambda p: p[1])
    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump({"updated": now.strftime("%Y-%m-%d"), "first_year": FIRST_YEAR,
                   "last_year": fiscal_year(today), "points": points}, f, separators=(",", ":"))
    for year in range(FIRST_YEAR, fiscal_year(today) + 1):
        print("ปีงบ", year, sum(1 for p in points if p[0] == year), "จุด")


if __name__ == "__main__":
    main()
