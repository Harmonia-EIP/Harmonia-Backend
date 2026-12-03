import logging
import os

import requests
from sqlalchemy.orm import Session

from exceptions.custom_exceptions import (
    AiBadStatusException,
    AiInvalidJsonException,
    AiInvalidResponseException,
    AiNetworkException,
    NoUrlForAIConfiguredException,
)
from schemas.ai import AIModelListSchema, HistoryEntryRefSchema, PresetCharterSchema
from services.history_service import HistoryService

logger = logging.getLogger(__name__)

AI_URL = os.getenv("AI_URL")

GENERATE_PATH = "generate-preset"
REFINE_PATH = "refine-preset"
MODELS_PATH = "models"

# Gain de sortie du plugin : l'IA ne le gère pas encore. Le backend ne le lui
# envoie jamais et l'ajoute aux paramètres enregistrés dans l'historique, pour
# que le plugin le récupère en rechargeant une entrée.
OUTPUT_GAIN_PARAM = "output_gain"


def _build_ai_url(path: str) -> str:
    """Construit l'URL d'un endpoint IA à partir de AI_URL.

    Accepte une URL de base (http://host:5000) ou une URL qui se termine
    déjà par un des endpoints (http://host:5000/generate-preset).
    """
    if not AI_URL or not AI_URL.strip():
        raise NoUrlForAIConfiguredException()

    base = AI_URL.strip().rstrip("/")

    for known in (GENERATE_PATH, REFINE_PATH, MODELS_PATH):
        if base.endswith("/" + known):
            base = base[: -(len(known) + 1)]
            break

    return f"{base}/{path}"


class AiService:
    def __init__(self, db: Session):
        self.db = db
        self.history_service = HistoryService(db)

    def list_models(self) -> AIModelListSchema:
        """Récupère la liste des modèles disponibles auprès du serveur IA."""
        data = self._get_from_ai(_build_ai_url(MODELS_PATH))
        try:
            return AIModelListSchema(**data)
        except Exception as exc:
            logger.warning("Liste de modèles IA invalide : %s", exc)
            raise AiInvalidResponseException() from exc

    def generate_preset_from_prompt(
        self,
        prompt: str,
        model_id: int | str | None,
        model_name: str | None,
        user_id: int | None = None,
        variation: int | None = None,
        output_gain: float | None = None,
    ) -> PresetCharterSchema:
        """Génère un nouveau preset à partir d'un prompt. Seul le prompt (et
        le modèle) part à l'IA ; `output_gain` est seulement historisé."""

        data = self._post_to_ai(
            _build_ai_url(GENERATE_PATH),
            {
                "prompt": prompt,
                "model_id": model_id,
                "model_name": model_name,
                "variation": variation,
            },
        )
        preset = self._parse_preset(data)

        preset.history_entry = self._save_history(
            user_id,
            "generate",
            prompt,
            preset,
            model_id,
            model_name,
            output_gain=output_gain,
        )
        return preset

    def refine_preset_from_prompt(
        self,
        prompt: str,
        current_parameters: dict[str, float],
        locked_params: list[str],
        model_id: int | str | None,
        model_name: str | None,
        user_id: int | None = None,
    ) -> PresetCharterSchema:
        """Affine un preset existant. Les paramètres verrouillés sont forcés
        à leur valeur d'origine, quelle que soit la réponse de l'IA.

        `output_gain` est retiré de ce qui part à l'IA puis historisé."""

        output_gain = current_parameters.get(OUTPUT_GAIN_PARAM)
        ai_parameters = {
            k: v for k, v in current_parameters.items() if k != OUTPUT_GAIN_PARAM
        }
        ai_locked = [name for name in locked_params if name != OUTPUT_GAIN_PARAM]

        data = self._post_to_ai(
            _build_ai_url(REFINE_PATH),
            {
                "prompt": prompt,
                "parameters": ai_parameters,
                "locked_params": ai_locked,
                "model_id": model_id,
                "model_name": model_name,
            },
        )

        # Filet de sécurité côté backend : on restaure les valeurs verrouillées
        # avant la validation du schéma.
        returned = data.get("parameters") if isinstance(data, dict) else None
        if isinstance(returned, dict):
            returned.pop(OUTPUT_GAIN_PARAM, None)  # jamais décidé par l'IA
            for name in ai_locked:
                if name in ai_parameters:
                    returned[name] = ai_parameters[name]

        preset = self._parse_preset(data)

        preset.history_entry = self._save_history(
            user_id,
            "refine",
            prompt,
            preset,
            model_id,
            model_name,
            output_gain=output_gain,
        )
        return preset

    # ------------------------------------------------------------------
    def _save_history(
        self,
        user_id: int | None,
        type_: str,
        prompt: str,
        preset: PresetCharterSchema,
        model_id: int | str | None = None,
        model_name: str | None = None,
        output_gain: float | None = None,
    ) -> HistoryEntryRefSchema | None:
        """Enregistre le nom, les paramètres (+ output_gain s'il est fourni)
        et le modèle IA utilisé dans l'historique, et renvoie l'entrée créée.

        L'historique ne doit jamais faire échouer une génération réussie :
        en cas d'erreur on logue, on renvoie None et on continue.
        """
        if user_id is None:
            return None

        try:
            name = preset.metadata.name or prompt.strip()
            parameters = dict(preset.parameters)
            if output_gain is not None:
                parameters[OUTPUT_GAIN_PARAM] = output_gain
            entry = self.history_service.add(
                user_id,
                name,
                type_,
                parameters,
                model_id=model_id,
                model_name=model_name,
                prompt=prompt,
            )
            return HistoryEntryRefSchema(
                id=entry.id,
                name=entry.name,
                type=entry.type,
                model_id=entry.model_id,
                model_name=entry.model_name,
                prompt=entry.prompt,
                created_at=entry.created_at,
                last_used_at=entry.last_used_at,
            )
        except Exception:
            self.db.rollback()
            logger.exception("Impossible d'enregistrer l'historique")
            return None

    @staticmethod
    def _get_from_ai(url: str):
        try:
            response = requests.get(url, timeout=10)
        except requests.RequestException as exc:
            # Le détail (URL interne du serveur IA...) reste dans les logs.
            logger.warning("Appel IA impossible (%s) : %s", url, exc)
            raise AiNetworkException() from exc

        if not response.ok:
            raise AiBadStatusException(response.status_code)

        try:
            return response.json()
        except ValueError as exc:
            logger.warning("Réponse IA non JSON (%s) : %s", url, exc)
            raise AiInvalidJsonException() from exc

    @staticmethod
    def _post_to_ai(url: str, body: dict):
        # On n'envoie pas les champs vides (model_id / model_name absents).
        body = {k: v for k, v in body.items() if v is not None}
        try:
            response = requests.post(url, json=body, timeout=30)
        except requests.RequestException as exc:
            # Le détail (URL interne du serveur IA...) reste dans les logs.
            logger.warning("Appel IA impossible (%s) : %s", url, exc)
            raise AiNetworkException() from exc

        if not response.ok:
            raise AiBadStatusException(response.status_code)

        try:
            return response.json()
        except ValueError as exc:
            logger.warning("Réponse IA non JSON (%s) : %s", url, exc)
            raise AiInvalidJsonException() from exc

    @staticmethod
    def _parse_preset(data) -> PresetCharterSchema:
        if (
            not isinstance(data, dict)
            or "parameters" not in data
            or "metadata" not in data
        ):
            raise AiInvalidResponseException(
                "Invalid AI response: 'metadata' or 'parameters' is missing."
            )

        try:
            return PresetCharterSchema(**data)
        except Exception as exc:
            logger.warning("Preset IA invalide : %s", exc)
            raise AiInvalidResponseException() from exc
