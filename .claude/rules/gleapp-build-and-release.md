# Build and release

One driver, `packaging/build.py`, on every platform, in two phases so a signed build is
possible. The PowerShell script it replaced ran only on Windows and rewrote the tracked
spec on every build.

    python packaging/build.py exe               phase 1: dist/GLEAPP/ (one-folder); on macOS also dist/GLEAPP.app
    python packaging/build.py exe --onefile     phase 1: one executable; no installer can be built from this
    python packaging/build.py installer         phase 2: Windows dist/GLEAPP-Setup-<v>.exe, macOS dist/GLEAPP-<v>.dmg
    python packaging/build.py installer --sign-tool NAME
                                                Windows: Inno Setup signs the installer and the uninstaller
    python packaging/build.py linux-packages    Linux: dist/gleapp_<v>_<arch>.deb and dist/gleapp-<v>-1.<arch>.rpm
                                                around dist/GLEAPP/ (dpkg-deb, rpmbuild)
    python packaging/build.py all               both phases, unsigned; refuses --sign-tool and --onefile
    python packaging/build.py verify PATH ...   a signature is present and valid; --subject checks the signer

## Signing goes between the phases

Sign `dist/GLEAPP/GLEAPP.exe`, or codesign the `.app`, after phase 1 and before phase 2, or
the installer ships an unsigned executable inside a signed wrapper. `all` refuses
`--sign-tool` for exactly that reason. `verify` is the last step before anything is
uploaded: a signature that is missing or invalid looks like a good one until a user's
machine rejects it.

On Windows, `release.yml` signs with Azure Artifact Signing, not with `--sign-tool`, in a
job of its own that checks out no code. Windows releases ship only the single-file
`dist/GLEAPP.exe`, so that is the one file signed. The
third-party libraries packed inside it are not signed on their own.
Signing appends to the executable and the single file finds its archive by reading from its
end, so `check-windows` runs it again once signed (`--version`, `--texworker`,
`--selfcheck`). `build.py installer --sign-tool` still works on Windows for a local build;
releases do not use it.

## What the driver guarantees

The version is read from `gleapp/__init__.py` as text and passed to Inno Setup as
`/DAppVer`; `installer.iss` refuses to compile without it, so the installer and the app
cannot disagree. `ONEFILE` reaches the spec through the `GLEAPP_ONEFILE` environment
variable; the spec is never edited by a build. PyInstaller is pinned in the `[build]`
extra, which phase 1 installs. Every artifact is asserted to exist after the step that
makes it; an exit code is not evidence. `build/` and `dist/` are git-ignored.

## What is and is not wired up

Windows: releases ship only a `--onefile` build, zipped alone as the portable download so
it keeps the name `GLEAPP.exe`. There is no installer since 2026-10-11: it was a second
file to sign, as well as the folder build inside it. The cost is that the single file
unpacks itself to `%TEMP%` on every start, all of it (the content model alone is 121 MB),
so it is slower to start and blocked where AppLocker or WDAC forbid running programs from
`%TEMP%`; the footer sends those users to the source. `test_builds.yml` prints how long
three `--version` starts took. Measured 2026-10-11 on `windows-latest` (run 38125133918):
the single file is 250,878,057 bytes and the three starts took 8.70, 8.29 and 8.30 s,
against 0.16 to 0.53 s for the one-folder build on Linux and both Macs in the same run. A
Windows folder build was not timed, so how much of the 8 s is unpacking is not known. The
video, texture and Windows.edb workers re-run `sys.executable` and reuse the parent's
unpacked folder rather than unpacking again: that is PyInstaller's default since 6.9
(`PYINSTALLER_RESET_ENVIRONMENT` is what turns it off; read in the 6.22.2 bootloader, not
measured). The bootloader runs GLEAPP in a child process and puts it in no job object, so
ending the process that was started leaves GLEAPP running; `test_builds.yml` ends the
`web` smoke test with `taskkill /T /IM GLEAPP.exe` for that reason. `test_builds.yml`
builds and smoke-tests that single file, marked as downloaded, and opens its window; it no
longer builds the folder or the installer on Windows. The Inno Setup script and `build.py
installer` remain for local builds.

macOS: `.app` and `.dmg`; the release workflow signs the `.app` with a Developer ID and
the hardened runtime (`packaging/entitlements.plist`), then signs, notarises and staples
the `.dmg`, when the `MACOS_*` secrets are set. A tag refuses to publish without them; a
dispatched rehearsal builds unsigned. The signed bundle is smoke-tested again, because the
hardened runtime is what breaks a frozen app and the first smoke test ran the unsigned
one-folder build. Linux: the one-folder build runs, made on `ubuntu-24.04` by name in both
workflows, because the footer and the README promise its glibc 2.39 and `ubuntu-latest` had
moved to 26.04 by the v2026.5.6 release (run 40569332075); no AppImage yet. Windows on ARM
needs a CI leg on an ARM runner (the release's asset name already carries the
architecture); check that runner's availability and billing for this repository's visibility before adding it. Windows and macOS ship
`packaging/gleapp.ico` and `packaging/gleapp.icns`.

## Before a release: the packages of the macOS builds

The macOS builds install the conda-forge packages listed in `packaging/macos/`, by address and
SHA-256, and nothing newer, security fixes included. Before a release run
`python packaging/macos/lock.py <micromamba>` on a Mac, read the diff of the two lists and land
it through a pull request, whose test builds try both Macs.

## The video library

The downloads carry no HEVC decoder; the computer's own is used. `packaging/video_library/install.py`
puts our build of FFmpeg's codec library into the installed OpenCV before PyInstaller runs, and
`check_download.py` reads the finished download: the library must be ours, and a file it does not
know that names HEVC fails the build. `files.txt` names the release in
abrignoni/gleapp-video-library and the SHA-256 of each file.

The library fits one version of OpenCV and FFmpeg. OpenCV is pinned for the builds in the `build`
extra of `pyproject.toml` (Windows, Linux) and in `packaging/macos/`. For a new version:

1. Set the versions in `packaging/video_library/build_*.sh` and `video_library.yml`, and bring
   `options.sh` in line with the settings of the new library, which the build scripts compare.
2. Land that by pull request. `video_library.yml` builds and checks all four.
3. Run the workflow on main and put its files in a new release of gleapp-video-library, never
   into an old one: older versions of GLEAPP are built from those.
4. Put the new release, versions and SHA-256 values into `files.txt`, and the version of FFmpeg
   into `FFMPEG_NOTE` in `tools/make_notices.py`.

`install.py` stops the build when OpenCV's library, or on macOS the ffmpeg package, is not the
one named in `files.txt`. So a `lock.py` run that brings a new ffmpeg needs these steps too.

## Windows signing with Azure

Windows is signed with the owner's Azure account: signing account `leappsigning`,
certificate profile `leapps-public`, publisher Alexis Brignoni. `sign-windows` signs in with
GitHub's own OpenID Connect token, so there is no stored key. Azure accepts only the subject
`repo:abrignoni@28718987/GLEAPP@1354189973:environment:signing`, so renaming the environment stops signing. The `signing` environment admits `main` and `v*` tags, and holds
`AZURE_CLIENT_ID`, `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`. `AZURE_SIGNING_ACCOUNT`,
`AZURE_SIGNING_ENDPOINT` and `AZURE_SIGNING_PROFILE` are repository variables, because a
job's `if` is read before its environment. A tag refuses to build without
`AZURE_SIGNING_ACCOUNT`, since the footer says Windows is signed. A rehearsal without it
leaves the zip as `unsigned-*`, and the release takes `assets-*` only. The release also needs
`check-windows` to have passed, so a failed signing never leaves a draft without Windows. To rehearse from
another branch, add the branch to the environment first and remove it afterwards.

Certificates last three days and Azure renews them by itself, so the timestamp is what
keeps a signature good, and `check-windows` fails a signature without one. The identity
behind them has to be renewed in the Azure portal before 13 December 2027.

Anyone with write access can push a `v*` tag, and so sign. The owner can restrict who
creates those tags with a ruleset, or require a reviewer on the `signing` environment.

## Native Linux packages

`build.py linux-packages` wraps the folder build the Linux leg made, unchanged: it goes to
`/usr/lib/gleapp/`, `/usr/bin/gleapp` is a relative symlink to the `GLEAPP` in it, plus
`packaging/linux/gleapp.desktop`, the icons, the licence and the build's `NOTICES.txt`. A
`-dev` version becomes `~dev` in both. It is ALEAPP's version (abrignoni/ALEAPP#1890) fitted
to this driver, based on the packages 9M2PJU proposed in #334.

The menu entry runs `gleapp web` in a terminal. The Linux build bundles no GUI toolkit, so
`gleapp` alone, started with no terminal, exits 1 with its reason on stderr, which a menu
does not show.

Both packages require the glibc of the machine that makes them (`build_glibc`), which is
the build's own floor only while `linux-packages` and the Linux build name the same image.
A test compares the two in both workflows.

rpmbuild strips ELF files, makes a debuginfo package and scans for automatic Requires and
Provides by default. In #334 the stripped `.rpm` installed about 81 MB smaller than the
`.deb`. The spec turns all of that off, and `packaging/check_linux_packages.sh` compares each
installed tree with `dist/GLEAPP` and fails a `.rpm` that lists any `.so` under Provides.

In both workflows the Linux build is the `build-linux` job, sharing its steps with `build`
through a YAML anchor, so `linux-packages` waits for it alone. `release.yml` does the same with
`build-windows` for `sign-windows`. The packages are their own `linux-packages` job, fed the
folder build as a tar (an artifact zip drops the executable bit and the symlinks); in `release.yml` that tar is
the release's own `.tar.gz`. The check script installs the `.deb` on the runner with apt and
the `.rpm` with dnf in a Fedora 45 container pinned by digest, runs `--version` and
`--selfcheck`, and removes both. The dnf install gets three tries of at most six minutes each, gives up on a download
slower than 64 KiB/s for a minute, and names packages, never paths, so dnf does not fetch
Fedora's large file lists: on 19 December 2026 a slow mirror held three x64 runs in dnf
until the job's 30-minute limit, where a normal install takes about a minute. In `release.yml` the release job needs `linux-packages` but
runs when only the builds and `check-windows` succeeded and the run was not cancelled, with a warning, so a packaging failure leaves the two files out and never
stops a release. `build_deb()` and `build_rpm()` write to a `.partial` file and swap it in once
complete, so a failed rebuild leaves the previous package.
