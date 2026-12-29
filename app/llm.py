"""Model adapter. The specialists are rules-based by design (auditable); the model only writes the
supervisor's summary sentence. OfflineModel is deterministic. BedrockModel calls Bedrock Converse
when CLAIMS_MODEL_PROVIDER=bedrock. Not used in tests.
"""

from __future__ import annotations

from typing import Protocol

from app.config import Settings


class SummaryModel(Protocol):
    name: str

    def summarise(self, facts: list[str]) -> str: ...


class OfflineModel:
    name = "offline-template-v1"

    def summarise(self, facts: list[str]) -> str:
        return "Intake summary: " + "; ".join(facts) + "."


class BedrockModel:
    """Summarises the facts with a Bedrock model. Needs AWS credentials; not used in tests."""

    name = "bedrock"

    def __init__(self, settings: Settings) -> None:
        import boto3

        self._client = boto3.client("bedrock-runtime", region_name=settings.aws_region)
        self._model_id = settings.bedrock_model_id

    def summarise(self, facts: list[str]) -> str:
        prompt = ("Write one neutral sentence summarising these intake facts for a claims adjuster. "
                  "Do not recommend approval or denial.\n- " + "\n- ".join(facts))
        resp = self._client.converse(modelId=self._model_id, messages=[{"role": "user", "content": [{"text": prompt}]}],
                                     inferenceConfig={"maxTokens": 120, "temperature": 0})
        return resp["output"]["message"]["content"][0]["text"].strip()


def build_model(settings: Settings) -> SummaryModel:
    return BedrockModel(settings) if settings.model_provider == "bedrock" else OfflineModel()
