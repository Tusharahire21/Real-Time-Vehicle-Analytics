import psycopg2

try:
    conn = psycopg2.connect(
        host="localhost",
        database="vehicle_analytics",
        user="postgres",
        password="YOUR_POSTGRES_PASSWORD",
        port="5432"
    )

    print("PostgreSQL Connected Successfully!")

    cursor = conn.cursor()
    cursor.execute("SELECT * FROM vehicles;")

    print("Vehicles table is ready!")

    cursor.close()
    conn.close()

except Exception as e:
    print("Database Connection Failed:", e)