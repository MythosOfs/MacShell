#!/usr/bin/env bash
# Runs scripts/check.sh in a container with the PC's tools, for hosts without them (leon-laptop-dell). check.sh calls
# this itself on a non-Arch host, so from the PC: laptop-run --run-timeout 1800 -- bash scripts/check.sh
# The tree is mounted read-only and copied inside; a laptop-run mirror has no .git, so the copy gets a fresh repo.
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ ! -e "${WORKER_JOB_TICKET:-}" ] && command -v worker-job >/dev/null 2>&1; then
    exec worker-job --kind test --cpu-slots 4 -- bash scripts/check-container/run.sh "$@"
fi
image=macshell-check:$(sha256sum scripts/check-container/Dockerfile | cut -c1-12)
if ! docker image inspect "$image" >/dev/null 2>&1; then
    echo "building $image (once per change of scripts/check-container/Dockerfile)"
    docker build --quiet --network host -t "$image" - < scripts/check-container/Dockerfile
fi
threads=${MACSHELL_TEST_JOBS:-${WORKER_JOB_THREADS:-$(nproc)}}
name=macshell-check-$$
trap 'docker kill "$name" >/dev/null 2>&1 || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
# bwrap in the tests needs user namespaces and its own /proc, which Docker's default profiles forbid. In return the
# container has no network, no capabilities, no host path but the read-only tree, and an unprivileged user.
# --init is needed: as a direct child of the container runtime, bwrap may not set up its loopback device on Ubuntu.
# TMPDIR is not under /tmp because tests check that nothing falls back to /tmp; Quickshell crashes without a runtime dir.
# mutter needs a GPU render node for linux-dmabuf v4, without which Quickshell ends; the image has Mesa, not NVIDIA's driver.
gpu=()
for node in /dev/dri/renderD*; do
    vendor=$(cat "/sys/class/drm/${node##*/}/device/vendor" 2>/dev/null) || continue
    [ "$vendor" = 0x10de ] || { gpu=(--device "$node" --group-add "$(stat -c %g "$node")"); break; }
done
# user.slice is the laptop's idle group for builds; Docker's default, system.slice, would compete with its services.
docker run --rm --init "${gpu[@]}" --name "$name" --network none --cap-drop ALL --security-opt no-new-privileges \
    --security-opt seccomp=unconfined --security-opt apparmor=unconfined --security-opt systempaths=unconfined \
    --cgroup-parent user.slice --memory 12g --shm-size 1g --tmpfs /tmp:exec,mode=1777 \
    --tmpfs /t:exec,mode=1777,size=6g -e TMPDIR=/t --tmpfs /run/user/1000:uid=1000,gid=1000,mode=700 -e XDG_RUNTIME_DIR=/run/user/1000 \
    -v "$PWD:/src:ro" -v macshell-check-cache:/cache -e MACSHELL_CACHE_DIR=/cache -e MACSHELL_TEST_JOBS="$threads" \
    -e MACSHELL_RENDERED_SCROLL=0 -e MACSHELL_TIME_FACTOR=3 -e MACSHELL_RETRY_ALONE=1 -e MACSHELL_STRICT -e MACSHELL_STRICT_TIMING -e MACSHELL_CHECK_NOCACHE -e MACSHELL_FAILFAST \
    "$image" bash -c '
        set -e
        cp -a /src/. "$HOME/repo"
        cd "$HOME/repo"
        if [ ! -d .git ]; then
            rm -f .git
            git init -q -b main
            git add -A
            git -c user.name=check -c user.email=check@localhost commit -qm "laptop mirror"
        fi
        exec timeout 3600 bash scripts/check.sh "$@"  # ends the container even if this script was killed with SIGKILL
    ' check "$@" &
rc=0
wait $! || rc=$?
echo "not covered in the container: rendered scroll check (needs gpu-job); after changed *.qml run it on the PC"
exit "$rc"
