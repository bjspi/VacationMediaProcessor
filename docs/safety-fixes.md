Safety fixes

These notes describe the individual processing fixes and their regression coverage.

**Repeated processing**

Problem: a previously normalized JPEG or MP4 could be encoded again after scanning the folder.
Cause: the marker lookup did not recognize the ExifIFD/ItemList groups returned by ExifTool with `-G1`.
Fix: accept the actual readback groups while retaining the older group aliases.
Checks: grouped-marker planning tests and a real JPEG/MOV scan → apply → scan roundtrip; processed files are `DONE` and have no conversion/transcode action. Real-tool tests skip when the required media CLIs are unavailable.
