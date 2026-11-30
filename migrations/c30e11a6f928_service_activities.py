"""Separate activities and materials without rewriting legacy service text."""
from alembic import op
import sqlalchemy as sa
revision = 'c30e11a6f928'
down_revision = 'b24a10f67c92'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('ecs_items', sa.Column('activities_json', sa.Text(), nullable=True))
    op.add_column('ecs_items', sa.Column('materials', sa.Text(), nullable=True))
    op.add_column('ecs_items', sa.Column('service_notes', sa.Text(), nullable=True))

def downgrade():
    with op.batch_alter_table('ecs_items') as batch:
        batch.drop_column('service_notes')
        batch.drop_column('materials')
        batch.drop_column('activities_json')
