# Tools for scripts/check.sh on a host without the Arch packages (leon-laptop-dell runs Ubuntu). Built and run by
# scripts/check-container/run.sh. The dated archive keeps every rebuild identical; raise SNAPSHOT (YYYY/MM/DD) when the
# PC gets a new Qt or Quickshell, because the .qsb and qmllint checks compare against that version.
FROM archlinux:base
ARG SNAPSHOT=2026/12/27
RUN echo "Server=https://archive.archlinux.org/repos/$SNAPSHOT/\$repo/os/\$arch" > /etc/pacman.d/mirrorlist \
 && sed -i '/^NoExtract/d' /etc/pacman.conf \
 && pacman -Syyuu --noconfirm --needed \
    base-devel bash bc bubblewrap cmake curl dbus diffutils fd file git imagemagick inetutils inotify-tools iproute2 jq lua \
    ninja nodejs-lts-jod perl procps-ng psmisc ripgrep rsync shellcheck socat sqlite strace unzip util-linux which xdg-user-dirs xdg-utils \
    python python-dbus python-gobject python-numpy python-pillow \
    hyprland quickshell sway mutter pipewire wireplumber grim wl-clipboard cliphist libnotify wayland wayland-protocols xorg-xwayland mesa foot \
    qt6-5compat qt6-base qt6-declarative qt6-imageformats qt6-multimedia qt6-shadertools qt6-svg qt6-tools qt6-wayland kimageformats libavif poppler-qt6 \
    libqalculate pam ffmpeg tesseract tesseract-data-eng tesseract-data-deu glib2 gtk3 gtk4 libadwaita \
    qt6-positioning ttf-liberation libpulse vulkan-icd-loader xcb-util-wm \
    flatpak squashfs-tools ttf-dejavu inter-font noto-fonts noto-fonts-emoji papirus-icon-theme adwaita-icon-theme \
 && rm -rf /var/cache/pacman/pkg/* /var/lib/pacman/sync/*
# Ladybird is not in the Arch repos: the .deb that the AUR package ladybird-bin on the PC installs. Raise both lines
# together with SNAPSHOT (values from its PKGBUILD).
ARG LADYBIRD=2026.52.0
ARG LADYBIRD_SHA256=1bf1b3d0e82e50c7ea342a2646946e6d1e8527c50dca656f584b0efb10a154a8
RUN mkdir /tmp/ladybird && cd /tmp/ladybird \
 && curl -fsSLo l.deb "https://apt.ladybird.org/pool/main/l/ladybird/ladybird_$LADYBIRD-1~ubuntu26.04_amd64.deb" \
 && echo "$LADYBIRD_SHA256  l.deb" | sha256sum -c - \
 && bsdtar -xOf l.deb 'data.tar.*' | bsdtar -xf - --no-same-owner -C / \
 && cd / && rm -r /tmp/ladybird && test -x /usr/bin/ladybird
# glibc again: the base image was built without the locale sources.
# sway: its file capability cannot be granted under --cap-drop ALL, exec would fail.
# hyprland.pc: the release headers lack what termglass needs (the PC has hyprland-git); its build test skips without them.
# notify-send: Ubuntu attaches its AppArmor profile by path, also in here, and it forbids the private test bus.
# llama-server: the tests only check which path is chosen, none starts it.
RUN pacman -Syy --noconfirm glibc && rm -rf /var/cache/pacman/pkg/* /var/lib/pacman/sync/* \
 && sed -i 's/^#\(de_DE.UTF-8\|en_US.UTF-8\)/\1/' /etc/locale.gen && locale-gen \
 && setcap -r /usr/bin/sway && rm /usr/share/pkgconfig/hyprland.pc \
 && install -d /usr/lib/check && mv /usr/bin/notify-send /usr/lib/check/ && ln -s /usr/lib/check/notify-send /usr/bin/ \
 && printf '#!/bin/sh\nexit 1\n' > /usr/bin/llama-server && chmod 755 /usr/bin/llama-server \
 && systemd-machine-id-setup \
 && install -d -m 1777 /tmp/.X11-unix \
 && useradd -m -u 1000 check && install -d -o check -g check /home/check/repo /cache
ENV LANG=en_US.UTF-8
USER check
