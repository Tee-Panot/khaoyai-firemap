"""ดึงจุดความร้อนจาก NASA FIRMS แล้วเก็บเฉพาะจุดที่อยู่ในเขตอุทยานเขาใหญ่"""
import csv
import io
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BOX = "101.0,14.0,101.9,14.7"          # ตะวันตก, ใต้, ตะวันออก, เหนือ
DAYS = 2                               # ดึงย้อนหลังกี่วัน (นับตามวันที่ UTC)
SOURCES = ["VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT"]
BOUNDARY_FILE = "site/khaoyai.geojson"
OUTPUT_FILE = "site/hotspots.json"
THAI_TIME = timezone(timedelta(hours=7))


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "khaoyai-firemap/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8")


def get_boundary():
    """อ่านแนวเขตจากไฟล์ ถ้ายังไม่มีให้โหลดจาก OpenStreetMap ครั้งเดียว"""
    if os.path.exists(BOUNDARY_FILE):
        with open(BOUNDARY_FILE, encoding="utf-8") as f:
            return json.load(f)

    query = urllib.parse.urlencode(
        {"q": "Khao Yai National Park", "format": "jsonv2", "polygon_geojson": 1}
    )
    results = json.loads(download("https://nominatim.openstreetmap.org/search?" + query))
    for place in results:
        shape = place.get("geojson", {})
        # จุด (101.37, 14.44) อยู่กลางเขาใหญ่ ใช้เช็กว่าได้พื้นที่ถูกอัน
        if shape.get("type") in ("Polygon", "MultiPolygon") and inside(101.37, 14.44, shape):
            with open(BOUNDARY_FILE, "w", encoding="utf-8") as f:
                json.dump(shape, f)
            return shape
    sys.exit("หาแนวเขตไม่เจอ ให้ใส่ไฟล์ " + BOUNDARY_FILE + " เอง")


def inside(lon, lat, shape):
    """เช็กว่าจุดอยู่ในรูปหลายเหลี่ยมไหม: ลากเส้นไปทางขวา ตัดขอบเป็นจำนวนคี่ = อยู่ข้างใน"""
    if shape["type"] == "Polygon":
        polygons = [shape["coordinates"]]
    else:
        polygons = shape["coordinates"]

    result = False
    for polygon in polygons:
        for ring in polygon:
            for i in range(len(ring)):
                x1, y1 = ring[i][0], ring[i][1]
                x2, y2 = ring[i - 1][0], ring[i - 1][1]
                if (y1 > lat) != (y2 > lat):
                    cross_x = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
                    if lon < cross_x:
                        result = not result
    return result


def get_hotspots(key, source, shape):
    url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{source}/{BOX}/{DAYS}"
    text = download(url)
    if not text.startswith("latitude") and not text.startswith("country_id"):
        raise ValueError("FIRMS ไม่ได้ส่ง CSV กลับมา (เช็ก MAP_KEY)")

    points = []
    for row in csv.DictReader(io.StringIO(text)):
        lat = float(row["latitude"])
        lon = float(row["longitude"])
        if not inside(lon, lat, shape):
            continue
        # เวลาใน FIRMS เป็น UTC เช่น acq_time = "642" หมายถึง 06:42
        utc = datetime.strptime(row["acq_date"] + row["acq_time"].zfill(4), "%Y-%m-%d%H%M")
        thai = utc.replace(tzinfo=timezone.utc).astimezone(THAI_TIME)
        points.append(
            {
                "lat": lat,
                "lon": lon,
                "time": thai.strftime("%Y-%m-%d %H:%M"),
                "satellite": source.replace("VIIRS_", "").replace("_NRT", ""),
                "confidence": row["confidence"],
                "frp": float(row["frp"] or 0),
            }
        )
    return points


def main():
    key = os.environ.get("FIRMS_MAP_KEY", "").strip()
    if not key:
        sys.exit("ยังไม่ได้ตั้ง FIRMS_MAP_KEY")

    shape = get_boundary()
    points = []
    failed = []
    for source in SOURCES:
        try:
            points += get_hotspots(key, source, shape)
        except Exception as error:
            # พิมพ์แค่ชนิดของปัญหา เพื่อไม่ให้ URL ที่มี key หลุดลง log
            print(source, "ดึงไม่สำเร็จ:", type(error).__name__)
            failed.append(source)

    if len(failed) == len(SOURCES):
        sys.exit("ดึงไม่ได้เลยสักดาวเทียม")

    points.sort(key=lambda p: p["time"], reverse=True)
    result = {
        "updated": datetime.now(THAI_TIME).strftime("%Y-%m-%d %H:%M"),
        "days": DAYS,
        "failed": failed,
        "points": points,
    }
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    print("บันทึกแล้ว", len(points), "จุด")


if __name__ == "__main__":
    main()
