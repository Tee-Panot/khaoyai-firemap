"""สรุปจุดความร้อนรอบ 24 ชั่วโมง (06.00 เมื่อวาน ถึง 06.00 วันนี้) ส่งเข้า Telegram ทุกเช้า

workflow daily-summary เริ่มรันก่อนเวลา แล้วสคริปต์นี้รอจนถึง 06.00 น. จึงดึงข้อมูลและส่ง
ตั้ง SEND=false จะแค่พิมพ์ข้อความออกมาดู ไม่ส่งจริง
"""
import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta

from alerts import SITE_URL, STATION_FILE, nearest_station, read_json, send_telegram
from fetch import BOUNDARY_FILE, BUFFER_FILE, SOURCES, THAI_TIME, get_thai_hotspots, read_shape
from history import fetch_range

SEND_HOUR = 6
MAX_POINTS = 15                        # ข้อความ Telegram ยาวได้จำกัด
MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]


def short_date(moment):
    return f"{moment.day} {MONTHS[moment.month - 1]}"


def point_time(p):
    return datetime.strptime(p["time"], "%Y-%m-%d %H:%M").replace(tzinfo=THAI_TIME)


def get_firms_week(park, buffer, end):
    """แหล่งสำรอง: ไม่มีชื่อตำบล อำเภอ จังหวัด"""
    key = os.environ.get("FIRMS_MAP_KEY", "").strip()
    if not key:
        return None
    points = []
    try:
        for source in SOURCES:
            for row in fetch_range(key, source, (end - timedelta(days=8)).date(), end.date(), park, buffer):
                points.append({"time": row[1], "lat": row[2], "lon": row[3],
                               "zone": "park" if row[4] == "p" else "buffer",
                               "subdistrict": "", "district": "", "province": ""})
    except (Exception, SystemExit) as error:
        print("FIRMS ดึงไม่สำเร็จ:", type(error).__name__)
        return None
    return points


def get_week(park, buffer, end):
    """คืนค่า (จุดย้อนหลัง 7 วัน, ชื่อแหล่งข้อมูล) หรือ (None, None) ถ้าดึงไม่ได้เลย"""
    thai = None
    for attempt in range(3):
        try:
            thai, stale = get_thai_hotspots(park, buffer, end, days=7)
            if not stale:
                return thai, "WFSRU/ThaiREN"
            break
        except Exception as error:
            print("API ไทยดึงไม่สำเร็จ:", type(error).__name__)
            time.sleep(30)
    firms = get_firms_week(park, buffer, end)
    if firms is not None:
        return firms, "NASA FIRMS (แหล่งสำรอง)"
    if thai:
        return thai, "WFSRU/ThaiREN (ข้อมูลอาจไม่เป็นปัจจุบัน)"
    return None, None


def top_district(points):
    names = Counter(f'อ.{p["district"]} จ.{p["province"]}' for p in points if p["district"])
    if not names:
        return "ไม่ทราบ (แหล่งข้อมูลไม่มีชื่ออำเภอ)"
    best = max(names.values())
    return ", ".join(n for n, c in names.items() if c == best) + f" ({best} จุด)"


def counts(points):
    park = sum(p["zone"] == "park" for p in points)
    return f"{len(points)} จุด (ในเขต {park} · กันชน {len(points) - park})"


def make_summary(week, source, end, stations):
    start = end - timedelta(days=1)
    header = f"📅 {short_date(start)} 06:00 – {short_date(end)} 06:00 น."
    if week is None:
        return (f"⚠️ สรุปจุดความร้อน เขาใหญ่\n{header}\n\nดึงข้อมูลไม่ได้ (ไม่ได้แปลว่าไม่มีจุดความร้อน)\n"
                f"กรุณาตรวจสอบที่แหล่งข้อมูลโดยตรง\n{SITE_URL}")

    week = [p for p in week if end - timedelta(days=7) <= point_time(p) < end]
    day = sorted((p for p in week if point_time(p) >= start), key=lambda p: (p["zone"] != "park", p["time"]))
    title = "🔥 สรุปจุดความร้อน เขาใหญ่" if day else "✅ สรุปจุดความร้อน เขาใหญ่"
    lines = [title, header, ""]
    lines.append("รวม " + counts(day) if day else "ไม่พบจุดความร้อนในรอบ 24 ชม.")
    lines.append("📈 7 วันล่าสุด: " + counts(week))
    if day:
        lines.append("📍 พบมากสุด: " + top_district(day))
    elif week:
        lines.append("📍 พบมากสุดใน 7 วัน: " + top_district(week))

    for number, p in enumerate(day[:MAX_POINTS], 1):
        zone = "🔴 ในเขต" if p["zone"] == "park" else "🟠 กันชน"
        name, km = nearest_station(p, stations)
        seen = point_time(p)
        lines.append(f"\n{number}) {zone} · {short_date(seen)} {seen:%H:%M} น.")
        if p["district"]:
            lines.append(f'ต.{p["subdistrict"]} อ.{p["district"]} จ.{p["province"]}')
        lines.append(f"ใกล้ {name} {km:.1f} กม.")
        lines.append(f'https://www.google.com/maps?q={p["lat"]:.5f},{p["lon"]:.5f}')
    if len(day) > MAX_POINTS:
        lines.append(f"\n...และอีก {len(day) - MAX_POINTS} จุด ดูต่อในแผนที่")
    lines.append(f"\nแผนที่: {SITE_URL}\nแหล่งข้อมูล: {source}")
    return "\n".join(lines)


def main():
    send = os.environ.get("SEND") == "true"
    test = os.environ.get("TEST") == "true"
    now = datetime.now(THAI_TIME)
    end = now.replace(hour=SEND_HOUR, minute=0, second=0, microsecond=0)
    if test or not send:
        if now < end:                       # ลองดู: ใช้รอบ 06.00 ล่าสุดที่ผ่านมาแล้ว
            end -= timedelta(days=1)
    elif now < end:
        wait = (end - now).total_seconds()
        if wait > 3 * 3600:
            sys.exit("เริ่มเร็วเกินไป ไม่ส่ง")
        print("รอส่งตอน 06.00 น. อีก", int(wait // 60), "นาที", flush=True)
        time.sleep(wait)

    week, source = get_week(read_shape(BOUNDARY_FILE), read_shape(BUFFER_FILE), end)
    text = make_summary(week, source, end, read_json(STATION_FILE, None)["features"])
    if test:
        text = "🧪 ข้อความทดสอบ\n" + text
    print(text)
    if not send:
        print("\n(ยังไม่ส่งจริง)")
        return
    try:
        send_telegram(text)
    except Exception as error:
        sys.exit(f"ส่ง Telegram ไม่สำเร็จ: {type(error).__name__} {getattr(error, 'code', '')}")
    print("\nส่งเข้า Telegram แล้ว")
    if week is None:
        sys.exit(1)


if __name__ == "__main__":
    main()
