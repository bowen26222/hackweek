"""Publish an 爱选修 keyword snapshot. The Web map only receives course-to-location links."""
from pathlib import Path
import json
import re
import unicodedata

from campus_courses import PRODUCT, VENUES, COURSE_TYPES, _write_json
from bingyan_workbook import write_workbook
from campus_site import LANDMARK_FEATURES

RELEASE = PRODUCT.parent / 'release'
SNAPSHOT = RELEASE / 'hust-bingyan-courses.json'
SOURCE = 'https://open.bingyan.net/docs/reference/courses/searchCourses/'
COURSE_FIELDS = ('name', 'teacher', 'type', 'category', 'credit', 'target', 'campus', 'online',
                 'quality', 'review_count', 'rollcall_way', 'assessment_way', 'has_assignment')
MEETING_FIELDS = ('address', 'area', 'weekday', 'periods', 'weeks')
ROOM = re.compile(r'[A-Z]{0,4}\d{1,4}[A-Z]?(?:[-/][A-Z]*\d+[A-Z]?)*|[A-Z]座|负一层舞蹈房\d+')


def _sites():
    places = json.loads((PRODUCT.parent / 'client/src/static/data/catalog.json').read_text(encoding='utf-8'))
    primary = {v['placeId']: v['featureId'] for v in VENUES.values()}
    for key in ('track', 'westfield', 'centerfield'):
        kind, osm_id = LANDMARK_FEATURES[key]
        primary[key] = f'{kind}/{osm_id}'
    sites = {}
    for place in places['places']:
        key = place['id']
        if key not in primary and not key.startswith('building-'):
            continue
        fid = primary.get(key) or key.removeprefix('building-').replace('-', '/')
        for alias in [place['name'], *place['aliases']]:
            sites[alias.removeprefix('华中科技大学')] = (fid, place['name'])
    for label, building in [('教科院大楼', '教育科学研究院'), ('管理学院大楼', '管理学院'),
                            ('机械大楼西楼', '先进制造大楼西楼')]:
        sites[label] = sites[building]
    return sorted(sites.items(), key=lambda pair: -len(pair[0]))


def _locate(course, meeting, sites):
    if course['online']:
        return {'scope': 'online'}
    address = re.sub(r'\s+', '', unicodedata.normalize('NFKC', meeting.get('address', '')))
    address = re.sub(r'^(?:华中科技大学[-·]?)?(?:\(?主校区\)?[-·]?)?', '', address)
    if re.search('同济|网安基地|网络空间安全基地|军山校区', course.get('campus', '') + meeting.get('area', '') + address):
        return {'scope': 'outside'}
    if not address or address.startswith('以课程为准'):
        return {'scope': 'unknown'}
    if address == '计算机开放实验室(工程实践创新中心A座)':
        address = '工程实践创新中心A座'
    for alias, (fid, name) in sites:
        if address.startswith(alias):
            room = address[len(alias):]
            court = alias.endswith(('球场', '体育馆', '球馆', '游泳馆', '球类馆')) and re.fullmatch(
                r'\(?第?[一二三四五六七八九十\d]{1,3}号?(?:场地?|球场|号|楼|层)\)?', room)
            if not room or ROOM.fullmatch(room) or court:
                return {'scope': 'mapped', 'venueId': fid, 'venueName': name, **({'room': room} if room else {})}
    return {'scope': 'unknown'}


def _course(row, sites):
    course = {k: row[k] for k in COURSE_FIELDS if k in row}
    course['classes'] = []
    for group in row['classes']:
        section = {k: group[k] for k in ('capacity', 'target') if k in group}
        # Never copy free-form class notes (including contact details). Only preserve
        # a major already listed in the public eligibility field, with its semester.
        note = group.get('note', '')
        if row['type'] == 'me' and note.endswith('专业学生') and note[:-4] in row['target'].removesuffix('专业学生').split('、'):
            section['target'] = note
        section['meetings'] = []
        for source in group['meetings']:
            meeting = {k: source[k] for k in MEETING_FIELDS if k in source}
            meeting.update(_locate(row, meeting, sites))
            section['meetings'].append(meeting)
        course['classes'].append(section)
    return course


def _offerings(courses):
    rows = {}
    for course in courses:
        kind = course['type']
        if kind not in COURSE_TYPES or (kind == 're' and course['category'] != '体育选课'):
            continue
        meetings = [m for group in course['classes'] for m in group['meetings']]
        for m in meetings or [{}]:
            address, area = m.get('address', ''), m.get('area', '')
            if address in ('以课程为准', '待通知'):
                address = ''
            if area == '其他':
                area = ''
            key = kind, course['name'], course.get('campus', ''), area, address, course['online']
            rows[key] = {'source': 'bingyan', 'term': None, 'type': kind, 'title': course['name'],
                         'campus': key[2], 'area': area, 'location': address, 'online': course['online'],
                         **({'featureId': m['venueId']} if 'venueId' in m else {})}
    return list(rows.values())


def publish(snapshot):
    sites = _sites()
    # The API uses the original (name, teacher) pair as its detail key. A single
    # course may include many majors, teaching groups, rooms and week ranges.
    unique = {(c['name'], c['teacher']): c for c in snapshot['courses']}
    courses = [_course(c, sites) for c in sorted(unique.values(), key=lambda c: (c['type'], c['name'], c['teacher']))]
    offerings = _offerings(courses)
    mapped = {r['featureId'] for r in offerings if 'featureId' in r}
    summary = {'courses': len(courses), 'titles': len({c['name'] for c in courses}),
               'classes': sum(len(c['classes']) for c in courses),
               'meetings': sum(len(g['meetings']) for c in courses for g in c['classes']),
               'mapRows': len(offerings), 'locatedRows': sum('featureId' in r for r in offerings),
               'locatedTitles': len({r['title'] for r in offerings if 'featureId' in r}), 'venues': len(mapped)}
    catalog = {**snapshot, 'coverage': summary, 'courses': courses}
    RELEASE.mkdir(exist_ok=True)
    write_workbook(catalog, SNAPSHOT.with_suffix('.xlsx'))
    _write_json(SNAPSHOT, catalog)
    _write_json(PRODUCT / 'hust-bingyan-offerings.json', {
        'sources': {'bingyan': ['冰岩 · 爱选修', SOURCE]}, 'retrievedAt': snapshot['retrievedAt'], 'offerings': offerings})
    return summary


if __name__ == '__main__':
    print(publish(json.loads(SNAPSHOT.read_text(encoding='utf-8'))))
