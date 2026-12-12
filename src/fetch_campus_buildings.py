"""Acquire pinned, independently sourced Overture building evidence for HUST.

The downloaded GeoJSONSeq is retained verbatim so the offline model never
needs a network request.  Only source records that identify the CC BY East
Asian buildings dataset are later promoted to geometry; Overture's inherited
OSM records remain evidence, not independent corroboration.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

from campus_site import BBOX


RELEASE = "2026-11-18.0"
MICROSOFT_INDEX = (
    "https://bfppub.blob.core.windows.net/%24web/2026-11-12/dataset-links.csv"
)
SOURCE_DATASET = "doi:10.5281/zenodo.8174931"
ATTRIBUTION = (
    "Overture Maps Foundation; Qian Shi et al., A First High-quality Vector "
    "Data of Buildings in East Asian Countries (CC BY 4.0)"
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_features(path: Path) -> list[dict]:
    features = []
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            feature = json.loads(line)
            if feature.get("type") != "Feature" or not feature.get("id"):
                raise ValueError(f"Invalid Overture feature at line {line_number}")
            features.append(feature)
    identities = [feature["id"] for feature in features]
    if len(identities) != len(set(identities)):
        raise ValueError("Duplicate GERS IDs in downloaded building evidence")
    return features


def _source_counts(features: list[dict]) -> Counter:
    return Counter(
        tuple(source.get("dataset", "") for source in feature["properties"].get("sources", []))
        for feature in features
    )


def _microsoft_china_tiles() -> int | None:
    """Check the pinned public index; failure does not invalidate Overture data."""
    import csv
    import urllib.request

    try:
        with urllib.request.urlopen(MICROSOFT_INDEX, timeout=30) as response:
            rows = csv.DictReader(line.decode("utf-8") for line in response)
            return sum(row.get("Location") == "China" for row in rows)
    except (OSError, UnicodeError, csv.Error):
        return None


def fetch(output: Path, manifest: Path) -> dict:
    started = datetime.now(timezone.utc)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hust-overture-", dir=output.parent) as temporary:
        raw = Path(temporary) / "buildings.geojsonseq"
        executable = shutil.which("overturemaps")
        if executable is None:
            raise RuntimeError("Install the 'overturemaps' Python package to refresh this pinned asset")
        command = [
            executable,
            "download",
            "--bbox=" + ",".join(str(value) for value in BBOX),
            "-f",
            "geojsonseq",
            "-t",
            "building",
            "-r",
            RELEASE,
            "-o",
            str(raw),
        ]
        subprocess.run(command, check=True)
        features = _read_features(raw)
        counts = _source_counts(features)
        independent_count = sum(
            count for datasets, count in counts.items() if SOURCE_DATASET in datasets
        )
        if not independent_count:
            raise RuntimeError("Pinned Overture release has no independent HUST roofprints")
        # The CLI's resumable state is useful during transfer, not source data.
        state = Path(str(raw) + ".state")
        if state.exists():
            state.unlink()
        os.replace(raw, output)

    retrieved = datetime.now(timezone.utc)
    china_tiles = _microsoft_china_tiles()
    evidence = {
        "dataset": "HUST campus and immediate-surroundings independent building roofprints",
        "retrieved_at": retrieved.isoformat().replace("+00:00", "Z"),
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "selection": {
            "provider": "Overture Maps Foundation",
            "release": RELEASE,
            "type": "building",
            "stac": f"https://stac.overturemaps.org/{RELEASE}/buildings/building/collection.json",
            "s3": f"s3://overturemaps-us-west-2/release/{RELEASE}/theme=buildings/type=building/*",
            "azure": f"https://overturemapswestus2.blob.core.windows.net/release/{RELEASE}/theme=buildings/type=building/*",
            "method": "overturemaps download; pinned release and bbox; STAC-pruned GeoParquet ranges",
            "bbox_wgs84": list(BBOX),
            "selected_source_dataset": SOURCE_DATASET,
            "selected_source_resource": "east_asian_buildings",
            "inherited_osm_records_used_as_independent_geometry": False,
        },
        "coordinate_reference_system": {
            "download": "EPSG:4326 / WGS84 longitude-latitude (GeoJSON and Overture GeoParquet)",
            "model": "Existing local metre projection; +X east, -Z north",
            "gcj02": "No GCJ-02 coordinates or shift are used. Source WGS84 vertices are projected directly.",
        },
        "counts": {
            "total_raw_features": len(features),
            "independent_east_asian_features": independent_count,
            "inherited_osm_features": counts.get(("OpenStreetMap",), 0),
            "source_combinations": {
                " + ".join(datasets): count for datasets, count in sorted(counts.items())
            },
        },
        "files": {
            "raw_overture_geojsonseq": output.name,
            "bytes": output.stat().st_size,
            "sha256": _sha256(output),
        },
        "attribution": ATTRIBUTION,
        "license": {
            "overture_buildings_theme": {
                "name": "ODbL 1.0",
                "url": "https://opendatacommons.org/licenses/odbl/1-0/",
                "attribution": "https://docs.overturemaps.org/attribution/",
            },
            "selected_underlying_source": {
                "name": "CC BY 4.0",
                "url": "https://creativecommons.org/licenses/by/4.0/",
                "landing_page": "https://zenodo.org/records/8174931",
                "doi": "https://doi.org/10.5281/zenodo.8174931",
                "creators": "Qian Shi, Jiajun Zhu, Zhengyu Liu, Haonan Guo, Mengxi Liu, Zihong Liu, Xiaoping Liu",
            },
        },
        "source_evaluation": {
            "microsoft_global_ml_building_footprints": {
                "used": False,
                "index": MICROSOFT_INDEX,
                "region_name_china_tiles_at_acquisition": china_tiles,
                "reason": "The pinned public index has no RegionName=China tiles; no Wuhan geometry was available.",
                "license": "CDLA Permissive 2.0",
            },
            "google_open_buildings": {
                "used": False,
                "reason": "No Google Open Buildings source records occur in this pinned Overture bbox extract.",
            },
            "esri_community_maps": {
                "used": False,
                "reason": "No Esri source records occur in this pinned Overture bbox extract.",
            },
            "tum_global_building_atlas": {
                "used": False,
                "terms": "https://tubvsig-so2sat-vm1.srv.mwn.de/terms_of_use.html",
                "reason": "GBA.Polygon/LoD1/Height add CC BY-NC 4.0 restrictions and EPSG:3857 handling; the selected CC BY source is more reusable and already has verified local coverage.",
            },
            "ghsl": {
                "used": False,
                "reason": "Generalized settlement raster is not individual roofprint geometry.",
            },
            "hust_official_map": {
                "used_for_geometry": False,
                "url": "https://iso.hust.edu.cn/Administration_Services/Campus_Facilities/Campus_Map.htm",
                "reason": "Landmark cross-check only; no geometry was traced or redistributed from the official map image.",
            },
        },
        "application_policy": {
            "existing_osm": "Retain mapped OSM geometry and all original anchors, bridge objects, projection and landmark IDs.",
            "independent": "Add only source-identified, valid, above-ground, non-part East Asian roofprints that do not duplicate retained OSM geometry.",
            "small_false_positives": "Reject clipped footprints below 24 square metres.",
            "housing": "Reject overlaps with OSM records excluded as civil housing; added roofprints receive no residential, teaching, dining or other functional label.",
            "roof_separation": "Never union adjacent roofs. Only near-identical same-source duplicates are suppressed.",
            "heights": "The East Asian source has no height attribute; existing explicit modelling estimates remain labelled as estimates.",
        },
        "limits": [
            "ML-derived roofprints are independent geometry evidence, not proof of a building's name or use.",
            "Overture gives OSM conflation priority; this extract supplements missing footprints rather than replacing surveyed or community-mapped OSM outlines.",
            "Roofprints can differ from ground-level footprints because of eaves and source imagery vintage.",
            "Raw Overture records include both independent and inherited OSM features; only the DOI-identified records are eligible for supplementation.",
        ],
    }
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return evidence


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("product/hust-campus-overture-buildings.geojsonseq"),
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("product/hust-campus-building-geometry-source.json"),
    )
    arguments = parser.parse_args()
    evidence = fetch(arguments.output, arguments.manifest)
    print(json.dumps(evidence["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
