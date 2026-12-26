"""ดึงจุดความร้อนในเขตอุทยานเขาใหญ่และแนวกันชน

แหล่งหลัก: Land Fire Alerts Thailand (WFSRU/ThaiREN)
แหล่งสำรอง: NASA FIRMS ใช้เมื่อ API ไทยล่มหรือข้อมูลค้าง
"""
import csv
import io
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BOX = "101.0,14.0,102.0,14.7"          # ตะวันตก, ใต้, ตะวันออก, เหนือ
DAYS = 2                               # ดึงย้อนหลังกี่วัน
THAI_API = "https://wildlandfire.thairen.net.th/landfirealertsmap_thailand/api/alerts"
STALE_HOURS = 18                       # ทั้งประเทศไม่มีจุดใหม่นานเกินนี้ ถือว่าข้อมูลค้าง
SOURCES = ["VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT"]
BOUNDARY_FILE = "site/khaoyai.geojson"   # แนวเขตทางการ
BUFFER_FILE = "site/buffer500.geojson"   # แนวเขตขยายออกไป 500 ม.
OUTPUT_FILE = "site/hotspots.json"
AIR_FILE = "site/air.json"
AIR_HOST = "air4thai.pcd.go.th"
AIR_URL = f"https://{AIR_HOST}/services/getNewAQI_JSON.php"
THAI_TIME = timezone(timedelta(hours=7))


def download(url, context=None):
    request = urllib.request.Request(url, headers={"User-Agent": "khaoyai-firemap/1.0"})
    with urllib.request.urlopen(request, timeout=60, context=context) as response:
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


def download_secure(url):
    """เหมือน download แต่ถ้าเว็บส่งใบรับรองมาไม่ครบ จะโหลดใบกลางมาเติมให้"""
    try:
        return download(url)
    except urllib.error.URLError as error:
        if not isinstance(error.reason, ssl.SSLCertVerificationError):
            raise
    return download(url, context_with_missing_certificate(urllib.parse.urlparse(url).hostname))


def zone_of(lon, lat, park, buffer):
    if inside(lon, lat, park):
        return "park"        # ในเขตอุทยาน
    if inside(lon, lat, buffer):
        return "buffer"      # นอกเขตแต่ห่างไม่เกิน 500 ม.
    return None


def get_thai_hotspots(park, buffer, now, days=DAYS):
    """คืนค่า (จุดในพื้นที่, ข้อมูลค้างไหม) เวลาใน API ไทยเป็นเวลาไทยอยู่แล้ว"""
    query = urllib.parse.urlencode({
        "start_date": (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S"),
        "end_date": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "reserved_only": 0,
        "protected_only": 0,
    })
    features = json.loads(download_secure(THAI_API + "?" + query))["features"]
    if not features:          # ทั้งประเทศไม่มีเลย 2 วัน ให้ตรวจกับแหล่งสำรอง
        return [], True

    points = []
    newest = None
    for feature in features:
        lon, lat = feature["geometry"]["coordinates"][:2]
        p = feature["properties"]
        seen = datetime.strptime(p["full_date"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=THAI_TIME)
        if newest is None or seen > newest:
            newest = seen
        zone = zone_of(lon, lat, park, buffer)
        if zone:
            satellite = str(p["satellite_name"]).upper().replace("-", "")
            points.append({
                "lat": lat,
                "lon": lon,
                "zone": zone,
                "time": seen.strftime("%Y-%m-%d %H:%M"),
                "satellite": "SNPP" if "NPP" in satellite else satellite,
                "confidence": str(p.get("confidence") or "-"),
                "frp": None,      # API ไทยไม่มีค่าความแรงของไฟ
                "subdistrict": p.get("subdistrict_name_th") or "",
                "district": p.get("district_name_th") or "",
                "province": p.get("province_name_th") or "",
            })
    return points, now - newest > timedelta(hours=STALE_HOURS)


def get_hotspots(key, source, park, buffer):
    url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{source}/{BOX}/{DAYS}"
    text = download(url)
    if not text.startswith("latitude") and not text.startswith("country_id"):
        raise ValueError("FIRMS ไม่ได้ส่ง CSV กลับมา (เช็ก MAP_KEY)")

    points = []
    for row in csv.DictReader(io.StringIO(text)):
        lat = float(row["latitude"])
        lon = float(row["longitude"])
        zone = zone_of(lon, lat, park, buffer)
        if not zone:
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
                "confidence": {"l": "low", "n": "nominal", "h": "high"}.get(row["confidence"], row["confidence"]),
                "frp": float(row["frp"] or 0),
            }
        )
    return points


def openssl_x509(pem, *options):
    command = ["openssl", "x509", "-noout", *options]
    return subprocess.run(command, input=pem, capture_output=True, text=True, check=True).stdout


def is_self_signed(pem):
    """ใบรับรองต้นทาง (root) คือใบที่เซ็นให้ตัวเอง"""
    names = openssl_x509(pem, "-subject", "-issuer", "-nameopt", "RFC2253").splitlines()
    return names[0].split("=", 1)[1] == names[1].split("=", 1)[1]


def context_with_missing_certificate(host):
    """เว็บ Air4Thai ส่งใบรับรองมาไม่ครบ (ขาดใบกลาง) เบราว์เซอร์จะไปโหลดเองได้ แต่ Python ไม่ทำ

    ฟังก์ชันนี้โหลดใบกลางทีละชั้น ตามที่อยู่ซึ่งเขียนไว้ในใบรับรองใบก่อนหน้า
    การตรวจความปลอดภัยยังเปิดอยู่ครบ: สายใบรับรองต้องจบที่ต้นทางที่เครื่องเชื่อถืออยู่แล้ว
    ห้ามรับใบต้นทาง (root) ที่ดาวน์โหลดมา ไม่อย่างนั้นใครก็ปลอมเป็นเว็บนี้ได้
    """
    context = ssl.create_default_context()
    # ห้ามเชื่อใบกลางเดี่ยว ๆ ต้องต่อไปถึงต้นทางที่เชื่อถือได้เท่านั้น
    context.verify_flags &= ~getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)

    certificate = ssl.get_server_certificate((host, 443), timeout=30)   # อ่านแค่ใบรับรอง ยังไม่รับข้อมูล
    for _ in range(4):
        found = re.search(r"CA Issuers - URI:(http\S+)", openssl_x509(certificate, "-text"))
        if not found:
            break
        with urllib.request.urlopen(found.group(1), timeout=30) as response:
            data = response.read()
        if data.startswith(b"-----BEGIN"):
            certificate = data.decode("ascii")
        else:
            certificate = ssl.DER_cert_to_PEM_cert(data)
        if is_self_signed(certificate):
            break
        print("โหลดใบกลาง:", openssl_x509(certificate, "-subject", "-issuer", "-nameopt", "RFC2253").strip())
        context.load_verify_locations(cadata=certificate)
    return context


def download_air():
    try:
        return json.loads(download(AIR_URL))
    except urllib.error.URLError as error:
        if not isinstance(error.reason, ssl.SSLCertVerificationError):
            raise
    return json.loads(download(AIR_URL, context_with_missing_certificate(AIR_HOST)))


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
        print("Air4Thai ดึงไม่สำเร็จ:", getattr(error, "reason", type(error).__name__))
        result["ok"] = False
    with open(AIR_FILE, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    print("Air4Thai", len(result["stations"]), "สถานี")


def get_firms_all(park, buffer):
    """คืนค่า (จุด, ดาวเทียมที่ดึงไม่ได้) หรือ None ถ้าดึงไม่ได้เลย"""
    key = os.environ.get("FIRMS_MAP_KEY", "").strip()
    if not key:
        print("ยังไม่ได้ตั้ง FIRMS_MAP_KEY จึงใช้แหล่งสำรองไม่ได้")
        return None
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
        return None
    return points, failed


def choose_hotspots(park, buffer, now):
    """ใช้ API ไทยก่อน ถ้าล่มหรือข้อมูลค้างจึงใช้ FIRMS"""
    thai = None
    try:
        thai, stale = get_thai_hotspots(park, buffer, now)
        if not stale:
            return thai, "thai", []
        print("API ไทยข้อมูลค้าง ลองใช้ FIRMS")
    except Exception as error:
        print("API ไทยดึงไม่สำเร็จ:", getattr(error, "reason", type(error).__name__))

    firms = get_firms_all(park, buffer)
    if firms:
        return firms[0], "firms", firms[1]
    if thai is not None:
        return thai, "thai", ["ข้อมูลอาจไม่เป็นปัจจุบัน"]
    sys.exit("ดึงจุดความร้อนไม่ได้ทั้งสองแหล่ง")


def main():
    save_air()
    park = read_shape(BOUNDARY_FILE)
    buffer = read_shape(BUFFER_FILE)
    now = datetime.now(THAI_TIME)
    points, source, failed = choose_hotspots(park, buffer, now)

    points.sort(key=lambda p: p["time"], reverse=True)
    result = {
        "updated": now.strftime("%Y-%m-%d %H:%M"),
        "days": DAYS,
        "source": source,
        "failed": failed,
        "points": points,
    }
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    print("แหล่งข้อมูล:", source, "· บันทึกแล้ว", len(points), "จุด")


if __name__ == "__main__":
    main()
