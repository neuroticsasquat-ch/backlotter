"""delete set_password tokens (NEU-3479)

A purchase no longer makes an account (FT-14), so nothing issues a set-password token and the
route that spent one is gone. One left behind could not be spent: this removes rows that mean
nothing. `app.email_token.purpose` has no CHECK, so there is no constraint to narrow.

The downgrade is empty. The tokens are credentials, and the older image works without them: an
owner who held one uses "forgot password".

Revision ID: 3479e6b2d4a8
Revises: 3472a1c5e9d3
Create Date: 2027-01-01 21:00:00.000000+00:00

"""

from alembic import op

revision = "3479e6b2d4a8"
down_revision = "3472a1c5e9d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DELETE FROM app.email_token WHERE purpose = 'set_password'")


def downgrade() -> None:
    pass
