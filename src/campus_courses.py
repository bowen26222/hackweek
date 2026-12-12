"""Build public HUST course/room coverage without exporting personal schedules.

The shipped dataset comes from the university's published 2026--2027 autumn
building-timetable workbook. Class labels are inspected locally to identify
elective sections; teachers, class/cohort names, weeks, weekdays and periods are never
exported.  The workbook is not downloaded automatically because the public
attachment can require an interactive verification challenge.

Bingyan's course catalog is different from a personal Hustoday schedule:
``courses:public:read`` searches public course/review metadata, while
``schedule:self:read`` reads only the connected user's synced terms/days.  The
optional CLI commands below use an already authorized ``bingyan`` executable;
they never initiate login or print credentials.  Course search requires a
keyword and is paginated (there is no undocumented global course-list route).
Review authors/text are not needed for venue coverage and are not retrieved.
Schedule commands reduce responses to unique room identifiers in memory and
never export student names, course enrolment, events, dates or meeting times.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
import subprocess
from typing import Any, Callable, Iterable
import unicodedata
import zipfile

try:
    from openpyxl import load_workbook
except ImportError:  # pragma: no cover - exercised only in an unprepared environment
    load_workbook = None


NOTICE_URL = "https://ugs.hust.edu.cn/info/1151/7531.htm"
ATTACHMENT_URL = (
    "https://ugs.hust.edu.cn/system/_content/download.jsp?"
    "urltype=news.DownloadAttachUrl&owner=1727907868&wbfileid=15642574"
)
BINGYAN_CLI_GUIDE = "https://open.bingyan.net/docs/cli.mdx"
BINGYAN_COURSE_SEARCH = "https://open-api.bingyan.net/v1/courses/search"
TERM_ID = "20261"
TERM_NAME = "2026-2027学年度第一学期"
WORKBOOK_SHEET = "课表信息"
WORKBOOK_TITLE = f"{TERM_NAME}主校区教学楼栋课表"
PRODUCT = Path(__file__).resolve().parents[1] / "product"
# Bingyan uses pe for public electives, re for sports (also Chinese language).
COURSE_TYPES = ("pe", "me", "re", "le", "phy")

# featureId is the stable OSM identity used by the GLB.  placeId is the current
# Web catalog identity.  Aliases are limited to names independently present in
# the official workbook or the source OSM object; no cross-campus aliases.
VENUES = {
    "east9": {
        "name": "东九楼",
        "featureId": "way/1023544717",
        "placeId": "east9",
        "aliases": ["东九楼", "东九教学楼"],
    },
    "east5": {
        "name": "东五楼",
        "featureId": "way/103793034",
        "placeId": "building-way-103793034",
        "aliases": ["东五楼"],
    },
    "east12": {
        "name": "东十二楼",
        "featureId": "relation/20970638",
        "placeId": "building-relation-20970638",
        "aliases": ["东十二楼"],
    },
    "west5": {
        "name": "西五楼",
        "featureId": "way/98869014",
        "placeId": "west5",
        "aliases": ["西五楼"],
    },
    "west12": {
        "name": "西十二楼",
        "featureId": "relation/13699933",
        "placeId": "west12",
        "aliases": ["西十二楼"],
    },
}
_BUILDING_TO_VENUE = {alias: key for key, venue in VENUES.items() for alias in [venue["name"], *venue["aliases"]]}
_BUILDING_NAMES = tuple(sorted(_BUILDING_TO_VENUE, key=len, reverse=True))
_OUTSIDE_ALIASES = ("同济", "网安基地", "网络空间安全基地")
_ROOM = re.compile(r"^[A-Z]{0,4}-?\d{1,4}[A-Z]?(?:[-—–_/]\d{1,4})?$")

JsonObject = dict[str, Any]
CliRunner = Callable[..., Any]


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _match_location(value: str) -> JsonObject:
    """Match one published address without fuzzy cross-building inference."""
    location = re.sub(r"\s+", "", unicodedata.normalize("NFKC", _text(value)))
    if not location:
        return {"scope": "unknown", "reason": "missing_location"}
    if any(location.startswith(alias) for alias in _OUTSIDE_ALIASES):
        return {"scope": "outside", "reason": "outside_main_campus"}
    for building in _BUILDING_NAMES:
        if not location.startswith(building):
            continue
        room = location[len(building):].upper()
        if not _ROOM.fullmatch(room):
            return {"scope": "unknown", "reason": "unsupported_room_identifier"}
        return {
            "scope": "mapped",
            "venueId": _BUILDING_TO_VENUE[building],
            "room": room,
            "location": f"{building}{room}",
        }
    return {"scope": "unknown", "reason": "unlisted_building"}


def _room_sort_key(room: str) -> tuple[Any, ...]:
    return tuple(int(part) if part.isdigit() else part for part in re.split(r"(\d+)", room))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, payload: JsonObject) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def _location_bucket() -> JsonObject:
    return {"subjects": set(), "sourceRowCount": 0}


def _serialize_locations(buckets: dict[str, JsonObject]) -> list[JsonObject]:
    return [
        {
            "location": location,
            "sourceRowCount": bucket["sourceRowCount"],
            "subjects": sorted(bucket["subjects"]),
        }
        for location, bucket in sorted(buckets.items())
    ]


def _section_type(title: str, section: str) -> tuple[str, str] | None:
    """Classify a section, not every course that happens to share its title."""
    if "公选课" in title or "公共选修" in section:
        return "pe", ""
    if "专业选修" in section or "专选课" in section:
        return "me", ""
    if title.startswith(("近代物理实验", "大学物理实验")):
        return "phy", ""
    # The room sheet has no type column. Preserve evidence and flag inferences.
    # https://news.hust.edu.cn/info/1003/59919.htm: a compulsory all-campus course.
    if section == "全校本科生" and title != "中华民族共同体概论":
        return "pe", "按全校开放范围归类，选课属性待核"
    if "选修" in section and re.search(r"\d{2}级|\d{4}班", section):
        return "me", "按院系选修班归类，适用专业以培养方案为准"
    return None


def _add_programs(data: JsonObject, programs: Iterable[JsonObject]) -> None:
    """Merge school program lists without promoting them to this term's schedule."""
    for program in programs:
        overlap = data["sources"].keys() & program["sources"].keys()
        if overlap:
            raise ValueError(f"Duplicate course source keys: {overlap}")
        data["sources"].update(program["sources"])
        if "bingyan" in program["sources"]:
            data["bingyanRetrievedAt"] = program["retrievedAt"]
        if "sportsVenues" in program:
            data["sportsVenues"] = program["sportsVenues"]
        for row in program["offerings"]:
            if row["type"] not in COURSE_TYPES or row["source"] not in program["sources"] or not row["title"].strip():
                raise ValueError(f"Invalid supplementary course: {row}")
            if row["term"] is not None and not re.fullmatch(r"\d{4}[123]", row["term"]):
                raise ValueError(f"Invalid course term: {row['term']}")
            data["offerings"].append(row)


def build_official_dataset(workbook_path: Path) -> JsonObject:
    """Extract every published room/course-name membership from the real XLSX."""
    if not workbook_path.is_file() or not zipfile.is_zipfile(workbook_path):
        raise RuntimeError(f"Not a valid XLSX/ZIP workbook: {workbook_path}")
    if load_workbook is None:
        raise RuntimeError("Reading the official workbook requires openpyxl (pip install openpyxl).")

    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        if WORKBOOK_SHEET not in workbook.sheetnames:
            raise RuntimeError(f"Official workbook has no {WORKBOOK_SHEET!r} sheet")
        sheet = workbook[WORKBOOK_SHEET]
        title = _text(sheet.cell(1, 1).value)
        snapshot_note = _text(sheet.cell(2, 1).value)
        if title != WORKBOOK_TITLE or "HUB-LOOK" not in snapshot_note:
            raise RuntimeError("Workbook title/snapshot does not match the published 2026-2027 autumn source")
        headers = {_text(cell.value): index for index, cell in enumerate(sheet[3], start=0)}
        for required in ("课程名称", "地点"):
            if required not in headers:
                raise RuntimeError(f"Official workbook is missing the {required!r} column")
        subject_column = headers["课程名称"]
        location_column = headers["地点"]
        section_column = headers.get("课堂名称")
        typed_sections = {}

        rooms: dict[str, dict[str, set[str]]] = {key: defaultdict(set) for key in VENUES}
        venue_rows = defaultdict(int)
        unmatched: dict[str, JsonObject] = defaultdict(_location_bucket)
        outside: dict[str, JsonObject] = defaultdict(_location_bucket)
        all_subjects: set[str] = set()
        source_rows = 0
        empty_subject_rows = 0

        for row in sheet.iter_rows(min_row=4, values_only=True):
            if not any(value is not None and _text(value) for value in row):
                continue
            source_rows += 1
            subject = _text(row[subject_column])
            raw_location = _text(row[location_column])
            if not subject:
                empty_subject_rows += 1
            match = _match_location(raw_location)
            bucket = outside if match["scope"] == "outside" else unmatched
            if match["scope"] != "mapped":
                entry = bucket[raw_location]
                entry["sourceRowCount"] += 1
                if subject:
                    entry["subjects"].add(subject)
                continue

            venue_id = match["venueId"]
            venue_rows[venue_id] += 1
            if subject:
                rooms[venue_id][match["room"]].add(subject)
                classification = _section_type(subject, _text(row[section_column]) if section_column is not None else "")
                if classification:
                    kind, basis = classification
                    key = (kind, subject, match["location"])
                    if key not in typed_sections or not basis:
                        typed_sections[key] = {
                            "type": kind, "title": subject, "term": TERM_ID, "source": "schedule",
                            "location": match["location"], "room": match["room"],
                            "featureId": VENUES[venue_id]["featureId"],
                            **({"basis": basis} if basis else {}),
                        }
                all_subjects.add(subject)
            else:
                rooms[venue_id][match["room"]]  # Retain a published room with an unnamed source row.

        venue_payload = {}
        for venue_id, definition in VENUES.items():
            room_payload = {
                room: sorted(rooms[venue_id][room])
                for room in sorted(rooms[venue_id], key=_room_sort_key)
            }
            venue_subjects = {subject for subjects in room_payload.values() for subject in subjects}
            venue_payload[venue_id] = {
                **definition,
                "campus": "主校区",
                "roomCount": len(room_payload),
                "subjectCount": len(venue_subjects),
                "sourceRowCount": venue_rows[venue_id],
                "rooms": room_payload,
            }

        return {
            "schemaVersion": 1,
            "term": {
                "id": TERM_ID,
                "name": TERM_NAME,
                "title": title,
                "publishedAt": "2026-08-27",
                "snapshotNote": snapshot_note,
                "noticeUrl": NOTICE_URL,
                "attachmentUrl": ATTACHMENT_URL,
                "workbookSheet": WORKBOOK_SHEET,
                "workbookBytes": workbook_path.stat().st_size,
                "workbookSha256": _sha256(workbook_path),
            },
            "coverage": {
                "sourceRows": source_rows,
                "mappedSourceRows": sum(venue_rows.values()),
                "unmatchedSourceRows": sum(item["sourceRowCount"] for item in unmatched.values()),
                "offCampusSourceRows": sum(item["sourceRowCount"] for item in outside.values()),
                "emptySubjectRows": empty_subject_rows,
                "buildingCount": sum(bool(venue["rooms"]) for venue in venue_payload.values()),
                "roomCount": sum(venue["roomCount"] for venue in venue_payload.values()),
                "subjectCount": len(all_subjects),
                "roomSubjectMemberships": sum(
                    len(subjects)
                    for venue in venue_payload.values()
                    for subjects in venue["rooms"].values()
                ),
            },
            "venues": venue_payload,
            "sources": {"schedule": ["本科生院 · 主校区楼栋课表", NOTICE_URL]},
            "offerings": [typed_sections[k] for k in sorted(typed_sections)],
            "unmatched": _serialize_locations(unmatched),
            "offCampus": _serialize_locations(outside),
        }
    finally:
        workbook.close()


def _run_bingyan(arguments: list[str], runner: CliRunner = subprocess.run) -> JsonObject:
    try:
        result = runner(
            ["bingyan", *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except FileNotFoundError as error:
        raise RuntimeError(f"bingyan CLI is not installed/on PATH; see {BINGYAN_CLI_GUIDE}") from error
    if result.returncode:
        # CLI errors can include profile or connection information. Do not echo them.
        raise RuntimeError(f"Bingyan command exited {result.returncode}; run `bingyan auth status --verify --json`")
    try:
        payload = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError) as error:
        raise RuntimeError("Bingyan CLI returned invalid JSON") from error
    if not isinstance(payload, dict):
        raise RuntimeError("Bingyan CLI response must be a JSON object")
    return payload


def bingyan_status(runner: CliRunner = subprocess.run) -> JsonObject:
    payload = _run_bingyan(["auth", "status", "--verify", "--json"], runner)
    return {
        "status": payload.get("status"),
        "verified": payload.get("verified"),
        **({"nextCommand": payload["next_command"]} if "next_command" in payload else {}),
    }


def search_public_courses(
    keyword: str,
    *,
    course_type: str | None = None,
    target: str | None = None,
    page_size: int = 50,
    runner: CliRunner = subprocess.run,
) -> tuple[list[JsonObject], JsonObject]:
    """Retrieve every page for one required keyword; never imply global enumeration."""
    keyword = _text(keyword)
    if not keyword or len(keyword) > 50:
        raise ValueError("Bingyan course search requires a keyword of 1-50 characters")
    if not 1 <= page_size <= 50:
        raise ValueError("Bingyan page size must be between 1 and 50")
    items: list[JsonObject] = []
    total = None
    for page in range(1, 1001):
        arguments = [
            "courses", "search", keyword,
            "--page", str(page), "--page-size", str(page_size),
        ]
        if course_type:
            arguments.extend(["--type", course_type])
        if target:
            arguments.extend(["--target", target])
        payload = _run_bingyan(arguments, runner)
        page_items = payload.get("items")
        has_more = payload.get("has_more")
        if not isinstance(page_items, list) or not isinstance(has_more, bool):
            raise RuntimeError("Bingyan course search omitted items/has_more")
        if payload.get("page") != page:
            raise RuntimeError("Bingyan course search returned an unexpected page")
        total = payload.get("total")
        if not isinstance(total, int) or total < 0:
            raise RuntimeError("Bingyan course search returned an invalid total")
        items.extend(page_items)
        if not has_more:
            break
        if not page_items:
            raise RuntimeError("Bingyan course search pagination made no progress")
        if len(items) >= total:
            raise RuntimeError("Bingyan course search has_more contradicts total")
    else:
        raise RuntimeError("Bingyan course search exceeded its documented 1000-page limit")
    if len(items) != total:
        raise RuntimeError(f"Bingyan course search returned {len(items)} of {total} results")
    metadata = {
        "keyword": keyword,
        "pageSize": page_size,
        "resultCount": len(items),
        **({"type": course_type} if course_type else {}),
        **({"target": target} if target else {}),
    }
    return items, metadata


def _public_course_records(courses: Iterable[JsonObject]) -> list[JsonObject]:
    """Discard teachers/reviews/times and retain only public venue membership."""
    unique = {}
    for course in courses:
        subject = _text(course.get("name"))
        if not subject:
            continue
        campus = _text(course.get("campus"))
        kind = _text(course.get("type"))
        meetings = [(address, _text(meeting.get("area"))) for group in course.get("classes", [])
                    for meeting in group.get("meetings", []) if (address := _text(meeting.get("address")))]
        # Many non-public-elective courses have a name but no dated room listing.
        for location, area in meetings or [("", "")]:
            match = _match_location(location)
            if any(alias in campus or alias in area for alias in _OUTSIDE_ALIASES):
                match = {"scope": "outside"}
            record = {
                "subject": subject, "location": location, "scope": match["scope"],
                **({"type": kind} if kind else {}),
                **({"venueId": match["venueId"], "room": match["room"]} if match["scope"] == "mapped" else {}),
                **({"area": area} if area else {}),
                **({"campus": campus} if campus else {}),
            }
            unique[kind, subject, location, area, campus] = record
    return [unique[key] for key in sorted(unique)]


def fetch_bingyan_course_coverage(
    keywords: list[str],
    *,
    course_type: str | None = None,
    target: str | None = None,
    runner: CliRunner = subprocess.run,
) -> JsonObject:
    courses = []
    queries = []
    for keyword in keywords:
        items, metadata = search_public_courses(
            keyword, course_type=course_type, target=target, runner=runner
        )
        courses.extend(items)
        queries.append(metadata)
    records = _public_course_records(courses)
    return {
        "schemaVersion": 1,
        "source": {
            "provider": "Bingyan 爱选修",
            "operation": "searchCourses",
            "endpoint": BINGYAN_COURSE_SEARCH,
            "scope": "courses:public:read",
            "queries": queries,
            "note": "Keyword search only; this is not a global course-list endpoint.",
        },
        "coverage": {
            "recordCount": len(records),
            "mapped": sum(record["scope"] == "mapped" for record in records),
            "unknown": sum(record["scope"] == "unknown" for record in records),
            "outside": sum(record["scope"] == "outside" for record in records),
        },
        "records": records,
    }


def _schedule_location_values(payload: JsonObject, *, days: bool = False) -> set[str]:
    if days:
        lessons = (
            lesson
            for day in payload.get("days", [])
            for lesson in day.get("lessons", [])
        )
    else:
        lessons = (
            lesson
            for course in payload.get("courses", [])
            for lesson in course.get("lessons", [])
        )
    return {
        location
        for lesson in lessons
        if (location := _text(lesson.get("location")))
    }


def _location_records(locations: Iterable[str]) -> list[JsonObject]:
    records = []
    for location in sorted(locations):
        match = _match_location(location)
        records.append({
            "location": location,
            "scope": match["scope"],
            **({"venueId": match["venueId"], "room": match["room"]} if match["scope"] == "mapped" else {}),
        })
    return records


def _schedule_locations(payload: JsonObject, *, days: bool = False) -> list[JsonObject]:
    return _location_records(_schedule_location_values(payload, days=days))


def _schedule_payload(source: JsonObject, records: list[JsonObject]) -> JsonObject:
    return {
        "schemaVersion": 1,
        "source": {
            "provider": "Bingyan Hustoday (authorized connected user)",
            "scope": "schedule:self:read",
            "privacy": "Unique room identifiers only; no names, enrolment, events, dates or times exported.",
            **source,
        },
        "coverage": {
            "mapped": sum(record["scope"] == "mapped" for record in records),
            "unknown": sum(record["scope"] == "unknown" for record in records),
            "outside": sum(record["scope"] == "outside" for record in records),
        },
        "records": records,
    }


def fetch_bingyan_term_coverage(term_id: str, runner: CliRunner = subprocess.run) -> JsonObject:
    if not re.fullmatch(r"[0-9A-Za-z_-]{1,20}", term_id):
        raise ValueError("Invalid Bingyan term ID")
    payload = _run_bingyan(["schedule", "get-term", term_id], runner)
    return _schedule_payload({"operation": "getScheduleTerm", "termId": term_id}, _schedule_locations(payload))


def _date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def fetch_bingyan_day_coverage(
    from_date: str,
    to_date: str,
    *,
    period_table: str | None = None,
    runner: CliRunner = subprocess.run,
) -> JsonObject:
    start, end = _date(from_date), _date(to_date)
    if end < start:
        raise ValueError("Schedule end date precedes start date")
    if (end - start).days > 3650:
        raise ValueError("Schedule coverage request is limited to ten years")
    locations = set()
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(chunk_start + timedelta(days=199), end)
        arguments = [
            "schedule", "list-days",
            "--from", chunk_start.isoformat(), "--to", chunk_end.isoformat(),
        ]
        if period_table:
            arguments.extend(["--period-table", period_table])
        payload = _run_bingyan(arguments, runner)
        locations.update(_schedule_location_values(payload, days=True))
        chunk_start = chunk_end + timedelta(days=1)
    return _schedule_payload(
        {
            "operation": "listScheduleDays",
            "from": from_date,
            "to": to_date,
            **({"periodTable": period_table} if period_table else {}),
        },
        _location_records(locations),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    official = commands.add_parser("official", help="Build the complete public workbook dataset")
    official.add_argument("--workbook", type=Path, required=True)
    official.add_argument("--output", type=Path, default=Path("product/hust-course-venues.json"))

    commands.add_parser("status", help="Show only sanitized Bingyan connection state")

    search = commands.add_parser("bingyan-search", help="Fetch authorized public keyword-search coverage")
    search.add_argument("--keyword", action="append", required=True)
    search.add_argument("--type", dest="course_type", choices=COURSE_TYPES)
    search.add_argument("--target")
    search.add_argument("--output", type=Path, default=Path("product/bingyan-course-venues.json"))

    term = commands.add_parser("bingyan-term", help="Reduce an authorized personal term to room identifiers")
    term.add_argument("--term-id", required=True)
    term.add_argument("--output", type=Path, required=True)

    days = commands.add_parser("bingyan-days", help="Reduce authorized personal days to room identifiers")
    days.add_argument("--from-date", required=True)
    days.add_argument("--to-date", required=True)
    days.add_argument("--period-table", choices=("winter", "summer", "cyber"))
    days.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "official":
        payload = build_official_dataset(args.workbook)
        _add_programs(payload, (json.loads((PRODUCT / name).read_text(encoding="utf-8")) for name in
                                ("hust-art-offerings.json", "hust-practice-offerings.json", "hust-physics-offerings.json",
                                 "hust-bingyan-offerings.json")))
        _write_json(args.output, payload)
        print(json.dumps({"output": str(args.output), **payload["coverage"]}, ensure_ascii=False))
    elif args.command == "status":
        print(json.dumps(bingyan_status(), ensure_ascii=False))
    elif args.command == "bingyan-search":
        payload = fetch_bingyan_course_coverage(
            args.keyword, course_type=args.course_type, target=args.target
        )
        _write_json(args.output, payload)
        print(json.dumps({"output": str(args.output), **payload["coverage"]}, ensure_ascii=False))
    elif args.command == "bingyan-term":
        payload = fetch_bingyan_term_coverage(args.term_id)
        _write_json(args.output, payload)
        print(json.dumps({"output": str(args.output), **payload["coverage"]}, ensure_ascii=False))
    else:
        payload = fetch_bingyan_day_coverage(
            args.from_date, args.to_date, period_table=args.period_table
        )
        _write_json(args.output, payload)
        print(json.dumps({"output": str(args.output), **payload["coverage"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
