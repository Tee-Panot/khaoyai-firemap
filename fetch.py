"""ดึงจุดความร้อนจาก NASA FIRMS แล้วเก็บเฉพาะจุดที่อยู่ในเขตอุทยานเขาใหญ่"""
import csv
import io
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

BOX = "101.0,14.0,102.0,14.7"          # ตะวันตก, ใต้, ตะวันออก, เหนือ
DAYS = 2                               # ดึงย้อนหลังกี่วัน (นับตามวันที่ UTC)
SOURCES = ["VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT"]
BOUNDARY_FILE = "site/khaoyai.geojson"   # แนวเขตทางการ
BUFFER_FILE = "site/buffer500.geojson"   # แนวเขตขยายออกไป 500 ม.
OUTPUT_FILE = "site/hotspots.json"
AIR_FILE = "site/air.json"
AIR_URLS = [
    "https://air4thai.pcd.go.th/services/getNewAQI_JSON.php",
    "http://air4thai.pcd.go.th/services/getNewAQI_JSON.php",   # สำรอง (ข้อมูลสาธารณะ ไม่มี key)
]
THAI_TIME = timezone(timedelta(hours=7))


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "khaoyai-firemap/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8")


def read_shape(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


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


def get_hotspots(key, source, park, buffer):
    url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{source}/{BOX}/{DAYS}"
    text = download(url)
    if not text.startswith("latitude") and not text.startswith("country_id"):
        raise ValueError("FIRMS ไม่ได้ส่ง CSV กลับมา (เช็ก MAP_KEY)")

    points = []
    for row in csv.DictReader(io.StringIO(text)):
        lat = float(row["latitude"])
        lon = float(row["longitude"])
        if inside(lon, lat, park):
            zone = "park"        # ในเขตอุทยาน
        elif inside(lon, lat, buffer):
            zone = "buffer"      # นอกเขตแต่ห่างไม่เกิน 500 ม.
        else:
            continue
        # เวลาใน FIRMS เป็น UTC เช่น acq_time = "642" หมายถึง 06:42
        utc = datetime.strptime(row["acq_date"] + row["acq_time"].zfill(4), "%Y-%m-%d%H%M")
        thai = utc.replace(tzinfo=timezone.utc).astimezone(THAI_TIME)
        points.append(
            {
                "lat": lat,
                "lon": lon,
                "zone": zone,
                "time": thai.strftime("%Y-%m-%d %H:%M"),
                "satellite": source.replace("VIIRS_", "").replace("_NRT", ""),
                "confidence": row["confidence"],
                "frp": float(row["frp"] or 0),
            }
        )
    return points


def download_air():
    """ลองทีละลิงก์จนกว่าจะได้"""
    for url in AIR_URLS:
        try:
            return json.loads(download(url))
        except Exception as error:
            print(url.split(":")[0], "ไม่สำเร็จ:", getattr(error, "reason", type(error).__name__))
    raise ValueError("ต่อ Air4Thai ไม่ได้")


def save_air():
    """ดึง PM2.5 จากสถานีตรวจวัดของ Air4Thai (กรมควบคุมมลพิษ) เฉพาะสถานีรอบเขาใหญ่"""
    result = {"ok": True, "stations": []}
    try:
        for s in download_air()["stations"]:
            lat = float(s["lat"])
            lon = float(s["long"])
            if not (13.7 <= lat <= 15.2 and 100.6 <= lon <= 102.4):
                continue
            last = s.get("AQILast", {})
            pm25 = float(last.get("PM25", {}).get("value", -1))
            if pm25 < 0:          # -1 แปลว่าไม่มีค่า
                continue
            result["stations"].append(
                {
                    "name": s["nameTH"],
                    "lat": lat,
                    "lon": lon,
                    "pm25": pm25,
                    "time": last.get("date", "") + " " + last.get("time", ""),
                }
            )
    except Exception as error:
        print("Air4Thai ดึงไม่สำเร็จ:", type(error).__name__)
        result["ok"] = False
    with open(AIR_FILE, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    print("Air4Thai", len(result["stations"]), "สถานี")


def main():
    key = os.environ.get("FIRMS_MAP_KEY", "").strip()
    if not key:
        sys.exit("ยังไม่ได้ตั้ง FIRMS_MAP_KEY")

    save_air()
    park = read_shape(BOUNDARY_FILE)
    buffer = read_shape(BUFFER_FILE)
    points = []
    failed = []
    for source in SOURCES:
        try:
            points += get_hotspots(key, source, park, buffer)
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
