"""Build GLEAPP for the machine this runs on, in two phases so a signed build is possible.

    python packaging/build.py exe                 phase 1: PyInstaller -> dist/GLEAPP/ (one-folder)
    python packaging/build.py exe --onefile       phase 1: one executable in dist/ (no installer from this)
    python packaging/build.py installer           phase 2: Windows -> dist/GLEAPP-Setup-<version>.exe (Inno Setup);
                                                  macOS -> dist/GLEAPP-<version>.dmg around dist/GLEAPP.app (dmgbuild)
    python packaging/build.py linux-packages      Linux: dist/gleapp_<version>_<arch>.deb and
                                                  dist/gleapp-<version>-1.<arch>.rpm around dist/GLEAPP/
                                                  (dpkg-deb, rpmbuild)
    python packaging/build.py installer --sign-tool NAME
                                                  phase 2, with Inno Setup signing the installer and the
                                                  uninstaller using the Sign Tool configured under NAME
    python packaging/build.py all                 both phases in one go, for unsigned local builds
    python packaging/build.py verify PATH ...     assert a code signature is present and valid
                                                  (Authenticode on Windows, codesign on macOS);
                                                  --subject TEXT also requires the signer to match

Signing belongs between the two phases. Sign dist/GLEAPP/GLEAPP.exe after phase 1 and
before phase 2, or the installer carries an unsigned executable inside a signed wrapper.
`all` refuses --sign-tool for exactly that reason.

The version is read from gleapp/__init__.py as text, so nothing is imported, and passed
to Inno Setup, so the installer cannot report a different version from the app. ONEFILE
reaches the spec through the GLEAPP_ONEFILE environment variable; the spec file is never
edited by a build. PyInstaller is pinned in the [build] extra of pyproject.toml, which
phase 1 installs.

Phase 1 runs anywhere PyInstaller does and, on macOS, also produces GLEAPP.app. Phase 2
makes an Inno Setup installer on Windows and a .dmg on macOS; a Linux AppImage is not
wired up yet, and the command says so instead of producing nothing. On Linux the
linux-packages command wraps the same folder build as a .deb and an .rpm.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
SPEC = PACKAGING / "gleapp.spec"
ISS = PACKAGING / "installer.iss"
ICNS = PACKAGING / "gleapp.icns"
DMG_SETTINGS = PACKAGING / "dmg_settings.py"
DMG_BACKGROUND = PACKAGING / "dmg_background.png"
DIST = ROOT / "dist"
BUILD = ROOT / "build"
APP = "GLEAPP"
PUBLISHER = "Alexis Brignoni"
# Debian requires an email address in Maintainer. This one delivers nowhere; issues go to HOMEPAGE.
MAINTAINER_EMAIL = "abrignoni@users.noreply.github.com"
HOMEPAGE = "https://github.com/abrignoni/GLEAPP"
# The native Linux packages (.deb and .rpm) wrap the one-folder build the .tar.gz holds:
# the folder goes to /usr/lib/gleapp/, /usr/bin/gleapp is a relative symlink to its
# executable, and the .desktop entry, icons, licence and notices go where desktops and
# package managers look for them. Nothing is rebuilt per distribution.
LINUX_PKG = "gleapp"
LINUX_DESKTOP = PACKAGING / "linux" / "gleapp.desktop"
ICON_SVG = ROOT / "docs" / "images" / "gleapp-logo.svg"
ICON_PNG = ROOT / "docs" / "images" / "gleapp-logo.png"
LINUX_SUMMARY = "Media triage for digital forensics"
LINUX_DESCRIPTION = (
    "GLEAPP hashes, groups and screens large sets of images and video, matches them "
    "against known-hash lists, and serves a local review gallery with HTML, CSV, JSON "
    "and KML reports. On Linux, 'gleapp web' opens the gallery in a browser."
)
ISCC_DEFAULT = r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"


def read_version() -> str:
    """The version string from gleapp/__init__.py, read as text so nothing is imported."""
    text = (ROOT / "gleapp" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        sys.exit("build: could not find __version__ in gleapp/__init__.py")
    return m.group(1)


def exe_name() -> str:
    return f"{APP}.exe" if sys.platform == "win32" else APP


def run(cmd: list[str], **kwargs) -> None:
    print("==>", " ".join(cmd), flush=True)
    result = subprocess.run(cmd, check=False, **kwargs)
    if result.returncode != 0:
        sys.exit(f"build: '{cmd[0]}' exited {result.returncode}")


def assert_artifact(path: Path, what: str) -> None:
    """A build that exits 0 can still leave no usable output. Check the file, not the code."""
    if not path.is_file():
        sys.exit(f"build: {what} not produced at {path}")
    print(f"==> {what}: {path} ({path.stat().st_size:,} bytes)", flush=True)


def build_exe(onefile: bool, clean: bool) -> Path:
    if clean:
        for folder in (BUILD, DIST):
            print(f"==> removing {folder}", flush=True)
            shutil.rmtree(folder, ignore_errors=True)
    out = DIST / exe_name() if onefile else DIST / APP / exe_name()
    refuse_collision(onefile, out)
    run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check",
         "-e", f"{ROOT}[build]"])
    env = dict(os.environ, GLEAPP_ONEFILE="1" if onefile else "0")
    run([sys.executable, "-m", "PyInstaller", str(SPEC), "--noconfirm",
         "--distpath", str(DIST), "--workpath", str(BUILD)], env=env)
    assert_artifact(out, "executable")
    return out


def refuse_collision(onefile: bool, out: Path) -> None:
    """Stop a build from silently destroying the other layout's output.

    Off Windows both layouts are named dist/GLEAPP, a file for --onefile and a folder
    otherwise, and PyInstaller's --noconfirm removes whatever is already there without
    a word. Measured: a --onefile build on top of a one-folder build logged
    "Removing dir dist/GLEAPP" and replaced 1,257 files with one, exit 0. In the
    signing workflow that folder can be the signed build waiting for phase 2.
    --clean is the explicit way to discard it.
    """
    folder = DIST / APP
    if onefile and out.is_dir():
        sys.exit(f"build: {out} is an existing one-folder build and a --onefile build at "
                 "that name would delete it; pass --clean to discard it, or move it first")
    if not onefile and folder.is_file():
        sys.exit(f"build: {folder} is an existing one-file build sitting where the folder "
                 "build must go; pass --clean to discard it, or move it first")


def find_iscc() -> str:
    found = shutil.which("iscc") or shutil.which("ISCC")
    if found:
        return found
    if Path(ISCC_DEFAULT).is_file():
        return ISCC_DEFAULT
    sys.exit("build: Inno Setup (ISCC.exe) not found on PATH or at the default install "
             "location; get it from https://jrsoftware.org/isdl.php")


def build_installer(sign_tool: str | None) -> Path:
    if sys.platform == "win32":
        return _build_inno(sign_tool)
    if sys.platform == "darwin":
        if sign_tool:
            sys.exit("build: --sign-tool is an Inno Setup concept; on macOS sign the bundle "
                     "with codesign after 'exe', then run 'installer' for the disk image")
        return _build_dmg()
    sys.exit("build: packaging is wired up for Windows (Inno Setup) and macOS (.dmg); "
             "a Linux AppImage is not yet. For a .deb and an .rpm run 'linux-packages'")


def _build_inno(sign_tool: str | None) -> Path:
    exe = DIST / APP / exe_name()
    if not exe.is_file():
        sys.exit(f"build: {exe} not found; run 'exe' first, the one-folder build rather than "
                 "--onefile, because the installer packages dist/GLEAPP/")
    version = read_version()
    cmd = [find_iscc(), f"/DAppVer={version}"]
    if sign_tool:
        cmd.append(f"/DSignToolName={sign_tool}")
    cmd.append(str(ISS))
    run(cmd)
    out = DIST / f"{APP}-Setup-{version}.exe"
    assert_artifact(out, "installer")
    return out


def _build_dmg() -> Path:
    """A compressed disk image around the .app the spec's BUNDLE step produced."""
    app = DIST / f"{APP}.app"
    if not app.is_dir():
        sys.exit(f"build: {app} not found; run 'exe' first, the one-folder build, which "
                 "produces the bundle on macOS")
    # macOS only, in the [build] extra that phase 1 installs.
    import dmgbuild  # pylint: disable=import-outside-toplevel,import-error
    version = read_version()
    out = DIST / f"{APP}-{version}.dmg"
    if out.exists():
        out.unlink()
    print(f"==> dmgbuild -s {DMG_SETTINGS.relative_to(ROOT)} {APP} {out}", flush=True)
    dmgbuild.build_dmg(str(out), APP, settings_file=str(DMG_SETTINGS),
                       defines={"app": str(app), "icon": str(ICNS),
                                "background": str(DMG_BACKGROUND)})
    run(["hdiutil", "verify", str(out)])
    assert_artifact(out, "disk image")
    return out


# -- native Linux packages (.deb, .rpm) --------------------------------------------------

def deb_arch(machine: str | None = None) -> str:
    """The Debian architecture name for this machine."""
    machine = (machine or platform.machine()).lower()
    if machine in ("x86_64", "amd64"):
        return "amd64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    sys.exit(f"build: no Debian architecture name for {machine}")


def rpm_arch(machine: str | None = None) -> str:
    """The RPM architecture name for this machine."""
    return {"amd64": "x86_64", "arm64": "aarch64"}[deb_arch(machine)]


def package_version(version: str) -> str:
    """The version as a .deb and an .rpm carry it.

    A hyphen separates the Debian revision and is not allowed in an RPM Version, so a
    suffix such as -dev is written with a tilde, which both formats sort before the
    release it precedes.
    """
    return version.replace("-", "~")


def build_glibc() -> str:
    """The glibc of the machine this runs on, which both packages require at least.

    Read rather than written down, so it follows the image the workflows name. It is the
    build's own floor only when the packages are made on the image that made the build,
    which is why both jobs name the same one.
    """
    text = os.confstr("CS_GNU_LIBC_VERSION") or ""
    m = re.fullmatch(r"glibc (\d+\.\d+)(?:\.\d+)?", text)
    if not m:
        sys.exit(f"build: could not read this machine's glibc version (got {text!r})")
    return m.group(1)


def read_license() -> str:
    """The SPDX expression from pyproject.toml, read as text like the version."""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^license\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        sys.exit("build: could not find license in pyproject.toml")
    return m.group(1)


def linux_staging(folder: Path, root: Path) -> Path:
    """Lay the one-folder build out as the filesystem root a package installs."""
    if (folder / APP).is_symlink():
        sys.exit(f"build: {folder / APP} is a symlink; the packages need the executable itself")
    if root.exists():
        shutil.rmtree(root)
    libdir = root / "usr" / "lib" / LINUX_PKG
    shutil.copytree(folder, libdir, symlinks=True)
    (libdir / APP).chmod(0o755)
    bindir = root / "usr" / "bin"
    bindir.mkdir(parents=True)
    (bindir / LINUX_PKG).symlink_to(Path("..") / "lib" / LINUX_PKG / APP)
    share = root / "usr" / "share"
    icons = share / "icons" / "hicolor"
    doc = share / "doc" / LINUX_PKG
    for src, dest in ((LINUX_DESKTOP, share / "applications" / f"{LINUX_PKG}.desktop"),
                      (ICON_SVG, icons / "scalable" / "apps" / f"{LINUX_PKG}.svg"),
                      (ICON_PNG, icons / "256x256" / "apps" / f"{LINUX_PKG}.png"),
                      (ROOT / "LICENSE", doc / "copyright"),
                      # The third-party notices the spec wrote into this build.
                      (folder / "_internal" / "NOTICES.txt", doc / "NOTICES.txt")):
        if not src.is_file():
            sys.exit(f"build: {src} not found; the native packages carry it")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    return root


def _staged_files(root: Path) -> list[Path]:
    """Every regular file under root, in a stable order, outside DEBIAN/."""
    return sorted(p for p in root.rglob("*")
                  if p.is_file() and not p.is_symlink() and "DEBIAN" not in p.relative_to(root).parts)


def debian_control(version: str, arch: str, installed_kib: int, glibc: str) -> str:
    """The text of a .deb's DEBIAN/control. glibc is the one dependency: the build carries
    its other libraries."""
    return "\n".join((
        f"Package: {LINUX_PKG}",
        f"Version: {version}",
        f"Architecture: {arch}",
        f"Maintainer: {PUBLISHER} <{MAINTAINER_EMAIL}>",
        f"Installed-Size: {installed_kib}",
        f"Depends: libc6 (>= {glibc})",
        "Section: utils",
        "Priority: optional",
        f"Homepage: {HOMEPAGE}",
        f"Description: {LINUX_SUMMARY}",
        f" {LINUX_DESCRIPTION}",
        "",
    ))


def debian_md5sums(root: Path) -> str:
    """DEBIAN/md5sums: one line per staged file, the way dpkg verifies an install."""
    return "".join(f"{hashlib.md5(p.read_bytes()).hexdigest()}  {p.relative_to(root).as_posix()}\n"
                   for p in _staged_files(root))


def rpm_spec(version: str, arch: str, glibc: str) -> str:
    """The .spec rpmbuild makes the .rpm from.

    rpmbuild by default strips every ELF file, makes a debuginfo package, and scans the
    files for automatic Requires and Provides. Stripping made the installed .rpm about
    81 MB smaller than the .deb (abrignoni/GLEAPP#334), so it was no longer the build that
    was smoke-tested, and automatic Provides would offer the bundled libraries to other
    packages. AutoReqProv and the three globals turn all of that off. glibc is the one
    requirement, stated by hand.
    """
    return "\n".join((
        f"Name: {LINUX_PKG}",
        f"Version: {version}",
        "Release: 1",
        f"Summary: {LINUX_SUMMARY}",
        f"License: {read_license()}",
        f"URL: {HOMEPAGE}",
        f"BuildArch: {arch}",
        "AutoReqProv: no",
        f"Requires: glibc >= {glibc}",
        "%global debug_package %{nil}",
        "%global __os_install_post %{nil}",
        "%global _build_id_links none",
        "",
        "%description",
        LINUX_DESCRIPTION,
        "",
        "%install",
        "cp -a \"%{_sourcedir}/root/.\" \"%{buildroot}/\"",
        "",
        "%files",
        f"/usr/lib/{LINUX_PKG}/",
        f"/usr/bin/{LINUX_PKG}",
        f"/usr/share/applications/{LINUX_PKG}.desktop",
        f"/usr/share/icons/hicolor/scalable/apps/{LINUX_PKG}.svg",
        f"/usr/share/icons/hicolor/256x256/apps/{LINUX_PKG}.png",
        f"/usr/share/doc/{LINUX_PKG}/",
        "",
    ))


def _require_folder_build() -> Path:
    folder = DIST / APP
    if not (folder / APP).is_file():
        sys.exit(f"build: {folder / APP} not found; run 'exe' first (the one-folder build, "
                 f"not --onefile): the native packages wrap {folder}")
    return folder


def _require_tool(name: str, hint: str) -> str:
    found = shutil.which(name)
    if not found:
        sys.exit(f"build: {name} not found; {hint}")
    return found


def build_deb() -> Path:
    """dist/gleapp_<version>_<arch>.deb around the one-folder build."""
    folder = _require_folder_build()
    dpkg_deb = _require_tool("dpkg-deb", "the .deb is built on Debian or Ubuntu")
    version, arch = package_version(read_version()), deb_arch()
    stage = linux_staging(folder, BUILD / f"deb-root-{arch}")
    kib = (sum(p.stat().st_size for p in _staged_files(stage)) + 1023) // 1024
    debian = stage / "DEBIAN"
    debian.mkdir()
    (debian / "control").write_text(debian_control(version, arch, kib, build_glibc()), encoding="utf-8")
    (debian / "md5sums").write_text(debian_md5sums(stage), encoding="utf-8")
    out = DIST / f"{LINUX_PKG}_{version}_{arch}.deb"
    partial = out.with_name(out.name + ".partial")
    partial.unlink(missing_ok=True)
    run([dpkg_deb, "--root-owner-group", "--build", str(stage), str(partial)])
    assert_artifact(partial, "Debian package")
    # Swapped in only once built, so a failed rebuild leaves the previous package in place.
    partial.replace(out)
    return out


def build_rpm() -> Path:
    """dist/gleapp-<version>-1.<arch>.rpm around the one-folder build."""
    folder = _require_folder_build()
    rpmbuild = _require_tool("rpmbuild", "install it first (sudo apt-get install rpm on "
                                         "Ubuntu, sudo dnf install rpm-build on Fedora)")
    version, arch = package_version(read_version()), rpm_arch()
    topdir = BUILD / f"rpmbuild-{arch}"
    if topdir.exists():
        shutil.rmtree(topdir)
    for sub in ("BUILD", "RPMS", "SOURCES", "SPECS", "SRPMS"):
        (topdir / sub).mkdir(parents=True)
    linux_staging(folder, topdir / "SOURCES" / "root")
    spec = topdir / "SPECS" / f"{LINUX_PKG}.spec"
    spec.write_text(rpm_spec(version, arch, build_glibc()), encoding="utf-8")
    run([rpmbuild, "-bb", "--define", f"_topdir {topdir}", str(spec)])
    built = topdir / "RPMS" / arch / f"{LINUX_PKG}-{version}-1.{arch}.rpm"
    assert_artifact(built, "rpmbuild output")
    out = DIST / built.name
    partial = out.with_name(out.name + ".partial")
    # Left over from an interrupted copy it could be a symlink, which copyfile writes through.
    partial.unlink(missing_ok=True)
    shutil.copyfile(built, partial)
    assert_artifact(partial, "RPM package")
    # Swapped in only once copied, so a failed rebuild leaves the previous package in place.
    partial.replace(out)
    return out


def build_linux_packages() -> list[Path]:
    """Both native packages from the same folder build."""
    if not sys.platform.startswith("linux"):
        sys.exit("build: the native Linux packages are built on Linux")
    return [build_deb(), build_rpm()]


# -- verify ------------------------------------------------------------------------------

def _signature(path: Path) -> tuple[bool, str, bool, str]:
    """(valid, signer subject, timestamped, detail) from the platform's own verifier."""
    if sys.platform == "win32":
        literal = str(path).replace("'", "''")
        script = (f"$s = Get-AuthenticodeSignature -LiteralPath '{literal}'; "
                  "Write-Output $s.Status; "
                  "Write-Output ([string]$s.SignerCertificate.Subject); "
                  "Write-Output ([bool]$s.TimeStamperCertificate)")
        result = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                                capture_output=True, text=True, check=False)
        lines = [ln.strip() for ln in result.stdout.splitlines() if ln.strip()]
        if result.returncode != 0 or len(lines) < 3:
            return False, "", False, f"could not read the signature: {result.stderr.strip()[:200]}"
        status, signer, stamped = lines[0], lines[1], lines[2].lower() == "true"
        return status == "Valid", signer, stamped, f"status={status} signer={signer!r}"
    if sys.platform == "darwin":
        result = subprocess.run(["codesign", "--verify", "--strict", "--verbose=2", str(path)],
                                capture_output=True, text=True, check=False)
        if result.returncode != 0:
            return False, "", False, f"codesign: {result.stderr.strip()[:200]}"
        detail = subprocess.run(["codesign", "-dv", "--verbose=2", str(path)],
                                capture_output=True, text=True, check=False).stderr
        authorities = [ln.split("=", 1)[1] for ln in detail.splitlines() if ln.startswith("Authority=")]
        signer = authorities[0] if authorities else "(unknown)"
        stamped = any(ln.startswith("Timestamp=") for ln in detail.splitlines())
        return True, signer, stamped, ""
    return False, "", False, f"no signature verifier for platform {sys.platform}"


def verify(paths: list[str], subject: str | None) -> int:
    failures = 0
    for raw in paths:
        path = Path(raw)
        # A macOS bundle is a folder, and codesign verifies it as one.
        is_bundle = sys.platform == "darwin" and path.suffix == ".app" and path.is_dir()
        if not (path.is_file() or is_bundle):
            print(f"FAIL  {path}: no such file")
            failures += 1
            continue
        valid, signer, stamped, detail = _signature(path)
        if not valid:
            print(f"FAIL  {path}  {detail}")
            failures += 1
            continue
        if subject and subject not in signer:
            print(f"FAIL  {path}  signer={signer!r} does not contain {subject!r}")
            failures += 1
            continue
        note = "" if stamped else "  (no timestamp: this signature stops verifying when the certificate expires)"
        print(f"OK    {path}  signer={signer}{note}")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build.py", epilog=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("exe", help="phase 1: build the executable with PyInstaller")
    p.add_argument("--onefile", action="store_true", help="one executable instead of one folder")
    p.add_argument("--clean", action="store_true", help="remove build/ and dist/ first")
    p = sub.add_parser("installer", help="phase 2 (Windows): Inno Setup installer from dist/GLEAPP/")
    p.add_argument("--sign-tool", metavar="NAME",
                   help="Inno Setup Sign Tool name; signs the installer and the uninstaller")
    p = sub.add_parser("all", help="both phases, unsigned")
    p.add_argument("--onefile", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--sign-tool", metavar="NAME", help=argparse.SUPPRESS)
    p.add_argument("--clean", action="store_true", help="remove build/ and dist/ first")
    sub.add_parser("linux-packages", help="Linux: .deb and .rpm around the one-folder build "
                                          "(needs dpkg-deb and rpmbuild)")
    p = sub.add_parser("verify", help="check code signatures on built files")
    p.add_argument("paths", nargs="+")
    p.add_argument("--subject", metavar="TEXT", help="require the signer subject to contain TEXT")
    args = parser.parse_args(argv)

    if args.cmd == "all" and args.onefile:
        parser.error("the installer packages the one-folder layout, dist/GLEAPP/; "
                     "it cannot be built from a --onefile build")
    if args.cmd == "all" and args.sign_tool:
        parser.error("'all' builds unsigned; to sign, run 'exe', sign dist/GLEAPP/GLEAPP.exe, "
                     "then 'installer --sign-tool NAME'")

    if args.cmd == "exe":
        build_exe(args.onefile, args.clean)
    elif args.cmd == "installer":
        build_installer(args.sign_tool)
    elif args.cmd == "all":
        build_exe(False, args.clean)
        build_installer(None)
    elif args.cmd == "linux-packages":
        build_linux_packages()
    elif args.cmd == "verify":
        return verify(args.paths, args.subject)
    return 0


if __name__ == "__main__":
    sys.exit(main())
