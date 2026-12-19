"""packaging/build.py must load, explain itself, read the version, and refuse the unsafe combinations.

These run on every CI platform. The builds themselves are exercised by the
test_builds workflow, not here, since a PyInstaller run is minutes rather than seconds.
"""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "packaging" / "build.py"


def _load():
    spec = importlib.util.spec_from_file_location("gleapp_build_driver", DRIVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(*args):
    return subprocess.run([sys.executable, str(DRIVER), *args],
                          capture_output=True, text=True, check=False)


def test_help_lists_every_phase():
    r = _run("--help")
    assert r.returncode == 0, r.stderr
    for word in ("exe", "installer", "linux-packages", "all", "verify"):
        assert word in r.stdout


def test_version_matches_the_package_without_importing_it():
    from gleapp import __version__

    assert _load().read_version() == __version__


def test_all_refuses_onefile_because_the_installer_packages_a_folder():
    r = _run("all", "--onefile")
    assert r.returncode != 0
    assert "one-folder" in r.stdout + r.stderr


def test_all_refuses_a_sign_tool_because_the_inner_exe_would_be_unsigned():
    r = _run("all", "--sign-tool", "anything")
    assert r.returncode != 0
    assert "unsigned" in r.stdout + r.stderr


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="Windows and macOS have packaging wired up")
def test_installer_says_plainly_which_platforms_are_wired():
    r = _run("installer")
    assert r.returncode != 0
    assert "Windows" in r.stdout + r.stderr and "macOS" in r.stdout + r.stderr


def _driver_in(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "DIST", tmp_path / "dist")
    monkeypatch.setattr(mod, "BUILD", tmp_path / "build")
    return mod


def test_onefile_refuses_to_delete_a_folder_build(tmp_path, monkeypatch):
    """Off Windows both layouts are dist/GLEAPP; PyInstaller would remove the folder silently."""
    mod = _driver_in(tmp_path, monkeypatch)
    (mod.DIST / mod.exe_name()).mkdir(parents=True)   # a folder sitting where the one-file output goes
    with pytest.raises(SystemExit) as e:
        mod.build_exe(onefile=True, clean=False)
    assert "would delete it" in str(e.value)


def test_folder_build_refuses_to_clobber_a_onefile_build(tmp_path, monkeypatch):
    mod = _driver_in(tmp_path, monkeypatch)
    mod.DIST.mkdir()
    (mod.DIST / mod.APP).write_text("a one-file build")
    with pytest.raises(SystemExit) as e:
        mod.build_exe(onefile=False, clean=False)
    assert "where the folder build must go" in str(e.value)


def test_clean_discards_the_collision_and_proceeds(tmp_path, monkeypatch):
    """--clean is the sanctioned way past the guard; stop the build at pip so this stays fast."""
    mod = _driver_in(tmp_path, monkeypatch)
    (mod.DIST / mod.exe_name()).mkdir(parents=True)
    calls = []
    monkeypatch.setattr(mod, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(mod, "assert_artifact", lambda path, what: None)
    mod.build_exe(onefile=True, clean=True)
    assert not (mod.DIST / mod.exe_name()).exists()
    assert calls and "pip" in calls[0]


# The .deb and the .rpm wrap the one-folder build the .tar.gz holds, unchanged.

@pytest.mark.parametrize("machine, deb, rpm", [("x86_64", "amd64", "x86_64"), ("AMD64", "amd64", "x86_64"),
                                               ("aarch64", "arm64", "aarch64"), ("arm64", "arm64", "aarch64")])
def test_package_architecture_names(machine, deb, rpm):
    mod = _load()
    assert (mod.deb_arch(machine), mod.rpm_arch(machine)) == (deb, rpm)


def test_an_unknown_architecture_is_refused():
    with pytest.raises(SystemExit):
        _load().deb_arch("riscv64")


def test_a_dev_suffix_becomes_a_tilde():
    """A hyphen is the Debian revision separator and is not allowed in an RPM Version."""
    mod = _load()
    assert mod.package_version("2026.5.9-dev") == "2026.5.9~dev"
    assert mod.package_version("2026.5.9") == "2026.5.9"


def test_the_glibc_floor_is_read_from_the_machine(monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod.os, "confstr", lambda name: "glibc 2.39", raising=False)
    assert mod.build_glibc() == "2.39"
    monkeypatch.setattr(mod.os, "confstr", lambda name: None, raising=False)
    with pytest.raises(SystemExit):
        mod.build_glibc()


def test_debian_control_names_the_glibc_floor():
    mod = _load()
    control = mod.debian_control("2026.5.9~dev", "amd64", 123, "2.39")
    for line in ("Package: gleapp", "Version: 2026.5.9~dev", "Architecture: amd64",
                 "Installed-Size: 123", "Depends: libc6 (>= 2.39)"):
        assert line + "\n" in control
    description = control.split("Description: ", 1)[1].splitlines()[1:]
    assert description and all(line.startswith(" ") for line in description)


def test_the_rpm_keeps_the_build_as_tested():
    """No stripping, no debuginfo, no automatic Requires or Provides; glibc by hand."""
    lines = _load().rpm_spec("2026.5.9~dev", "x86_64", "2.39").splitlines()
    for line in ("Name: gleapp", "Version: 2026.5.9~dev", "BuildArch: x86_64",
                 "AutoReqProv: no", "Requires: glibc >= 2.39", "%global debug_package %{nil}",
                 "%global __os_install_post %{nil}", "/usr/lib/gleapp/", "/usr/bin/gleapp"):
        assert line in lines
    assert any(line.startswith("License: MIT AND ") for line in lines)


def _folder_build(tmp_path):
    folder = tmp_path / "GLEAPP"
    (folder / "_internal").mkdir(parents=True)
    (folder / "GLEAPP").write_text("the executable")
    (folder / "_internal" / "NOTICES.txt").write_text("the notices")
    (folder / "_internal" / "lib.so.1").write_text("a library")
    (folder / "_internal" / "lib.so").symlink_to("lib.so.1")
    return folder


@pytest.mark.skipif(sys.platform == "win32", reason="the staging makes a symlink")
def test_staging_lays_out_a_filesystem_root(tmp_path):
    mod = _load()
    root = mod.linux_staging(_folder_build(tmp_path), tmp_path / "root")
    lib = root / "usr" / "lib" / "gleapp"
    link = root / "usr" / "bin" / "gleapp"
    assert os.readlink(link) == "../lib/gleapp/GLEAPP"
    assert link.resolve() == (lib / "GLEAPP").resolve()
    assert os.access(lib / "GLEAPP", os.X_OK)
    assert (lib / "_internal" / "lib.so").is_symlink()      # kept a link, not copied
    share = root / "usr" / "share"
    for name in ("applications/gleapp.desktop", "icons/hicolor/scalable/apps/gleapp.svg",
                 "icons/hicolor/256x256/apps/gleapp.png", "doc/gleapp/NOTICES.txt"):
        assert (share / name).is_file(), name
    assert "Permission is hereby granted" in (share / "doc/gleapp/copyright").read_text(encoding="utf-8")
    summed = {line.split("  ", 1)[1] for line in mod.debian_md5sums(root).splitlines()}
    assert "usr/lib/gleapp/GLEAPP" in summed
    assert "usr/bin/gleapp" not in summed


def test_the_menu_entry_runs_what_the_linux_build_can_open():
    """The Linux build has no GUI toolkit: without arguments or a terminal it exits 1."""
    lines = _load().LINUX_DESKTOP.read_text(encoding="utf-8").splitlines()
    assert "Exec=gleapp web" in lines and "Terminal=true" in lines


@pytest.mark.parametrize("build", ["build_deb", "build_rpm"])
def test_the_packages_need_the_folder_build(build, tmp_path, monkeypatch):
    mod = _driver_in(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as e:
        getattr(mod, build)()
    assert "run 'exe' first" in str(e.value)


def _package_swap(tmp_path, monkeypatch, build, fail):
    """build_deb or build_rpm with the tools faked: the build either writes its output or
    fails the way run() fails. Returns the driver and the package path in dist/."""
    mod = _driver_in(tmp_path, monkeypatch)
    _folder_build(mod.DIST)

    def fake_run(cmd, **_kwargs):
        if fail:
            sys.exit(f"build: '{cmd[0]}' exited 1")
        if build == "build_deb":
            Path(cmd[-1]).write_text("new deb")
        else:
            topdir = Path(cmd[cmd.index("--define") + 1].split(" ", 1)[1])
            (topdir / "RPMS" / "x86_64").mkdir(parents=True, exist_ok=True)
            (topdir / "RPMS" / "x86_64" / f"{mod.LINUX_PKG}-1.0-1.x86_64.rpm").write_text("new rpm")

    for name, value in (("_require_tool", lambda *_: "tool"), ("read_version", lambda: "1.0"),
                        ("deb_arch", lambda *_: "amd64"), ("rpm_arch", lambda *_: "x86_64"),
                        ("build_glibc", lambda: "2.39"), ("run", fake_run)):
        monkeypatch.setattr(mod, name, value)
    names = {"build_deb": f"{mod.LINUX_PKG}_1.0_amd64.deb",
             "build_rpm": f"{mod.LINUX_PKG}-1.0-1.x86_64.rpm"}
    return mod, mod.DIST / names[build]


@pytest.mark.skipif(sys.platform == "win32", reason="the staging makes a symlink")
@pytest.mark.parametrize("build", ["build_deb", "build_rpm"])
def test_a_failed_rebuild_keeps_the_previous_package(build, tmp_path, monkeypatch):
    mod, out = _package_swap(tmp_path, monkeypatch, build, fail=True)
    out.write_text("previous")
    with pytest.raises(SystemExit):
        getattr(mod, build)()
    assert out.read_text() == "previous"


@pytest.mark.skipif(sys.platform == "win32", reason="the staging makes a symlink")
@pytest.mark.parametrize("build", ["build_deb", "build_rpm"])
def test_a_good_rebuild_replaces_the_package(build, tmp_path, monkeypatch):
    mod, out = _package_swap(tmp_path, monkeypatch, build, fail=False)
    out.write_text("previous")
    # A .partial left by an interrupted run, as a symlink to a file outside dist/.
    outside = tmp_path / "outside"
    outside.write_text("untouched")
    out.with_name(out.name + ".partial").symlink_to(outside)
    assert getattr(mod, build)() == out
    assert out.read_text() == f"new {build[-3:]}"
    assert not out.with_name(out.name + ".partial").exists()
    assert outside.read_text() == "untouched"


@pytest.mark.parametrize("workflow", ["release.yml", "test_builds.yml"])
def test_the_packages_are_made_on_the_image_of_the_linux_build(workflow):
    """The packages require the glibc of the machine that makes them."""
    text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    build, packages = text.split("\n  linux-packages:\n")
    image = re.search(r"^    runs-on: (\S+)$", packages, re.M).group(1)
    built_on = set(re.findall(r"ubuntu-[\w.]+", "\n".join(
        line for line in build.splitlines() if re.match(r"\s+(- os|os): ", line))))
    assert built_on == {image}
