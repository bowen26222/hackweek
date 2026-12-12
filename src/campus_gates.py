"""Evidence-led, world-Y geometry for HUST's recoverable public campus gates.

The main model merges the gate batches *after* ``Terrain.apply``. Every
vertex returned here already has its final world elevation and must
not be draped a second time.  Positions come only from the supplied WGS84 OSM
nodes; the curated records contain no fallback coordinates.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import atan2, cos, degrees, hypot, pi, sin

import numpy as np
from shapely.geometry import Polygon

from campus_site import BBOX, project


@dataclass(frozen=True)
class _GateSpec:
    owner: str
    name: str
    anchor: int
    style: str
    source_url: str
    details: tuple[str, ...]
    kind: str = "node"
    road_way: int | None = None
    second_anchor: int | None = None
    outward: tuple[float, float] | None = (0.0, 1.0)
    photo_url: str | None = None


_OSM = "https://www.openstreetmap.org"
_OFFICIAL_SCENES = "https://www.hust.edu.cn/zjhkd/xyfg/jzdb/1.htm"
_OFFICIAL_METRO = "https://news.hust.edu.cn/info/1002/34801.htm"
_CURRENT_GUIDE = "https://app.gaokaozhitongche.com/newsguide/h/vgMl15JX"
_SOUTH_FIVE_EVIDENCE = "https://m.app.dawuhanapp.com/p/77668.html"
_SOUTH_MAIN_PHOTO = "https://commons.wikimedia.org/wiki/File:%E5%8D%8E%E7%A7%91%E6%A0%A1%E9%97%A8.JPG"
_EAST_MAIN_PHOTO = "https://www.huitu.com/newmedia/detail/20261009/110625651923.html"
_LAKE_PHOTO = "http://www.app.dawuhanapp.com/b/10001/202303/2cf952b0deefa6519724c441ea5c3408.jpeg"
_SOUTH_FOUR_SITE = "https://www.gooood.cn/natatorium-of-huazhong-university-of-science-by-atelier-sun.htm"

# These are entrance records, not generic barrier decorations.  In particular,
# internal dormitory/library/sports gates, metro mouths, shops and neighbouring
# residential/CUG gates are deliberately absent.
_GATES = (
    _GateSpec(
        "gate/south-main", "南大门（南一门）", 9442093348, "south_main",
        _OFFICIAL_SCENES,
        (
            "南一门就是学校的正门，面向珞喻路。新生报到时常说的南大门广场就在这里。",
            "红褐色校名石立在广场中央，石面上有校徽和中英文校名，从两侧进入校园。",
            "校名石、旗杆和门卫室的尺寸按实景照片估算。",
        ),
        kind="pair", second_anchor=9442093347, outward=(0.0, 1.0),
        photo_url=_SOUTH_MAIN_PHOTO,
    ),
    _GateSpec(
        "node/1179083164", "南二门", 1179083164, "south_two",
        "https://zsb.hust.edu.cn/info/1055/3015.htm",
        (
            "南二门，在迎宾路南端、珞喻路北侧；校方考试通知将其列为可步行进出的校园入口。",
            "外观推定：浅色双门柱、侧置门卫和矮侧墙，未找到可核验的独立建筑实景。",
            "门柱高度、门卫体量和开口宽度均为估算，中央道路保持开敞。",
        ),
        road_way=1012078973,
    ),
    _GateSpec(
        "node/1179083162", "南三门", 1179083162, "south_three",
        _OFFICIAL_METRO,
        (
            "南三门，在紫菘路南端、珞喻路北侧；从西十二楼步行前往珞雄路站会经过这里。",
            "外观推定：一高一低的门柱、带竖向肋板的侧门卫与矮片墙。",
            "门柱、肋板和门卫的尺寸、样式均为估算，车道上方保持开敞。",
        ),
        road_way=98831403,
    ),
    _GateSpec(
        "node/1179089188", "南四门", 1179089188, "south_four",
        _OFFICIAL_METRO,
        (
            "从珞喻东路进入南四门，正前方就是醉晚路上的跨水桥。",
            "进门左手是白色折板屋顶的游泳馆，右手是拱顶的光谷体育馆。",
            "入口按场馆航拍保留开敞车道，侧门卫和门牌尺寸为估算。",
        ),
        road_way=102161674, photo_url=_SOUTH_FOUR_SITE,
    ),
    _GateSpec(
        "node/9311585510", "南五门", 9311585510, "south_five",
        _SOUTH_FIVE_EVIDENCE,
        (
            "南五门是南侧一排校门中最靠东的一处，临珞喻东路。",
            "向西是南四门和光谷体育馆，向东可前往东小门。",
            "位置按南侧校门顺序和地图上的道闸推定，门卫及门柱外观为估算。",
        ),
        road_way=1009206578,
    ),
    _GateSpec(
        "node/1260855436", "西小门（紫菘门）", 1260855436, "west_small",
        _OFFICIAL_METRO,
        (
            "西小门又称紫菘门，在紫菘学生公寓西侧，是步行和非机动车进出的小尺度校门。",
            "校方地铁指南记载可从紫菘经西小门前往珞雄路站；这里不是相邻居民区或地铁站入口。",
            "外观推定：贴侧打开的金属门扇、矮柱和小侧牌；门扇位置、柱高和侧牌尺寸为估算。",
        ),
        road_way=110402946, outward=(-1.0, 0.0),
    ),
    _GateSpec(
        "node/4721466155", "东大门", 4721466155, "east_main",
        "http://ismd.hust.edu.cn/info/1077/1257.htm",
        (
            "东大门，在东校区南侧、珞喻东路北侧，佳园路公交站附近；校方资料将其列为韵苑迎新点。",
            "浅色方柱托起门楼，上方是红色的“华中科技大学”校名。穿过门洞，沿湖溪路向北就到河边。",
            "门楼底面按地图轮廓建模，柱头、横梁与校名字样按实景照片估算。",
        ),
        road_way=98831433, photo_url=_EAST_MAIN_PHOTO,
    ),
    _GateSpec(
        "node/1124474724", "东小门（生活区门）", 1124474724, "east_small",
        _OFFICIAL_METRO,
        (
            "东小门又称生活区门，在启明路南端、韵苑生活区南侧，可前往佳园路站。",
            "校方地铁指南记载从韵苑食堂沿启明路走出东小门；其体量应比东大门轻小。",
            "外观推定：矮柱、小门卫与开放栏杆，所有建筑体量和样式均为估算。",
        ),
        road_way=1228820969,
    ),
    _GateSpec(
        "node/1203937281", "东九门", 1203937281, "east_nine",
        _CURRENT_GUIDE,
        (
            "东九门，位置按东九楼西侧、喻家湖路西侧的围墙道路开口匹配；新生出行指南列有此门名。",
            "门名与这个具体开口的对应关系属于位置推断，原始地图尚未记录正式门名。",
            "外观推定：侧门卫、片墙和肋板均为估算，未找到独立实景；中央道路保持开敞。",
        ),
        road_way=97080595, outward=(-1.0, 0.0),
    ),
    _GateSpec(
        "node/1203937286", "东校区西南出入口", 1203937286, "east_service",
        f"{_OSM}/node/1203937286",
        (
            "位于东九楼西南、喻家湖路西侧的校园围墙开口，与东九门是两个不同入口。",
            "正式门名未核实，因此只称“东校区西南出入口”，不另外编造门名。",
            "外观推定：最保守的金属门柱与贴侧开扇，尺寸和门扇角度均为估算。",
        ),
        road_way=98831410, outward=(-1.0, 0.0),
    ),
    _GateSpec(
        "way/1009118314", "东北门", 1009118314, "north_east",
        f"{_OSM}/way/1009118314",
        (
            "东北门，在喻家湖路附近；附近公交站名为“喻家湖路华工东北门”，可作为辨认参照。",
            "外观推定：非对称门柱、侧门卫、矮墙和开放栏杆。",
            "门柱、门卫和侧墙的尺寸、样式均为估算，没有足够实景依据复原先有立面。",
        ),
        kind="way", outward=(1.0, 0.0),
    ),
    _GateSpec(
        "node/9333584349", "湖溪门", 9333584349, "lake",
        "https://swj.wuhan.gov.cn/tzdt/jcss/202303/t20230316_2170864.html",
        (
            "湖溪门在校园东北侧、湖溪河与吹笛路附近，出校可前往东湖绿道和马鞍山森林公园，2023 年开放。",
            "白色门卫室旁是玻璃雨棚，入口立柱上竖写着“华中科技大学”。",
            "挑棚、立柱和闸机的尺寸按实景照片估算。",
        ),
        road_way=1491496388, outward=None, photo_url=_LAKE_PHOTO,
    ),
)


@dataclass(frozen=True)
class _Frame:
    x: float
    z: float
    tx: float
    tz: float
    ground: float

    @property
    def lateral(self):
        return -self.tz, self.tx

    @property
    def right(self):
        """Screen-right when viewed from outside, looking into campus."""
        return self.tz, -self.tx

    def xz(self, u: float, v: float):
        lx, lz = self.lateral
        return self.x + lx * u + self.tx * v, self.z + lz * u + self.tz * v

    def text_point(self, x: float, v: float, y: float):
        rx, rz = self.right
        return self.x + rx * x + self.tx * v, float(y), self.z + rz * x + self.tz * v


class _Model:
    def __init__(self, builder, owner: str, extrude):
        self.builder = builder
        self.owner = owner
        self.extrude = extrude

    def box(self, frame: _Frame, material: str, u: float, v: float,
            width: float, depth: float, bottom: float, top: float,
            *, roof_material: str | None = None, outline: bool = False) -> None:
        if width <= 0 or depth <= 0 or top <= bottom:
            return
        footprint = Polygon([
            frame.xz(u - width / 2, v - depth / 2),
            frame.xz(u + width / 2, v - depth / 2),
            frame.xz(u + width / 2, v + depth / 2),
            frame.xz(u - width / 2, v + depth / 2),
        ])
        if outline:
            # Slightly proud, thin gray courses remain visible at model scale.
            self.box(frame, "outline-gate", u, v, width + 0.10, depth + 0.10,
                     bottom - 0.04, bottom + 0.07)
            self.box(frame, "outline-gate", u, v, width + 0.08, depth + 0.08,
                     top - 0.025, top + 0.055)
        self.extrude(self.builder, self.owner, material,
                     roof_material or material, footprint, bottom, top)


def _triangle(model: _Model, material: str, a, b, c, normal) -> None:
    ab = tuple(b[i] - a[i] for i in range(3))
    ac = tuple(c[i] - a[i] for i in range(3))
    cross = (ab[1] * ac[2] - ab[2] * ac[1],
             ab[2] * ac[0] - ab[0] * ac[2],
             ab[0] * ac[1] - ab[1] * ac[0])
    if sum(cross[i] * normal[i] for i in range(3)) < 0:
        b, c = c, b
    model.builder.triangle(model.owner, material, a, b, c)


def _quad(model: _Model, material: str, a, b, c, d, normal) -> None:
    _triangle(model, material, a, b, c, normal)
    _triangle(model, material, a, c, d, normal)


def _panel(model: _Model, frame: _Frame, material: str, x: float, v: float,
           bottom: float, top: float, width: float) -> None:
    _quad(
        model, material,
        frame.text_point(x - width / 2, v, bottom),
        frame.text_point(x + width / 2, v, bottom),
        frame.text_point(x + width / 2, v, top),
        frame.text_point(x - width / 2, v, top),
        (frame.tx, 0.0, frame.tz),
    )


def _cylinder(model: _Model, f: _Frame, material: str, u: float, v: float,
              bottom: float, top: float, radius: float, *, segments=12,
              outline=False) -> None:
    """Vertical round metalwork; boxes remain reserved for rectangular stone."""
    if top <= bottom or radius <= 0:
        return
    cx, cz = f.xz(u, v)
    for i in range(segments):
        a0, a1 = 2 * pi * i / segments, 2 * pi * (i + 1) / segments
        x0, z0 = f.xz(u + radius * cos(a0), v + radius * sin(a0))
        x1, z1 = f.xz(u + radius * cos(a1), v + radius * sin(a1))
        b0, b1 = (x0, bottom, z0), (x1, bottom, z1)
        t0, t1 = (x0, top, z0), (x1, top, z1)
        normal = (x0 + x1 - 2 * cx, 0.0, z0 + z1 - 2 * cz)
        _quad(model, material, b0, b1, t1, t0, normal)
        _triangle(model, material, (cx, top, cz), t0, t1, (0.0, 1.0, 0.0))
        _triangle(model, material, (cx, bottom, cz), b1, b0, (0.0, -1.0, 0.0))
    if outline:
        _cylinder(model, f, "outline-gate", u, v, bottom - 0.025,
                  bottom + 0.055, radius + 0.025, segments=segments)
        _cylinder(model, f, "outline-gate", u, v, top - 0.035,
                  top + 0.025, radius + 0.02, segments=segments)


def _relief_run(model: _Model, f: _Frame, material: str, x0: float,
                x1: float, low: float, top: float, v: float, bottom: float,
                slope: float, relief: float) -> None:
    """A solid letter-stroke run with front, returns and top/bottom faces."""
    def p(x, y, offset):
        return f.text_point(x, v + slope * (y - bottom) + offset, y)

    back = (p(x0, low, 0.0), p(x1, low, 0.0),
            p(x1, top, 0.0), p(x0, top, 0.0))
    front = (p(x0, low, relief), p(x1, low, relief),
             p(x1, top, relief), p(x0, top, relief))
    length = hypot(f.tx, hypot(slope, f.tz))
    normal = (f.tx / length, -slope / length, f.tz / length)
    _quad(model, material, *front, normal)
    rx, rz = f.right
    _quad(model, material, back[1], back[2], front[2], front[1], (rx, 0.0, rz))
    _quad(model, material, back[3], back[0], front[0], front[3], (-rx, 0.0, -rz))
    _quad(model, material, back[2], back[3], front[3], front[2], (0.0, 1.0, 0.0))
    _quad(model, material, back[0], back[1], front[1], front[0], (0.0, -1.0, 0.0))


# Fixed 20x20 ink rasters, baked from the locally available Microsoft YaHei
# font. No runtime font, network or image asset is needed. Horizontal ink runs,
# rather than individual pixels, become solid raised strokes with side returns.
_GLYPHS = {
    "华": "00000061000610c0c11c1c1f03c3c26cf834f9020f1860c1fe0c0700060000600fffff7fffe0060000600006000060000000",
    "中": "000000000000600006003fffe3fffe206062060620606206063fffe3fffe2060600600006000060000600006000000000000",
    "科": "000180f018ff21858318081d8080d8ff0187f418186181e3183f1183b01869fff69ff8c80180801808018080180801808018",
    "技": "0000000000180c019ffffeffe180c0180c019ffc1e60cfc60cf821818318181b0181e0181e0187b8f9e1e618060000000000",
    "大": "000000000000600006000060000600fffff7fffe0060000e0000f000190001980030c00e0601c0387801e600060000000000",
    "学": "0000000c0810c18186300c2300c0207fffe7fffe600066fff607ff0003c000600fffff7fffe006000060003e0003c0000000",
    "湖": "00000318fc198c4198c407fc4418c4618fc318c417ec4066c4062c4162fc362c437ec4360c426184601846033c6021800000",
    "溪": "000006007c37ffc1b1840318c01b98406187183013fc00031001c1813ffe301863018037fff603c06066067c3e6f00e00000",
    "门": "000001cffc0cffc000042000420004200042000420004200042000420004200042000420004200042000c200fc2007800000",
    "南": "00000000000000000600006007fffe00600006003fffc330cc3198c3198c37fec3060c3060c3060c3fffc3060c3060c306f8",
    "二": "00000000000000000000000001fff81fff8000000000000000000000000000000000000000000000000007fffe3fffc00000",
    "三": "000000000000000000003fffc1fff800000000000000000000000001fff80fff000000000000000000000000007fffe3fffc",
    "四": "000000000000000000003fffc3fffc3198c3198c3198c3198c3198c3198c3118c330fc3607c3c00c3000c3000c3fffc3fffc",
    "五": "000000000000000000003fffc3fff8018000180001800010003fff01fff00303003030030300203002030060307fffe00000",
    "紫": "000000000000000031801318813fb8131e0131c63ff867fdfc03860061e00ff8001c300fff81fe0c062600e2783863c33e0c",
    "菘": "000000000000000020c07fffe030c0000000c3200c3207f2300c6100cc181cc8c1e9843f1b02d3306c3184c6180cff80c78c",
    "东": "00000000000000003000030007fffe3fffc0c0000c30018300183001fffc1fff8043600c3300c318183183030c7060663e06",
    "小": "00000000000000000600006000060000600066600c6600c6300c630186181861c3060c3060e20604006000060003e0003c00",
    "生": "00000000000000000600046000c6000c6001fffc3fff83060020600006001fff80fff8006000060000600006007fffe00000",
    "活": "000000000000000300fc19ffc0c18000180601803bffe19ffc001800018009ffc1980c1980c1980c3180c31ffc3180c00000",
    "区": "000000000000000000001fffc1fff81203013070118e010ec01078010380107c010ce0138701703816010100001fffc1fffc",
    "西": "000000000000000000007fffe0198001980019803fffc3198c3198c3198c3318c3318c360fc3400c3000c3000c3fffc3000c",
    "北": "000000000000000031800318003180031800318c0319c7f1f0031e0031800318003180031860f1867f1867318c030fc03030",
    "九": "0000000000000000180001800018003ffc03ffc0010c0030c0030c0030c0030c0020c0060c60c0c61c0c6380fc2007c00000",
}

# Compact 5x7 capitals for the stone's bilingual inscription and HUST monogram.
_LATIN = {
    " ": (0, 0, 0, 0, 0, 0, 0),
    "A": (14, 17, 17, 31, 17, 17, 17), "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (14, 17, 16, 16, 16, 17, 14), "D": (30, 17, 17, 17, 17, 17, 30),
    "E": (31, 16, 16, 30, 16, 16, 31), "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15), "H": (17, 17, 17, 31, 17, 17, 17),
    "I": (31, 4, 4, 4, 4, 4, 31), "J": (7, 2, 2, 2, 18, 18, 12),
    "K": (17, 18, 20, 24, 20, 18, 17), "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17), "N": (17, 25, 21, 19, 17, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14), "P": (30, 17, 17, 30, 16, 16, 16),
    "Q": (14, 17, 17, 17, 21, 18, 13), "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30), "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14), "V": (17, 17, 17, 17, 17, 10, 4),
    "W": (17, 17, 17, 21, 21, 21, 10), "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4), "Z": (31, 1, 2, 4, 8, 16, 31),
    "&": (12, 18, 20, 8, 21, 18, 13),
}


def _lettering(model: _Model, frame: _Frame, text: str, v: float,
               bottom: float, height: float, *, center=0.0,
               material="gate-gold", relief=0.045, slope=0.0) -> None:
    """Baked Chinese ink runs become raised metal/stone, never a texture label."""
    cell = height / 20.0
    advance = height * 1.12
    total = advance * len(text) - (advance - height)
    start = center - total / 2
    for index, char in enumerate(text):
        encoded = _GLYPHS[char]
        for row in range(20):
            bits = int(encoded[row * 5:(row + 1) * 5], 16)
            top = bottom + height - row * cell
            low = top - cell
            column = 0
            while column < 20:
                if not bits & (1 << (19 - column)):
                    column += 1
                    continue
                first = column
                while column < 20 and bits & (1 << (19 - column)):
                    column += 1
                _relief_run(
                    model, frame, material,
                    start + index * advance + first * cell,
                    start + index * advance + column * cell,
                    low, top, v, bottom, slope, relief,
                )


def _latin_lettering(model: _Model, f: _Frame, text: str, v: float,
                     bottom: float, height: float, *, center=0.0,
                     material="gate-gold", relief=0.035, slope=0.0) -> None:
    cell = height / 7.0
    advance = 6 * cell
    start = center - (advance * len(text) - cell) / 2
    for index, char in enumerate(text.upper()):
        rows = _LATIN[char]
        for row, bits in enumerate(rows):
            column = 0
            while column < 5:
                if not bits & (1 << (4 - column)):
                    column += 1
                    continue
                first = column
                while column < 5 and bits & (1 << (4 - column)):
                    column += 1
                _relief_run(
                    model, f, material,
                    start + index * advance + first * cell,
                    start + index * advance + column * cell,
                    bottom + (6 - row) * cell, bottom + (7 - row) * cell,
                    v, bottom, slope, relief,
                )


def _vertical_lettering(model: _Model, f: _Frame, text: str, u: float,
                        v: float, top: float, height: float) -> None:
    pitch = height * 1.18
    for index, char in enumerate(text):
        bottom = top - height - index * pitch
        _lettering(model, f, char, v, bottom, height, center=-u,
                   material="signblue", relief=0.04)


def _flat_booth(model: _Model, f: _Frame, u: float, v: float,
                width: float, depth: float, height: float, *, ribs=0) -> None:
    """A legible guardhouse: plinth, glazing on three sides and layered eaves."""
    g = f.ground
    model.box(f, "detail", u, v, width + 0.22, depth + 0.22,
              g - 0.10, g + 0.22, outline=True)
    model.box(f, "wall", u, v, width, depth, g + 0.12, g + height,
              roof_material="roof", outline=True)
    front = v + depth / 2
    # Text/panel coordinates use screen-right, opposite to box lateral.
    _panel(model, f, "glass", -u, front + 0.025,
           g + 0.72, g + min(height - 0.35, 2.05), width * 0.72)
    for side in (-1, 1):
        model.box(f, "glass", u + side * (width / 2 + 0.018), v + 0.10,
                  0.04, depth * 0.58, g + 0.78, g + min(height - 0.40, 1.95))
    # Proud window mullions and a separate entrance door survive aerial views.
    for offset in (-width * 0.24, 0.0, width * 0.24):
        model.box(f, "metal", u + offset, front + 0.05, 0.055, 0.055,
                  g + 0.70, g + min(height - 0.31, 2.09))
    model.box(f, "metal", u + width * 0.27, front + 0.045, 0.055, 0.065,
              g + 0.18, g + min(height - 0.24, 2.18), outline=True)
    model.box(f, "roof", u, v, width + 0.46, depth + 0.46,
              g + height, g + height + 0.15, outline=True)
    model.box(f, "detail", u, v, width + 0.26, depth + 0.26,
              g + height - 0.10, g + height + 0.025)
    for i in range(ribs):
        x = u - width * 0.38 + i * width * 0.76 / max(1, ribs - 1)
        model.box(f, "outline-gate", x, front + 0.07,
                  0.075, 0.12, g + 0.16, g + height + 0.12)


def _stone_pier(model: _Model, f: _Frame, u: float, v: float,
                width: float, depth: float, height: float, *, fluted=0) -> None:
    """Stepped stone base/shaft/capital with physical recessed face panels."""
    g = f.ground
    model.box(f, "detail", u, v, width + 0.30, depth + 0.30,
              g - 0.10, g + 0.26, outline=True)
    model.box(f, "detail", u, v, width, depth, g + 0.18, g + height - 0.24,
              outline=True)
    model.box(f, "roof", u, v + depth / 2 + 0.014, width * 0.68, 0.035,
              g + 0.48, g + height - 0.52)
    for side in (-1, 1):
        model.box(f, "detail", u + side * width * 0.39, v + depth / 2 + 0.055,
                  0.10, 0.10, g + 0.36, g + height - 0.34)
    for i in range(fluted):
        offset = (i - (fluted - 1) / 2) * width * 0.18
        model.box(f, "outline-gate", u + offset, v + depth / 2 + 0.07,
                  0.05, 0.075, g + 0.40, g + height - 0.40)
    model.box(f, "detail", u, v, width + 0.18, depth + 0.18,
              g + height - 0.28, g + height - 0.08, outline=True)
    model.box(f, "detail", u, v, width + 0.36, depth + 0.36,
              g + height - 0.08, g + height + 0.10, outline=True)


def _name_plaque(model: _Model, f: _Frame, text: str, u: float, v: float,
                 bottom: float, *, height=0.40, width=None) -> None:
    board_width = width or max(1.65, len(text) * height * 1.42 + 0.40)
    model.box(f, "signblue", u, v, board_width, 0.13,
              bottom, bottom + height + 0.28, outline=True)
    _lettering(model, f, text, v + 0.075, bottom + 0.14, height,
               center=-u, material="asphaltmark", relief=0.024)


def _rail(model: _Model, f: _Frame, u0: float, u1: float, v: float,
          *, height=1.12, spacing=0.52) -> None:
    """Open railings, with individual bars and posts rather than alpha cards."""
    g = f.ground
    if u1 < u0:
        u0, u1 = u1, u0
    length = u1 - u0
    if length < 0.2:
        return
    mid = (u0 + u1) / 2
    for y in (g + 0.24, g + height - 0.10):
        model.box(f, "metal", mid, v, length, 0.065, y, y + 0.065)
    count = max(1, int(length / spacing))
    for i in range(count + 1):
        u = u0 + length * i / count
        model.box(f, "metal", u, v, 0.045, 0.055, g + 0.19, g + height)
    for i in range(int(length / 2.0) + 1):
        u = u0 + min(length, i * 2.0)
        model.box(f, "metal", u, v, 0.13, 0.13,
                  g - 0.04, g + height + 0.10, outline=True)
    model.box(f, "metal", u1, v, 0.13, 0.13,
              g - 0.04, g + height + 0.10, outline=True)


def _open_leaf(model: _Model, f: _Frame, u: float, v: float,
               length: float, *, height=1.55) -> None:
    """A swing gate stored parallel to the route, not across its clear width."""
    g = f.ground
    direction = 1 if length >= 0 else -1
    length = abs(length)
    for y in (g + 0.20, g + height - 0.13):
        model.box(f, "metal", u, v + direction * length / 2,
                  0.075, length, y, y + 0.075)
    count = max(2, int(length / 0.34))
    for i in range(count + 1):
        model.box(f, "metal", u, v + direction * length * i / count,
                  0.055, 0.045, g + 0.17, g + height)
    for end in (v, v + direction * length):
        model.box(f, "metal", u, end, 0.13, 0.13,
                  g + 0.10, g + height + 0.10, outline=True)


def _canopy(model: _Model, f: _Frame, u: float, v: float,
            width: float, depth: float, height: float, *, supports=(-1, 1)) -> None:
    """Thin steel-and-glass shelter with a real soffit, fascia and round posts."""
    g = f.ground
    model.box(f, "glass", u, v, width, depth,
              g + height, g + height + 0.10, outline=True)
    for side in (-1, 1):
        model.box(f, "metal", u, v + side * depth / 2, width + 0.12, 0.12,
                  g + height - 0.06, g + height + 0.13, outline=True)
        model.box(f, "metal", u + side * width / 2, v, 0.12, depth,
                  g + height - 0.06, g + height + 0.13)
    count = max(2, int(width / 1.5))
    for i in range(count + 1):
        x = u - width / 2 + width * i / count
        model.box(f, "metal", x, v, 0.075, depth,
                  g + height - 0.10, g + height + 0.035)
    for side in supports:
        _cylinder(model, f, "metal", u + side * (width / 2 - 0.38),
                  v - depth * 0.22, g - 0.04, g + height, 0.105, outline=True)


def _bollard(model: _Model, f: _Frame, u: float, v: float) -> None:
    _cylinder(model, f, "metal", u, v, f.ground - 0.05,
              f.ground + 0.72, 0.105, segments=10, outline=True)
    _cylinder(model, f, "asphaltmark", u, v, f.ground + 0.46,
              f.ground + 0.56, 0.11, segments=10)


def _open_boom(model: _Model, f: _Frame, u: float, v=0.0, height=2.8) -> None:
    g = f.ground
    model.box(f, "metal", u, v, 0.36, 0.42, g - 0.06, g + 0.72, outline=True)
    # Stored vertically: no horizontal boom is drawn across a usable opening.
    model.box(f, "metal", u + 0.28, v, 0.12, 0.16,
              g + 0.54, g + height, outline=True)
    model.box(f, "asphaltmark", u + 0.28, v + 0.09, 0.13, 0.035,
              g + height - 0.48, g + height - 0.22)


def _south_main(model: _Model, f: _Frame) -> None:
    g = f.ground
    # Photographed red granite monolith: battered sides and a rearward-sloping face.
    bottom, top = g + 0.05, g + 1.53
    front0, front1, back = 3.00, 2.56, 0.92
    p = f.text_point
    bl, br = p(-8.8, front0, bottom), p(8.8, front0, bottom)
    tl, tr = p(-8.15, front1, top), p(8.15, front1, top)
    bbl, bbr = p(-8.8, back, bottom), p(8.8, back, bottom)
    btl, btr = p(-8.15, back + 0.12, top), p(8.15, back + 0.12, top)
    outward = (f.tx, 0.30, f.tz)
    _quad(model, "gate-granite", bl, br, tr, tl, outward)
    _quad(model, "gate-granite", bbr, bbl, btl, btr, (-f.tx, 0.0, -f.tz))
    _quad(model, "gate-granite", bbl, bl, tl, btl, (-f.right[0], 0.0, -f.right[1]))
    _quad(model, "gate-granite", br, bbr, btr, tr, (f.right[0], 0.0, f.right[1]))
    _quad(model, "gate-granite", tl, tr, btr, btl, (0.0, 1.0, 0.0))
    model.box(f, "detail", 0.0, 1.95, 18.15, 2.50,
              g - 0.10, g + 0.075, outline=True)
    slope = (front1 - front0) / (top - bottom)

    def face_v(y):
        return front0 + slope * (y - bottom) + 0.016

    _latin_lettering(model, f, "HUST", face_v(g + 0.47), g + 0.47, 0.60,
                     center=-5.55, relief=0.065, slope=slope)
    # The sweeping upper stroke of the campus monogram is geometry as well.
    for i in range(18):
        a0, a1 = pi * 0.04 + pi * i / 18, pi * 0.04 + pi * (i + 1) / 18
        x0 = -5.55 + 1.46 * cos(a0)
        x1 = -5.55 + 1.46 * cos(a1)
        y0 = g + 1.02 + 0.31 * sin(a0)
        y1 = g + 1.02 + 0.31 * sin(a1)
        _quad(model, "gate-gold", p(x0, face_v(y0) + 0.07, y0),
              p(x1, face_v(y1) + 0.07, y1),
              p(x1, face_v(y1 + 0.08) + 0.07, y1 + 0.08),
              p(x0, face_v(y0 + 0.08) + 0.07, y0 + 0.08), outward)
    _lettering(model, f, "华中科技大学", face_v(g + 0.55), g + 0.55, 0.78,
               center=1.95, relief=0.065, slope=slope)
    _latin_lettering(
        model, f, "HUAZHONG UNIVERSITY OF SCIENCE & TECHNOLOGY",
        face_v(g + 0.22), g + 0.22, 0.18, center=1.0, relief=0.045, slope=slope,
    )
    for u in (-7.2, -2.6, 2.0, 6.6):
        model.box(f, "metal", u, 3.52, 0.44, 0.42,
                  g + 0.02, g + 0.25, outline=True)
        model.box(f, "glass", u, 3.74, 0.30, 0.035, g + 0.10, g + 0.20)
    # The photographed flagpole stands behind the sign, not in either side lane.
    _cylinder(model, f, "metal", 0.0, -3.7, g - 0.05, g + 12.8, 0.085,
              segments=12, outline=True)
    for i in range(8):
        x0, x1 = i * 0.25, (i + 1) * 0.25
        v0 = -3.7 + 0.11 * sin(i * pi / 3)
        v1 = -3.7 + 0.11 * sin((i + 1) * pi / 3)
        _quad(model, "track", p(x0 + 0.08, v0, g + 11.15),
              p(x1 + 0.08, v1, g + 11.15 + 0.035 * sin(i)),
              p(x1 + 0.08, v1, g + 12.35), p(x0 + 0.08, v0, g + 12.35), outward)
    # Two approach streams pass on either side of the median stone.
    for side in (-1, 1):
        u = side * 20.2
        _stone_pier(model, f, side * 16.9, 0.35, 1.10, 1.25, 2.30)
        _flat_booth(model, f, u, -0.65, 3.0, 3.3, 2.45, ribs=1)
        _open_boom(model, f, side * 16.25, 0.65, 2.65)
        _rail(model, f, side * 22.5, side * 31.0, -0.25, height=1.02)
        model.box(f, "detail", side * 27.0, -0.35, 8.5, 0.50,
                  g - 0.08, g + 0.52, outline=True)


def _south_two(model: _Model, f: _Frame) -> None:
    g = f.ground
    for u in (-4.35, 4.35):
        _stone_pier(model, f, u, 0.0, 0.92, 1.12, 2.90, fluted=1)
    _flat_booth(model, f, -6.65, -0.85, 3.1, 3.2, 2.42)
    model.box(f, "wall", 7.35, -0.2, 4.3, 0.55,
              g - 0.08, g + 1.18, outline=True)
    _name_plaque(model, f, "南二门", 7.25, 0.13, g + 0.63, height=0.34)
    _rail(model, f, 5.35, 10.1, 0.02, height=1.03)
    _open_leaf(model, f, -4.98, 0.20, -3.0)
    _open_boom(model, f, 4.05, 0.50)
    for u in (-3.72, 3.72):
        _bollard(model, f, u, 1.55)


def _south_three(model: _Model, f: _Frame) -> None:
    g = f.ground
    _stone_pier(model, f, -4.75, 0.0, 1.0, 1.30, 3.75, fluted=2)
    _stone_pier(model, f, 4.75, 0.0, 1.0, 1.30, 3.15, fluted=1)
    _flat_booth(model, f, 6.85, -0.75, 3.0, 3.5, 2.60, ribs=3)
    model.box(f, "wall", -7.40, -0.40, 4.35, 0.72,
              g - 0.08, g + 1.34, outline=True)
    model.box(f, "detail", -7.40, -0.38, 4.50, 0.82,
              g + 1.30, g + 1.43, outline=True)
    _name_plaque(model, f, "南三门", -7.35, 0.06, g + 0.67, height=0.36)
    _rail(model, f, -10.2, -5.45, -0.32, height=1.17)
    _open_leaf(model, f, 5.43, 0.25, -3.25, height=1.65)
    _open_boom(model, f, -4.40, 0.55, 3.10)
    _bollard(model, f, 4.10, 1.50)


def _south_four(model: _Model, f: _Frame) -> None:
    """Low open entry beside Zuiwan Bridge; deliberately no cross-road arch."""
    g = f.ground
    for u in (-5.25, 5.25):
        _stone_pier(model, f, u, 0.0, 1.15, 1.45, 3.25, fluted=3)
    _flat_booth(model, f, -8.00, -0.75, 3.5, 3.6, 2.55, ribs=2)
    # The canopy belongs to the side guardhouse/pedestrian bay only.
    model.box(f, "roof", -7.60, -0.75, 5.8, 4.05,
              g + 2.62, g + 2.79, outline=True)
    model.box(f, "signblue", -7.60, 1.31, 5.65, 0.08,
              g + 2.48, g + 2.64)
    _cylinder(model, f, "metal", -4.95, 0.65, g - 0.04, g + 2.62,
              0.09, outline=True)
    model.box(f, "wall", 8.20, -0.25, 5.15, 0.65,
              g - 0.08, g + 1.08, outline=True)
    model.box(f, "detail", 8.20, -0.25, 5.32, 0.76,
              g + 1.02, g + 1.17, outline=True)
    _name_plaque(model, f, "南四门", 8.15, 0.15, g + 0.51, height=0.40)
    _rail(model, f, 5.95, 11.15, -0.02, height=1.04)
    _open_leaf(model, f, -5.96, 0.22, -3.40, height=1.60)
    _open_boom(model, f, 4.60, 0.60, 3.0)
    for u in (-4.64, 4.64):
        _bollard(model, f, u, 1.72)


def _south_five(model: _Model, f: _Frame) -> None:
    g = f.ground
    _stone_pier(model, f, -4.15, 0.0, 0.90, 1.15, 2.85, fluted=1)
    _stone_pier(model, f, 4.15, 0.0, 0.90, 1.15, 2.85, fluted=1)
    _flat_booth(model, f, 6.55, -0.65, 2.8, 3.0, 2.35)
    _canopy(model, f, 7.00, -0.45, 4.70, 3.6, 2.55, supports=(1,))
    model.box(f, "wall", -6.75, -0.20, 4.15, 0.55,
              g - 0.08, g + 1.02, outline=True)
    _name_plaque(model, f, "南五门", -6.70, 0.13, g + 0.53, height=0.35)
    _rail(model, f, -9.5, -4.85, -0.02, height=1.05)
    _open_leaf(model, f, 4.80, 0.10, 3.0)
    _open_boom(model, f, -3.90, 0.50, 2.70)
    for u in (-3.62, 3.62):
        _bollard(model, f, u, 1.42)


def _west_small(model: _Model, f: _Frame) -> None:
    g = f.ground
    for u in (-2.15, 2.15):
        _stone_pier(model, f, u, 0.0, 0.72, 0.82, 2.35)
    _open_leaf(model, f, -2.76, 0.0, -2.80, height=1.65)
    _open_leaf(model, f, 2.76, 0.0, -2.80, height=1.65)
    model.box(f, "wall", -4.25, -0.15, 3.05, 0.55,
              g - 0.08, g + 1.08, outline=True)
    _name_plaque(model, f, "紫菘门", -4.20, 0.18, g + 0.50, height=0.38)
    _rail(model, f, -6.4, -2.95, -0.18, height=1.12)
    _rail(model, f, 2.95, 5.4, -0.18, height=1.12)
    for u in (-1.86, 1.86):
        _bollard(model, f, u, 1.05)


def _east_main(model: _Model, f: _Frame) -> None:
    """The photographed 18 m stone gatehouse and its unobstructed passage."""
    g = f.ground
    for u in (-6.65, 6.65):
        _stone_pier(model, f, u, 0.0, 3.10, 5.60, 6.70, fluted=0)
        # Deep vertical reveals and the small ground-floor door in the photograph.
        for side in (-1, 1):
            model.box(f, "outline-gate", u + side * 1.16, 2.86, 0.065, 0.09,
                      g + 0.42, g + 4.33)
    model.box(f, "glass", 6.65, 2.835, 0.86, 0.055,
              g + 0.20, g + 2.12, outline=True)
    model.box(f, "metal", 6.65, 2.88, 0.055, 0.055, g + 0.20, g + 2.12)
    # Full lintel replaces generic extrusion of OSM way/104350466.
    model.box(f, "detail", 0.0, 0.0, 18.0, 5.60,
              g + 4.55, g + 6.68, outline=True)
    model.box(f, "detail", 0.0, 2.84, 13.25, 0.10,
              g + 5.04, g + 6.36, outline=True)
    for y in (g + 4.93, g + 6.45):
        model.box(f, "outline-gate", 0.0, 2.91, 14.0, 0.07, y, y + 0.065)
    _lettering(model, f, "华中科技大学", 2.955, g + 5.28, 0.87,
               material="gate-red", relief=0.065)
    rear = _Frame(f.x, f.z, -f.tx, -f.tz, f.ground)
    _lettering(model, rear, "华中科技大学", 2.955, g + 5.28, 0.87,
               material="gate-red", relief=0.065)
    model.box(f, "roof", 0.0, 0.0, 18.35, 5.90,
              g + 6.68, g + 6.84, outline=True)
    model.box(f, "detail", 0.0, 0.0, 18.10, 5.78,
              g + 6.84, g + 7.02, outline=True)
    # Coffers and lighting are above the 4.55 m clear soffit.
    for u in (-3.7, 0.0, 3.7):
        model.box(f, "roof", u, 0.0, 0.16, 5.20,
                  g + 4.45, g + 4.55)
        model.box(f, "asphaltmark", u, 1.35, 0.52, 0.52,
                  g + 4.42, g + 4.46)
    for side in (-1, 1):
        model.box(f, "wall", side * 10.85, -0.18, 4.90, 0.72,
                  g - 0.08, g + 1.20, outline=True)
        model.box(f, "detail", side * 10.85, -0.18, 5.05, 0.82,
                  g + 1.16, g + 1.30, outline=True)
        _rail(model, f, side * 8.65, side * 13.3, 0.23, height=1.22)
        _open_boom(model, f, side * 4.82, 0.40, 2.90)


def _east_small(model: _Model, f: _Frame) -> None:
    g = f.ground
    for u in (-3.35, 3.35):
        _stone_pier(model, f, u, 0.0, 0.72, 0.90, 2.20)
    _flat_booth(model, f, -5.15, -0.65, 2.35, 2.5, 2.12)
    model.box(f, "wall", 5.25, -0.10, 3.1, 0.50,
              g - 0.08, g + 0.90, outline=True)
    _name_plaque(model, f, "东小门", 5.20, 0.20, g + 0.40, height=0.32)
    _rail(model, f, 3.95, 7.15, -0.02, height=0.98)
    _open_leaf(model, f, -3.92, 0.10, -2.65, height=1.45)
    _open_boom(model, f, 3.10, 0.45, 2.45)
    for u in (-2.93, 2.93):
        _bollard(model, f, u, 1.10)


def _east_nine(model: _Model, f: _Frame) -> None:
    g = f.ground
    for u in (-4.15, 4.15):
        _stone_pier(model, f, u, 0.0, 0.95, 1.25, 3.05, fluted=2)
    _flat_booth(model, f, 6.2, -0.9, 2.9, 3.2, 2.45, ribs=2)
    model.box(f, "roof", 5.55, -0.9, 4.1, 3.7,
              g + 2.52, g + 2.72, outline=True)
    model.box(f, "detail", -6.8, -0.25, 4.25, 0.68,
              g - 0.08, g + 1.45, outline=True)
    _name_plaque(model, f, "东九门", -6.8, 0.15, g + 0.72, height=0.40)
    _rail(model, f, 7.9, 11.5, -0.20, height=1.13)
    _open_leaf(model, f, 4.90, 0.20, -3.15, height=1.58)
    _open_boom(model, f, -3.95, 0.50, 2.85)
    _bollard(model, f, 3.95, 1.40)


def _east_service(model: _Model, f: _Frame) -> None:
    g = f.ground
    for u in (-3.45, 3.45):
        model.box(f, "metal", u, 0.0, 0.28, 0.34,
                  g - 0.06, g + 2.20, outline=True)
        model.box(f, "signblue", u, 0.19, 0.20, 0.045,
                  g + 1.38, g + 1.80)
    _open_leaf(model, f, -3.90, 0.0, -2.70, height=1.65)
    _open_leaf(model, f, 3.90, 0.0, -2.70, height=1.65)
    model.box(f, "detail", -5.10, -0.15, 2.8, 0.48,
              g - 0.08, g + 0.58, outline=True)
    _rail(model, f, -7.8, -4.05, -0.20, height=1.18)
    _rail(model, f, 4.05, 6.7, -0.20, height=1.18)


def _north_east(model: _Model, f: _Frame) -> None:
    g = f.ground
    _stone_pier(model, f, -4.0, 0.0, 0.90, 1.15, 3.30, fluted=2)
    _stone_pier(model, f, 4.0, 0.0, 0.90, 1.15, 2.75, fluted=1)
    _flat_booth(model, f, -6.0, -0.85, 2.8, 3.1, 2.45, ribs=1)
    model.box(f, "wall", 6.1, -0.20, 3.3, 0.58,
              g - 0.08, g + 1.18, outline=True)
    _name_plaque(model, f, "东北门", 6.1, 0.15, g + 0.59, height=0.36)
    _rail(model, f, 4.70, 8.25, -0.04, height=1.06)
    _open_leaf(model, f, -4.85, 0.15, -3.0)
    _open_boom(model, f, 3.70, 0.50, 2.75)
    for u in (-3.52, 3.52):
        _bollard(model, f, u, 1.38)


def _lake(model: _Model, f: _Frame) -> None:
    """The photographed modern white/blue gate and light steel glass canopy."""
    g = f.ground
    _flat_booth(model, f, -6.30, -0.65, 4.60, 3.70, 2.55, ribs=2)
    _name_plaque(model, f, "湖溪门", -6.30, 1.26, g + 1.91,
                 height=0.30, width=2.20)
    _canopy(model, f, 0.0, 0.0, 12.80, 4.60, 3.05, supports=())
    for u in (-3.55, 3.55):
        _cylinder(model, f, "metal", u, -0.85, g - 0.04, g + 3.05,
                  0.11, outline=True)
    # The inscription pillar is at the canopy's outer edge, not hidden behind it.
    _stone_pier(model, f, 4.65, 1.65, 1.35, 1.40, 4.45)
    _vertical_lettering(model, f, "华中科技大学", 4.65, 2.40,
                        g + 4.08, 0.40)
    # Turnstile cabinets and retracted gate sections flank a 6.2 m clear route.
    for u in (-3.55, 3.55):
        model.box(f, "metal", u, 0.70, 0.32, 0.78,
                  g + 0.02, g + 0.90, outline=True)
        model.box(f, "glass", u, 0.70, 0.26, 0.60, g + 0.88, g + 0.94)
        model.box(f, "metal", u, 1.28, 0.06, 1.05,
                  g + 0.76, g + 0.82)
        _open_leaf(model, f, u + (-0.34 if u < 0 else 0.34),
                   -0.85, -2.35, height=1.20)
    _rail(model, f, -10.0, -8.85, -0.30, height=1.12)
    _rail(model, f, 6.05, 9.20, -0.30, height=1.12)
    for u in (-3.35, 3.35):
        _bollard(model, f, u, 2.05)


_STYLES = {
    "south_main": _south_main,
    "south_two": _south_two,
    "south_three": _south_three,
    "south_four": _south_four,
    "south_five": _south_five,
    "west_small": _west_small,
    "east_main": _east_main,
    "east_small": _east_small,
    "east_nine": _east_nine,
    "east_service": _east_service,
    "north_east": _north_east,
    "lake": _lake,
}


def _unit(x: float, z: float):
    length = hypot(x, z)
    return (x / length, z / length) if length > 1e-7 else None


def _inside_bbox(lonlat) -> bool:
    lon, lat = lonlat
    west, south, east, north = BBOX
    return west <= lon <= east and south <= lat <= north


def _height(terrain, x: float, z: float) -> float:
    return float(np.asarray(terrain.height(float(x), float(z))).reshape(-1)[0])


def _frame(spec: _GateSpec, nodes, ways, terrain) -> _Frame | None:
    if spec.kind == "pair":
        if spec.anchor not in nodes or spec.second_anchor not in nodes:
            return None
        if not _inside_bbox(nodes[spec.anchor]) or not _inside_bbox(nodes[spec.second_anchor]):
            return None
        a, b = project(*nodes[spec.anchor]), project(*nodes[spec.second_anchor])
        center = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        lateral = _unit(b[0] - a[0], b[1] - a[1])
        if lateral is None:
            return None
        tangent = _unit(lateral[1], -lateral[0])
    elif spec.kind == "way":
        way = ways.get(spec.anchor)
        if way is None:
            return None
        refs = [int(nd.get("ref", "0")) for nd in way.findall("nd")]
        present = [ref for ref in refs if ref in nodes and _inside_bbox(nodes[ref])]
        if len(present) < 2:
            return None
        a, b = project(*nodes[present[0]]), project(*nodes[present[-1]])
        center = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        across = _unit(b[0] - a[0], b[1] - a[1])
        if across is None:
            return None
        tangent = _unit(across[1], -across[0])
    else:
        lonlat = nodes.get(spec.anchor)
        if lonlat is None or not _inside_bbox(lonlat):
            return None
        center = project(*lonlat)
        way = ways.get(spec.road_way)
        if way is None:
            # Do not invent a direction if the evidenced road is not present.
            return None
        refs = [int(nd.get("ref", "0")) for nd in way.findall("nd")]
        try:
            index = refs.index(spec.anchor)
        except ValueError:
            return None
        neighbours = []
        if index:
            neighbours.append(refs[index - 1])
        if index + 1 < len(refs):
            neighbours.append(refs[index + 1])
        points = [project(*nodes[ref]) for ref in neighbours
                  if ref in nodes and _inside_bbox(nodes[ref])]
        if len(points) == 2:
            tangent = _unit(points[1][0] - points[0][0], points[1][1] - points[0][1])
        elif points:
            # With only one neighbour, orient from the other endpoint towards
            # this node; an outward hint below corrects endpoint direction.
            other = points[0]
            tangent = _unit(center[0] - other[0], center[1] - other[1])
            if index == 0:
                tangent = _unit(other[0] - center[0], other[1] - center[1])
        else:
            return None
    if tangent is None:
        return None
    tx, tz = tangent
    if spec.outward is not None:
        ox, oz = _unit(*spec.outward)
        if tx * ox + tz * oz < 0:
            tx, tz = -tx, -tz
    return _Frame(center[0], center[1], tx, tz, _height(terrain, *center) + 0.035)


def build_gates(root, nodes, terrain):
    """Return ``(world_batches, features_by_owner)`` for evidenced public gates.

    ``root`` is an OSM XML root and ``nodes`` maps OSM node IDs to WGS84
    ``(lon, lat)`` tuples.  The caller merges the returned batches after
    ``terrain.apply``; Y values here are already terrain-relative world metres.
    Missing source anchors or road connections simply make that gate
    unrecoverable, so no hard-coded WGS84/GCJ-02 substitute is ever used.
    """
    from east_campus_geometry import _BatchBuilder, _extrude

    ways = {int(way.get("id", "0")): way for way in root.findall("way")}
    builder = _BatchBuilder()
    features = {}
    for spec in _GATES:
        frame = _frame(spec, nodes, ways, terrain)
        if frame is None:
            continue
        _STYLES[spec.style](_Model(builder, spec.owner, _extrude), frame)
        features[spec.owner] = {
            "id": spec.owner,
            "name": spec.name,
            "category": "gate",
            "entryXZ": [frame.x, frame.z],
            "viewYaw": round(degrees(atan2(frame.tx, frame.tz)), 1),
            "details": list(spec.details),
            "sourceUrl": spec.source_url,
        }
        if spec.photo_url:
            features[spec.owner]["photoUrl"] = spec.photo_url
    return builder.finish(), features
