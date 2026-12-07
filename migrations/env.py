from alembic import context

from app.config import Settings
from app.storage import Base, Store


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    migrate(connection)
else:
    store = Store(Settings().database_url)
    try:
        with store.engine.connect() as connection:
            migrate(connection)
    finally:
        store.engine.dispose()
