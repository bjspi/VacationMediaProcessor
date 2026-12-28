# Architecture

VacationMediaProcessor separates a Qt-free core from the PyQt6 GUI. The core
scans media, resolves capture timestamps, builds a dry-run plan, and applies
conversions/metadata/renames; the GUI orchestrates it through worker threads.

```
vmp/
├─ main.py                  # package entry point (run.py in the repo root launches without install)
├─ core/                    # models (settings with ranges), settings file, logging, i18n,
│                           # subprocess helpers, discovery, safe file operations, file times,
│                           # power (no standby during work)
├─ timestamps/              # parsing · candidates (score every date tag) · evidence (combine and
│                           # derive) · resolution (decide) · sanity (warnings) ·
│                           # correction (times the user corrected) ·
│                           # note (the comment that marks a finished file)
├─ metadata/                # __init__ (ExifTool read + analysis) · writing · gps · place · camera
├─ gps/                     # positions (geometry) · records · suggestions (clusters, interpolation) ·
│                           # places (city and country from OpenStreetMap)
├─ tools/                   # __init__ (ExifTool write) · image (NConvert) · video (FFmpeg) ·
│                           # validation (check results before they replace an original) ·
│                           # exiftool_release (download and verify a newer ExifTool)
├─ pipeline/                # __init__ (facade) · scan · apply (run) · apply_item (one file) ·
│                           # encode (video queue, ETA) · jpeg_maintenance (JPG Fix) · gps_repair · shared
├─ planner.py               # dry-run plan building
├─ naming.py                # file name patterns
├─ video_rules.py           # resolution buckets, CRF, downscale and frame-rate limits
├─ pair_cleanup.py          # IMG_/IMG_E detection · pair_containment.py: pixel containment
├─ map_providers.py         # tile providers and their Leaflet configuration
├─ manifest.py · reports.py · excel_report.py
├─ assets/                  # icons/ (line icons), i18n/ (catalogs), styles/ (QSS), maps/ (Leaflet pages + map.js)
└─ gui/
   ├─ app.py                # QApplication setup and start
   ├─ workers.py            # QThread workers around the pipeline
   ├─ common/               # colors, icons and theme, widgets, switch, form rows, dialogs and their geometry,
   │                        # image decoding, thumbnails (LRU cache), previews (pane, table rows), file transfer, plan display,
   │                        # backup discovery, tool launcher, ExifTool update, leaflet_view (map base), map_dialog,
   │                        # map provider, tooltips
   ├─ main/                 # window (orchestrator) + mixins: scan_flow, apply_flow, plan_refresh,
   │  │                     # settings_flow, diff_actions, overlay_flow, table_actions, time_flow, place_flow, status_stats,
   │  │                     # worker_lifecycle, update_reminder; builders: layout, header, action_bar;
   │  │                     # start_page, overview (cards), file_groups, plan_details, log_dock,
   │  │                     # run_confirmation (question before a run, open manual steps)
   │  ├─ table/             # columns (widths) · model · cells (what a cell says) · delegate (painting) ·
   │  │                     # filter · view
   │  └─ workflow/          # right sidebar: section (foldable) · options (rows of a group) · one module per group
   ├─ lasso/                # Trip Lasso: map, histogram, thumbnail strip, destination, transfer
   ├─ times/                # correcting capture times: dialog · pages (set, shift, reference) · moved files
   │                        # (old and new times) · picture · reference list · scope
   ├─ gps/                  # missing-GPS review: media list, surroundings (which neighbours to show), timeline, map,
   │                        # limits, review state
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
  overlays, table actions, capture times, places, stats, worker lifecycle) plus builder functions for the
  layout, header, and workflow sidebar.
- **Media table:** a `QAbstractTableModel` over the plan list, so the number of rows
  costs nothing until they are visible. `table/columns.py` holds every column with its
  minimum width and `fit_widths`, a pure function that shares the available space among
  the columns the user has not sized.
- **Corrected capture times:** a correction replaces `AnalysisResult.resolved` and keeps what
  the file itself stated in `before_correction`. Plan, name, tags and file dates follow from
  `resolved` as for any other file, and taking the correction back restores the old values.
  Processed files that are corrected are written and renamed again, but never encoded. A
  correction ends only when a workflow has written it; renaming or cleaning up does not.
- **Unknown time zones of videos:** the header of an MP4 is UTC by definition, but without a
  zone only local time is known. The note in the comment says so, and the next scan reads the
  header as local time.
- **Places:** the planner never waits for the network. It leaves the place out until
  a worker has looked it up and stored it in the analysis; then the files are planned again.
  `metadata/place.py` alone decides whether a place is written, so the plan, the table, the
  lookup and the tags cannot disagree. A place that is already in a file always wins.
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
  again and hands over the session and what is shown of it; no widget needs code for
  changing later. `AppStyle` in `gui/common/theme.py` covers what a style sheet cannot do
  reliably, such as the space inside tooltips and the width of combo box lists.
- **Previews in the table:** decoded on background threads for the painted rows only.
  Everything that writes files pauses them first and waits, because Windows does not
  replace a file that is being read.
- **Dialogs with a map** derive from `MapDialog`, which has its native window before the map
  is added. Qt converts the closest native window to one for the graphics card; otherwise
  that is the main window, which disappears for a moment.
- **Threading:** all pipeline work runs on QThread workers communicating via
  signals. The worker object itself stays in the GUI thread, which also deletes it: deleted
  in its own thread, it can deadlock with the window (lock of Qt against the GIL); previews/thumbnails decode QImages on daemon threads and marshal
  results through relays. Only the GUI thread touches widgets or QPixmaps.
- **i18n:** German is the source language; `core/i18n.py` translates at
  widget-build time from JSON catalogs in `vmp/assets/i18n/`.

## Acceptance check

`tests/acceptance` fixes what must come out for real files. `workflows.py` lists every way to
process them, `observe.py` reads the results with ExifTool, FFprobe and Pillow, `facts.py`
turns them into what a user would notice, and `results.py` compares that with the approved
results. The facts contain neither coordinates nor serial numbers, so they can be shown to a
reviewer. Samples and results stay in `temp_samples`, which Git ignores.

`positions.py` measures the GPS suggestions: known positions are hidden, one or several in a
row, and compared with what is suggested instead. Rules and limits follow these numbers, not
single cases: a safe suggestion is never looked at, so its worst case counts, not its average.

## Scan and publication contracts

- The scan worker consumes ordered ExifTool batches. A scan-wide `ReservedNames` hands out rename targets and remembers the next free number of each name. Manual renames of DONE files receive names after the bulk plans. Partial callbacks receive cumulative lists, and the final snapshot replaces the scanned range.
- Whatever a tool rewrites is only published complete. JPG Fix rotates a picture only if nothing is cropped and no index of further pictures (Multi-Picture Format) would point to the wrong place. It then restores the data behind the picture before touching any tag. Validation compares each video and audio track by its own length, because the total of a container also counts tracks that are not carried over.
- A tag may only state what is known: without a resolved UTC time or offset, none is written, and what FFmpeg would claim on its own is removed. When local time and offset are known, UTC follows from them, so no two tags of a file contradict each other and a second run changes nothing.
- A video that only holds the end of its recording has `ResolvedTimestamp.recording_end`. The analysis turns it into a notice for people who do not know the difference, and the plan names the step after the start.
- Only ExifTool writes the keys of phones (`com.android…`, `com.apple…`) into an encoded video. FFmpeg would add a second table of keys in another place, and players look up the values of one table in the other.
- A result gets the capture time as its file date, or keeps the file date of the original if that is not wanted or the time is unknown. It never gets the time of processing.
- Discovery deduplicates resolved paths across roots and prepares pending rows in worker order. During a scan the table refreshes the new rows only. A failed scan drops any remaining placeholders.
- Apply processes images through a bounded worker pool and videos serially. Only a successful per-item update marks a GUI row DONE. On cancellation the coordinator collects completed jobs and writes the run manifest before propagating cancellation.
- More evidence never leads to a worse rating of a GPS suggestion, and every suggestion carries its reason and the limits that keep it from being safe. The review shows them as they are.
- An empty position or 0/0 is a placeholder of a device without a GPS fix, never a position. `metadata/gps.py` knows all places where a file can store one. GPS repair and Full normalize both ask it for their edits: a real position goes to every usual place that has none, real ones stay untouched, and placeholders disappear. The commands for all files also process finished ones whose placeholder contradicts their position.
- GPS repair works on a same-volume copy with the original basename. It verifies the coordinates and checks the source file state before replacing the original. Temporary directories use the generated-folder prefix to keep them out of scans.
- Manifest serialization omits dataclass fields marked as secret. Settings persistence uses its own serializer so local credentials survive restarts.
