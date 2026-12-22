"""Who is asking, what they may see, and their own conversations."""

from datetime import datetime
from uuid import UUID

from abb_contracts.analytics import RecentQuestion
from abb_contracts.base import Contract


class FirebaseConfig(Contract):
    """What the browser needs to sign in with Firebase. Public by design, no secret."""

    api_key: str
    auth_domain: str
    project_id: str
    app_id: str


class ExportFile(Contract):
    """The current dataset export, for visitors who have no file to upload."""

    name: str
    bytes: int


class AppConfig(Contract):
    """Set per deployment. Without `auth` there are no accounts and everything is open."""

    auth: FirebaseConfig | None
    export: ExportFile | None


class Me(Contract):
    """The caller as the server sees them. `operator` may see every question and index a new
    export; without accounts, everyone may."""

    user_id: str | None
    operator: bool


class ClaimResult(Contract):
    """How many conversations moved from the guest to the account."""

    moved: int


class ConversationItem(Contract):
    """One of the caller's conversations; the title is its first question."""

    conversation_id: UUID
    dataset_id: UUID
    title: str
    last_asked_at: datetime
    questions: int


class ConversationList(Contract):
    conversations: list[ConversationItem]


class ConversationDetail(Contract):
    """A whole conversation, oldest question first."""

    conversation_id: UUID
    dataset_id: UUID
    messages: list[RecentQuestion]
