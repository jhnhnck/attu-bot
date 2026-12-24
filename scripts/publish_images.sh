#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu

test "${CI_COMMIT_REF_PROTECTED:-}" = true
printf '%s\n' "${CI_COMMIT_TAG:?}" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'
test -n "${CI_COMMIT_SHA:?}"
printf '%s' "${CI_REGISTRY_PASSWORD:?}" | docker login -u "${CI_REGISTRY_USER:?}" --password-stdin "${CI_REGISTRY:?}"

core="${CI_REGISTRY_IMAGE:?}/core:$CI_COMMIT_TAG"
server="$CI_REGISTRY_IMAGE/server:$CI_COMMIT_TAG"
label=org.opencontainers.image.revision

prepare_image() {
    image=$1
    shift
    built=false
    if output=$(docker pull "$image" 2>&1); then
        test "$(docker image inspect --format "{{index .Config.Labels \"$label\"}}" "$image")" = "$CI_COMMIT_SHA" || {
            echo "conflicting release image $image" >&2
            exit 1
        }
    else
        case "$output" in
            *"manifest unknown"*|*"manifest for "*" not found"*|*": not found") ;;
            *) echo "$output" >&2; exit 1 ;;
        esac
        docker build --label "$label=$CI_COMMIT_SHA" --tag "$image" "$@" .
        built=true
    fi
}

prepare_image "$core" -f apps/bot/Dockerfile --target doombox --build-arg "GIT_COMMIT=$CI_COMMIT_SHA"
built_core=$built
prepare_image "$server" -f apps/server/Dockerfile --target server
built_server=$built
docker run --rm --network none --user doom:doom "$core" sh -ec 'test -x /usr/local/bin/resvg && python -c "import nova_core, attu_models, attu_wiki"'
docker run --rm --network none --user attu:hostsecrets "$server" python -c 'import attu_server, attu_models, uvicorn'

publish_image() {
    key=$1
    image=$2
    if test "$3" = true; then
        docker push "$image"
    fi
    docker pull "$image"
    test "$(docker image inspect --format "{{index .Config.Labels \"$label\"}}" "$image")" = "$CI_COMMIT_SHA"
    ref=$(docker image inspect --format '{{index .RepoDigests 0}}' "$image")
    case "$ref" in
        "${image%:*}@sha256:"*) printf '%s=%s\n' "$key" "$ref" >> release.env.tmp ;;
        *) echo "missing digest for $image" >&2; exit 1 ;;
    esac
}

printf 'RELEASE_TAG=%s\nRELEASE_SHA=%s\n' "$CI_COMMIT_TAG" "$CI_COMMIT_SHA" > release.env.tmp
publish_image CORE_IMAGE "$core" "$built_core"
publish_image SERVER_IMAGE "$server" "$built_server"
mv release.env.tmp release.env
