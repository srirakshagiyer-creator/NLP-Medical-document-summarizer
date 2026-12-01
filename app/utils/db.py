import mysql.connector
from mysql.connector import Error
from flask import current_app, g


def get_db_connection():
    """Return a request-scoped MySQL connection."""
    if "db" not in g or not g.db.is_connected():
        g.db = mysql.connector.connect(
            host=current_app.config.get("DB_HOST"),
            port=current_app.config.get("DB_PORT", 3306),
            database=current_app.config.get("DB_NAME"),
            user=current_app.config.get("DB_USER"),
            password=current_app.config.get("DB_PASSWORD"),
            connection_timeout=5,
        )
    return g.db


def close_db_connection(exception=None):
    """Close the request-scoped MySQL connection if open."""
    db = g.pop("db", None)
    if db is not None and db.is_connected():
        db.close()


def check_db_connection():
    """Verify MySQL connectivity and return (is_connected, details)."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT DATABASE(), VERSION()")
        row = cursor.fetchone()
        cursor.close()
        return True, {
            "database": row[0] if row else current_app.config.get("DB_NAME"),
            "mysql_version": row[1] if row else None,
        }
    except Error as exc:
        return False, {"error": str(exc)}
