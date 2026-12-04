from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from models.preset import (
    LIBRARY_MAX_ITEMS,
    MAX_TAGS_PER_PRESET,
    PRESET_DESCRIPTION_MAX,
    PRESET_NAME_MAX,
)

Status = Literal["private", "shared", "published"]

MAX_PARAMETERS = 512
PARAMETER_NAME_MAX = 100

PresetName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=PRESET_NAME_MAX),
]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=PRESET_DESCRIPTION_MAX)
]
ParameterValue = Annotated[float, Field(allow_inf_nan=False)]


def _normalize_tags(tags: list[str] | None) -> list[str] | None:
    if tags is None:
        return None
    cleaned: list[str] = []
    for tag in tags:
        slug = tag.strip().lower()
        if slug and slug not in cleaned:
            cleaned.append(slug)
    if len(cleaned) > MAX_TAGS_PER_PRESET:
        raise ValueError(f"At most {MAX_TAGS_PER_PRESET} tags")
    return cleaned


def validate_parameters(value: dict[str, float]) -> dict[str, float]:
    if not value:
        raise ValueError("At least one parameter is required")
    if len(value) > MAX_PARAMETERS:
        raise ValueError(f"At most {MAX_PARAMETERS} parameters")
    for name in value:
        if not name or len(name) > PARAMETER_NAME_MAX:
            raise ValueError("Invalid parameter name")
    return value


def _empty_to_none(value: str | None) -> str | None:
    return value or None


# ---------------------------------------------------------------------------
# Entrées
# ---------------------------------------------------------------------------
class PresetCreateSchema(BaseModel):
    """POST /presets : bouton « Save » du plugin (F22)."""

    name: PresetName = Field(examples=["Warm Analog Pad"])
    parameters: dict[str, ParameterValue] = Field(
        examples=[{"filter_cutoff": 0.24, "reverb_mix": 0.57, "output_gain": 0.8}]
    )
    description: Description | None = Field(default=None)
    tags: list[str] = Field(default_factory=list, examples=[["pad", "warm"]])
    # Preset d'origine quand on sauvegarde un remix
    remixed_from_id: int | None = Field(default=None, examples=[None])
    # Modèle IA qui a généré le son (comme l'historique) ; absent si inconnu
    model_id: str | None = Field(default=None, max_length=100, examples=["latest"])
    model_name: str | None = Field(
        default=None, max_length=200, examples=["Harmonia v3"]
    )

    @field_validator("model_id", "model_name")
    @classmethod
    def check_model(cls, value):
        return _empty_to_none(value.strip() if value else value)

    @field_validator("parameters")
    @classmethod
    def check_parameters(cls, value: dict[str, float]):
        return validate_parameters(value)

    @field_validator("tags")
    @classmethod
    def check_tags(cls, value):
        return _normalize_tags(value)

    @field_validator("description")
    @classmethod
    def check_description(cls, value):
        return _empty_to_none(value)


class PresetUpdateSchema(BaseModel):
    """PATCH /presets/{id} : les paramètres sont figés, seuls ces champs
    peuvent changer (seuls les champs envoyés sont modifiés)."""

    name: PresetName | None = None
    description: Description | None = None
    tags: list[str] | None = None

    @field_validator("tags")
    @classmethod
    def check_tags(cls, value):
        return _normalize_tags(value)

    @field_validator("description")
    @classmethod
    def check_description(cls, value):
        return _empty_to_none(value)

    @model_validator(mode="after")
    def check_content(self):
        if not self.model_fields_set:
            raise ValueError("Provide at least one field")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("'name' cannot be null")
        if "tags" in self.model_fields_set and self.tags is None:
            raise ValueError("'tags' cannot be null")
        return self


class PresetStatusSchema(BaseModel):
    status: Status = Field(examples=["published"])


class LibraryAddSchema(BaseModel):
    preset_id: int = Field(examples=[12])


# ---------------------------------------------------------------------------
# Sorties
# ---------------------------------------------------------------------------
class TagSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    label: str


class AuthorSchema(BaseModel):
    id: int
    username: str | None
    avatar_url: str | None = None


class RemixRefSchema(BaseModel):
    id: int
    name: str
    author: AuthorSchema


class PresetSummarySchema(BaseModel):
    id: int
    name: str
    status: Status
    tags: list[str]
    author: AuthorSchema
    saves_count: int
    # Note moyenne (None si aucune note) et nombre de notes (F29)
    rating_avg: float | None = None
    rating_count: int = 0
    is_remix: bool
    # Original du remix, s'il existe encore et est visible ; None + is_remix
    # = « preset supprimé ou indisponible »
    remix_of: RemixRefSchema | None = None
    # Modèle IA qui a généré le son (None : inconnu)
    model_id: str | None = None
    model_name: str | None = None
    created_at: datetime
    published_at: datetime | None = None


class PresetDetailSchema(PresetSummarySchema):
    description: str | None = None
    parameters: dict[str, float]
    is_owner: bool
    in_library: bool
    # Ma note (None si je n'ai pas noté ou si je ne suis pas connecté)
    my_rating: int | None = None


class PresetPageSchema(BaseModel):
    items: list[PresetSummarySchema]
    total: int
    page: int
    page_size: int


class LibraryItemSchema(BaseModel):
    added_at: datetime
    preset: PresetDetailSchema


class LibrarySchema(BaseModel):
    count: int
    limit: int = LIBRARY_MAX_ITEMS
    items: list[LibraryItemSchema]
