from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from models.social import COMMENT_MAX_LENGTH
from schemas.preset import (
    AuthorSchema,
    ParameterValue,
    validate_parameters,
)

NotificationType = Literal[
    "comment",
    "reply",
    "proposal",
    "friend_request",
    "friend_accepted",
    "share",
    "rating",
]

CommentBody = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=COMMENT_MAX_LENGTH
    ),
]


# ---------------------------------------------------------------------------
# Amis (F25) / partage (F26)
# ---------------------------------------------------------------------------
class FriendRequestCreateSchema(BaseModel):
    username: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)
    ] = Field(examples=["bobby"])


class FriendSchema(AuthorSchema):
    since: datetime


class FriendRequestSchema(BaseModel):
    id: int
    user: AuthorSchema  # l'autre personne (expéditeur ou destinataire)
    created_at: datetime


class FriendRequestsSchema(BaseModel):
    incoming: list[FriendRequestSchema]
    outgoing: list[FriendRequestSchema]


class FriendRequestResultSchema(BaseModel):
    """`accepted` : la demande croisée existait, vous êtes maintenant amis."""

    status: Literal["pending", "accepted"]
    request: FriendRequestSchema | None = None
    friend: FriendSchema | None = None


class ShareCreateSchema(BaseModel):
    user_ids: list[int] = Field(min_length=1, max_length=100, examples=[[4, 7]])


class ShareSchema(AuthorSchema):
    shared_at: datetime


# ---------------------------------------------------------------------------
# Notes (F29)
# ---------------------------------------------------------------------------
class RatingCreateSchema(BaseModel):
    stars: int = Field(ge=1, le=5, examples=[4])


class RatingResultSchema(BaseModel):
    my_rating: int | None
    rating_avg: float | None
    rating_count: int


# ---------------------------------------------------------------------------
# Commentaires, propositions, versions (F30-F33)
# ---------------------------------------------------------------------------
class ProposalCreateSchema(BaseModel):
    """Preset modifié joint à un commentaire."""

    parameters: dict[str, ParameterValue]

    @field_validator("parameters")
    @classmethod
    def check_parameters(cls, value):
        return validate_parameters(value)


class CommentCreateSchema(BaseModel):
    body: CommentBody = Field(examples=["Super son ! Essaie avec moins de reverb."])
    # Id du commentaire auquel on répond (réponse à une réponse = même fil)
    parent_id: int | None = None
    proposal: ProposalCreateSchema | None = None

    @model_validator(mode="after")
    def check_proposal(self):
        if self.proposal is not None and self.parent_id is not None:
            raise ValueError("A proposal can only be attached to a top-level comment")
        return self


class CommentUpdateSchema(BaseModel):
    body: CommentBody


class ParameterDiffSchema(BaseModel):
    """old / new à None : paramètre absent d'un des deux presets."""

    name: str
    old: float | None
    new: float | None


class ProposalSchema(BaseModel):
    parameters: dict[str, float]
    changes: list[ParameterDiffSchema]


class CommentSchema(BaseModel):
    id: int
    preset_id: int
    parent_id: int | None
    # None si le commentaire a été supprimé (« Comment deleted »)
    author: AuthorSchema | None
    body: str | None
    is_deleted: bool
    is_edited: bool
    created_at: datetime
    edited_at: datetime | None = None
    proposal: ProposalSchema | None = None
    can_edit: bool = False
    can_delete: bool = False
    replies: list["CommentSchema"] = []


class CommentPageSchema(BaseModel):
    items: list[CommentSchema]
    total: int
    page: int
    page_size: int


# ---------------------------------------------------------------------------
# Notifications (F34)
# ---------------------------------------------------------------------------
class NotificationPresetSchema(BaseModel):
    id: int
    name: str


class NotificationSchema(BaseModel):
    id: int
    type: NotificationType
    actor: AuthorSchema | None
    preset: NotificationPresetSchema | None = None
    comment_id: int | None = None
    is_read: bool
    created_at: datetime


class NotificationPageSchema(BaseModel):
    items: list[NotificationSchema]
    total: int
    unread_count: int
    page: int
    page_size: int


class UnreadCountSchema(BaseModel):
    unread_count: int


class NotificationPreferencesSchema(BaseModel):
    comment: bool = True
    reply: bool = True
    proposal: bool = True
    friend_request: bool = True
    friend_accepted: bool = True
    share: bool = True
    rating: bool = True


class NotificationPreferencesUpdateSchema(BaseModel):
    comment: bool | None = None
    reply: bool | None = None
    proposal: bool | None = None
    friend_request: bool | None = None
    friend_accepted: bool | None = None
    share: bool | None = None
    rating: bool | None = None

    @model_validator(mode="after")
    def check_content(self):
        if not any(v is not None for v in self.model_dump().values()):
            raise ValueError("Provide at least one preference")
        return self
