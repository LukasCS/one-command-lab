#!/bin/sh
# Builds the Ubuntu 24.04 base image from the Ubuntu archive with debootstrap, for machines
# that cannot pull ubuntu:24.04 from Docker Hub. Needs root and debootstrap.
#   sudo lab/make-base.sh && LAB_BASE=lab-base:noble python3 lab/lab.py test
set -eu
dir=$(mktemp -d)
debootstrap --variant=minbase --include=systemd,systemd-sysv,openssh-server,python3,sudo,ca-certificates \
  noble "$dir" http://archive.ubuntu.com/ubuntu
rm -rf "$dir"/var/cache/apt/archives/*.deb
# the same package sources as Ubuntu's own images (main and universe, with updates)
cat > "$dir"/etc/apt/sources.list <<'SRC'
deb http://archive.ubuntu.com/ubuntu noble main universe
deb http://archive.ubuntu.com/ubuntu noble-updates main universe
deb http://security.ubuntu.com/ubuntu noble-security main universe
SRC
tar -C "$dir" -c . | docker import - lab-base:noble
rm -rf "$dir"
echo "built lab-base:noble"
