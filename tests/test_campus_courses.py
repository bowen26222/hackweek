"""Consumer-contract tests for official and authorized course venue exports."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import campus_courses


class FakeCli:
    def __init__(self, *payloads):
        self.payloads = list(payloads)
        self.calls = []

    def __call__(self, arguments, **kwargs):
        self.calls.append(arguments)
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(self.payloads.pop(0), ensure_ascii=False),
            stderr="",
        )


class OfficialCourseVenueTests(unittest.TestCase):
    def test_shipped_workbook_membership_is_complete_and_addressable(self):
        path = Path(__file__).resolve().parents[1] / "product/hust-course-venues.json"
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertEqual(data["schemaVersion"], 1)
        self.assertEqual(data["term"]["id"], "20261")
        self.assertEqual(data["term"]["noticeUrl"], campus_courses.NOTICE_URL)
        self.assertEqual(data["term"]["attachmentUrl"], campus_courses.ATTACHMENT_URL)
        self.assertEqual(
            data["term"]["workbookSha256"],
            "ee734c65224506e5b15c62a1bbe1a804442810eda26af949faaec44d24a0e34d",
        )
        self.assertEqual(data["coverage"], {
            "sourceRows": 12827,
            "mappedSourceRows": 12827,
            "unmatchedSourceRows": 0,
            "offCampusSourceRows": 0,
            "emptySubjectRows": 0,
            "buildingCount": 5,
            "roomCount": 378,
            "subjectCount": 1412,
            "roomSubjectMemberships": 3584,
        })
        self.assertEqual(data["unmatched"], [])
        self.assertEqual(data["offCampus"], [])
        self.assertEqual(set(data["venues"]), {"east9", "east5", "east12", "west5", "west12"})
        self.assertEqual(sum(len(v["rooms"]) for v in data["venues"].values()), 378)
        self.assertEqual(sum(v["sourceRowCount"] for v in data["venues"].values()), 12827)
        for venue in data["venues"].values():
            subjects = {name for names in venue["rooms"].values() for name in names}
            self.assertEqual(venue["roomCount"], len(venue["rooms"]))
            self.assertEqual(venue["subjectCount"], len(subjects))
            self.assertTrue(all(names and len(names) == len(set(names)) for names in venue["rooms"].values()))

        self.assertIn("3D打印技术与应用（在线课程）", data["venues"]["east9"]["rooms"]["D208"])
        self.assertIn("3S技术与应用", data["venues"]["west5"]["rooms"]["307"])
        self.assertIn("F201", data["venues"]["east12"]["rooms"])
        self.assertIn("N101", data["venues"]["west12"]["rooms"])
        self.assertIn("429B", data["venues"]["east5"]["rooms"])
        for private_column in ("授课教师", "教师职称", "课堂名称", "周次", "星期", "节次"):
            self.assertNotIn(private_column, raw)

    def test_all_five_categories_have_sourced_offerings_and_no_unrelated_courses(self):
        data = json.loads((Path(__file__).resolve().parents[1] / "product/hust-course-venues.json").read_text(encoding="utf-8"))
        rows = data["offerings"]
        self.assertEqual({r["type"] for r in rows}, {"pe", "me", "re", "le", "phy"})
        for r in rows:
            self.assertTrue(data["sources"][r["source"]][1].startswith(("https://","http://")))
            if r["source"] == "schedule":
                venue = next(v for v in data["venues"].values() if v["featureId"] == r["featureId"])
                self.assertIn(r["title"], venue["rooms"][r["room"]])
        self.assertTrue(any(r["type"]=="pe" and r["title"]=="机器学习（公选课）" for r in rows))
        self.assertTrue(any(r["type"]=="me" and r["title"]=="卫星通信系统" for r in rows))
        # A compulsory class in the workbook may have an elective namesake in another major.
        self.assertFalse(any(r["title"] in {"劳动经济学（留学生）", "中华民族共同体概论", "体育教材教法"}
                             for r in rows if r["source"] == "schedule"))
        for r in rows:
            if r["source"] != "bingyan":
                continue
            self.assertIsNone(r["term"])
            self.assertFalse({"teacher", "classes", "note", "weeks", "periods", "weekday"} & r.keys())
            if r["online"] or r["campus"] == "同济" or not r["location"]:
                self.assertNotIn("featureId", r)

    def test_workbook_import_preserves_unknown_and_outside_without_private_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = campus_courses.WORKBOOK_SHEET
            sheet.append([campus_courses.WORKBOOK_TITLE])
            sheet.append(["HUB-LOOK公开快照"])
            sheet.append(["开课单位", "课程名称", "课堂名称", "授课教师", "教师职称", "周次", "星期", "节次", "地点"])
            sheet.append(["单位", "公开课程", "private-class", "private-teacher", "private-title", "1周", "星期一", "1-2节", "东九楼D101"])
            sheet.append(["单位", "公开课程", "private-class", "private-teacher", "private-title", "2周", "星期二", "3-4节", "东九楼 D101"])
            sheet.append(["单位", "未知地点课程", "private-class", "private-teacher", "private-title", "1周", "星期一", "1-2节", "未来楼101"])
            sheet.append(["单位", "校外课程", "private-class", "private-teacher", "private-title", "1周", "星期一", "1-2节", "同济校区教学楼A101"])
            workbook.save(path)
            workbook.close()

            data = campus_courses.build_official_dataset(path)

        self.assertEqual(data["venues"]["east9"]["rooms"], {"D101": ["公开课程"]})
        self.assertEqual(data["venues"]["east9"]["sourceRowCount"], 2)
        self.assertEqual(data["unmatched"][0]["location"], "未来楼101")
        self.assertEqual(data["unmatched"][0]["subjects"], ["未知地点课程"])
        self.assertEqual(data["offCampus"][0]["location"], "同济校区教学楼A101")
        serialized = json.dumps(data, ensure_ascii=False)
        for private_value in ("private-class", "private-teacher", "private-title"):
            self.assertNotIn(private_value, serialized)


class BingyanCourseVenueTests(unittest.TestCase):
    def test_public_search_paginates_and_exports_only_course_venue_membership(self):
        common = {
            "teacher": "private-teacher",
            "reviews": [{"content": "private-review"}],
            "classes": [{"meetings": [{
                "address": "东九楼D101", "area": "东区",
                "weekday": "周一", "periods": "1-2节", "weeks": "1-16",
            }]}],
        }
        first = {"name": "公开课程甲", "campus": "主校区", **common}
        second = {
            "name": "公开课程乙", "teacher": "private-teacher",
            "classes": [{"meetings": [{"address": "同济校区教学楼A101"}]}],
        }
        cli = FakeCli(
            {"items": [first], "total": 2, "page": 1, "page_size": 50, "has_more": True},
            {"items": [second], "total": 2, "page": 2, "page_size": 50, "has_more": False},
        )
        data = campus_courses.fetch_bingyan_course_coverage(["公开课程"], runner=cli)

        self.assertEqual([call[call.index("--page") + 1] for call in cli.calls], ["1", "2"])
        self.assertTrue(all(call[call.index("--page-size") + 1] == "50" for call in cli.calls))
        self.assertEqual(data["coverage"], {"recordCount": 2, "mapped": 1, "unknown": 0, "outside": 1})
        mapped = next(record for record in data["records"] if record["scope"] == "mapped")
        outside = next(record for record in data["records"] if record["scope"] == "outside")
        self.assertEqual(mapped["venueId"], "east9")
        self.assertEqual(mapped["room"], "D101")
        self.assertEqual(outside["location"], "同济校区教学楼A101")
        serialized = json.dumps(data, ensure_ascii=False)
        for private_value in ("private-teacher", "private-review", "weekday", "periods", "weeks", "周一", "1-2节", "1-16"):
            self.assertNotIn(private_value, serialized)

    def test_bingyan_keeps_addressless_choices_and_does_not_map_namesakes_off_campus(self):
        data = campus_courses.fetch_bingyan_course_coverage(["课程"], runner=FakeCli({
            "page": 1, "has_more": False, "total": 3, "items": [
                {"type": "phy", "name": "课程", "classes": []},
                {"type": "me", "name": "课程", "classes": [{"meetings": [{"weeks": "第6学期"}]}]},
                {"type": "pe", "name": "艺术课程", "campus": "同济", "classes": [
                    {"meetings": [{"address": "东九楼D101"}]}]},
            ],
        }))
        records = {r["type"]: r for r in data["records"]}
        self.assertEqual(records["phy"]["location"], "")
        self.assertEqual(records["me"]["scope"], "unknown")
        self.assertEqual(records["pe"]["scope"], "outside")
        self.assertNotIn("venueId", records["pe"])

    def test_term_export_contains_room_identifiers_but_no_personal_schedule(self):
        cli = FakeCli({
            "id": "20261",
            "courses": [{
                "name": "private-enrolment",
                "lessons": [{
                    "location": "西十二楼N101", "teacher": "private-teacher",
                    "weekday": 1, "weeks": [1, 2], "start_period": 1, "end_period": 2,
                }],
            }],
            "events": [{"name": "private-event", "date": "2026-09-01", "content": "private-content"}],
        })
        data = campus_courses.fetch_bingyan_term_coverage("20261", runner=cli)
        self.assertEqual(data["records"], [{"location": "西十二楼N101", "scope": "mapped", "venueId": "west12", "room": "N101"}])
        serialized = json.dumps(data, ensure_ascii=False)
        for private_value in ("private-enrolment", "private-teacher", "private-event", "private-content", "2026-09-01", "weeks", "weekday", "start_period"):
            self.assertNotIn(private_value, serialized)

    def test_day_export_chunks_at_200_days_and_discards_daily_schedule(self):
        cli = FakeCli(
            {"days": [{"date": "2026-01-01", "lessons": [{"course": "private-course", "start_time": "08:00", "location": "东五楼111"}]}]},
            {"days": [{"date": "2026-07-20", "lessons": [{"course": "private-course", "start_time": "08:00", "location": "东五楼111"}]}]},
        )
        data = campus_courses.fetch_bingyan_day_coverage("2026-01-01", "2026-07-20", runner=cli)
        self.assertEqual(len(cli.calls), 2)
        self.assertEqual(cli.calls[0][-4:], ["--from", "2026-01-01", "--to", "2026-07-19"])
        self.assertEqual(cli.calls[1][-4:], ["--from", "2026-07-20", "--to", "2026-07-20"])
        self.assertEqual(data["records"], [{"location": "东五楼111", "scope": "mapped", "venueId": "east5", "room": "111"}])
        serialized = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("private-course", serialized)
        self.assertNotIn("08:00", serialized)

    def test_status_never_returns_account_or_credentials(self):
        cli = FakeCli({"status": "connected", "verified": True, "nickname": "private-name", "token": "private-token"})
        status = campus_courses.bingyan_status(runner=cli)
        self.assertEqual(status, {"status": "connected", "verified": True})
        self.assertNotIn("private", json.dumps(status))


if __name__ == "__main__":
    unittest.main()
