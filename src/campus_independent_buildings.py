"""Offline provider for independently sourced campus building roofprints.

Input is the pinned Overture GeoJSONSeq evidence downloaded by
``fetch_campus_buildings.py``.  Inherited OSM records in that file are not
independent evidence and are deliberately ignored here.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import gzip
import hashlib
import json
from math import isfinite
from pathlib import Path
from typing import Iterable

import shapely
from shapely.geometry import shape
from shapely.ops import transform

from campus_site import project


SOURCE_DATASET = "doi:10.5281/zenodo.8174931"
SOURCE_LICENSE = "CC-BY-4.0"
SOURCE_VERSION = "2024-11-01"
MIN_CLIPPED_AREA_M2 = 24.0
# Earlier automated roofprints contradicted by the published aerials of
# the rebuilt swimming hall's east staircase and the open South 4 entrance.
# https://www.gooood.cn/natatorium-of-huazhong-university-of-science-by-atelier-sun.htm
SUPERSEDED_ROOFS = {"04a98740-4783-44d0-96ae-004694078d2d", "5e5e9c18-448f-4c71-b462-90e9c2ef1b2d"}
ATTRIBUTION = (
    "Overture Maps Foundation; Qian Shi et al., East Asian Buildings, "
    "doi:10.5281/zenodo.8174931 (CC BY 4.0)"
)
DEFAULT_SOURCE = (
    Path(__file__).resolve().parents[1] / "product" / "hust-campus-overture-buildings.geojsonseq"
)


@dataclass(frozen=True)
class _Candidate:
    gers_id: str
    geometry: object
    record: tuple


def _open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8") if path.suffix == ".gz" else path.open(
        "r", encoding="utf-8"
    )


def _source(properties: dict) -> dict | None:
    sources = properties.get("sources", ())
    selected = [
        source
        for source in sources
        if source.get("dataset") == SOURCE_DATASET
        and source.get("provider") == "zenodo"
        and source.get("resource") == "east_asian_buildings"
        and source.get("license") == SOURCE_LICENSE
    ]
    return selected[0] if len(selected) == 1 and len(sources) == 1 else None


def _polygonal_local_geometry(feature: dict, clip):
    source_geometry = feature.get("geometry") or {}
    if source_geometry.get("type") not in ("Polygon", "MultiPolygon"):
        return None
    coordinates = source_geometry.get("coordinates")
    if not coordinates:
        return None
    geometry = shape(source_geometry)
    if geometry.is_empty or not geometry.is_valid:
        return None
    if not all(isfinite(value) for value in geometry.bounds):
        return None
    local = transform(lambda lon, lat, z=None: project(lon, lat), geometry)
    if local.is_empty or not local.is_valid:
        return None
    clipped = local.intersection(clip)
    if clipped.is_empty or clipped.geom_type not in ("Polygon", "MultiPolygon"):
        return None
    return clipped


def _numeric_id(gers_id: str) -> int:
    """Stable positive integer for legacy height/owner code, not an OSM ID."""
    digest = hashlib.sha256(gers_id.encode("ascii")).digest()
    return int.from_bytes(digest[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF


def _intersection_metrics(first, second) -> tuple[float, float, float]:
    intersection = first.intersection(second).area
    if intersection <= 0.01:
        return 0.0, 0.0, 0.0
    union = first.area + second.area - intersection
    return intersection, intersection / min(first.area, second.area), intersection / union


def _duplicates_retained(geometry, retained_geometries, retained_tree) -> bool:
    for index in retained_tree.query(geometry):
        intersection, smaller_coverage, iou = _intersection_metrics(
            geometry, retained_geometries[int(index)]
        )
        # Overture already conflates across sources. Any substantial residual
        # overlap is therefore unsafe to add, especially a small detection
        # wholly contained by a mapped parent building.
        if intersection > 1.0 and (smaller_coverage > 0.35 or iou > 0.20):
            return True
    return False


def _overlaps_protected_housing(geometry, protected_geometries, protected_tree) -> bool:
    if protected_tree is None:
        return False
    for index in protected_tree.query(geometry):
        other = protected_geometries[int(index)]
        intersection = geometry.intersection(other).area
        if intersection > 1.0 and intersection / geometry.area > 0.10:
            return True
    return False


def _same_source_duplicate(geometry, candidates, candidate_tree, accepted, current_index) -> bool:
    for index in candidate_tree.query(geometry):
        index = int(index)
        if index >= current_index or not accepted[index]:
            continue
        intersection, smaller_coverage, iou = _intersection_metrics(
            geometry, candidates[index]
        )
        # Adjacent or touching roofs remain separate. Even overlapping roofs
        # remain separate unless both coverage and IoU identify a near copy.
        if intersection > 1.0 and smaller_coverage >= 0.90 and iou >= 0.85:
            return True
    return False


def _adopt_corroborated_areas(candidates: list[_Candidate], corroborated_areas) -> list[dict]:
    """Give the largest corroborated roof its stable OSM owner, without unions."""
    adoptions = []
    for kind, osm_id, owner, tags, area in corroborated_areas:
        matches = []
        for index, candidate in enumerate(candidates):
            if candidate.record[0] != "overture":
                continue
            contained = area.intersection(candidate.geometry).area / candidate.geometry.area
            if contained >= 0.80:
                matches.append((candidate.geometry.area, contained, index))
        if not matches:
            continue
        area_m2, contained, selected = max(matches)
        candidate = candidates[selected]
        adopted_tags = dict(tags)
        adopted_tags.update(
            building="yes",
            **{
                "geometry:source": "Overture / East Asian Buildings",
                "geometry:source:id": candidate.gers_id,
                "geometry:source:license": "CC-BY-4.0",
            },
        )
        candidates[selected] = _Candidate(
            candidate.gers_id,
            candidate.geometry,
            (kind, osm_id, owner, adopted_tags, candidate.geometry),
        )
        adoptions.append(
            {
                "osm_type": kind,
                "osm_id": osm_id,
                "mesh_owner": owner,
                "primary_overture_id": candidate.gers_id,
                "primary_roofprint_area_m2": round(area_m2, 3),
                "primary_roofprint_coverage_by_mapped_area": round(contained, 6),
                "separate_corroborating_roofprints": len(matches) - 1,
                "merged": False,
            }
        )
    return adoptions


def supplement_buildings(
    records: list[tuple],
    source_path: Path | str = DEFAULT_SOURCE,
    *,
    clip,
    protected_records: Iterable[tuple] = (),
    outdoor_pitches: Iterable = (),
    surface_checks: dict | None = None,
    street_edges: Iterable = (),
    corroborated_areas: Iterable[tuple] = (),
    campus=None,
) -> tuple[list[tuple], dict]:
    """Return retained OSM records plus conservative independent additions.

    ``records`` and ``protected_records`` use the geometry builder's existing
    five-tuple contract in local X/Z metres. ``corroborated_areas`` uses the
    same contract for non-building OSM areas whose true independent roofs may
    inherit its stable identity. No input record or source polygon is mutated.
    """
    source_path = Path(source_path)
    retained = list(records)
    protected = list(protected_records)
    retained_geometries = [record[4] for record in retained]
    protected_geometries = [record[4] for record in protected]
    retained_tree = shapely.STRtree(retained_geometries)
    protected_tree = shapely.STRtree(protected_geometries) if protected_geometries else None
    pitch_tree = shapely.STRtree(list(outdoor_pitches))
    streets = shapely.STRtree(list(street_edges))
    rejected = Counter()
    raw = Counter()
    candidates: list[_Candidate] = []

    with _open_text(source_path) as stream:
        for line_number, line in enumerate(stream, 1):
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            feature = json.loads(line)
            raw["features"] += 1
            properties = feature.get("properties") or {}
            if any(source.get("dataset") == "OpenStreetMap" for source in properties.get("sources", [])):
                raw["inherited_osm"] += 1
                continue
            source = _source(properties)
            if source is None:
                rejected["unselected_or_unlicensed_source"] += 1
                continue
            raw["independent_source"] += 1
            if properties.get("is_underground"):
                rejected["underground"] += 1
                continue
            if properties.get("has_parts"):
                rejected["parent_with_parts"] += 1
                continue
            gers_id = feature.get("id", "")
            if gers_id in SUPERSEDED_ROOFS:
                rejected["superseded_by_sports_site_imagery"] += 1
                continue
            try:
                gers_id.encode("ascii")
            except UnicodeError as error:
                raise ValueError(f"Non-ASCII GERS ID at line {line_number}") from error
            if not gers_id:
                rejected["missing_id"] += 1
                continue
            geometry = _polygonal_local_geometry(feature, clip)
            if geometry is None:
                rejected["invalid_or_outside_clip"] += 1
                continue
            if geometry.area < MIN_CLIPPED_AREA_M2:
                rejected["below_24_square_metres"] += 1
                continue
            if _duplicates_retained(geometry, retained_geometries, retained_tree):
                rejected["duplicate_of_retained_osm"] += 1
                continue
            if _overlaps_protected_housing(geometry, protected_geometries, protected_tree):
                rejected["protected_civil_housing"] += 1
                continue
            # A single stale roof may straddle several newer courts. Compare
            # each intersection to the smaller shape, allowing survey drift.
            if any(_intersection_metrics(geometry, pitch_tree.geometries[i])[1] > 0.1
                   for i in pitch_tree.query(geometry)):
                rejected["overlaps_outdoor_pitch"] += 1
                continue
            # Inferred roofprints never override newer street/water evidence.
            # A missing symbol alone is not enough to discard a building.
            status = surface_checks.get(f"overture/{gers_id}") if surface_checks else None
            if status in {"water", "road", "green"}:
                rejected[f"reference_{status}_conflict"] += 1
                continue
            if any(geometry.intersection(streets.geometries[i]).area > .12 * geometry.area
                   for i in streets.query(geometry)):
                rejected["overlaps_carriageway"] += 1
                continue
            tags = {
                "building": "yes",
                "geometry:source": "Overture / East Asian Buildings",
                "geometry:source:id": gers_id,
                "geometry:source:license": SOURCE_LICENSE,
                "geometry:source:version": source.get("version") or SOURCE_VERSION,
            }
            record = (
                "overture",
                _numeric_id(gers_id),
                f"overture/{gers_id}",
                tags,
                geometry,
            )
            candidates.append(_Candidate(gers_id, geometry, record))

    candidate_geometries = [candidate.geometry for candidate in candidates]
    candidate_tree = shapely.STRtree(candidate_geometries)
    accepted = [True] * len(candidates)
    kept_candidates: list[_Candidate] = []
    for index, candidate in enumerate(candidates):
        if _same_source_duplicate(
            candidate.geometry, candidate_geometries, candidate_tree, accepted, index
        ):
            accepted[index] = False
            rejected["near_identical_independent_duplicate"] += 1
            continue
        kept_candidates.append(candidate)

    adoptions = _adopt_corroborated_areas(kept_candidates, corroborated_areas)
    additions = [candidate.record for candidate in kept_candidates]
    campus_count = 0
    if campus is not None:
        campus_count = sum(
            campus.intersection(candidate.geometry).area >= candidate.geometry.area * 0.5
            for candidate in kept_candidates
        )
    evidence = {
        "provider": "Overture Maps Foundation",
        "underlying_source": "Qian Shi et al., East Asian Buildings (Zenodo)",
        "doi": "https://doi.org/10.5281/zenodo.8174931",
        "attribution": ATTRIBUTION,
        "license": "Overture buildings ODbL 1.0; selected underlying source CC BY 4.0",
        "raw_asset": source_path.name,
        "crs": "EPSG:4326 source vertices projected directly to existing local X/Z metres; no GCJ-02 shift",
        "counts": {
            **dict(raw),
            "added": len(additions),
            "campus": campus_count,
            "immediate_surroundings": len(additions) - campus_count if campus is not None else None,
            "rejected": dict(sorted(rejected.items())),
        },
        "minimum_clipped_area_m2": MIN_CLIPPED_AREA_M2,
        "semantic_policy": "Unverified additions remain neutral and unlabelled; geometry does not establish use.",
        "corroborated_area_adoptions": adoptions,
    }
    return [*retained, *additions], evidence
