# Publishing

Container image publishing is disabled by default. CI builds and smoke-tests
the image but does not log in to or push to a registry. The steps below are for
maintainers who decide to publish a release.

## 1. Container images (documented, intentionally disabled)

Status: **not enabled**. CI builds the image for tests but never logs in to or
pushes to a registry. Publishing requires maintainers' explicit approval for the
exact registry, repository, tags and commands. No registry credentials belong in
this repository, its compose examples, CI files or issue comments.

The examples below use `OWNER` as a placeholder. Replace it only in a shell that
already holds the token; do not commit the result.

### Registries and names

| Registry | Image | Notes |
|---|---|---|
| GHCR | `ghcr.io/OWNER/expenses` | Preferred for the open-source project; package visibility is set separately from repo visibility. |
| Docker Hub | `docker.io/OWNER/expenses` | Optional mirror for users who prefer Docker Hub. |

Use one canonical registry and mirror only if there is a concrete need. Pushing
the same tags to both doubles the credential surface.

### Approval gate

Before the first push, maintainers must approve a card that names:

- the registry and repository (`ghcr.io/OWNER/expenses`);
- the exact version tag and whether `latest`/`X.Y` floating tags are included;
- the platforms (`linux/amd64`, `linux/arm64`);
- who holds the token and where it is stored (CI secret, never the repo);
- the command that will run.

Approval must name these exact commands. A previous "publish the image" approval
does not cover a later tag, registry or platform change.

### Credentials

- Create a fine-grained token with only package write/read scope.
- Store it as a CI secret (for example `GHCR_TOKEN` plus `GHCR_USER`) or in the
  operator's password manager. Never in `.env`, compose files, `docs/`, git
  history or a task comment.
- Log in through stdin so the token does not appear in shell history/process
  lists:

```bash
printf '%s' "$GHCR_TOKEN" | docker login ghcr.io -u "$GHCR_USER" --password-stdin
```

- Revoke the token after a one-off manual publish, or rotate it on a schedule.

### Version and tag scheme

- `VERSION` at the repo root is the source of truth (for example `2.0.0`).
- Release tags: `v2.0.0`, `2.0.0`, `2.0`, `latest` for stable releases only.
- Pre-releases: `v2.0.0-rc.1`, `2.0.0-rc.1`; **never** move `latest` to a
  pre-release.
- Development builds: `edge` and `sha-<short-sha>`; these are disposable and
  must never be used in upgrade instructions.
- Tags are immutable: never overwrite a published version tag with different
  content.

### Multi-arch build

The Synology DS923+ is `linux/amd64`; `linux/arm64` covers ARM NAS boards and
Apple Silicon development. Build both in one command so the manifest is atomic:

```bash
VERSION="$(cat VERSION)"
docker buildx create --name expenses-builder --use  # once per machine
docker buildx build \
  --platform linux/amd64,linux/arm64 \
  --build-arg APP_VERSION="$VERSION" \
  --label org.opencontainers.image.version="$VERSION" \
  --tag "ghcr.io/OWNER/expenses:$VERSION" \
  --tag "ghcr.io/OWNER/expenses:latest" \
  --push .
```

For a release candidate, replace the tags with `$VERSION-rc.1` and omit
`latest`. For Docker Hub, repeat with `docker.io/OWNER/expenses:...` after
`docker login docker.io`.

CI already builds and smoke-tests this two-platform layout on every push and
pull request (`docker-multiarch` job) and verifies that one OCI image index lists
both platforms, without pushing it. The publishing command above is only for an
maintainer-approved release; see the approval gate earlier in this document.

`docker buildx build --load` only works for a single platform; multi-arch output
must be pushed (or written to an OCI layout), not loaded into the local daemon.
For a local two-platform OCI layout without a registry, see
[`DEPLOYMENT.md`](DEPLOYMENT.md#build-and-run-locally).

### Verification after publishing

```bash
docker buildx imagetools inspect ghcr.io/OWNER/expenses:"$VERSION"
docker pull ghcr.io/OWNER/expenses:"$VERSION"
docker run --rm --entrypoint id ghcr.io/OWNER/expenses:"$VERSION" -u   # must not be 0
```

Then run the compose smoke test against the published tag by setting
`IMAGE_NAME=ghcr.io/OWNER/expenses:$VERSION` (no `build:` needed) and verify
`/api/ready`, add/edit and restart persistence on both amd64 and arm64.

### What CI deliberately does not do

`.github/workflows/ci.yml` only builds the image locally
for the compose smoke test and the multi-arch build/smoke job. The multi-arch
job writes a local OCI layout, verifies both platforms and runs the per-platform
smoke test. CI contains no `docker login`, no `--push`, no registry secrets and
no publishing job. Adding any of those is a new maintainer decision, not a CI tweak.

### Future release checklist (maintainer-approved)

1. Bump `VERSION`, update `CHANGELOG.md`, commit and tag `vX.Y.Z`.
2. Run the full CI matrix (SQLite, PostgreSQL, migrations, frontend, compose
   smoke, multi-arch build + smoke, gitleaks).
3. Maintainers approve registry, tags and platforms.
4. Publish from a clean checkout at the release tag with the multi-arch command
   above.
5. Verify the manifest, digest and non-root user; record the digest in the
   release notes.
6. Update the compose examples/docs to the new version; keep the previous tag
   available for rollback.
