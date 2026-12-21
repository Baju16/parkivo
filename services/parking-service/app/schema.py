from sqlalchemy import inspect, text

# Kolumny dodane po pierwszym wydaniu tabeli parking_lots. create_all() nie zmienia
# istniejących tabel, więc stara baza w wolumenie dostaje je przy starcie usługi.
LOT_COLUMNS = {
    "city": "VARCHAR(100)",
    "opening_hours": "VARCHAR(50)",
    "description": "VARCHAR(300)",
}


def upgrade_schema(engine) -> list[str]:
    """Dodaje brakujące kolumny; zwraca nazwy dodanych. Dane zostają bez zmian."""
    if "parking_lots" not in inspect(engine).get_table_names():
        return []
    existing = {column["name"] for column in inspect(engine).get_columns("parking_lots")}
    missing = [name for name in LOT_COLUMNS if name not in existing]
    with engine.begin() as connection:
        for name in missing:
            connection.execute(text(f"ALTER TABLE parking_lots ADD COLUMN {name} {LOT_COLUMNS[name]}"))
    return missing
