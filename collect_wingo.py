#!/usr/bin/env python3
"""
WinGo 30s & 1m 7-Day Auto-Collector (GitHub Actions Ready)
- Fetches latest 1,000 draws from Sky Predictor API for both 30s and 1m
- Decodes exact IST Date, Day, and Time from issueNumber
- Deduplicates by issueNumber, keeps full archive + last-7-days TXT & CSV
- Generates clean summary report (and optional PDF if fpdf2 is installed)
"""

import csv
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone

API_BASE = "https://sky-predictor-1012593186417.asia-southeast1.run.app/api/wingo-history-"
ENDPOINTS = {
    "30s": API_BASE + "30s-1000",
    "1m": API_BASE + "1m-1000",
}
DATA_DIR = "data"
IST = timezone(timedelta(hours=5, minutes=30))
DAYS_KEEP = 7


def decode_ist_from_issue(issue: str, mode: str):
    """Decode exact IST datetime from WinGo issueNumber (UTC date + round index)."""
    s = str(issue or "").strip()
    cyc_sec = 60 if mode == "1m" else 30
    if re.fullmatch(r"\d{12,}", s):
        y, mo, da = int(s[0:4]), int(s[4:6]), int(s[6:8])
        rn = int(s[-4:])
        if 2020 <= y <= 2100 and 1 <= mo <= 12 and 1 <= da <= 31 and rn >= 1:
            start_utc = datetime(y, mo, da, tzinfo=timezone.utc) + timedelta(seconds=(rn - 1) * cyc_sec)
            return start_utc.astimezone(IST)
    return datetime.now(IST)


def get_color(num: int) -> str:
    if num == 0:
        return "RED+VIOLET"
    if num == 5:
        return "GREEN+VIOLET"
    return "GREEN" if num % 2 == 1 else "RED"


def fetch_api_rows(url: str, retries: int = 3):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                f"{url}?t={int(time.time() * 1000)}",
                headers={"User-Agent": "Mozilla/5.0 WinGoCollector/1.0", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            rows = (data.get("data") or {}).get("list") or []
            if isinstance(rows, list) and len(rows) > 0:
                return rows
            last_err = f"Empty list returned (code={data.get('code')})"
        except Exception as e:
            last_err = str(e)
        if attempt < retries:
            time.sleep(3 * attempt)
    raise RuntimeError(f"Failed fetching {url}: {last_err}")


def load_existing_csv(csv_path: str):
    records = {}
    if not os.path.exists(csv_path):
        return records
    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            iss = str(row.get("issueNumber", "")).strip()
            if iss:
                records[iss] = row
    return records


def save_outputs(mode: str, records: dict):
    os.makedirs(DATA_DIR, exist_ok=True)
    # Sort oldest -> newest by numeric issueNumber
    ordered = sorted(records.values(), key=lambda r: int(r["issueNumber"]))

    # Filter last 7 full days (IST)
    now_ist = datetime.now(IST)
    cutoff_date = (now_ist - timedelta(days=DAYS_KEEP)).strftime("%Y-%m-%d")
    last_7d = [r for r in ordered if r["date"] >= cutoff_date]

    fieldnames = ["issueNumber", "date", "day", "time_ist", "number", "size", "color"]

    # 1. Save full CSV (master storage)
    csv_path = os.path.join(DATA_DIR, f"wingo_{mode}.csv")
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(ordered)

    # 2. Save clean readable 7-day TXT file
    txt_path = os.path.join(DATA_DIR, f"wingo_{mode}_7days.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(f"=== WINGO {mode.upper()} — 7-DAY COLLECTED RESULTS (IST) ===\n")
        f.write(f"Updated (IST): {now_ist.strftime('%Y-%m-%d %H:%M:%S %A')}\n")
        f.write(f"Total 7-Day Rounds: {len(last_7d)} | All-Time Archived: {len(ordered)}\n")
        f.write("-" * 78 + "\n")
        f.write(f"{'DATE':<12} {'DAY':<10} {'TIME IST':<10} {'PERIOD':<19} {'NUM':<4} {'SIZE':<6} {'COLOR'}\n")
        f.write("-" * 78 + "\n")
        for r in last_7d:
            f.write(
                f"{r['date']:<12} {r['day']:<10} {r['time_ist']:<10} "
                f"{r['issueNumber']:<19} {r['number']:<4} {r['size']:<6} {r['color']}\n"
            )

    # 3. Check for any missing issue gaps in last 7 days
    gaps = 0
    for i in range(1, len(last_7d)):
        diff = int(last_7d[i]["issueNumber"]) - int(last_7d[i - 1]["issueNumber"])
        if diff > 1 and last_7d[i]["date"] == last_7d[i - 1]["date"]:
            gaps += (diff - 1)

    return {
        "mode": mode,
        "total_all": len(ordered),
        "total_7d": len(last_7d),
        "first_ts": f"{last_7d[0]['date']} {last_7d[0]['time_ist']}" if last_7d else "N/A",
        "last_ts": f"{last_7d[-1]['date']} {last_7d[-1]['time_ist']}" if last_7d else "N/A",
        "gaps": gaps,
    }


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    summaries = []
    for mode, url in ENDPOINTS.items():
        csv_path = os.path.join(DATA_DIR, f"wingo_{mode}.csv")
        records = load_existing_csv(csv_path)
        before = len(records)

        raw_rows = fetch_api_rows(url)
        added = 0
        for item in raw_rows:
            iss = str(item.get("issueNumber", "")).strip()
            raw_num = item.get("number")
            if not re.fullmatch(r"\d+", iss) or raw_num is None:
                continue
            try:
                num = int(raw_num)
            except ValueError:
                continue
            if not (0 <= num <= 9):
                continue
            if iss not in records:
                added += 1
            dt_ist = decode_ist_from_issue(iss, mode)
            records[iss] = {
                "issueNumber": iss,
                "date": dt_ist.strftime("%Y-%m-%d"),
                "day": dt_ist.strftime("%A"),
                "time_ist": dt_ist.strftime("%H:%M:%S"),
                "number": str(num),
                "size": "BIG" if num >= 5 else "SMALL",
                "color": get_color(num),
            }

        info = save_outputs(mode, records)
        info["added"] = added
        info["before"] = before
        summaries.append(info)
        print(f"[{mode}] Added: {added} | 7-Day Total: {info['total_7d']} | Gaps: {info['gaps']}")

    # Write status summary file
    now_ist = datetime.now(IST)
    sum_path = os.path.join(DATA_DIR, "STATUS_SUMMARY.txt")
    with open(sum_path, "w", encoding="utf-8") as f:
        f.write("WINGO 7-DAY COLLECTOR STATUS\n")
        f.write(f"Last Sync (IST): {now_ist.strftime('%Y-%m-%d %H:%M:%S %A')}\n")
        f.write("=" * 60 + "\n")
        for s in summaries:
            f.write(
                f"Mode {s['mode'].upper()}: {s['total_7d']} rounds (7-day) | "
                f"+{s['added']} new | Gaps: {s['gaps']} | "
                f"Range: {s['first_ts']} -> {s['last_ts']}\n"
            )


if __name__ == "__main__":
    main()
