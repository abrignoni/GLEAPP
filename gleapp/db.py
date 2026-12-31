"""SQLite case database: schema and thin helpers.

One case == one SQLite file (default ``case.gleapp`` in the case directory).
Everything the pipeline learns about a file lives here so runs are resumable and
the web UI is just a reader/writer over the same database.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from . import regions, vicdetails
from .vendor import exoprobe

SCHEMA_VERSION = 18

# Bits of files.hashset_mask: which kinds of source matched a file. A file that
# matched two places carries both bits, so a filter can ask for either or both.
MATCH_VIC = 1        # a Project VIC hash set
MATCH_STASH = 2      # the examiner's local hash stash
MATCH_OTHER = 4      # any other notable set (a CyberTip list, CAID, ...)
MATCH_GOOD = 8       # a known-good set (NSRL)
MATCH_BIT = {"vic": MATCH_VIC, "stash": MATCH_STASH, "other": MATCH_OTHER,
             "good": MATCH_GOOD}


def source_like(name: str) -> str:
    """The LIKE fragment that finds ``name`` in a ``hashset_sources`` JSON value,
    for use with ``ESCAPE '!'``. The sources are written with
    ``ensure_ascii=False``, so a name is matched as it was written."""
    frag = '"name": ' + json.dumps(name, ensure_ascii=False) + ","
    return frag.replace("!", "!!").replace("%", "!%").replace("_", "!_")


# audit_log actor for anything the app itself triggered - a background
# timer, a close-time save, a safety-net copy before a restore - as opposed
# to an examiner's own click. Never used for an action an examiner asked for
# directly, even if GLEAPP carries it out on their behalf (e.g. a manual
# snapshot, or restoring one).
TOOL_ACTOR = "GLEAPP (automatic)"

# Perceptual / robust hash algorithms that can appear in ``hashset_entries.algo``.
#
# ``phash`` is GLEAPP's own perceptual hash (imagehash's 64-bit pHash, 16 hex
# characters) and is the only one ``hashdb.match_file`` Hamming-compares.
#
# ``photodna`` is Microsoft's PhotoDNA, a 144-byte robust hash that Project VIC
# and CAID distributions carry alongside the cryptographic hashes. It is not a
# pHash and cannot be compared with one: comparing two PhotoDNA values needs a
# licensed PhotoDNA implementation, which this project does not ship. Entries
# are stored under their own algo so the count stays honest about what a list
# held, and so nothing tries to match them.
PHASH_ALGO = "phash"
PHOTODNA_ALGO = "photodna"

# Values are folded to lower case so lookups can be case-insensitive. PhotoDNA
# is distributed base64-encoded as often as hex, and base64 is case-sensitive,
# so those are stored exactly as the list wrote them.
_CASE_SENSITIVE_ALGOS = (PHOTODNA_ALGO,)

# The MD5, SHA-1 and SHA-256 of empty input. Every zero-byte file has them, so a
# hash-set entry holding one names no content, and a match on it would flag every
# empty file in a case. No store keeps them (``CaseDB.add_hashset_entries``,
# ``hashstore._norm``, the stash) and matching never looks one up
# (``hashdb.match_all``).
EMPTY_FILE_HASHES = {
    "md5": "d41d8cd98f00b204e9800998ecf8427e",
    "sha1": "da39a3ee5e6b4b0d3255bfef95601890afd80709",
    "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
}


def is_empty_file_hash(algo: str, value: object) -> bool:
    """True when ``value`` is the ``algo`` hash of empty input, whatever its
    letter case or surrounding space."""
    empty = EMPTY_FILE_HASHES.get(algo)
    return empty is not None and value is not None and str(value).strip().lower() == empty

# How a row's file was recovered, the vocabulary of ``files.origin``. Three ways,
# not two: the middle one is a file the filesystem no longer lists but still
# named, and it is neither of the others.
#
#   walk     read from a filesystem that still lists it, with its name, path and
#            whatever dates the filesystem holds.
#   deleted  read from a deleted directory or MFT record that still named it, so
#            it comes back with its real name, and with the times that record
#            kept. Refused once a later file has taken a cluster it needs. A free
#            cluster may since have held another file that was deleted in turn,
#            and when that file's own record is gone too nothing shows it, so the
#            bytes are a candidate. The reader labels FAT and exFAT recoveries
#            so (files.content_unverified); NTFS has the same limit and no label.
#   carve    found by signature in space no volume claims. No name, path or date
#            of its own: it is filed under the byte offset it was found at.
#
# ``archive.py`` writes all three. Anything that filters, labels or reports on
# the column reads this, so a fourth kind cannot reach the database without the
# readers being told: ``test_origin_surfaces.py`` asserts the writers, this
# vocabulary and the gallery's own filter still agree.
ORIGINS = ("walk", "deleted", "carve")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- One row per physical file discovered during ingestion.
CREATE TABLE IF NOT EXISTS files (
    id            INTEGER PRIMARY KEY,
    path          TEXT UNIQUE NOT NULL,   -- absolute path as ingested
    rel_path      TEXT,                   -- path relative to the source root
    source        TEXT,                   -- name of the ingest source
    kind          TEXT,                   -- 'image' | 'video' | 'other'
    ext           TEXT,
    size          INTEGER,
    mtime         REAL,                   -- filesystem modified / "written" time (epoch)
    ctime         REAL,                   -- filesystem created time (epoch)
    atime         REAL,                   -- filesystem last-accessed time (epoch)
    md5           TEXT,
    sha1          TEXT,
    sha256        TEXT,
    phash         TEXT,                   -- perceptual hash (pHash), hex
    dhash         TEXT,
    ahash         TEXT,
    width         INTEGER,
    height        INTEGER,
    duration      REAL,                   -- seconds, video only
    created_dt    TEXT,                   -- capture time from EXIF/embedded metadata only (ISO 8601)
    gps_lat       REAL,
    gps_lon       REAL,
    camera        TEXT,
    faces         INTEGER DEFAULT 0,      -- detected face count
    skin_ratio    REAL,                   -- fraction of frame that is skin-toned
    category      INTEGER DEFAULT 5,      -- Project VIC code, 5 = uncategorized
    triage        TEXT,                   -- free triage bucket
    reviewed      INTEGER DEFAULT 0,      -- 0/1 examiner has looked at it
    reviewed_at   REAL,
    reviewed_by   TEXT,
    notes         TEXT,
    hashset_hit   TEXT,                   -- name of known-hash set matched, if any
    hashset_cat   INTEGER,               -- category asserted by that hash set
    hashset_kind  TEXT,                   -- 'known' | 'known-good' | 'other'
    hashset_vic   TEXT,                   -- JSON: the matched Project VIC record's
                                          -- MediaID, series, flags, tags, Exif
    hashset_sources TEXT,                 -- JSON: every source that matched this file
                                          -- (Project VIC, hash stash, other sets), so a
                                          -- hit in two places is kept as two. "of" is
                                          -- "inside" for a hit of the file inside a
                                          -- property list (gleapp/plistmedia.py)
    hashset_mask  INTEGER,                -- which kinds of source matched; see MATCH_*
    stack_id      INTEGER,                -- exact-duplicate stack (== files.id of stack head)
    vstack_id     INTEGER,                -- visual stack: "same picture to the eye" (== head id)
    cluster_id    INTEGER,                -- looser near-duplicate cluster id
    thumb         TEXT,                   -- relative path to generated thumbnail
    error         TEXT,                   -- processing error, if any
    ingested_at   REAL,
    -- Project VIC provenance (populated when a case is imported from a VIC file)
    media_id      INTEGER,                -- VIC MediaID, for round-trip export
    orig_name     TEXT,                   -- original file name in the source device
    orig_path     TEXT,                   -- original path in the extraction
    mime          TEXT,                   -- MIME type as reported by the source tool
    vic_flags     TEXT,                   -- JSON: victim/offender/distributed etc.
    vic_series    TEXT,                   -- VIC Series: the known series a media entry belongs to
    vic_tags      TEXT,                   -- JSON: the Tags the VIC entry carried, not the examiner's
    origin        TEXT,                   -- how the file was recovered: 'walk' listed by a filesystem,
                                          -- 'deleted' read from a deleted record that still named it,
                                          -- 'carve' found by signature in unclaimed space. See ORIGINS.
    member_node   TEXT,                   -- JSON: the walker's node for a walked file. Not always a
                                          -- number: an MFT record and an APFS object id are, a FAT
                                          -- directory entry is (cluster, size, is_dir).
    volume_base   INTEGER,                -- byte offset of the volume that file was walked from
    crc32         INTEGER,                -- the CRC-32 the source archive records for the member (zip)
    member_offset INTEGER,                -- byte offset of the member's data in a plain tar; entry position in logical evidence
    alt_paths     TEXT,                   -- JSON: the other storage views this file was also under
    container_id  INTEGER,                -- files.id of the archive this file was extracted from
                                          -- (a .zip/.tar/.gz found inside a source); NULL otherwise
    recorded_times TEXT,                  -- JSON: readings the filesystem stores with no zone on
                                          -- them, as stored. FAT and exFAT keep a wall clock and
                                          -- no zone, so mtime above is null for them and this
                                          -- carries the reading as text instead. Never an instant.
    cache_info    TEXT,                   -- JSON: for a file joined from an app's ExoPlayer cache,
                                          -- the cache it came from, its key, and whether the join
                                          -- is complete. See gleapp/exocache.py.
    inside_info   TEXT,                   -- JSON: for a property list with a picture or video inside
                                          -- it, what was found: size, hashes, how many. The row
                                          -- stays the list's own. See gleapp/plistmedia.py.
    exo_cache     INTEGER,                -- 1 when the row's name is one an ExoPlayer cache writes
                                          -- (a piece, its index, a .uid file), else 0. Decided in
                                          -- Python when the row is written, see exo_cache_flag();
                                          -- NULL only on a row a build without the column wrote,
                                          -- and opening the case fills those.
    expanded      INTEGER,                -- on a container that an expansion pass opened and got
                                          -- nothing from: what that pass was (bits, see
                                          -- gleapp/nested.py), so a later pass that could add
                                          -- nothing either leaves it alone. NULL otherwise.
    content_unverified INTEGER            -- 1 on a row recovered from a deleted record whose
                                          -- bytes the reader labels a candidate: FAT and exFAT
                                          -- cannot show a free cluster was not reused by a later
                                          -- file. 0 on any other deleted recovery this version
                                          -- writes. NULL on every other row, and on a recovery
                                          -- an earlier build wrote.
);

CREATE INDEX IF NOT EXISTS idx_files_md5      ON files(md5);
CREATE INDEX IF NOT EXISTS idx_files_phash    ON files(phash);
CREATE INDEX IF NOT EXISTS idx_files_category ON files(category);
CREATE INDEX IF NOT EXISTS idx_files_stack    ON files(stack_id);
CREATE INDEX IF NOT EXISTS idx_files_cluster  ON files(cluster_id);


-- Video key frames extracted for review.
CREATE TABLE IF NOT EXISTS keyframes (
    id       INTEGER PRIMARY KEY,
    file_id  INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    ts       REAL,          -- offset in seconds
    thumb    TEXT,          -- relative path to the frame image
    phash    TEXT
);
-- Every gallery row asks whether its file has key frames, and processing deletes
-- a video's old frames by file_id. Without this each of those read the whole
-- table: a page of 1,500 took 8 s with 150,000 frames, 0.3 s with the index.
CREATE INDEX IF NOT EXISTS idx_keyframes_file ON keyframes(file_id);

-- One row per detected face (a photo, or one video key frame, can hold
-- several). Populated only when face/skin screening ran at ingest;
-- ``embedding`` is NULL unless the SFace model was available to compute one -
-- see gleapp/detect.py. ``keyframe_id`` (added in _migrate(), see the note
-- there on why) is NULL for an image's own face (tied to the file directly);
-- for a video, it names which key frame the face was seen in - a face
-- belongs to one instant, not the video as a whole - and ``file_id`` still
-- names the video itself, for a plain "faces on this file" query.
CREATE TABLE IF NOT EXISTS faces (
    id        INTEGER PRIMARY KEY,
    file_id   INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    x         REAL,          -- bounding box, as a fraction (0-1) of image width/height -
    y         REAL,          -- resolution-independent, so it still lines up however
    w         REAL,          -- large or small the image is later displayed at
    h         REAL,
    score     REAL,          -- YuNet detection confidence
    embedding BLOB           -- SFace 128-d float32 embedding (np.tobytes()), or NULL
);

CREATE INDEX IF NOT EXISTS idx_faces_file ON faces(file_id);

-- Imported known-hash sets (Project VIC / CAID / CSV).
CREATE TABLE IF NOT EXISTS hashsets (
    id       INTEGER PRIMARY KEY,
    name     TEXT UNIQUE NOT NULL,
    source   TEXT,
    kind     TEXT,          -- 'known' (bad) | 'known-good' (ignore) | 'other'
    count    INTEGER DEFAULT 0,
    imported_at REAL,
    vic      INTEGER NOT NULL DEFAULT 0   -- 1 = a Project VIC hash set
);

CREATE TABLE IF NOT EXISTS hashset_entries (
    hashset_id INTEGER NOT NULL REFERENCES hashsets(id) ON DELETE CASCADE,
    algo       TEXT NOT NULL,     -- 'md5' | 'sha1' | 'sha256' | 'phash'
                                  -- | 'photodna' (stored, never matched)
    value      TEXT NOT NULL,
    category   INTEGER,
    media_id   INTEGER,           -- Project VIC record this entry came from
    PRIMARY KEY (hashset_id, algo, value)
);

CREATE INDEX IF NOT EXISTS idx_hse_value ON hashset_entries(value);

-- Audit log of examiner actions for defensibility.
CREATE TABLE IF NOT EXISTS audit (
    id      INTEGER PRIMARY KEY,
    ts      REAL,
    actor   TEXT,
    action  TEXT,
    detail  TEXT
);

-- Categories.  The case's region (meta category_region, see regions.py) seeds
-- its locked presets - Project VIC 2.0 (US) codes 0-5 in a US case; the
-- examiner may add their own above them but cannot rename, recolor, reorder,
-- hide or delete the presets.
CREATE TABLE IF NOT EXISTS categories (
    code     INTEGER PRIMARY KEY,
    name     TEXT NOT NULL DEFAULT '',
    color    TEXT NOT NULL DEFAULT '#888888',
    notable  INTEGER NOT NULL DEFAULT 1,   -- treat as evidential in reports
    position INTEGER NOT NULL DEFAULT 0,   -- display order + 1-9 shortcut order
    active   INTEGER NOT NULL DEFAULT 1,   -- 0 = hidden from picker, label kept
    locked   INTEGER NOT NULL DEFAULT 0    -- 1 = regional preset, not editable
);

-- Flags: examiner-defined labels, independent of category. Any number can
-- apply to one file (e.g. a Category 1 file flagged both Evidence and
-- Bondage). Unlike categories, none are locked or preseeded - the list is
-- empty until the examiner adds to it - and a flag plays no part in hash-
-- stash matching (see gleapp/stash.py, which only ever looks at category).
CREATE TABLE IF NOT EXISTS flags (
    code     INTEGER PRIMARY KEY,
    name     TEXT NOT NULL DEFAULT '',
    color    TEXT NOT NULL DEFAULT '#888888',
    position INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS file_flags (
    file_id   INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    flag_code INTEGER NOT NULL REFERENCES flags(code) ON DELETE CASCADE,
    PRIMARY KEY (file_id, flag_code)
);

-- ExifTool's full reading of a file, kept once the details pane asked for it
-- (gleapp/exiftool.py): a JSON list of {group, tag, value}, and the version
-- that read it.
CREATE TABLE IF NOT EXISTS exiftool_meta (
    file_id  INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    version  TEXT,
    fields   TEXT NOT NULL
);

-- What a picture or video declares about its own provenance, read by the
-- vendored c2pareader when the examiner asks for it (gleapp/provenance.py). A
-- file with no row here has not been read. ``credentials`` is 'c2pa' (a manifest
-- store), 'xmp' (only an XMP digital source type), 'none' (the whole container
-- was read and holds neither) or 'unsettled' (the read stopped early or the
-- container is not one the reader walks, so absence is not established). ``ai`` is
-- 'yes', 'no' or 'unknown' over every stated source type, NULL when none is
-- stated. ``record`` is the reader's whole result as JSON.
CREATE TABLE IF NOT EXISTS c2pa_meta (
    file_id      INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    reader       TEXT NOT NULL,
    read_at      TEXT NOT NULL,
    credentials  TEXT NOT NULL,
    ai           TEXT,
    signer       TEXT,
    record       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_c2pa_credentials ON c2pa_meta(credentials, ai);
"""

# Auto color palette, assigned by creation order (cycles if exhausted).
CATEGORY_PALETTE = [
    "#c0392b", "#e67e22", "#f1c40f", "#27ae60", "#16a085", "#2980b9",
    "#8e44ad", "#c0398f", "#7f8c8d", "#795548", "#2c3e50", "#d35400",
]
UNCATEGORIZED = {"code": 5, "name": "Uncategorized", "color": "#8b93a3",
                 "notable": 0, "position": 0, "active": 1}

# Project VIC 2.0 (US) preset categories, locked in every case.
# (code, name, color, notable, position). Position is display order, the
# code itself; the number keys are the codes too (5 clears to Uncategorized).
UNCATEGORIZED_CATEGORY = 5  # a file nobody has categorized yet
NONPERTINENT_CATEGORY = 0   # a known-good (NSRL) hash hit auto-lands here
VIC_PRESETS = [
    (0, "Non-pertinent",                        "#8bc34a", 0, 0),
    (1, "CAM (Child Abuse Material)",           "#c0392b", 1, 1),
    (2, "Child Exploitative / Age Difficult",   "#f1c40f", 1, 2),
    (3, "CGI / Animation (Child Exploitative)", "#8e44ad", 1, 3),
    (4, "Comparison Images (Non-pertinent)",    "#2980b9", 0, 4),
    (5, "Uncategorized",                        "#8b93a3", 0, 5),
]


# The defaults below are the US scheme's; a case of another region passes its
# own (CaseDB.is_uncategorized and friends do that).
def is_uncategorized(code: int | None,
                     uncat: int = UNCATEGORIZED_CATEGORY) -> bool:
    """True for a file with no category yet (NULL is read the same way)."""
    return code is None or int(code) == uncat


def category_code(code: int | None, uncat: int = UNCATEGORIZED_CATEGORY) -> int:
    """A stored category as a code, NULL read as Uncategorized."""
    return uncat if code is None else int(code)


def severity_key(code: int,
                 nonpertinent: int | None = NONPERTINENT_CATEGORY) -> tuple[bool, int]:
    """Sort key putting the most severe category first: lowest code, except
    that Non-pertinent ranks after every other category."""
    return (int(code) == nonpertinent, int(code))


# The list view's File path column: the device path a Project VIC import recorded,
# else the file's own path. Sorted and filtered on as this expression, and indexed
# as the same text (see CaseDB._ensure_sort_indexes), so the two must not drift.
FILE_PATH_SQL = ("COALESCE(NULLIF(orig_path, ''), "
                 "CASE WHEN media_id IS NULL THEN path END, "
                 "CASE WHEN media_id IS NULL THEN rel_path END)")


# The name that says whether a row is an ExoPlayer cache file: the path in the
# evidence when one was recorded, else the row's own.
EXO_NAME_SQL = "COALESCE(NULLIF(orig_path, ''), rel_path, path)"


def exo_cache_flag(orig_path: Any, rel_path: Any, path: Any) -> int:
    """``files.exo_cache`` for a row with these names: 1 when the name EXO_NAME_SQL
    picks is one an ExoPlayer cache writes, by exoprobe's own rule."""
    name = orig_path if orig_path not in (None, "") else (
        rel_path if rel_path is not None else path)
    return 1 if name and exoprobe.is_cache_name(name) else 0


# the columns exo_cache_flag reads; a write to any of them refreshes the flag
_EXO_NAME_COLUMNS = frozenset(("orig_path", "rel_path", "path"))


# How the one connection every thread shares is opened.
#
# Reads do not take ``CaseDB.lock``, and the sqlite3 module keeps a cache of
# prepared statements per connection, keyed on the statement text. From Python
# 3.12 a cached statement counts as in use only once SQLite has stepped it
# (``sqlite3_stmt_busy``), and ``execute()`` releases the interpreter lock between
# that check and the step. Two threads running the same text can therefore both
# be handed the same prepared statement: the second binds its own parameter and
# steps it, and one of them gets the other's row, no row, or an error. With
# ``cached_statements=0`` every ``execute()`` prepares a statement of its own.
#
# Python 3.10 is left on the module's default. It marks a statement in use
# itself, before releasing the interpreter lock, so it does not have the defect;
# and its own cache holds at least five statements whatever is asked for, and
# broke under threads at that size (measured: every later read of one statement
# raised KeyError). 3.11 has neither problem and takes the setting 3.12 needs.
# The measurements and the CPython lines are in "The case connection keeps no
# statement cache" in .claude/rules/gleapp-cross-platform.md. Do not turn the
# cache back on while threads share the connection.
_SHARED_CONNECTION: dict[str, Any] = (
    {"cached_statements": 0} if sys.version_info >= (3, 11) else {})


class CaseDB:
    def __init__(self, path: str | Path, *, region: str | None = None):
        """``region`` picks the category scheme of a case being created; an
        existing case keeps the one it was created with."""
        self._new_region = region
        self.path = str(path)
        # check_same_thread=False: the CLI pipeline (writer thread) and the Flask
        # dev server (per-request threads) share one connection.  All writes go
        # through ``self.lock``; SQLite's own mutex covers the rest.
        self.conn = sqlite3.connect(self.path, check_same_thread=False,
                                    **_SHARED_CONNECTION)
        self.conn.row_factory = sqlite3.Row
        # No Python function, collation or aggregate is ever registered on this
        # connection. A query that calls one holds SQLite's connection mutex and
        # waits for the interpreter lock on every row, while another thread binding
        # a parameter holds the interpreter lock and waits for that mutex: the
        # server froze on a case with 119,604 container rows (issue #254). What
        # SQL cannot work out is stored in a column instead, see files.exo_cache.
        self.lock = threading.RLock()
        # answers worked out from the case's rows, kept until a row is written;
        # see derived()
        self._derived: dict[str, tuple[Any, Any]] = {}
        # moved on every write of a row's path or source through this connection
        # (see derived_by_paths); raw SQL that rewrites either moves it itself
        self.path_writes = 0
        # examiner changes since the last backup snapshot (drives auto-save UI)
        self.dirty = False
        self.last_write = 0.0
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self._init_schema()
        self.dirty = False

    def _touch(self) -> None:
        self.dirty = True
        self.last_write = time.time()

    def backup(self, dest: str | Path) -> None:
        """Write a consistent copy of the whole case to ``dest`` (online backup)."""
        with self.lock:
            self.conn.commit()
            target = sqlite3.connect(str(dest))
            try:
                self.conn.backup(target)
                target.commit()
            finally:
                target.close()
            self.dirty = False

    # -- lifecycle -----------------------------------------------------------
    def _init_schema(self) -> None:
        self.conn.executescript(SCHEMA)
        cur = self.get_meta("schema_version")
        if cur is None:
            self.set_meta("schema_version", str(SCHEMA_VERSION))
            self.set_meta("created_at", str(time.time()))
            if regions.is_region(self._new_region):
                self.set_meta("category_region", self._new_region.upper())
        # a case from before regions existed is a US case
        if self.get_meta("category_region") is None:
            self.set_meta("category_region", regions.DEFAULT_REGION)
        self.scheme = regions.get(self.get_meta("category_region"))
        self._migrate()
        if cur is not None and int(cur) < 18:
            self._swap_vic_codes()
        self._seed_categories()
        if cur is not None and int(cur) < SCHEMA_VERSION:
            self.set_meta("schema_version", str(SCHEMA_VERSION))
        self.conn.commit()

    def _migrate(self) -> None:
        """Additive column migrations for cases created by older versions.

        Runs *after* the base schema is created but *before* any index that
        references a migrated column, so opening an old case is safe.
        """
        have = {r["name"] for r in self.conn.execute("PRAGMA table_info(files)")}
        for col, decl in (
            ("media_id", "INTEGER"), ("orig_name", "TEXT"),
            ("orig_path", "TEXT"), ("mime", "TEXT"), ("vic_flags", "TEXT"),
            ("vstack_id", "INTEGER"), ("hashset_kind", "TEXT"),
            ("atime", "REAL"), ("crc32", "INTEGER"), ("member_offset", "INTEGER"),
            ("alt_paths", "TEXT"),
            ("vic_series", "TEXT"), ("vic_tags", "TEXT"),
            ("origin", "TEXT"), ("member_node", "TEXT"),
            ("volume_base", "INTEGER"), ("recorded_times", "TEXT"),
            ("container_id", "INTEGER"), ("hashset_vic", "TEXT"),
            ("hashset_sources", "TEXT"), ("hashset_mask", "INTEGER"),
            ("grp_head", "INTEGER NOT NULL DEFAULT 1"), ("cache_info", "TEXT"),
            ("exo_cache", "INTEGER"), ("expanded", "INTEGER"),
            ("content_unverified", "INTEGER"), ("inside_info", "TEXT"),
        ):
            if col not in have:
                self.conn.execute(f"ALTER TABLE files ADD COLUMN {col} {decl}")
        # indexes on migrated columns - only creatable once the column exists
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_vstack ON files(vstack_id)")
        # the Source list and "is this archive expanded" read these on every
        # case open; each was a pass over the table without them
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_source ON files(source)")
        # What was extracted from each container, found and counted from the index
        # alone: the sidebar counts those rows per container by kind, and with only
        # container_id indexed that read every extracted row (399 ms of a 615 ms
        # statement on a case with 308,575 of them; 58 ms with kind in the index).
        # It serves every lookup the older index on container_id alone did, so that
        # one is dropped; a build that still makes it does no harm.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_container_kind "
            "ON files(container_id, kind)")
        self.conn.execute("DROP INDEX IF EXISTS idx_files_container")
        self._ensure_group_heads()
        self._ensure_sort_indexes()
        # the rows whose exo_cache is not decided yet, so finding them costs
        # nothing on a case that has none (every open asks)
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_exo_unset ON files(id) "
            "WHERE exo_cache IS NULL")
        self.fill_exo_cache()
        cat_cols = {r["name"] for r in self.conn.execute(
            "PRAGMA table_info(categories)")}
        if "locked" not in cat_cols:
            self.conn.execute(
                "ALTER TABLE categories ADD COLUMN locked INTEGER NOT NULL DEFAULT 0")
        hs_cols = {r["name"] for r in self.conn.execute(
            "PRAGMA table_info(hashsets)")}
        if "vic" not in hs_cols:
            self.conn.execute(
                "ALTER TABLE hashsets ADD COLUMN vic INTEGER NOT NULL DEFAULT 0")
        face_cols = {r["name"] for r in self.conn.execute(
            "PRAGMA table_info(faces)")}
        if "keyframe_id" not in face_cols:
            self.conn.execute(
                "ALTER TABLE faces ADD COLUMN keyframe_id "
                "INTEGER REFERENCES keyframes(id) ON DELETE CASCADE")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_faces_keyframe ON faces(keyframe_id)")
        vicdetails.ensure_schema(self.conn)
        self._migrate_tags_to_flags()
        self.conn.commit()

    # -- duplicate-group representatives -------------------------------------
    # The gallery's "Collapse duplicates" shows one tile per group
    # (COALESCE(vstack_id, stack_id, id)), the lowest id in it. Working that out
    # per request read every row: about 1 s a click on a case of 400,000 files.
    # ``grp_head`` stores it instead. The database itself marks the stored value
    # stale (meta grp_heads = 'stale') whenever group membership can change - a
    # stack id written, a grouped row added, any row removed - so no writer can
    # leave it wrong; a stale value is never used, only recomputed.
    GRP_KEY = "COALESCE(vstack_id, stack_id, id)"

    def _ensure_sort_indexes(self) -> None:
        """Indexes in the gallery's default order, the File path column. SQLite
        only uses an index on an expression when a query spells it the same way,
        so the list view sorts on FILE_PATH_SQL itself. With them a page of 1,500
        is read in order and the query stops, instead of sorting every matching
        row first: on about 394,000 media rows 0.2-0.4 s became under 0.01 s for
        the list, a category and the default gallery. They take about 5 s to
        build on first open and roughly 160 MB on a case that size, since paths
        are long."""
        for name, cols in (("idx_files_path_sort", f"{FILE_PATH_SQL}, id"),
                           ("idx_files_cat_path", f"category, {FILE_PATH_SQL}, id"),
                           ("idx_files_head_path", f"grp_head, {FILE_PATH_SQL}, id")):
            self.conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON files({cols})")

    def _ensure_group_heads(self) -> None:
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_head ON files(grp_head, kind)")
        stale = ("INSERT OR REPLACE INTO meta(key, value) "
                 "VALUES ('grp_heads', 'stale')")
        when = "(SELECT value FROM meta WHERE key = 'grp_heads') IS NOT 'stale'"
        self.conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_grp_heads_update AFTER UPDATE OF "
            f"stack_id, vstack_id ON files WHEN {when} BEGIN {stale}; END")
        self.conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_grp_heads_insert AFTER INSERT ON files "
            f"WHEN (NEW.stack_id IS NOT NULL OR NEW.vstack_id IS NOT NULL) AND {when} "
            f"BEGIN {stale}; END")
        self.conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_grp_heads_delete AFTER DELETE ON files "
            f"WHEN {when} BEGIN {stale}; END")
        if self.conn.execute(
                "SELECT 1 FROM meta WHERE key = 'grp_heads'").fetchone() is None:
            self.conn.execute(stale)

    def group_heads_fresh(self) -> bool:
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key = 'grp_heads'").fetchone()
        return bool(row) and row["value"] == "fresh"

    def refresh_group_heads(self) -> None:
        """Recompute ``grp_head`` for every row (about 3.4 s on 530,000 rows)."""
        with self.lock:
            # only the rows whose answer changed are written
            self.conn.execute(
                "UPDATE files SET grp_head = 1 - grp_head WHERE grp_head != "
                f"(id IN (SELECT MIN(id) FROM files GROUP BY {self.GRP_KEY}))")
            self.conn.execute("INSERT OR REPLACE INTO meta(key, value) "
                              "VALUES ('grp_heads', 'fresh')")
            self.conn.commit()

    def fill_exo_cache(self) -> int:
        """Decide ``exo_cache`` for every row that has none and return how many
        there were. Those are the rows of a case made before the column, once, and
        any row a build without the column added to this case since. Measured on a
        case of 149,824 rows made by v2026.5.3 (macOS arm64): the first open took
        2.1 s with the column added and filled, the next 0.005 s."""
        with self.lock:
            rows = self.conn.execute(
                f"SELECT id, {EXO_NAME_SQL} AS name FROM files "
                "WHERE exo_cache IS NULL").fetchall()
            if rows:
                self.conn.executemany(
                    "UPDATE files SET exo_cache = ? WHERE id = ?",
                    [(exo_cache_flag(r["name"], None, None), r["id"]) for r in rows])
                self.conn.commit()
        return len(rows)

    def _refresh_exo_cache(self, file_id: int) -> None:
        """Set one row's ``exo_cache`` again after a write to a name it is read from."""
        row = self.conn.execute(
            "SELECT orig_path, rel_path, path FROM files WHERE id = ?",
            (file_id,)).fetchone()
        if row is not None:
            self.conn.execute(
                "UPDATE files SET exo_cache = ? WHERE id = ?",
                (exo_cache_flag(row["orig_path"], row["rel_path"], row["path"]), file_id))

    def _migrate_tags_to_flags(self) -> None:
        """One-time (schema v17): fold the old freeform ``tags`` table into
        ``flags``/``file_flags``. Every distinct tag string an examiner had
        typed becomes its own flag (auto-colored, nothing lost), the file
        links carry over, and the old table is dropped."""
        exists = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tags'"
        ).fetchone()
        if not exists:
            return
        code = int(self.conn.execute(
            "SELECT COALESCE(MAX(code), 0) AS c FROM flags").fetchone()["c"])
        pos = int(self.conn.execute(
            "SELECT COALESCE(MAX(position), 0) AS p FROM flags").fetchone()["p"])
        name_to_code: dict[str, int] = {}
        for r in self.conn.execute("SELECT DISTINCT tag FROM tags ORDER BY tag"):
            existing = self.conn.execute(
                "SELECT code FROM flags WHERE name=?", (r["tag"],)).fetchone()
            if existing:
                name_to_code[r["tag"]] = existing["code"]
                continue
            code += 1
            pos += 1
            color = CATEGORY_PALETTE[(code - 1) % len(CATEGORY_PALETTE)]
            self.conn.execute(
                "INSERT INTO flags(code, name, color, position) "
                "VALUES(?,?,?,?)", (code, r["tag"], color, pos))
            name_to_code[r["tag"]] = code
        for r in self.conn.execute("SELECT file_id, tag FROM tags"):
            self.conn.execute(
                "INSERT OR IGNORE INTO file_flags(file_id, flag_code) VALUES(?,?)",
                (r["file_id"], name_to_code[r["tag"]]))
        self.conn.execute("DROP TABLE tags")

    def _swap_vic_codes(self) -> None:
        """One-time (schema v18): cases before it stored Uncategorized as 0 and
        Non-pertinent as 5, the reverse of Project VIC. Swap the two on every
        file and category row; a NULL category becomes Uncategorized."""
        with self.lock:
            self.conn.execute(
                "UPDATE files SET category = CASE WHEN category IS NULL OR "
                "category = 0 THEN 5 ELSE 0 END "
                "WHERE category IS NULL OR category IN (0, 5)")
            # through negative codes: code is the primary key, so a direct
            # swap would collide
            self.conn.execute(
                "UPDATE categories SET code = -1 - code WHERE code IN (0, 5)")
            self.conn.execute(
                "UPDATE categories SET code = CASE code WHEN -1 THEN 5 "
                "ELSE 0 END WHERE code IN (-1, -6)")

    # -- the case's category scheme ------------------------------------------
    @property
    def uncat(self) -> int:
        return self.scheme.uncategorized

    def is_uncategorized(self, code: int | None) -> bool:
        return is_uncategorized(code, self.scheme.uncategorized)

    def category_code(self, code: int | None) -> int:
        return category_code(code, self.scheme.uncategorized)

    def severity_key(self, code: int) -> tuple[bool, int]:
        return severity_key(code, self.scheme.nonpertinent)

    def _seed_categories(self) -> None:
        """Seed the region's locked presets and give any category code already
        used by a file at least a placeholder row.

        Non-destructive for older cases: a preset slot the examiner has already
        named is left alone as an unlocked custom category; only empty slots and
        missing rows are filled and locked.
        """
        with self.lock:
            for p in self.scheme.presets:
                code, name, color = p.code, p.name, p.color
                notable, pos = int(p.notable), p.position
                row = self.conn.execute(
                    "SELECT name, locked FROM categories WHERE code=?", (code,)
                ).fetchone()
                if row is None:
                    self.conn.execute(
                        "INSERT INTO categories(code, name, color, notable, "
                        "position, active, locked) VALUES(?,?,?,?,?,1,1)",
                        (code, name, color, notable, pos),
                    )
                elif (row["locked"] or code == self.uncat
                      or not (row["name"] or "").strip()):
                    # keep locked presets in sync with the region's scheme
                    # (names/colors); an unnamed slot in an old case adopts it too
                    self.conn.execute(
                        "UPDATE categories SET name=?, color=?, notable=?, "
                        "position=?, active=1, locked=1 WHERE code=?",
                        (name, color, notable, pos, code),
                    )
            used = [
                r["category"] for r in self.conn.execute(
                    "SELECT DISTINCT category FROM files WHERE category IS NOT NULL")
                if r["category"] not in self.scheme.codes
            ]
            for i, code in enumerate(sorted(used), start=1):
                exists = self.conn.execute(
                    "SELECT 1 FROM categories WHERE code=?", (code,)
                ).fetchone()
                if not exists:
                    color = CATEGORY_PALETTE[(code - 1) % len(CATEGORY_PALETTE)]
                    self.conn.execute(
                        "INSERT INTO categories(code, name, color, notable, "
                        "position, active) VALUES(?, '', ?, 1, ?, 1)",
                        (code, color, code),
                    )
            self.conn.commit()

    # -- categories -----------------------------------------------------
    def list_categories(self, *, include_inactive: bool = True) -> list[sqlite3.Row]:
        sql = "SELECT * FROM categories"
        if not include_inactive:
            sql += " WHERE active = 1"
        sql += " ORDER BY position, code"
        return self.conn.execute(sql).fetchall()

    def get_category(self, code: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM categories WHERE code=?", (code,)
        ).fetchone()

    def category_name(self, code: int | None) -> str:
        if self.is_uncategorized(code):
            row = self.get_category(self.uncat)
            return row["name"] if row and row["name"] else "Uncategorized"
        row = self.get_category(code)
        if row and row["name"]:
            return row["name"]
        return f"Category {code}"

    def add_category(self, name: str = "", *, notable: bool = True) -> int:
        with self.lock:
            row = self.conn.execute(
                "SELECT COALESCE(MAX(code), 0) + 1 AS c FROM categories"
            ).fetchone()
            code = max(int(row["c"]), 1)
            pos_row = self.conn.execute(
                "SELECT COALESCE(MAX(position), 0) + 1 AS p FROM categories"
            ).fetchone()
            color = CATEGORY_PALETTE[(code - 1) % len(CATEGORY_PALETTE)]
            self.conn.execute(
                "INSERT INTO categories(code, name, color, notable, position, active) "
                "VALUES(?,?,?,?,?,1)",
                (code, name.strip(), color, 1 if notable else 0, int(pos_row["p"])),
            )
            self._touch()
            self.conn.commit()
            return code

    def insert_category(self, code: int, name: str, *, color: str,
                        notable: bool = True) -> None:
        """Add an examiner category at a chosen code (a saved set keeps its
        codes - see savedset.py), placed after the existing ones."""
        if code < self.scheme.first_custom:
            raise ValueError(f"code {code} is reserved by the "
                             f"{self.scheme.label} presets")
        with self.lock:
            pos_row = self.conn.execute(
                "SELECT COALESCE(MAX(position), 0) + 1 AS p FROM categories"
            ).fetchone()
            self.conn.execute(
                "INSERT INTO categories(code, name, color, notable, position, active) "
                "VALUES(?,?,?,?,?,1)",
                (int(code), name.strip(), color, 1 if notable else 0, int(pos_row["p"])),
            )
            self._touch()
            self.conn.commit()

    def update_category(self, code: int, **fields: Any) -> None:
        row = self.get_category(code)
        if row is not None and row["locked"]:
            raise ValueError(f"category {code} ({row['name']}) is a locked "
                             "regional preset and cannot be changed")
        allowed = {"name", "color", "notable", "position", "active"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields or code == self.uncat and "active" in fields:
            fields.pop("active", None)
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock:
            self.conn.execute(
                f"UPDATE categories SET {cols} WHERE code=?",
                (*fields.values(), code),
            )
            self._touch()
            self.conn.commit()

    def delete_category(self, code: int, *, reassign: bool = False) -> None:
        """Soft-delete: hide from the picker but keep the label on tagged files.
        If ``reassign`` is True, move those files to Uncategorized first."""
        if code == self.uncat:
            return
        row = self.get_category(code)
        if row is not None and row["locked"]:
            raise ValueError(f"category {code} ({row['name']}) is a locked "
                             "regional preset and cannot be deleted")
        with self.lock:
            if reassign:
                self.conn.execute(
                    "UPDATE files SET category=? WHERE category=?",
                    (self.uncat, code)
                )
            in_use = self.conn.execute(
                "SELECT COUNT(*) n FROM files WHERE category=?", (code,)
            ).fetchone()["n"]
            if in_use and not reassign:
                self.conn.execute(
                    "UPDATE categories SET active=0 WHERE code=?", (code,)
                )
            else:
                self.conn.execute("DELETE FROM categories WHERE code=?", (code,))
            self._touch()
            self.conn.commit()

    def reorder_categories(self, codes: list[int]) -> None:
        """Reposition the examiner's own categories.  Locked presets keep
        their fixed positions and are ignored if passed in."""
        with self.lock:
            locked = {r["code"] for r in self.conn.execute(
                "SELECT code FROM categories WHERE locked=1")}
            pos = len(self.scheme.presets)
            for code in codes:
                if code in locked:
                    continue
                pos += 1
                self.conn.execute(
                    "UPDATE categories SET position=? WHERE code=?", (pos, code)
                )
            self._touch()
            self.conn.commit()

    def derived(self, name: str, compute):
        """What ``compute()`` returns, kept under ``name`` until anything in the case
        is written through this connection.

        For answers that are worked out from the case's rows and nothing else, and
        cost a pass over them: the sidebar's counts, the folder each source's files
        sit under. The stamp is the connection's running total of changed rows,
        which every insert, update and delete through it moves, committed or not,
        so an answer is never handed back across a change (the list view's count
        cache in ``web/app.py`` rests on the same number). It is read before
        ``compute()`` runs, so a write that lands while the answer is being worked
        out leaves it under the older stamp and the next call works it out again.
        A reopened case is a new CaseDB and starts empty. A write made through
        another connection or another process is not seen.

        The value is shared between callers: treat it as read-only.
        """
        stamp = self.conn.total_changes
        hit = self._derived.get(name)
        if hit is not None and hit[0] == stamp:
            return hit[1]
        value = compute()
        self._derived[name] = (stamp, value)
        return value

    def derived_by_paths(self, name: str, compute):
        """``derived``, but kept until a file is added or removed or a path or source
        changes, not until any row is written. For answers that come from where the
        case's files are and nothing else (relink.folder_status): keyed on any
        write, every write during processing threw the answer away, and the
        gallery read all 218,838 paths of one case again on each poll, which kept
        its screen from updating while processing ran. With nothing written since
        the last call no row is read, as for ``derived``; after a write one count
        decides whether the answer still holds."""
        changes = self.conn.total_changes
        hit = self._derived.get(name)
        if hit is not None and hit[0][0] == changes:
            return hit[1]
        n, top = self.conn.execute("SELECT COUNT(*), MAX(id) FROM files").fetchone()
        stamp = (n, top, self.path_writes)
        if hit is not None and hit[0][1] == stamp:
            self._derived[name] = ((changes, stamp), hit[1])
            return hit[1]
        value = compute()
        self._derived[name] = ((changes, stamp), value)
        return value

    def close(self) -> None:
        # Under the lock every query takes: closing the connection while another
        # thread's query runs on it crashed the interpreter (segfault, Linux CI).
        with self.lock:
            self.conn.commit()
            self.conn.close()

    def __enter__(self) -> "CaseDB":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- meta --------------------------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self.conn.commit()

    # -- files -----------------------------------------------------------
    def upsert_file(self, path: str, **fields: Any) -> int:
        with self.lock:
            self._touch()
            row = self.conn.execute(
                "SELECT id FROM files WHERE path=?", (path,)
            ).fetchone()
            if row:
                if fields:
                    cols = ", ".join(f"{k}=?" for k in fields)
                    self.conn.execute(
                        f"UPDATE files SET {cols} WHERE id=?",
                        (*fields.values(), row["id"]),
                    )
                    if _EXO_NAME_COLUMNS & fields.keys():
                        self._refresh_exo_cache(row["id"])
                    if "source" in fields:
                        self.path_writes += 1
                return int(row["id"])
            fields.setdefault("ingested_at", time.time())
            fields["exo_cache"] = exo_cache_flag(
                fields.get("orig_path"), fields.get("rel_path"), path)
            # set explicitly: a case made before schema v18 still has DEFAULT 0
            if fields.get("category") is None:
                fields["category"] = self.uncat
            keys = ["path", *fields.keys()]
            placeholders = ", ".join("?" * len(keys))
            cur = self.conn.execute(
                f"INSERT INTO files ({', '.join(keys)}) VALUES ({placeholders})",
                (path, *fields.values()),
            )
            return int(cur.lastrowid)

    def update_file(self, file_id: int, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock:
            self._touch()
            self.conn.execute(
                f"UPDATE files SET {cols} WHERE id=?", (*fields.values(), file_id)
            )
            if _EXO_NAME_COLUMNS & fields.keys():
                self._refresh_exo_cache(file_id)
            if "path" in fields or "source" in fields:
                self.path_writes += 1

    def iter_files(self, where: str = "", params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        sql = "SELECT * FROM files"
        if where:
            sql += f" WHERE {where}"
        return self.conn.execute(sql, tuple(params)).fetchall()

    def get_file(self, file_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()

    # -- flags ------------------------------------------------------------
    def list_flags(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM flags ORDER BY position, code").fetchall()

    def get_flag(self, code: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM flags WHERE code=?", (code,)
        ).fetchone()

    def add_flag(self, name: str = "") -> int:
        with self.lock:
            row = self.conn.execute(
                "SELECT COALESCE(MAX(code), 0) + 1 AS c FROM flags"
            ).fetchone()
            code = int(row["c"])
            pos_row = self.conn.execute(
                "SELECT COALESCE(MAX(position), 0) + 1 AS p FROM flags"
            ).fetchone()
            color = CATEGORY_PALETTE[(code - 1) % len(CATEGORY_PALETTE)]
            self.conn.execute(
                "INSERT INTO flags(code, name, color, position) VALUES(?,?,?,?)",
                (code, name.strip(), color, int(pos_row["p"])),
            )
            self._touch()
            self.conn.commit()
            return code

    def update_flag(self, code: int, **fields: Any) -> None:
        allowed = {"name", "color", "position"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock:
            self.conn.execute(
                f"UPDATE flags SET {cols} WHERE code=?",
                (*fields.values(), code),
            )
            self._touch()
            self.conn.commit()

    def delete_flag(self, code: int) -> None:
        """Deleting a flag just removes it (and, via cascade, every file's
        link to it) - unlike a category, no file needs a flag to be valid,
        so there is nothing to reassign."""
        with self.lock:
            self.conn.execute("DELETE FROM flags WHERE code=?", (code,))
            self._touch()
            self.conn.commit()

    def reorder_flags(self, codes: list[int]) -> None:
        with self.lock:
            for pos, code in enumerate(codes, start=1):
                self.conn.execute(
                    "UPDATE flags SET position=? WHERE code=?", (pos, code)
                )
            self._touch()
            self.conn.commit()

    # -- file flags --------------------------------------------------------
    def flags_for(self, file_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT f.code, f.name, f.color FROM file_flags ff "
            "JOIN flags f ON f.code = ff.flag_code WHERE ff.file_id=? "
            "ORDER BY f.position, f.code", (file_id,)
        ).fetchall()

    def add_file_flag(self, file_id: int, code: int) -> None:
        with self.lock:
            self._touch()
            self.conn.execute(
                "INSERT OR IGNORE INTO file_flags(file_id, flag_code) VALUES(?,?)",
                (file_id, code)
            )

    def remove_file_flag(self, file_id: int, code: int) -> None:
        with self.lock:
            self._touch()
            self.conn.execute(
                "DELETE FROM file_flags WHERE file_id=? AND flag_code=?",
                (file_id, code)
            )

    # -- keyframes -----------------------------------------------------
    def add_keyframe(self, file_id: int, ts: float, thumb: str, phash: str | None) -> int:
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO keyframes(file_id, ts, thumb, phash) VALUES(?,?,?,?)",
                (file_id, ts, thumb, phash),
            )
            return int(cur.lastrowid)

    def keyframes_for(self, file_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM keyframes WHERE file_id=? ORDER BY ts", (file_id,)
        ).fetchall()

    # -- faces ----------------------------------------------------------
    def replace_faces(self, file_id: int, records: list[dict]) -> None:
        """Swap in a fresh set of detected-face rows for ``file_id`` - each
        record is {'bbox': (x,y,w,h) as 0-1 fractions, 'score', 'embedding'
        (bytes or None)}. Safe to call again on reprocess (old rows dropped
        first), same as keyframes."""
        with self.lock:
            self.conn.execute("DELETE FROM faces WHERE file_id=?", (file_id,))
            for r in records:
                x, y, w, h = r["bbox"]
                self.conn.execute(
                    "INSERT INTO faces(file_id, x, y, w, h, score, embedding) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (file_id, x, y, w, h, r.get("score"), r.get("embedding")),
                )

    def replace_keyframe_faces(self, keyframe_id: int, file_id: int, records: list[dict]) -> None:
        """Same idea as replace_faces, but for one video key frame's faces -
        tied to that specific instant (a video's faces move), not the file as
        a whole. ``file_id`` is carried too, so "every face on this file"
        still just means WHERE file_id=?, image or video alike."""
        with self.lock:
            self.conn.execute("DELETE FROM faces WHERE keyframe_id=?", (keyframe_id,))
            for r in records:
                x, y, w, h = r["bbox"]
                self.conn.execute(
                    "INSERT INTO faces(file_id, keyframe_id, x, y, w, h, score, embedding) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (file_id, keyframe_id, x, y, w, h, r.get("score"), r.get("embedding")),
                )

    def faces_for(self, file_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM faces WHERE file_id=? ORDER BY id", (file_id,)
        ).fetchall()

    def get_face(self, face_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM faces WHERE id=?", (face_id,)).fetchone()

    def iter_face_embeddings(self) -> list[sqlite3.Row]:
        """Every face that has an embedding, for a match scan."""
        return self.conn.execute(
            "SELECT id, file_id, embedding FROM faces WHERE embedding IS NOT NULL"
        ).fetchall()

    # -- hash sets ----------------------------------------------------
    def create_hashset(self, name: str, source: str, kind: str,
                       vic: bool = False) -> int:
        cur = self.conn.execute(
            "INSERT INTO hashsets(name, source, kind, imported_at, vic) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET source=excluded.source, "
            "kind=excluded.kind, vic=excluded.vic",
            (name, source, kind, time.time(), 1 if vic else 0),
        )
        row = self.conn.execute("SELECT id FROM hashsets WHERE name=?", (name,)).fetchone()
        return int(row["id"])

    def add_hashset_entries(self, hashset_id: int, rows: Iterable[tuple],
                            *, details: "vicdetails.Stager | None" = None) -> int:
        """Add entries to a set; returns how many were offered, not counting
        the hashes of empty input, which are never stored (see
        ``EMPTY_FILE_HASHES``).

        A hash list arrives in random order with respect to the key the table
        is clustered on, so the rows are appended to a TEMP table first and
        then copied across in key order, one pass, which keeps a large list
        from rewriting pages all over the tree. ``rowid`` breaks ties, so for
        a hash listed twice the first one in the file is the one kept. Nothing
        is committed until the end, so a caller can roll a failed import back.

        A row is ``(algo, value, category)`` or ``(algo, value, category,
        media_id)``. ``details``, when given, is a ``vicdetails.Stager`` the
        rows' source feeds as it reads; its records are written with the set.
        """
        n = 0
        batch: list = []
        self.conn.execute("DROP TABLE IF EXISTS temp._hashset_stage")
        self.conn.execute("CREATE TEMP TABLE _hashset_stage "
                          "(algo TEXT NOT NULL, value TEXT NOT NULL, category INTEGER, "
                          "media_id INTEGER)")
        if details is not None:
            details.open(self.conn)
        try:
            for algo, value, category, *rest in rows:
                value = (value.strip() if algo in _CASE_SENSITIVE_ALGOS
                         else value.lower().strip())
                if is_empty_file_hash(algo, value):
                    continue
                batch.append((algo, value, category, rest[0] if rest else None))
                n += 1
                if len(batch) >= 50_000:
                    self.conn.executemany(
                        "INSERT INTO temp._hashset_stage VALUES(?,?,?,?)", batch)
                    batch.clear()
            if batch:
                self.conn.executemany("INSERT INTO temp._hashset_stage VALUES(?,?,?,?)", batch)
            self.conn.execute(
                "INSERT OR IGNORE INTO hashset_entries"
                "(hashset_id, algo, value, category, media_id) "
                "SELECT ?, algo, value, category, media_id FROM temp._hashset_stage "
                "ORDER BY algo, value, rowid", (hashset_id,))
            if details is not None:
                details.finish(hashset_id)
        finally:
            self.conn.execute("DROP TABLE IF EXISTS temp._hashset_stage")
            if details is not None:
                details.close()
        self.conn.execute(
            "UPDATE hashsets SET count=(SELECT COUNT(*) FROM hashset_entries WHERE hashset_id=?) "
            "WHERE id=?",
            (hashset_id, hashset_id),
        )
        self.commit()
        return n

    def match_hash(self, algo: str, value: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT hs.name AS name, hs.kind AS kind, e.category AS category, "
            "e.hashset_id AS hashset_id, e.media_id AS media_id "
            "FROM hashset_entries e JOIN hashsets hs ON hs.id = e.hashset_id "
            "WHERE e.algo=? AND e.value=? LIMIT 1",
            (algo, value.lower().strip()),
        ).fetchone()

    def match_hash_all(self, algo: str, value: str) -> list[sqlite3.Row]:
        """Every set of this case that holds the hash, not just the first."""
        return self.conn.execute(
            "SELECT hs.name AS name, hs.kind AS kind, hs.vic AS vic, "
            "e.category AS category, e.hashset_id AS hashset_id, "
            "e.media_id AS media_id "
            "FROM hashset_entries e JOIN hashsets hs ON hs.id = e.hashset_id "
            "WHERE e.algo=? AND e.value=?",
            (algo, value.lower().strip()),
        ).fetchall()

    def list_hashsets(self) -> list[dict[str, Any]]:
        """This case's imported hash sets, with how many files each currently
        flags."""
        rows = self.conn.execute(
            "SELECT hs.id, hs.name, hs.kind, hs.source, hs.count, hs.imported_at, "
            "  hs.vic, "
            # counted separately because these are stored and never matched, so
            # folding them into "count" overstates what the set can flag
            "  (SELECT COUNT(*) FROM hashset_entries e WHERE e.hashset_id = hs.id "
            "     AND e.algo = ?) AS photodna "
            "FROM hashsets hs ORDER BY hs.imported_at DESC", (PHOTODNA_ALGO,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            # a file that matched two sources names this set in hashset_sources
            # even when another source is the one hashset_hit shows
            d["hits"] = self.conn.execute(
                "SELECT COUNT(*) FROM files WHERE hashset_hit = ? "
                "OR hashset_sources LIKE ? ESCAPE '!'",
                (r["name"], "%" + source_like(r["name"]) + "%")).fetchone()[0]
            out.append(d)
        return out

    def delete_hashset(self, hashset_id: int) -> str | None:
        """Remove an imported set (its entries cascade) and immediately clear the
        flags it put on files. Returns the set name, or None if it didn't exist.
        A category a file *adopted* from the set is left in place - that is now
        the examiner's, not the set's."""
        row = self.conn.execute(
            "SELECT name FROM hashsets WHERE id=?", (hashset_id,)).fetchone()
        if row is None:
            return None
        name = row["name"]
        with self.lock:
            vicdetails.delete_for(self.conn, hashset_id)
            self.conn.execute("DELETE FROM hashsets WHERE id=?", (hashset_id,))
            self.conn.execute(
                "UPDATE files SET hashset_hit=NULL, hashset_cat=NULL, "
                "hashset_kind=NULL, hashset_vic=NULL, hashset_sources=NULL, "
                "hashset_mask=NULL WHERE hashset_hit=? OR hashset_sources LIKE ? "
                "ESCAPE '!'",
                (name, "%" + source_like(name) + "%"))
            self.conn.commit()
        return name

    def drop_sources(self, *, name: str | None = None, src: str | None = None) -> int:
        """Take one set (by ``name``) or one kind of source (``src``: ``vic``,
        ``stash``, ...) off every file that carries it, keeping whatever else
        matched. A file left with no source is unflagged. Returns how many
        files lost a source. A category a file adopted from it stays: that is
        the examiner's now, the same as when a set is removed."""
        if name is not None:
            rows = self.conn.execute(
                "SELECT id, hashset_hit, hashset_sources, hashset_vic FROM files "
                "WHERE hashset_hit = ? OR hashset_sources LIKE ? ESCAPE '!'",
                (name, "%" + source_like(name) + "%")).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT id, hashset_hit, hashset_sources, hashset_vic FROM files "
                "WHERE hashset_sources LIKE ?",
                ('%"src": ' + json.dumps(src) + '%',)).fetchall()
        n = 0
        with self.lock:
            for r in rows:
                try:
                    have = json.loads(r["hashset_sources"]) if r["hashset_sources"] else []
                except ValueError:
                    have = []
                keep = [x for x in have
                        if not (x.get("name") == name if name is not None
                                else x.get("src") == src)]
                legacy = not have and name is not None and r["hashset_hit"] == name
                if len(keep) == len(have) and not legacy:
                    continue
                n += 1
                if not keep:
                    self.conn.execute(
                        "UPDATE files SET hashset_hit=NULL, hashset_cat=NULL, "
                        "hashset_kind=NULL, hashset_vic=NULL, hashset_sources=NULL, "
                        "hashset_mask=NULL WHERE id=?", (r["id"],))
                    continue
                top = keep[0]
                mask = 0
                for x in keep:
                    mask |= MATCH_BIT.get(x.get("src"), 0)
                vic_left = any(x.get("src") == "vic" for x in keep)
                self.conn.execute(
                    "UPDATE files SET hashset_hit=?, hashset_cat=?, hashset_kind=?, "
                    "hashset_sources=?, hashset_mask=?, hashset_vic=? WHERE id=?",
                    (top["name"], top.get("category"), top.get("kind"),
                     json.dumps(keep, ensure_ascii=False), mask,
                     r["hashset_vic"] if vic_left else None, r["id"]))
            self.conn.commit()
        return n

    # -- audit ------------------------------------------------------
    def audit_log(self, actor: str, action: str, detail: str = "") -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO audit(ts, actor, action, detail) VALUES(?,?,?,?)",
                (time.time(), actor, action, detail),
            )
            self.conn.commit()

    def iter_audit(self, limit: int | None = None) -> list[dict[str, Any]]:
        """The processing-history log, newest first. Each row is
        ``{ts, actor, action, detail}``. ``actor`` is either the examiner's
        name or ``TOOL_ACTOR`` for something GLEAPP did on its own (a timed
        auto-snapshot, a close-time save). ``detail`` is a JSON object for
        the actions the history panel renders specially (see app.js
        _histDetail) and free text for everything else."""
        sql = "SELECT ts, actor, action, detail FROM audit ORDER BY ts DESC, id DESC"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql)]

    def commit(self) -> None:
        with self.lock:
            self.conn.commit()

    # -- stats ------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        c = self.conn
        # an archive container (.zip / .tar found in a source) is not media - its
        # members are their own rows, and it is left out of the counts the UI and
        # reports show
        total = c.execute(
            "SELECT COUNT(*) n FROM files WHERE kind != 'archive'").fetchone()["n"]
        by_kind = {
            r["kind"]: r["n"]
            for r in c.execute(
                "SELECT kind, COUNT(*) n FROM files WHERE kind != 'archive' "
                "GROUP BY kind")
        }
        by_cat = {
            r["category"]: r["n"]
            for r in c.execute("SELECT category, COUNT(*) n FROM files GROUP BY category")
        }
        # The counts no index answers, taken in one pass over the table rather than
        # one pass each: on about 530,000 rows each pass was 0.3 s.
        one = c.execute(
            "SELECT COALESCE(SUM(reviewed = 1), 0) reviewed, "
            "COALESCE(SUM(hashset_hit IS NOT NULL), 0) hits, "
            "COALESCE(SUM(hashset_kind = 'known-good'), 0) known_good, "
            # files whose match came from a Project VIC hash-set record
            "COALESCE(SUM(hashset_vic IS NOT NULL AND kind != 'archive'), 0) vic, "
            "COALESCE(SUM(COALESCE(vstack_id, stack_id, id) != id), 0) collapsed "
            "FROM files").fetchone()
        reviewed, hits, known_good = one["reviewed"], one["hits"], one["known_good"]
        vic_matches = one["vic"]
        stacks = c.execute(
            "SELECT COUNT(DISTINCT stack_id) n FROM files WHERE stack_id IS NOT NULL"
        ).fetchone()["n"]
        clusters = c.execute(
            "SELECT COUNT(DISTINCT cluster_id) n FROM files WHERE cluster_id IS NOT NULL"
        ).fetchone()["n"]
        dupes = c.execute(
            "SELECT COUNT(*) n FROM files WHERE stack_id IS NOT NULL "
            "AND id != stack_id"
        ).fetchone()["n"]
        vstacks = c.execute(
            "SELECT COUNT(DISTINCT vstack_id) n FROM files WHERE vstack_id IS NOT NULL"
        ).fetchone()["n"]
        collapsed = one["collapsed"]
        flagged = c.execute(
            "SELECT COUNT(DISTINCT file_id) n FROM file_flags"
        ).fetchone()["n"]
        by_flag = {
            r["flag_code"]: r["n"]
            for r in c.execute("SELECT flag_code, COUNT(*) n FROM file_flags GROUP BY flag_code")
        }
        return {
            "total": total,
            "by_kind": by_kind,
            "by_category": by_cat,
            "flagged": flagged,
            "by_flag": by_flag,
            "reviewed": reviewed,
            "hashset_hits": hits,
            "vic_matches": vic_matches,
            "known_good": known_good,
            "stacks": stacks,
            "visual_stacks": vstacks,
            "clusters": clusters,
            "redundant_duplicates": dupes,
            "collapsed_away": collapsed,
        }
