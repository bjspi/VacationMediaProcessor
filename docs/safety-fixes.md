Safety fixes

These notes describe the individual processing fixes and their regression coverage.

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
