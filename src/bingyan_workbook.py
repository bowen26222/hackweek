"""Create a readable offline workbook from public Bingyan course metadata."""

from __future__ import annotations

import pathlib

from openpyxl import Workbook
from openpyxl.cell import Cell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet


SOURCE_URL = "https://open.bingyan.net/docs/reference"
TYPE_NAMES = {
    "pe": "公选课",
    "me": "专选课",
    "le": "劳动课",
    "phy": "物理实验",
}
SCOPE_NAMES = {
    "mapped": "已匹配",
    "unknown": "未匹配",
    "outside": "主校区外",
    "online": "线上",
}
COURSE_HEADERS = (
    "序号", "课程名称", "教师", "课程类别", "来源分类", "面向对象", "校区",
    "学分", "线上课程", "评分等级", "评价数", "考核方式", "点名方式", "有无作业",
)
COURSE_WIDTHS = (9, 34, 18, 16, 18, 24, 14, 10, 12, 12, 12, 24, 24, 12)
MEETING_HEADERS = (
    "课程序号", "课程名称", "教师", "课程类别", "班级序号", "班内安排序号",
    "容量", "班级适用对象", "区域", "原始地址", "星期", "节次", "周次或修读学期",
    "地点状态", "地图地点", "房间", "地图 venueId",
)
MEETING_WIDTHS = (11, 32, 18, 16, 11, 14, 12, 24, 14, 32, 12, 16, 18, 14, 20, 16, 24)

HEADER_FONT = Font(name="微软雅黑", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="微软雅黑", size=10, color="1F2937")
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
ALTERNATE_FILL = PatternFill("solid", fgColor="EAF2F8")
HEADER_ALIGNMENT = Alignment(horizontal="center", vertical="center", wrap_text=True)
BODY_ALIGNMENT = Alignment(vertical="center")
WRAP_ALIGNMENT = Alignment(vertical="center", wrap_text=True)


def _append(sheet: Worksheet, values: tuple[object, ...]) -> None:
    """Append literal values, including source text that starts with '='."""
    cells = []
    for value in values:
        if isinstance(value, str) and value.startswith("="):
            value = Cell(sheet, value=value)
            value.data_type = "s"
        cells.append(value)
    sheet.append(cells)


def _yes_no(value: bool | None) -> str | None:
    if value is None:
        return None
    return "是" if value else "否"


def _course_type(course: dict) -> str:
    kind = course["type"]
    if kind == "re":
        category = course.get("category") or ""
        if category:
            return "体育课" if category == "体育选课" else category
        return "中国语文" if "中国语文" in course["name"] else "体育课"
    return TYPE_NAMES.get(kind, kind)


def _style_header(sheet: Worksheet) -> None:
    sheet.row_dimensions[1].height = 32
    sheet.sheet_view.showGridLines = False
    for cell in sheet[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = HEADER_ALIGNMENT


def _style_table(
    sheet: Worksheet,
    widths: tuple[float, ...],
    wrap_columns: set[int],
) -> None:
    _style_header(sheet)
    sheet.freeze_panes = "D2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.zoomScale = 90
    sheet.sheet_format.defaultRowHeight = 22
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row_number, row in enumerate(sheet.iter_rows(min_row=2), start=2):
        for cell in row:
            cell.font = BODY_FONT
            cell.alignment = WRAP_ALIGNMENT if cell.column in wrap_columns else BODY_ALIGNMENT
            if row_number % 2 == 0:
                cell.fill = ALTERNATE_FILL


def _add_notes(workbook: Workbook, catalog: dict) -> None:
    sheet = workbook.create_sheet("说明")
    rows = (
        ("项目", "说明"),
        ("数据集", "华中科技大学爱选修课程目录（离线查询版）"),
        ("来源", "冰岩开放平台 · 爱选修公开课程搜索（公开课程信息，非个人课表）"),
        ("官方文档", SOURCE_URL),
        ("数据获取时间（ISO）", catalog.get("retrievedAt")),
        ("课程数", len(catalog["courses"])),
        ("表格关联", "课程表与上课安排表按“课程序号”关联；班级序号和班内安排序号均从 1 开始，顺序与源数据一致。无具体安排的班级也保留一行，安排字段留空。"),
        ("类别说明", "pe=公选课，me=专选课，le=劳动课，phy=物理实验。re 优先保留来源分类：“体育选课”显示为“体育课”，中国语文、思政选修课等按来源分类原样显示；无来源分类时按课程名识别中国语文，否则显示为体育课。"),
        ("评分等级", "等级范围为 1–3，数值越小越好；空白表示没有评分。“评价数”为来源中的评价数量。"),
        ("周次与学期", "周次列保留平台原文。专选课的“第6学期”等是建议修读学期，不是上课周次。获取时间不代表开课学期，本目录不保证当前可选。"),
        ("地点状态", "已匹配=已关联地图地点，未匹配=地点未关联，主校区外=不在主校区范围，线上=线上安排。“地图地点”采用来源 venueName；venueId 是地图标识，可能为 OpenStreetMap ID。"),
        ("空白与容量", "未提供或无法确认的信息留空，不作推测。容量为来源文本，不代表当前剩余名额；开课与选课资格以学校通知为准。"),
    )
    for row in rows:
        _append(sheet, row)
    _style_header(sheet)
    sheet.freeze_panes = "A2"
    sheet.column_dimensions["A"].width = 24
    sheet.column_dimensions["B"].width = 110
    sheet.sheet_view.zoomScale = 95
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.font = BODY_FONT
            cell.alignment = WRAP_ALIGNMENT
    link = sheet.cell(row=4, column=2)
    link.hyperlink = SOURCE_URL
    link.font = Font(name="微软雅黑", size=10, color="0563C1", underline="single")


def write_workbook(catalog: dict, path: pathlib.Path) -> None:
    """Write courses and their class meetings without changing catalog order."""
    workbook = Workbook()
    courses_sheet = workbook.active
    courses_sheet.title = "课程"
    meetings_sheet = workbook.create_sheet("上课安排")
    _append(courses_sheet, COURSE_HEADERS)
    _append(meetings_sheet, MEETING_HEADERS)

    for course_ordinal, course in enumerate(catalog["courses"], start=1):
        course_type = _course_type(course)
        _append(courses_sheet, (
            course_ordinal,
            course["name"],
            course["teacher"],
            course_type,
            course.get("category"),
            course.get("target"),
            course.get("campus"),
            course.get("credit"),
            _yes_no(course["online"]),
            course.get("quality"),
            course.get("review_count"),
            course.get("assessment_way"),
            course.get("rollcall_way"),
            course.get("has_assignment"),
        ))

        for class_ordinal, class_group in enumerate(course["classes"], start=1):
            meetings = class_group.get("meetings") or [None]
            for meeting_ordinal, meeting in enumerate(meetings, start=1):
                if meeting is None:
                    meeting = {}
                    meeting_ordinal = None
                scope = meeting.get("scope")
                _append(meetings_sheet, (
                    course_ordinal,
                    course["name"],
                    course["teacher"],
                    course_type,
                    class_ordinal,
                    meeting_ordinal,
                    class_group.get("capacity"),
                    class_group.get("target"),
                    meeting.get("area"),
                    meeting.get("address"),
                    meeting.get("weekday"),
                    meeting.get("periods"),
                    meeting.get("weeks"),
                    SCOPE_NAMES.get(scope, scope),
                    meeting.get("venueName"),
                    meeting.get("room"),
                    meeting.get("venueId"),
                ))

    _style_table(courses_sheet, COURSE_WIDTHS, {2, 3, 4, 5, 6, 12, 13})
    _style_table(meetings_sheet, MEETING_WIDTHS, {2, 3, 4, 8, 9, 10, 12, 13, 15, 16})
    _add_notes(workbook, catalog)
    workbook.properties.title = "HUST 爱选修课程目录"
    workbook.properties.subject = "冰岩公开课程信息的离线查询表"
    workbook.properties.creator = "Life in Hust"
    workbook.save(path)
