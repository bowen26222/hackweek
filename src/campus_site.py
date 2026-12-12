"""WGS84 footprint of the HUST main-campus model; local Y is up, -Z is north."""
from math import cos, radians

BBOX = WEST, SOUTH, EAST, NORTH = (114.3945, 30.5065, 114.4320, 30.5305)
# Keep the old east-campus horizontal reference so existing X/Z anchors do not move.
ORIGIN_LON, ORIGIN_LAT = 114.4254, 30.51705
METRES_PER_LAT = 111_320.0
METRES_PER_LON = METRES_PER_LAT * cos(radians(ORIGIN_LAT))


def project(lon, lat):
    return (lon - ORIGIN_LON) * METRES_PER_LON, (ORIGIN_LAT - lat) * METRES_PER_LAT


# Only named, verified OSM objects are schedulable. X/Y/Z always come from the
# actual generated mesh/terrain, never from this display registry.
WEST12 = 13_699_933
LANDMARK_FEATURES = {
    'east9': ('way', 1_023_544_717), 'canteen': ('way', 103_814_566),
    'west2': ('way', 103_495_738), 'baijingyuan': ('way', 103_495_763),
    'jixianlou': ('way', 103_801_721),
    'east1canteen': ('way', 988_817_194), 'east3canteen': ('way', 103_798_076),
    'west3canteen': ('way', 103_813_873), 'baihuiyuan': ('way', 110_401_139),
    'jijinyuan': ('way', 103_812_462), 'yuyuan': ('way', 1_023_153_567),
    'track': ('way', 1_023_821_172), 'west12': ('relation', WEST12),
    'west5': ('way', 98_869_014), 'westfield': ('relation', 13_706_665),
    'centerfield': ('way', 98_865_266),
    'peak': ('node', 6_137_806_755),
}
DINING_HALLS = {'canteen', 'west2', 'baijingyuan', 'jixianlou', 'east1canteen',
                'east3canteen', 'west3canteen', 'baihuiyuan', 'jijinyuan', 'yuyuan'}
VIEWS = {
    'east9': ('东九教学楼', 448, ['东九楼', '东九', '东九教学大楼']),
    'canteen': ('韵苑食堂', 225, ['韵苑学生食堂', '韵苑餐厅']),
    'west2': ('西二食堂', 260, ['西二餐厅']),
    'baijingyuan': ('百景园餐厅', 300, ['百景园']),
    'jixianlou': ('集贤楼', 240, ['集贤楼餐厅']),
    'east1canteen': ('东一食堂', 215, ['东一餐厅']),
    'east3canteen': ('东三食堂', 215, ['东三餐厅']),
    'west3canteen': ('西三食堂', 215, ['西三餐厅']),
    'baihuiyuan': ('百惠园食堂', 245, ['百惠园']),
    'jijinyuan': ('集锦园', 210, ['集锦园餐厅']),
    'yuyuan': ('喻园餐厅', 225, ['喻园食堂']),
    'track': ('东操场', 400, ['东区操场', '东操', '韵苑操场', '东区韵苑操场', '东田径场', '东区田径场', '韵苑田径场']),
    'west12': ('西十二楼', 410, ['西十二教学楼', '西十二', '西12楼']),
    'west5': ('西五楼', 280, ['西五教学楼', '西五', '西5楼']),
    'westfield': ('西操场', 360, ['西区操场', '西操', '西田径场', '西区田径场']),
    'centerfield': ('中心操场', 450, ['中心田径场', '中操', '中操场', '中区操场', '中田径场']),
    'lakebridge': ('喻家路跨水桥', 116, ['喻家路桥']),
    'peak': ('喻家山', 690, ['喻家山顶']),
}


def attach_views(landmarks):
    places = []
    for key, (name, distance, aliases) in VIEWS.items():
        landmark = landmarks[key]
        landmark.update(name=name, focusDistance=distance, aliases=aliases)
        place = dict(id=key, name=name, anchor=[round(value, 2) for value in landmark['center']],
                     focusDistance=distance, aliases=aliases)
        if key in DINING_HALLS:
            place['diningHall'] = True
        places.append(place)
    return places
