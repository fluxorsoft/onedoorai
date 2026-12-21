# Identity: people and agents

OneDoorAI has two kinds of caller, and they sign in in two different ways. Neither way falls back into the other.

| | People | Agents |
|---|---|---|
| Who | a team member using a coding tool or an app | a program acting on its own (a service, a scheduled job, an AI agent) |
| How | a personal key, provisioned by the key step | its own identity token, sent to the door on every call |
| Listed in | the team file's `members` | the team file's `agents` |
| Checked against | team members only | the agents' map only |

- The agent path reads only the agents' map. It never reads team members, never matches by email, and refuses a token
  whose issuer and subject are not in the map.
- People never send identity tokens to the door. On the Google Cloud edition their personal key is a secret only they
  can read; on any edition the key desk (when it is on) gives a signed-in person their own key and nothing else.
- Each side has its own audience per issuer (`door_audience`, `keydesk_audience`). A token minted for one is refused by
  the other. The settings refuse the same audience for both, and the same identity as both an agent and a member.

## Agents with a Google identity (Google Cloud edition)

An agent sends a Google ID token for its own service account, with the gateway's address as audience. The team file
names the service account:

```yaml
agents:
  - {name: triage, identity: triage@your-project-id.iam.gserviceaccount.com, daily_usd: 3, rpm: 30}
```

This is unchanged since 1.1.3.

## Agents with an OIDC identity (any edition)

Any OpenID Connect provider that issues signed JWT access tokens can sign agents in, through the `oidc` identity
adapter. The catalogue allow-lists each issuer:

![Agents sign in with their own OIDC identity: the token, the door's checks, the agent's own key](images/11-agents-oidc.png)


```yaml
identity_issuers:
  - name: acme                                   # the name team files use
    issuer: https://idp.example.com/realms/acme  # exactly as the provider writes it in `iss`
    door_audience: onedoorai-door                # the audience the door requires
    keydesk_audience: onedoorai-keydesk          # the audience the key desk requires (if it is on)
    # jwks_uri: https://...                      # else read from the issuer's discovery document
    # algorithms: [RS256, ES256]                 # the default; none and HS* are always refused
    # leeway: 60                                 # seconds of clock difference allowed
    # kind: generic                              # or entra (how members are matched at the key desk)
    # single_tenant: false                       # true: the issuer has one tenant (members may match by verified email)
    # allowed_groups: []                         # people only: sign-in needs one of these groups
```

The team file names the agent by issuer and subject, and lists the models it may use (required for an OIDC agent):

```yaml
agents:
  - name: billing-bot
    identity: {issuer: acme, subject: 6a1f0c2e-1111-4d2b-9c0a-000000000001}
    models: [code]
    daily_usd: 2
    rpm: 20
```

`subject` is what the provider puts in the token's `sub` for that client (see the table below). The agent gets its own
LiteLLM key, with its own models, budget, limits and tools; never the team key.

### What the door checks

Every check is required; any failure is a 401.

- `iss` is exactly one allow-listed issuer (no trailing-slash or case folding).
- `alg` is in the issuer's `algorithms`, and the signature verifies against the issuer's keys.
- `aud` contains the issuer's `door_audience`.
- `exp` and `iat` are present, and the token lives at most one hour (`exp - iat`, plus the leeway; 90 minutes for `kind: entra`).
- `exp` and `nbf` are within the leeway.
- `sub` is present, and `(issuer, sub)` is an agent in the agents' map. A stopped agent is refused.

An unknown key id makes the door fetch the issuer's keys once; another unknown key id within a minute does not. If the
issuer's keys cannot be had at all (never fetched or published), the call is a 503 `identity_unavailable`, never a pass;
once the door has keys, a failed refresh keeps it verifying with them.

### On Google Cloud: the published keys

![OIDC on Google Cloud: the hourly job publishes the issuer's keys to Secret Manager; the gateway reads them privately](images/12-oidc-google.png)

The Google gateway's network has no internet route, so the gateway never fetches from your provider. Name the issuers
whose agents it accepts in the platform's settings:

```hcl
agent_issuers = ["acme"]     # catalogue names with a door_audience; empty (the default) adds nothing
```

A job of its own, `<name>-jwks`, runs every hour with Cloud Run's default internet access and no VPC. It fetches only
these issuers' keys, checks them (public parts only, at most 64 KB; encryption keys, `use: enc`, such as the RSA-OAEP
key a Keycloak realm serves by default, are left out and never published), and adds a new version of the
secret `<name>-jwks-<issuer>` when they change. A key the provider stops serving stays published for 7 days, so tokens
signed before a rotation still verify. The gateway and the developers' door read that secret (never the admin service).
Only the runner's service account can write it, and every change is in Secret Manager's audit log. An alert fires when a
refresh fails, and when no refresh has succeeded for 3 hours. Google agents are not affected by any of this.

**Rotating an issuer's signing key.** The gateway knows only the keys the job last published, so a token signed by a
key the job has not yet seen is refused (401 "the token's key is not one of the issuer's keys") until the next refresh,
up to an hour later. Publish a new key before it signs anything: in Keycloak, add the new key provider with a higher
priority but `active` off (Keycloak serves a passive key in its key set without signing with it), wait for the next
refresh or run it at once (`gcloud run jobs execute <name>-jwks`), then turn `active` on. Entra ID, Okta and Auth0
publish their next keys ahead of use. The retired key stays published for 7 days, so tokens it signed still verify.

If your organisation's policy forbids Cloud Run's default egress (`run.allowedVPCEgress`), run the same step from a
scheduled GitHub Actions workflow instead: `python -m onedoorai jwks` with `JWKS_ISSUERS`, `JWKS_PROJECT` and
`JWKS_PREFIX`, as an identity allowed to add versions to those secrets.

### Provider notes

| Provider | What to set | The agent's `sub` |
|---|---|---|
| Keycloak | an **audience mapper** on the client, adding `door_audience` (else `aud` is `account` or absent). Access tokens last 5 minutes by default | the client's service-account user id |
| Microsoft Entra ID | an app registration exposing an application ID URI used as `door_audience`; `kind: entra`. Access tokens last 60 to 90 minutes by default, so for `kind: entra` the door accepts tokens living up to 90 minutes (every other issuer: one hour) | the service principal's object id |
| Okta | a **custom authorisation server**: access tokens from the org authorisation server cannot be validated by anyone but Okta | the client id |
| Auth0 | an API whose identifier is `door_audience`, and `audience` on every token request: without it Auth0 issues an opaque token | `<client id>@clients` |

Keycloak (since 1.1.6) and **Microsoft Entra ID** (since 1.1.9, on Azure: agents by client credentials, people at the
key desk and the dashboard, multi-factor sign-in included) are tested live. Okta and Auth0 are **Community**: documented
and unit-tested against the provider's published behaviour, with no live guarantee. With Entra ID a person's token
carries `oid` (what `kind: entra` matches on) only when the `profile` scope is asked for; `onedoorai login` asks for
`openid email profile`.

## People on the key desk (any edition)

![People and the key desk: sign-in with PKCE, member matching, the key in the keychain, the audit](images/13-key-desk.png)

A person signs in to the key desk with a token for its audience (`keydesk_audience`) and gets their own key. The key desk
matches them to a team member in this order, and the first rule that applies decides:

1. **Issuer and subject**: the member's `identity: {issuer, subject}` equals the token's issuer and `sub`.
2. **Entra ID** (an issuer with `kind: entra`): the recorded `subject` is the user's object id, compared with the
   token's `oid`, and the token's `tid` must be the tenant in the issuer URL. Entra's `sub` differs per application and
   is not used.
3. **Email, last**: only a verified email (`email_verified: true`), only from an issuer with `single_tenant: true`, and
   never for a member who has an `identity`.

Rules that point at different members are refused and audited. No match is a 403. Record the `identity` wherever you
can: an email can be reassigned, a subject is not. Keys, renewal and the leaver runbook: [KEY-STORE](KEY-STORE.md#the-key-desk-116).

## Groups

Team files are the only source of membership, models, budgets and limits. An identity provider's groups never add
anyone to a team and never grant a model. `allowed_groups` on an issuer only refuses a person's sign-in when none of
their groups matches. A team file with `groups:` is refused.

## Stopping an agent

At once, from the runner or by an operator with the admin service:

```sh
onedoorai agents stop --team payments --agent billing-bot
```

This blocks the agent's own key in LiteLLM. LiteLLM keeps the block in its database, so every instance of the door
refuses the key within its key cache time (30 seconds). Then set `stopped: true` on the agent in its team file, in the
same change window: the key step keeps a stopped agent's key blocked, and the door also refuses an OIDC agent the
agents' map marks stopped. `onedoorai agents start` undoes the block; remove `stopped` from the team file with it.
