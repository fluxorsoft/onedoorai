# The developers' door

![The developers' door](images/8-developers.png)

A second door for coding tools, beside the one for apps. It is the same image and the same settings, run as a second service
(`developer_door` in the platform's settings). It answers as words come, speaks the APIs coding tools use (the Responses API
and the Gemini API), checks every question whole with Model Armor, and refuses what a tool should not send: pictures, files,
and the provider's own tools such as web search.

Proven with Codex CLI 0.172 and Gemini CLI 0.71 against Gemini on Vertex AI (24 November 2026). Claude Code is not
supported.

## 1. The platform team turns it on

In `settings/platform.json` (or `PLATFORM_TFVARS`):

```json
"developer_door": {"always_on": "primary", "maximum": 1}
```

The door's address is `https://dev.<domain>` (or `developer_door.domain`). One copy stays running in the primary region; the
other region starts on demand. `always_on: "all"` keeps one in each region; `"none"` starts on demand everywhere. A region
starting on demand makes the first call after a quiet spell wait about a minute (measured: 71 s, of which LiteLLM's own
start was about 61 s; the next call 1.9 s); `"all"` avoids it for about the price of one more running copy.

In the open edition (1.1.6) add the `developer` profile to `COMPOSE_PROFILES` in `open/.env`: the `door-developer`
service, the same image and guardrail as the standard door, on `127.0.0.1:4003` behind your TLS proxy. Developer tools
are given a person's own key only: the developers' door refuses the master key as a caller's key (403).

## 2. The catalogue lists the tools

Coding tools ask for models by their provider's names, and Gemini CLI chooses some of them itself (it used
`gemini-3.8-flash` for every call although it was asked for `gemini-3.5-flash`). The catalogue says which names each tool asks
for:

```yaml
tools:
  gemini-cli: {asks_for: [gemini-3.8-flash, gemini-3.5-flash]}
  codex: {asks_for: []}            # Codex asks for the model named in its own settings
```

## 3. A team file lists its people and tools

```yaml
member_monthly_usd: 30              # each person's share of the team's budget, every month
members:
  - {id: ann.lee@example.com, daily_usd: 5}
  - {id: bob@example.com}
developer_tools: [gemini-cli, codex]
tool_models:                        # the names the tools ask for, each one of this team's models
  gemini-3.8-flash: code
  gemini-3.5-flash: code
```

Each person gets a key of their own, named `<team>.<handle>` (`eng.ann-lee`), in a secret only they can read:
`llm-key-<handle>` in the team's project. A member may also be a service account (a shared development machine): its address is its id. The plan refuses a tool whose names are not all mapped, and a name that points
anywhere but the team's own models. (LiteLLM's team aliases are not limited by a key's model list, so these rules are what
keep a team to its own models.)

## 4. The install carries the address

The rule holds when the address comes with the tool. Install each tool with these settings, from the company's software
catalogue or a ready-made development machine.

**Codex CLI**, `~/.codex/config.toml`:

```toml
model = "eng-code"                  # a team model, or one of its tool_models names
model_provider = "door"
web_search = "disabled"             # the provider's web search acts outside the network: the door refuses it

[model_providers.door]
name = "Developers' door"
base_url = "https://dev.llm.internal.example.com/v1"
env_key = "LLM_KEY"
wire_api = "responses"
```

**Gemini CLI**, environment and `~/.gemini/settings.json`:

```bash
export GOOGLE_GEMINI_BASE_URL=https://dev.llm.internal.example.com
```
```json
{"security": {"auth": {"selectedType": "gemini-api-key"}}, "telemetry": {"enabled": false}}
```

**The key, without typing it**, at the start of a session:

```bash
pip install onedoorai
export LLM_KEY=$(onedoorai key --project eng-project)    # Codex
export GEMINI_API_KEY=$LLM_KEY                            # Gemini CLI
```

### The key through the key desk

When your platform team runs the key desk ([KEY-STORE](KEY-STORE.md#the-key-desk-116)), sign in with your company account
instead; nothing needs a Google account:

```bash
pip install "onedoorai[login]"                     # keyring: Windows Credential Manager, macOS Keychain, Secret Service
onedoorai login --settings login.json              # the settings file your platform team gives you
onedoorai run -- codex                             # the tool gets LLM_KEY (and OPENAI_API_KEY) in its environment only
```

To install with every dependency pinned by hash (the release's `requirements/cli.txt`):
`pip install --require-hashes -r requirements/cli.txt && pip install --no-deps onedoorai==1.1.6`.

`login.json` holds the key desk's address and your provider's details:
`{"desk": "https://keydesk.llm.internal.example.com", "issuer": "https://idp.example.com/realms/acme", "client_id": "onedoorai-cli"}`
(Entra ID adds `"scope": "api://.../.default"`, Auth0 `"audience"`). `login` signs you in through the browser
(authorisation code with PKCE, back to 127.0.0.1 only), stores the key in your keychain, or in a file only you can read
where there is none, and never prints it. In more than one team, add `--team`. Your key lasts a few days (7 unless your
platform team set otherwise); run `onedoorai login` again when it stops working.

`--device` signs in on a machine with no browser, by a code entered on another device. It works only when the settings
say `"device_flow": true`: device codes can be phished, so many organisations turn it off. Prefer the browser.

With the trial's private certificate authority, add its certificate (`terraform output -raw ca_pem`) to the machine's trust
store, or point `NODE_EXTRA_CA_CERTS` (Gemini CLI) at it.

## 5. People see their own spend

```bash
onedoorai spend --door https://dev.llm.internal.example.com --project eng-project
# eng.ann-lee: spent 1.2040 USD of 5.00 a day; resets 2026-11-25T00:00:00+00:00
```

The door answers only about the key that asks. Team leads and finance use the `usage_by_person_month` view (docs/reports).

## What is checked, and what is not

| | Apps' door | Developers' door |
|---|---|---|
| Questions | every message, read whole by Model Armor | the same, including the Responses API's input and instructions and the Gemini API's contents and system instruction |
| Answers | held, and checked whole | not held: words arrive as they come |
| Pictures, files, provider tools | refused | refused |
| Model Armor's basic sensitive-data list | on | on: it includes Google Cloud credentials and keys found in code |
