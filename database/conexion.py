"""Creación segura de conexiones SQLAlchemy para motores soportados."""
from __future__ import annotations

from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Engine

PUERTOS = {
    "PostgreSQL": 5432,
    "SQL Server": 1433,
    "MySQL": 3306,
    "Oracle": 1521,
}

DRIVERS = {
    "PostgreSQL": "postgresql+psycopg",
    "SQL Server": "mssql+pyodbc",
    "MySQL": "mysql+pymysql",
    "Oracle": "oracle+oracledb",
}


def crear_engine(motor: str, host: str, puerto: int | str, base: str,
                 usuario: str, clave: str, extra: str = "", *, pool_size: int = 5,
                 max_overflow: int = 10, pool_timeout: int = 30) -> Engine:
    """Construye un Engine sin concatenar credenciales manualmente."""
    if motor not in DRIVERS:
        raise ValueError("Motor de base de datos no soportado.")
    if not all(str(x).strip() for x in (host, puerto, base, usuario)):
        raise ValueError("Completa servidor, puerto, base de datos y usuario.")
    driver = DRIVERS[motor]
    query = {}
    if motor == "SQL Server":
        # Requiere que el ODBC Driver indicado esté instalado en el servidor.
        query["driver"] = extra.strip() or "ODBC Driver 18 for SQL Server"
        query["TrustServerCertificate"] = "yes"
    elif motor == "Oracle" and extra.strip():
        # En Oracle, extra permite indicar un service name si no se usa SID.
        query["service_name"] = extra.strip()
    database = None if motor == "Oracle" and extra.strip() else base
    url = URL.create(
        drivername=driver,
        username=usuario,
        password=clave,
        host=host,
        port=int(puerto),
        database=database,
        query=query,
    )
    try:
        return create_engine(
            url,
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=pool_timeout,
            connect_args={"connect_timeout": 10} if motor == "PostgreSQL" else {},
        )
    except ModuleNotFoundError as exc:
        controladores = {
            "PostgreSQL": "psycopg",
            "SQL Server": "pyodbc",
            "MySQL": "pymysql",
            "Oracle": "oracledb",
        }
        raise RuntimeError(
            f"Falta el controlador {controladores[motor]}. Instala las dependencias con: pip install -r requirements.txt"
        ) from exc


def probar_engine(engine: Engine) -> str:
    """Abre una conexión y ejecuta una consulta inocua."""
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return "Conexión establecida correctamente."
