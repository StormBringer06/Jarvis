"""Shared host records, independent of routing and tool implementations."""
from dataclasses import dataclass, field
from uuid import uuid4
from langchain_core.messages import ToolMessage


@dataclass
class Receipt:
    call_id: str
    name: str
    effect: str
    status: str
    content: str
    artifact: dict = field(default_factory=dict)
    arguments: dict = field(default_factory=dict)

    def message(self):
        return ToolMessage(content=self.content, name=self.name, tool_call_id=self.call_id,
                           status="success" if self.status == "succeeded" else "error",
                           artifact=self.artifact)


@dataclass(frozen=True)
class EditReview:
    proposal_id: str
    project_id: int
    session_id: str | None
    root: str
    relative_path: str
    operation: str
    before_sha256: str
    after_sha256: str
    checks: tuple[str, ...]
    expires_at: str
    text: str
    token: str = field(repr=False)

    def as_cli_text(self):
        return self.text + f"\nApproval token: {self.token}"


@dataclass(frozen=True)
class ModelDiagnostic:
    stage: str
    outcome: str
    selected_tool: str | None = None
    generation_outcome: str | None = None
    duration_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    error_type: str | None = None
    retry: bool = False
    estimated_input_tokens: int | None = None
    context_shortened: bool = False


@dataclass
class TaskResult:
    capability: str
    status: str
    verification: str
    text: str
    receipts: list[Receipt] = field(default_factory=list)
    run_id: str = field(default_factory=lambda: str(uuid4()))
    model_calls: int = 0
    tool_calls: int = 0
    reviews: list[EditReview] = field(default_factory=list, repr=False)
    diagnostics: list[ModelDiagnostic] = field(default_factory=list)
    plan: dict = field(default_factory=dict)
