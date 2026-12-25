-- Histórico de precios de DPO («Departamento de Insumos y Costos») para
-- redeterminar las obras de Corrientes que asignan un código DPO a cada ítem
-- (Poder Judicial de Goya, LPUB 08/2026: «Planilla itemizado con códigos para
-- redeterminaciones de precios»). Fuente: el .xls que Juan pide a DPO, siempre
-- con el mismo formato (ver scrapers/dpo_items.py).
-- Se carga con: py api/cargar_dpo.py archivo.xls
--
-- Va aparte de `indec_op_*` a propósito: allá hay índices base 100 con origen
-- y cuadro; acá hay PRECIOS en pesos por código de trabajo o de insumo, y el
-- coeficiente de un ítem sale de dividir dos precios del mismo código.

CREATE TABLE IF NOT EXISTS dpo_conceptos (
    grupo        TEXT NOT NULL,   -- DPO_ITEMS (trabajos: 3116, 8009...) | DPO_MATERIALES ('0003', '1a')
    codigo       TEXT NOT NULL,
    descripcion  TEXT NOT NULL,
    unidad       TEXT,
    rubro        TEXT,            -- solo ítems: el título del código xx00 (MAMPOSTERIA)
    foto         DATE NOT NULL,   -- de qué planilla viene la descripción vigente
    PRIMARY KEY (grupo, codigo)
);

CREATE TABLE IF NOT EXISTS dpo_valores (
    grupo    TEXT NOT NULL,
    codigo   TEXT NOT NULL,
    periodo  DATE NOT NULL,       -- primer día del mes
    precio   NUMERIC,             -- NULL = «s/c», «s/e» o vacío: NO se rellena con el mes anterior
    nota     TEXT NOT NULL DEFAULT '',  -- lo que decía la celda cuando no hay precio
    foto     DATE NOT NULL,       -- planilla de la que salió este valor
    PRIMARY KEY (grupo, codigo, periodo)
);

CREATE INDEX IF NOT EXISTS idx_dpo_valores_periodo ON dpo_valores (periodo);

-- Cada valor tal como se leyó en cada planilla, solo cuando cambia respecto de
-- la anterior (la primera entra entera). Una redeterminación firmada con un
-- precio que DPO después corrige se tiene que poder reconstruir.
CREATE TABLE IF NOT EXISTS dpo_revisiones (
    grupo    TEXT NOT NULL,
    codigo   TEXT NOT NULL,
    periodo  DATE NOT NULL,
    foto     DATE NOT NULL,
    precio   NUMERIC,
    nota     TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (grupo, codigo, periodo, foto)
);

-- Se leen solo con clave (Juan, 25/12/2026). Con RLS prendida y sin policy, la
-- página no las lee; el permiso para usuarios con sesión está en
-- politicas_rls_obra_publica.sql. En la base ya está prendida.
ALTER TABLE dpo_conceptos  ENABLE ROW LEVEL SECURITY;
ALTER TABLE dpo_valores    ENABLE ROW LEVEL SECURITY;
ALTER TABLE dpo_revisiones ENABLE ROW LEVEL SECURITY;
