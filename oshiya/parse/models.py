"""Typed model of the supported subset of devcontainer.json."""

from pydantic import BaseModel, ConfigDict, Field

# Feature options are typed "string" or "boolean" in devcontainer-feature.json.
type FeatureOptions = dict[str, str | bool]


class DevContainerConfig(BaseModel):
    """The top-level keys of devcontainer.json that oshiya supports.

    Any other top-level key is rejected (``extra="forbid"``), so the user knows the
    image would not match what the devcontainer CLI produces.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    image: str
    features: dict[str, FeatureOptions] = Field(default_factory=dict)
    override_feature_install_order: list[str] | None = Field(
        default=None, alias="overrideFeatureInstallOrder"
    )
