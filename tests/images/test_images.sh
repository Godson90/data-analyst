#!/usr/bin/env bash
# Usage: tests/images/test_images.sh IMAGE
# Asserts the image runs as UID 10001 and that UID 10001 can write nothing under /app.
set -euo pipefail

image="${1:?usage: $0 IMAGE}"

uid="$(docker run --rm --entrypoint id "$image" -u)"
if [ "$uid" != "10001" ]; then
  echo "FAIL $image: runs as uid '$uid', expected 10001" >&2
  exit 1
fi

# find runs as the image user; -writable is an access(2) check for that user.
writable="$(docker run --rm --entrypoint find "$image" /app -writable -not -type l 2>&1 || true)"
if [ -n "$writable" ]; then
  echo "FAIL $image: paths under /app writable by uid 10001 (only /tmp is allowed):" >&2
  echo "$writable" >&2
  exit 1
fi

echo "OK $image: uid 10001, nothing under /app is writable"
