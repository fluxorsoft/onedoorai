# Pinned dependencies

`cli.txt`: what 1.1.6 adds for `onedoorai[oidc,login]` (PyJWT, cryptography, keyring) and everything they need, pinned
by version and SHA-256 hash for every platform (Linux, macOS, Windows; Python 3.11 and later), with no release newer
than a week before it was made:

```sh
pip install --require-hashes -r requirements/cli.txt
pip install --no-deps onedoorai==1.1.6
```

Made from `cli.in` with:

```sh
uv pip compile --universal --generate-hashes --python-version 3.11 --exclude-newer <a week ago> --no-header \
  requirements/cli.in -o requirements/cli.txt
```

The images take PyJWT and cryptography from LiteLLM's own image (verified by its signature in the build); each image's
SPDX SBOM is attached to it as a signed attestation at release, and the package's SBOM is an artifact of the release's publish run:

```sh
cosign verify-attestation --type spdxjson ghcr.io/fluxorsoft/onedoorai/door:1.1.6 \
  --certificate-identity-regexp '^https://github.com/fluxorsoft/onedoorai/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```
