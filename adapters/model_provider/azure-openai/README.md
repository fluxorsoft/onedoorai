# azure-openai (model provider)

Azure OpenAI, the model provider of the Azure edition. LiteLLM calls a model as `azure/<deployment>` at the Azure OpenAI
resource of the row's region, with the door's own managed identity (LiteLLM's `enable_azure_ad_token_refresh` and
`AZURE_CLIENT_ID`): no API key anywhere, in a row, in settings or in a file.

- Code: `onedoorai.adapters.model_provider.azure_openai:AzureOpenAI`, registered as `azure-openai` in the
  `onedoorai.model_provider` entry-point group. A catalogue model says `provider: azure-openai`.
- The catalogue's name for a model is the deployment's name unless the entry gives `deployment`; `api_version` defaults
  to `2024-10-21`. A location is an Azure region (`swedencentral`); one row per location, in failover order.
- The platform says which Azure OpenAI resource serves each region (`AZURE_OPENAI_ENDPOINTS`, from the Azure platform
  module's `azure_openai_endpoints`); a location with no resource is refused.
- Prices from the catalogue (`price`, USD per million tokens); without one, LiteLLM's price list.
- The door's identity has Cognitive Services OpenAI User on the resources only; calls go through a private endpoint,
  never the internet (local key sign-in is turned off on the resource).
- Conformance tests: `tests/test_azure_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
