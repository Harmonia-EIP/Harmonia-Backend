from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

HEX_COLOR_PATTERN = r"^#[0-9A-Fa-f]{6}$"

# Info-bulles : tout, paramètres audio seuls, header / interface seuls, aucune
TooltipMode = Literal["all", "audio", "header", "none"]


class PaletteColorSchema(BaseModel):
    id: int = Field(ge=1, le=3, examples=[2])
    color: str = Field(pattern=HEX_COLOR_PATTERN, examples=["#CBA6F7"])


class UpdatePaletteSchema(BaseModel):
    """Réglages du compte partagés avec le plugin. Tout est optionnel, mais
    il faut au moins un champ."""

    colors: list[PaletteColorSchema] | None = Field(
        default=None, examples=[[{"id": 2, "color": "#CBA6F7"}]]
    )
    last_color_id: int | None = Field(default=None, ge=1, le=3, examples=[2])
    tooltip_mode: TooltipMode | None = Field(default=None, examples=["audio"])

    @model_validator(mode="after")
    def check_content(self):
        if (
            self.colors is None
            and self.last_color_id is None
            and self.tooltip_mode is None
        ):
            raise ValueError("Provide 'colors', 'last_color_id' or 'tooltip_mode'")
        if self.colors:
            ids = [c.id for c in self.colors]
            if len(ids) != len(set(ids)):
                raise ValueError("Duplicate color id")
        return self


class UserParamsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    palette: list[PaletteColorSchema]
    last_color_id: int
    tooltip_mode: TooltipMode = "all"
