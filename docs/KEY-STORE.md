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

## The key desk (1.1.6)

![People and the key desk](images/13-key-desk.png)

The key desk gives a signed-in person their own personal key, and nothing else. A developer runs `onedoorai login`,
signs in through their company's identity provider in the browser, and the key lands in their operating system's
keychain ([DEVELOPERS](DEVELOPERS.md#the-key-through-the-key-desk)). It is off unless a member is on it.

**Turn it on in the settings.** The catalogue names the identity provider with an audience for the key desk, and a team
puts members on it (`keydesk: true` on a member, or on the team for all its members):

```yaml
# catalogue.yaml
identity_issuers:
  - {name: acme, issuer: "https://idp.example.com/realms/acme", keydesk_audience: onedoorai-keydesk, single_tenant: true}
key_desk: {key_days: 7}            # how long a key-desk member's key lasts: 1 to 30 days, 7 when left out
```
```yaml
# teams/orders.yaml
members:
  - name: developer-one
    identity: {issuer: acme, subject: 3f2c...}     # the token's sub (Entra ID: the user's object id)
    email: developer@example.com
    keydesk: true
```

How a person is matched to a member, and the provider settings, are in [IDENTITY](IDENTITY.md).

**Keys of key-desk members are short.** They last `key_days` (7 by default). The daily key step makes the next one 2 days
before the current one expires (`<team>.<handle>.1`, `.2`, ...), keeps at most two live, and deletes expired ones. The key
desk always hands out the newest. A person runs `onedoorai login` again when their key is renewed. Members not on the key
desk keep their keys and durations as before.

**What it can do, and what it cannot.** One endpoint, `POST /keydesk/v1/key`, answers with the caller's own key; nothing
lists keys or takes a member's name. It never makes, extends or deletes a key: the key step does that. It holds no master
key, database address or admin address, and refuses to start with any of them in its environment. Every retrieval and
refusal is a log line and a write-once audit object (`evidence/audit/keydesk-<time>-<id>/event.json`); if the object
cannot be written, no key is returned. Limits: 10 retrievals an hour a person, 30 requests a minute an address.

### Open edition

1. Run `sudo ./setup.sh` again: it adds the key desk's own S3 identity, which may only write under
   `evidence/audit/keydesk-` (it cannot read or list anything). Then `docker compose restart seaweedfs`.
2. Add `keydesk` to `COMPOSE_PROFILES` in `.env`, apply the settings (`terraform apply` in `clouds/vm`) and run the key step.
   The key desk reads its members at start: after a change to who is on it, `docker compose restart keydesk`.
   The key step also writes each key-desk member's key to `keys/members/<team>.<handle>/`, the only folder the key desk
   sees (read-only).
3. Put your TLS proxy in front of `127.0.0.1:4004` and give developers its address in their login settings.

The key desk is on its own Compose network with the evidence store only: it cannot reach `door-admin` or the database.
The container can read every file in the members folder; "your own key only" is the service's logic. With a hosted S3
store (R2), give its two files (`secrets/keydesk-evidence-*`) a token for the evidence bucket only, and keep the
bucket's lock rule on: the lock is what keeps audit objects from being deleted ([EVIDENCE-S3](EVIDENCE-S3.md)).

### Google Cloud edition

It is on when the settings put a member on the key desk. It needs `eval_gate` (the evidence bucket holds its audit
objects). One Cloud Run service, `<name>-keydesk`, in the primary region, behind the internal load balancer at
`keydesk.<domain>` (`key_desk = { domain = "..." }` to change it). Its own service account may:

- read the `llm-key-<handle>` secret of each member on the key desk, and no other secret;
- create objects under `evidence/audit/keydesk-` in the evidence bucket, and not read, replace or delete any.

It has no role on the admin service, the database or the gateway. Members who also have a Google account (`id`) keep
reading their own secret as before.

### When someone leaves

Do the first two steps on the day they leave, in this order:

1. **Block every key they have, now.** The key step's revoke blocks each generation (`<team>.<handle>`, `.1`, `.2`, ...);
   the door refuses them within 30 seconds (its key cache):

   ```bash
   onedoorai keys revoke --team orders --member developer-one                                  # Google Cloud: through the admin proxy, as for the key step
   docker compose run --rm runner keys revoke --team orders --member developer-one              # open edition
   ```

2. **Disable them at the identity provider.** They can no longer sign in, so the key desk cannot give them a key.
   An access token issued before the disable is still accepted by the key desk until it expires (the provider's access
   token lifetime: 5 minutes in Keycloak's default realm), because the key desk checks a token's signature and claims,
   not the provider, on each request. Doing step 1 first closes that window: a key fetched with such a token is
   already blocked. Keep people's access tokens short at the provider.
3. **Remove them from the team file** in a pull request. When it is merged, the key step deletes their keys, their
   secret (Google Cloud) or their members folder copy (open edition).
4. **Check the audit objects** (`evidence/audit/keydesk-*`) for their last retrievals.

A key they copied elsewhere stops working at step 1, and would anyway expire within `key_days`.
