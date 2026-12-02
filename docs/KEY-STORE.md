# Key stores

The key step writes each team, person and eval key's value to a key store, and nowhere else. The eval gate reads the
eval keys from it. A key store is an adapter (kind `key_store`), chosen in the catalogue:

```yaml
adapters:
  key_store: files            # or secret-manager (the default)
```

| Adapter | For | Where a value is |
|---|---|---|
| `secret-manager` (default) | the Google Cloud edition | Secret Manager in the team's own project: `llm-gateway-key`, `llm-key-<handle>`, `llm-eval-key-<role>` |
| `files` | the open edition | `<KEY_STORE_DIR>/<project>/<secret>/<version>`; a team on the VM's project is its own name unless set |

`secret-manager` is the code the key step has always used, so a Google Cloud deployment behaves as before.

## The files key store

- **Each write is a new version** (`1`, `2`, ...), created exclusively. A value is never changed in place.
- **Reading gives the newest version.** Deleting a key removes its versions, so its value can no longer be read: the
  same steps as Secret Manager's add, access and disable.
- **Folders are 0700 and files 0600**, owned by the containers' user (65532). On the VM, only that user and root can
  read a key.
- **Names are plain** (letters, digits, `.`, `_`, `-`). Nothing outside the folder is read or written.

The folder is only as safe as the machine:

- keep it on an encrypted disk;
- back it up (a lost folder means new keys for every team; nothing else is lost);
- never put it in a Git repository or an image.

`open/setup.sh` makes it (`open/keys`) with the right modes.

## The platform's own keys

The Gemini API key is the platform's, not a team's. Put it in the store once, as the containers' user, without it
appearing in your shell history:

```bash
cd open
sudo install -d -m 0700 -o 65532 -g 65532 keys/platform keys/platform/gemini-api-key
read -rs KEY && printf '%s' "$KEY" | sudo install -m 0600 -o 65532 -g 65532 /dev/stdin keys/platform/gemini-api-key/1; unset KEY
```

The door reads the newest version at start (`GEMINI_API_KEY_SECRET=platform/gemini-api-key`). To rotate it, add version
`2` the same way and restart the door, then remove `1`.

## Commands

```bash
docker compose run --rm runner keys --teams /srv/generated/runner/teams.json --wanted /srv/generated/runner/wanted.json            # plan: exit 2 when anything differs
docker compose run --rm runner keys --teams /srv/generated/runner/teams.json --wanted /srv/generated/runner/wanted.json --apply    # make, keep, rotate, delete
docker compose run --rm runner gate --aliases candidates                                                                             # the eval gate reads llm-eval-key-<role>
```

Outside Compose: `onedoorai keys --key-store files` (or `KEY_STORE=files`, with `KEY_STORE_DIR`), and `onedoorai gate
--keys files`. An app reads its team's key from `<KEY_STORE_DIR>/<team>/llm-gateway-key/<newest>`. Give it a copy
through your own secret delivery, never the whole folder.
