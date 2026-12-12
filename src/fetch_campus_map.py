"""Fetch the real HUST east/west-campus OSM extract and its provenance.

The primary source is the OpenStreetMap map API.  Oversized responses are
split into smaller map calls, then their original XML elements are merged by
(element type, OSM ID, version).  No map objects are synthesized.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from campus_site import BBOX


MAP_API = "https://api.openstreetmap.org/api/0.6/map"
USER_AGENT = "hust-campus-model/1.0 (OSM source acquisition)"
ELEMENT_TYPES = ("node", "way", "relation")
RETRYABLE_HTTP_STATUS = {429, 500, 502, 503, 504, 509}


def _bbox_query(bbox: tuple[float, float, float, float]) -> str:
    return ",".join(f"{value:.7f}" for value in bbox)


def _request_map(bbox: tuple[float, float, float, float], retries: int = 4) -> bytes:
    url = MAP_API + "?" + urllib.parse.urlencode({"bbox": _bbox_query(bbox)})
    for attempt in range(retries):
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            # Let the splitter inspect the map API's HTTP-400 node-limit body.
            if error.code == 400:
                raise
            body = error.read()
            if error.code not in RETRYABLE_HTTP_STATUS or attempt + 1 == retries:
                raise RuntimeError(
                    f"OSM map request failed ({error.code}) for {_bbox_query(bbox)}: "
                    + body.decode("utf-8", "replace")[:500]
                ) from error
        except (urllib.error.URLError, TimeoutError):
            if attempt + 1 == retries:
                raise
        time.sleep(2**attempt)
    raise AssertionError("unreachable")


def _download(
    bbox: tuple[float, float, float, float],
    requests: list[dict],
    depth: int = 0,
) -> list[ET.Element]:
    try:
        payload = _request_map(bbox)
    except urllib.error.HTTPError as error:
        body = error.read()
        if error.code != 400 or b"too many nodes" not in body.lower():
            raise
        if depth >= 8:
            raise RuntimeError(f"OSM node limit persists in a minimal tile: {bbox}") from error
        west, south, east, north = bbox
        middle_lon = (west + east) * 0.5
        middle_lat = (south + north) * 0.5
        children = []
        for tile in (
            (west, south, middle_lon, middle_lat),
            (middle_lon, south, east, middle_lat),
            (west, middle_lat, middle_lon, north),
            (middle_lon, middle_lat, east, north),
        ):
            children.extend(_download(tile, requests, depth + 1))
        return children

    root = ET.fromstring(payload)
    elements = [child for child in root if child.tag in ELEMENT_TYPES]
    counts = {kind: sum(element.tag == kind for element in elements) for kind in ELEMENT_TYPES}
    requests.append({"bbox": _bbox_query(bbox), "url": MAP_API, "elements": counts})
    return elements


def _merged_tree(elements: list[ET.Element], bbox: tuple[float, float, float, float]) -> ET.ElementTree:
    by_version: dict[tuple[str, int, int], ET.Element] = {}
    identities: dict[tuple[str, int], int] = {}
    for element in elements:
        kind = element.tag
        osm_id = int(element.attrib["id"])
        version = int(element.attrib["version"])
        identity = (kind, osm_id)
        previous_version = identities.setdefault(identity, version)
        if previous_version != version:
            raise RuntimeError(
                f"OSM object changed version during acquisition: {kind}/{osm_id} "
                f"v{previous_version} versus v{version}; rerun the fetch"
            )
        # In particular, relations spanning tile edges occur in several map
        # responses.  This key also deduplicates shared ways and their nodes.
        by_version.setdefault((kind, osm_id, version), element)

    root = ET.Element(
        "osm",
        {
            "version": "0.6",
            "generator": "OpenStreetMap API; merged by fetch_campus_map.py",
            "copyright": "OpenStreetMap and contributors",
            "attribution": "https://www.openstreetmap.org/copyright",
            "license": "https://opendatacommons.org/licenses/odbl/1-0/",
        },
    )
    west, south, east, north = bbox
    ET.SubElement(
        root,
        "bounds",
        {"minlon": str(west), "minlat": str(south), "maxlon": str(east), "maxlat": str(north)},
    )
    for kind in ELEMENT_TYPES:
        selected = [item for key, item in by_version.items() if key[0] == kind]
        root.extend(sorted(selected, key=lambda item: int(item.attrib["id"])))
    ET.indent(root, space="  ")
    return ET.ElementTree(root)


def fetch(output: Path, manifest: Path, bbox: tuple[float, float, float, float]) -> dict:
    started = datetime.now(timezone.utc)
    requests: list[dict] = []
    tree = _merged_tree(_download(bbox, requests), bbox)
    root = tree.getroot()
    counts = {kind: len(root.findall(kind)) for kind in ELEMENT_TYPES}
    counts["total"] = sum(counts.values())
    tagged_buildings = sum(
        any(tag.get("k") in {"building", "building:part"} for tag in element.findall("tag"))
        for kind in ("way", "relation")
        for element in root.findall(kind)
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(output, "wt", encoding="utf-8", newline="\n") as stream:
        stream.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        tree.write(stream, encoding="unicode", short_empty_elements=True)
        stream.write("\n")
    sha256 = hashlib.sha256()
    with output.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha256.update(chunk)

    evidence = {
        "dataset": "HUST main campus east/west real-world OpenStreetMap extract",
        "retrieved_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "bbox": {
            "crs": "EPSG:4326 / WGS84 longitude-latitude",
            "west": bbox[0], "south": bbox[1], "east": bbox[2], "north": bbox[3],
        },
        "source": {
            "provider": "OpenStreetMap",
            "endpoint": MAP_API,
            "method": "GET /api/0.6/map; recursively split node-limit responses; original XML merged",
            "deduplication_key": ["element_type", "id", "version"],
            "requests": requests,
        },
        "counts": {**counts, "building_ways_and_relations": tagged_buildings},
        "files": {
            "osm_xml_gzip": output.name,
            "osm_xml_gzip_bytes": output.stat().st_size,
            "osm_xml_gzip_sha256": sha256.hexdigest(),
        },
        "attribution": "© OpenStreetMap contributors",
        "license": {
            "name": "Open Database License 1.0",
            "url": "https://opendatacommons.org/licenses/odbl/1-0/",
            "copyright": "https://www.openstreetmap.org/copyright",
        },
        "notes": [
            "All retained map objects come from the recorded OpenStreetMap responses; none are hand-authored.",
            "Objects returned by the map API can extend beyond the bbox; clipping belongs to downstream geometry.",
            "Boundary nodes, ways and relations are deduplicated by element type, ID and version.",
        ],
    }
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return evidence


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("product/hust-campus-source.osm.gz"))
    parser.add_argument("--manifest", type=Path, default=Path("product/hust-campus-map-source.json"))
    args = parser.parse_args()
    evidence = fetch(args.output, args.manifest, BBOX)
    print(json.dumps({"counts": evidence["counts"], "map_requests": len(evidence["source"]["requests"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
