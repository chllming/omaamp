#!/usr/bin/env bash
# Omaamp @VERSION@ for Omarchy: the package, its desktop integration and the Spotify setup, in one file.
#
#   bash omaamp-@VERSION@-omarchy.sh               install or upgrade
#   bash omaamp-@VERSION@-omarchy.sh --uninstall   take it out again; your settings stay
#
# Everything after the line __PAYLOAD__ is the pacman package. Omaamp's own files change only through pacman
# and `omaamp setup`; you are asked for your password once, for pacman.
set -euo pipefail

VERSION="@VERSION@"
PACKAGE="@PACKAGE@"
SHA256="@SHA256@"
yes=0 spotify=1 open=1 action=install extract=""

usage() {
  cat <<END
Omaamp $VERSION for Omarchy

  bash $(basename "$0") [options]

  --yes           do not ask: install Omaamp, and the Spotify app when it is missing
  --no-spotify    leave the Spotify app out
  --no-open       do not open Omaamp at the end
  --extract DIR   only write the pacman package to DIR
  --uninstall     remove Omaamp and its Hyprland rule and bar widget (settings and sign-in stay)
END
}

while (($#)); do
  case "$1" in
    --yes|-y) yes=1 ;;
    --no-spotify) spotify=0 ;;
    --no-open) open=0 ;;
    --uninstall) action=uninstall ;;
    --extract) action=extract; extract="${2:?--extract needs a directory}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done

if [[ -t 1 ]]; then b=$'\e[1m' d=$'\e[2m' a=$'\e[35m' r=$'\e[31m' n=$'\e[0m'; else b="" d="" a="" r="" n=""; fi
step() { printf '\n%s%s%s %s%s%s\n' "$a" "$1" "$n" "$b" "$2" "$n"; }
say() { printf '  %s\n' "$*"; }
quiet() { sed "s/^ */  $d/; s/\$/$n/"; }
die() { printf '\n%s%s%s\n' "$r" "$*" "$n" >&2; exit 1; }
ask() {  # ask "Question": yes unless the answer starts with n. Without a terminal to ask on: no.
  ((yes)) && return 0
  local answer
  { : </dev/tty; } 2>/dev/null || return 1
  read -rp "  $1 [Y/n] " answer </dev/tty || return 1
  [[ ! "$answer" =~ ^[Nn] ]]
}

unpack() {  # the package into directory $1, checked
  local line
  line=$(grep -anm1 '^__PAYLOAD__$' "$0" | cut -d: -f1) || die "This file is incomplete. Copy it again."
  tail -n +$((line + 1)) "$0" >"$1/$PACKAGE"
  [[ "$(sha256sum "$1/$PACKAGE" | cut -d' ' -f1)" == "$SHA256" ]] ||
    die "This file is damaged: the package inside does not match its checksum. Copy it again."
}

if [[ $action == extract ]]; then
  mkdir -p "$extract"
  unpack "$extract"
  echo "$extract/$PACKAGE"
  exit 0
fi

((EUID)) || die "Run this as yourself, not as root. It asks for your password when pacman needs it."
command -v pacman >/dev/null || die "This installer is for Omarchy (Arch Linux). There is a separate one for macOS."
[[ "$(uname -m)" == x86_64 ]] || die "This package is for x86_64 computers; this one is $(uname -m)."

if [[ $action == uninstall ]]; then
  pacman -Q omaamp >/dev/null 2>&1 || die "Omaamp is not installed."
  step 1 "Hyprland rule and bar widget"
  /usr/bin/omaamp setup --remove | quiet
  step 2 "The package"
  sudo pacman -Rs --noconfirm omaamp
  echo
  say "Omaamp is gone. Settings and sign-in are still in ~/.config/omaamp and ~/.local/state/omaamp."
  exit 0
fi

printf '\n%sOMAAMP%s %s\n' "$a$b" "$n" "$VERSION"
keys="Super+Shift+M opens Omaamp" quiet_checks='spotify-account|spotify-app|callguard|soloist'
if ! command -v omarchy >/dev/null; then
  say "This is Arch without Omarchy: Omaamp works, without the bar widget, its key and your theme."
  keys="The app launcher opens Omaamp" quiet_checks+='|hyprland-rule|bar-widget'
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
unpack "$work"
chmod 755 "$work"  # pacman reads the package as its own user
chmod 644 "$work/$PACKAGE"

step 1 "Omaamp"
before="$(pacman -Q omaamp 2>/dev/null | cut -d' ' -f2 || true)"
[[ -n "$before" ]] && say "installed now: $before"
sudo pacman -U --needed --noconfirm "$work/$PACKAGE" ||
  die "pacman could not install it. If it could not download a package, run: omarchy update   and start this again."

step 2 "Desktop"
/usr/bin/omaamp setup | quiet

step 3 "Spotify"
if command -v spotify >/dev/null; then
  say "The Spotify app is installed."
elif ((spotify)) && pacman -Si spotify >/dev/null 2>&1 && ask "Omaamp plays through the Spotify app. Install it too?"; then
  sudo pacman -S --needed --noconfirm spotify || say "That did not work. Later: omarchy pkg add spotify"
else
  say "The Spotify app is missing, so music can play on your speakers but not on this computer."
  say "Later: omarchy pkg add spotify"
fi

report="$(/usr/bin/omaamp doctor || true)"
connected=0
grep -q '^ok *spotify-account' <<<"$report" && connected=1
notes="$(grep -E '^(warn|fail)' <<<"$report" | grep -vE "^[a-z]+ +($quiet_checks)" || true)"

running=0
pgrep -u "$EUID" -f -- '-m omaamp$' >/dev/null && running=1

if ((connected)); then
  say "Your account is connected."
else
  say "Your account is next: Omaamp shows the three steps, with everything to copy. About two minutes, once."
fi

if [[ -n "$notes" ]]; then
  step "!" "Worth a look"
  quiet <<<"$notes"
fi

echo
if ((running)); then
  say "${b}Done.${n} Omaamp is open: close and reopen it to get $VERSION."
elif ((open)) && [[ -n "${WAYLAND_DISPLAY:-}" ]] && ask "Open Omaamp now?"; then
  args=()
  ((connected)) || args=(--connect)
  if command -v uwsm-app >/dev/null; then
    setsid -f uwsm-app -- /usr/bin/omaamp "${args[@]}" >/dev/null 2>&1 </dev/null
  else
    setsid -f /usr/bin/omaamp "${args[@]}" >/dev/null 2>&1 </dev/null
  fi
  say "${b}Done.${n} $keys next time."
else
  say "${b}Done.${n} $keys."
fi
exit 0
__PAYLOAD__
