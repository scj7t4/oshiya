"""Typed model of the supported subset of devcontainer.json."""

from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator


def _coerce_options(value: Any) -> Any:
    """Normalise option values like the devcontainer CLI: numbers become text.

    Real booleans and strings are kept; ``null``, lists and objects are rejected with
    the option name. Non-dict input is left for pydantic to report.
    """
    if not isinstance(value, dict):
        return value
    result: dict[Any, Any] = {}
    for key, item in value.items():
        if isinstance(item, bool | str):
            result[key] = item
        elif isinstance(item, int):
            result[key] = str(item)
        elif isinstance(item, float):
            result[key] = str(int(item)) if item.is_integer() else str(item)
        else:
            raise ValueError(
                f"option {key!r} must be a string, boolean or number, got {type(item).__name__}"
            )
    return result


# Feature options are typed "string" or "boolean" in devcontainer-feature.json; JSON
# numbers are accepted and stringified.
type FeatureOptions = Annotated[dict[str, str | bool], BeforeValidator(_coerce_options)]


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
    # The user features install for (_REMOTE_USER) and the one the container runs as
    # (_CONTAINER_USER). Unset: taken from the base image, then root; see build/image.py.
    remote_user: str | None = Field(default=None, alias="remoteUser")
    container_user: str | None = Field(default=None, alias="containerUser")

    @field_validator("features", mode="before")
    @classmethod
    def _reject_string_features(cls, value: Any) -> Any:
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, str):
                    raise ValueError(
                        f"feature {key!r}: a string value is a deprecated form and is not "
                        f'supported; use an options object instead, e.g. {{"version": {item!r}}}'
                    )
        return value
