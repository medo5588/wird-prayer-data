#!/usr/bin/env python3
"""
Wird Muslim — Official Morocco 2027 Prayer Tables Builder & Validator
Zero external dependencies (Python 3.9+ standard library only).

Usage:
  1) Pull current official tables from habous.gov.ma and merge into 2027 JSONs:
     python scripts/build_morocco_2027.py --mode habous --year 2027 --bump-version

  2) Convert official CSV files placed in csv_input/<zoneId>_2027.csv:
     python scripts/build_morocco_2027.py --mode csv --csv-dir csv_input --year 2027 --bump-version

  3) Validate all generated tables & index against RemotePrayerDataValidator rules:
     python scripts/build_morocco_2027.py --mode validate --year 2027
"""

import argparse
import csv
import datetime
import html
import json
import re
import ssl
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

MAX_BYTES = 512 * 1024
ZONE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
HABOUS_BASE_URL = "https://www.habous.gov.ma/prieres/horaire_hijri_2.php"

MOROCCO_ZONES = [
    {"zoneId": "ma_casablanca", "countryCode": "MA", "nameAr": "الدار البيضاء", "nameEn": "Casablanca", "habousAliases": ["الدار البيضاء", "casablanca"], "lat": 33.5731, "lng": -7.5898, "radiusKm": 25.0},
    {"zoneId": "ma_rabat", "countryCode": "MA", "nameAr": "الرباط", "nameEn": "Rabat", "habousAliases": ["الرباط", "rabat"], "lat": 34.0209, "lng": -6.8416, "radiusKm": 25.0},
    {"zoneId": "ma_marrakech", "countryCode": "MA", "nameAr": "مراكش", "nameEn": "Marrakech", "habousAliases": ["مراكش", "marrakech"], "lat": 31.6295, "lng": -7.9811, "radiusKm": 30.0},
    {"zoneId": "ma_fes", "countryCode": "MA", "nameAr": "فاس", "nameEn": "Fes", "habousAliases": ["فاس", "fès", "fes"], "lat": 34.0181, "lng": -5.0078, "radiusKm": 25.0},
    {"zoneId": "ma_tangier", "countryCode": "MA", "nameAr": "طنجة", "nameEn": "Tangier", "habousAliases": ["طنجة", "tanger", "tangier"], "lat": 35.7595, "lng": -5.8340, "radiusKm": 25.0},
    {"zoneId": "ma_agadir", "countryCode": "MA", "nameAr": "أكادير", "nameEn": "Agadir", "habousAliases": ["أكادير", "اكادير", "agadir"], "lat": 30.4278, "lng": -9.5981, "radiusKm": 30.0},
    {"zoneId": "ma_meknes", "countryCode": "MA", "nameAr": "مكناس", "nameEn": "Meknes", "habousAliases": ["مكناس", "meknès", "meknes"], "lat": 33.8935, "lng": -5.5473, "radiusKm": 25.0},
    {"zoneId": "ma_oujda", "countryCode": "MA", "nameAr": "وجدة", "nameEn": "Oujda", "habousAliases": ["وجدة", "oujda"], "lat": 34.6814, "lng": -1.9086, "radiusKm": 30.0},
    {"zoneId": "ma_kenitra", "countryCode": "MA", "nameAr": "القنيطرة", "nameEn": "Kenitra", "habousAliases": ["القنيطرة", "kénitra", "kenitra"], "lat": 34.2610, "lng": -6.5802, "radiusKm": 20.0},
    {"zoneId": "ma_tetouan", "countryCode": "MA", "nameAr": "تطوان", "nameEn": "Tetouan", "habousAliases": ["تطوان", "tétouan", "tetouan"], "lat": 35.5889, "lng": -5.3626, "radiusKm": 20.0},
    {"zoneId": "ma_safi", "countryCode": "MA", "nameAr": "آسفي", "nameEn": "Safi", "habousAliases": ["آسفي", "اسفي", "safi"], "lat": 32.2994, "lng": -9.2372, "radiusKm": 25.0},
    {"zoneId": "ma_laayoune", "countryCode": "MA", "nameAr": "العيون", "nameEn": "Laayoune", "habousAliases": ["العيون", "laâyoune", "laayoune"], "lat": 27.1253, "lng": -13.1625, "radiusKm": 40.0},
]

ARABIC_MONTHS = {
    "يناير": 1, "جانفي": 1, "janvier": 1, "jan": 1,
    "فبراير": 2, "فيفري": 2, "février": 2, "fevrier": 2, "feb": 2,
    "مارس": 3, "mars": 3, "mar": 3,
    "أبريل": 4, "ابريل": 4, "أفريل": 4, "avril": 4, "apr": 4,
    "ماي": 5, "مايو": 5, "mai": 5, "may": 5,
    "يونيو": 6, "جوان": 6, "juin": 6, "jun": 6,
    "يوليوز": 7, "يوليو": 7, "جويلية": 7, "juillet": 7, "jul": 7,
    "غشت": 8, "أغسطس": 8, "اوت": 8, "أوت": 8, "août": 8, "aout": 8, "aug": 8,
    "شتنبر": 9, "سبتمبر": 9, "septembre": 9, "sep": 9,
    "أكتوبر": 10, "اكتوبر": 10, "octobre": 10, "oct": 10,
    "نونبر": 11, "نوفمبر": 11, "novembre": 11, "nov": 11,
    "دجنبر": 12, "ديسمبر": 12, "décembre": 12, "decembre": 12, "dec": 12,
}


def normalize_digits(text: str) -> str:
    trans = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    return text.translate(trans)


def normalize_time(raw: str) -> str:
    s = normalize_digits(raw.strip())
    m = re.search(r"(\d{1,2})\s*[:hH]\s*(\d{2})", s)
    if not m:
        raise ValueError(f"Invalid time format: {raw!r}")
    hh, mm = int(m.group(1)), int(m.group(2))
    formatted = f"{hh:02d}:{mm:02d}"
    if not TIME_RE.match(formatted):
        raise ValueError(f"Out-of-range time: {formatted}")
    return formatted


def to_minutes(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def normalize_date_key(raw: str, year: int) -> str:
    s = normalize_digits(raw.strip())
    m_full = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$", s)
    if m_full:
        y, mo, da = int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))
        if y != year:
            raise ValueError(f"Row year {y} != target year {year}")
        datetime.date(y, mo, da)
        return f"{mo:02d}-{da:02d}"
    m_md = re.match(r"^(\d{1,2})[-/](\d{1,2})$", s)
    if m_md:
        mo, da = int(m_md.group(1)), int(m_md.group(2))
        datetime.date(year, mo, da)
        return f"{mo:02d}-{da:02d}"
    raise ValueError(f"Unsupported date key: {raw!r} (use YYYY-MM-DD or MM-DD)")


def validate_table_data(zone_id: str, year: int, days: Dict[str, List[str]]) -> List[str]:
    warnings: List[str] = []
    if not ZONE_ID_RE.match(zone_id):
        raise ValueError(f"Invalid zoneId: {zone_id}")
    if not (2020 <= year <= 2100):
        raise ValueError(f"Invalid year: {year}")
    if not days:
        raise ValueError(f"Empty days object for {zone_id}")

    prev_date: Optional[datetime.date] = None
    prev_mins: Optional[List[int]] = None

    for key in sorted(days.keys()):
        if not re.match(r"^\d{2}-\d{2}$", key):
            raise ValueError(f"{zone_id}: invalid MM-DD key {key}")
        mo, da = map(int, key.split("-"))
        cur_date = datetime.date(year, mo, da)
        times = days[key]
        if not isinstance(times, list) or len(times) != 6:
            raise ValueError(f"{zone_id} {key}: expected 6 prayer times")
        mins: List[int] = []
        for idx, t in enumerate(times):
            if not TIME_RE.match(t):
                raise ValueError(f"{zone_id} {key}[{idx}]: invalid HH:mm '{t}'")
            mins.append(to_minutes(t))
        for i in range(5):
            if not (mins[i] < mins[i + 1]):
                raise ValueError(f"{zone_id} {key}: non-ascending times {times}")

        if prev_date and prev_mins and (cur_date - prev_date).days == 1:
            deltas = [abs(mins[i] - prev_mins[i]) for i in range(6)]
            max_delta = max(deltas)
            if max_delta > 6:
                is_dst_shift = all(55 <= d <= 65 for d in deltas)
                if is_dst_shift:
                    warnings.append(f"{zone_id} {key}: detected Ramadan/DST 1-hour shift (OK)")
                else:
                    warnings.append(f"{zone_id} {key}: unusual jump max={max_delta} min ({prev_mins} -> {mins})")
        prev_date, prev_mins = cur_date, mins

    return warnings


def http_get(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) WirdPrayerDataBuilder/1.0",
            "Accept-Language": "ar,fr;q=0.8,en;q=0.5",
        },
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        raw = resp.read()
        for enc in ("utf-8", "windows-1256", "iso-8859-1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")


def discover_habous_city_ids(page_html: str) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for m in re.finditer(r"<option[^>]*value=[\"']?(\d+)[\"']?[^>]*>(.*?)</option>", page_html, re.I | re.S):
        cid = m.group(1).strip()
        label = re.sub(r"<[^>]+>", "", html.unescape(m.group(2))).strip().lower()
        if label:
            mapping[label] = cid
    return mapping


def parse_habous_month_html(page_html: str, target_year: int) -> Dict[str, List[str]]:
    days: Dict[str, List[str]] = {}
    # Find Gregorian month name(s) in header
    clean_text = re.sub(r"<[^>]+>", " ", html.unescape(page_html))
    clean_text = normalize_digits(clean_text)

    detected_months: List[int] = []
    for name, m_num in ARABIC_MONTHS.items():
        if re.search(rf"\b{re.escape(name)}\b", clean_text, re.I):
            if m_num not in detected_months:
                detected_months.append(m_num)

    current_month = detected_months[0] if detected_months else None
    last_day = 0

    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page_html, re.I | re.S):
        cells = [
            normalize_digits(re.sub(r"<[^>]+>", " ", html.unescape(td)).strip())
            for td in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.I | re.S)
        ]
        times = []
        for c in cells:
            m = re.search(r"\b(\d{1,2}\s*[:hH]\s*\d{2})\b", c)
            if m:
                times.append(normalize_time(m.group(1)))
        if len(times) < 6:
            continue
        six_times = times[-6:]

        # Extract Gregorian day number from early cells
        greg_day: Optional[int] = None
        greg_month = current_month
        for c in cells[:4]:
            for name, m_num in ARABIC_MONTHS.items():
                if name in c.lower():
                    greg_month = m_num
            nums = re.findall(r"\b([1-9]|[12]\d|3[01])\b", c)
            if nums:
                greg_day = int(nums[-1])

        if greg_day is None or greg_month is None:
            continue
        if last_day and greg_day < last_day and len(detected_months) > 1:
            idx = detected_months.index(greg_month) if greg_month in detected_months else 0
            if idx + 1 < len(detected_months):
                greg_month = detected_months[idx + 1]
                current_month = greg_month
        last_day = greg_day

        try:
            datetime.date(target_year, greg_month, greg_day)
            days[f"{greg_month:02d}-{greg_day:02d}"] = six_times
        except ValueError:
            continue

    return days


def load_csv_days(csv_path: Path, year: int) -> Dict[str, List[str]]:
    days: Dict[str, List[str]] = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"Empty CSV: {csv_path}")
        lower_map = {name.strip().lower(): name for name in reader.fieldnames}

        def pick(row: dict, *candidates: str) -> str:
            for c in candidates:
                if c in lower_map and row[lower_map[c]] is not None:
                    return row[lower_map[c]]
            raise ValueError(f"Missing column {candidates} in {csv_path}")

        for row in reader:
            raw_date = pick(row, "date", "day", "mm-dd")
            if not raw_date.strip():
                continue
            key = normalize_date_key(raw_date, year)
            times = [
                normalize_time(pick(row, "fajr")),
                normalize_time(pick(row, "sunrise", "shurooq")),
                normalize_time(pick(row, "dhuhr", "zuhr")),
                normalize_time(pick(row, "asr")),
                normalize_time(pick(row, "maghrib")),
                normalize_time(pick(row, "isha")),
            ]
            days[key] = times
    return days


def write_json_checked(path: Path, payload: dict) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    size = len(serialized.encode("utf-8"))
    if size >= MAX_BYTES:
        raise ValueError(f"{path} exceeds 512 KB limit ({size} bytes)")
    path.write_text(serialized + "\n", encoding="utf-8")
    return size


def load_existing_table(path: Path) -> Tuple[int, Dict[str, List[str]]]:
    if not path.exists():
        return 1, {}
    data = json.loads(path.read_text(encoding="utf-8"))
    ver = int(data.get("version", 1))
    raw_days = data.get("days", {})
    days: Dict[str, List[str]] = {}
    for k, v in raw_days.items():
        if isinstance(v, list) and len(v) == 6:
            days[k] = v
        elif isinstance(v, dict):
            days[k] = [v["fajr"], v.get("sunrise", v.get("shurooq")), v.get("dhuhr", v.get("zuhr")), v["asr"], v["maghrib"], v["isha"]]
    return ver, days


def update_index_and_manifest(repo_root: Path, active_zones: Dict[str, int], year: int, bump_manifest: bool) -> None:
    index_path = repo_root / "tables" / "index.json"
    existing_zones = []
    if index_path.exists():
        old_idx = json.loads(index_path.read_text(encoding="utf-8"))
        existing_zones = old_idx.get("zones", []) if isinstance(old_idx, dict) else old_idx

    # Preserve non-MA zones if any exist
    kept_zones = [z for z in existing_zones if z.get("zoneId") not in active_zones]

    for z in MOROCCO_ZONES:
        zid = z["zoneId"]
        if zid not in active_zones:
            continue
        kept_zones.append({
            "zoneId": zid,
            "countryCode": "MA",
            "nameAr": z["nameAr"],
            "nameEn": z["nameEn"],
            "lat": z["lat"],
            "lng": z["lng"],
            "radiusKm": z["radiusKm"],
            "timeZoneId": "Africa/Casablanca",
            "availableYears": [year],
            "tableVersions": {str(year): active_zones[zid]},
            "pathTemplate": "tables/{zoneId}_{year}.json",
        })

    idx_payload = {"zones": kept_zones}
    idx_size = len(json.dumps(idx_payload, ensure_ascii=False, indent=2).encode("utf-8"))
    if idx_size >= MAX_BYTES:
        raise ValueError("tables/index.json exceeds 512 KB")
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(idx_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] Updated tables/index.json ({len(kept_zones)} zones, {idx_size} bytes)")

    manifest_path = repo_root / "manifest.json"
    if bump_manifest and manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        old_v = int(manifest.get("tablesIndexVersion", 1))
        manifest["tablesIndexVersion"] = old_v + 1
        manifest["updatedAt"] = datetime.date.today().isoformat()
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[OK] Bumped manifest.json tablesIndexVersion: {old_v} -> {old_v + 1}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and validate Morocco 2027 official prayer tables.")
    parser.add_argument("--mode", choices=["habous", "csv", "validate"], required=True)
    parser.add_argument("--repo-root", default=".", help="Path to wird-prayer-data repo root")
    parser.add_argument("--csv-dir", default="csv_input", help="Directory containing <zoneId>_<year>.csv")
    parser.add_argument("--year", type=int, default=2027)
    parser.add_argument("--bump-version", action="store_true", help="Increment table version & manifest tablesIndexVersion")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    tables_dir = repo_root / "tables"

    if args.mode == "validate":
        index_path = tables_dir / "index.json"
        if not index_path.exists():
            print("[ERR] tables/index.json not found")
            return 1
        idx = json.loads(index_path.read_text(encoding="utf-8"))
        zones = idx.get("zones", []) if isinstance(idx, dict) else idx
        for z in zones:
            zid = z["zoneId"]
            expected_ver = int(z.get("tableVersions", {}).get(str(args.year), 1))
            tpath = tables_dir / f"{zid}_{args.year}.json"
            if not tpath.exists():
                print(f"[ERR] Missing table file: {tpath}")
                return 1
            raw_size = tpath.stat().st_size
            if raw_size >= MAX_BYTES:
                print(f"[ERR] {tpath.name} exceeds 512 KB ({raw_size} bytes)")
                return 1
            ver, days = load_existing_table(tpath)
            if ver != expected_ver:
                print(f"[ERR] Version mismatch for {zid}: table={ver}, index={expected_ver}")
                return 1
            warns = validate_table_data(zid, args.year, days)
            print(f"[PASS] {tpath.name}: {len(days)} days, v{ver}, {raw_size/1024:.1f} KB")
            for w in warns:
                print(f"   [WARN] {w}")
        return 0

    active_versions: Dict[str, int] = {}

    if args.mode == "csv":
        csv_dir = Path(args.csv_dir)
        for z in MOROCCO_ZONES:
            zid = z["zoneId"]
            csv_file = csv_dir / f"{zid}_{args.year}.csv"
            if not csv_file.exists():
                continue
            out_path = tables_dir / f"{zid}_{args.year}.json"
            old_ver, existing_days = load_existing_table(out_path)
            new_days = load_csv_days(csv_file, args.year)
            merged = {**existing_days, **new_days}
            merged = dict(sorted(merged.items()))
            warns = validate_table_data(zid, args.year, merged)
            new_ver = old_ver + 1 if (args.bump_version and out_path.exists()) else old_ver
            payload = {
                "zoneId": zid,
                "year": args.year,
                "countryCode": "MA",
                "timeZoneId": "Africa/Casablanca",
                "version": new_ver,
                "days": merged,
            }
            size = write_json_checked(out_path, payload)
            active_versions[zid] = new_ver
            print(f"[OK] {out_path.name}: {len(merged)} days, v{new_ver}, {size/1024:.1f} KB")
            for w in warns:
                print(f"   [WARN] {w}")

    elif args.mode == "habous":
        print(f"Fetching city list from {HABOUS_BASE_URL} ...")
        home_html = http_get(HABOUS_BASE_URL)
        city_map = discover_habous_city_ids(home_html)
        if not city_map:
            print("[ERR] Could not parse city dropdown from habous.gov.ma (HTML layout or WAF changed). Use --mode csv.")
            return 1

        for z in MOROCCO_ZONES:
            zid = z["zoneId"]
            cid = None
            for alias in z["habousAliases"]:
                for label, found_id in city_map.items():
                    if alias.lower() in label:
                        cid = found_id
                        break
                if cid:
                    break
            if not cid:
                print(f"[SKIP] City not found in Habous dropdown: {zid}")
                continue

            url = f"{HABOUS_BASE_URL}?{urllib.parse.urlencode({'ville': cid})}"
            city_html = http_get(url)
            new_days = parse_habous_month_html(city_html, args.year)
            if not new_days:
                print(f"[SKIP] No rows parsed for {zid} (ville={cid})")
                continue

            out_path = tables_dir / f"{zid}_{args.year}.json"
            old_ver, existing_days = load_existing_table(out_path)
            merged = dict(sorted({**existing_days, **new_days}.items()))
            warns = validate_table_data(zid, args.year, merged)
            new_ver = old_ver + 1 if (args.bump_version and out_path.exists()) else old_ver
            payload = {
                "zoneId": zid,
                "year": args.year,
                "countryCode": "MA",
                "timeZoneId": "Africa/Casablanca",
                "version": new_ver,
                "days": merged,
            }
            size = write_json_checked(out_path, payload)
            active_versions[zid] = new_ver
            print(f"[OK] {out_path.name} (ville={cid}): +{len(new_days)} fetched, total {len(merged)} days, v{new_ver}, {size/1024:.1f} KB")
            for w in warns:
                print(f"   [WARN] {w}")

    if not active_versions:
        print("[WARN] No city tables were generated. Nothing changed.")
        return 1

    update_index_and_manifest(repo_root, active_versions, args.year, bump_manifest=args.bump_version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
