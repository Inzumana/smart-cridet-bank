import sqlite3

conn = sqlite3.connect("database.db")
cur = conn.cursor()

identifier = input("Enter the user's email or name to promote to admin: ").strip()

cur.execute(
    "UPDATE users SET role='admin' WHERE email=? OR name=?",
    (identifier, identifier),
)
conn.commit()

if cur.rowcount > 0:
    print("User promoted to admin successfully!")
else:
    print("User not found. Use a valid email or name.")

conn.close()
