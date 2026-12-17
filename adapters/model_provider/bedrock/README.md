# bedrock (model provider)

Amazon Bedrock, the model provider of the AWS edition. LiteLLM calls a model as `bedrock/converse/<model>` in the region
of the row (`aws_region_name`), with the door's own ECS task role: no API key anywhere, in a row, in settings or in a file.

- Code: `onedoorai.adapters.model_provider.bedrock:Bedrock`, registered as `bedrock` in the `onedoorai.model_provider`
  entry-point group. A catalogue model says `provider: bedrock`.
- `model` is a Bedrock model id or an inference profile (`eu.amazon.nova-micro-v1:0`: Bedrock routes the call to a region
  of that geography). A location is the AWS region the door calls (`eu-north-1`); one row per location, in failover order.
- Prices from the catalogue (`price`, USD per million tokens); without one, LiteLLM's price list.
- The door's task role may invoke only the models and profiles in the catalogue (the AWS platform module writes that
  policy); calls go through the `bedrock-runtime` VPC endpoint, never the internet.
- Conformance tests: `tests/test_providers.py` and `tests/test_aws_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
