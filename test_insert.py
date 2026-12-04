import psycopg2

try:
    conn = psycopg2.connect(
        host="localhost",
        database="vehicle_analytics",
        user="postgres",
        password="YOUR_POSTGRES_PASSWORD",
        port="5432"
    )

    cursor = conn.cursor()

    query = """
        INSERT INTO vehicles
        (vehicle_id, vehicle_type, vehicle_color, direction)
        VALUES (%s, %s, %s, %s)
    """

    values = (1, "Car", "White", "IN")

    cursor.execute(query, values)
    conn.commit()

    print("Vehicle inserted successfully!")

    cursor.close()
    conn.close()

except Exception as e:
    print("Error:", e)