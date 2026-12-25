#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
mkdir "$tmp/LR8"
# Episodes are atomically renamed; skip incomplete files, runtime, and lock.
tar --exclude='*.tmp' --exclude='*.pyc' --exclude='__pycache__' --exclude='.pytest_cache' --exclude='run.lock' -cf - LR8 | tar -xf - -C "$tmp"
mkdir -p lr8_checkpoint
(cd "$tmp"; zip -qr "$OLDPWD/lr8_checkpoint/LR8_PyCharm_Checkpoint.next.zip" LR8)
unzip -tq lr8_checkpoint/LR8_PyCharm_Checkpoint.next.zip
mv lr8_checkpoint/LR8_PyCharm_Checkpoint.next.zip lr8_checkpoint/LR8_PyCharm_Checkpoint.zip
rm -rf "$tmp"
