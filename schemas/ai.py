from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from schemas.common import PROMPT_MAX_LENGTH


class GeneratePatchRequest(BaseModel):
    prompt: str = Field(
        ...,
        min_length=1,
        max_length=PROMPT_MAX_LENGTH,
        examples=["Warm analog bass with soft attack"],
    )

    # Id du modèle tel que renvoyé par GET /ai/models (ex: "charter_v1").
    # Absent ou "latest" = dernier modèle déployé.
    model_name: str | None = Field(default=None, examples=["charter_v1"])

    # Ancien champ, gardé pour ne pas casser les plugins déjà déployés.
    # Le serveur IA l'ignore si model_name est fourni.
    model_id: int | str | None = Field(default=None, examples=[None])

    # harmonia_v2 only: 0 (or absent) returns the best preset, other values alternatives.
    variation: int | None = Field(None, ge=0, examples=[0])

    # Gain de sortie actuel du plugin : pas envoyé à l'IA, seulement
    # enregistré dans l'historique (paramètre "output_gain").
    output_gain: float | None = Field(default=None, examples=[0.8])


class PresetMetadataSchema(BaseModel):
    name: str
    generated_by: str | None = None
    model_version: str | None = None
    model_hash: str | None = None
    charter_version: str | None = None


class HistoryEntryRefSchema(BaseModel):
    """Entrée d'historique créée par la génération (sans les paramètres :
    le client les a déjà dans `parameters` du preset)."""

    id: int
    name: str
    type: Literal["generate", "refine"]
    # Modèle IA demandé pour cette génération (None si le client n'en a pas
    # choisi : le serveur IA a alors utilisé son modèle par défaut).
    model_id: str | None = None
    model_name: str | None = None
    # Prompt d'origine, pour le remettre dans la barre au rechargement
    prompt: str | None = None
    created_at: datetime
    last_used_at: datetime


class PresetCharterSchema(BaseModel):
    """Format charter renvoyé tel quel au VST (consommé par PresetLoader)."""

    metadata: PresetMetadataSchema
    parameters: dict[str, float]
    values: list[float] | None = None
    charter: list[dict[str, Any]] | None = None
    # Rempli par le backend après l'enregistrement dans l'historique.
    # None si l'enregistrement a échoué (le plugin se resynchronise alors).
    history_entry: HistoryEntryRefSchema | None = None


class CurrentPresetSchema(BaseModel):
    """Preset courant envoyé par le plugin (seul `parameters` est utilisé)."""

    metadata: dict[str, Any] = Field(default_factory=dict)
    parameters: dict[str, float]


class RefinePresetRequest(BaseModel):
    prompt: str = Field(
        ...,
        min_length=1,
        max_length=PROMPT_MAX_LENGTH,
        examples=["Make it brighter"],
    )

    current_preset: CurrentPresetSchema

    locked_params: list[str] = Field(default_factory=list, examples=[["lfo_to_pitch"]])

    model_name: str | None = Field(default=None, examples=["charter_v1"])

    model_id: int | str | None = Field(default=None, examples=[None])


class AIModelSchema(BaseModel):
    id: str
    name: str
    is_latest: bool = False
    model_version: str = "unknown"
    model_hash: str = "unknown"


class AIModelListSchema(BaseModel):
    count: int
    models: list[AIModelSchema]
