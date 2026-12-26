"""ส่งแจ้งเตือนจุดความร้อนใหม่ (ในเขตและแนวกันชน) เข้า Telegram และ LINE"""
import json
import math
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

HOTSPOT_FILE = "site/hotspots.json"
STATION_FILE = "site/stations.geojson"
STATE_FILE = "state/alerted.json"     # จำว่าจุดไหนส่งไปแล้ว จะได้ไม่ส่งซ้ำ
SITE_URL = "https://tee-panot.github.io/khaoyai-firemap/"
MAX_POINTS = 10                        # จำนวนจุดที่เขียนรายละเอียดในข้อความเดียว


def read_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def distance_km(lat1, lon1, lat2, lon2):
    """ระยะทางเส้นตรงบนผิวโลก (สูตร haversine)"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(a))


def nearest_station(point, stations):
    def how_far(station):
        lon, lat = station["geometry"]["coordinates"]
        return distance_km(point["lat"], point["lon"], lat, lon)

    best = min(stations, key=how_far)
    return best["properties"]["name"], how_far(best)


def point_id(p):
    return f'{p["time"]}|{p["satellite"]}|{p["lat"]:.5f}|{p["lon"]:.5f}'


def already_sent(p, sent):
    """จุดเดียวกันจากสองแหล่งอาจมีพิกัดต่างกันเล็กน้อย จึงเทียบเวลา ดาวเทียม และระยะไม่เกิน 500 ม."""
    for item in sent:
        time, satellite, lat, lon = item.split("|")
        if (time == p["time"] and satellite == p["satellite"]
                and distance_km(p["lat"], p["lon"], float(lat), float(lon)) <= 0.5):
            return True
    return False


def make_message(points, stations):
    lines = [f"🔥 พบจุดความร้อนใหม่ {len(points)} จุด อุทยานแห่งชาติเขาใหญ่"]
    for number, p in enumerate(points[:MAX_POINTS], 1):
        zone = "ในเขตอุทยาน" if p["zone"] == "park" else "แนวกันชน 500 ม."
        name, km = nearest_station(p, stations)
        area = ""
        if p.get("district"):          # แหล่งสำรอง FIRMS ไม่มีชื่อตำบล อำเภอ จังหวัด
            area = f'ต.{p["subdistrict"]} อ.{p["district"]} จ.{p["province"]}\n'
        lines.append(
            f'\n{number}) {zone} · {p["time"]} น. ({p["satellite"]})\n'
            f'{area}'
            f'ใกล้ {name} ประมาณ {km:.1f} กม. (เส้นตรง)\n'
            f'https://www.google.com/maps?q={p["lat"]:.5f},{p["lon"]:.5f}'
        )
    if len(points) > MAX_POINTS:
        lines.append(f"\n...และอีก {len(points) - MAX_POINTS} จุด")
    lines.append(f"\nแผนที่: {SITE_URL}\nข้อมูลดาวเทียม ต้องตรวจสอบหน้างานก่อน")
    return "\n".join(lines)


def post_json(url, body, headers=None):
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        response.read()


def send_telegram(text):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()
    post_json(f"https://api.telegram.org/bot{token}/sendMessage", {"chat_id": chat_id, "text": text})


def send_line(text):
    """ส่งแบบ broadcast คือทุกคนที่เพิ่ม LINE Official Account นี้เป็นเพื่อนจะได้รับ"""
    token = os.environ["LINE_CHANNEL_TOKEN"].strip()
    post_json(
        "https://api.line.me/v2/bot/message/broadcast",
        {"messages": [{"type": "text", "text": text}]},
        {"Authorization": "Bearer " + token},
    )


def ready_channels():
    """ใช้เฉพาะช่องทางที่ใส่ Secrets ครบแล้ว"""
    channels = {}
    if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        channels["telegram"] = send_telegram
    if os.environ.get("LINE_CHANNEL_TOKEN"):
        channels["line"] = send_line
    return channels


def main():
    channels = ready_channels()
    if not channels:
        print("ยังไม่ได้ตั้งค่า Telegram หรือ LINE จึงไม่ส่ง")
        return

    test = os.environ.get("TEST_ALERT") == "true"
    points = read_json(HOTSPOT_FILE, {"points": []})["points"]
    stations = read_json(STATION_FILE, None)["features"]
    state = read_json(STATE_FILE, {})
    oldest = (datetime.now(timezone(timedelta(hours=7))) - timedelta(days=5)).strftime("%Y-%m-%d")
    failed = False

    for name, send in channels.items():
        sent = [i for i in state.get(name, []) if i >= oldest]     # ลบรายการเก่า
        new_points = [p for p in points if not already_sent(p, sent)]
        try:
            if test:
                send("✅ ทดสอบระบบแจ้งเตือนไฟป่าเขาใหญ่ (ไม่ใช่เหตุจริง)\n" + SITE_URL)
                print(name, "ส่งข้อความทดสอบแล้ว")
            if new_points:
                send(make_message(new_points, stations))
                sent += [point_id(p) for p in new_points]
                print(name, "แจ้งเตือน", len(new_points), "จุด")
            else:
                print(name, "ไม่มีจุดใหม่")
        except Exception as error:
            # ห้ามพิมพ์ URL เพราะมี token อยู่ข้างใน
            print(name, "ส่งไม่สำเร็จ:", type(error).__name__, getattr(error, "code", ""))
            failed = True
        state[name] = sent

    os.makedirs("state", exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
