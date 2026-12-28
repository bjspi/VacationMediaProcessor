<div align="center">

<img src="vmp/assets/icon.png" width="112" alt="VacationMediaProcessor logo">

# VacationMediaProcessor

**Turn a chaotic pile of vacation photos & videos into a clean, correctly‑dated, space‑saving library — safely.**

Drop a folder in, preview exactly what will happen, and apply it. Originals are backed up first.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52?logo=qt&logoColor=white)
![Platform](https://img.shields.io/badge/Windows-desktop-0078D6?logo=windows&logoColor=white)
![Dry run](https://img.shields.io/badge/dry--run-preview-informational)
![Backups](https://img.shields.io/badge/originals-backed%20up-success)
![License](https://img.shields.io/badge/license-MIT-blue)

</div>

<p align="center">
  <a href="docs/images/main-window.jpg">
    <img src="docs/images/main-window.jpg" width="100%" alt="VacationMediaProcessor main window — dry-run plan with live preview and per-file evidence">
  </a>
  <br>
  <sub><b>The main window.</b> Every file becomes a reviewable row — preview, status, resolved capture time, position, planned action, target name and size — next to a large preview and a per-file evidence panel. Nothing is touched until you press <b>Process everything</b>.</sub>
</p>

---

## The problem

You get home from a trip with **thousands of photos and videos** from two phones, a camera, and a GoPro. The filenames are gibberish (`IMG_0042`, `20240712_...`, `VID-xyz`), the capture dates are missing, wrong, or in three different timezones, the HEIC/4K files are eating your disk, and half of them carry junk that only the phone maker's own gallery understands.

**VacationMediaProcessor fixes all of that in one guided pass — without ever silently touching an original.**

## What it does for you

### 📅 "Everything is named randomly and out of order"
Reads the *real* capture time from EXIF / QuickTime / GPS / filename, resolves the right local time (even across devices and timezones), and renames every file to a clean, sortable `YYYYMMDD_HHMMSS` name — or to a pattern of your own, [with the camera and the place in it](#file-names) if you like. Files with only a date (no real time) are held for review — never stamped with a fake `00:00:00`.

### 🗜️ "My photos and videos are way too big"
Converts HEIC/HEIF (and optionally PNG) to JPEG, and transcodes videos to modern **HEVC/x265** with per‑resolution quality (FHD/QHD/4K) — optionally capping oversized clips at Full HD. HEIC/HEIF conversion has its **own separate JPEG quality** slider, independent of the JPEG‑source quality, so you can trade size vs. fidelity differently for each. Phone "x265" clips are re‑encoded properly too, because real‑time phone encoding is far from optimal.

**Because not every random vacation clip needs 60 fps.** If your partner's iPhone is once again set to 60 fps for a perfectly ordinary walk to the beach, switch on **Limit to 30 fps**. VMP caps only clips above 30 fps, leaves 24/25/30‑fps footage alone, and folds the frame‑rate reduction into the same FFmpeg pass as HEVC encoding and optional Full‑HD downscaling — no second quality hit.

**HDR stays HDR.** 10‑bit footage is encoded in 10 bit with its color information. Cover pictures and Apple's spatial‑audio track, which FFmpeg cannot handle, are left out; the regular audio track is kept. This applies to videos: re‑encoding a *picture* drops its HDR gain map (Ultra HDR, Apple HDR). The picture itself looks the same, but it no longer lights up on HDR screens. The same goes for depth maps that Android phones attach to a JPEG, for data only the phone maker's own gallery reads, and for signed origin data (Content Credentials), which cannot vouch for a re‑encoded picture. Encoded GoPro clips keep the camera model and the telemetry (GPS track, gyro), but not the list of camera settings. **JPG Fix** and **Rename only** keep all of it, and so does the backup.

**One pass, per-resolution — something HandBrake and Shutter Encoder can't do.** Neither of them lets you assign a *separate CRF per source resolution*, or downscale 4K → Full HD *with its own quality target*, in a single batch pass — you'd script it or queue each resolution by hand. Here FHD/QHD/4K each carry their own CRF, oversized clips are capped to Full HD on the way through, and every clip is handled in the same run. → **[See the per-resolution buckets ↓](#video-quality)**

**Verify the compression in one click.** Wire [`video-compare`](https://github.com/pixop/video-compare) in as the video diff tool (just like Beyond Compare for images): after processing, clicking a file's **size** plays the original and the transcode **side by side**, so you can judge the before/after quality instantly.

**Portrait/depth photos are handled with care.** Optionally **keep depth‑bearing HEICs as HEIC** (still renamed/normalized) so the iPhone Portrait depth map survives, or convert them and **embed the depth map into the JPEG as Google GDepth** so later bokeh edits stay possible.

When GDepth preservation is enabled for a detected depth-bearing HEIC/HEIF, the embedded depth PNG is read back and compared before replacing the original. Extraction, write or verification failures leave the original in place and report an error, even with backups disabled. GDepth stores the primary depth image; it does not preserve every native Portrait editing feature.

### 🌍 "The timestamps are just wrong"
A dedicated timestamp resolver cross‑checks every date source, derives the timezone offset, and even corrects Samsung clips that store the *end* of the recording in UTC — also after someone renamed them. A time zone is only written when it is known, never guessed from a lagging GPS clock. Real capture tags always win over guesses, each result carries a **confidence** rating (high/medium/low), and any conflict is flagged for you. It even **warns when your trip spans more weeks than expected**, so a single file with a wrong year stands out instead of scattering your library across the calendar.

### ⏱️ "My drone's clock was wrong the whole trip"
The drone still ran on home time, or the camera forgot the date with an empty battery — and now its shots land in the wrong place between those of your phone. No calculating needed: find **one** pair of pictures taken at the same moment, and the app moves all others along.

- **Drag & drop** — select the drone files and drag them onto the phone picture with the right time.
- **Align with a reference** — choose the matching picture in a dialog, side by side with yours.
- **Shift** by days, hours, minutes and seconds, or **set** date and time directly.

The correction can cover **everything from the same camera**, videos included, even if you select a single file. You see old and new times first, nothing is written until you process the files, and until then you can take it back.

→ **[See it in action ↓](#time-correction)** · **[How it works in detail ↓](#capture-times)**

### 🧹 "There's junk metadata everywhere"
Every phone maker leaves something behind, and every editor adds to it. **Full normalize** clears it out of pictures and videos **of all brands**:

- **Hidden extras** — when a picture is compressed or converted, the short clip of a motion photo, attached depth maps (those of HEICs can be kept) and data for the maker's own gallery go, together with the tags that still point to them.
- **Empty positions** — `0/0`, which phones store without a GPS fix, a point in the sea off Africa.
- **Contradicting dates** — copies that editors leave next to the capture time, and the GPS clock, which can lag behind it.

Date, camera and real position stay. If you *only* want a cleanup, without compressing or renaming anything, **Samsung cleanup** and **Samsung + GPS cleanup** do just that. They leave the hidden extras of other brands alone, because those keep their HDR and depth data in the same places.

### 🗺️ "One giant folder — I want to split it into separate trips"
Open the **Trip Lasso**: draw a polygon on a **map** (photos plotted by GPS), and/or pick days on an interactive **date histogram** (click‑and‑drag to select date ranges). Review the matches as a **thumbnail strip**, then **move or copy** just those files into a new subfolder — whose name is even suggested via reverse geocoding. Perfect for untangling a year‑end dump into per‑trip folders.

→ **[See the Trip Lasso in action ↓](#trip-lasso)**

### 📍 "Some photos and videos have no location"
Open the **Missing GPS Locations — Interpolation Tool** to recover coordinates from surrounding geotagged media and reliable capture times. It recognizes stationary clusters, selects what is safe, and shows for the rest why it needs a look: the files taken before and after, how long before and how far away. Accept or leave out with one key, or fine-tune with a draggable map pin and assign one location to several files at once. An empty `0/0` position that a phone without GPS reception left in the file gives way to the real one.

Only missing latitude and longitude are added; existing valid locations stay untouched, and every write can be backed up and is verified through ExifTool.

→ **[See the GPS repair in action ↓](#gps-repair)**

### 👯 "Burst mode and iPhone edits dumped duplicate pairs on me"
Yo — do you also get **HEIC files with the same capture time** (hello, burst mode) or those weird `IMG_Exxxx` **edited/cropped copies** the iPhone transfers next to every `IMG_xxxx` (a 9:16 crop you never asked for)… and just want to declutter your albums *fast*? Open the **Pair Cleanup** tool (toolbar button with a live **count badge**):

- It finds every `IMG_/IMG_E` pair that shares a capture time and tells you *which kind* it is.
- **Crop pairs** (the edit is a smaller cutout) are **pixel‑verified** to be fully contained in the original via normalized cross‑correlation, then **pre‑selected** — one click sweeps them all.
- **Portrait/blur pairs** (same size, genuinely different look — real iPhone Portrait‑mode bokeh) are shown but **never auto‑selected**; you keep the original, the edited one, or both, per pair.
- **Click a thumbnail** to compare **both full images side by side** (the original fills the frame, the crop shows exactly what was trimmed); **click the filename** to open it in your default app.
- Nothing is hard‑deleted: cleared files move into a `_VacationMediaProcessor_PairCleanup/` backup folder.

→ **[See Pair Cleanup in action ↓](#pair-cleanup)**

### 🔁 "Some photos are sideways / thumbnails are stale"
The standalone **JPG Fix** losslessly rotates JPEGs to their EXIF orientation (no re‑encode, no quality loss) and rebuilds the embedded EXIF thumbnail — independent of the full normalize pass. It only rotates when nothing gets lost: pictures that would be cropped (JPEG rotates whole 8/16‑pixel blocks) or that carry further indexed pictures (GoPro previews, HDR gain maps) keep their EXIF orientation. What phones store behind the picture stays in the file.

**HEIC/HEIF orientation is handled carefully.** Normally a recent NConvert (via libheif) applies the stored HEIF rotation (`irot`) automatically when it decodes the file, so the JPEG comes out already upright. But we researched this and found HEIC orientation handling is notoriously *build- and version-dependent* — several upstream projects (photoprism, ImageMagick, heic-convert) have shipped bugs where the rotation is dropped or double-applied. So the app **doesn't just trust it: it verifies.** After conversion it compares the source's true display dimensions (decoded via pillow‑heif) against the produced JPEG's actual pixel size; if they're transposed — meaning the converter *didn't* rotate — it transparently **re-renders the JPEG from pillow‑heif** in the correct orientation. The Orientation tag is then normalized so viewers never rotate an already-upright image a second time. (A pure 180°/mirror flip doesn't change dimensions and so still relies on the decoder.)

### 🕒 "I want the file's own date to match the photo"
Optionally sets the real **filesystem create/modify dates** (and, on Windows, the creation date) to the resolved local capture time, so the files sort correctly even outside this app.

### 🛟 "I don't trust batch tools with my only copy"
Nothing happens blind. Every run starts as a **dry‑run plan** you can inspect row by row (with previews), originals are copied into a timestamped **backup** folder before replacement, and you can apply everything, images only, videos only, or **just the rows you picked**. For auditing, it can also write **Before/After EXIF JSON manifests** with identical keys, so you can open them side‑by‑side in your text‑diff tool and see exactly which tags changed.

### 🌐 "Ich will die Oberfläche auf Deutsch — my friend wants English"
The UI ships in **German and English**. The language is **auto-detected from the system**, can be pinned in `Settings > Misc > Sprache / Language`, and is stored in the user settings. Translations are plain **JSON language files** under `vmp/assets/i18n/` (`en.json`, …) — drop in another `<code>.json` and it becomes selectable, no code change needed.

## Screenshots

_Click any image to open it full size._

### 🌗 Light or dark — as you like it

<p align="center">
<a href="docs/images/main-window-dark.jpg"><img src="docs/images/main-window-dark.jpg" width="100%" alt="The main window in the dark design"></a>
<br><sub><b>The same window at night.</b> The app follows the design of Windows. One click on the sun/moon button switches, and the open folder and its plan stay as they are.</sub>
</p>

<a id="time-correction"></a>

### ⏱️ Capture times — put a wrong clock right

<table>
<tr>
<td width="54%" align="center" valign="top">
<a href="docs/images/time-reference.jpg"><img src="docs/images/time-reference.jpg" width="100%" alt="Capture time dialog — drone files with old and new times on the left, the phone picture with the right time on the right, the difference in between"></a>
<br><sub><b>Align with a reference.</b> The drone was 1 h 58 min 2 s behind. Pick the phone picture taken at the same moment: the drone picture gets its time and time zone, all other drone files move along.</sub>
</td>
<td width="46%" align="center" valign="top">
<a href="docs/images/time-shift.jpg"><img src="docs/images/time-shift.jpg" width="100%" alt="Capture time dialog — shift all times by hours, minutes and seconds"></a>
<br><sub><b>Or shift by a known difference.</b> Every change lists the old and the new time of each file before you apply it. (The pictures are computer‑generated.)</sub>
</td>
</tr>
</table>

<a id="trip-lasso"></a>

### 🗺️ Trip Lasso — carve trips out of one giant folder

<table>
<tr>
<td width="50%" align="center" valign="top">
<a href="docs/images/trip-lasso-map.jpg"><img src="docs/images/trip-lasso-map.jpg" width="100%" alt="Trip Lasso — polygon selection on the map"></a>
<br><sub><b>Draw a polygon on the map.</b> Photos are plotted by GPS; media without GPS in the same time window is pulled in automatically, and a target folder name is suggested via reverse geocoding.</sub>
</td>
<td width="50%" align="center" valign="top">
<a href="docs/images/trip-lasso-histogram.jpg"><img src="docs/images/trip-lasso-histogram.jpg" width="100%" alt="Trip Lasso — day selection on the date histogram"></a>
<br><sub><b>Or pick days on the histogram.</b> Click-and-drag across the day bars to grab a date range, review the thumbnail strip, then move or copy exactly those files into a subfolder.</sub>
</td>
</tr>
</table>

<a id="gps-repair"></a>

### 📍 Missing GPS — fill the gaps from neighboring shots

<p align="center">
<a href="docs/images/gps-repair.jpg"><img src="docs/images/gps-repair.jpg" width="100%" alt="Missing GPS repair — list of files with ratings next to a map with the suggested position"></a>
<br><sub><b>Suggestions you can check on the map.</b> Files taken close to geotagged neighbors are rated <b>Safe</b> and already selected; the rest is up for review between its neighbors in time, with the reason in one sentence. Enter accepts, Del leaves out. Drag the pin or assign one position to several files.</sub>
</p>

<a id="pair-cleanup"></a>

### 👯 Pair Cleanup — clear iPhone/burst duplicates

<table>
<tr>
<td width="50%" align="center" valign="top">
<a href="docs/images/pair-cleanup-crops.jpg"><img src="docs/images/pair-cleanup-crops.jpg" width="100%" alt="Pair Cleanup — crop pairs pixel-verified as contained in the original"></a>
<br><sub><b>Crop pairs are pixel-verified.</b> Each <code>IMG_E</code> edit is checked to be fully contained in the original via normalized cross-correlation (NCC ≈ 1.00) and pre-selected — one click sweeps them all.</sub>
</td>
<td width="50%" align="center" valign="top">
<a href="docs/images/pair-cleanup-portraits.jpg"><img src="docs/images/pair-cleanup-portraits.jpg" width="100%" alt="Pair Cleanup — portrait/blur pairs are never auto-selected"></a>
<br><sub><b>Portrait/blur pairs are never auto-selected.</b> Same size, genuinely different look (real Portrait-mode bokeh) — you keep the original, the edit, or both, per pair.</sub>
</td>
</tr>
<tr>
<td colspan="2" align="center" valign="top">
<a href="docs/images/pair-cleanup-compare.jpg"><img src="docs/images/pair-cleanup-compare.jpg" width="82%" alt="Pair Cleanup — side-by-side full-image comparison viewer"></a>
<br><sub><b>Click a thumbnail to compare both full images side by side.</b> One button keeps only the version you pick; another opens it in your default app. Nothing is hard-deleted — cleared files move to a backup folder.</sub>
</td>
</tr>
</table>

<a id="video-quality"></a>

### 🎛️ Full control over quality &amp; metadata

<table>
<tr>
<td colspan="2" align="center" valign="top">
<a href="docs/images/video-quality-buckets.jpg"><img src="docs/images/video-quality-buckets.jpg" width="100%" alt="Per-resolution video CRF buckets shown in the plan"></a>
<br><sub><b>Per-resolution video quality.</b> Clips are bucketed FHD/QHD/4K each with its own CRF (here 25 for Full HD and 28 for 4K), codec, resolution and frame rate of the source are shown below the file name, HEIC→JPEG keeps a separate quality, and capture metadata is preserved throughout.</sub>
</td>
</tr>
<tr>
<td width="42%" align="center" valign="top">
<a href="docs/images/workflow-settings.jpg"><img src="docs/images/workflow-settings.jpg" width="86%" alt="Workflow settings side panel with inline tooltips"></a>
<br><sub><b>The workflow panel.</b> Run, images, videos, and metadata and names: four sections that say in one line what they are set to and open for the details — conversion, depth handling, CRF per resolution, Full-HD cap, mode, checks and backups.</sub>
</td>
<td width="58%" align="center" valign="top">
<a href="docs/images/column-filter.jpg"><img src="docs/images/column-filter.jpg" width="62%" alt="Excel-style column filter popup"></a>
<br><sub><b>Excel-style column filters.</b> Click any header to filter by text or a value list — e.g. show only videos, only files to review, or a single day.</sub>
<br><br>
<a href="docs/images/column-menu.jpg"><img src="docs/images/column-menu.jpg" width="50%" alt="Header context menu to show or hide columns"></a>
<br><sub><b>Your columns.</b> Right-click the header to hide or show columns, drag an edge for a fixed width. Both survive a restart.</sub>
<br><br>
<a href="docs/images/depth-map-preserve.jpg"><img src="docs/images/depth-map-preserve.jpg" width="92%" alt="Evidence panel showing a depth-bearing HEIC kept as HEIC"></a>
<br><sub><b>Depth maps are handled with care.</b> Depth-bearing HEICs can be <b>kept as HEIC</b> (renamed/normalized only) so the Portrait depth map survives — the evidence panel spells out exactly what will happen.</sub>
</td>
</tr>
</table>

### ✨ Little touches

<table>
<tr>
<td width="50%" align="center" valign="top">
<a href="docs/images/gps-google-maps.jpg"><img src="docs/images/gps-google-maps.jpg" alt="Tooltip: double-click a GPS cell to open Google Maps"></a>
<br><sub><b>GPS → Google Maps.</b> Double-click a file's GPS cell to open the exact location in Google Maps.</sub>
</td>
<td width="50%" align="center" valign="top">
<a href="docs/images/missing-exif.jpg"><img src="docs/images/missing-exif.jpg" alt="Toolbar button with badge: show files without a core EXIF date"></a>
<br><sub><b>Find missing dates.</b> A badge on the toolbar shows how many files lack a core EXIF capture date — one click lists them.</sub>
</td>
</tr>
</table>

## At a glance

- 🎯 **Confidence rating per file** — every resolved capture time is scored high/medium/low, and conflicts are flagged.
- 📆 **Trip date-span check** — says in the status line when your dates span more weeks than expected, so a wrong-year outlier can't scatter your library.
- ♻️ **Safe to re-run** — already-processed files are marked **Done** and never re-converted or re-transcoded on the next scan.
- 🗺️ **Trip Lasso** — carve trips out of one huge folder via map polygon + date histogram, then move/copy them into subfolders.
- 👯 **Pair Cleanup** — finds iPhone/burst `IMG_/IMG_E` duplicates by capture time, pixel‑verifies crops as contained in the original, and clears the redundant copy to a backup folder.
- 📍 **Missing GPS repair** — proposes locations from the files taken just before and after, says why each one is safe or needs a look, and lets you accept or leave out with one key or place the pin yourself. The position is stored where phones, photo apps and players look for it.
- 🔔 **Reminder before the run** — tells you if pairs, missing dates or missing positions still need you, and opens the right tool.
- ⏱️ **Correct wrong clocks** — set, shift or align capture times with a reference picture, by menu or drag & drop.
- 🔍 **Dry-run first, backups always** — inspect the full plan with previews before anything changes.
- 🌗 **Light and dark design** — follows Windows or your own choice, switchable with one click while files are open.
- 🌐 **German & English UI** — system-detected, switchable in Settings, extensible via JSON language files.

## Supported media

- **Images:** `.jpg`, `.jpeg`, `.png`, `.heic`, `.heif`
- **Videos:** `.mp4`, `.mov`, `.m4v`

App-generated folders (`_VacationMediaProcessor_*`, including Pair Cleanup backups) and dot-directories are always excluded from scans. Name matching is case-insensitive; selecting one of these folders or its subfolders directly does not bypass the exclusion.

## Quick start

**Requirements:** Windows · Python 3.11+ · [ExifTool](https://exiftool.org/), [FFmpeg + FFprobe](https://ffmpeg.org/) and [NConvert](https://www.xnview.com/en/nconvert/) on your `PATH` (or point the app at them later under `Settings > Open Settings …`, which can also download ExifTool for you).

```powershell
git clone https://github.com/bjspi/VacationMediaProcessor.git
cd VacationMediaProcessor
pip install -r requirements.txt

# run it — no package install needed:
python run.py

# or without a console window (ideal for a desktop shortcut):
pythonw run.py
```

For a double-click launcher, create a shortcut with target `pythonw run.py` and the repo folder as working directory — the app already suppresses console windows of its child tools (ExifTool/FFmpeg/NConvert) when run this way. Installing the package (`pip install .`) additionally gives you the `vmp` command.

**First run:** open or drag-and-drop a folder → it is scanned right away → review the dry-run plan row by row → **Process everything**. Add more folders to the same session anytime; every workflow setting lives in the right sidebar, and originals are backed up before anything is replaced.

## The workflow

1. Open or drag/drop a folder, or pick one you opened recently (add more folders to the same session if you like). **Scan** builds a dry‑run plan; it starts on its own.
2. Tune the workflow settings on the right (quality, mode, cleanup, …). The plan follows at once.
3. Review it in the table — status, resolved date, position, planned action, target name, size — with previews and per‑file details. The cards above the table count what is ready, needs a look or has no GPS position; click one to see only those files.
4. **Process everything**, or open the menu next to it for images only, videos only, or the selected rows. If these files still need something only you can do (clean up pairs, set missing dates, add missing positions), the question before the start says so and opens the tool.

Double‑click a row or the large preview to open the file; double‑click the size column to launch your diff tool (when a backup exists). Right‑click a row for Explorer/open actions, correcting the capture time, and backup‑aware image/video/EXIF diffs. To correct times by dragging, select the files first: dragging over rows that are not selected selects them.

<a id="capture-times"></a>

### Correct capture times

Select one or more files, right‑click and choose **Capture time**, or drag the selected files onto a picture with the right time.

| Way | What happens | Good for |
| --- | --- | --- |
| **Align with a reference picture** | The file you clicked gets the time of the reference; all others move by the same difference. The time zone of the reference comes along if it is known. | A drone, GoPro or camera with a wrong clock |
| **Shift by** | All times move by days, hours, minutes and seconds, earlier or later. | A forgotten change to summer time or local time |
| **Set date and time** | The file you clicked gets the time you enter. The others keep their distance to it, or all get exactly this time. | Scans, pictures from messengers, files without a date |

The dialog shows the files with the wrong time, each with its old and new time, and by how much they move. With a reference, the picture with the right time is next to them.

**Example:** The drone picture says 12:14:03, your phone took the same bay at 14:12:05. Drag the drone files onto the phone picture, and all of them move by 1 h 58 min 2 s. A clip from 12:31:07 becomes 14:29:09.

> [!NOTE]
> **Why does a video have two times?** A photo is taken in one moment, but a recording has a start and an end. Some phones, such as those from Samsung, only store the end in the video and put the start into the file name. A gallery that sorts by the stored date then shows a five‑minute clip after photos you took while it was still running. The app compares both times with the length of the video, uses the start and writes it into the finished file. The details and the tooltip of the planned steps say so for every video concerned.

- **Applies to** — the selection, all files from the same camera, or all files whose names begin alike, such as `DJI…`. Drones often name their model in pictures only, so the last choice brings the videos along.
- **Time zone of the place** — *Unchanged* keeps what the file states. Choose one if you know it: videos store their time in UTC, and other programs often show the wrong time if the zone is missing.
- **Before it is written** — the table shows the new time and name at once. **Take back correction** returns to the times of the files, and the app asks before unsaved corrections get lost, for example when you open another folder.
- **When it is written** — **Full normalize** writes the new time to the date tags of the file, including those of each track of a video, to its name and, if switched on, to the file date. Dates in other places that would contradict it are removed. **Rename only** changes nothing but the name.
- **Already processed files** can be corrected too. They get the new time and name without being encoded a second time.

Two things keep the old time on purpose: the GPS track of a GoPro, because it comes from the satellites, and private notes of the maker such as `GoPro:CreationDate`, which no usual program shows.

<a id="file-names"></a>

### File names

The pattern lives in the workflow panel under **Metadata and names**. Choose one from the list or type your own; an example shows the result.

| Part | Meaning |
| --- | --- |
| `%Y` `%m` `%d` | Year, month, day |
| `%H` `%M` `%S` | Hour, minute, second |
| `{camera}` | Camera model, such as `iPhone-15-Pro` |
| `{place}` | City or island where the file was taken |

A pattern needs year, month, day, hour, minute and second in this order, so that names stay unique and sortable and the app can read them again. What a file does not have is left out together with its separator.

For `{place}`, the app [looks up the name](#place-names) of the place.

<a id="place-names"></a>

### City and country

A position is only a pair of numbers. Switch on **Write city and country** in the workflow panel under **Metadata and names**, and **Full normalize** also writes the place as text, so that programs such as Lightroom or digiKam can show it and search for it:

| Tag | Example |
| --- | --- |
| `XMP-photoshop:City` | Florence |
| `XMP-photoshop:State` | Tuscany |
| `XMP-photoshop:Country` | Italy |
| `XMP-iptcCore:CountryCode` | IT |

<a href="docs/images/place-column.jpg"><img src="docs/images/place-column.jpg" width="100%" alt="The table with the column Place: city, state and country of each file before anything is written"></a>

- **See it first** — the column **Place** shows what will be written to each file, and its tooltip lists the tags.
- **Your entries stay** — a city or country that is already in a file is never replaced.
- **Finished files too** — **Process everything** adds the place to files that were processed without it, without encoding them again.

The names come from [OpenStreetMap](https://nominatim.org/), in the language of the app. Your coordinates are rounded to about 100 metres and sent there, one request per second; files that close to each other share one. The answers are kept on your computer, so each place is only looked up once. As long as the switch is off and the file name pattern has no `{place}`, processing files sends nothing. The Trip Lasso asks the same service for the name of the new folder. If the service cannot be reached, the files stay without a place.

### Review & control

- **Built‑in preview & evidence** — image and video preview (HEIC/HEIF via libheif, video frames via FFmpeg) plus a per‑file panel showing the resolved time, its confidence, and exactly which metadata tags produced it.
- **Excel‑style column filters** — click any column header to filter by text or a value list (e.g. show only videos, only files to review, or one date).
- **Columns your way** — drag a column edge for a fixed width, which survives a restart; all other columns stay automatic and share the space when the window grows. Double‑click the edge to make a column automatic again, right‑click the header to hide or show columns. Type, source, bucket and codec are hidden at first, and the place appears when you switch on writing it.
- **Previews in the table** — every row shows its picture or video frame. Switch them off (button beside the cards above the table, right‑click on the header, or `Settings > Misc`) for rows of one line, which fit twice as many files on the screen. In the same place, choose whether they are cropped to one shape or show **portrait and landscape** as they are.
- **Light or dark** — the design follows Windows when the app starts. The sun/moon button and `Settings > Misc` choose one of them for good.
- **Live status bar** — the current step with its progress, image and video counts with total sizes, and a **before → after** delta once files are processed, so you can see how much space you saved.
- **Process exactly what you want** — everything, images only, videos only, or just the selected rows; ideal for handling a single problem file.
- **Standalone JPG Fix** — lossless EXIF‑orientation rotation and EXIF‑thumbnail rebuild, separate from the normalize pipeline.
- **Missing‑EXIF review** and **Excel export** for a quick overview of files without a core capture date.
- **Log panel & log file** — toggle an in‑app log dock or open the full log; every apply run also writes its own run log.

## Apply modes

| Mode | What it does |
| --- | --- |
| **Full normalize** | Image conversion (HEIC/HEIF & PNG only if their toggles are on), video transcode, metadata normalization, and timestamp rename. |
| **Rename only** | Only rename when the timestamp is usable; preserve file contents, extension and filesystem times. |
| **Samsung cleanup only** | Remove Samsung trailer/cleanup metadata; preserve the filename, extension and filesystem times. Pictures from other brands stay as they are. |
| **Samsung + GPS cleanup** | Samsung cleanup plus GPS datetime cleanup for pictures from any brand; preserve the filename, extension and filesystem times. |

## Safety model

- **GPS repair.** Coordinates are written to a temporary copy in the same folder and verified within two metres before publication. Keep enough free space for the working copy and any requested backup.
- **External edits.** Apply, JPG Fix and GPS repair compare file identity, size and modification time just before replacement. Avoid editing originals during processing. These checks cannot prevent simultaneous writes.
- **Interrupted runs.** A cooperative Apply cancellation records completed changes and the remaining source paths in the run manifest. A forced process exit or power loss can still interrupt reporting.
- **Backups first.** Every run copies originals into `_VacationMediaProcessor_Backup/<run-id>/` before changing or replacing anything — unless you explicitly switch off **Back up originals first**.
- **Corrected times wait for you.** A corrected capture time is only written when you process the file, and the original is backed up like for any other change. Until then you can take it back.
- **No fabricated times.** Date‑only files are never renamed or stamped with a fake `00:00:00`; they're held for review, cleanup‑only.
- **Awake until it is done.** Windows does not go to standby while files are scanned, processed, moved or compared; the screen may still turn off. Closing the lid or choosing standby yourself still works.
- **One run at a time.** While a scan/apply/JPG‑Fix is running, opening a folder or starting another run is blocked, so a second run can never orphan the first (or its `ffmpeg`/`nconvert` processes).
- **Fixed run settings.** Each worker uses its own settings snapshot. Workflow controls are disabled during processing, so backup and quality choices cannot change halfway through a run.
- **No clobbering new targets.** Apply, backups, Trip Lasso and Pair Cleanup reject a destination that becomes occupied after planning. Cross-volume transfers finish a temporary copy before publishing it and removing the source.
- **Metadata writes use working copies.** Apply writes metadata to a temporary file even when conversion and backups are disabled. A failed or cancelled metadata write leaves the original in place; replacement happens only after the write succeeds.
- **Validate before replacement.** Images must decode completely and retain their display dimensions. Videos must retain their video/audio/subtitle stream counts and the length of every video and audio track (allowing frame rounding and audio padding), then pass a full video/audio decode check. Unverifiable durations or failed validation keep the original, even with backups disabled. Video validation adds a decoding pass, including for metadata-only video changes.
- **Safe to re‑run.** Files already normalized by this app are marked (a small VMP comment) and shown as **Done**, so re‑scanning a folder never re‑converts or re‑transcodes them — only idempotent cleanup is re‑applied.
- **Explicit confirmation.** Every apply/JPG‑Fix asks first and states whether backups will be created or skipped.
- **Optional filesystem dates.** Can set the real file access/modify (and, on Windows, creation) time to the resolved local capture time.
- **Full HD cap.** The cap fits landscape video into 1920×1080 and portrait video into 1080×1920 while preserving the aspect ratio (UI shows e.g. `4K -> FHD / CRF 25`).

## Settings

Persisted under `%LOCALAPPDATA%/VacationMediaProcessor/settings.json` (with a local `.vmp_settings/settings.json` fallback). The right panel includes subfolders, backups, JPEG quality, HEIC/HEIF‑to‑JPG and PNG‑to‑JPG toggles, **keep depth‑bearing HEICs / embed depth as GDepth**, JPG rotation/thumbnail rebuild, FHD/QHD/4K CRF and bucket thresholds, audio codec/bitrate (`copy` keeps the source track only when it is MP4‑safe, otherwise re‑encodes to AAC), Full‑HD downscale, an optional **30 fps cap for high‑frame‑rate videos**, apply mode, time tolerance, vacation date‑span warning, the **pattern for file names**, **millisecond collision naming** (`…155603.450ms.jpg` instead of `-2` when the shot has sub‑seconds; a file whose name is at most five seconds off keeps it instead), junk‑tag cleanup, filesystem‑date setting, stop‑on‑conflict, and Before/After EXIF JSON export. Everything else lives in `Settings > Open Settings …`: tool paths, diff‑tool templates, language, design, table font size, parallel workers and the map provider.

## External tools

The automatic pipeline calls these command‑line tools (paths configurable in the GUI):

- **ExifTool** — metadata scan & write. `Settings > Open Settings … > CMD Tools` looks for a newer version and can download it for this app only
- **FFmpeg** / **FFprobe** — video transcode & probing
- **NConvert** (XnConvert‑compatible CLI) — image conversion & JPG Fix

The settings dialog splits tools into **CMD Tools** (pipeline), **Difftools** (image/video/text diff templates using `$source`/`$target`), and **Standalone GUI Tools** (manual launchers for XnConvert, XnView MP, Shutter Encoder). Diff tools are backup‑aware: a media diff only appears when the original backup exists and the matching template is configured. A great pairing: [`video-compare`](https://github.com/pixop/video-compare) as the **video** diff and Beyond Compare as the **image** diff — then a single click on a processed file's size gives you an instant before/after.

### ExifTool updates

Once a week, the app compares the ExifTool you configured with the newest version on [exiftool.org](https://exiftool.org/) when it starts. If there is a newer one, it asks whether to download it; nothing is downloaded without your consent. You can turn the weekly check off in the question itself or in the settings, where a button looks for updates at any time.

The app downloads the official 64-bit package from SourceForge, where exiftool.org links to. That server is slow at times, so the download of about 11 MB takes from under a minute to several minutes. Before the new version is used, the app compares its SHA-256 checksum with the one on exiftool.org and starts it once. It takes effect when you save the dialog.

The versions live in `%LOCALAPPDATA%/VacationMediaProcessor/tools/exiftool/`; only this app uses them. An ExifTool installed elsewhere, or a path of your own, is never overwritten. The version used before stays available under **Back to the previous version**, older downloads are removed. ExifTool cannot start from a folder with characters outside the Windows code page (such as `Č` on a Western European system). In that case the app says so and keeps the current version.

## Outputs

New manifests omit the Mapy API key. Check older exports before sharing them and rotate any key you have shared. Manifests may still contain location data, file paths and other personal metadata. See the [changelog](CHANGELOG.md) for details.

- `_VacationMediaProcessor_Work/<run-id>/` — temporary conversion/transcode files
- `_VacationMediaProcessor_Backup/<run-id>/` — original backups (unless skipped)
- `_VacationMediaProcessor_PairCleanup/` — duplicates cleared from the Pair Cleanup tool (moved here, never hard‑deleted)
- `_VacationMediaProcessor_Manifest/<run-id>.json` — run settings, plans, and report
- `_VacationMediaProcessor_Manifest/<run-id>_before.json` / `_after.json` — optional comparable EXIF snapshots (same stable keys, ideal for left/right diffing)
- `_VacationMediaProcessor_Temp/` — temporary EXIF JSON for ad‑hoc text diffs
- `vmp_preview.xlsx` — optional Excel review export

## Performance

All files appear in the table right away, and the rows fill as their metadata arrives. The table only renders visible rows, so folders with more than 10,000 files stay responsive. Previews are decoded only for the rows on the screen and pause while files are being written. The toolbar Scan button rescans all open folders.

Apply runs use a two‑phase schedule: image plans first with bounded thread parallelism (`images.parallel_workers`), then videos strictly serial (stable ETA/progress). ExifTool reads run in configurable batches: `Settings > Misc` sets the files per batch and the number of parallel ExifTool processes (default 4; the reads are limited by the CPU, so more cores allow more). Also, image conversion, preview decoding, and Lasso thumbnails each have their own worker‑count setting. FFprobe results are cached per file, and workflow‑setting changes refresh only the affected table columns.

## Code layout

Qt-free core (`core/`, `timestamps/`, `metadata/`, `gps/`, `tools/`, `pipeline/`, planners) strictly separated from the PyQt6 GUI (`gui/common`, `gui/main`, `gui/lasso`, `gui/gps`, `gui/pairs`, `gui/settings`). The full module map and design notes live in [docs/architecture.md](docs/architecture.md).

## Tests

```powershell
python -m unittest
```

To check the app against your own pictures, put them into a folder below `temp_samples/` (ignored by Git) and describe the expected results in an `expected.toml`. `tests/test_real_samples.py` explains the format and compares names, time zones, positions, sizes, color profiles and camera tags.

Before a release, check that every kind of processing still gives the approved result for real files from phones and cameras:

```powershell
python -m tests.acceptance
```

This processes copies of all samples in 15 ways: the default settings, a second run, smaller files, HEIC kept, corrected clocks, the cleanup modes, JPG Fix and so on. For each file it compares name, dates, position, look, size, color profile and lost tags with `approved.json` in the folder of the samples, lists every difference and ends with exit code 1 if there is one. `--workflow` and `--sample` choose a part, for example `--workflow "standard*" --sample "gopro/*"`. To add a collection, put an empty `approved.json` next to its files.

It also hides the position of every file in turn and compares the suggestion of the GPS repair with the truth. No suggestion that counts as safe may be more than 200 metres off. Run this part before changing a rule or limit, also with folders of your own; nothing in them is changed:

```powershell
python -m tests.acceptance positions --folder "D:\Pictures\Summer"
```

If a difference is intended, review `latest.md` and approve it with `python -m tests.acceptance approve --by "name"`.

## Releases

What is new in each version stands in the [changelog](CHANGELOG.md) and on the [releases page](https://github.com/bjspi/VacationMediaProcessor/releases). To publish a version, describe it in a section `## <version> · <date>` of the changelog, set the version in `pyproject.toml` and push the tag `v<version>`. The build tests the app and uses that section as the text of the release; it stops if the section is missing.
