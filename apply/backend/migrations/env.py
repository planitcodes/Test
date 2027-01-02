from alembic import context

from apply_app.db import engine
from apply_app.models import Base

with engine().connect() as connection:
    context.configure(
        connection=connection, target_metadata=Base.metadata, render_as_batch=True, user_module_prefix="models."
    )
    with context.begin_transaction():
        context.run_migrations()
