"""Download and losslessly crop the public Copernicus GLO-30 campus DSM.

Only Python's standard library, NumPy, tifffile and imagecodecs are required.
The latter decodes the source's floating-point DEFLATE predictor.  Source pixel
values are never resampled, repaired or synthesized; the small offline NPZ keeps
one source pixel of context around the requested WGS84 bounds.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import tempfile
import urllib.error
import urllib.request

import numpy as np
import tifffile

from campus_site import BBOX, ORIGIN_LAT, ORIGIN_LON, project

TILE = "Copernicus_DSM_COG_10_N30_00_E114_00_DEM"
SOURCE_URL = f"https://copernicus-dem-30m.s3.amazonaws.com/{TILE}/{TILE}.tif"
ATTRIBUTION = (
    "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and "
    "© Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS "
    "by the European Union and ESA; all rights reserved"
)
LICENSE_URL = (
    "https://dataspace.copernicus.eu/explore-data/data-collections/"
    "copernicus-contributing-missions/collections-description/COP-DEM"
)


def _download(source_url: str, cached: Path) -> str:
    """Download public COG ranges in parallel; retain the actual source hash."""
    probe = urllib.request.Request(source_url, method="HEAD", headers={"User-Agent": "hust-campus-dem/1.0"})
    with urllib.request.urlopen(probe, timeout=45) as response:
        length = int(response.headers["Content-Length"])
    chunk_size = 512 * 1024
    ranges = [(start, min(length, start + chunk_size)) for start in range(0, length, chunk_size)]

    def read_range(bounds):
        start, end = bounds
        separator = "&" if "?" in source_url else "?"
        # The harmless query prevents a caching proxy from coalescing ranges.
        url = f"{source_url}{separator}part={start}"
        for attempt in range(3):
            try:
                request = urllib.request.Request(url, headers={
                    "User-Agent": "hust-campus-dem/1.0", "Range": f"bytes={start}-{end - 1}"})
                with urllib.request.urlopen(request, timeout=90) as response:
                    if response.status != 206:
                        raise OSError(f"Range request returned HTTP {response.status}")
                    data = response.read()
                if len(data) != end - start:
                    raise OSError(f"Short range: {len(data)} != {end - start}")
                return data
            except (OSError, urllib.error.URLError):
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    digest = hashlib.sha256()
    with cached.open("wb") as stream, concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        for data in pool.map(read_range, ranges):
            digest.update(data)
            stream.write(data)
    return digest.hexdigest()


def fetch(output: Path, source_url: str = SOURCE_URL) -> dict:
    """Write a compressed, self-describing NPZ and its JSON provenance record."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hust-dem-") as directory:
        cached = Path(directory) / f"{TILE}.tif"
        source_digest = _download(source_url, cached)
        with tifffile.TiffFile(cached) as tif:
            page = tif.pages[0]
            height, width = page.shape
            scale_tag = page.tags.get(33550)  # GeoTIFF ModelPixelScaleTag
            tie_tag = page.tags.get(33922)    # GeoTIFF ModelTiepointTag
            scale = scale_tag.value if scale_tag else None
            tie = tie_tag.value if tie_tag else None
            if not scale or not tie or len(tie) < 6:
                raise ValueError("The source is not a georeferenced GeoTIFF")
            dx, dy = float(scale[0]), float(scale[1])
            raster_x, raster_y, lon0, lat0 = float(tie[0]), float(tie[1]), float(tie[3]), float(tie[4])
            all_lon = lon0 + (np.arange(width, dtype=np.float64) - raster_x) * dx
            all_lat = lat0 - (np.arange(height, dtype=np.float64) - raster_y) * dy
            west, south, east, north = BBOX
            if not (all_lon[0] <= west < east <= all_lon[-1] and all_lat[-1] <= south < north <= all_lat[0]):
                raise ValueError(f"{TILE} does not cover requested bbox {BBOX}")
            # Include every source centre in the bbox and one context sample on
            # each side.  Slice endpoints are inclusive indices, not pixels resized.
            left = max(0, int(np.searchsorted(all_lon, west, side="left")) - 1)
            right = min(width - 1, int(np.searchsorted(all_lon, east, side="right")))
            top = max(0, int(np.searchsorted(-all_lat, -north, side="left")) - 1)
            bottom = min(height - 1, int(np.searchsorted(-all_lat, -south, side="right")))
            elevation = np.asarray(
                page.asarray()[top:bottom + 1, left:right + 1], dtype=np.float32
            ).copy()
            nodata_tag = page.tags.get(42113)
            nodata = nodata_tag.value if nodata_tag else None

    lon = all_lon[left:right + 1]
    lat = all_lat[top:bottom + 1]
    if elevation.shape != (len(lat), len(lon)) or not np.isfinite(elevation).all():
        raise ValueError("The cropped DEM contains missing or non-finite source values")
    if nodata is not None:
        nodata_value = float(str(nodata).strip("\x00"))
        if np.any(elevation == nodata_value):
            raise ValueError(f"The crop contains unrecovered source NoData value {nodata_value}")
    x, z = project(lon, lat)
    base = float(elevation.min())
    metadata = {
        "dataset": "Copernicus DEM GLO-30 Public",
        "elevation_type": "DSM (surface includes buildings, infrastructure and vegetation; edited water)",
        "tile": TILE,
        "tile_source": source_url,
        "source_sha256": source_digest,
        "horizontal_crs": "WGS84 (EPSG:4326)",
        "vertical_datum": "EGM2008 (EPSG:3855)",
        "vertical_unit": "metre",
        "base_elevation_m_egm2008": base,
        "model_height_definition": "source elevation - base_elevation_m_egm2008; subsequent water flattening is recorded by Terrain.apply",
        "nominal_grid_spacing": "1 arc-second (about 30 m; angular grid, not a projected 30 m raster)",
        "source_grid_alignment": "RasterPixelIsPoint; north-up source centres",
        "crop_bbox_wgs84": list(BBOX),
        "crop": "integer source-pixel crop, nearest-enclosing centres plus one-pixel context; no resampling or interpolation",
        "runtime_sampling": "piecewise-linear interpolation on a fixed two-triangle source-grid TIN; identical TIN for terrain and covers",
        "license": "Copernicus DEM GLO-30 free licence; attribution and adapted-data notice required",
        "license_url": LICENSE_URL,
        "attribution": ATTRIBUTION,
        "dataset_doi": "https://doi.org/10.5270/ESA-c5d3d65",
        "aws_dataset_readme": "https://copernicus-dem-30m.s3.amazonaws.com/readme.html",
        "download_dependencies": ["numpy", "tifffile", "imagecodecs"],
        "source_values": "elevation_m contains unmodified float32 source samples",
        "reproduce": f"python src/fetch_campus_dem.py product/{output.name}",
    }
    np.savez_compressed(
        output,
        elevation_m=elevation,
        lon=lon,
        lat=lat,
        x=np.asarray(x, dtype=np.float64),
        z=np.asarray(z, dtype=np.float64),
        bbox_wgs84=np.asarray(BBOX, dtype=np.float64),
        origin_wgs84=np.asarray([ORIGIN_LON, ORIGIN_LAT], dtype=np.float64),
        base_elevation_m=np.asarray(base, dtype=np.float64),
        vertical_datum=np.asarray("EGM2008 (EPSG:3855)"),
        horizontal_crs=np.asarray("WGS84 (EPSG:4326)"),
        dem_kind=np.asarray(metadata["elevation_type"]),
        source_url=np.asarray(source_url),
        source_tile=np.asarray(TILE),
        source_sha256=np.asarray(source_digest),
        attribution=np.asarray(ATTRIBUTION),
        license_url=np.asarray(LICENSE_URL),
        metadata_json=np.asarray(json.dumps(metadata, ensure_ascii=False, indent=2)),
    )
    record = output.with_name(output.stem + "-source.json")
    record.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "output": str(output),
        "shape": list(elevation.shape),
        "source_range_m": [float(elevation.min()), float(elevation.max())],
        "base_elevation_m": base,
        "sha256": source_digest,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=Path("product/hust-campus-dem.npz"))
    parser.add_argument("--source-url", default=SOURCE_URL)
    args = parser.parse_args()
    print(json.dumps(fetch(args.output, args.source_url), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
