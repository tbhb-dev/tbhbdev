#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Copy the built files to a folder named for the image digest on the shared
# Caddy volume, point `current` at it with an atomic rename, keep the newest
# three folders, then run the command that serves port 3000.
#
# Usage: publish.sh DIST SITE_DIR COMMAND...
#   IMAGE  the image reference, pinned by digest (name@sha256:...)
set -eu

dist=$1
site=$2
shift 2
digest=${IMAGE##*@sha256:}

mkdir -p "$site"
# A copy that never finished is only ever a hidden folder.
rm -rf "$site"/.[!.]*
if [ ! -d "$site/$digest" ]; then
  cp -a "$dist" "$site/.$digest"
  mv "$site/.$digest" "$site/$digest"
fi
# A rollback republishes an old digest, so it is the newest folder again.
touch "$site/$digest"
ln -s "$digest" "$site/.current"
mv -T "$site/.current" "$site/current"

# Folders of the other digests, newest first, after the three to keep.
# The folder names are digests, so listing them by modification time is safe.
# shellcheck disable=SC2010,SC2312
ls -1t "$site" | grep -vx current | tail -n +4 | while read -r old; do
  rm -rf "${site:?}/$old"
done

exec "$@"
