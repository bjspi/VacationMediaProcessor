# Changelog

## 0.6.2 · 2026-12-31

Correcting capture times is much clearer, menus stand out, and the app is ready for ExifTool 13.72. Settings from 0.6.1 keep working.

- Menus stand out from the table: they have a stronger frame, and the entries of the right-click menu have icons, such as the clock for the capture time.
- The dialog for capture times shows at a glance what happens: on the left the files with the wrong time, each with a preview, its old and its new time, on the right the picture with the right time, and in between by how much the files move. The files are already listed before you choose a reference.
- Cropped Samsung pictures also get a new thumbnail with ExifTool 13.72. That version edits such a picture, but leaves the reference to the missing thumbnail in it. Please update the app before ExifTool.

## 0.6.1 · 2026-12-28

The app can write city and country into your pictures and videos, cropped Samsung pictures no longer fail, and a rare freeze is gone. Settings from 0.6.0 keep working.

- New switch **Write city and country**: the app writes city, state, country and country code as text into every file with a position, for programs such as Lightroom or digiKam. A new column shows in advance what will be written. A place that is already in a file stays, and finished files can get theirs without being encoded again. The names come from OpenStreetMap. The switch is off by default, because rounded positions are sent there.
- Places in file names are more exact and in the language of the app, such as `Florence` instead of `Firenze`. The app now asks once per 100 metres instead of once per two kilometres, which takes longer the first time.
- What the app is doing is easy to see again: the status and a wide progress bar are between the buttons and the table, and the text stands out while files are processed. Since 0.6.0 they were at the bottom of the window, where they were easy to miss.
- Previews also load while files are processed. So far, files that had not been on the screen before the start only showed an icon until the end.
- Pictures whose EXIF data refers to a missing thumbnail no longer fail. Samsung's gallery can leave such a reference when it crops a picture, and ExifTool then refuses to change the file. The app now removes the reference and writes a new thumbnail, also when it adds a position. If anything else would be lost, the original stays as it is.
- A file that another program has changed since the scan is no longer processed. The app asks for another scan instead of replacing your new date, position or city with the old one.
- The window can no longer freeze for good at the end of a scan or a run. This was very rare and has been possible since at least 0.5.0.
- If a tool fails, the message names the file and the reason. The whole command is only in the log.
- Moving files to another drive no longer deletes the original if another program saves a new version of it during the copy.

## 0.6.0 · 2026-12-28

Missing GPS positions are faster to review and reach every program, the app reminds you of open steps before it starts, and the main window is calmer. Settings from 0.5.0 keep working.

### GPS repair

- GPS repair is faster to work through. For each file it shows in one sentence why its position is safe or needs a look, and the files taken before and after it with time and distance. **Accept** (Enter) and **Leave out** (Del) go on to the next open file. A click on a neighbor puts the pin at its place. Neighbors without a position are shown too, so that a series stays recognizable; a click goes to that file. Files from hours before or after only appear if the reason refers to them. Safe suggestions are selected from the start.
- A position added to a video now reaches every program. Phones without a GPS fix store an empty position or 0/0, a point in the sea off Africa. In videos, the added position used to stand beside it: many programs still read 0/0, and after encoding even this app no longer found the position. Now the real one takes its place, in pictures and videos of all brands. **Process everything** also corrects files that an earlier version finished with both, without encoding them again.
- "Remove junk tags" also removes the 0/0 of videos that have no position at all. So far, it only did so for pictures.
- A file is rated as safe if the same device took one with a position within two minutes, even if the next one follows much later. So far, that later file made the rating worse.
- The limits are shown in three columns. In a small window, nothing overlaps any more. The previews in the list all have the same shape, like those of the main table.

### Main window

- Before files are processed, the app reminds you of what only you can do and these files still need: clean up pairs, set missing dates, add missing positions. A button opens the tool right away. If nothing is open, it only asks whether to start.
- The cards that filter the table are now in one frame with it. A card without files is faded and cannot be clicked. What the app is doing and the progress bar moved to the bottom of the window.
- That the capture dates span more weeks than expected is now part of the status line instead of a message you have to close after every scan.
- The details of the selected file are easier to read: a table with the dates, the steps below each other, and names of tags in a monospaced font. The folder is at the end instead of the full path.
- A double click on the large preview opens the file with its default program, like a double click on its row.
- The large preview of a file appears at once when you select it again. So far, videos in particular were read anew every time. The last hundred or more previews stay in memory while the app runs.
- The previews in the table can show portrait and landscape as they are instead of cropped to one shape: use the new button beside the cards above the table, right-click the header, or `Settings > Misc`. The button opens the same menu as the right click, for columns and previews, and the menu stays open while you try them out.
- Switching between the light and the dark design keeps the selected files, the scroll positions, the filters and the open section of the sidebar.
- The app remembers how the window is divided between the table and the sidebar.
- The buttons for pairs, missing GPS and missing dates look faded when there are no such files.
- The image options are divided into groups with a title: general, HEIC / HEIF and the "JPG Fix" button.
- Explanations in tooltips have paragraphs and lists, and names of tags stand out. All tooltips have the same space around the text; it used to disappear when the mouse moved from one to the next.
- The list of a combo box is as wide as its longest entry and has a stronger frame.
- The main window no longer disappears for a moment when GPS repair or the Trip Lasso is opened for the first time.

### Steps and names

- JPEGs that are only saved again with the chosen quality say "Compress" instead of "Convert". "Convert" now always means another format, such as HEIC to JPG.
- A new name that differs only by up to five seconds or by its extension, such as `.jpeg` and `.jpg`, no longer appears as a step in the table, unless it is the only one. The details and the tooltip still name it and say why the table does not. The file is renamed as before.
- If the new name of a file is taken, the file keeps its old one as long as the time in it is at most five seconds away. So far, `20261227_115439.jpg` became `20261227_115440.174ms.jpg`.

### Videos and devices

- For videos that only store when the recording ended, as Samsung phones do, the app now explains why the start counts and where it is from: in the details of the file and in the tooltip of its steps. The step is called "Start time" instead of "Date from name".
- Samsung videos of only a few seconds are described like longer ones: the date in the file is the end of the recording. The app used to call this a confirmed start. The source of a date now says in plain words what it matches.
- Players and programs based on FFmpeg read the position and the recorded frame rate of encoded Samsung videos correctly. They used to get the date as the position and the model of the phone as the frame rate, because the file had two tables of metadata. ExifTool always read the right values.
- Pictures and videos of a Samsung phone count as one device. Videos only named its article number (`SM-S911B`) where the app looked, pictures the model (`Galaxy S23`). This also applies to `{camera}` in file names, to correcting the time of all files from one camera, and to the camera in encoded videos.

## 0.5.0 · 2026-12-25

Correct wrong capture times, choose the file names in the app, and many fixes found by checking the results for 125 real files from phones and cameras. Settings from 0.4.0 keep working.

### Correct capture times

- Right-click one or more files > **Capture time** to set date and time, shift by days, hours, minutes and seconds, or align them with a reference picture that was taken at the same moment. The file you click gets the time of the reference; all others move by the same difference.
- Or select the files and drag them onto the picture with the right time.
- Instead of the selection, the correction can cover all files of the same camera, or with the same beginning of the name, such as `DJI`. The dialog lists old and new times before anything is applied.
- The time zone can be chosen, stays as it is, or comes from the reference.
- Files only change when they are processed. Until then, the correction can be taken back. Files that were processed before get the new time and name without being encoded again.

### File names

- Choose the pattern for file names in the workflow panel, with an example of the result. So far this was only possible in the settings file.
- Names can contain the camera model (`{camera}`) and the place (`{place}`). For places, the app asks OpenStreetMap, once per area of about two kilometres and with coordinates rounded to about 100 metres. It only does so if the pattern contains `{place}`.

### Other changes

- The computer no longer goes to standby while files are scanned, processed, moved by the Trip Lasso or compared by Pair Cleanup. The screen may still turn off.
- Names such as `2026-05-17_155603` and `2026-05-17 15.56.03` now count as a capture time too.
- Thousands of files with the same capture time are planned in about a second. This used to block the window for minutes.
- Videos without a known time zone are no longer read as UTC when they are scanned again.
- Embedding a depth map keeps the file date.
- With "set file dates" turned off, and for files of which only the day is known, the result keeps the file date of the original instead of getting today's.
- Encoded videos of Samsung phones and GoPros keep the name of the camera.
- Encoded GoPro videos keep the telemetry: the GPS track and the data of the motion sensors, which GoPro Player and Gyroflow use.
- "Remove junk tags" also removes the date an editor last changed the metadata (`XMP-xmp:MetadataDate`), which used to contradict the capture time.
- UTC and local time in a video now always name the same moment. They could be some seconds apart, and a second run then changed the file once more.
- The dates of the single tracks of an encoded video follow the capture time too. So far they kept the date of the original.
- The two cleanup modes for Samsung only touch files from Samsung phones. So far they also removed the HDR and depth data from pictures of Google, Xiaomi, OnePlus and others.
- A Samsung clip that was renamed gets the start of the recording. Its only date is the end, which used to be taken for the start.
- Correcting the time of finished files that share a name, such as `…-2`, keeps which one has the number.
- Samsung + GPS cleanup keeps the time zone as an EXIF tag if only the GPS time stamps told it.
- GPS repair removes a made-up GPS time such as 1970-01-01, which some phones store without a fix.
- The IPTC digitization time no longer gets the time zone of the computer.
- With a pattern that names a subfolder, such as `%Y/…`, a file that is already in this subfolder no longer moves into a second one.
- Folders that are dropped while a scan runs open at once if the scan has ended by the time you answer the question.

### For developers

- `python -m tests.acceptance` processes real files from phones and cameras in every way the app offers and compares the results with those approved earlier. See the README.

## 0.4.0 · 2026-12-24

A new look with a light and a dark design, and updates for ExifTool from within the app. Settings from 0.3.0 keep working; files are processed exactly as before.

### New look

- A light and a dark design. The app follows Windows when it starts; the sun/moon button in the header or Settings > Misc choose one for good. Switching keeps the open folders and the plan.
- One set of line icons ([Lucide](https://lucide.dev/)) instead of a mix of Windows symbols and drawings.
- The table shows a preview, the camera, and codec, resolution and frame rate of videos below the file name. Status and planned steps are colored labels, position and confidence are symbols. Type, source, bucket and codec have their own columns, which are hidden at first; right-click the header to show them. If you have hidden columns before, your choice is kept.
- Cards above the table count pictures, videos, and files that are ready, to review, done or without a position. A click shows only those files.
- The workflow panel has four sections (run, images, videos, metadata and names). Each says in one line what it is set to; one is open at a time. Options that have no effect in the current mode are grayed out.
- "Back up originals first" replaces "Skip backup". The setting is the same, only the switch is the other way round.
- One button processes everything, a menu next to it only pictures, videos or the selected files.
- Without an open folder, the window offers to open one and lists the last five.
- Clearer words: Ready, Review and Done instead of OK, WARN and DONE.
- Pair Cleanup and the list of files without a date are calmer to look at.

### Fixed

- The progress bar no longer starts full when a run follows a scan.
- After switching the language with files open, a run no longer updated their rows.
- After switching the language, every log message caused an error in the log file.

### ExifTool updates

- Update ExifTool from within the app (Settings > CMD Tools). Once a week, the app compares the configured ExifTool with the newest version on exiftool.org and asks whether to download it. A button in the settings does the same at any time. The app checks the download against the official SHA-256 checksum, starts it once and switches when you save. You can go back to the version used before. The download is for this app only: an ExifTool installed elsewhere is never changed, and nothing is downloaded without consent. The weekly check can be turned off.
- Tested with ExifTool 13.33, 13.70 and 13.71. Reading takes the same time with 13.33 and 13.70, except for pictures from Google Pixel phones, which take 0.15 to 0.2 seconds longer each because 13.70 decodes more of their data.

## 0.3.0 · 2026-12-23

Major rework: smaller modules, a faster scan and media table, and many fixes found with real files from phones, cameras and drones. Settings from 0.2.x keep working.

### Capture times

- Convert videos that only store UTC to local time if their file date shows the time zone. Without one, the date is kept but no zone is claimed. Keep the time zone that Samsung stores in its own tag.
- Do not derive a time zone from a GPS clock that lags behind the shutter. This used to write `+00:00`. An offset stated by the camera always wins over a derived one.
- Ignore GPS placeholders such as 1970-01-01.
- Do not let a transcoded clip claim UTC when its time zone is unknown.

### Pictures

- Convert portrait JPEGs whose size is not a multiple of the JPEG block size. They used to fail.
- Keep the ICC color profile on conversion.
- JPG Fix no longer re-encodes a picture just to renew its thumbnail, and the new thumbnail matches the rotated picture.
- JPG Fix rotates only if nothing gets lost. It keeps what phones store behind the picture (time stamp, depth map, unblurred portrait, embedded video). Pictures with an index of further pictures, such as GoPro and DJI previews or HDR gain maps, and sizes that would be cropped keep their EXIF orientation.
- Open files in folders whose names NConvert cannot read, for example `Český Krumlov`.
- Copy the EXIF data as a whole instead of tag by tag. Pictures with two EXIF blocks (Huawei Mate 50 Pro) lost exposure time, ISO and focal length, and maker notes of Honor and Huawei survived only by chance.
- Keep the embedded thumbnail of phones that store an orientation of 0 (Huawei, Oppo, Poco, Realme).
- Remove empty and 0/0 GPS positions, which phones store without a GPS fix and maps show off the coast of Africa. This is part of "Remove junk tags".
- Keep an existing EXIF comment, such as `Screenshot` from iPhones, in front of the note of the app. It used to be replaced.
- Write the IPTC capture time with the time zone of the picture. It used to get the zone of the computer.
- Do not let a converted picture announce an HDR gain map or an embedded video that it no longer contains. Re-encoding a picture drops its gain map.

### Videos

- Keep 10-bit HDR footage at 10 bit with its color information.
- Skip cover pictures and undecodable tracks such as Apple spatial audio, which made whole clips fail. The regular audio track is kept.
- Compare the length of each track that is carried over. Clips whose telemetry outlasts the picture were rejected.

### Media table

- Drag a column to give it a fixed width, which also survives a restart. All other columns stay automatic and share the space when the window grows. Double-click a column edge to make it automatic again, right-click the header to hide or show columns.
- Show all files right away and fill the rows as their metadata arrives. Building 12,500 rows takes about a second.
- Read metadata with four parallel ExifTool processes by default. On real pictures this was about four times as fast as one. Existing settings keep their stored value.

### GPS review, Trip Lasso and Pair Cleanup

- Find stationary clusters about ten times faster (12,160 files with a position in under 0.5 seconds).
- Use one close anchor for a suggestion if the second one is too far away.
- Keep the zoom of the GPS map when the list changes, and show previews that arrive before the page is ready.

### Application

- A failed file no longer blocks the remaining ones and can be retried.
- Offer the backup of the right run in the diff view.
- Cancel a run without leaving empty work folders or an error message behind.
- Show progress texts in the selected language and keep selected rows readable.
- Do not crash when the window or the Trip Lasso closes while a preview or a place name is still being loaded.
- Leave no log files in the temp folder after starting a diff tool.
- Remove settings that no control could reach. Unknown entries in an existing settings file are ignored.

### Structure

- Split the large modules into packages: `gps`, `gui/main/table`, `gui/main/workflow`, `gui/settings` and smaller units in `timestamps`, `pipeline`, `gui/lasso`, `gui/gps` and `gui/pairs`.
- Name colors, limits and tag lists once. Declare each setting with its range in one place.

### Verification

- 68 real files (HEIC, HEIF, JPEG, PNG, MOV, MP4 from iPhone, Samsung and GoPro in several time zones) and 219 public samples from other cameras went through a full run on copies. So did 83 original pictures from 29 recent phones by Apple, Google, Honor, Huawei, Motorola, Nothing, OnePlus, Oppo, Realme, Samsung, Sony, vivo and Xiaomi. Dates, names, offsets, GPS, sizes and color profiles were read back afterwards.
- `tests/test_real_samples.py` compares local sample pictures with a list of expected results and fails if a tag gets lost that is not meant to. It is skipped without the pictures, which are not part of the repository.
- The README screenshots were taken again with the current interface.

## Included in 0.3.0 · 2026-12-12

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

## 0.2.1 · 2026-08-19

Fixes for the GPS repair that came with 0.2.0.

- Positions can be written to HEIC and HEIF files. In 0.2.0, every attempt failed with a confusing message about coordinates that do not match.
- Videos keep size, codec and frame rate after a repair. They used to lose them, so a following run ignored the Full HD and 30 fps limits and encoded 4K clips with the quality meant for Full HD.
- A pin placed east of the date line gives a valid position. An invalid position is rejected before the file is touched.

## 0.2.0 · 2026-08-17

Find files without a location and fill the gaps.

- New window for files without a GPS position. It suggests positions from pictures taken shortly before and after, recognizes places where you stayed for a while, and tells safe suggestions from those to review.
- Move the pin on the map or assign one position to several files.
- Existing positions are never overwritten. Every position is read back after writing, with an optional backup and a report.
- Choose between OpenStreetMap and Mapy.com for all maps.

## 0.1.6 · 2026-08-16

Contains 0.1.4, which had a tag but no release.

- Limit videos to 30 fps, in the same pass as the encoding. Slower videos stay as they are.
- The table shows the frame rate of videos.
- File names in UTC, as on Google Pixel phones, are a note instead of a warning if the other dates confirm them.
- Badges in the header disappear when they would show zero.

## 0.1.3 · 2026-07-20

- Drop several folders at once. If a list is open already, the app asks whether to add or replace them; a setting turns one of the two into the rule.
- Folders dropped during a scan wait until it is their turn.
- The progress of videos follows their length and no longer jumps.

## 0.1.2 · 2026-07-16

Contains 0.1.1, which had a tag but no release.

- A file that appears under the planned name after the preview is never overwritten.
- Processing always uses the settings you see, even right after a change.
- Closing the window during a run waits until the current file is safe.
- A changed time tolerance updates the open list without a new scan.
- Backups are found again if Windows spells the path in another way, and backups of files with similar names are no longer mixed up.

## 0.1.0 · 2026-07-12

First public release: capture times from EXIF, QuickTime, GPS and file names, HEIC to JPEG, HEVC for videos, cleanup of junk metadata, Trip Lasso, Pair Cleanup, lossless JPG Fix, a preview of every step and automatic backups, in German and English.
