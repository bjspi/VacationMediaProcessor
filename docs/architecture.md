# Architecture

VacationMediaProcessor separates a Qt-free core from the PyQt6 GUI. The core
scans media, resolves capture timestamps, builds a dry-run plan, and applies
conversions/metadata/renames; the GUI orchestrates it through worker threads.

```
vmp/
├─ main.py                  # package entry point (run.py in the repo root launches without install)
├─ core/                    # models (settings with ranges), settings file, logging, i18n,
│                           # subprocess helpers, discovery, safe file operations, file times
├─ timestamps/              # parsing · candidates (score every date tag) · evidence (combine and
│                           # derive) · resolution (decide) · sanity (warnings)
├─ metadata/                # __init__ (ExifTool read + analysis) · writing · gps
├─ gps/                     # positions (geometry) · records · suggestions (clusters, interpolation)
├─ tools/                   # __init__ (ExifTool write) · image (NConvert) · video (FFmpeg) ·
│                           # validation (check results before they replace an original) ·
│                           # exiftool_release (download and verify a newer ExifTool)
├─ pipeline/                # __init__ (facade) · scan · apply (run) · apply_item (one file) ·
│                           # encode (video queue, ETA) · jpeg_maintenance (JPG Fix) · gps_repair · shared
├─ planner.py               # dry-run plan building
├─ video_rules.py           # resolution buckets, CRF, downscale and frame-rate limits
├─ pair_cleanup.py          # IMG_/IMG_E detection · pair_containment.py: pixel containment
├─ map_providers.py         # tile providers and their Leaflet configuration
├─ manifest.py · reports.py · excel_report.py
├─ assets/                  # icons/ (line icons), i18n/ (catalogs), styles/ (QSS), maps/ (Leaflet pages + map.js)
└─ gui/
   ├─ app.py                # QApplication setup and start
   ├─ workers.py            # QThread workers around the pipeline
   ├─ common/               # colors, icons and theme, widgets, switch, form rows, dialogs and their geometry,
   │                        # image decoding, thumbnails (LRU cache), file transfer, plan display,
   │                        # backup discovery, tool launcher, ExifTool update, leaflet_view (map base), map provider
   ├─ main/                 # window (orchestrator) + mixins: scan_flow, apply_flow, plan_refresh,
   │  │                     # settings_flow, diff_actions, overlay_flow, table_actions, status_stats,
   │  │                     # worker_lifecycle, update_reminder; builders: layout, header, action_bar;
   │  │                     # start_page, overview (cards), file_groups, preview_pane, log_dock
   │  ├─ table/             # columns (widths) · model · cells (what a cell says) · delegate (painting) ·
   │  │                     # previews · filter · view
   │  └─ workflow/          # right sidebar: section (foldable) · options (rows of a group) · one module per group
   ├─ lasso/                # Trip Lasso: map, histogram, thumbnail strip, destination, transfer
   ├─ gps/                  # missing-GPS review: media list, map, limits, review state
   ├─ pairs/                # Pair Cleanup: rows, comparison, viewer, worker
   └─ settings/             # settings dialog · base (common parts of the tabs) · tabs ·
                            # command_tools (tool paths, ExifTool update)
```

## Design notes

- **Layering:** `core` imports nothing above itself; `timestamps` → `core`;
  `metadata` → `timestamps`/`core`; `tools` → `metadata`/`core`; `pipeline` →
  `tools`/`planner`/`manifest`. Nothing outside `gui/` imports `gui`.
- **Facades:** `metadata`, `pipeline`, and `tools` are packages whose
  `__init__` re-exports the public API, so call sites stay stable while the
  implementation is split into focused modules.
- **MainWindow composition:** `gui/main/window.py` is a thin orchestrator
  composed of mixins (scan flow, apply flow, plan refresh, settings, diff actions,
  overlays, table actions, stats, worker lifecycle) plus builder functions for the
  layout, header, and workflow sidebar.
- **Media table:** a `QAbstractTableModel` over the plan list, so the number of rows
  costs nothing until they are visible. `table/columns.py` holds every column with its
  minimum width and `fit_widths`, a pure function that shares the available space among
  the columns the user has not sized.
- **Metadata of converted pictures:** the EXIF data is copied as one block, everything else
  tag by tag, and both the copy and the edits run in one ExifTool process. Copied tag by
  tag, pictures with two EXIF blocks or duplicate maker notes lose data.
- **Background threads and Qt:** a thread reports through a small `QObject` without a
  parent, which may outlive the window, and `gui/app.py` keeps the `QApplication` until the
  process ends. Otherwise closing a window during a preview crashes.
- **ExifTool updates:** a downloaded program gets its final name only after everything is
  unpacked, and its path reaches the settings only after its checksum matched and it has
  started once. An interrupted update therefore never replaces a working version.
- **Settings:** each option is declared once in `core/models.py` with its default and its
  range or choices. The loader, the spin boxes and the settings dialog read them there.
- **Design:** `gui/common/colors.py` is the only place with color values, each with a light
  and a dark shade. The style sheet, the map pages and the painted widgets receive them by
  name, and `gui/common/icons.py` tints the line icons with them. Texts, colors and icons
  are chosen while widgets are built, so another language or design builds the main window
  again and hands the session over; no widget needs code for changing later.
- **Previews in the table:** decoded on background threads for the painted rows only.
  Everything that writes files pauses them first and waits, because Windows does not
  replace a file that is being read.
- **Threading:** all pipeline work runs on QThread workers communicating via
  signals; previews/thumbnails decode QImages on daemon threads and marshal
  results through relays. Only the GUI thread touches widgets or QPixmaps.
- **i18n:** German is the source language; `core/i18n.py` translates at
  widget-build time from JSON catalogs in `vmp/assets/i18n/`.

## Scan and publication contracts

- The scan worker consumes ordered ExifTool batches. A scan-wide set reserves rename targets. Manual renames of DONE files receive names after the bulk plans. Partial callbacks receive cumulative lists, and the final snapshot replaces the scanned range.
- Whatever a tool rewrites is only published complete. JPG Fix rotates a picture only if nothing is cropped and no index of further pictures (Multi-Picture Format) would point to the wrong place. It then restores the data behind the picture before touching any tag. Validation compares each video and audio track by its own length, because the total of a container also counts tracks that are not carried over.
- A tag may only state what is known: without a resolved UTC time or offset, none is written, and what FFmpeg would claim on its own is removed.
- Discovery deduplicates resolved paths across roots and prepares pending rows in worker order. During a scan the table refreshes the new rows only. A failed scan drops any remaining placeholders.
- Apply processes images through a bounded worker pool and videos serially. Only a successful per-item update marks a GUI row DONE. On cancellation the coordinator collects completed jobs and writes the run manifest before propagating cancellation.
- GPS repair works on a same-volume copy with the original basename. It verifies the coordinates and checks the source file state before replacing the original. Temporary directories use the generated-folder prefix to keep them out of scans.
- Manifest serialization omits dataclass fields marked as secret. Settings persistence uses its own serializer so local credentials survive restarts.
