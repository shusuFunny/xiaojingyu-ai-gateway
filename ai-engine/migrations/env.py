import asyncio
from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from gateway.config import Settings
from gateway.schema import metadata


def configure(conn):
    def owned(obj, name, kind, reflected, compare_to):
        return kind != "table" or name in metadata.tables

    context.configure(
        connection=conn,
        target_metadata=metadata,
        include_object=owned,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def main():
    engine = create_async_engine(Settings.load().database, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            await conn.run_sync(configure)
    finally:
        await engine.dispose()


asyncio.run(main())
