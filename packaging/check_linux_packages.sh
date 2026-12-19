#!/usr/bin/env bash
# Install the native Linux packages the way a user would and run what they installed.
#
#   bash packaging/check_linux_packages.sh <version>
#
# <version> is __version__ in gleapp/__init__.py, which is what `gleapp --version` must
# print. Run on an Ubuntu GitHub runner after `build.py linux-packages`, from the repository
# root: the .deb is installed on the runner with apt, and the .rpm with dnf inside a Fedora
# container, because a package can build cleanly and still not start once installed. Each
# installed tree is compared with dist/GLEAPP, so a packaging tool that alters the build
# is caught, and --selfcheck loads the native libraries that --version never touches.
# Both are removed again afterwards.
set -euo pipefail

VERSION="${1:?usage: check_linux_packages.sh <version>}"
WANT="GLEAPP $VERSION"

shopt -s nullglob
debs=(dist/gleapp_*.deb)
rpms=(dist/gleapp-*.rpm)
if [ "${#debs[@]}" -ne 1 ] || [ "${#rpms[@]}" -ne 1 ]; then
  echo "::error::expected one .deb and one .rpm in dist/, found ${#debs[@]} and ${#rpms[@]}"
  exit 1
fi
DEB="${debs[0]}"
RPM="${rpms[0]}"

echo "==> $DEB"
dpkg-deb --info "$DEB"
tmp="$(mktemp -d)"
dpkg-deb --extract "$DEB" "$tmp"
desktop-file-validate "$tmp/usr/share/applications/gleapp.desktop"
rm -rf "$tmp"

echo "==> $RPM"
rpm -qip "$RPM"
rpm -qp --requires "$RPM"
# The bundled libraries must not be advertised to dnf as provided by this package.
if rpm -qp --provides "$RPM" | grep -F '.so'; then
  echo "::error::the .rpm lists shared libraries under Provides"
  exit 1
fi

# The same checks for both packages, run where each is installed. The command is called by
# its path: a source install can put another `gleapp` earlier on PATH.
cat > dist/check_installed.sh <<'CHECK'
set -euo pipefail
APP=/usr/bin/gleapp
[ "$(readlink -f "$APP")" = /usr/lib/gleapp/GLEAPP ] || {
  echo "::error::$APP is not /usr/lib/gleapp/GLEAPP"; exit 1; }
diff -rq "$1" /usr/lib/gleapp || {
  echo "::error::the installed files differ from the build"; exit 1; }
got="$("$APP" --version)"
[ "$got" = "$WANT" ] || {
  echo "::error::the installed $KIND reports '$got', expected '$WANT'"; exit 1; }
"$APP" --selfcheck
echo "==> the installed $KIND reports '$got' and passes its self-check"
CHECK

sudo apt-get install -y -q "./$DEB" </dev/null
KIND=.deb WANT="$WANT" bash dist/check_installed.sh dist/GLEAPP
sudo apt-get remove -y -q gleapp </dev/null
if [ -e /usr/lib/gleapp ] || [ -e /usr/bin/gleapp ]; then
  echo "::error::removing the .deb left files behind"
  exit 1
fi

docker run --rm -v "$PWD/dist:/pkgs:ro" -e KIND=.rpm -e WANT="$WANT" -e RPM="$(basename "$RPM")" \
  fedora:45@sha256:a7d72ba2745b100a3351087472e5ee7b2450af7cf331e7673007e3817612839c bash -euo pipefail -c '
    cat /etc/fedora-release
    # A Fedora mirror can stall for half an hour. Each try ends after six minutes, or when
    # a download falls below 64 KiB/s for a minute, and the next starts with fresh lists.
    # Naming packages, never paths, keeps dnf from fetching the large file lists.
    installed=no
    for try in 1 2 3; do
      if timeout 360 dnf install -y -q --setopt=timeout=60 --setopt=minrate=65536 \
          --setopt=retries=3 diffutils "/pkgs/$RPM"; then
        installed=yes
        break
      fi
      echo "dnf install failed or ran out of time (try $try of 3)" >&2
      dnf clean all -q || true
    done
    if [ "$installed" != yes ]; then
      echo "::error::dnf could not install the .rpm in three tries"
      exit 1
    fi
    bash /pkgs/check_installed.sh /pkgs/GLEAPP
    dnf remove -y -q gleapp
    if [ -e /usr/lib/gleapp ] || [ -e /usr/bin/gleapp ]; then
      echo "::error::removing the .rpm left files behind"
      exit 1
    fi
  ' </dev/null
rm -f dist/check_installed.sh
