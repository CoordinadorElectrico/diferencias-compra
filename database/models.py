from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    String,
    Numeric,
    DateTime
)
from sqlalchemy.orm import declarative_base
from datetime import datetime

Base = declarative_base()

class Valorizado(Base):
    __tablename__ = "valorizado"

    id = Column(Integer, primary_key=True)
    nro_med = Column(Integer, nullable=True)
    nombre_barra = Column(String, nullable=False)
    pnudo = Column(String)
    clave = Column(String)
    nro_lt = Column(Integer)
    clave_lt = Column(String)
    cuarto_de_hora = Column(Integer)
    propietario = Column(String)
    descripcion = Column(String)
    medida_horaria = Column(Numeric(12, 4), nullable=True)
    tipo1 = Column(String)
    cmg_peso_kwh = Column(Numeric(12, 6))
    valorizado_pesos = Column(Numeric(14, 2))
    zona = Column(String)
    fecha_carga = Column(DateTime, default=datetime.utcnow)

def inicializar_bd(uri: str):
    engine = create_engine(uri)
    Base.metadata.create_all(engine)
    print("✅ Base de datos inicializada correctamente")
