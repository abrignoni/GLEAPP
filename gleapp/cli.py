"""GLEAPP command-line interface."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

from . import __version__, hashdb, imaging, lava, leapphistory, report
from .case import carry_options, image_set_source, open_case, parse_source_spec
from .pipeline import (DEFAULT_WORKERS_CAP, default_workers, heic_waiting, ingest_sources,
                       process, undecoded)
from .similar import find_similar


def _p(msg: str) -> None:
    print(msg, flush=True)


def _cli_passwords(args: argparse.Namespace) -> list:
    """The passwords the command line names: the first line of each --password-file,
    then each --password-env variable. Never an argument's value, which would show in
    the process list and the shell history."""
    out: list = []
    for path in getattr(args, "password_file", None) or []:
        try:
            first = Path(path).read_bytes().split(b"\n", 1)[0]
        except OSError as exc:
            raise ValueError(f"the password file could not be read: "
                             f"{exc.strerror or exc}") from None
        out.append(first[:-1] if first.endswith(b"\r") else first)
    for name in getattr(args, "password_env", None) or []:
        if name not in os.environ:
            raise ValueError(f"the environment variable {name} is not set")
        out.append(os.environ[name])
    return out


def _cli_key_files(args: argparse.Namespace, attr: str, what: str) -> list[bytes]:
    """The bytes of each file the repeatable option ``attr`` names."""
    out = []
    for path in getattr(args, attr, None) or []:
        out.append(_read_key_file(path, what))
    return out


def _read_key_file(path: str, what: str) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise ValueError(f"the {what} file could not be read: "
                         f"{exc.strerror or exc}") from None


def _ask_three_times(attempt, wrong: str) -> bool:
    """``attempt()`` up to three times at a terminal, until it answers True."""
    for _ in range(3):
        try:
            if attempt():
                return True
        except ValueError as exc:               # a key file that cannot be read
            print(exc, file=sys.stderr)
            continue
        print(wrong, file=sys.stderr)
    return False


def _image_name(path) -> str:
    """How an image, or a set of member images, is named in a prompt."""
    from . import archive
    return str(path) if isinstance(path, archive.MemberSet) else Path(path).name


def _is_image(path) -> bool:
    from . import archive
    return (isinstance(path, archive.MemberSet)
            or archive.archive_format(path) in archive.IMAGE_FORMATS)


def _source_images(sources) -> tuple[list, list]:
    """The paths whose own passwords are asked for, and what the volumes inside are
    unlocked in: for a set of member images, each member, then the set as a whole."""
    from . import archive
    own, inside = [], []
    for s in sources:
        if len(s.members) > 1:
            own += s.members
            inside.append(archive.MemberSet(s.members))
        elif s.kind == "archive" and _is_image(s.path) and archive.holds_own_array(s.path):
            # one image whose own partitions hold an array is read as a set of itself
            own.append(s.path)
            inside.append(archive.MemberSet([s.path]))
        else:
            own.append(s.path)
            inside.append(s.path)
    return own, inside


def _unlock(paths, args: argparse.Namespace, bitlocker=None,
            apfs=None, luks=None) -> tuple[list[str], list[str]]:
    """Open each encrypted image among ``paths`` for this session with the first
    password or private key the command line gives that opens it or, when it gives
    none, one asked for at a terminal (three tries); then the BitLocker volumes in
    each image (only in those of ``bitlocker``, when it is given), with the passwords,
    recovery passwords and startup keys the command line gives or, at a terminal, one
    asked for per volume; then the encrypted APFS volumes (only in those of ``apfs``,
    when it is given), with the passwords the command line gives or one asked for per
    volume; then the LUKS containers (only in those of ``luks``, when it is given), the
    same way. Returns the images still locked and the volumes still locked, each as a
    sentence. What opens them is held in memory only (archive.unlock_image,
    archive.unlock_bitlocker, archive.unlock_apfs, archive.unlock_luks)."""
    from . import archive

    def opens(path, password=None, private_key=None) -> bool:
        try:
            return archive.unlock_image(path, password, private_key)
        except (OSError, archive.ewfprobe.EwfError) as exc:   # not a password matter
            raise ValueError(f"{Path(path).name} could not be opened: {exc}") from None

    given = _cli_passwords(args)
    keys = _cli_key_files(args, "private_key", "private key")
    starts = _cli_key_files(args, "bitlocker_key", "startup key")
    tty = sys.stdin is not None and sys.stdin.isatty()
    images, volumes = [], []
    for path in paths:
        name = _image_name(path)
        if isinstance(path, archive.MemberSet):
            pass                          # each member's own password is asked by its path
        elif not archive.is_unlocked(path) and archive.needs_password(path):
            ok = (any(opens(path, pw) for pw in given)
                  or any(opens(path, private_key=k) for k in keys))
            if not ok and not (given or keys) and tty:
                ok = _ask_three_times(
                    lambda p=path, n=name: opens(p, getpass.getpass(f"Password for {n}: ")),
                    "That password does not open the image.")
            if not ok:
                images.append(f"{name} is {archive.encrypted_kind(path)} and opens only "
                              f"with its password; give it with --password-file or "
                              f"--password-env, or run at a terminal to be asked for it")
                continue
        elif not archive.is_unlocked(path) and archive.needs_private_key(path):
            ok = any(opens(path, private_key=k) for k in keys)
            if not ok and not keys and tty:
                ok = _ask_three_times(
                    lambda p=path, n=name: opens(p, private_key=_read_key_file(
                        input(f"Private key file for {n}: ").strip(), "private key")),
                    "That key does not open the image.")
            if not ok:
                images.append(f"{name} is {archive.encrypted_kind(path)} sealed to a "
                              f"certificate and opens only with its private key; give it "
                              f"with --private-key")
                continue
        if bitlocker is None or path in bitlocker:
            volumes += _unlock_bitlocker(path, given, starts, tty)
        if apfs is None or path in apfs:
            volumes += _unlock_apfs(path, given, tty)
        if luks is None or path in luks:
            volumes += _unlock_luks(path, given, tty)
    return images, volumes


def _unlock_bitlocker(path, given, starts, tty: bool) -> list[str]:
    """Open the BitLocker volumes in the image at ``path`` with ``given`` passwords
    and recovery passwords and ``starts`` startup keys, and at a terminal ask for each
    volume they leave locked. Returns a sentence for each volume still locked that a
    password, recovery password or startup key could have opened."""
    from . import archive

    name = _image_name(path)
    if not _is_image(path):
        return []
    if not any(v["askable"] for v in archive.bitlocker_volumes(path)):
        return []
    for secret in given:
        archive.unlock_bitlocker(path, secret=secret)
    for key in starts:
        archive.unlock_bitlocker(path, startup_key=key)
    skipped: set[str] = set()
    while tty:
        pending = [v for v in archive.bitlocker_volumes(path)
                   if v["askable"] and v["label"] not in skipped]
        if not pending:
            break
        label = pending[0]["label"]

        def attempt(lb=label) -> bool:
            secret = getpass.getpass(f"BitLocker password or recovery password for {lb} "
                                     f"of {name} (leave empty to give a startup key file): ")
            if secret:
                return archive.unlock_bitlocker(path, secret=secret)
            key = input("Startup key (.BEK) file (leave empty to leave it locked): ").strip()
            if not key:
                skipped.add(lb)
                return True
            return archive.unlock_bitlocker(path, startup_key=_read_key_file(key, "startup key"))
        if not _ask_three_times(attempt, "That does not open it."):
            skipped.add(label)
    # which option takes what opens it is said only when nothing was given (as
    # qnxprobe 1.72 does); otherwise the reader's reason stands alone
    hint = ("" if given or starts else
            ". Give its password or recovery password with --password-file or "
            "--password-env, or its startup key with --bitlocker-key")
    return [f"{v['label']} of {name} stays locked and its files are not read "
            f"({v['note']}){hint}"
            for v in archive.bitlocker_volumes(path) if v["askable"]]


def _unlock_apfs(path, given, tty: bool) -> list[str]:
    """Open the encrypted APFS volumes in the image at ``path`` with ``given``
    passwords and personal recovery keys, and at a terminal ask for each volume they
    leave locked, showing the passphrase hint it stores. Returns a sentence for each
    volume still locked that a password could have opened."""
    from . import archive

    name = _image_name(path)
    if not _is_image(path):
        return []
    if not any(v["askable"] for v in archive.apfs_volumes(path)):
        return []
    for secret in given:
        archive.unlock_apfs(path, secret)
    skipped: set[str] = set()
    while tty:
        pending = [v for v in archive.apfs_volumes(path)
                   if v["askable"] and v["label"] not in skipped]
        if not pending:
            break
        label, hint = pending[0]["label"], pending[0]["hint"]

        def attempt(lb=label, hn=hint) -> bool:
            secret = getpass.getpass(
                f"Password or personal recovery key for the encrypted APFS volume {lb} "
                f"of {name}" + (f' (its hint, as stored: "{hn}")' if hn else "")
                + " (leave empty to leave it locked): ")
            if not secret:
                skipped.add(lb)
                return True
            return archive.unlock_apfs(path, secret)
        if not _ask_three_times(attempt, "That does not open it."):
            skipped.add(label)
    hint = ("" if given else
            ". Give its password or personal recovery key with --password-file or "
            "--password-env")
    return [f"{v['label']} of {name} stays locked and its files are not read "
            f"({v['note']}){hint}"
            for v in archive.apfs_volumes(path) if v["askable"]]


def _unlock_luks(path, given, tty: bool) -> list[str]:
    """Open the LUKS containers in the image at ``path`` with ``given`` passphrases,
    and at a terminal ask for each container they leave locked. Returns a sentence for
    each container still locked that a passphrase could have opened."""
    from . import archive

    name = _image_name(path)
    if not _is_image(path):
        return []
    found = archive.luks_volumes(path)
    # A container the reader cannot try a passphrase on (no pycryptodome, a header
    # or cipher it refuses) says why when one was given, since it was not tried there:
    # since qnxprobe 1.72 that reason is known before any passphrase is tried.
    untried = [f"the LUKS container in {v['label']} of {name} stays locked and its files "
               f"are not read ({v['note']}), so the passphrase given was not tried on it"
               for v in found if given and not v["open"] and not v["askable"]]
    if not any(v["askable"] for v in found):
        return untried
    for secret in given:
        archive.unlock_luks(path, secret)
    skipped: set[str] = set()
    while tty:
        pending = [v for v in archive.luks_volumes(path)
                   if v["askable"] and v["label"] not in skipped]
        if not pending:
            break
        label = pending[0]["label"]

        def attempt(lb=label) -> bool:
            secret = getpass.getpass(f"Passphrase for the LUKS container in {lb} of {name} "
                                     f"(leave empty to leave it locked): ")
            if not secret:
                skipped.add(lb)
                return True
            return archive.unlock_luks(path, secret)
        if not _ask_three_times(attempt, "That does not open it."):
            skipped.add(label)
    hint = "" if given else ". Give its passphrase with --password-file or --password-env"
    return untried + [
        f"the LUKS container in {v['label']} of {name} stays locked and its files are "
        f"not read ({v['note']}){hint}"
        for v in archive.luks_volumes(path) if v["askable"]]


def _unlock_case(case, args: argparse.Namespace) -> None:
    """Open the case's encrypted image sources, and the BitLocker volumes, encrypted
    APFS volumes and LUKS containers the ingest read through in them, for this session, and say which are left
    locked: files read from them fail until what opens them is given."""
    from . import archive

    recs = list(archive.source_records(case).values())
    singles = [r for r in recs if not r.get("members")]
    images, volumes = _unlock([r["path"] for r in singles], args,
                              bitlocker={r["path"] for r in singles if r["bitlocker"]},
                              apfs={r["path"] for r in singles if r["apfs"]},
                              luks={r["path"] for r in singles if r["luks"]})
    for r in recs:
        if r.get("members"):
            ref = archive.image_ref(r)
            more, _none = _unlock(list(ref), args, bitlocker=set(), apfs=set(), luks=set())
            images += more
            _imgs, inside = _unlock([ref], args,
                                    bitlocker={ref} if r["bitlocker"] else set(),
                                    apfs={ref} if r["apfs"] else set(),
                                    luks={ref} if r["luks"] else set())
            volumes += inside
    for line in images:
        print(f"warning: {line}; files read from it will fail", file=sys.stderr)
    for line in volumes:
        print(f"warning: {line}", file=sys.stderr)


def cmd_init(args: argparse.Namespace) -> int:
    case = open_case(args.case, create=True, examiner=args.examiner)
    if args.name:
        case.db.set_meta("case_name", args.name)
    _p(f"Initialised case '{case.db.get_meta('case_name')}' at {case.root}")
    case.close()
    return 0


def cmd_region(args: argparse.Namespace) -> int:
    """Show or set the category region new cases are created with."""
    from . import appconfig, regions
    if args.region:
        if not regions.is_region(args.region):
            _p(f"Unknown region {args.region!r}. Choose one of: "
               + ", ".join(c["id"] for c in regions.choices()))
            return 2
        appconfig.set_region(args.region)
    cur = appconfig.get_region()
    for c in regions.choices():
        _p(f"{'*' if c['id'] == cur else ' '} {c['id']:<8} {c['label']}")
    if cur is None:
        _p(f"No region chosen yet; new cases use {regions.DEFAULT_REGION}.")
    return 0


def _ingest_sources(args: argparse.Namespace):
    """The sources and job-file meta an ingest command names. Several paths are the
    member images of one source (a RAID set), read together; paths that open the same
    disk are read once and said so. One disk image that holds part of an md array or
    LVM2 volume group, and not all of it, has the other members looked for beside it,
    by what each file records about itself (archive.find_members), unless
    ``--no-find-members``: the whole search is printed and what it found is read with
    it, and the case records the search and its outcome. Nothing is asked."""
    from . import archive

    given = args.source if isinstance(args.source, list) else [args.source]
    if len(given) > 1:
        src = image_set_source(given)
        for note in src.notes:
            _p(f"Note: {note}.")
        for copy in src.copies:
            _p(f"Warning: {copy}.")
        return [src], {}
    sources, meta = parse_source_spec(given[0])
    if (len(sources) != 1 or sources[0].kind != "archive" or len(sources[0].members) > 1
            or archive.archive_format(sources[0].path) not in archive.IMAGE_FORMATS):
        return sources, meta
    # an encrypted image given is opened first, so the search can read it
    images, _volumes = _unlock([sources[0].path], args, bitlocker=set(), apfs=set(),
                               luks=set())
    if images:
        raise ValueError("; ".join(images))  # what the ingest says for one it cannot open
    name = Path(sources[0].path).name
    if args.no_find_members:
        pre = archive.find_members(sources[0].path, search=False)
        if pre["incomplete"]:
            sources[0].discovery = archive.discovery_record("not-searched",
                                                            missing=pre["missing"])
            _p(f"{name} holds part of a RAID set; its other member images were not "
               "looked for (--no-find-members):")
            for line in pre["missing"]:
                _p(f"  missing   {line}")
        return sources, meta
    found = archive.find_members(sources[0].path)
    if found["error"]:
        _p(f"The other member images of {name} were not looked for: {found['error']}")
    if not found["searched"]:
        return sources, meta
    _p(f"Looking for the other member images of {name} "
       "(--no-find-members to read it alone):")
    for line in found["lines"]:
        _p(f"  {line}")
    if not found["added"]:
        sources[0].discovery = archive.discovery_record(
            "nothing-added", unused=found["unused"], missing=found["missing"])
        _p(f"No other member image was found; reading {name} alone.")
        return sources, meta
    src = image_set_source(found["paths"], found=[a["path"] for a in found["added"]],
                           name=sources[0].name,
                           discovery=archive.discovery_record(
                               "used", [a["path"] for a in found["added"]],
                               found["unused"], found["missing"]))
    carry_options(src, sources[0])
    for note in src.notes:
        _p(f"Note: {note}.")
    for copy in src.copies:
        _p(f"Warning: {copy}.")
    _p(f"Reading {len(src.members) or 1} member images as one source, {src.name}.")
    return [src], meta


def cmd_ingest(args: argparse.Namespace) -> int:
    case = open_case(args.case, create=True, examiner=args.examiner)
    try:
        sources, meta = _ingest_sources(args)
    except Exception:
        case.close()
        raise
    if meta.get("case"):
        case.db.set_meta("case_name", str(meta["case"]))
    if meta.get("examiner"):
        case.examiner = str(meta["examiner"])
    if args.stage:
        for s in sources:
            if s.kind == "archive":
                s.stage = True
    own, inside = _source_images(sources)
    images, _none = _unlock(own, args, bitlocker=set(), apfs=set(), luks=set())
    volumes: list[str] = []
    if not images:
        _imgs, volumes = _unlock(inside, args)
    if images:
        case.close()
        raise ValueError("; ".join(images))
    for line in volumes:
        print(f"warning: {line}", file=sys.stderr)
    _unlock_case(case, args)
    _p(f"Sources ({len(sources)}):")
    for s in sources:
        how = ""
        if s.kind == "archive":
            how = "  [copied into the case]" if s.stage else "  [read from the archive on demand]"
        if len(s.members) > 1:
            _p(f"  - {s.name}: {len(s.members)} member images{how}")
            for m in s.members:
                _p(f"      {m}" + ("  (found beside the image given)" if m in s.found else ""))
        else:
            _p(f"  - {s.name}: {s.path}{how}")
    n = ingest_sources(case, sources)
    for s in sources:
        for line in _raid_lines(case, s):
            _p(line)
        for line in _padded_lines(case, s):
            _p(f"warning: {line}")
        if s.maybe_moved:
            _p(f"warning: {s.name} was added as a new source. {s.maybe_moved} is not where or as the "
               f"case recorded it, and this file is the same size. If it is the same one, "
               f"its files are now in the case twice. Relink {s.maybe_moved} instead of adding it "
               f"again.")
    _p(f"Registered {n} files.")
    if not args.no_process:
        _run_process(case, args)
    case.close()
    return 0


def _raid_lines(case, src) -> list[str]:
    """The vendored reader's report of what it assembled from a set's member images
    (each array and its roles, a role missing and rebuilt from parity, a member left
    out and why), as the case keeps it and as qnxprobe and DLEAPP print it. Empty for
    a source that is not a set, which keeps no such report."""
    if src.kind != "archive":
        return []
    from . import archive
    rec = archive.source_record(case, src.name) or {}
    return [str(line) for line in rec.get("raid") or []] if rec.get("members") else []


def _padded_lines(case, src) -> list[str]:
    """What the case records of the acquisition chunks the walk read with zeros where
    their stored data ran out (see archive.padded_lines). Empty for any other source."""
    if src.kind != "archive":
        return []
    from . import archive
    rec = archive.source_record(case, src.name) or {}
    return [str(line) for key in ("padded_chunks", "checksum_chunks")
            for line in rec.get(key) or []]


def _run_process(case, args) -> None:
    def progress(done: int, total: int) -> None:
        pct = 100 * done // max(total, 1)
        print(f"\r  processing {done}/{total} ({pct}%)", end="", flush=True)

    waiting = heic_waiting(case)
    install = imaging.heic_help() if waiting else ""
    if install:
        _p(f"warning: This computer cannot decode HEVC. {waiting:,} HEIC photo(s), counted by "
           f"file name. {install}")
    _p("Processing...")
    stats = process(
        case,
        force=args.force,
        workers=args.workers,
        keyframes=args.keyframes,
        screen=not args.no_screen,
        phash_cluster_threshold=args.cluster_threshold,
        progress=progress,
    )
    print()
    _p(json.dumps(stats.as_dict(), indent=2))
    videos = undecoded(case)[1]
    if videos:
        _p(f"warning: {videos:,} video(s) in the case were not decoded and have no picture: the "
           f"computer that processed them had no HEVC decoder. {imaging.heic_help()}")
    if getattr(args, "c2pa", False):
        _read_c2pa(case, reread=False, workers=args.workers)


def _read_c2pa(case, *, reread: bool, workers: int) -> dict:
    from . import provenance

    def progress(done: int, total: int) -> None:
        print(f"\r  reading Content Credentials {done}/{total}", end="", flush=True)

    _p("Reading Content Credentials (C2PA)...")
    counts = provenance.read_pass(case, reread=reread, workers=workers, progress=progress)
    print()
    _p(f"Read {counts['read']:,} file(s): {counts['c2pa']:,} with a C2PA manifest, "
       f"{counts['xmp']:,} with only an XMP source type, {counts['none']:,} with neither, "
       f"{counts['unsettled']:,} not settled; {counts['failed']:,} could not be read.")
    return counts


def cmd_provenance(args: argparse.Namespace) -> int:
    case = open_case(args.case, examiner=args.examiner)
    _unlock_case(case, args)
    _read_c2pa(case, reread=args.reread, workers=args.workers)
    case.close()
    return 0


def cmd_process(args: argparse.Namespace) -> int:
    case = open_case(args.case, examiner=args.examiner)
    _unlock_case(case, args)
    _run_process(case, args)
    case.close()
    return 0


def cmd_hashset(args: argparse.Namespace) -> int:
    from . import hashstore

    if args.rm is not None:
        hashstore.delete_set(args.rm)
        _p(f"Removed global hash set {args.rm}.")
        return 0

    if args.list:
        s = hashstore.summary()
        _p(f"Global hash store: {s['entries']:,} entries across {len(s['sets'])} set(s)")
        for hs in s["sets"]:
            pdna = int(hs.get("photodna") or 0)
            count = (f"{hs['count']:,}" if hs.get("status") == "complete" else
                     "incomplete: the import did not finish (or is still running "
                     "elsewhere); import the file again under this name")
            _p(f"  [{hs['id']}] {hs['name']}  {count}  ({hs['kind']})"
               + (f"  [{pdna:,} PhotoDNA, not matched]" if pdna else ""))
        return 0

    if not args.to_global:
        # Each of these reads or builds a SQLite hash database, and only the
        # global store imports one (see hashdb.case_refusal). Refused before
        # anything is built, rather than ignored.
        only_global = [flag for flag, value in (
            ("--table", args.table), ("--algos", args.algos),
            ("--schema", args.schema), ("--full", args.full),
            ("--base", args.base), ("--delta", args.delta)) if value]
        if only_global:
            verb = "applies" if len(only_global) == 1 else "apply"
            _p(f"error: {', '.join(only_global)} {verb} only to a SQLite hash "
               "database, which a case does not import; add --global")
            return 2

    # NSRL RDSv3 helpers: build a .db from a full .sql dump, and/or apply a delta
    src = args.file
    if args.schema and args.full:
        out = Path(args.full).with_suffix(".db")
        _p(f"Building {out.name} from {Path(args.schema).name} + {Path(args.full).name} …")
        src = str(hashstore.build_db(args.schema, args.full, out_db=out))
    if args.delta:
        base = src or args.base
        if not base:
            _p("error: --delta needs a base full .db (positional arg or --base)")
            return 2
        _p(f"Applying {Path(args.delta).name} onto a copy of {Path(base).name} …")
        src = str(hashstore.apply_delta(base, args.delta))
        _p(f"  updated database: {src}")

    if not src:
        _p("error: give a hash list (VIC json / CSV / text, or a SQLite .db with "
           "--global), or --list, or --schema/--full/--delta with --global to build one")
        return 2

    algos = tuple(a.strip() for a in args.algos.split(",")) if args.algos else None
    name = args.name or Path(src).stem
    last = [0.0]
    import time as _time

    def prog(seen: int, added: int) -> None:
        now = _time.monotonic()
        if now - last[0] >= 5:
            last[0] = now
            _p(f"  … {seen:,} rows scanned, {added:,} unique hashes stored")

    counts = hashdb.ListCounts()
    if args.to_global:
        if (args.table or args.algos) and not hashdb.is_sqlite_file(src):
            # Both choose what to read from a SQLite database. With a text or
            # JSON list they used to be ignored, so --algos md5 still stored
            # every SHA-256 the list held.
            chosen = [flag for flag, value in (
                ("--table", args.table), ("--algos", args.algos)) if value]
            verb, them = ("applies", "it") if len(chosen) == 1 else ("apply", "them")
            _p(f"error: {', '.join(chosen)} {verb} only to a SQLite hash database, "
               f"and {Path(src).name} is not one; leave {them} off to import the list")
            return 2
        hs_id, added = hashstore.import_path(
            src, name=name, kind=args.kind, table=args.table,
            algos=algos, progress=prog, counts=counts)
        _p(f"Imported '{name}' into the global store: {added:,} hashes.")
        note = hashdb.photodna_note(hashstore.algo_counts(hs_id))
    else:
        # checked before the case is opened, so a refused file creates no case
        refusal = (hashdb.case_refusal(src) or hashdb.kind_refusal(src, args.kind)
                   or hashdb.no_hash_refusal(src))
        if refusal:
            raise ValueError(refusal)
        case = open_case(args.case, create=True, examiner=args.examiner)
        hs_id, added = hashdb.import_hashset(
            case.db, src, name=name, kind=args.kind, actor=case.examiner,
            counts=counts)
        _p(f"Imported hash set '{name}' into the case: {added:,} entries.")
        note = hashdb.photodna_note(hashdb.algo_counts(case.db.conn, hs_id))
        case.close()
    for extra in (counts.skipped_note(), note):
        if extra:
            _p(f"  {extra}")
    return 0


def cmd_stash(args: argparse.Namespace) -> int:
    """Manage the local hash stash (examiner's own category 1-3 MD5s).

    Its own portable file, separate from the global/NSRL store - share it by
    ``--export`` + a colleague's ``--merge``, or point a team at one file with
    ``--set-path`` (or $GLEAPP_STASH_PATH).
    """
    from . import appconfig, stash

    if args.set_path is not None:
        p = stash.set_path(args.set_path or None)
        _p(f"Stash file is now: {p}")
        return 0

    if args.clear:
        n = stash.clear()
        _p(f"Local hash stash cleared — {n:,} entries removed.")
        return 0

    if args.export:
        dest = stash.export(Path(args.export))
        _p(f"Wrote the stash to {dest}")
        return 0

    if args.merge_precategorized:
        res = stash.merge_precategorized(Path(args.merge_precategorized),
                                         appconfig.get_region())
        _p(f"Merged {Path(args.merge_precategorized).name}: +{res['added']:,} new, "
           f"{res['total']:,} total; {res['skipped_category']:,} of {res['records']:,} "
           f"records were outside the {res['region']} stash categories and "
           f"{res['skipped_no_md5']:,} had no MD5.")
        return 0

    if args.merge:
        res = stash.merge(Path(args.merge))
        _p(f"Merged {Path(args.merge).name}: +{res['added']:,} new, "
           f"{res['total']:,} total.")
        return 0

    if args.add:
        case = open_case(args.case, examiner=args.examiner)
        label = case.db.get_meta("case_name") or Path(args.case).name
        cats = stash.stash_categories(case.db.scheme.id)
        ph = ",".join("?" * len(cats))
        rows = case.db.conn.execute(
            f"SELECT md5, category FROM files WHERE category IN ({ph}) "
            "AND md5 IS NOT NULL AND md5 != ''", cats).fetchall()
        res = stash.add(((r["md5"], r["category"], label) for r in rows),
                        case.db.scheme.id)
        case.db.audit_log(args.examiner, "stash_add",
                          f"{res['submitted']} md5s, {res['added']} new")
        case.close()
        _p(f"Stash: +{res['added']:,} new ({res['submitted']:,} submitted), "
           f"{res['total']:,} total.")
        return 0

    s = stash.summary(appconfig.get_region())
    _p(f"Local hash stash: {s['total']:,} MD5(s)"
       + (f", updated {s['updated']:.0f}" if s["updated"] else " (empty)"))
    _p(f"  file: {s['path']}" + ("  (shared)" if s["shared"] else ""))
    for rid, n in sorted(s["by_region"].items()):
        _p(f"  {rid}: {n:,}")
    for code, n in sorted(s["by_category"].items()):
        _p(f"  {s['region']} category {code}: {n:,}")
    return 0


def cmd_source(args: argparse.Namespace) -> int:
    """Archive sources: list them, relink one whose zip moved, copy one into the
    case, or drop the copies again."""
    from . import archive

    if args.action != "list" and not args.name:
        raise ValueError(f"'source {args.action}' needs a source name (see 'source list')")
    if args.action == "relink" and not args.path:
        raise ValueError("'source relink' needs the zip's new path")
    case = open_case(args.case, examiner=args.examiner)
    try:
        if args.action in ("stage", "carve"):
            _unlock_case(case, args)
        if args.action == "list":
            rows = archive.source_status(case)
            if not rows:
                _p("No archive sources in this case.")
            for s in rows:
                members = s.get("members") or []
                _p(f"  {s['name']}: {s['files']:,} files, {s['format']}, {s['mode']}, "
                   f"{s['status']}  " + (f"{len(members)} member image"
                                         f"{'' if len(members) == 1 else 's'}" if members
                                         else s["path"]))
                for m in members:
                    _p(f"      {m['status']}  {m['path']}"
                       + ("  (found beside the image given)" if m.get("found") else ""))
                for line in (s.get("set_notes") or []) + (s.get("discovery_lines") or []):
                    _p(f"      {line}")
            return 0
        if args.action == "relink":
            s = archive.relink_source(case, args.name,
                                      args.path[0] if len(args.path) == 1 else args.path)
            if s.get("members"):
                n = len(s["members"])
                _p(f"{s['name']} now reads its {n} member image{'' if n == 1 else 's'} "
                   f"from ({s['status']}):")
                for m in s["members"]:
                    _p(f"  {m['path']}")
            else:
                _p(f"{s['name']} now reads from {s['path']} ({s['status']}).")
            return 0
        if args.action == "stage":
            def progress(done: int, total: int) -> None:
                print(f"\r  copying {done}/{total}", end="", flush=True)

            n = archive.stage_source(case, args.name, progress=progress)
            print()
            _p(f"Copied {n:,} files into the case; {args.name} is self-contained now.")
            return 0
        if args.action == "carve":
            def carve_progress(done: int) -> None:
                print(f"\r  {done:,} files", end="", flush=True)

            recovered, offsets = archive.recover_deleted(
                case, args.name, progress=carve_progress)
            print()
            n = archive.carve_source(case, args.name,
                                     unallocated_only=args.unallocated_only,
                                     extra_skip=offsets, progress=carve_progress)
            print()
            _p(f"Recovered {recovered:,} deleted file(s) from deleted records (with their "
               f"name, NTFS/FAT32/exFAT and YAFFS2/JFFS2/UBIFS, resident NTFS files included) "
               f"and {n:,} by signature "
               f"carving (no name or date) from {args.name}; run 'process' to hash and "
               f"thumbnail them.")
            return 0
        n = archive.unstage_source(case, args.name)
        _p(f"Removed {n:,} copies; {args.name} is read from the archive on demand again.")
        return 0
    except archive.ArchiveUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        case.close()


def cmd_maps(args: argparse.Namespace) -> int:
    """Offline basemaps: list, import, remove, or choose the active one."""
    from . import basemaps

    if args.action == "list":
        rows = basemaps.list_basemaps()
        if not rows:
            _p("No basemaps imported. 'gleapp maps import FILE' takes a .pmtiles or a "
               "raster .mbtiles; the README's Maps section says how to get one.")
        for b in rows:
            mark = "*" if b["active"] else " "
            gone = "" if b["present"] else "  (file missing)"
            _p(f"{mark} {b['name']}: {b['format']}, {b['size']:,} bytes, zoom "
               f"{b['min_zoom']}-{b['max_zoom']}, sha256 {b['sha256']}{gone}")
        return 0
    if args.action == "import":
        if not args.path:
            raise ValueError("'maps import' needs the basemap file to import")
        last = [0.0]

        def progress(done: int, total: int) -> None:
            import time as _time
            if _time.monotonic() - last[0] >= 1 or done == total:
                last[0] = _time.monotonic()
                print(f"\r  copying {done / 1e6:,.0f} / {total / 1e6:,.0f} MB", end="", flush=True)

        rec = basemaps.import_basemap(args.path, name=args.name, progress=progress)
        print()
        _p(f"Imported {rec['name']} ({rec['format']}, zoom {rec['min_zoom']}-{rec['max_zoom']}), "
           f"sha256 {rec['sha256']}")
        _p(f"  active basemap: {basemaps.get_active()}")
        return 0
    # remove or use
    target = args.path or args.name
    if not target:
        raise ValueError(f"'maps {args.action}' needs the basemap's name (see 'maps list')")
    if args.action == "remove":
        if not basemaps.remove_basemap(target):
            raise ValueError(f"no basemap named {target!r}")
        _p(f"Removed {target}.")
    else:
        basemaps.set_active(target)
        _p(f"Active basemap: {target}")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    case = open_case(args.case)
    _p(json.dumps(case.db.stats(), indent=2))
    case.close()
    return 0


def cmd_screen(args: argparse.Namespace) -> int:
    from .detect import face_backend
    from .pipeline import screen_pass

    case = open_case(args.case, examiner=args.examiner)
    _p(f"Face/skin screening (backend: {face_backend()})…")

    def progress(done: int, total: int) -> None:
        print(f"\r  {done}/{total}", end="", flush=True)

    n = screen_pass(case, workers=args.workers, progress=progress)
    print()
    _p(f"Screened {n} files.")
    case.close()
    return 0


def cmd_similar(args: argparse.Namespace) -> int:
    case = open_case(args.case)
    hits = find_similar(case, args.file_id, threshold=args.threshold, limit=args.limit)
    for h in hits:
        _p(f"{h['distance']:>3}  {h['similarity']:>5}%  [{h['id']}] {h['rel_path']}")
    _p(f"{len(hits)} similar file(s).")
    case.close()
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    case = open_case(args.case)
    _unlock_case(case, args)
    where = args.where or {
        "categorized": "category != 5",
        "uncategorized": "category = 5",
        "flags": "id IN (SELECT file_id FROM file_flags)",
    }.get(args.scope, "")
    tag = f"_{args.scope}" if args.scope != "all" and not args.where else ""
    # a file whose match came from a Project VIC hash-set record
    vic = {"only": "hashset_vic IS NOT NULL", "exclude": "hashset_vic IS NULL"}.get(
        args.vic_matches)
    if vic:
        where = f"({where}) AND {vic}" if where else vic
        tag += "_vicmatches" if args.vic_matches == "only" else "_novicmatches"
    fields = None
    if args.no_vic_details:
        fields = [k for k in report.DEFAULT_REPORT_FIELDS if not k.startswith("vic_")]
    out_dir = case.report_dir
    made = []
    notes: list[str] = []
    fmts = args.format or ["html", "csv", "json"]
    if args.no_media and "lava" in fmts:
        _p("A LAVA report carries the media itself and cannot be metadata-only; "
           "drop --no-media or the lava format.")
        case.close()
        return 2
    if args.no_media:
        tag += "_metadata"
    if "csv" in fmts:
        made.append(report.export_csv(case, out_dir / f"report{tag}.csv", where))
    if "json" in fmts:
        made.append(report.export_json(case, out_dir / f"report{tag}.json", where))
    if "html" in fmts:
        made.append(report.export_html(case, out_dir / f"report{tag}.html", where,
                                       full_images=not args.thumbs_only,
                                       full_videos=not args.thumbs_only,
                                       maps=not args.no_maps, fields=fields,
                                       thumbs=not args.no_media,
                                       by_flag=args.scope == "flags",
                                       exiftool=args.exiftool, c2pa=args.c2pa,
                                       gray=args.grayscale))
    if "kml" in fmts:
        made.append(report.export_kml(case, out_dir / f"geolocation{tag}.kmz", where,
                                      thumbs=not args.no_media))
    if "md5" in fmts:
        made.append(report.export_md5(case, out_dir / f"md5{tag}.csv", where))
    if "vic" in fmts:
        made.append(report.export_projectvic(
            case, out_dir / "projectvic_export.json",
            only_categorized=args.scope == "categorized", notes=notes))
    if "lava" in fmts:
        # A folder rather than a file: LAVA opens a project, and the media it shows
        # lives beside the manifest.
        def prog(done: int, total: int) -> None:
            if total and (done == total or done % 250 == 0):
                _p(f"  media {done}/{total}")
        made.append(lava.export_lava(case, out_dir / f"lava{tag}", where,
                                     thumbs=args.lava_thumbs, link=args.link,
                                     maps=not args.no_maps,
                                     keyframes=not args.no_keyframes, progress=prog))
        leapphistory.record_report(made[-1])
    for m in made:
        _p(f"  wrote {m}")
    for n in notes:
        _p(f"  note: {n}")
    case.close()
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    import threading
    import webbrowser

    from .web.app import create_app

    has_case = (Path(args.case) / "case.gleapp").exists()
    app = create_app(args.case if has_case else None)
    url = f"http://{args.host}:{args.port}"
    _p(f"GLEAPP review UI -> {url}  (Ctrl-C to stop)")
    if not has_case:
        _p("No case at that path yet - the launcher will open in the browser.")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=args.host, port=args.port, debug=args.debug, use_reloader=False)
    return 0


def cmd_desktop(args: argparse.Namespace) -> int:
    from .desktop import main as desktop_main

    has_case = (Path(args.case) / "case.gleapp").exists()
    return desktop_main([args.case] if has_case else [])


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="gleapp", description="GLEAPP media forensics toolkit")
    ap.add_argument("--version", action="version", version=f"GLEAPP {__version__}")
    ap.add_argument("-c", "--case", default="case", help="case directory (default: ./case)")
    ap.add_argument("--examiner", default=None,
                    help="examiner name for the audit log (default: keep the case's "
                         "stored name, or 'examiner' for a brand-new case)")
    ap.add_argument("--password-file", metavar="FILE", action="append", default=[],
                    help="for an encrypted image source (an Apple disk image, an "
                         "encrypted AFF or an FTK Imager AD-encrypted set), or a BitLocker "
                         "volume, encrypted APFS volume or LUKS container in one: a password "
                         "(for BitLocker, a password or recovery password; for APFS, a "
                         "password or personal recovery key; for LUKS, a passphrase), the "
                         "first line of FILE. Repeatable; each opens "
                         "with the first that opens it. Held in memory for this run only")
    ap.add_argument("--password-env", metavar="NAME", action="append", default=[],
                    help="for an encrypted image source, or a BitLocker volume, encrypted "
                         "APFS volume or LUKS container in one: a password, from the "
                         "environment variable NAME. "
                         "Repeatable. Without either, GLEAPP asks at a terminal")
    ap.add_argument("--private-key", metavar="FILE", action="append", default=[],
                    help="for an image source sealed to a certificate (an encrypted AFF, "
                         "an Apple disk image or an FTK Imager AD-encrypted set): the "
                         "certificate's RSA private key, unencrypted, as PEM or DER. "
                         "Repeatable. Held in memory for this run only")
    ap.add_argument("--bitlocker-key", metavar="FILE", action="append", default=[],
                    help="for a BitLocker volume in an image source: its startup key "
                         "(.BEK) file. Repeatable. Held in memory for this run only")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("region", help="show or set the category region (the locked "
                                      "categories new cases are created with)")
    s.add_argument("region", nargs="?", help="region id, e.g. US, UK, AU")
    s.set_defaults(func=cmd_region)

    s = sub.add_parser("init", help="create an empty case")
    s.add_argument("--name")
    s.set_defaults(func=cmd_init)

    def add_proc_opts(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--force", action="store_true", help="reprocess already-done files")
        sp.add_argument("--workers", type=int, default=default_workers(),
                        help="files processed at once (default: logical processors, "
                             f"at most {DEFAULT_WORKERS_CAP}; here {default_workers()})")
        sp.add_argument("--keyframes", type=int, default=6, help="frames per video")
        sp.add_argument("--no-screen", action="store_true", help="skip face/skin screening")
        sp.add_argument("--cluster-threshold", type=int, default=8)
        sp.add_argument("--c2pa", action="store_true",
                        help="after processing, read the Content Credentials (C2PA) and "
                             "IPTC digital source type of every picture and video not "
                             "read yet")

    s = sub.add_parser("ingest", help="ingest a folder, a full-file-system extraction archive "
                                      "(zip or tar), a disk image (E01, s01, Ex01, AFF, AFF4, "
                                      "DMG, VHD, VHDX, VMDK, QCOW, raw, or a split raw "
                                      "set), logical evidence (L01, Lx01, AD1), or a "
                                      "JSON spec, then process")
    s.add_argument("source", nargs="+",
                   help="folder path, extraction .zip or .tar "
                                 "(plain, .gz, .bz2 or .xz), a disk image (.E01, .s01, "
                                 ".Ex01, .aff, .afm, .aff4, .dmg with any .dmgpart files, "
                                 ".sparseimage, a .sparsebundle folder, a .vhd, .vhdx, "
                                 ".vmdk or .qcow2, a raw "
                                 ".img/.dd, or any segment of a numbered split set), "
                                 "OR .json spec file. Several disk images are the "
                                 "member images of one RAID set, read as one source")
    s.add_argument("--no-find-members", action="store_true",
                   help="read one disk image alone, without looking beside it for the "
                        "other member images of a RAID set it belongs to")
    s.add_argument("--no-process", action="store_true", help="register files only")
    s.add_argument("--stage", action="store_true",
                   help="copy the media out of an extraction archive into the case, so the "
                        "case is self-contained (default: read it from the archive on demand; "
                        "a compressed tar is always copied out)")
    add_proc_opts(s)
    s.set_defaults(func=cmd_ingest)

    s = sub.add_parser("source",
                       help="extraction archives and disk images: list them, relink a moved "
                            "one, copy one into the case (stage) and back (unstage), or "
                            "carve a disk image for what a walk of it could not reach")
    s.add_argument("action",
                   choices=["list", "relink", "stage", "unstage", "carve"])
    s.add_argument("name", nargs="?", help="source name, as shown by 'source list'")
    s.add_argument("path", nargs="*", help="relink: where the archive is now; for a "
                                           "source read from several member images, "
                                           "where each is now, or one of them when the "
                                           "others sit beside it under the same names")
    s.add_argument("--unallocated-only", action="store_true",
                   help="carve: scan only the space no volume claims, which is the "
                        "only part a walk cannot reach. Falls back to the whole "
                        "image when a volume cannot report its free space, rather "
                        "than leaving part of the disk unscanned")
    s.set_defaults(func=cmd_source)

    s = sub.add_parser("process", help="(re)run processing on the current case")
    add_proc_opts(s)
    s.set_defaults(func=cmd_process)

    s = sub.add_parser("hashset",
                       help="import a known-hash list (SQLite / NSRL RDSv3 / VIC / CSV)")
    s.add_argument("file", nargs="?", help="hash list (.json/.csv/.txt, or a SQLite "
                                           ".db with --global); omit with --list "
                                           "or --schema/--full")
    s.add_argument("--name")
    s.add_argument("--kind", choices=["known", "known-good", "other"], default="known")
    s.add_argument("--global", dest="to_global", action="store_true",
                   help="import into the shared global store (all cases use it)")
    s.add_argument("--table", help="SQLite, with --global: table/view with the hash "
                                   "columns (default: auto - METADATA / FILE / DISTINCT_HASH)")
    s.add_argument("--algos", help="SQLite, with --global: comma list to import, e.g. "
                                   "sha256,sha1 (default: all of md5,sha1,sha256 present)")
    s.add_argument("--schema", help="the schema script a --full dump is built on, "
                                    "e.g. the .schema.sql in an NSRL zip")
    s.add_argument("--full", help="a full SQL data dump to build into a .db (with "
                                  "--schema); NIST publishes a full NSRL release as a "
                                  ".db, which is imported directly")
    s.add_argument("--base", help="NSRL: previous full <set>.db to apply --delta onto")
    s.add_argument("--delta", help="NSRL: <set>_delta.sql to merge onto the base .db")
    s.add_argument("--list", action="store_true", help="list the global store's sets")
    s.add_argument("--rm", type=int, metavar="ID", help="remove a global set by id")
    s.set_defaults(func=cmd_hashset)

    s = sub.add_parser("stash",
                       help="local hash stash: your category 1-3 MD5s, re-used across cases")
    s.add_argument("--add", action="store_true",
                   help="add the current case's category 1-3 MD5s to the stash")
    s.add_argument("--clear", action="store_true", help="erase the entire stash")
    s.add_argument("--export", metavar="FILE",
                   help="write the stash to FILE (.csv = hash list, else a portable .hstash copy)")
    s.add_argument("--merge", metavar="FILE",
                   help="fold another examiner's stash (.csv, .hstash, or .gleapp) into yours")
    s.add_argument("--merge-precategorized", metavar="FILE",
                   help="fold an external pre-categorized hash set (JSON records with "
                        "MD5 and Category) into yours")
    s.add_argument("--set-path", metavar="PATH", default=None,
                   help="use a different stash file (e.g. on a shared drive); "
                        "pass '' to reset to the per-user default")
    s.set_defaults(func=cmd_stash)

    s = sub.add_parser("maps",
                       help="offline basemaps for the gallery map: list, import a .pmtiles or "
                            "raster .mbtiles, remove, or choose the active one")
    s.add_argument("action", choices=["list", "import", "remove", "use"])
    s.add_argument("path", nargs="?", help="import: the basemap file; remove/use: its name")
    s.add_argument("--name", help="import: the name to file it under (default: the file name)")
    s.set_defaults(func=cmd_maps)

    s = sub.add_parser("stats", help="print case statistics")
    s.set_defaults(func=cmd_stats)

    s = sub.add_parser("screen", help="run face/skin screening on an existing case")
    s.add_argument("--workers", type=int, default=4)
    s.set_defaults(func=cmd_screen)

    s = sub.add_parser("provenance",
                       help="read the Content Credentials (C2PA) and IPTC digital source "
                            "type of every picture and video not read yet. Nothing is "
                            "verified: signers and times are as the files state")
    s.add_argument("--reread", action="store_true",
                   help="read every picture and video again, not only those not read yet")
    s.add_argument("--workers", type=int, default=4)
    s.set_defaults(func=cmd_provenance)

    s = sub.add_parser("similar", help="list files perceptually similar to FILE_ID")
    s.add_argument("file_id", type=int)
    s.add_argument("--threshold", type=int, default=12)
    s.add_argument("--limit", type=int, default=200)
    s.set_defaults(func=cmd_similar)

    s = sub.add_parser("report", help="export CSV/JSON/HTML/KML/MD5-list/VIC")
    s.add_argument("--format", nargs="+",
                   choices=["csv", "json", "html", "kml", "md5", "vic", "lava"])
    s.add_argument("--scope", default="all",
                   choices=["all", "categorized", "uncategorized", "flags"],
                   help="which files to include; 'flags' also groups the HTML "
                        "report by flag instead of category (default: all)")
    s.add_argument("--where", help="raw SQL filter on the files table (overrides --scope)")
    s.add_argument("--vic-matches", default="include",
                   choices=["include", "only", "exclude"],
                   help="files whose hash matched a Project VIC hash-set record: "
                        "keep them (default), report only them, or leave them out, "
                        "for example to keep an HTML report small")
    s.add_argument("--no-vic-details", action="store_true",
                   help="HTML report: leave the Project VIC record MediaID, series, "
                        "flags, tags and Exif out of the fields under each image")
    s.add_argument("--thumbs-only", action="store_true",
                   help="HTML report: thumbnails only - no media folder of full-size images or videos")
    s.add_argument("--no-media", action="store_true",
                   help="metadata only, for discovery: the HTML report and the KMZ carry "
                        "no thumbnail, full-size copy or video frame of any file (CSV, "
                        "JSON, MD5 and VIC never do); refused with the lava format")
    s.add_argument("--grayscale", action="store_true",
                   help="HTML: open the report with its pictures in grayscale "
                        "(its Grayscale switch turns it off)")
    s.add_argument("--exiftool", action="store_true",
                   help="HTML: add each file's ExifTool metadata, collapsed, to its card")
    s.add_argument("--c2pa", action="store_true",
                   help="HTML: add each picture's and video's Content Credentials, "
                        "collapsed, to its card (as read by 'provenance')")
    s.add_argument("--no-maps", action="store_true",
                   help="HTML and LAVA reports: skip the location maps (drawn from "
                        "the active basemap)")
    s.add_argument("--lava-thumbs", action="store_true",
                   help="LAVA report: put GLEAPP's thumbnail in the Media column "
                        "rather than the file, for a report meant to travel")
    s.add_argument("--no-keyframes", action="store_true",
                   help="LAVA report: skip the frames extracted from each video")
    s.add_argument("--link", action="store_true",
                   help="LAVA report: hardlink the media instead of copying it. Only "
                        "for a report staying on the volume it was built on: the "
                        "report then shares an inode with the evidence")
    s.set_defaults(func=cmd_report)

    s = sub.add_parser("web", help="launch the review gallery in a browser")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8749)
    s.add_argument("--debug", action="store_true")
    s.add_argument("--no-browser", action="store_true", help="don't auto-open a browser")
    s.set_defaults(func=cmd_web)

    s = sub.add_parser("desktop", help="launch the review gallery in a native window")
    s.set_defaults(func=cmd_desktop)

    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
