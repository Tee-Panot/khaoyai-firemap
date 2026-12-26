"""ตรวจจุดความร้อนถี่ขึ้นในช่วงหลังดาวเทียม NOAA-20 / NOAA-21 ผ่าน

รอจนถึงเวลา แล้วสั่งให้ workflow update-map รันเพิ่ม (รอบปกติทุก 30 นาทียังทำงานตามเดิม)
"""
import subprocess
import time
from datetime import datetime, timedelta

from passes import THAI_TIME, predict

AFTER_PASS = [20, 35, 50, 70, 90, 120, 160]   # นาทีหลังดาวเทียมผ่าน ที่จะตรวจเพิ่ม
MAX_MINUTES = 340                              # งานใน GitHub รันได้ไม่เกิน 6 ชม.
MIN_GAP = timedelta(minutes=8)


def check_times(passes, now):
    end = now + timedelta(minutes=MAX_MINUTES)
    wanted = sorted(datetime.fromisoformat(p["time"]) + timedelta(minutes=m) for p in passes for m in AFTER_PASS)
    times = []
    for moment in wanted:
        if now < moment <= end and (not times or moment - times[-1] >= MIN_GAP):
            times.append(moment)
    return times


def main():
    now = datetime.now(THAI_TIME)
    times = check_times(predict(now - timedelta(hours=4)), now)
    print("จะตรวจเพิ่มเวลา:", ", ".join(f"{t:%H:%M}" for t in times) or "ไม่มี", flush=True)
    for moment in times:
        time.sleep(max(0, (moment - datetime.now(THAI_TIME)).total_seconds()))
        result = subprocess.run(["gh", "workflow", "run", "update.yml", "--ref", "main"])
        print(f"{datetime.now(THAI_TIME):%H:%M}", "สั่งตรวจแล้ว" if result.returncode == 0 else "สั่งตรวจไม่สำเร็จ", flush=True)


if __name__ == "__main__":
    main()
