# oidc (identity)

OIDC sign-in from the identity providers the catalogue allow-lists (`identity_issuers`), on any cloud: agents at the door
(client-credentials tokens), people at the key desk. It verifies a token and gives its claims; it never decides whether
the caller is an agent or a person (docs/IDENTITY.md).

- Code: `onedoorai.adapters.identity.oidc:OidcIdentity`, registered as `oidc` in the `onedoorai.identity` entry-point group.
- Tests with a pretend issuer (RSA and EC keys): `tests/test_identity_oidc.py`, on every change.
- Level: [level.yaml](level.yaml), per provider through `against` (provider and version). Certified only for a release
  with its own live pass against that provider.

| Provider | Level |
|---|---|
| Keycloak 26 | Community until its live pass is recorded |
| Microsoft Entra ID | Community target |
| Okta | Community target |
| Auth0 | Community target |

**Community** means documented and unit-tested against the provider's published behaviour, with no live guarantee.
