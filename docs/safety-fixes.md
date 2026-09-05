Safety fixes

These notes describe the individual processing fixes and their regression coverage.

Complete-series validation on Windows (2026-09-05): `python -m pytest -q` passed
277 tests and 69 subtests with `QT_QPA_PLATFORM=offscreen` and
`QTWEBENGINE_DISABLE_SANDBOX=1`. ExifTool, NConvert, FFmpeg and FFprobe were
installed, so the real-tool tests ran. `python -m ruff check .` and the cumulative
`git diff --check` also passed. Test media were generated in temporary folders.

**Repeated processing**

Problem: a previously normalized JPEG or MP4 could be encoded again after scanning the folder.
Cause: the marker lookup did not recognize the ExifIFD/ItemList groups returned by ExifTool with `-G1`.
Fix: accept the actual readback groups while retaining the older group aliases.
Checks: grouped-marker planning tests and a real JPEG/MOV scan → apply → scan roundtrip; processed files are `DONE` and have no conversion/transcode action. Real-tool tests skip when the required media CLIs are unavailable.

**Run settings**

Problem: changing workflow controls could alter backup or quality settings inside a running job.
Cause: workers shared the GUI's mutable settings object, and workflow refreshes could rebuild a live plan.
Fix: snapshot settings when constructing every pipeline worker, disable workflow controls while busy, and ignore delayed workflow refreshes until processing is idle.
Checks: mutate both top-level and nested GUI settings after worker creation, verify the pipeline receives the original values, and exercise busy controls and delayed refreshes in Qt.

**Backup discovery**

Problem: Pair Cleanup backups were included in subsequent processing scans.
Cause: discovery excluded a fixed list of four generated directory names.
Fix: exclude the entire generated-folder prefix case-insensitively, including when a backup subfolder is selected as the scan root. The same discovery path protects JPG Fix.
Checks: recursive pruning, mixed-case and future generated folder names, direct backup/subfolder selection in both scan modes, and ordinary media filenames containing the prefix.

**Destination collisions**

Problem: a file appearing between the target check and the move could be overwritten without a backup.
Cause: Windows `shutil.move` falls back to an overwriting copy when rename fails.
Fix: share no-replace publication helpers across Apply, backups, Lasso and Pair Cleanup. Windows uses no-replace rename; POSIX uses exclusive link creation. Cross-volume moves copy to a unique destination sibling and publish it before deleting the source. Existing targets and failed copies leave originals intact.
Checks: destination races in helpers and Apply, existing file/directory targets, simulated cross-volume moves and interrupted copies, plus existing transfer and GPS backup regressions.

**Interrupted metadata writes**

Problem: a failed in-place metadata rewrite could leave a partial original while reporting the item as unchanged.
Cause: the metadata-only branch passed the source directly to ExifTool and did not restore it on error.
Fix: write to a working copy and use the existing publication path only after success and a final cancellation check. This protects the original even when persistent backups are disabled; no repair of a partially modified original is needed.
Checks: writer failures after a partial write, cancellation immediately after writing, and successful same-name/renamed publication with backups both enabled and disabled. Existing scheduling tests now create the source fixtures required by real file staging.

**Output validation**

Problem: a valid but shortened video, or a damaged image, could replace its complete original.
Cause: the pipeline checked output existence and relative file size without checking media completeness.
Fix: validate final working files after metadata writes and before publication. Images must fully decode with unchanged display dimensions; videos must keep video/audio/subtitle stream counts, comparable container and timed video/audio stream durations, and pass a full FFmpeg video/audio decode. Duration tolerance is 100 ms or two video frames, whichever is larger. JPG Fix uses the same image check. Unknown durations fail closed. This adds a decode pass, not a second encode.
Checks: empty/truncated/wrong-sized images, orientation-aware dimensions, shortened videos, missing audio, invalid duration values, decode errors, and a real shortened FFmpeg output rejected by Apply while preserving the source without a backup.

**Capture-time priority**

Problem: a later CreateDate or a video filename could override the actual DateTimeOriginal.
Cause: generic candidate scores and alphabetical ties outranked capture semantics; fallback inference could also move the chosen capture time.
Fix: prefer subsecond original capture tags, then DateTimeOriginal, then recognized creation tags before generic scores and filename fallbacks. Evaluate all merged tag sources. Cross-value and spread heuristics cannot change the chosen real local capture time, even within the warning tolerance.
Checks: both EXIF group formats, ISO/EXIF dates, video tags without offsets, subsecond and merged sources, and both inference paths. Existing filename-only Samsung start/end-time and UTC-filename tests remain applicable.

**Cleanup and rename mode boundaries**

Problem: cleanup-only could rename files and set their filesystem dates; rename-only could also set dates.
Cause: all modes shared timestamp renaming and the filesystem-date toggle without checking the selected mode.
Fix: cleanup plans retain the exact source path and describe only their cleanup work. Capture filesystem dates are set only by Full normalize. Restore original access, modification and Windows creation times on cleanup working copies after validation. Correct the Windows creation-time helper so it does not also overwrite modification time. Rename-only moves the unchanged source without a metadata rewrite or media decode. Date-only rename remains a no-op.
Checks: image/video/DONE planning, mode-specific writes, byte-for-byte rename with backups on/off, date-only protection, and real ExifTool cleanup preserving capture tags, comments, pixels and filesystem times while removing only the selected GPS time tags.

**Required depth preservation**

Problem: a JPEG could replace a depth-bearing HEIC even when requested depth preservation failed.
Cause: Apply ignored the embed helper's False return, and tool success alone did not prove that the depth tag was written.
Fix: require successful embedding when GDepth preservation is enabled for a detected depth-bearing conversion. Read back the depth tag through ExifTool JSON/base64 and compare it byte-for-byte with the extracted PNG. Abort publication on extraction, write or readback failure, retaining the original even without backups.
Checks: missing/unreadable depth, write errors, absent/mismatched/malformed readback, original retention with backups on/off, and a real ExifTool embed/readback roundtrip using synthetic depth pixels. No native Portrait fixture is available; the decoder is mocked in this integration test. GDepth preserves the primary depth raster, not all native Portrait editing features.
