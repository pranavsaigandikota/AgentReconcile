"""Initialize the dedicated RDS application role using a one-shot ECS container."""

import os

import psycopg
from psycopg import sql


def main():
    app_user = os.environ["AR_LIVE_DB_USER"]
    database = os.environ["AR_LIVE_DB_NAME"]
    password = os.environ["AR_LIVE_DB_PASSWORD"]
    with psycopg.connect(
        host=os.environ["AR_LIVE_DB_HOST"], dbname=database, user=os.environ["AR_DB_ADMIN_USER"],
        password=os.environ["AR_DB_ADMIN_PASSWORD"], sslmode="verify-full",
        sslrootcert="/app/rds-ca.pem", connect_timeout=10,
    ) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(28482, 41694)")
        present = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app_user,)).fetchone()
        role = sql.Identifier(app_user)
        if present:
            connection.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password)))
        else:
            connection.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password)))
        connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database), role))
        connection.execute(sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(role))


if __name__ == "__main__":
    main()
