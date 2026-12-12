#!/usr/bin/env python3
"""Verify that a buildx OCI layout contains one image index for the given platforms.

    python3 scripts/ci/check-oci-index.py expenses-multiarch.tar linux/amd64 linux/arm64

`docker buildx build --platform linux/amd64,linux/arm64 --output type=oci`
writes an OCI image layout (a tar file or a directory). This script checks that
the layout has an image index (manifest list) with one manifest per requested
platform, which is what makes a single tag usable on both architectures.

No registry, credentials or network access are involved.
"""

from __future__ import annotations

import json
import os
import sys
import tarfile
from typing import Any, Iterator

OCI_INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}


class Layout:
    """Read index.json and blobs from an OCI layout directory or tar archive."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._tar: tarfile.TarFile | None = None
        if os.path.isdir(path):
            return
        try:
            self._tar = tarfile.open(path, mode="r:*")
        except (OSError, tarfile.TarError) as exc:
            raise SystemExit(f"{path}: not an OCI layout directory or tar archive ({exc})")

    def read(self, name: str) -> bytes:
        if self._tar is None:
            with open(os.path.join(self.path, name), "rb") as handle:
                return handle.read()
        try:
            member = self._tar.getmember(name)
        except KeyError:
            # Some tar writers prefix the members with "./".
            try:
                member = self._tar.getmember(f"./{name}")
            except KeyError:
                raise SystemExit(f"{self.path}: missing {name} in the OCI layout") from None
        extracted = self._tar.extractfile(member)
        if extracted is None:
            raise SystemExit(f"{self.path}: cannot read {name}")
        return extracted.read()

    def blob(self, descriptor: dict[str, Any]) -> dict[str, Any]:
        digest = descriptor.get("digest", "")
        algorithm, _, encoded = digest.partition(":")
        if algorithm != "sha256" or not encoded:
            raise SystemExit(f"unsupported or missing blob digest: {digest!r}")
        try:
            return json.loads(self.read(f"blobs/sha256/{encoded}"))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"blob {digest} is not valid JSON: {exc}") from exc


def manifests(index: Layout, descriptor: dict[str, Any], depth: int = 0) -> Iterator[dict[str, Any]]:
    """Yield every platform manifest descriptor, descending through nested indexes."""
    if depth > 4:
        raise SystemExit("OCI layout has more than 4 nested indexes; refusing to guess")
    if "platform" in descriptor:
        yield descriptor
        return
    if descriptor.get("mediaType") not in OCI_INDEX_TYPES:
        return
    nested = index.blob(descriptor)
    for child in nested.get("manifests", []):
        yield from manifests(index, child, depth + 1)


def describe(descriptor: dict[str, Any]) -> str:
    platform = descriptor.get("platform", {})
    name = f"{platform.get('os', '?')}/{platform.get('architecture', '?')}"
    variant = platform.get("variant")
    if variant:
        name += f"/{variant}"
    return f"{name} ({descriptor.get('digest', '?')[:19]}…)"


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        raise SystemExit("usage: check-oci-index.py LAYOUT PLATFORM [PLATFORM ...]")

    layout = Layout(argv[1])
    requested = set(argv[2:])
    try:
        top = json.loads(layout.read("index.json"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"index.json is not valid JSON: {exc}") from exc
    if top.get("schemaVersion") != 2:
        raise SystemExit(f"index.json: unexpected schemaVersion {top.get('schemaVersion')!r}")

    found: dict[str, dict[str, Any]] = {}
    total = 0
    for descriptor in top.get("manifests", []):
        for entry in manifests(layout, descriptor):
            total += 1
            platform = entry["platform"]
            key = f"{platform.get('os')}/{platform.get('architecture')}"
            found.setdefault(key, entry)

    missing = requested - found.keys()
    if missing:
        known = ", ".join(describe(entry) for entry in found.values()) or "none"
        raise SystemExit(
            f"OCI image index is missing {', '.join(sorted(missing))}; found: {known}"
        )
    if total < len(requested):
        raise SystemExit(
            f"expected at least {len(requested)} platform manifests, found {total}"
        )

    print(f"OCI index OK: {', '.join(describe(found[key]) for key in sorted(requested))}")
    print(f"one image index, {total} platform manifest(s), no registry push required")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
