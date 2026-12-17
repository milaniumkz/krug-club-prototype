#!/bin/bash
# Build from the checked-out revision, without uploading local configuration.
set -euo pipefail
work=$(mktemp -d)
curl -fsSL --retry 3 https://storage.googleapis.com/flutter_infra_release/releases/stable/linux/flutter_linux_3.47.9-stable.tar.xz -o "$work/sdk.tar.xz"
echo "25ed8c3c29d51a7353f2a944310b478af8214920639524b19c50a19e6c044c5a  $work/sdk.tar.xz" | sha256sum -c -
tar -C "$work" --no-same-owner -xf "$work/sdk.tar.xz"
export PATH="$work/flutter/bin:$PATH"
cd platform/client
flutter pub get --enforce-lockfile
flutter build web --release --no-web-resources-cdn --no-wasm-dry-run
