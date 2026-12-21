"""Optional native OmniNode APR backend over the typed local SQLite store."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from omnibase_infra.models.dispatch.model_system_clock import SYSTEM_CLOCK
from pydantic import SecretStr

from omnimarket.models.agent_performance_review.model_agent_performance_review_form import (
    ModelAgentPerformanceReviewFormFacts,
    ModelAgentPerformanceReviewFormOverlay,
    ModelAgentPerformanceReviewStoreOverlay,
)
from omnimarket.models.agent_performance_review.model_agent_performance_review_records import (
    ModelAgentPerformanceReviewTask,
)
from omnimarket.models.agent_performance_review.model_agent_performance_review_requests import (
    ModelAgentPerformanceReviewFinishRequest,
    ModelAgentPerformanceReviewStartRequest,
)
from omnimarket.models.agent_performance_review.model_agent_performance_review_review import (
    ModelAgentPerformanceReviewSkip,
    ModelAgentPerformanceReviewSubmission,
)
from omnimarket.models.agent_performance_review.model_agent_performance_review_store_entry import (
    ModelAgentPerformanceReviewStoreCardRequest,
    ModelAgentPerformanceReviewStoreFinishTaskRequest,
    ModelAgentPerformanceReviewStoreRequest,
    ModelAgentPerformanceReviewStoreReviewTokenRequest,
    ModelAgentPerformanceReviewStoreSaveReviewRequest,
    ModelAgentPerformanceReviewStoreStartTaskRequest,
)
from omnimarket.nodes.node_agent_performance_review_form_effect.cli import (
    export_reviews,
)
from omnimarket.nodes.node_agent_performance_review_form_effect.runtime_agent_performance_review_local import (
    LocalStore,
    Settings,
)


def native_directory() -> Path:
    base = Path(os.environ.get("APR_INLINE_HOME") or Path.home() / ".apr-inline").expanduser()
    directory = base / "native"
    if not base.is_absolute() or ".." in base.parts or base.is_symlink() or directory.is_symlink():
        raise ValueError("Invalid APR home")
    return directory


class Native:
    """Drive start, finish, card reads, and saves through the native store.

    The form service is never started; the form settings only satisfy the
    native ``Settings`` model. Review tokens stay inside this object.
    """

    def __init__(self, directory: Path) -> None:
        directory = Path(directory).expanduser().absolute()
        self._store = LocalStore(
            Settings(
                store=ModelAgentPerformanceReviewStoreOverlay(
                    data_dir=directory, sqlite_busy_timeout_ms=3000
                ),
                form=ModelAgentPerformanceReviewFormOverlay(
                    bind_host="127.0.0.1",
                    port=1,
                    startup_timeout_s=1.0,
                    probe_timeout_s=1.0,
                    read_timeout_s=1.0,
                    max_body_bytes=65536,
                ),
                facts=ModelAgentPerformanceReviewFormFacts(
                    process_stamp_argv=("ps",), review_path_prefix="/review/"
                ),
            )
        )

    @classmethod
    def from_store(cls, store: LocalStore) -> Native:
        """Integration entry point for a host that already owns the APR store."""
        adapter = cls.__new__(cls)
        adapter._store = store
        return adapter

    def _call(self, body: Any) -> Any:
        return self._store.handle(ModelAgentPerformanceReviewStoreRequest(body=body)).body

    def _token(self, task_id: str) -> SecretStr:
        return self._call(
            ModelAgentPerformanceReviewStoreReviewTokenRequest(task_id=task_id)
        ).token

    def _card(self, task: ModelAgentPerformanceReviewTask) -> dict[str, Any]:
        card = self._call(
            ModelAgentPerformanceReviewStoreCardRequest(token=self._token(task.task_id))
        ).card
        source = card if card is not None else task
        return {"task_id": task.task_id} | source.model_dump(
            mode="json", include=_CARD_FIELDS
        )

    def start(self, args: dict[str, Any]) -> dict[str, Any]:
        request = ModelAgentPerformanceReviewStartRequest.model_validate(args)
        task = self._call(
            ModelAgentPerformanceReviewStoreStartTaskRequest(
                request=request, now=SYSTEM_CLOCK.now()
            )
        ).task
        return self._card(task)

    def finish(self, args: dict[str, Any]) -> dict[str, Any]:
        request = ModelAgentPerformanceReviewFinishRequest.model_validate(args)
        task = self._call(
            ModelAgentPerformanceReviewStoreFinishTaskRequest(
                request=request, now=SYSTEM_CLOCK.now()
            )
        ).task
        return self._card(task)

    def get(self, task_id: str) -> dict[str, Any]:
        token = self._token(task_id)
        card = self._call(ModelAgentPerformanceReviewStoreCardRequest(token=token)).card
        if card is None:
            raise LookupError("Unknown review task")
        return {"task_id": task_id} | card.model_dump(mode="json")

    def submit(self, task_id: str, submission: dict[str, Any]) -> dict[str, Any]:
        answer: ModelAgentPerformanceReviewSubmission | ModelAgentPerformanceReviewSkip
        if "skip" in submission:
            answer = ModelAgentPerformanceReviewSkip.model_validate(submission)
        else:
            answer = ModelAgentPerformanceReviewSubmission.model_validate(submission)
        task = self._call(
            ModelAgentPerformanceReviewStoreSaveReviewRequest(
                token=self._token(task_id), submission=answer, now=SYSTEM_CLOCK.now()
            )
        ).task
        return self._card(task)

    def export(self, out: Path) -> Path:
        """Write the native JSONL export to a new owner-only file."""
        export_reviews(self._store, out=Path(out))
        return Path(out)


_CARD_FIELDS = {
    "status",
    "revision",
    "result",
    "run_details",
    "review",
    "title",
    "goal",
    "success_criteria",
}
