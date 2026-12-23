"""Scan, plan and apply pipeline (facade).

* :mod:`vmp.pipeline.scan` — discover files, read metadata, build dry-run plans
* :mod:`vmp.pipeline.apply` — run all planned items and write the manifests
* :mod:`vmp.pipeline.apply_item` — process one item from original to published result
* :mod:`vmp.pipeline.encode` — image conversion and video transcoding
* :mod:`vmp.pipeline.jpeg_maintenance` — standalone JPG Fix
* :mod:`vmp.pipeline.gps_repair` — standalone GPS metadata repair
* :mod:`vmp.pipeline.shared` — run ids, folders, errors, progress, worker pool
"""

from __future__ import annotations

from .apply import apply_plans
from .gps_repair import apply_gps_assignments, gps_write_arguments
from .jpeg_maintenance import maintain_jpegs
from .scan import scan_files
from .shared import PipelineCancelled, PipelineError, make_run_id

__all__ = [
    "PipelineCancelled",
    "PipelineError",
    "apply_gps_assignments",
    "apply_plans",
    "gps_write_arguments",
    "maintain_jpegs",
    "make_run_id",
    "scan_files",
]
