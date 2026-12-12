# Changelog

## Unreleased · 2026-12-12

### Protect originals and private settings

- GPS repair writes to a same-volume working copy with the original filename. It checks the coordinates within two metres, restores filesystem dates and checks for cancellation before replacing the original. Failed writes and readback mismatches leave the original in place even with backups disabled. Allow space for a working copy as well as any requested backup.
- Correct the signs of coordinates south of the equator and west of Greenwich when ExifTool reports unsigned degrees, minutes and seconds with separate hemisphere fields. Rescan affected albums to refresh displayed positions and suggestions. This change does not rewrite previous repairs.
- Apply, GPS repair and JPG Fix compare file identity, size and modification time against the start of processing. Apply checks again before deleting a source after publication under a new name. These are best-effort checks. Avoid concurrent edits during a run.
- Omit the Mapy API key from new run manifests, before/after snapshots and settings representations. The key remains in local settings. Older exports are unchanged. Remove the key before sharing old manifests and rotate it if it was exposed.
- Reject duplicate Apply sources, rename patterns that escape the source directory and cleanup plans that try to rename files. Preserve relative subfolder patterns. Treat dangling links as occupied names.

### Scanning and the media table

- Build plans once per metadata batch in discovery order. Share name reservations across batches. Skipped and already normalized files no longer claim unused targets during Full normalize. In Rename only, bulk targets have priority over optional renames of DONE files.
- Update newly analyzed rows during a scan. Reconcile the complete range at completion and remove unfinished placeholders after a failed scan. Prevent row removal while a worker is active.
- Rescan all open folders from the toolbar, retain additive folder order and ignore non-local drops. Release busy controls when the remaining queued folders are already open or unavailable.
- On a local synthetic scan with 600 unique capture times, 30 serial batches and a preview callback, analysis and planning took about 0.12 seconds versus 2.33 seconds before the change. Metadata was supplied in memory. This measurement excludes media tools and GUI rendering.

### Processing and reporting

- Drain parallel image jobs on cooperative cancellation and save the actual published paths and pending source paths with a cancellation flag. Attempt a partial manifest after a later run error. Power loss and forced process termination can still prevent reporting.
- Mark rows DONE only on successful per-file updates. Preserve retryable plans on cancellation and size-policy skips. Date-only Rename only rows stay available for later cleanup.
- Keep rename-only Apply independent of metadata and media tools unless post-run EXIF readback is requested. Avoid redundant in-place rewrites on disposable working files. Discard failed and cancelled Apply outputs, including partial video encodes.
- Stream nested dataclass fields through the JSON encoder without recursively copying every metadata dictionary.

### Video

- Fit the displayed orientation into 1920×1080 or 1080×1920 with even dimensions for HEVC. Leave native Full HD portrait recordings at full resolution.
- In audio copy mode, keep each MP4-compatible track and encode incompatible tracks as AAC. Fail safely when the stream list is unavailable.
- Keep bounded FFmpeg diagnostics and constant-size ETA state. Count failed and rejected encodes toward progress before starting the next clip. Skip duration precomputation for jobs without a transcode progress display.

### Tests and verification

- Standardize Python formatting with Ruff at 120 columns, matching the existing layout of the Qt and media processing code. Keep the mechanical formatting in a separate commit.
- Consolidate repeated Qt setup, marker checks, collision naming, JPEG backup and video progress cases. Exercise actual thread pools and filesystem operations in place of simulated executors.
- Cover cancellation recovery, concurrent edits, GPS hemisphere handling, failed GPS writes without backups, credential exclusion, scan ordering, multi-folder rescans, mixed audio tracks and failed encode cleanup.
- Local Windows verification passed 268 tests and 80 subtests with Qt offscreen. Real-tool checks used temporary media with ExifTool, NConvert, FFmpeg and FFprobe. Additional smoke checks covered a southern-hemisphere JPEG, a portrait MOV with AAC and PCM tracks, and an offscreen three-folder scan with real ExifTool batches.
