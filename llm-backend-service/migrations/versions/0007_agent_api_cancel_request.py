"""为 Agent API 增加持久化取消请求时间。"""

from alembic import op
import sqlalchemy as sa

revision = "0007_agent_api"
down_revision = "0006_agent_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_task",
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("agent_task", "cancel_requested_at")
