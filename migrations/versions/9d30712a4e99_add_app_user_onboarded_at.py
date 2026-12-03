"""add app.user.onboarded_at with backfill (NEU-2618)

IO-7 and IO-9 of the Imports & Onboarding spec: `app.user.onboarded_at`, NULL until the account
reaches the last onboarding step, and in the same revision every account with a live grant is
marked as already onboarded. Those accounts had their chance at onboarding under the old rule,
so they are not sent through it again. Every other row stays NULL, including accounts whose
grant has lapsed: they are sent to `/welcome` at their first sign-in after a new grant.

The WHERE is a frozen copy of `entitlements.entitled_user_clause()`, written out because a
migration must not change when the app's rule does. `now()` in both the WHERE and the SET is one
instant within the transaction, so the backfill marks exactly the rows entitled when it ran.

The downgrade drops the column and with it every mark, backfilled or earned.

Revision ID: 9d30712a4e99
Revises: 8c1f8a6e55b3
Create Date: 2026-12-02 18:50:37.294398+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "9d30712a4e99"
down_revision = "8c1f8a6e55b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column("onboarded_at", sa.DateTime(timezone=True), nullable=True),
        schema="app",
    )
    op.execute('UPDATE app."user" SET onboarded_at = now() WHERE entitled_until > now()')


def downgrade() -> None:
    op.drop_column("user", "onboarded_at", schema="app")
