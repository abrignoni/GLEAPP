<img src="images/gleapp-logo.png" alt="GLEAPP logo" width="128">

# GLEAPP Manual

**GLEAPP**: Graphics · Logs · Examination · Automated Processing · Parsing.
A fully offline image and video triage tool for digital forensic examiners. It
ingests media, hashes and de-duplicates it, decodes formats a browser can't,
screens for faces and skin tone, matches against known-hash lists, and gives you
a fast keyboard-driven review gallery with a locked Project VIC category scheme.

> **GLEAPP ships no hash database of illegal content and performs no content
> classification.** Face detection and skin-tone ratio are investigative signals
> only. Every category decision is the examiner's.

This manual is also available in the app: **☰ Menu → Help → Manual** in a case,
**Help / Manual** on the launcher, or press `?`.
(The in-app copy is `gleapp/web/static/help.html`; keep the two in sync.)

---

## 1. Getting started

With no case open, GLEAPP shows the **launcher**.

When GLEAPP opens, a short intro video plays over the launcher. Close it with
**Close**, `Esc` or a click outside it; tick **Don't show this at startup** to stop it
opening again. **Watch intro** in the launcher's **☰ Menu** (or under *Help* in a
case's **☰ Menu**) plays it again and lets you turn it back on. The choice is kept in
your user settings, not in any case.

- **Recent cases**: click to reopen. Only cases that contain files are listed,
  each with its live file count.
- **Open existing case**: point at a folder containing `case.gleapp`, or at the
  file itself.
- **New case**: enter a name, folder (created if missing) and examiner name,
  then add one or more sources under *Evidence to ingest* by pasting a path and
  clicking **Add**, or with the browse buttons. All sources ingest into the one
  case.
  - **Browse to folder…**: scanned recursively for media.
  - **Browse to file…** accepts:
    - **Extraction archive**: `.zip`, or `.tar` plain or compressed (`.gz`,
      `.bz2`, `.xz`). Media is read in place unless you tick *Copy media out of
      extraction archives*. A compressed tar is always copied out.
    - **Disk image**: an `.E01`, `.s01` or `.Ex01` with its segments beside it, an
      `.aff` (for an AFD folder, any `.aff` in it), an `.afm` with its raw files, an
      `.aff4`, an Apple `.dmg` (with any `.dmgpart` files beside it), `.sparseimage`
      or `.sparsebundle` folder, a virtual machine disk (`.vhd`, `.vhdx`, `.vmdk`,
      `.qcow2`, with any parent or extent files beside it), or a raw image (one
      `.img`/`.dd`, or any segment of a split set such as `.001`, `.002`). Raw
      images are identified by content, not extension. A split set with a
      missing segment is refused and the gap is named, and so is one whose segments
      before the last are not one size (a segment cut short puts every byte after it
      at the wrong offset); join such a set into one file if it is whole as it is.
      - An encrypted Apple disk image or sparse bundle (AES-128 or AES-256, as
        `hdiutil` writes them), an AFF encrypted with a passphrase, or an E01,
        SMART or raw set FTK Imager encrypted with AD encryption (point at its
        first file, or at any numbered file of a raw set), is read with its
        password. One sealed to a certificate instead opens with that
        certificate's RSA private key: give the path of the key file,
        unencrypted, as PEM or DER. A BitLocker volume inside an image opens with
        its password, its recovery password or its startup key (`.BEK` file), and
        an APFS volume macOS encrypted in software (an external drive, or a Mac
        without a T2 chip or Apple silicon) with its password or personal recovery
        key, the prompt showing the passphrase hint the volume stores, and a LUKS
        container (Linux disk encryption) with its passphrase; one you leave locked
        is not walked and is named in the Source panel. When
        you click **Create case & ingest**, GLEAPP asks for what is missing, in a
        password field or a key file field, and asks again if it does not open the
        image. What you give is held in memory until GLEAPP is closed and is never
        written into the case, your settings, a log or a report. In a later
        session the Source banner shows the image as locked with an **Unlock…**
        button. Until it is unlocked, a case that reads the image in place keeps
        its thumbnails, hashes and categories, and full-size viewing and export
        wait for it.
      - Filesystems are walked file by file, so each file keeps the name, path
        and dates the filesystem recorded. Supported: ext2/3/4, F2FS, FAT32,
        FAT16, FAT12, exFAT, NTFS, HFS+, HFSX, APFS, QNX4, QNX EFS, QNX ETFS, QNX IFS,
        SquashFS, JFFS2, UBI, UBIFS, YAFFS1, YAFFS2, XFS (v4 and v5), Btrfs and
        ReFS 3.x up to 3.14. Unreadable volumes are named in the Source panel.
        XFS, Btrfs and ReFS come with qnxprobe 1.68. qnxprobe's own tests read
        them against volumes the native tools wrote: XFS made by `mkfs.xfs` 6.18,
        Btrfs by btrfs-progs 6.17.1 (no compression, zlib, zstd and LZO; zstd needs
        Python 3.14 or later), and a ReFS 3.14 Dev Drive Windows 11 wrote, plus the
        forefst sample volumes. GLEAPP's own ingest of those fixtures, measured
        2026-10-16: the five XFS volumes (5,319, 4,920, 116, 525 and 525 files) and
        seven Btrfs volumes of 572 files each, one converted from ext4 (3) and one
        live volume (17) registered every file with the SHA-256 the fixture
        records. The ReFS volume registered 2,547 files: 2,540 hash to the SHA-256
        Windows recorded, and 7 were not compared: 4 Windows listed whose content
        the fixture does not ship (big/frag_a.bin, big/frag_b.bin,
        big/large_48MiB.bin, sparse/punched.bin), and 3 in System Volume
        Information that Windows' own listing leaves out. An older ReFS (1.x, 2.x), or one
        past 3.14, is named and not listed, and ReFS data in a container marked
        compressed is refused. When such a volume is read with nothing listed, or
        the reader has more to say (one device of a multi-device Btrfs, a log not
        replayed, damage met), the Source panel says so in the reader's words.
      - Deleted-media recovery is separate (§16). Tick *Recover media
        (filesystem records and carving)* to run it during ingest, or run it
        later from the Source panel.
      - **RAID member images** (one image per disk of a Linux md array, or of an
        LVM2 volume group spread over several disks) are one source. Pick them
        together in **Browse to file…**, or pick one: GLEAPP looks in its folder
        for the other members by what each file records about itself (the md array
        uuid, or the volume group and physical volume ids), never by name, and when
        it finds any it lists them, and every other file it looked at with why it
        was not used, and asks: **Use them** (the default), **Only the file I
        picked**, or **Cancel**. Nothing is looked for, and nothing is asked, for an
        image that holds every member of its arrays and volume groups (an ordinary
        disk, or a one-disk LVM2 install). What was done is recorded in the case and
        shown in the Source panel and the LAVA report: the members found and used,
        your choice to read the image alone, or that none was found. Two paths that
        open the same disk (the same file twice, a link to it, or two segments of one
        split or E01 set) are read once, and the case says which. Logical evidence
        (L01, Lx01, AD1) or a file that is not a disk image among them is refused before
        anything is read. A password, recovery password or passphrase is tried on
        the BitLocker, APFS and LUKS volumes inside each member and inside each array
        too. Each member
        is read as it would be on its own, and each array or volume group assembled
        from them is walked as a volume of its own, named as qnxprobe names it
        (`md_<name>_<uuid>`, `lvm_<group>_<volume>`). A RAID1 array whose data
        starts at the first byte of its members (metadata 0.90 or 1.0) is read from
        its first member, as that member's own volume; the other members are listed
        as copies of it and not walked again. Two files that may be byte copies of
        one disk (the same size and the same first and last 1 MiB) are both read,
        with a warning. Where each member and each array lies is recorded when the
        set is ingested, and every later session reads each file from that place:
        if a part cannot be produced in a session (an encrypted volume inside a
        member left locked, an array no longer assembled), the files in it fail with
        why, keep the hashes they were given, and no other file moves. A RAID4/5 array missing one
        member, or a RAID6 array missing two, is rebuilt from parity when it was
        stopped clean; an array that cannot be read is named in the Source panel
        with why. The case records every member, and which were found rather than
        picked; **Relink…** takes one member's new place when the others sit beside
        it under the same names, or each member's. From the command line, give
        several images to `gleapp ingest` for one source, or one image to have the
        others found and listed (`--no-find-members` reads it alone). After the
        Sources list it prints what was assembled, as qnxprobe and DLEAPP do: each
        array and its roles, a role missing and rebuilt from parity, and a member
        left out and why.
      - One image whose own partitions hold two or more members of an md array (a
        disk carved into partitions that were raided together) is read the same way,
        as a set of that one image: the array is assembled from its partitions, as
        qnxprobe does, walked as a volume of its own (`md_<name>_<uuid>`), and its
        place recorded like a set's. The partitions it was assembled from are not
        walked on their own. A passphrase given is tried on a LUKS container inside
        that array too. A source a GLEAPP before this one already registered files
        from keeps being read as it was. An image holding one member of an array
        whose other members are on other disks is not read as an array on its own.
      - A disk of a DDF or Intel IMSM (RST) array, read alone, is walked only when
        its metadata records a mirror (RAID1) in its normal state; on any other its
        partitions and volumes are listed as RAID members with the level and are not
        walked, because one disk of such an array does not hold the whole of its data.
      - A case holding such a set should not be opened with a GLEAPP older than
        the one that made it. Cases carry no version an older release checks, so an
        older GLEAPP opens it, reads every file after the set's first part from the
        wrong place, and a forced processing pass there writes errors over those
        files' records.
    - **JSON**: a GLEAPP job spec or a **Project VIC 2.0 (US)** JSON, detected
      automatically. The VIC media folder is resolved next to the file.
      MediaID, category, original path, MIME and victim-offender flags are
      imported. See §3 for how duplicate entries are handled.
    - **C4All index**: a C4All `C4P Index.xml` (pictures) or `C4M Index.xml`
      (movies), detected automatically. Each entry's file is opened in place
      from the folders beside the index (`DVD01(...)` and so on), with its MD5,
      SHA-1, size, times and original path; a category other than 0 is kept as
      the same code. Pick both indexes together to add both. Entries whose file
      is not there are registered with *file not found on disk*.

**Ingest options** (under **Processing options**, collapsed until you click it):

- *Face / skin tone pre-processing*: on by default, and can be run later.
- *Video preview key frames*: default 6. A video that stores fewer shows fewer (section 13).
- *Files processed at once*: by default the machine's number of logical processors, at
  most 16. The form shows how many the machine has, and the slider goes up to that
  number (at most 32). Lowering it leaves more of the processor free while a case
  processes, and takes longer.
- *Copy media out of extraction/acquisition into the case*: off keeps the case small but the
  archive must stay in place. On makes the case self-contained.
- *Expand archives found inside the sources*: off by default. Opens each `.zip`,
  `.7z`, `.tar` or `.gz` found inside a source and registers the images and
  videos in it. Leave it off for a full file-system extraction that holds many
  compressed files, and open them later with **Expand archives** in the sidebar
  (§16). The **+ Add evidence** dialog has the same box.
- *Extract media from documents (PDF, HTML, MHTML, web archive)*: off by
  default. Opens each PDF, web page, MHTML and Safari web archive in the sources
  and registers the images and videos inside it (§13). Off, those documents are
  not kept. Run it later with **Extract media from documents** in the sidebar
  (§16). The **+ Add evidence** dialog has the same box.
- *Recover media*: disk images only, off by default (§16).
- *Read Content Credentials (C2PA)*: off by default. After processing, reads
  what each picture and video declares about its provenance (§8, Content
  Credentials). Off, nothing is read; read them later from the sidebar. The
  **+ Add evidence** dialog has the same box.
- *Enable hash stash matching*: on by default. Turn it off for a case that
  isn't CSAM / Project VIC related, so an old stashed hit can't re-flag
  unrelated media. You can change it later from the *Known hashes* section
  (§12).
- *Start with my saved categories* / *Start with my saved flags*: shown only
  once you have saved some with **Save as my set…** (§7). Each adds that part
  of your saved set to the new case. Both start unticked;
  you choose each time.

Click **Create case & ingest**.

The gallery opens as soon as files are registered, and a progress bar along the
bottom shows the count and stage. Thumbnails fill in as files are processed, and
you can review, categorize and flag finished files meanwhile. Duplicate
stacking, known-hash matching and clustering run last, so those filters settle
just after the final thumbnail. The bar clears when processing finishes, and
closing the case is blocked until then.

## 2. The case

One case is one folder. Inside it:

| Path | Contents |
|---|---|
| `case.gleapp` | the SQLite database: everything GLEAPP learns lives here, so runs are resumable |
| `thumbs/` | gallery thumbnails and video key frames |
| `views/` | full-size JPEGs transcoded from formats the browser can't show (HEIC, TIFF, KTX, ...) |
| `cache/` | on-demand copies for the viewer (bounded, oldest evicted) |
| `tmp/` | on-demand copies for processing, removed after use |
| `staged/` | archive members copied into the case, when *Copy media out of extraction/acquisition into the case* is on |
| `extracted/` | media unpacked from container files: archives (`.zip` / `.tar` / `.gz`) found in a source, Snapchat `LZC` bundles, and videos joined from ExoPlayer caches |
| `reports/` | exported reports: CSV/JSON, MD5 lists, KMZ, Project VIC exports, LAVA projects |
| `backups/` | timestamped snapshot copies of `case.gleapp` |

Switch cases with **⇤ Close case** (snapshots first, then returns to the
launcher). The original evidence is never modified: GLEAPP only reads it. Case
data is written inside the case folder. Your settings, the shared hash store,
your hash stash and imported basemaps live in your user data folders instead
(§18).

**Command line.** A command that works on a case takes the case folder as
`-c <case folder>`, written before the subcommand: `gleapp -c <case folder>
process --force`. Without `-c`, GLEAPP looks for a folder named `case` in the
current directory. The `maps` commands, `hashset --global` and `stash` (except
`stash --add`) do not use a case.

An encrypted image (an Apple disk image, an encrypted AFF, or an FTK Imager
AD-encrypted set) takes its password from `--password-file <file>`
(the first line of the file) or `--password-env <variable>` (the name of an
environment variable holding it), both written before the subcommand like `-c`.
Either can be given more than once when a case holds several encrypted images;
each password is tried on each image, on each BitLocker volume inside one as a
password and as a recovery password, and on each encrypted APFS volume inside one as a
password and as a personal recovery key, and on each LUKS container inside one as a
passphrase. An image sealed to a certificate takes the
certificate's private key with `--private-key <file>`, and a BitLocker volume its
startup key with `--bitlocker-key <file>`; both can be repeated. With none of
these, GLEAPP asks at the terminal, and without a terminal it stops and says which
option to use, except for a BitLocker, APFS or LUKS volume: that one is left locked, named
in a warning (with an APFS volume's passphrase hint) and not walked, and the rest of the
image is read. The warning names the option that takes what opens the volume only when
nothing was given; when something was given and did not open it, the reader's reason
stands alone. A LUKS container no passphrase can be tried on (without the pycryptodome
package, for example) is named in a warning with the reader's reason when a passphrase
was given, since it was not tried there. What you give is held
for that one command, so `process`, `report`, `source stage` and `source carve`
need it again. A password is never taken on the command line itself, where other
users of the machine and the shell history could read it.

## 3. The review gallery

| Pane | What it is |
|---|---|
| **Left** | Filter sidebar |
| **Center** | Gallery or details list (**▦ Gallery / ☰ List** toggle in the control bar) |
| **Right** | Details pane (toggle with `I` or the button; state is remembered) |

The control bar also holds Columns (list view), Sort, thumbnails per page, Tile
size, the **Timezone** selector and the shortcut legend.

### Details list view

**☰ List** shows one row per file with a column for every stored detail, for
triage by metadata rather than by eye. It **always shows every row**: exact and
visual duplicates are never collapsed, so a photo that is both a loose file and
a member of a nested archive appears twice. **Collapse duplicates** is disabled
here.

**Column filters.** Type in the box under a header. Filters run server-side
across the whole result set, not just the visible page.

| Column | What you type | Examples |
|---|---|---|
| **Text** | Case-insensitive substring. `none` = blank, `set` = non-blank. **Name** and **File path** match what's shown, including the fallback (on-disk name / path) when a file has no original name or VIC path. | `dcim`, `none` |
| **Numbers** | Equals, comparison or range. `none` / `set` also work. | `500`, `>=500`, `<500`, `100-500`, `100 .. 500` |
| **Size** | A bare number is **kilobytes**, meaning "that size or larger" (the column never shows raw bytes). Add a unit otherwise. | `>1mb`, `100kb-2mb`, `500b`, `2gb` |
| **Skin ratio** | A bare number is a **percent**, meaning "that or higher". Ranges work. | `30` (≥ 30%), `10-50` |
| **Duration** | `m:ss` or bare seconds. A bare value means "that long or longer". | `0:30`, `>1:00`, `1:00-5:00` |
| **GPS lat / lon** | A bare number is a partial match. Comparisons, ranges and `set` / `none` also work. | `45` (finds `45.4215` and `-45...`), `>40`, `-80 .. -70` |
| **Dates** (FS created, FS written, FS accessed, Ingested) | Two **calendar pickers**, *from* and *to*; fill either or both. Day boundaries follow the **Timezone** you selected, so ranges match the dates you see. | |
| **Captured (EXIF)** | Stored as text; filter as a substring. | `2024-06` |
| **Type, Source, Category, Hash kind** | Pick from a dropdown. | |

**Other list controls**

| Control | What it does |
|---|---|
| **Sort** | Click a header; click again to reverse. An arrow marks the active column. |
| **Resize** | Drag a header's right border. Clipped values show an ellipsis; hover for the full text. Double-click the border to reset that column. |
| **Columns ▾** | Choose visible columns. **All** / **Defaults** presets, and **Reset widths**. |
| **Clear column filters** | Toolbar button (shows the active count). Removes every column filter, keeps sort and columns. The sidebar's **Clear** clears these too, plus the sidebar filters. |

### Paths

- **File path:** the original path recorded in the Project VIC JSON
  (`MediaFiles.FilePath`), where the file lived on the source device. A
  folder-ingest case (no VIC data) falls back to the on-disk path.
- **File path (working copy):** where GLEAPP resolved the file on your machine.
  Add it from **Columns ▾**.
- **Duplicate VIC entries:** exporters store one copy per distinct MD5, so
  several Media entries can name one file. They become one row with the first
  entry's device path, and the others are listed under *Also under*. The
  reported count is entries, so it can exceed the row count. The Source panel's
  import line shows both.

### Dates

Four distinct kinds. Do not conflate them.

| Column | Meaning |
|---|---|
| **Captured (EXIF)** | When the media says it was taken: EXIF `DateTimeOriginal` / embedded metadata **only**. Blank if none. |
| **FS created** | Filesystem creation time: `os.stat` on a folder scan, `MediaFiles.Created` on a VIC import, the NTFS record for a file walked or recovered from an E01. |
| **FS written** | Last modified: `os.stat` mtime, VIC `MediaFiles.Written`, or the NTFS record for an E01 file. |
| **FS accessed** | Last access: `os.stat` atime, VIC `MediaFiles.Accessed`, or the NTFS record for an E01 file. |

- **Never a capture time:** a filesystem timestamp is never used to fill
  "Captured". All four appear in the details pane, list view and reports, under
  the same names.
- **FAT32 / exFAT in an E01:** these store a wall clock with no zone, so the
  three FS times stay blank and appear as **Recorded (as stored, no zone)**
  instead. That applies in the list view, HTML report, CSV (`recorded_times`)
  and LAVA tables. See §16.
- **A zip member with only a DOS date:** a DOS date carries no zone (writers
  usually store their own local clock, and the zip does not say which), so FS
  written stays blank and the date appears as **Recorded (as stored, no zone)**.
  A member that carries the zip's extended timestamp, which is UTC, keeps it in
  FS written. The source record counts which of the two each member of the zip
  had; members of a zip found inside a source are not counted there.
- **VIC exports vary:** one wrote created, written and accessed on most
  entries; another wrote written on some, created on almost none and accessed
  on none. GLEAPP reads every timestamp written (`...Z` and `...-05:00` forms),
  so a sparse column on a VIC case is the export, not a failed parse.

### Timezone

- **Stored as UTC:** filesystem and ingest times.
- **Timezone selector:** choose common zones, your device's zone, or any IANA name
  via *Other...*. Daylight saving is applied automatically.
- **Saved** per case and as the default for new cases, and stamped into the
  report header.
- **Never applied to Captured (EXIF):** those are the camera's local wall-clock
  time, always shown as recorded.

### Header

**☰ Menu** groups the case tools:

| Group | Items |
|---|---|
| **Case** | ⚙ Categories, ⚙ Flags, Snapshots, Export Project VIC (VIC cases only) |
| **Reference** | Maps, Hash stash, Reference data (NSRL), Project VIC hash sets |
| **Help** | Manual, Processing history |

Beside the menu:

| Button | What it does |
|---|---|
| **+ Add evidence…** | Ingests another folder, extraction archive, disk image (E01 or raw), Project VIC / job JSON or C4All index XML into this case. An archive or image whose name the case already uses for a different one is added with a number, `Export (2).zip`, and Processing history says so. A raw image that was moved, or has a new modified time, has to be relinked (**Relink…** in the banner about a missing or changed source) and not added again: it carries no hash to show it is the same one, so adding it again makes a second source and lists its files twice. The same goes for an acquisition whose tool recorded no hash. |
| **⇤ Close case** | Snapshots first. |
| **Details pane**, **Export report** | Toggle the pane; open the export dialog. |
| **↻ Refresh** | Re-runs the current filter, so files that no longer match (e.g. ones you just categorized) drop out. |
| **🔔** | Lists recent report exports. |

### Processing history

**☰ Menu → Help.** The case processing log, newest first: every ingest,
process, screening, hash-set match, carve and examiner edit. It is the same
audit log written into the LAVA export.

- A **process** run lists each stage (media processing, known-hash match, exact
  stacking, visual stacking, near-duplicate clustering) with ✓ or ✗, so a
  failed stage doesn't hide the ones that worked.
- **Show** narrows the list to runs, examiner edits, or runs with a failed
  stage.

## 4. Tiles & badges

Each tile shows the thumbnail, the file **name**, a colored bar with its
category name (gray "Uncategorized" if none), and small badges. The name shown
is the **original file name** where it is known (e.g. from a Project VIC import,
where files are stored on disk under their MD5); hover the tile for the full
name. The same rule applies in the list view's **Name** column and in the
report; the stored (MD5) name is still available as the **Stored name** column
/ report field.

The file name and the category color bar sit **below** the thumbnail, not on
top of it, so they never hide part of the picture. The thumbnail always shows
the *whole* image, never cropped, which matters when text is burned into the
top or bottom of a screenshot or Snap. The small corner badges (hash hit,
faces, GPS, stack count, selection tick) still sit over the image corners; the
full-size viewer shows the complete image with nothing over it.

| Badge | Meaning |
|---|---|
| `VIC` (orange) | matched a **Project VIC hash set** (hover for the set name and category) |
| `HASH` (blue) | matched an imported hash set that is not Project VIC, known-good or your stash (kind *known* or *other*) |
| `NSRL` (green) | matched a *known-good* set (badge = the set name's first word, uppercased, cut to 6 characters); auto-categorized **Non-pertinent** if uncategorized |
| `STASH` (purple) | matched your **local hash stash**: you previously put this file in a notable category (1-3 in the US) in another case of the same region |
| `VIC INSIDE` | the word **INSIDE** on a VIC, HASH, NSRL or STASH badge: the hit is of the file inside a property list, not of the listed file (section 11) |
| `ERR` (red) | processing error and no thumbnail: the file could not be decoded (open details for the reason) |
| `N 👤` (teal) | face count from screening |
| `📍` | has GPS coordinates |
| `AI` (pink) | **AI declared**: a digital source type the file states names generative AI, in its C2PA manifest, an ingredient's manifest or its XMP (§8, Content Credentials). A declaration, not a finding, and not verified. Shown only once the file has been read |
| `CR` (slate) | the file holds a **C2PA manifest store** (Content Credentials). Not verified: a signer is as stated. Shown only once the file has been read |
| `≈ N` (blue) | in a **visual stack** of N: same picture re-encoded/resized (blue offset shadow) |
| `⬚ N` (black) | in an **exact stack** of N: byte-identical copies (gray offset shadow) |
| `✓` | selected |

A file can be in both kinds of stack. Both badges then show side by side in the
tile's lower-right corner (`≈ N` first, then `⬚ N`), and the offset shadow shows
the visual stack.

Video tiles show a duration label; hover and move left-to-right to **scrub**
key frames. Single-click selects; double-click opens the **full-size viewer**;
right-click for a context menu.

In the full-size viewer, **Lighten dark areas** (top-left) applies an
adjustable shadow lift so you can check content in badly underexposed photos.
It is a **view-only display filter**: the file, its thumbnail and its hashes
are never changed, and nothing is stored except the on/off + strength setting,
remembered per browser. Exported reports show the original image, not the
lightened view.

**Blur media** (button in the bar above the gallery, or the `B` key) blurs every
image and video on screen: gallery tiles, list-view thumbnails, the details
pane, the full-size viewer and map pop-ups. Hover one to see it unblurred. Useful
when working with already-categorized material, e.g. finding similar media. It
is **display only**: files, thumbnails, the case and exported reports are not
changed (reports have their own blur setting in the Export dialog). The on/off
setting is remembered per browser.

**Grayscale** (button beside Blur media, or the `G` key) shows the same media
without color, to make it less vivid to look at over a long review. Unlike blur it
stays on when you hover a file, so turn it off when color matters (clothing, a
vehicle, a scene). It works together with Blur media and with the viewer's
"Lighten dark areas". It is **display only** in the same way, and the on/off
setting is remembered per browser (reports have their own grayscale setting in
the Export dialog).

## 5. Selecting files

| Action | Effect |
|---|---|
| Click | select just this file |
| `Ctrl`/`⌘` + click | add/remove one file |
| `Shift` + click | select the range from the anchor (replaces the range; anchor stays). `Ctrl`+`Shift`+click adds a range. |
| `A` | select every file on the page |
| `←` `→` | move the selection (turns the page at the edge) |

The bottom selection bar (category buttons, Clear category, Export MD5s,
Deselect) appears when anything is selected. Any category action applies to
the whole selection.

## 6. The details pane

Toggle with `I`. Click a tile and the pane fills in, top to bottom:

| Area | What's there |
|---|---|
| **Preview** | Thumbnail with **View full size**. For a video, a key-frame filmstrip (click a frame to open the viewer at that time). For a file with GPS, an offline map (§19) with **⤢ Full size**. |
| **Title** | Original name, path, and any processing error. |
| **Category and flags** | The current category, and the file's flags (**+ flag** to add, × to remove). |
| **Actions** | **Find similar**, **Hex view**. |
| **Metadata** | The table below. |
| **Notes** | A box that autosaves as you type. |
| **Copies** | Filmstrips of exact copies and visually similar files (click one to jump to it), with **Show all copies** and **Show only this group** to filter the gallery to that group. |

### Metadata table

A field appears only when the file has a value for it.

| Group | Fields |
|---|---|
| **Identity** | Source, Type, Original name, File path, Also under, App cache, Property list, Stored at, MIME |
| **File** | Size, Dimensions, Duration, Camera |
| **Dates** | Captured (EXIF, camera local), FS created, FS written, FS accessed, Recorded (as stored, no zone). See §3. |
| **Project VIC** | MediaID, record MediaID, series, tags, flags. **VIC Exif, as recorded** opens a collapsed list of the Exif the VIC record carries, shown as text. It is not the file's own metadata. |
| **Screening** | Faces, Skin ratio |
| **Matches** | Matched in (which hash sources flagged it), Exact copies, Visually similar, Similar-group, Error |
| **Location** | GPS, with a **Copy** button. For a photo it comes from EXIF (degrees/minutes/seconds, degrees and decimal minutes, or decimal degrees), or from XMP when EXIF has none; for a video, from its QuickTime metadata (UserData GPSCoordinates, or the iPhone location key). A video's **Captured** comes from the iPhone creation date, the device's local time. A case processed before this version picks them up when it is processed again (`gleapp process --force <case>`, which redoes every file) or ingested into a new case. |
| **Hashes** | MD5, SHA-1, SHA-256, pHash |
| **Content Credentials** | A collapsed section under the table, for pictures and videos: what the file declares about its provenance, as the Content Credentials read kept it (§8). The status (*C2PA manifest*, *XMP source type only*, *None found*, *Not settled* or *Not read*) and *AI declared*, then each manifest in the store, the active one last, with its claim generator, stated signer and issuer, time-stamp, actions, digital source types and ingredients, and each XMP statement. Nothing is read from here and nothing is verified. Whether it was left open is remembered. |
| **Metadata (ExifTool)** | A collapsed section under the table with every field ExifTool reads from the file. Inside: a **Filter fields** box, which searches every field by name or value and tags each match with its tab; a **Key** tab, first, with the fields examiners usually want in plain words (camera, lens, taken with its time offset, software, serial number, GPS, altitude, artist, copyright), as stored in the file; then one tab per category the file has (EXIF, GPS, Maker, XMP, IPTC, Video, Calc, File, Other), the same categories as the HTML export's ExifTool option. Hover a field for ExifTool's group and a tab for what it holds. **Calc** holds values ExifTool *calculates* from other fields (its Composite group): they are not stored in the file, so cite the stored field they come from. Dates are shown as the file writes them, not converted to the display time zone. The last tab used is remembered. Read the first time the section is opened and kept in the case. ExifTool only reads; fields about the examiner's copy (its name, folder, permissions) are left out. Needs ExifTool, which the published releases do not include: see [Installing ExifTool](#installing-exiftool). |

### Installing ExifTool

The published GLEAPP releases do not include ExifTool, so the **Metadata (ExifTool)** section and the HTML export's ExifTool option need it installed separately. GLEAPP only reads with it and never writes to a file. It looks for ExifTool in this order:

1. the file named by the `GLEAPP_EXIFTOOL` environment variable;
2. a copy carried inside the build (only a build made with `GLEAPP_EXIFTOOL_DIR` set has one);
3. `exiftool` on `PATH`.

On Windows:

1. Download the Windows 64-bit package from [exiftool.org](https://exiftool.org) and unzip it.
2. Rename `exiftool(-k).exe` to `exiftool.exe`. Keep the `exiftool_files` folder beside it: ExifTool does not run without it.
3. Either add that folder to your `Path` (Edit environment variables for your account), or point GLEAPP at the program itself:

   ```powershell
   setx GLEAPP_EXIFTOOL "C:\Tools\exiftool\exiftool.exe"
   ```

4. Close GLEAPP and start it again, so it sees the change, then open the section again.

On macOS and Linux, install `exiftool` with your package manager (for example `brew install exiftool`, or `apt install libimage-exiftool-perl`) so it is on `PATH`, or set `GLEAPP_EXIFTOOL` to its full path.

### Hex view

- Open it with `H`, right-click → Hex view, or the pane's **Hex view** button.
- It shows a scrolling offset / hex / ASCII dump of the raw file. It works on
  any file.
- Page through it, or jump to an offset (decimal, or `0x`-prefixed hex).

## 7. Categories: the mandatory regional scheme

Every case is seeded with its region's locked category scheme (see *Regions*
below). In a US case that is **codes 0-5**, the Project VIC 2.0 (US) category
scheme, described here. They are **locked**: cannot be renamed, recolored, reordered, hidden or
deleted (they show read-only with a 🔒 in the ⚙ Categories editor). Number keys
match the codes: `0` applies Non-pertinent, `1`-`4` apply codes 1-4, and `5`
clears a category back to Uncategorized.

| Code | Name | What it is for |
|---|---|---|
| **0** | Non-pertinent | Not notable. **An NSRL known-good hash hit auto-categorizes an uncategorized file here.** |
| **1** | CAM (Child Abuse Material) | Depicts a real prepubescent child, or a minor not obviously past puberty, engaged in a sexual act; the lascivious exhibition of the genitals or pubic area; or sadistic/masochistic abuse of a minor. The most serious category: illegal contraband. Notable / evidential. |
| **2** | Child Exploitative / Age Difficult | A sexualized depiction of a minor below the Category 1 threshold (non-penetrative sexual posing, sexualized "child erotica", a pubescent minor), or a person whose age is genuinely difficult to determine and could be a minor. Notable. |
| **3** | CGI / Animation (Child Exploitative) | Computer-generated imagery, drawings, cartoons, anime or rendered art depicting Category 1 or 2 content. Not a real child, still exploitative material. Notable. |
| **4** | Comparison Images (Non-pertinent) | Images kept for comparison or identification: known-series reference images, images used to identify a victim, location or offender, that are themselves non-pertinent to the primary offense. Also for non-pertinent images an examiner wants specifically flagged. Not notable. |
| **5** | Uncategorized | Not yet reviewed, no decision made. The default and the backlog you work down. Filter to it and categorize each file; the cursor advances to the next automatically, and ↻ Refresh clears the done ones. |

### Regions: other countries' category schemes

The table above is the **United States** (Project VIC) scheme. Other countries
and agencies categorize differently, and GLEAPP carries their locked schemes
too: Australia, Austria, Canada (English and French), Denmark, Estonia,
Europol, France, Ireland, the Netherlands, Norway, Romania, South Korea,
Sweden, Switzerland and the United Kingdom.

- **First launch asks.** The launcher asks for your region before the first
  case is made, and shows each region's categories, codes and keys so you can
  check them. Change it later from the launcher's **☰ Menu → Category region**,
  or with `gleapp region <ID>` (`gleapp region` alone lists the IDs).
- **It applies to new cases.** Every case is seeded with the region chosen when
  it was created and keeps it, because the codes stored on its files mean
  something only under that scheme. A case created before regions existed is a
  US case. A case whose region differs from the app's current one says so in
  its header.
- **Each region keeps its own codes and keys.** In a UK case, for example,
  `0` is Uncategorised and `1` to `9` are SC Category A through Supports
  Identification, so your own categories start at code 10. Number keys follow
  the region's own shortcuts; your categories take the digits it leaves free,
  and a preset whose region gives it a letter key (Denmark) has no key in
  GLEAPP.
- **Known-good (NSRL) hits** auto-categorize a file only where the region's
  scheme has a non-pertinent category: the US and South Korea (code 0) and
  Europol (code 3, NON PERTINENT). Elsewhere the file keeps its known-good
  badge and stays uncategorized.
- **Notable.** A region's categories marked illegal in its scheme are the
  notable ones: they are what the hash stash keeps (§12) and what reports treat
  as evidential. In the US scheme that is codes 1-3, as before.
- **Project VIC files.** Category codes are imported and exported as they are,
  under the case's region. A VIC file names its data model's region in
  `@odata.context` (`.../2.0.xml/US/$metadata`), and when that is not the case's
  region the import says so, in the case header and the audit log.

**Adding your own.** "+ Add category" in the editor creates **code 6** and up
(in a US case; above the region's presets in any other).
Your categories are fully editable: rename, recolor (click the color swatch
next to the name), delete (soft while in use), drag to reorder (they always
sort after the presets). The first four get number-key shortcuts 6-9 in order (the
digits the region leaves free, in another region) and start with an auto-assigned
color.

**Carrying your own categories and flags to other cases.** In the ⚙ Categories
or ⚙ Flags editor, **Save as my set…** keeps this case's own categories and,
if you tick it, its flags, for other cases. Each part has its own box, so flags
travel only when you choose. Only named, shown categories are saved; the
regional presets (0–5 in a US case) are in every case already and are never saved. Saving
a part replaces what you saved of it before (the dialog warns you); the part you
leave unticked stays as it was. The set lives in `categories.json` in your
GLEAPP settings folder (`%APPDATA%\GLEAPP` on Windows), outside any case.

A new case can start with the set (the boxes on the New case form, §1), or
**Add my saved set…** in either editor adds it to the open case. Names the case
already has (ignoring upper/lower case) are skipped, and a category hidden in
the case is shown again. A category keeps its saved code so it is the same
number in every case. If the case already uses
that code for a different category, it gets the next free code and the result
says so. Every save and add is written to the case audit log. It is a copy, not
a link: editing a case's categories never changes the saved set, and saving a
new set never changes an older case.

**Project VIC JSON.** A `Category` of 0 is imported as Non-pertinent; an empty
(`null`) category or 5 is imported as Uncategorized. On export, Uncategorized is
written back as `null`, and so is a category you added: Project VIC has no code
for it, so the file would carry a bare number nobody can read. The category
stays in the case, and the export says how many entries went out that way.

**Cases made by an older GLEAPP.** Before schema v18 GLEAPP stored these two
codes the other way round (0 Uncategorized, 5 Non-pertinent). The first time
this version opens such a case it swaps them on every file and category, so
each decision keeps its meaning; a file with no category becomes Uncategorized.
The swap runs once. After that, do not open the case with an older GLEAPP: it
would read the codes the old way. Run **Re-check** on a case that uses a
Project VIC hash set, so entries with a category of 0 are applied.

### Flags: an independent, per-file label

A file's **category** is always exactly one value. **Flags** are separate and
additive: a file can carry any number of them - Evidence, Bondage, Priority,
whatever your workflow needs - on top of its category, and a flag never changes
what the category is. Open the picker from a tile's details pane ("+ flag") or
right-click → Flags…; checking a box applies it immediately, unchecking removes
it. The **⚙ Flags** editor (Menu → Case) manages the list itself: add, rename,
recolor, drag to reorder, delete. Unlike categories, **no flag is preseeded or
locked** - the list is empty until you add to it, so the vocabulary is entirely
yours. Flags are searchable (the free-text search box matches flag names),
filterable (the sidebar's Flag dropdown), sortable as a details-list column, and
appear in every report as small colored labels under the category badge, plus
their own "By flag" breakdown in the report summary. They play no part in
known-hash matching or the local hash stash, which key on category alone.

## 8. Filtering: every option

Filters combine with AND and apply as you change them.

- The top of the sidebar is always visible: **Search**, **Category**,
  **Type**, **Source**.
- Below it is one collapsible section per feature: Known hashes, Faces &
  skin, Duplicates, Errors, Location, and, when they apply to the case,
  Carving and Archives. Each section holds its filter controls and its
  buttons (import, re-check, screen, retry, re-scan, carve, expand).
- A section with an active filter shows a **dot** on its header, so you can
  see what's applied even when it's collapsed, and each section remembers
  whether you left it open.
- The top of the sidebar also shows a **filter count** with **Clear**; the
  header stat line shows the match count.

### Search

Free text. Each whitespace-separated word must match somewhere (AND). Within a
word, it matches across all of:

- **Names and paths:** relative path, absolute path, original device name and
  path
- **Metadata:** camera, notes, MIME, source, capture date, examiner
- **Hashes and matches:** known-hash name, MD5 / SHA-1 / SHA-256 / pHash
  (partial hashes work)
- **Other:** error text, flags

So `dcim 2024-07` finds files whose path mentions DCIM and whose date is in July
2024.

### Category / Type / Source

| Control | What it does |
|---|---|
| **Category** | **Any**, a specific category (presets and your own, hidden ones marked), or **Uncategorized**, which enables the auto-advance review flow. |
| **Type** | **image**, **video**, or **other** (non-decodable, documents, unknown formats). Under *Containers (not pictures themselves)*, **Archives (zip, 7z, tar, gz)**, **Documents (PDF, web pages)** and **App cache pieces (ExoPlayer)** are the only way to see those files themselves: they are **hidden from the gallery and reports by default**; only the images and videos found inside them are shown. |
| **Source** | Restrict to one ingest source (its folder or file name; a Project VIC JSON is listed by its file name). |

**Reattach to source…** in the top bar appears when the case holds a folder or
Project VIC source. If that source's folder has moved or gone, the source is
*unattached*: the button turns amber with a ⚠, and a banner at the top of the
gallery names the source and the folder it was expected in. This is re-checked
every minute, so a folder that goes away while the case is open is flagged too.
Full-size viewing and export need the files; thumbnails, hashes and categories
still work. **Reattach to source…** asks for the folder's new location and checks
every file there (same relative path, same size, same MD5) before changing
anything. One missing or different file refuses it, and the case is left as it
was. A reattach is recorded in Processing history.

### Carving *(disk images only)*

- **How recovered** has four choices:
  - *All*
  - *Walked, still listed*: files a filesystem still lists, with names and
    dates
  - *Recovered from a deleted record*: a deleted file rebuilt from the record
    that still named it, an NTFS MFT record or a FAT32 or exFAT directory
    entry, with its real name
  - *Carved from unclaimed space*: found by signature in space no volume
    claims, no name or date
- The **☰ List** view offers the same as a **How recovered** column, off by
  default.
- Below it, each disk image in the case with its *walked* / *recovered from
  deleted records* / *carved* counts and a **Carve for deleted media** / **Carve
  again** button; see §16.

### Content Credentials

What a picture or video declares about its own provenance: a **C2PA manifest
store** (Content Credentials: who signed it, with what tool, the actions and
digital source types it states, the files it was made from) and an **IPTC
digital source type** in its XMP. GLEAPP reads them with
[c2pareader](https://github.com/abrignoni/c2pareader), the same reader iLEAPP and
ALEAPP use.

Nothing is read until you ask. Tick *Read Content Credentials (C2PA)* when you
create the case or add evidence (§1), or press **Read Content Credentials** in
this section to read every picture and video not read yet. Once all are read the
button reads them all again. On the command line, `gleapp provenance` does the
same, `--reread` reads all again, and `--c2pa` on `ingest` or `process` reads
after processing.

- **Credentials** has these choices:
  - *Any declared (C2PA or XMP)*
  - *C2PA manifest*: the file holds a manifest store
  - *XMP source type only*: no manifest store, but its XMP states a digital
    source type, which nothing signs
  - *None found*: the whole container was read and holds neither
  - *Not settled*: the read stopped early (a truncated or damaged file) or the
    container is not one the reader walks, so absence is not established
  - *Not read*: the file has not been read yet
- **AI declared** is *Yes* for the IPTC codes whose definition names generative
  AI (trainedAlgorithmicMedia, compositeWithTrainedAlgorithmicMedia,
  compositeSynthetic), *No* for the capture, scan, human edit, screen capture
  and software image codes, and *Unknown* for any other code. It reads every
  manifest in the store and every XMP statement, so a file whose ingredient was
  made with AI is *Yes* even when its own manifest states no code.

What this does not do: **nothing is verified**. No signature is checked and no
certificate chain is built, so a signer is what the file states, a lead to
corroborate and not proof of who made it. *AI declared* is a declaration, not a
finding. A file without credentials says nothing about whether it is authentic:
many platforms and tools remove them.

### Archives and documents

- **Archives**: how many archives the case holds and how many files came out of
  them. Below it, **Expand archives** / **Re-check archives** (when the case holds
  any archive; see §16), and **Only files pulled from an archive**.
- **Documents**: the same two counts for PDFs, web pages, MHTML and web archives,
  **Extract media from documents** (see §16), and **Only files pulled from a
  document**.
- Each button's tooltip says what it opens. Type *Archives* or *Documents* lists the
  containers themselves. A video joined from an app's ExoPlayer cache is in
  neither checkbox.

### Known hashes

| Control | What it does |
|---|---|
| **Show** | *all files* (default), *any imported hash set*, or *only* one named set (e.g. one CyberTip). Filters to the files that set flagged, on their own hashes or on those of a file inside a property list; *hits of a file inside a property list* lists only the second kind. |
| **Any known-hash hit** | Matched *any* hash set at all, including the global store (NSRL) and the local hash stash. |
| **Hide known-NSRL** | Hides every file that matched a *known-good* set (NSRL etc.), so OS/app files stop cluttering review. The count is how many are hidden. |
| **Match against my hash stash** / **Match against Project VIC sets** | Both on by default. Turn one off for a case that has nothing to do with it. Its existing flags are cleared at once (a flag from another source stays), and **Re-check** brings them back after you turn it on again. A Project VIC set imported before this option existed is not labeled VIC until it is imported again. |
| **Import hash set... / Re-check**, the imported-set list, and the **Reference data** and **hash stash** lines | See section 11 for the full workflow. |

### Faces & skin

| Control | What it does |
|---|---|
| **Has faces** | `faces > 0` from YuNet. Needs screening to have run. |
| **Skin-tone ratio** | **Any**, or 10% / 30% / 50% or more of the frame skin-toned. Needs screening. |
| **Run face / skin screening** | Runs it now if it hasn't run. |

### Duplicates

| Control | What it does |
|---|---|
| **Show** | Only files with a relative in the collection. The options are in the table below. |
| **Collapse duplicates & visual matches** | On by default: one tile per visual group in the **gallery**. The representative is chosen from files that *match your other filters*, so a group still appears when only a non-head member carries the attribute you filtered on. Counts reflect groups, not individual files. This applies to the gallery only; the **☰ List** view always shows every row. |
| **Re-scan for duplicates** | Rebuild the exact / visual / near-dup groupings without a full reprocess (use after importing, or on an older case). |

The **Show** options:

| Option | Matches |
|---|---|
| Has any duplicate | in a ≥2 exact stack, a visual stack, or a near-dup cluster |
| Has an exact copy | a byte-identical twin exists (same MD5) |
| Has a visual copy | the same picture, re-encoded or resized |

### Errors

- **Processing error / no preview**: files that failed to decode (the count is
  on the section header). **Retry failed files** re-runs processing on just
  those.

### Dates

- **From** / **To**: shows a file when **any** of its dates falls in the range,
  both days included: Captured (EXIF), FS created, FS written, FS accessed, or
  Recorded (as stored). A file dated outside the range on every one of them is
  hidden. Either end can be left empty. It applies in the gallery and the list
  alike, unlike the list's per-column date filters, which apply only in the list.
- **Include files with no dates**: also shows every file that has none of those
  five dates (a 0 or an empty value counts as none, as the columns show it
  blank). With no range set, it shows only those files.
- The filesystem times are instants, so the days are read in the display
  **Timezone**, as their columns show them. The EXIF capture time and the
  as-stored readings of a FAT or exFAT volume or a zip's DOS date carry no zone, so they are
  compared on the date as stored. **Ingested** (when GLEAPP read the
  file) is not one of the dates.

### Location

- **Has GPS**: has latitude/longitude in its metadata.

### Sort

Path (the file path, A-Z; the default), size (largest first), skin ratio
(highest first) or faces (most first). The grid and the list view share one
sort: clicking a list-view header changes the grid's order too. To order by
capture date, click the list view's **Captured (EXIF)** header.
"Thumbnails per page" (50-1500) and "Tile size" are remembered between sessions.

## 9. Duplicates & similarity

Three levels of grouping, strongest to loosest:

| Level | Meaning | How it's decided |
|---|---|---|
| Exact stack | identical file | same SHA-256 (or MD5) |
| Visual stack | the same picture, re-saved / resized | perceptual hash within ~6 bits, cross-checked against dHash; photos only, since one picture does not stand for a whole video |
| Near-dup cluster | the same scene/subject: bursts, crops, edits, video frames | perceptual hash within a looser threshold, pHash *and* dHash must agree |

Near-uniform images (flat screenshots, gradients, dark frames) are excluded
from grouping because their perceptual hashes are meaningless. "Find similar"
(context menu or `F`) does an ad-hoc perceptual search around one file.

### Find similar: copies of a picture

Right-click → **Find similar** uses the case's two Find-similar indexes. An ingest
builds them in the background after processing, so they add no time to it (progress
on the bar at the bottom of the left pane): likely examiner material first, the
system's and applications' own artwork last. Find similar works on whatever is indexed
so far, and its banner says when indexing is still under way. Indexing pauses while a
job runs; evidence added later is indexed too. A case that was not indexed on ingest
(processed by an older version, or closed before indexing finished) shows **Build
indexes** in the left pane's **Find similar** section; nothing starts until you click
it. From the command line, processing builds them at its end. Find similar on an image
then lists its matches: the same picture
resized, recompressed, cropped, mirrored, rotated, recolored, captioned, framed,
watermarked or pasted into a screenshot. Each result's badge says how it was
confirmed: **match · N pts** means N points line up with the searched picture;
**match** alone, a picture with too little detail for points, matched by its
whole-picture fingerprint instead; **identical**, an exact duplicate of the file. Until the index is built, Find similar runs
the quick perceptual-hash check and the banner says so.

The index is built from the thumbnails processing already made: about 400 bytes an
image, kept in the case file. Measured on a 26,586-image phone case with 4,500 test
copies added: 6 minutes and 10.6 MB for 31,086 images; a search took about a second,
at most 8.

Measured on 300 photos from that case, each edited 15 ways and searched among the
whole case: 95.5% of the copies of the 262 photos with detail were found (82% of
those pasted into a phone screenshot, 92 to 99% for every other edit). Smooth
wallpapers, gradients and flat fills do far worse (36% of the copies of 38 of them),
because a near-uniform picture has neither points to match nor a stable
fingerprint. Other files returned were, in a hand-checked sample, related pictures
already in the case: versions of the same page, the same map with different
overlays, light and dark versions of one icon.

### Find similar: similar content

Copies are one kind of similar. The other is **similar content**: other photos of the
same person, place, object or scene, and other drawings of the same character, where
the pixels differ entirely. With the content index built, Find similar lists these
after the copies, ranked, each with a **≈ N%** badge; the **similar from**
slider in the banner sets how alike a file must be to be listed (70% by default).

This uses an image-understanding model, **DINOv2-small** (Meta AI, Apache-2.0), which
ships with GLEAPP and runs on the computer: nothing goes online. The content index is
built after the copy index. It reads the
thumbnails, not the evidence, and can be stopped and picks up where it left off. Each
picture is described once however many exact copies of it the case holds, pictures
under 128 pixels (icons, cursors, buttons) are skipped, and the operating system's and
applications' own artwork comes last, so a search over your material works early. The
model runs at about 25 images a second on an 8-core laptop; on a Windows laptop case of
57,406 images this left 4,975 to describe, which took 4 minutes 16 seconds (all of them
would have taken about 40 minutes), and on two phone cases it left 15,346 of 27,188 and
19,888 of 33,109.

Measured on a real laptop case, 93 images in 9 hand-labeled groups among 5,000 other
images of the case: the other members of each group came first for the chair (all 10
photos, from every angle), a sticker character in 25 different poses, a team photo
taken three ways, and 16 renders of one room. Scores differ by subject (the chair
photos scored 0.70 to 0.85 with each other, the sticker poses 0.88 to 0.91), which is
why the results are ranked and the cutoff is yours to set.

## 10. Face / skin screening

Screening runs the **YuNet** face-detection neural network (a small bundled
ONNX model, via OpenCV) over every thumbnail and records a face count, plus a
**skin-tone ratio** (fraction of pixels in a skin-color range). Run it at
ingest or later with **Run face / skin screening**. These are triage signals, not a
classifier, and make no judgment about content.

**Find matching faces.** When screening also embedded a face with the bundled
**SFace** model, that face's box in the full-size viewer (or in a video's
key-frame filmstrip in the details pane) is clickable: click it to list every
file with a matching face. The results replace the gallery the way *Find
similar* does, with a banner and **Back to all**. A face drawn without an
embedding is not clickable. Matching runs entirely inside the case.

## 11. Known-hash matching & NSRL

A known-hash list is a set of hashes someone has already identified. GLEAPP
checks each file's SHA-256, then SHA-1, then MD5 (exact) and then its pHash
(perceptual, within a threshold) against:

- **case hash sets**: imported into this case;
- the **global store**: `%LOCALAPPDATA%\GLEAPP\hashsets\`, shared by every
  case, where large reference sets like the NSRL RDS live.

An empty (zero-byte) file is never matched by its hashes. Every empty file has
the same MD5, SHA-1 and SHA-256, so they cannot tell one file from another.
GLEAPP leaves them out of every list it imports, into a case or into the global
store, keeps them out of your hash stash, and never looks them up. A set
imported into a case before GLEAPP left them out can still hold them:
**Re-check** takes the flag off an empty file that set flagged, and a category
the file took from that match stays until you change it.

A **property list with a video or picture inside it** is checked twice: on its own
hashes, and on the MD5, SHA-1 and SHA-256 of the file inside.

- Each hit says which of the two it is of. The tile's badge gets the word **INSIDE**
  (for example `VIC INSIDE`) for the file inside, and the details pane, the CSV and JSON
  reports, LAVA, and the *Hash matches* and *Known hash* fields of the HTML report say *the file inside the property list* or *the property list
  itself*. A set that holds both is shown for both. **Show → Only: hits of a file inside a
  property list** lists them.
- A hit of the file inside does what any hit does. An uncategorized entry takes the
  category a *known* set gives, the most severe one if several do. A known-good hit moves
  an uncategorized entry to Non-pertinent, unless a *known* set matched as well.
  **Hide known-NSRL** hides it when only known-good sets matched.
- The entry's own MD5, SHA1 and SHA256 stay those of the property list. An MD5 list made
  from the case and your hash stash get the list's MD5, not that of the file inside, and a
  Project VIC export carries the entry's category on the list's MD5, not on the hashes of
  the file inside.
- The app that writes these lists often keeps less of a video than the length the list
  states. A part has another MD5, SHA-1 and SHA-256 than the whole video, so a list of
  those hashes that has only the whole one does not match it. No hit does not mean
  that the video is unknown.
- When a list holds more than one file, only one is checked: the one the *Property list*
  line describes.
- A case processed with an earlier version does not have these hashes. With the evidence
  attached, click **Retry failed files** (*Errors* section), or run `gleapp process`: the
  earlier version marked nearly all of these lists as errors. It drew a false picture of a
  few, and only `gleapp process --force` redoes those. **Re-check** does not open the
  evidence, so it cannot add the hashes.

Set **kinds**:

| Kind | A hit... |
|---|---|
| **known** | shows the blue `HASH` badge (purple `STASH` for the local hash stash); if the file is uncategorized and the set asserts a category, adopts it |
| **known-good** | shows the green `NSRL` badge; **auto-categorizes Non-pertinent** if uncategorized; can be hidden with "Hide known-NSRL"; never overrides a category you set |
| **other** | informational only |

**Which one do I use?**

| I want to... | Use | Read |
|---|---|---|
| Flag files from a CyberTip or another one-off list, in this case only | **Import hash set...** in the sidebar's *Known hashes* section | *Importing a hash set into a case* |
| Match every case against a Project VIC hash set | **☰ Menu → Reference → Project VIC hash sets** | *Project VIC hash sets* |
| Hide operating system and app files | Import the NSRL: **☰ Menu → Reference → Reference data (NSRL)** | *Setting up the NSRL RDS* |
| Match files I put in notable categories (1-3 in the US) in past cases | The local hash stash | §12 |
| Re-run matching without reprocessing | **Re-check** | *Importing a hash set into a case* |

### Importing a hash set into a case (e.g. a CyberTip)

Sidebar → **Known hashes** → **Import hash set...**. A file browser opens; pick
the CyberTip file. GLEAPP fills in a name from the filename (edit it if you
like, e.g. `CyberTip 12345678`); choose **Flag as notable** (the default, blue
`HASH` badge) or *Mark as benign*; click **Import & flag**.

GLEAPP loads the hashes and re-checks every file in the case immediately.
Matches get the badge, and the gallery jumps to them. Each imported set is listed
under the button with its entry count and current hit count and an **✕** to
remove it (removing clears its flags). Use **Show → Only: &lt;name&gt;** in
that section to see one set's hits, or **Any imported hash set** for all of
them; the matches also appear in the report's known-hash section.

Accepted files: a plain **MD5 / SHA-1 / SHA-256 list** (one per line, or
`hash,category`), a **CSV / TSV**, a **Project VIC JSON**, or a **CAID**
export, in UTF-8 or ASCII, or in UTF-16 that starts with a byte-order mark
(which Windows PowerShell 5.1 writes with `>` and `Out-File`). Hashes are
matched case-insensitively. Blank lines are ignored. A line with no MD5, SHA-1
or SHA-256 in its first column, such as a header row, is skipped, and the
message after the import says how many lines were skipped.

A file with **no hash to import** is refused with the reason, and nothing is
added to the case: a picture or other binary file, a CSV whose first column
holds no hash, an empty file, a JSON list whose records carry none, a list
holding only the hashes of an empty file, or a SQL script, such as the
`.schema.sql` in an NSRL zip. A set already in the case under that name is
left as it was.

A **SQLite hash database**, such as the NSRL RDS, is not accepted here. GLEAPP
reads the file's first bytes, whatever its name, and refuses it with a message
that points you at the global store (next section), which holds a reference set
once for every case. Nothing is added to the case.

**Re-check** (next to *Import hash set...*) re-runs matching against every
loaded set: case sets, the global store, and the local hash stash, without a
full reprocess.

### The global store (NSRL and other large reference sets)

The global store lives at `%LOCALAPPDATA%\GLEAPP\hashsets\` (macOS
`~/Library/Application Support/GLEAPP/hashsets/`, Linux
`~/.config/GLEAPP/hashsets/`) and is shared by every case. It holds large
reference sets like the NSRL RDS once, instead of copying them into every
`case.gleapp`. Accepted inputs: a SQLite `.db`, such as an NSRL release, an
NSRL `_delta.sql` merged onto the previous full `.db`, a Project VIC JSON, a
CAID export, or a plain hash list.

A file with no hash to import is refused here too, before anything is written,
so a set already stored under that name stays as it was. The dialog says why
before the import starts and stays open, except for a SQLite database, which is
checked as it is imported. A SQL script picked on its own, such as the
`.schema.sql` beside the `.db` in an NSRL zip, is refused with the file to pick
instead. After an import, the message says how many of a list's lines were
skipped. **Store** in the **Add a
set** form chooses which hashes to read from a SQLite database and does not
apply to a text or JSON list. On the command line, `--algos` and `--table` are
refused for a file that is not a SQLite database.

Manage it from **☰ Menu → Reference → Reference data (NSRL)**, or the sidebar's
**Known hashes → "Reference data: ... ▸" line**, which opens the
**Reference data** dialog, which lists the imported sets (each with
an **✕** to remove it; every case then stops matching against it) and an **Add
a set** form below. The command line (`gleapp hashset --global ...`, from a
source install) does the same thing.

Each set shows its number of hashes once its import has finished. Until then it
shows **importing...**. A set whose import stopped part-way, because GLEAPP was
closed or the import ended with an error, shows **incomplete — add it again**:
it may hold only part of the file, and cases are still checked against what it
holds. Add the same file again under the same name to replace it. (Another
GLEAPP window importing a set also makes it read incomplete in this one until
that import finishes.) `gleapp hashset --list` says the same.

### Project VIC hash sets

A Project VIC hash set, such as the one a national VICS portal distributes, is a
single JSON file whose records carry an MD5 and may carry a SHA-1, a PhotoDNA
value and the category Project VIC assigned.

**Import it**

- **From the menu:** **☰ Menu → Reference → Project VIC hash sets** (the launcher
  has the same button). **Choose...** the `.json`, name it, **Import**. The
  dialog has its own list, separate from the NSRL's, and uses the same shared
  store: the set is not copied into any case, and every case matches against it.
- **From the NSRL dialog:** **Reference data ... ▸ → Add a set → Choose...** the
  `.json`. Choosing a `.json` there switches **Treat matches as** to *Notable*
  and hides the release/delta choice and **Store**, which apply to the NSRL and
  not to this file.
- **Command line:** `gleapp hashset <file>.json --global --name "<a name>"`.
- **Into one case only:** **Import hash set...** stores it inside that case's
  file only. The global store is the place for a set every case should match
  against.

**What a match does**

- **A match is flagged *VIC*.** If the file has no category yet, it goes into the
  category Project VIC gave it (for example 0 Non-pertinent, 1 CAM, 2 Child
  Exploitative, 3 CGI).
  A category you have set is never overridden. The change is not silent: the
  file carries the VIC flag, and the details pane's *Matched in* row names the
  set and the category it asserted.
- **A file in more than one place keeps every flag.** A file in a Project VIC
  set and in your hash stash shows both *VIC* and *STASH*. If the two disagree
  on the category, the lower, more severe code is taken; Non-pertinent (0) ranks
  below every other category. A file in the NSRL and
  a notable set is never made Non-pertinent.
- **Find them:** the sidebar's *Known hashes → Show* has *Project VIC hits*,
  *Hash stash hits* and *hit in both*. HTML, CSV and JSON reports carry a *Hash
  matches* field that says where each file matched.

**Import rules**

- **Import it as notable, never as benign.** As *known-good* every match would
  carry the benign badge and an uncategorized match would be moved to
  Non-pertinent, so GLEAPP refuses that pairing for a Project VIC hash set, in
  the dialog and on the command line alike.
- **The file is read as it is imported, never loaded whole.** The entries are
  staged and sorted before they are written, so the import needs free disk space
  beyond the finished store while it runs.
- **A value listed more than once in a set is stored once**, keeping the first
  entry's category, so a set's PhotoDNA count can be lower than the number of
  PhotoDNA fields in the file.
- **What is kept:** MD5, SHA-1, SHA-256 and PhotoDNA values, except the hashes
  of an empty file.
- **A file that ends part-way, such as a truncated download, fails the
  import** and leaves no partial set behind, because a partial set would read
  as complete.
- **Re-importing under a name the store already holds replaces that set.** Its
  old entries are cleared when the new import starts, so if the new file then
  fails part-way, that name is gone until a complete file is imported. A file
  with no hash in it at all is refused before the import starts, and the set
  stays as it was.
- **It is not evidence to ingest.** A hash set has no media files, so *Browse
  for JSON* on the launcher, or `gleapp ingest`, says it is a hash set and
  points here instead of reading the file.

**Details that travel with a match**

Each record's details are kept with the set and carried onto the files that
match it. They are the distributing organization's record, not findings GLEAPP
made.

| Detail | Notes |
|---|---|
| **MediaID, Series, Tags** | Kept with the set and shown on the matching file. |
| **Five flags** | Victim identified, Offender identified, Distributed, Suspected, Self-generated. The flags field lists the flags the record sets true and reads *none set* when every flag it carries is false. The LAVA artifact shows each flag as yes or no, and blank when the record does not carry it. |
| **Exif** | Shown as text only. The Project VIC 2.0 model keys each Exif row to its record's MD5, so it is the set's record of that file, not a reading GLEAPP took. A location in it is never written to the matching file's coordinates, drawn on a map or placed in a KMZ. Each row's property name and value are kept, in the order stored; a row with no property name, and a PropertyGroup value, are not. |
| **When they come** | Only with a match on SHA-256, SHA-1 or MD5. A perceptual match is a similar picture and carries none. |
| **Older sets** | A set imported before GLEAPP kept these details matches as before but shows none until it is imported again. |

**Where the details show**

| Where | What shows |
|---|---|
| **Details pane** | The record's details, with the Exif under *VIC Exif, as recorded* |
| **HTML report** | Fields under each image: *VIC record MediaID*, *VIC series*, *VIC flags*, *VIC tags*, *VIC Exif (as recorded)* |
| **CSV and JSON exports** | The details |
| **LAVA report** | The *Project VIC Hash-Set Matches* artifact |

In the details pane, the HTML report and the CSV, a file imported from a Project
VIC case export shows its own series, flags and tags where it has them, ahead of
any hash-set record it matches. The JSON export keeps both, and the LAVA
artifact shows the hash-set record's.

**Keeping an HTML report small**

- Untick any of those fields under **Fields under each image** to leave them out.
- **Project VIC matches** under **Which files** (shown once a case has any)
  keeps them (the default), reports only them, or leaves them out, and it
  narrows whichever **Which files** choice is selected.
- The CSV, JSON, KMZ, MD5 list and LAVA report written in the same export
  follow the same choice. The Project VIC JSON export is not narrowed by it.
- From the command line: `gleapp report --vic-matches only|exclude` and
  `--no-vic-details`.

### PhotoDNA is stored, not matched

A Project VIC or CAID list often carries a **PhotoDNA** value beside the
cryptographic hashes.

- PhotoDNA is a 144-byte robust hash, not the 64-bit perceptual hash GLEAPP
  computes, so the two cannot be compared. Comparing two PhotoDNA values needs a
  licensed PhotoDNA implementation, which GLEAPP does not ship.
- Those entries are kept under their own `photodna` algo, so a set's total says
  what the list actually held, and the matching pass reads `phash` entries only.
  **A PhotoDNA entry can never flag a file.**
- The count is stated wherever the set is: after a `gleapp hashset` import and
  in `gleapp hashset --list`, on the set's row in the sidebar (a "N PhotoDNA,
  not matched" note), in the case audit log, and as the *PhotoDNA (not matched)*
  column of the Known Hash Sets table in the LAVA export. The hashes a list can
  actually match against is its entry count minus its PhotoDNA count.

### Setting up the NSRL RDS

The **National Software Reference Library Reference Data Set (RDS)** is NIST's
public catalog of hashes of known software: operating systems, applications
and their bundled files. Matching your evidence against it lets you *eliminate*
the OS/app noise and concentrate on user content. GLEAPP does not ship it; you
download it from NIST and import it once.

**In short:** download from NIST, import the full release once, merge a
delta each quarter, then **Re-check** a case.

**1. Download from NIST.** <https://www.nsrl.nist.gov/> → **Current RDS Hash
Sets**, which links the zips (they download from `s3.amazonaws.com`). Four sets:

| Set | Use for |
|---|---|
| **Modern** | desktop / laptop software (Windows, macOS, Linux): the "computer" set |
| **Android** | Android apps and their contents |
| **iOS** | iOS app bundles and their contents |
| **Legacy** | pre-2000 software: skip unless you work vintage systems |

Each set publishes a **full** SQLite `.db` once a year (March):
`RDS_YYYY.03.x_<set>.zip`, and a **quarterly delta**:
`RDS_YYYY.MM.x_<set>_delta.zip`, a `<set>_delta.sql` of the changes since.
Unzip what you download, and check the free space first: the 2026.03.1 `.db`
unzips to 47 GB for Android, 59 GB for iOS, 135 GB for Legacy and 457 GB for
Modern (the sizes each zip records). The full and delta zips also hold a
`.schema.sql`, the schema of the database; GLEAPP does not need it, and refuses
it if it is picked in place of the `.db`. All four sets also come as a smaller
*minimal* database: a full `RDS_YYYY.MM.x_<set>_minimal.zip` and quarterly
`RDS_YYYY.MM.x_<set>_minimal_delta.zip` updates, as listed on NIST's
[Current RDS Hash Sets](https://www.nist.gov/itl/csd/secure-systems-and-applications/national-software-reference-library-nsrl/nsrl-download-0)
page. It keeps fewer file rows (the 2026.03.1 `.db` unzips to 40 GB for Android
and 182 GB for Modern) but the same `md5`, `sha1` and `sha256` columns, and for
every 2026.03.1 set NIST's readme counts as many distinct SHA-256 values in the
minimal database as in the full one. It imports the same way, with the same
**Store** choice.

**2. First import, a full release.** **☰ Menu → Reference → Reference data
(NSRL)**, then **Add a set**:

- leave **Full release** selected; **Choose...** the unzipped `.db`;
- **Name**: auto-filled from the filename; edit to taste (e.g. `NSRL Modern
  2026.03.1`);
- **Treat matches as**: leave *Benign - NSRL / known-good*;
- **Store**: leave *MD5 only* (every ingested file has one; roughly halves the
  store vs. all three);
- **Import**. It runs in the background, so you can keep working; progress
  shows under *Known hashes*. A full set is tens of millions of hashes and takes a
  while.

Repeat for Android / iOS. The source `.db` can then be moved or deleted;
GLEAPP never reads it again, **except** keep it as the base for the next
delta.

**3. Quarterly update, a delta.** A delta is merged onto the *previous full*
`.db` for the same set (the base is never modified). A minimal database updates
the same way, from its `<set>_minimal_delta.sql` onto the previous minimal `.db`;
NIST's [RDSv3 document](https://s3.amazonaws.com/rds.nsrl.nist.gov/RDS/RDSv3_Docs/RDSv3.pdf)
says to update a minimal database only with a minimal delta of the same set. In
**Add a set**:

- choose **Quarterly delta**;
- **Delta script**: the unzipped `<set>_delta.sql`;
- **Previous full `.db`**: the one you kept from step 2;
- **Name** it for the new quarter (e.g. `NSRL Modern 2026.06.1`), same choices,
  **Import**.

GLEAPP writes the merged `RDS_YYYY.MM.x_<set>.db` (`..._<set>_minimal.db` for a
minimal set) next to the base and imports it. Remove the previous quarter's set
with its **✕**. Keep the new merged `.db` as the base for the next delta. Each
year, download the new March full release and start over.

**4. Use it.** Open a case and click **Re-check** under *Known hashes* (or re-run
Process). NSRL matches get the green `NSRL` badge, are auto-categorized
**Non-pertinent** if still uncategorized, and drop out of view when you tick
**Hide known-NSRL**.

> **Deltas and the `sqlite3` tool.** Merging a delta needs SQLite. GLEAPP uses a
> built-in fallback, so it works from the frozen app with nothing installed; if
> the `sqlite3` command-line tool is on your PATH (or sits next to
> `GLEAPP.exe`) it's used instead and is faster on very large scripts.

## 12. Local hash stash

The **local hash stash** is your own reusable known-hash set, built from your
casework: the **MD5 hashes** of the files you categorize **1 CAM**, **2 Child
Exploitative** or **3 CGI / Animation**, each stored with its category code,
once you add them with **Add this case's hashes to the stash** (below).
Match it against a new case and files you've already identified are re-flagged
automatically.

It is **its own file, separate from the NSRL / global store**:

```
%LOCALAPPDATA%\GLEAPP\hashsets\stash.hstash
```

(A small SQLite file: one `stash` table of `md5, category, added_at, source`.)
Its extension is deliberately not `.gleapp`, so it's never mistaken for a
case file on disk. GLEAPP still ships no hash database and makes no content
decision; the stash holds only hashes of files **you** categorized.

### Creating / adding to it

1. Work a case as normal: categorize files into codes 1, 2 and 3.
2. Click **☰ Menu → Reference → Hash stash**. The panel shows how many of this case's
   files are eligible (a notable category of the case's region, 1-3 in the US,
   with an MD5 other than an empty file's) and
   the current stash totals.
3. Click **Add this case's hashes to the stash**. Every eligible file's MD5 is
   saved with its code and the case name as the source note. The stash file is
   created on first use.
4. Repeat on other cases. Running **Add** again on the same case picks up
   anything you've categorized since. If a hash is already in the stash under
   a different code, the **more severe** (lower) code is kept.

### Using it on other cases

- It is checked during the **known-hash matching** stage of each case you
  process, unless you turned off *Enable hash stash matching* (at ingest) or
  *Match against my hash stash* (sidebar) for that case; nothing to import.
- For a case that was processed *before* you stashed those hashes, open it and
  click **Re-check** (sidebar → *Known hashes*).
- A stash match shows the purple **STASH** badge. If the file is still
  uncategorized it adopts the stashed code; a category you already set is
  never overridden. Stash hits are checked **before** NSRL, so your own call
  wins.
- The details pane's *Known hash* row and the list view's *Hash set* column
  show `Local Hash Stash` for a stash match.

### Sharing it with other examiners

The *Sharing* section of the Hash stash panel:

| Control | Effect |
|---|---|
| **Export a backup...** | writes a portable `hash-stash-<date>.hstash` into `%LOCALAPPDATA%\GLEAPP\hashsets\`; hand it to a colleague |
| **Export CSV...** | same, as a `md5,category,source` CSV |
| **Merge external hash stash...** | folds another `.hstash` or `.csv` stash into yours (an older `.gleapp`-named export still works too); the more-severe code wins on any overlapping hash |
| **Merge external pre-categorized hash set...** | folds in MD5s another tool has already categorized, from a JSON file of records that each carry an `MD5` and a numeric `Category`. The codes are read as your region's, and its notable categories (1–3 in the US) are kept; how many records fell outside them, or had no MD5, is reported. A file with no such records is refused |
| **Use a shared hash stash...** | point GLEAPP at one stash file on a shared / network drive; the whole team reads and writes the same stash |
| **Back to my own** | revert to your per-user `stash.hstash` (the shared file is left untouched) |

The stash location can also be set with the `GLEAPP_STASH_PATH` environment
variable (it wins over the panel setting).

### Clearing it

**Clear stash...** in the panel erases every entry (all cases). It is **not
undoable**; export a copy first if you're unsure.

### Command line

```
gleapp stash                       # show totals and the file location
gleapp -c <case dir> stash --add   # add that case's notable-category MD5s
gleapp stash --export stash.hstash # portable copy  (.csv also works)
gleapp stash --merge theirs.hstash # fold in a colleague's stash
gleapp stash --merge-precategorized hashes.json   # MD5s another tool categorized
gleapp stash --set-path "\\nas\team\stash.hstash"   # use a shared file
gleapp stash --set-path ""         # back to the per-user default
gleapp stash --clear
```

## 13. Format handling

### What GLEAPP decodes

Beyond ordinary JPEG/PNG/GIF/WebP/BMP/TIFF and video, GLEAPP decodes:

- **HEIC / HEIF** (iPhone photos) and **TIFF / DNG**: transcoded to JPEG for
  display. HEIC is decoded by the computer: macOS can, Windows needs the HEIF Image
  Extension and the HEVC Video Extensions from the Microsoft Store, and Linux needs
  libheif with HEVC support. Without one, GLEAPP says before a run what to install,
  and the photos are listed with their date, camera and place but no picture. Reports
  name the decoder that drew them.
- **Video**: the pictures of an HEVC or H.264 video are key frames, the pictures it stores
  whole, taken nearest to evenly spaced places and shown with their own time. That is
  faster than decoding up to a place, but a short video often stores only one or two, so it
  shows fewer pictures than the setting asks for, and nothing of what happens between them.
  Play the video to see all of it. Other videos, and an H.264 video with a single key frame,
  show evenly spaced frames.
- **HEVC** needs a decoder on the computer, for videos as for HEIC photos (the same one, see
  above). Without one an HEVC video has no picture and no faces, and its Error column says
  *Not decoded*. The command line and the gallery count these videos after a run.
  The same goes for an IMM5 recording, a format of some video recorders, that holds HEVC.
- **EMF** (Windows Enhanced Metafile): drawn to a picture for the thumbnail
  and the viewer. Drawing one needs Windows; on macOS and Linux an EMF is listed
  with the error *EMF metafile - can only be rendered on Windows*.
- **iOS KTX GPU textures**: SplashBoard app-switcher snapshots and other Apple
  textures, including LZFSE-compressed and `AAPL` chunked variants.
- **Extension-less app-cache files**: content-sniffed by magic bytes (e.g.
  Snapchat's `SCContent` cache names files by hash with no suffix).
- **Snapchat `LZC` bundles**: Zstandard containers; the embedded image or video
  is extracted to `extracted/` and shown.
- **Property lists with a video or picture inside**: an iPhone app can keep a cached
  video under a video's name while the file is a binary property list that holds it
  (seen in Facebook's video cache). For a file named as a picture or video that turns
  out to be such a list, GLEAPP shows what is inside where that can be drawn or played.
  The entry stays the file in the evidence: its name, path, size, MD5, SHA1 and SHA256
  are the list's. The *Property list* line in the details pane, the report, the CSV/JSON
  export (`inside_info`) and LAVA says so and gives the size, MD5, SHA1 and SHA-256 of
  the inner file, the length the list states under `TOTAL_VIDEO_LENGTH` and, when the list holds
  more than one, how many (the largest video is the one shown). The media inside is
  often only the first part of the video, so there may be few key frames. Many lists
  hold a sound track and no picture track, and the error text says so. It also says when
  there is only a piece without its header or a header without picture data, when the
  list could not be read, and when it holds nothing GLEAPP reads. MD5, SHA1 and SHA256
  lists are matched on the list's hashes and on the inner file's: see section 11. The
  perceptual hash is that of the picture or video inside. In a case made with an earlier
  version, use **Retry failed files** to read them; `gleapp process --force` also redoes
  the few that the earlier version drew a false picture of.
- **Property lists whose names have no extension**: an iPhone keeps cached pictures and
  videos in these too. GLEAPP lists one when it finds a picture or video that it reads
  inside, and treats it as above: the MD5, SHA1, SHA256, name, path and size are the
  list's, and those of the file inside are in the *Property list* line. With several
  inside, the largest video is shown, or the largest picture when there is no video. A
  list with sound only, with a piece of a video that cannot be drawn, damaged, or larger
  than 256 MB is not listed, and neither is one with an extension GLEAPP does not know,
  such as `.plist`. In a case made with an earlier version, add the evidence again to get them.
- **Archives found inside a source**: see the next section.
- **ExoPlayer media caches**: the pieces an Android app's video cache splits a
  video into are joined back into one file; see below.

### Archives found inside a source

A `.zip`, `.tar`, `.tar.gz` (or a bare `.gz` / `.bz2` / `.xz`, or a `.tgz` /
`.tbz2` / `.txz`) or **`.7z`** sitting in a folder or on a walked E01 filesystem
is opened at ingest when *Expand archives found inside the sources* is ticked.
Archives nested inside archives are followed.

- Its image and video members are written to `extracted/<id>/` and registered as
  ordinary rows, named `<archive>/<member>`, linked back to the container.
- **The container file itself does not show in the gallery or in reports**; set
  the Type filter to *Archives* to see the list of them. It is still
  in the case (its own name, path, dates and hashes), so a report of that scope
  can account for every archive in evidence.
- **RAR** is recognized but not opened: GLEAPP has no RAR reader (they need an
  external `unrar` binary a self-contained build can't carry), so the container
  row is flagged so you know to extract it separately.
- Encrypted members (and password-protected `.7z`) are skipped and counted.
- Unticked, or on a case that was ingested earlier, use **Expand archives** in
  the sidebar (§16).

### Documents: PDF, web pages, MHTML and web archives

With *Extract media from documents* ticked at ingest, or **Extract media from
documents** run later from the sidebar, each **PDF**, **HTML** page (`.html`,
`.htm`, `.xhtml`), **MHTML** (`.mht`, `.mhtml`) and Safari **web archive**
(`.webarchive`) in the sources is kept as a container and the images and videos
inside it are registered, named `<document>/<item>` and linked back to it. A PDF
with no extension is recognized by its first bytes. A document inside an archive
is opened when that archive is.

- **PDF**: every image in the file, whether a page draws it or not, and every
  attached file (a video, a photo). A JPEG or JPEG 2000 image is stored in the PDF
  as the file it was, so it comes out **byte for byte** and its hashes can match a
  known-hash set. Any other image is stored as pixels; it is rebuilt as a PNG and
  named `…_rebuilt.png`, and **its hashes are GLEAPP's, not an original file's**.
  An encrypted PDF that opens without a password (only printing or copying
  restricted) is read. Images placed inline in a page's drawing instructions are
  not extracted.
- **HTML**: images and videos embedded in the page (`data:` addresses in `<img>`,
  `<video>`, `srcset` and CSS). An ordinary link to `photo.jpg` is not content;
  that file sits beside the page and is ingested on its own.
- **MHTML** and **web archives**: every image and video saved with the page, named
  from the address it was fetched from, plus anything embedded in the page itself.
  Byte for byte.
- Images under 32 pixels on a side (icons, bullets, spacers) are left out.
- **Details pane**: *Found in* names the document, *Where in it* says the page, the
  attachment or the saved resource, and *Copy* says byte for byte or rebuilt. **Show
  everything from this document** lists what came out of it.
- Office files (`.docx`, `.xlsx`, `.pptx`), OpenDocument, EPUB and Apple Pages,
  Keynote and Numbers files are zip files, so their images come out with **Expand
  archives**, as an archive's do.

### ExoPlayer media caches (Android)

Many Android apps play video through ExoPlayer, Google's media library, and keep
what they stream in its cache. One video is not one file there: it is split into
pieces named `<id>.<position>.<timestamp>.v3.exo`, spread over subfolders `0` to
`9` of the cache folder, and the address each video came from is kept in a
separate index, `cached_content_index.exi` in the cache folder or a table in the
app's `exoplayer_internal.db`. Older caches (`.v2.exo`, `.v1.exo`, which Meta's
apps still write) put that key in the piece's own name instead. On the Android
test images, Instagram, Snapchat, Reddit, X, Google Photos, Google Maps, Spotify,
Pinterest and others kept caches this way.

GLEAPP handles them at ingest, from a folder, an extraction archive, a disk image
or an archive found inside a source:

- **The pieces and the index files are kept as containers**, whatever their
  bytes look like, so they stay out of the gallery like any other container and
  are listed under *App cache pieces*. The first piece of an MP4 opens with a
  video header, and before this it was registered as a truncated video.
- **Each item's pieces are joined in order, from the start of the item, until the
  first gap**, into one file under `extracted/exoplayer/`. That file is an
  ordinary row, processed like any other video, linked to its first piece.
- **Details pane, report, CSV/JSON export and LAVA** carry an *App cache* line for
  it: the app folder the cache sat in, the key the index recorded (usually the
  address the app fetched it from), how many pieces and bytes were joined against
  the length the index recorded, and whether the result is **complete**,
  **partial** (the index recorded a longer length than the pieces hold),
  **stops at a gap** (a piece in the middle is missing), or has no length
  recorded. The last-written-or-read time is the one ExoPlayer put in the piece's
  name, from the device's clock. Search finds a video by its key.
- **The joined file is GLEAPP's, not the device's.** Its path names the cache
  folder and a name GLEAPP gave it, and no such file exists on the device. In the
  details pane, the list view and the HTML report its file path shows `»` in place
  of the last `/`, followed by an ⓘ whose tooltip reads *Derived: not a file on the
  device*.
- **Pieces after a gap are not joined**: without the bytes before them they cannot
  be placed in a playable file. They stay in the case as containers.
- **An item with no piece at position 0 is not joined**: nothing it holds can open.
- **An encrypted index** (`cached_content_index.exi` whose flag says so) names
  nothing; the pieces are still joined and the App cache line says the index was
  encrypted.
- A joined item that is neither an image nor a video (an audio track, an HLS
  playlist, a DASH manifest, or bytes with no recognisable header) is kept only
  when the source includes other files, the same rule as for archive members.
- **A DASH stream is joined from its manifest.** A DASH player fetches a stream
  as an initialisation segment and a list of media segments, and ExoPlayer caches
  each as its own item, with the manifest (MPD) it played from cached beside them.
  Where the manifest is cached, GLEAPP reads which items make up each stream and
  in what order, and joins the initialisation segment and the media segments, in
  the manifest's order, up to the first one missing or incomplete, into one file:
  *App cache* then names the manifest, the stream (type, codec, size, bitrate),
  and how many of the listed segments were joined. The segments it holds are not
  listed again on their own. Membership comes only from the manifest: segments
  whose addresses merely look alike are never joined.
- **Video and sound are separate DASH streams, and are also put together.** Each
  stream is joined into its own file, so the video alone is silent; the sound is
  kept on its own when the source includes other files, and each names the other.
  Where the manifest lists a cached audio stream beside a video, GLEAPP also writes
  one file holding the video and its sound, named `exoplayer_av_...mp4`, whatever
  the source's other-files setting. Nothing is re-encoded: the tracks' descriptions
  are rewritten into one header and every sample's bytes are copied unchanged, so
  the picture and sound are exactly what was cached. When the manifest lists two
  or more cached audio streams (two languages, say), which belongs with the video
  would be a guess, so every one goes in as its own audio track, in the manifest's
  order. They are marked the way ffmpeg marks alternative languages: one alternate
  group, only the first track enabled, so a player that honours the marking starts
  on the first and offers the others. *App cache* lists each audio track with the
  language the manifest declares for it (as written there, for example `en`), its
  bitrate and how many of its segments were joined; the track's own language field
  inside the file is copied from the cached stream unchanged. A stream stored as one
  file fetched in ranges (Reddit's `DASH_720.mp4` beside `DASH_audio.mp4`, for
  example) is already whole; *App cache* names the manifest that lists it and the
  other cached streams it lists, and it is combined with the audio the same way. A
  whole-file video or audio cut short at a gap is not combined, since it has no
  playable end; an audio left out that way is counted in the audit log. The silent
  video stays in the case as what was actually cached.
- An MP4 whose only track is sound is kept as audio, not as a video with no frames.
- **HLS streams are joined from their cached playlist.** HLS caches one segment per
  item, the way DASH does, and the playlist that lists them is cached beside them.
  GLEAPP joins a stream's initialization segment (`#EXT-X-MAP`) and then its
  segments in the playlist's order, up to the first one missing or incomplete, into
  one `exoplayer_hls_...` file: `.mp4` for fragmented MP4, `.ts` for an MPEG
  transport stream. Where a cached master playlist lists the video and its audio
  renditions, the video is also combined with the audio of its own AUDIO group, the
  same way as DASH; a transport stream already carries its sound and is not
  combined. A playlist with encrypted segments or byte ranges is not joined, and a
  subtitles playlist (WebVTT) is left as it is. On four of the five Android test
  images with a Twitter cache, its precache folder held each video's playlists and
  first segments but not the initialization segment they need, so nothing there
  could be joined.
- A DASH manifest described by a SegmentTemplate is not used.

A case ingested before this version did not keep the pieces, so re-ingest the
source to join them. **Expand archives** also runs the join on a case that
already holds the pieces.

### macOS sidecars (`._` files)

macOS sidecars are recognized and left out.

- **What they are:** copying a file onto a FAT or exFAT card, or onto most
  network shares, makes macOS write a second file named `._<name>` beside it,
  holding the resource fork and Finder info.
- **Why they look like images:** it takes the whole name of the file it belongs
  to, so `._holiday.jpg` ends in an image extension and holds no image.
- **What GLEAPP does:** it checks the bytes of any `._` file before believing its
  extension, and files one as **other** rather than as an image that then fails
  to decode. A card that has been in a Mac carries one per file, so without that
  check the error count reads as damaged evidence.
- A job spec that sets `include_other` keeps them all, and they are still
  recorded, as other.

### Bad files cannot stop a run

Native decoders that can crash on malformed data (video via OpenCV, GPU textures
via the Rust decoder) run in isolated child processes, so one bad file can't
take down the whole run; it's flagged with an error instead.

### Files with no decodable media

Some files a phone extraction or a VIC export hands you contain no decodable
media; the bytes just aren't there. GLEAPP labels each case plainly in the
**Error** column rather than showing a raw decoder exception, and still records
the MD5, VIC MediaID, size and other metadata:

| The Error column says | What it means |
|---|---|
| *Incomplete carve by the source tool* | The file name ends in `_partial` / `_embedded_N`. The triage tool that built the export tried to carve an image out of a parent file and only got its header. **The real image is in the parent file**; ingest that (e.g. the `com.snap.file_manager_*_SCContent_` directory from the extraction) and GLEAPP will unpack it. |
| *Truncated PNG / JPEG - file header only, no image data* | A valid signature and a few header bytes, then nothing. |
| *Truncated MP4* | The file ends inside one of its MP4 boxes, which the message names: the box declares more bytes than the file has left, so the rest of the file is missing. |
| *Proprietary app-asset container* | An app's own texture/filter format (e.g. AR make-up filters), not a standard image. |
| *Snapchat streamed-video fragment* / *fragmented-MP4 init segment* / *MP4 media data with no header* | A segmented download split across many files; no single file is a playable clip. GLEAPP joins ExoPlayer cache pieces itself (see above); other segmented caches are not joined. |
| *Not decoded: the computer that processed it had no HEVC decoder.* | There was nothing to decode the HEIC photo or the HEVC video with, which says nothing about the file. Date, camera and place are still read. With a decoder installed (see section 13), a new run or **Retry failed files** fills these files in. |
| *Damaged video: the file is cut short, about 371 of 743 frames are in it.* | The MP4 or MOV file ends before its own index does. The pictures come from the part that is there. |
| *Key frames not drawn: 1 of 6. ...* | The decoder of the computer could not read that many of the pictures it was asked for: they are damaged, or of a kind it does not support. If none could be drawn, another computer may be able to. A decoder does not notice all damage, so a picture that looks garbled may have no such note. |
| *Damaged photo: 40 of 48 parts could be read. The missing parts are striped.* | Part of a HEIC is damaged or missing. The thumbnail shows what could be read, with gray stripes over the rest. It is left out of visual stacks and near-duplicate clusters. |
| *Damaged picture: the file is cut short, about 48% of the picture is in it.* | Part of a JPEG or PNG is missing or damaged: the file ends early, its end holds only zeros, or its data has an error. The part that is there is shown, and the rest is empty or wrong. Not all damage is noticed: changed or missing data in the middle of a JPEG, for example, is not. |
| *This JPEG has no end mark. No missing part was found, but a small part or fine detail may be missing.* | The mark that closes a JPEG is not in the file. The picture can still be complete, but GLEAPP cannot rule out that the last few bytes, or fine detail of a large picture, are missing. The picture is shown. |
| *Not shown: needs about 10 GB of memory.* | GLEAPP decodes a picture only when that needs at most three quarters of the memory of the computer. The need is estimated from the picture's header before anything is decoded. Hashes, dimensions, date, camera and place are still read. On a computer with more memory, **Retry failed files** fills these files in. |
| *Too large to show: 1,000,000,000 pixels.* | The picture is above 800 million pixels. A JPEG above that is shown at an eighth of its width and height, which its details say; other formats are not decoded. |
| *Audio-frame fragment* / *gzip-compressed web-cache data* | Not an image or video at all, despite the extension. |

A video that holds both its MP4 header (`moov`) and its media data (`mdat`) but still
gives no frames is labelled *MP4 header and media data both present - no frames could be
decoded*; GLEAPP does not establish why.

## 14. Reports & exports

**Export report** opens a dialog: choose a **scope** (all, categorized only,
uncategorized only, **specific categories** where you tick exactly the ones you
want, or current selection) and one or more **formats**:

| Format | Contents |
|---|---|
| HTML report | a page (thumbnails embedded) with your case header, a "Report contents" breakdown, one card per image showing the fields you chose |
| CSV | full metadata, one row per file |
| JSON | the same data, structured; carries the case header too |
| KMZ | geolocated media for Google Earth / mapping tools: a zipped KML with a thumbnail (or video key frame) bundled for every placemark, so clicking a pin shows the picture at its location |
| MD5 list | one hash per row (also from the selection bar / right-click) |
| Project VIC JSON | the original VIC file with Category and Comments written back (Tags and Series are left as the file had them), keyed by MediaID and MD5 (VIC cases); Uncategorized and the categories you added are written as `null` |
| LAVA report | a project folder LAVA opens: the media, a location map for each geolocated file the basemap covers and an overview map drawn offline from the basemap you imported (§19), the video key frames, and the artifact tables. Takes minutes rather than seconds, so it runs as a job and the bar at the bottom follows it |

A finished LAVA report is also added to the history the LEAPPs share, so LAVA lists
it on its welcome page with the other LEAPPs' reports. That history is off until you
turn it on in the settings of iLEAPP, ALEAPP, RLEAPP, VLEAPP or DLEAPP. The entry is
the report's path, the time, and GLEAPP's name and version, kept in the settings
folder the LEAPPs share (`%APPDATA%\LEAPP` on Windows). **Clear All History** in any
of those five removes it.

Each part of the dialog (Which files, Format, Media, Maps, Report header,
Fields under each image) is a box you can fold by clicking its heading.
**Which files** and **Fields under each image** start open; the rest start
folded.

Filesystem / ingest times in the HTML and CSV are rendered in the case's
**timezone** (section 3), with the abbreviation shown (e.g. `2024-07-01 11:00
CDT`); the HTML header states which zone. **Captured (EXIF)** is left as
recorded. JSON keeps raw epoch seconds (UTC).

### HTML report options

When **HTML report** is ticked the dialog shows:

- **Report header**: *Agency*, *Case number*, *Item number*, *Examiner*,
  free-text *Notes*, and an *Agency logo* (pick an image; it is embedded in the
  report). These print as a banner across the top and are **saved with the
  case**, so they pre-fill next time.
- **Fields under each image**: tick the metadata you want beneath every
  thumbnail: file name, original name, path, device path, captured / file-
  modified / ingested dates, MD5 / SHA-1 / SHA-256 / pHash, dimensions, size,
  duration, camera, GPS, category, flags, notes, faces, skin ratio, source,
  **how recovered** (§16), the **recorded reading** a zone-less volume stored,
  MIME, VIC MediaID, known-hash, error. Default: **file name, captured date,
  MD5**; remembered per case. Empty fields are omitted from a card.

The HTML report is **grouped by category**: a "Jump to section" index at the
top links to each category's section (CAM, Child Exploitative, ...), each
section header has a back-to-top link. Each card's metadata starts
**collapsed** (click the file name / "expand all"). A control bar has two
switches: **Blur images** (on by default; hover for a clear look) and **Dark
mode**; both persist per browser. A third switch, **Grayscale**, shows the card
pictures without color (off unless the report was exported with it; locator maps
keep their color). Printing shows all metadata, unblurred images in color, light
mode.

The report also draws its own **location maps** from the active basemap
(§19), if one is imported and any files are geolocated: a **Locations**
overview near the top, and a small locator map on each geolocated card the
basemap covers. A file whose coordinates fall outside the basemap gets no map,
because one would render as an empty background with a marker on it; the note
under the overview counts those files, and the overview frames only the files
it drew. Those images are baked into the report file, so it stays
self-contained; the summary names the basemap and its hash so a reader can
obtain the same file and see the same map. The maps carry the place, water and
street names the basemap holds, where Pillow can supply a scalable font. Untick
**Draw location maps** in the Export dialog, or pass `--no-maps` to `gleapp
report`, to leave them out.

**ExifTool metadata** (off by default, saved with the case): **Include ExifTool
metadata** adds each file's ExifTool reading (§6) to its card, collapsed, grouped by
the categories ticked beneath it. A file with nothing in the ticked categories gets
no block. Files not read yet are read during the export, which takes longer and
makes the report larger. `gleapp report --exiftool` includes every category.

**Content Credentials** (off by default, saved with the case): **Include Content
Credentials** adds each picture's and video's reading (§8) to its card, collapsed.
Nothing is read during the export: a file not read says *Not read*.
`gleapp report --c2pa` does the same. The CSV always carries `c2pa_credentials`,
`c2pa_ai`, `c2pa_signer_stated`, `c2pa_generator`, `c2pa_source_types` and
`c2pa_actions`, and the JSON a `c2pa` object with the whole reading, for
pictures and videos (*Not read* and null until they are read). The LAVA report's
*Media Files* artifact carries *Content Credentials* and *AI Declared* for each
picture and video, and a *Content Credentials* artifact has one row per manifest
and per XMP statement, laid out as iLEAPP's and ALEAPP's C2PA artifact is; it is
left out when nothing read declared anything.

**Media** (dialog checkboxes, on by default, saved with the case; shown while
**HTML report** is ticked and **Metadata only** is not):

- **Include full-size images**: each original image is copied, byte for byte,
  into a folder beside the report named after it (`report.html` gets
  `report_media/`), and clicking a thumbnail opens it in a new tab. A format a
  browser cannot show (HEIC, TIFF, camera RAW, ...) is copied as it is, with a
  full-size JPEG of it beside it for the click to open; the card's details link
  to the original.
- **Include videos**: each original video is copied into the same folder; a play
  triangle marks video cards and clicking plays the video in a new tab. This is
  what makes a report's folder large.
- **Blur images by default**: sets whether *this* report opens blurred or not -
  baked into the file at export time. Whoever opens it can still flip the
  **Blur images** switch for their own viewing; that choice is never saved back
  into the file, so the next person to open it sees your chosen default again.
- **Grayscale images by default**: the same for the report's **Grayscale** switch,
  off unless ticked. `gleapp report --grayscale` does the same from the command
  line. Full-size copies opened from a thumbnail are the files themselves, in color.

Only the thumbnails are embedded, so the page itself stays small. Keep the page
and its `_media` folder together when you copy or hand over a report: the links
are relative, so they work wherever the two go, and nothing else. Exporting again
replaces the folder. CLI `report --thumbs-only` for thumbnails only, with no
folder.

### Metadata only (no images and videos)

For discovery, when the images and videos themselves cannot be handed over,
tick **Metadata only — no images and videos**, the first option in the
dialog's **Media** section. It applies to every format in that export:

- **HTML report**: every field you ticked, the categories, flags and location
  maps, with no thumbnail, full-size copy or video frame of any file, and no
  `_media` folder. The header gets an **Images** row stating that none are
  included, each card's metadata starts open, and there is no Blur switch.
- **KMZ**: the placemarks and their details, with no thumbnails.
- **CSV, JSON, MD5 list, Project VIC JSON**: unchanged; they never carry images.
- **LAVA report**: unavailable (greyed out) while the option is ticked, because
  a LAVA project is built around the media.

Outputs get a `_metadata` suffix (`report_metadata.html`,
`geolocation_metadata.kmz`, ...), so they never overwrite a report that carries
pictures. The choice is saved with the case, and while it is on the Media
section opens by itself when you open the dialog, so it is never hidden in a
folded box. An HTML export that writes no media folder also removes the
`_media` folder an earlier export of the same name left beside it. The
`reports/` folder can still hold earlier exports that do carry pictures, so
hand over the metadata-only files themselves, not the whole folder. CLI:
`gleapp report --no-media` (refused together with `--format lava`).

A **Report contents** breakdown near the top gives the file count for the
report's scope, split by type and by category (with a percentage and a color
key that matches your categories), a thin composition bar, known-hash matches,
and the case total. Outputs land in the case's `reports/` folder; scoped
exports get a filename suffix.

## 15. Autosave & snapshots

Every category, flag and note change is committed immediately (SQLite WAL). The
header shows "All changes saved · HH:MM" / "Saving..." / a retry prompt on
failure. A full timestamped copy of `case.gleapp` is snapshotted to `backups/`
every 10 minutes by default while there are unsaved-since-last-snapshot edits,
and always on close / case switch. The newest 20 automatic snapshots are kept; a
snapshot you save yourself is never removed automatically.

**☰ Menu → Case → Snapshots** opens a panel that lists every snapshot with its
date, label (`auto`, `manual`, or your text) and size:

- **Automatic snapshots**: every 10, 30 or 60 minutes, or off. Off still takes one
  when the case closes. The choice is saved with the case.
- **Save snapshot now**: makes one on demand, with an optional label. It stays
  until you delete it.
- **Delete**: removes the selected snapshot. This can't be undone.
- **Restore**: replaces the live case with the selected snapshot. The current
  state is written to a `pre-restore` snapshot first, so a restore is itself
  undoable; the case then reloads. Restore is blocked while a job is running.

## 16. Reprocessing and recovering deleted media

- **Retry failed files**: re-run processing on files with an error.
- **Re-scan for duplicates**: rebuild groupings only.
- **Re-check** (*Known hashes*): rebuild hash-set matches only.
- **Run face / skin screening**: face/skin pass only.
- **Expand archives** (*Archives and documents* section): appears when the case holds any
  `.zip` / `.tar` / `.gz` etc. Opens each one that has not been expanded yet
  and processes what comes out; **Re-check archives** re-opens them all (use
  after fixing a source that was unavailable). Archives are expanded at ingest
  only when *Expand archives found inside the sources* is ticked; use this when
  it was not, for a case ingested before that option existed, or after a
  partial run.
- **Extract media from documents** (*Archives and documents* section): goes back
  over the case's sources for the PDFs, web pages, MHTML and web archives an
  ingest without *Extract media from documents* left out, opens them, and
  processes what comes out. A document already opened is not opened again, so a
  second run adds nothing. The sources must still be where the case recorded
  them; one that is not is named in the result and skipped.

Each reports progress next to its own button. A full reprocess is available
from the command line: `gleapp process --force`.

### What can be carved

Only a **disk image** can be carved. A mobile extraction is an archive with a
list of members in it, so there is nothing to recover that listing it does not
already give you.

- **E01, SMART or Ex01 acquisition**: point at the first segment of the set.
- **AFF**: point at the `.aff`; for an AFD folder, at any `.aff` in it.
- **Apple disk image**: point at the `.dmg` or `.sparseimage`. For a `.dmg` that
  `hdiutil segment` split into `.dmgpart` files, point at the `.dmg` and keep the
  `.dmgpart` files beside it; a missing one is refused and named. For a sparse bundle,
  point at the `.sparsebundle` folder: on a Mac the file dialog lists it as one item,
  and on Windows or Linux use the folder button. An LZFSE-compressed `.dmg` is read
  by the vendored ewfprobe's own decoder (since 0.14.0), with nothing to install.
- **AFM and AFF4**: point at the `.afm`, with its raw files beside it, or at the
  `.aff4` (for a striped AFF4, at any of its files).
- **Virtual machine disk**: point at the `.vhd`, `.vhdx`, `.vmdk` or `.qcow2`. A
  differencing disk needs its parent beside it, and a VMDK descriptor its extents.
- **Raw image**: one file, or any segment of a numbered split set.
- **Encrypted Apple disk image or sparse bundle, encrypted AFF, or an E01, SMART or
  raw set FTK Imager encrypted with AD encryption**: point at it as above; GLEAPP asks
  for its password, or for one sealed to a certificate, its private key (§1). A
  BitLocker volume, encrypted APFS volume or LUKS container inside an image is asked
  about the same way.
- **Logical evidence**: EnCase's `.L01` and `.Lx01` and FTK Imager's `.ad1`. It holds
  copies of files rather than a disk, so its files are listed and read directly, and
  there is nothing to carve. Deleted AD1 entries are left out. Each file read is
  checked against the hash the evidence stores for it, and one that fails is not
  used; a relink or an unstage first reads in full each file the evidence holds directly. Encrypted logical
  evidence is refused with that reason, including an AD-encrypted set that turns out
  to hold it.
- An acquisition is recognized by its own signature and a raw image by what it
  holds, so the extension does not decide the format. An Ex01, L01 or Lx01 still has
  to keep its own extension to open.

### How to carve

- **At ingest**: tick *Recover media (filesystem records and carving)* on
  the launcher. The walk runs first, then the recovery, then everything is
  processed together.
- **Later**: open the sidebar's **Carving** section and click **Carve for
  deleted media** (it becomes **Carve again** once a source has been carved;
  re-running skips offsets already recovered). The bar at the bottom follows
  it, and the new files are hashed, thumbnailed and grouped when it finishes.
- **Command line**: `gleapp source carve <name>` for the whole image, or
  `--unallocated-only` to scope it, which the GUI always does. Follow it with
  `gleapp process` to hash and thumbnail what came back.

### Three origins

A disk image is **walked** at ingest: its filesystems are read file by file, so
every file keeps the name, path and dates the filesystem recorded. The
**deleted-media** pass is a separate thing you ask for. It adds what the walk
cannot reach, in two steps that produce different kinds of row, and the
difference matters in a report:

| Origin | Recovered by | Name | Dates |
|---|---|---|---|
| walked | reading a live filesystem | real name and path | NTFS created, modified and accessed; FAT32 and exFAT as recorded text |
| recovered | a deleted record that still named the file | **real name** (and folder, on flash) | NTFS created, modified and accessed; FAT32 and exFAT as recorded text; YAFFS2, JFFS2 and UBIFS modified |
| carved | a signature scan of raw bytes | none; filed under its byte offset | none, blank |

The deleted-record pass runs first, so a deleted file comes back with its name
rather than as a nameless carved twin, and the offsets it recovered are handed
to the carver to skip.

### Files a volume does not hold in full

A walked file's recorded size is not always what the volume stores for it. On
NTFS and APFS the reader can tell, and GLEAPP registers and copies what the
volume holds:

- **An online-only cloud placeholder** (OneDrive Files On-Demand, for one)
  keeps the file's name, size and dates on the volume and none of its content,
  which is with the provider. It is listed with **no copy, no hash and no
  thumbnail**, and its row says *online-only cloud placeholder* with the size
  the volume records and the bytes it stores. The Sources panel counts them,
  the error filter lists them, and **Retry failed files** leaves them out,
  since there is nothing to retry. The row shows that a file of that name,
  size and dates was in that folder. Its content was never in the image.
- **A sparse file** reads at its recorded length, with zeros where the volume
  stores nothing. When media is copied into the case, runs of zeros are
  written as holes, so the copy can take less room than its length. How much
  less depends on the filesystem the case is on, and the bytes are the same
  either way.
- **A file the volume holds under several names** (hard links) is one file.
  It is copied into the case once and the other names are linked to that copy.
  Each name keeps its own row.
- **A file Windows compressed** with NTFS compression, or with the XPRESS
  compression of the Windows overlay filter, is read as its content. One
  compressed with the overlay's LZX is not decoded. It is reported as not read
  rather than written out as zeros.
- **Copying is checked for room first.** Before media is copied in from a disk
  image, at ingest or later with **Copy into case**, the room the copies need
  is added up and compared with the free space on the case's volume. A copy
  that does not fit is refused before anything is written. If the volume fills
  anyway, the copy stops and says so.

Not tested, because no sample was available: a placeholder that still holds
part of its content, and an APFS file marked dataless.

### Recovering from deleted records

For NTFS, FAT32, exFAT, YAFFS2, JFFS2 and UBIFS: a deleted file whose record
still names it is recovered with its **real name**.

| Filesystem | Record used | What comes back |
|---|---|---|
| NTFS | the MFT entry | real name **and** the created, modified and accessed times the record holds, as real instants (FILETIME is UTC based). The only way to recover a *resident* file: one small enough to live inside the record, which a carve of free space can never reach because it never occupied a cluster. |
| FAT32 | the deleted directory entry | real name (the delete overwrites the first character of a short 8.3 name, shown as `_`; a long name is rebuilt in full). Read on the assumption it lay in one cluster run, since delete zeroes the chain. Its dates are read, but FAT32 stores a wall clock with no zone, so they are carried as recorded text and the instant columns stay blank. |
| exFAT | the deleted directory entry | real name. A single-run file is read exactly as recorded; a fragmented file is followed along the chain it kept; one whose chain was cleared is refused rather than read on a guess. Dates as FAT32: read, carried as text, no instant. |
| YAFFS2 | the file's headers and pages, which stay on the flash until garbage collection erases their block | real name and the folder it was in. YAFFS reuses object ids, so an earlier file a reused id held can come back as well, as its own copy. The modified time, as an instant (Unix time); YAFFS stores no created time. |
| JFFS2 | the file's nodes, including those NOR flash marks obsolete | real name and folder, from the newest directory entry that named it. The modified time, as an instant. |
| UBIFS | the file's inode, data and directory-entry nodes still in the volume, inside UBI or on its own | real name and folder. The modified time, as an instant. Only the blocks the volume maps now are read, not older copies UBI may still hold. |

- **Zone-less times are never turned into instants.** They are carried as
  recorded text (§3). A **walked** FAT32 or exFAT file, the ordinary case,
  works the same way.
- **A file a later one has taken a cluster from is refused.** On NTFS, FAT32
  and exFAT, a file is recovered only while its clusters are still free. A
  free cluster may since have held another file that was deleted in turn, and
  when that file's own record has been overwritten too, nothing on the volume
  shows it, so a recovery read from clusters is a candidate. The reader labels
  FAT32 and exFAT recoveries: on those recovered with this version or later,
  **How recovered** says *content unverified* in the report and in LAVA, the
  list view's column adds *unverified*, and the details pane shows it under
  *Recovered content*. An NTFS
  recovery read from clusters has the same limit and no label. On a FAT32
  volume with cluster numbers of 0x10000 or more, an entry marked deleted whose
  stored high word is zero is refused unless its low word identifies exactly
  one cluster. On flash, a file is recovered only
  while every page or block its size needs is still there; an erased block and
  a hole that was never written look alike, so either one refuses the file
  rather than filling it with zeros.
- **YAFFS1 is not recovered.** It orders the copies of a page only by a 2-bit
  serial number, which cannot say which copy a deleted file last held.
- **Recovered files are always copied into the case**, because a deleted file
  is not one contiguous run the way a carved hit is, and a resident one is not
  on the disk as a run at all.

### Recovering by carving

The space no volume claims is scanned for image and video signatures,
recovering files no surviving record names.

- A carved file has **no name, path or date of its own**. It is filed under the
  byte offset it was found at, in sixteen hex digits (`0000000000404400.jpg` is
  offset 4,211,712), and its date columns are blank.
- Carved files are read back on demand by seeking to that offset, so the
  acquisition has to stay where the case recorded it.
- **Eleven signatures and nothing else**: JPEG, PNG, GIF, WebP, HEIC/AVIF, TIFF
  and BMP as images, AVI, MP4/MOV/3GP, Matroska/WebM and Ogg with Theora as video.
  No audio (GLEAPP has no audio kind), and no documents, archives or databases,
  which mediacarve can carve but GLEAPP does not ask it for.
- Each kind has a size ceiling so a false header cannot claim the rest of the
  disk (64 MB for JPEG, PNG, WebP and HEIC, 32 MB for GIF, 1 GB for BMP, 4 GB for
  TIFF and for video) and a floor so a header with nothing behind it is not
  reported as a file.
- A carved file never runs past its ceiling, the end of the image or, in a
  scoped carve, the end of the free run it was found in. One cut at any of those
  is the start of a file and not the whole of it.

### What you can and cannot say about a carved file

- It reads no filesystem, so it cannot tell you whether the bytes were a live
  file or a deleted one. With a scoped carve you know they sat in space no
  volume claimed at acquisition, which is a real statement and not the same as
  "the user deleted this".
- It finds contiguous files, so a fragmented file recovers only as far as its
  first fragment. That is why a carved image can render half way down and then
  turn to garbage.

### Which filesystems can do what

The walk reads twenty-five kinds, but the other two passes need more of a
filesystem than the walk does:

| Filesystem | Walked | Deleted records | Free space, for scoping |
|---|---|---|---|
| NTFS, FAT32, exFAT | yes | **yes** | yes |
| FAT16, FAT12 | yes | no | yes |
| HFS+, HFSX, APFS, F2FS | yes | no | yes |
| ext2 / ext3 / ext4 | yes | no | **no** |
| QNX4, EFS, ETFS, IFS | yes | no | **no** |
| SquashFS, JFFS2, UBI, UBIFS, YAFFS1, YAFFS2 | yes | no | **no** |
| XFS, Btrfs | yes | no | yes |
| ReFS | yes | no | **no** |

So on a Mac or Linux acquisition nothing comes back with its name, and on a
disk holding any volume that cannot report its free space the scan falls back
to the whole image rather than leaving part of the disk unread. One ext4
partition on a dual-boot disk is enough to do that.

### How much of the disk is read (scoping)

- A signature inside an allocated run belongs to a file the directory tree
  already names and the walk already registered. Scanning only the space no
  volume claims is far less work and far better material.
- The **gallery always scopes**; the command line does not unless you ask.
- A whole-image carve is not a mistake, it is a different question. It is the
  only way to reach a resident NTFS file as a carved hit, and on a used disk
  most of what it adds is resources embedded inside live files.
- Space outside every volume the reader can name is unclaimed too: the start of
  a partitioned disk, a partition whose filesystem it does not recognise, and
  whatever lies past the last partition. An image with no volume it can name at
  all is scanned from end to end.
- If any volume cannot report its free space, the whole image is scanned. If
  every volume reports and together they claim every byte, nothing is carved:
  a full disk does the smallest scan rather than the largest.
- The case records what was scanned, per source, so you can say afterwards how
  much of the disk was read and in how many runs.

### Raw images compared with E01

- An E01, Ex01 or AFF carries the acquiring tool's own hash of the disk when the
  tool recorded one, and a raw image carries none. So a raw source is identified, when it is relinked or its copies
  dropped, by its size and a hash of its first and last 4 MiB, which tells two
  images of one size apart and no more. Because that says nothing about the
  middle of the disk, relinking it or dropping its copies also reads back every
  file the case has already hashed, and is refused if any of them has changed
  or cannot be read. That is one read of every hashed file, so it takes longer
  the more the case holds.
- An Apple disk image records checksums of its stored data but no hash of the
  disk, so, like an acquisition that recorded none, it is identified by its size
  when it is relinked or its copies dropped, and its hashed files are read back
  the same way.
- An image whose partition table describes a volume larger than the file holds
  (a split set with its later segments missing, or a truncated image) is walked
  as far as it goes, and the Source panel says which volume is not all there.

### Seeing the result

- **Source panel**: *N walked · K recovered from deleted records · M carved*.
- **How recovered** filter in the sidebar (§8): *Walked, still listed*,
  *Recovered from a deleted record* or *Carved from unclaimed space*.
- **Reports** carry it in the same words, so the distinction survives the
  handover: **How recovered** is a field you can tick under each image in the
  HTML report, `origin` is a CSV column, and the LAVA project gives it a column
  of its own. A row from a folder or an ordinary archive leaves it empty,
  because the question only has an answer for an acquisition.

## 17. Keyboard shortcuts

| Key | Action |
|---|---|
| `0`-`4` | categorize the selection with that VIC code (0 = Non-pertinent) |
| `5` | clear category (Uncategorized) |
| `6`-`9` | your own categories, in order |
| `F` | find similar images to the focused file |
| `H` | hex view of the focused file |
| `I` | toggle the details pane |
| `B` | blur / unblur all media on screen |
| `G` | grayscale on / off for all media on screen |
| `A` | select all on the page |
| `←` `→` | move the selection (gallery); scroll the columns (list view) |
| `↑` `↓` | move between rows (list view) |
| `PgUp` `PgDn` | previous / next page |
| `Ctrl`+`Home` / `End` | first / last page |
| `?` | open this manual |
| `Esc` | close menus, dialogs and the viewer |

## 18. Data & privacy

GLEAPP runs entirely on your machine and makes no network requests of its own;
even the maps are drawn from a basemap file you import (§19), never from a tile
server. On Windows the desktop window is drawn by Microsoft's WebView2 Runtime:
GLEAPP turns off its SmartScreen checks and keeps its crash reports on the
machine, and the runtime still collects the diagnostic data Windows collects
for it, which the Windows **Diagnostic data** setting governs in part and an
application cannot turn off. `gleapp web` in your own browser does not use
WebView2. Ingested
evidence is only ever read; all output is written inside the case folder and
the per-user config / hash store under `%APPDATA%` and `%LOCALAPPDATA%`, with one
exception: when the history the LEAPPs share is on, the path of each finished LAVA
report is added to it (§14).
Examiner actions (categorize, snapshot, import, re-match, VIC import,
**hash-stash add / merge / clear**) are recorded in the case audit log for
defensibility. GLEAPP does not bundle, and cannot identify, any illegal
content; it identifies *known files* (via hashes you supply, including your
own **local hash stash**) and surfaces *signals*, and the categorization is
always your professional judgment.

The **local hash stash** (section 12) contains MD5 hash values only, no file
content, names or paths, of files you put in notable categories. It never leaves your
machine unless you explicitly **Export** it or point it at a shared location.

## 19. Maps (offline basemaps)

GLEAPP ships no map data and fetches none itself, so a subject's coordinates never
reach a server somebody else runs. Import a basemap file once, with
**☰ Menu → Reference → Maps**, and the gallery and the reports draw maps from
it, entirely offline: GLEAPP copies the file under its own data folder and
records its SHA-256.

### Quick start

1. **Make a map file (once).** Do this on any computer with internet, not the
   review workstation. The simplest way is **GLEAPP Map Downloader**
   (<https://github.com/abrignoni/GLEAPP-MapDownloader>): download it for your
   system, pick an area and a detail level in its window, and click
   **Download**. It needs nothing else installed. Or use Protomaps' own tool:
   - Download the `pmtiles` tool from
     <https://github.com/protomaps/go-pmtiles/releases> and unzip it (on
     Windows you get `pmtiles.exe`). Nothing to install.
   - Get your area's box: on bboxfinder.com, draw a rectangle around your area.
     It gives four numbers, in the order west, south, east, north.
   - From the tool's folder, run this with a recent date and your numbers:

     ```bash
     pmtiles extract https://build.protomaps.com/20260902.pmtiles case-area.pmtiles --bbox=-77.12,38.79,-76.90,38.99
     ```

     On Windows use `pmtiles.exe`. Keep the `=` right after `--bbox`, with no
     space.
2. **Import it.** **☰ Menu → Reference → Maps → Import basemap file…**, or
   `gleapp maps import case-area.pmtiles`. The first basemap imported becomes
   the active one.
3. **See it.** Click a file with GPS to see its map in the details pane, or use
   **Maps → Show current filter on the map** to plot every geolocated file that
   matches your filters.

**Street names need zoom.** The map draws major-road names from zoom 11 and
minor-road names from zoom 15, so a file cut with a low `--maxzoom` (for example
10) shows city names but no street names. Leave `--maxzoom` off for full detail
(zoom 15). Cut only the area your case is in: a metro area is about 28 MB, and a
whole continent is far larger.

**Example: all of North America.**

```bash
pmtiles extract https://build.protomaps.com/20260902.pmtiles north-america.pmtiles --bbox=-170,7,-50,84 --maxzoom=10
```

- The box covers Canada, the US, Mexico, Central America and the Caribbean. It
  leaves out the far western Aleutian Islands and eastern Greenland, and takes
  in the northern tips of Colombia and Venezuela.
- Cut to zoom 10, this came to about 980 MB. It shows cities, regions and major
  features, but no street names.
- GLEAPP keeps its own copy of the file when you import it, so leave room for
  both.
- For street names where your evidence is, also cut that area at full detail
  (without `--maxzoom`), import it, and pick it as the active basemap. Only one
  is active at a time, so switch between the two in the Maps list.

### Where the coordinates come from

A file appears on a map only when it already carried coordinates, and there are
two ways they reach the case:

- **EXIF GPS tags on an image**: `GPSLatitude` / `GPSLongitude` with their
  reference letters, converted from the degrees, minutes and seconds the tag
  holds and stored rounded to seven decimal places.
- **A Project VIC import** (§1): the `Lat/Lon` pair where the entry has one,
  otherwise the separate `Latitude` / `Longitude` rows with their references.

Location is not read out of video containers, so every mapped file is an image
with a GPS tag or a row a VIC file gave coordinates to. A file with no GPS tag
is absent from the map and from the KMZ, which is an absent tag rather than an
absent location. And the coordinates are where the recording device wrote that
it was, which is not the same claim as where the device was.

### Getting a basemap

Two formats are accepted:

- **`.pmtiles`** (recommended): a region cut from a Protomaps planet build.
  GLEAPP Map Downloader
  (<https://github.com/abrignoni/GLEAPP-MapDownloader>) cuts one from a window,
  reading only the tiles inside the area, with builds for Windows, macOS and
  Linux. Both it and the `pmtiles` tool read Protomaps' server, which sees the
  area you ask for, so run them on a computer that is not the review
  workstation. To use the `pmtiles` tool instead, install it from
  <https://github.com/protomaps/go-pmtiles/releases>, pick a recent build
  (`https://build.protomaps.com/YYYYMMDD.pmtiles`), and cut your area with a
  bounding box in decimal degrees, west, south, east, north:

  ```bash
  pmtiles extract https://build.protomaps.com/20260902.pmtiles dc.pmtiles --bbox=-77.12,38.79,-76.90,38.99
  ```

  Write the box with the `=`, because a western longitude starts with a minus
  sign and the shell would otherwise read it as another flag. That reads only
  the tiles inside the box, at every zoom level from 0 to 15. The box above comes
  out at about 28 MB, and all of Puerto Rico
  (`--bbox=-67.30,17.85,-65.20,18.55`) at about 70 MB. Add `--maxzoom=13` for a smaller file when street-level detail is
  not needed.
- **`.mbtiles`** (raster): a fallback for a map you already have, made with
  QGIS, MapTiler Desktop or a GIS shop's own tooling. Vector MBTiles are not
  accepted, since they would need a second style, second fonts and second
  sprites for a format `.pmtiles` already covers.

Cut the box wide enough to hold the coordinates in the case. A file outside it
gets no map, and the reports say so rather than drawing an empty square.

### Importing and switching

**☰ Menu → Reference → Maps**, then **Import basemap file…**, or `gleapp
maps import area.pmtiles`. GLEAPP copies the file under its data folder and
hashes it in the same pass; your original is not moved or modified. The first
basemap imported becomes the active one, and the panel lists every basemap with
its format, zoom range, size, SHA-256 and attribution, with a radio button to
pick the active one and **Remove** to delete GLEAPP's copy.

Basemaps live at `%LOCALAPPDATA%\GLEAPP\basemaps\` (macOS
`~/Library/Application Support/GLEAPP/basemaps/`, Linux
`~/.config/GLEAPP/basemaps/`),
each as the copied file plus a small `.json` sidecar holding what the panel
shows. They belong to the machine rather than to a case, so one import serves
every case, and none of the `maps` commands need `-c`.

| Command | Does |
|---|---|
| `gleapp maps list` | every basemap with format, size, zoom range and SHA-256; `*` marks the active one |
| `gleapp maps import FILE` | copy it in and hash it; `--name NAME` files it under your own name |
| `gleapp maps use NAME` | make that one active |
| `gleapp maps remove NAME` | delete GLEAPP's copy; your original file is untouched |

### Using the map in the gallery

Tick **Has GPS** under **Location** in the filter panel (§8) to work with the
geolocated files alone. **Maps** → **Show current filter on the map** then
plots every geolocated file matching your current filters on one full-screen
map, framed to fit them, up to 5,000 points; the header says how many, and says
so when there were more than it drew. Clicking a point opens a popup with the
file's thumbnail and a **Details** button, either of which takes you to that
file. The details pane (§6) carries the same map for one file, with a **⤢ Full
size** button, above the GPS row and its **Copy** button.

### Coverage: a file outside the box gets no map

Before drawing a locator, GLEAPP asks the basemap whether it holds a tile at
that point, and skips the file when it does not: an uncovered point would render
as a background color with a marker on it, which reads as a real place with
nothing around it. The HTML report and the LAVA project both skip those files
and both count them, so two reports built from one case agree.

A card with no locator map therefore means the basemap does not cover it, no
basemap is imported, the 400-file cap was reached, or the draw failed, and the
report names which. It never means the location is unknown: the coordinates are
still on the row, in the CSV and JSON exports, and in the KMZ. The KMZ holds
placemarks and bundled thumbnails and no map of its own, so it needs no basemap
and shows every geolocated file wherever it sits.

### What the reports carry

The HTML report embeds a **Locations** overview and a locator on each covered
geolocated file, with a note counting the files that got none and why (§14). The
LAVA project carries a **Media Locations** artifact with a Map column, a
**Location Overview** artifact, the basemap name and hash on Device Info, and the
same tally on its Screen Output page. Both name the basemap and its SHA-256, so
a reader can obtain the same file and see the same map. **Draw location maps** in
the Export dialog, or `gleapp report --no-maps`, leaves them out.

### What the mapping does not do

No geocoding, so no addresses and no place-name lookups in either direction. No
tracks or paths, only points. No marker clustering, so a thousand files in one
city are a thousand overlapping markers until you zoom in. No location from
video. And nothing is fetched: no tile server, no CDN, no font server, and the
OpenStreetMap credit is plain text rather than a link, because a link would be
the one outbound address on the page.

### Licenses

The Protomaps builds are OpenStreetMap data under the ODbL, and the map shows
"© OpenStreetMap contributors" as that license asks. A basemap whose metadata
names no source is credited "Basemap supplied by the examiner" rather than
guessed at. MapLibre GL JS and PMTiles are BSD-3-Clause; the PMTiles
specification is public domain; the Noto Sans glyphs are under the SIL Open
Font License. All of it is vendored under `gleapp/web/static/maps/` with its
license texts, and the page loads nothing else.

## 20. Credits & acknowledgments

GLEAPP stands on a lot of other people's work.

The GLEAPP logo is by Kevin Pagano.

The table below names each component. The full licence texts travel inside the build,
because that is what most of these licences ask for: open **Help -> Third-party
notices**, or `/notices` in the browser. The file carries GLEAPP's own MIT licence,
the vendored readers, the face models, the map code, styles and fonts, and every
bundled package's text, and it is assembled at build time from the packages the
build actually contains rather than kept by hand (`tools/make_notices.py`). A build
is refused if a bundled package has neither a licence text nor a declared licence.

This product includes software developed by SecureAuth Corporation
(https://www.secureauth.com/) and Fortra (https://www.fortra.com).

### Libraries GLEAPP is built on

| Component | What GLEAPP uses it for | Authors / project | License |
|---|---|---|---|
| **Python** | the runtime | Python Software Foundation | PSF |
| **Pillow** | image decode/encode, thumbnails, EXIF read | Jeffrey A. Clark & contributors, a fork of PIL by Fredrik Lundh | HPND (PIL license) |
| **heicreader** | HEIC / HEIF decoding, through the decoder of the computer | Alexis Brignoni | MIT; its own notices list the code its helper program is built from |
| **OpenCV** (`opencv-python-headless`) | video decode & key-frame sampling, color-space ops, DNN inference | OpenCV team; PyPI wheels by Olli-Pekka Heinisuo | Apache-2.0. The wheels bundle FFmpeg: LGPL-2.1 on Windows, GPL on macOS, so the macOS build takes OpenCV from conda-forge with FFmpeg pinned to its LGPL build (see the README). The downloads carry GLEAPP's own build of FFmpeg's codec library, without an HEVC decoder ([source and settings](https://github.com/abrignoni/gleapp-video-library)) |
| **NumPy** | array math behind hashing and screening | NumPy developers | BSD-3 |
| **ImageHash** | aHash / pHash / dHash perceptual hashes: the basis of *find similar*, visual-duplicate stacking and near-duplicate clustering | Johannes Buchner | BSD-2 |
| **texture2ddecoder** | GPU-texture decode (ASTC / PVRTC / ETC / BCn, KTX) | Rudolf Kolbe (K0lb3) | MIT |
| **pyliblzfse** + **LZFSE** | decoding Apple LZFSE-compressed assets | Ivan Kozík (bindings); LZFSE by Apple Inc. | BSD-3 |
| **python-zstandard** + **Zstandard** | decoding Zstd-compressed assets | Gregory Szorc (bindings); Zstd by Meta / Yann Collet | BSD-3 |
| **py7zr** (+ pyppmd, pybcj, inflate64, brotli, pycryptodomex) | reading `.7z` archives found inside a source | Hiroshi Miura & contributors | LGPL-2.1 (py7zr) / MIT / BSD |
| **argon2-cffi** (+ argon2-cffi-bindings) | Argon2 key derivation, to open a LUKS2 container | Hynek Schlawack & contributors | MIT |
| **pypdf** (+ pycryptodome) | reading the images and embedded files inside a PDF, including an encrypted one | Mathieu Fenniak & contributors; pycryptodome by Helder Eijs | BSD-3 / BSD-2 and public domain |
| **Flask** and the **Pallets** stack (Werkzeug, Jinja, Click, MarkupSafe, ItsDangerous, Blinker) | the local review-gallery server | Pallets, Armin Ronacher & contributors | BSD-3 |
| **tzdata** / **IANA Time Zone Database** | timezone conversion and DST for the display-timezone setting | IANA (data, public domain); PyPI packaging by the CPython team | Public domain / Apache-2.0 |
| **SQLite** | the case database, via Python's `sqlite3` | D. Richard Hipp & the SQLite team | Public domain |
| **pywebview** | the native desktop window in the offline build | Roman Sirokov & contributors | BSD-3 |
| **MapLibre GL JS** | draws the offline map in the gallery | MapLibre contributors | BSD-3 |
| **PMTiles** + **pmtiles.js** | the single-file tileset format the basemap is read from | Protomaps | Specification public domain; reference code BSD-3 |
| **Protomaps basemap style** & sprites | the map's look | Protomaps (sprite icons derived from the MIT-licensed tangrams/icons) | BSD-3 code; the style design is CC0 |
| **Noto Sans** | the map's label glyphs | Google | SIL Open Font License |
| **OpenStreetMap** | the data in a Protomaps basemap you import | © OpenStreetMap contributors, credited on the map as the license asks | ODbL |
| **Microsoft Edge WebView2 Runtime** | the webview the desktop window uses on Windows. Ships with Windows and is **not** bundled | Microsoft | proprietary, not redistributed |
| **WebView2 SDK assemblies** | bundled by pywebview: `Microsoft.Web.WebView2.Core.dll`, `.WinForms.dll` and `WebView2Loader.dll`, byte-identical to NuGet `Microsoft.Web.WebView2` 1.0.3856.49 | Microsoft | BSD-3-Clause, text carried in the notices |
| **PyInstaller** | building `GLEAPP.exe` | the PyInstaller Development Team | GPL-2.0 with bootloader exception |
| **pytest**, **piexif** | development and tests only, not shipped | Holger Krekel & pytest-dev; hMatoba | MIT |
| **pillow-heif** | development only, not shipped: writes the HEIC test fixture | Alexander Piskun | BSD-3 source; GPLv2 wheels (x265) |

The web UI is hand-written vanilla JavaScript and CSS: no front-end framework,
no bundler, no web fonts, nothing loaded from a CDN.

### Find similar, similar content (section 9)

**DINOv2-small** (Maxime Oquab et al., Meta AI, "DINOv2: Learning Robust Visual
Features without Supervision", 2023), Apache-2.0: Meta's `facebook/dinov2-small` weights
(Hugging Face revision `ed25f3a3`), converted to ONNX for GLEAPP
(`gleapp/models/dinov2_small.onnx`). The licence text ships beside it at
`gleapp/models/LICENSE-dinov2`, as the licence requires.

### Face / skin screening (section 10)

- **YuNet**: the bundled face detector (`face_detection_yunet_2023mar.onnx`,
  ~230 KB). A lightweight face-detection CNN by **Shiqi Yu**, **Wei Wu** and
  **Yuantao Feng**, distributed through the **OpenCV Zoo** project (MIT
  license). GLEAPP runs the March-2023 model on the CPU through OpenCV's DNN
  module. The full license text ships alongside the model at
  `gleapp/models/LICENSE-yunet`, as the license requires.
- **SFace**: the bundled face-recognition model that powers "find matching
  faces" (`face_recognition_sface_2021dec.onnx`, ~39 MB). Contributed by
  **Yaoyao Zhong** (based on the SFace loss described in Zhong et al.,
  ["SFace: Sigmoid-Constrained Hypersphere Loss for Robust Face
  Recognition"](https://github.com/zhongyy/SFace)), with the ONNX conversion
  by **Chengrui Wang**, distributed through the **OpenCV Zoo** project under
  the **Apache License 2.0**. GLEAPP runs it on the CPU through OpenCV's DNN
  module and never sends a face or its embedding anywhere; matching happens
  entirely inside the case. The full license text ships alongside the model
  at `gleapp/models/LICENSE-sface`, as the license requires.
- **Haar cascade** fallback (`haarcascade_frontalface_default.xml`): trained
  by **Rainer Lienhart**; ships inside OpenCV.
- **Skin-tone ratio** uses no model: it is a plain HSV + YCrCb color-range
  measurement, the classic approach from the skin-detection literature
  (e.g. Kovač, Peer & Solina, 2003).

### Similarity search & de-duplication (section 9)

*Find similar*, visual-duplicate stacking (**≈ N**) and near-duplicate
clusters are built on **ImageHash**'s perceptual hashes (pHash / aHash /
dHash). The perceptual-hash / pHash idea itself is owed to **Neal Krawetz**
("Looks Like It") and **Christoph Zauner** (pHash.org). The rest, Hamming-
distance ranking, the LSH-banding that keeps near-dup clustering out of
O(n²), and per-key-frame video matching, is GLEAPP's own code, no extra
library.

### Disk-image reading & Android storage views (sections 1 & 16)

Reading a **disk image** (walking its filesystems, joining a split raw set,
carving deleted media, and the storage-view collapsing that folds one Android
photo's several mount-point copies into a single row) is built on tools **Alexis Brignoni**
wrote for this purpose and vendored verbatim under `gleapp/vendor/` (each with
its own license file, `gleapp/vendor/LICENSE-<name>`):

- **[qnxprobe](https://github.com/abrignoni/qnxprobe)** reads the filesystems
  inside an acquisition (NTFS, APFS, HFS+, ext, F2FS, FAT32, exFAT and more),
  finds the partitions, and joins the numbered segments of a split raw image.
- **[ewfprobe](https://github.com/abrignoni/ewfprobe)** presents an EnCase/EWF
  (`.E01`, `.s01`), EWF2 (`.Ex01`), AFF, AFM, AFF4 or Apple (`.dmg` and its
  `.dmgpart` files, `.sparseimage`, `.sparsebundle`) acquisition, or a virtual
  machine disk (`.vhd`, `.vhdx`, `.vmdk`, `.qcow2`), as a seekable disk image,
  reconstructing chunks across segments; qnxprobe imports it to open one.
- **[mediacarve](https://github.com/abrignoni/mediacarve)** scans unallocated
  (or whole-disk) space for image/video signatures when a carve is requested.
- **[exoprobe](https://github.com/abrignoni/exoprobe)** reads the media caches
  Android apps keep through ExoPlayer, joins each cached item's pieces and each
  DASH stream's segments, and puts a video and its audio into one MP4.
- **[c2pareader](https://github.com/abrignoni/c2pareader)** reads the Content
  Credentials (C2PA) and IPTC digital source type a picture or video declares,
  without verifying them. iLEAPP and ALEAPP vendor the same file. It was called
  c2paprobe up to v0.1.1, the version GLEAPP v2026.5.6 recorded as its reader.

All five are MIT licensed, © Alexis Brignoni. GLEAPP's Android storage-view
table (`gleapp/storage_views.py`), which knows that credential-encrypted,
device-encrypted and shared storage never collapse together, is ported from
**ALEAPP**'s `scripts/artifacts/storagePathViews.py` (also Alexis Brignoni,
MIT license).

### Data standards & reference data (you supply these, none are bundled)

- **Project VIC**: Project VIC International. GLEAPP's locked category scheme
  (codes 0-5) is the Project VIC 2.0 (US) VICS data model, and GLEAPP reads
  and writes the Project VIC JSON case format.
- **NSRL RDS**: the National Software Reference Library Reference Data Set,
  produced by **NIST** (public domain). GLEAPP imports it; it does not
  include it.
- **CAID**: CAID-style CSV hash-list handling follows the UK Home Office Child
  Abuse Image Database export layout.

### Inspiration

GLEAPP is part of the **LEAPP** family of open-source forensic parsers,
alongside **ALEAPP**, **iLEAPP**, **RLEAPP** and the rest, the project started
by **Alexis Brignoni** and built by a large community of contributors. GLEAPP
carries on that project's naming, design and philosophy.
