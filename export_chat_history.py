"""
export_chat_history.py — corre EN PythonAnywhere (donde sí hay acceso a MySQL).
Exporta chat_history + conversations de los últimos 30 días a un CSV plano,
para que el dashboard local lo pueda consumir vía sync_csv.py.
"""
import csv
import sys
from datetime import datetime

sys.path.insert(0, "/home/facundol/deltix")

from tokens import mysql_password, mysql_database
import mysql.connector

OUT_PATH = "/home/facundol/deltix/chat_history_export.csv"

def main():
    db = mysql.connector.connect(
        host="facundol.mysql.pythonanywhere-services.com",
        user="facundol",
        password=mysql_password,
        database=mysql_database,
        use_pure=True,
        connection_timeout=30,
    )
    cur = db.cursor()
    cur.execute("""
        SELECT c.name AS user_id, ch.role, ch.content, ch.created_at
        FROM chat_history ch
        JOIN conversations c ON ch.conversation_id = c.id
        WHERE ch.created_at >= NOW() - INTERVAL 30 DAY
        ORDER BY ch.created_at ASC
    """)
    rows = cur.fetchall()
    with open(OUT_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["user_id", "role", "content", "created_at"])
        w.writerows(rows)
    print(f"EXPORTED {len(rows)} rows to {OUT_PATH}")
    cur.close()
    db.close()

if __name__ == "__main__":
    main()
